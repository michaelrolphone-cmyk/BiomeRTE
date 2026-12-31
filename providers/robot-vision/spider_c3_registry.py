"""Preview or remove only the retired Spider camera offers after the C3 cutover."""
import argparse
import json
import os
from pathlib import Path
from uuid import uuid4

from biome_provider import CONTRACTS, Remote, VisionClient, load_config
from sensor_profile import requirement


def qualified(device, receiver, boot):
    status = device.query("robot.vision.status", {"provider_only": True})
    if status.get("robot_id") != "spider" or status.get("camera_roles") != []:
        raise ValueError("The live Spider still has camera roles")
    grid = device.query("robot.lidar.snapshot", {}).get("sensors", [])
    imu = device.query("robot.ahrs.snapshot", {}).get("snapshot") or {}
    if not (any(row.get("facing") == "front" and row.get("ready") is True and
                row.get("receiver_id") == receiver and row.get("boot_id") == boot for row in grid)
            and imu.get("receiver_id") == receiver and imu.get("boot_id") == boot
            and (imu.get("sensors", {}).get("attitude") or {}).get("valid") is True):
        raise ValueError("Fresh forward ranges and attitude from the specified C3 boot are required")


def retired_offers(cfg, registry):
    from biomerte.store import digest
    queries = sorted(name for name in CONTRACTS if requirement(name) in
                     ("camera", "camera_light", "camera_exposure"))
    scopes = [(cfg["resource"], queries), (cfg["resource"] + ".rear", ["robot.vision.stream:1"])]
    for resource, names in scopes:
        for index in range(0, len(names), 16):
            page = names[index:index + 16]
            args = dict(provider=cfg["provider"], resource=resource, service="robot-vision", contracts=page)
            rows = registry.call("cap.registrations", args)["registrations"]
            if set(page) != {row["contract"] for row in rows}:
                raise RuntimeError("Incomplete registration snapshot")
            for row in rows:
                if row["status"] == "found":
                    yield dict(offer=digest([cfg["provider"], row["contract"], resource]),
                               contract=row["contract"], resource=resource,
                               registration=row["registration"], state=row["state"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--verified-boot", required=True, help="Current boot ID read directly from the identified C3")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--operator-url", help="Authenticated Biome node URL for operator cap.delete")
    parser.add_argument("--token-file", type=Path, help="Private file holding that node's operator token")
    parser.add_argument("--ca", help="Optional CA for the operator endpoint")
    args = parser.parse_args()
    cfg = load_config(args.state)
    state = Path(cfg["state"])
    receiver = json.loads((state / "config.json").read_text()).get("mapping", {}).get("sensor_source", {})
    if (cfg.get("robot_id") != "spider" or cfg.get("model") != "lafvin-spider" or
            receiver.get("module") != "esp32-c3" or not receiver.get("source_id") or
            receiver["source_id"] == "rear-c40f3104291c"):
        raise ValueError("Expected the migrated C3 Spider configuration")
    qualified(VisionClient(cfg["socket"], 5), receiver["source_id"], args.verified_boot)
    registry = Remote(cfg)
    found = list(retired_offers(cfg, registry))
    if not args.apply:
        print(json.dumps(found, indent=2))
        return
    if not args.operator_url or not args.token_file:
        parser.error("--apply requires --operator-url and --token-file")
    if os.stat(args.token_file).st_mode & 0o077:
        raise ValueError("Use a private operator token file")
    from biomerte.worker import post
    token = args.token_file.read_text().strip()
    if not token:
        raise ValueError("Missing operator credential")
    for offer in found:
        result = post(args.operator_url, "/v1/call", {
            "realm": "site", "site": cfg["site"], "id": uuid4().hex, "operation": "cap.delete",
            "arguments": {"offer": offer["offer"]}}, args.ca, token)
        if result.get("deleted") != offer["offer"] or result.get("kind") != "offers":
            raise RuntimeError("Missing exact-offer deletion receipt")
        print(json.dumps(result))
    if list(retired_offers(cfg, registry)):
        raise RuntimeError("Spider camera offers still registered")


if __name__ == "__main__":
    main()
