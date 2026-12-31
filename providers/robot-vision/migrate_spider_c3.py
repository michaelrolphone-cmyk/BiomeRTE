#!/usr/bin/env python3
"""Switch the offline spider instance to a previously qualified ESP32-C3 receiver."""
import argparse
import copy
from contextlib import ExitStack, closing
import hashlib
import json
from pathlib import Path
import sqlite3

from install_provider import job_labels
from lidar_fusion import validate_config, vl53l5cx_optics
from robot_profiles import c3_sensor_model
from sensor_profile import bind_receivers
from setup_macos_app import _exclusive_lock, _require_service_unloaded
from vision_config import atomic_json


SPIDER = {"robot_id": "spider", "model": "lafvin-spider"}
RETIRED = "rear-c40f3104291c"
JOURNAL = "c3-sensor-migration.json"


def read(path):
    return json.loads(path.read_text()) if path.exists() else None


def digest(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def actuator_proof(ingress):
    fields = ("actuator_receiver_id", "actuator_token", "motion_secret", "motion_enabled")
    actuator = ingress.get("actuator_receiver_id")
    if (not isinstance(actuator, str) or not actuator or actuator == ingress.get("receiver_id")
            or ingress.get("motion_enabled") is not True
            or any(not isinstance(ingress.get(k), str) or len(ingress[k]) < 32 for k in fields[1:3])):
        raise ValueError("expected the configured independent spider actuator")
    return digest({k: ingress[k] for k in fields})


def route(state, *, remove=False):
    path = state / "device-routes.sqlite3"
    if not path.exists():
        return None
    uri = path.as_uri() + ("?mode=rw" if remove else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db, db:
        if remove:
            db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT identity FROM routes WHERE device_id=?", (RETIRED,)).fetchone()
        if row is None:
            return None
        identity = json.loads(row[0])
        if identity.get("kind") not in (None, "camera"):
            raise ValueError("old route belongs to an unexpected device kind")
        if remove:
            db.execute("DELETE FROM routes WHERE device_id=?", (RETIRED,))
        return RETIRED


def next_rig(model, installed, receiver, ingress):
    rig = copy.deepcopy(model["rig"])
    revision = (installed or {}).get("revision", 0)
    rig.update(robot_id="spider", revision=revision + 1)
    if installed:
        if installed.get("robot_id") != "spider":
            raise ValueError("refusing sensor rig belonging to another robot")
        validate_config(installed, "spider")
        if installed["schema"] == "robot.sensor-rig/2":
            rows = {r["id"]: r for r in installed["sensors"]}
            for new in rig["sensors"]:
                old = rows.get(new["id"])
                if old and (old["type"], old["facing"]) == (new["type"], new["facing"]):
                    for field in ("T_robot_sensor", "qualification", "depth"):
                        if field in old:
                            new[field] = copy.deepcopy(old[field])
            extensions = installed.get("registry", [])
        else:
            extensions = installed.get("sensors", [])
            old = installed["lidar"].get("front") or installed["lidar"].get("rear")
            if old:
                lidar = next(row for row in rig["sensors"] if row["type"] == "lidar")
                lidar["depth"] = {k: old[k] for k in vl53l5cx_optics() if k in old}
        # Native rows are rebuilt from the physical instruments on service startup.
        rig["registry"] = [r for r in extensions if not r.get("native") and r.get("type") != "camera"
                           and (r.get("hardware") or {}).get("receiver_id") != RETIRED
                           and r.get("receiver_id") != RETIRED]
    bind_receivers({"rig": rig}, {"source_id": receiver}, ingress)
    validate_config(rig, "spider")
    return rig


def prepare(state, config, ingress, profile):
    receiver = profile["receiver_id"]
    if (config.get("camera", {}).get("source_id") != RETIRED or ingress.get("receiver_id") != RETIRED
            or profile["sensor_token"] == ingress["token"]):
        raise ValueError("expected the old spider receiver and a freshly rotated token")
    updated = copy.deepcopy(config)
    for key in ("camera", "calibration"):
        updated.pop(key, None)
    updated.setdefault("mapping", {}).update(backends=["lidar"], sensor_source={
        "module": "esp32-c3", "source_id": receiver, "capture_transport": "websocket_push"})
    incoming = dict(ingress, receiver_id=receiver, token=profile["sensor_token"], camera_role="rear")
    for key in ("gateway_host", "device_host"):
        incoming.pop(key, None)
    override = read(state / "robot-model.json")
    original = override or read(Path(__file__).with_name("spider-body-model.json"))
    if original.get("profile") != "lafvin-spider":
        raise ValueError("incorrect spider body profile")
    installed = read(state / "sensor-rig.json")
    model = c3_sensor_model(copy.deepcopy(original))
    rig = next_rig(model, installed, receiver, incoming)
    if installed and installed["schema"] == "rover.sensor-rig/1":
        # Retain a measured body-frame mount only when the old camera mount was known.
        from navigation_frames import compose, rigid_transform
        camera = original.get("camera") or {}
        old = installed["lidar"].get("front") or installed["lidar"].get("rear")
        if camera.get("T_robot_camera") is not None and old:
            lidar = next(row for row in rig["sensors"] if row["type"] == "lidar")
            lidar["T_robot_sensor"] = compose(rigid_transform(camera["T_robot_camera"]),
                                              rigid_transform(old["T_front_camera_sensor_m"]))
            lidar["qualification"] = ("calibrated" if camera.get("mounting_qualification")
                                      in ("measured", "calibrated", "validated") and old.get("validated") is True
                                      else old.get("qualification", "installed_provisional_mount"))
    changes = {"sensor-rig.json": rig}
    if override:
        changes["robot-model.json"] = model
    runtime = read(state / "runtime.json")
    if runtime and "calibration_id" in runtime:
        changes["runtime.json"] = {k: v for k, v in runtime.items() if k != "calibration_id"}
    changes.update({"sensor-push.json": incoming, "config.json": updated})
    route(state)
    return {name: {"before": digest(read(state / name)), "value": value} for name, value in changes.items()}


def migrate(state, profile_path, verified_receiver, *, apply=False):
    state = state.resolve(strict=True)
    if read(state / "robot-instance.json") != SPIDER:
        raise ValueError("expected the enrolled spider instance")
    config = read(state / "config.json") or {}
    if config.get("robot") != {"id": "spider", "model": "lafvin-spider"}:
        raise ValueError("expected the spider configuration")
    if profile_path.stat().st_mode & 0o077:
        raise ValueError("profile must be private to its owner")
    profile = read(profile_path)
    receiver = profile["receiver_id"]
    if (not isinstance(receiver, str) or not 1 <= len(receiver.encode()) <= 95 or not receiver.isprintable()
            or receiver == RETIRED or receiver != verified_receiver):
        raise ValueError("profile does not match the verified replacement receiver")
    with ExitStack() as locks:
        if apply:
            for label in job_labels(SPIDER):
                _require_service_unloaded(label)
            for path in (state / "service.lock", state / "provider" / "worker.lock"):
                locks.enter_context(_exclusive_lock(path))
        config = read(state / "config.json")
        ingress = read(state / "sensor-push.json")
        if read(state / "robot-instance.json") != SPIDER or config.get("robot") != {"id": "spider", "model": "lafvin-spider"}:
            raise ValueError("spider instance identity changed")
        if receiver == ingress.get("actuator_receiver_id"):
            raise ValueError("sensor and actuator need distinct identities")
        token = profile["sensor_token"]
        if (not isinstance(token, str) or not 32 <= len(token.encode()) <= 192 or not token.isprintable() or token in (
                ingress.get("actuator_token"), ingress.get("motion_secret"), profile.get("ota_password"),
                profile.get("wifi_password")) or profile.get("port") != ingress.get("port")):
            raise ValueError("invalid sensor credential or listener port")
        binding = {"receiver": receiver, "credential": digest(token), "actuator": actuator_proof(ingress)}
        journal = state / JOURNAL
        saved = read(journal)
        if saved and saved.get("binding") != binding:
            raise ValueError("migration binding or actuator credentials changed")
        if saved and saved.get("complete"):
            if (ingress.get("receiver_id") != receiver or ingress.get("token") != token
                    or config.get("mapping", {}).get("sensor_source", {}).get("source_id") != receiver
                    or route(state) is not None):
                raise ValueError("completed migration no longer matches the deployed state")
            return {"receiver": receiver, "state": "already_applied"}
        if saved:
            changes = saved["changes"]
        else:
            changes = prepare(state, config, ingress, profile)
        if not {"sensor-rig.json", "sensor-push.json", "config.json"} <= changes.keys() <= {
                "config.json", "sensor-push.json", "robot-model.json", "sensor-rig.json", "runtime.json"}:
            raise ValueError("invalid migration journal files")
        if changes["sensor-push.json"]["value"].get("token") != token or actuator_proof(
                changes["sensor-push.json"]["value"]) != binding["actuator"]:
            raise ValueError("invalid staged ingress credentials")
        for name, change in changes.items():
            if digest(read(state / name)) not in (change["before"], digest(change["value"])):
                raise ValueError("configuration changed during migration: " + name)
        if not apply:
            return {"receiver": receiver, "state": "prepared", "files": sorted(changes)}
        if not saved:
            atomic_json(journal, {"binding": binding, "changes": changes})
        for name, change in changes.items():
            path = state / name
            if read(path) != change["value"]:
                atomic_json(path, change["value"])
        route(state, remove=True)
        atomic_json(journal, {"binding": binding, "complete": True})
        return {"receiver": receiver, "state": "applied"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--verified-receiver", required=True)
    parser.add_argument("--apply", action="store_true", help="Apply after unloading the spider service and provider.")
    args = parser.parse_args()
    print(json.dumps(migrate(args.state, args.profile, args.verified_receiver, apply=args.apply)))
