"""Private enrolled 2→3→4 control through the real local Python/Node/native pipes.

Run python3 benchmarks/device_host_channel.py /path/to/portable-solver.
Use the same script and device_host_profile.py in the baseline checkout.
Only aggregate metrics and digests leave this process. No host selection.
"""
import argparse
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import time

from device_host_profile import PACKETS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from textile_session import Channel, Coordinator, wire


def ms():
    return time.perf_counter_ns() / 1e6


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, stage):
    if not condition:
        raise RuntimeError("Enrolled channel mismatch: " + stage)


def decode(s):
    return base64.b64decode(s, validate=True)


def verify(row, packet):
    r = row["receipt"]
    proof, ref = r["localNumerical"], packet["reference"]
    require(proof["device"] == "portable" and proof["portableIntervals"] == 1
            and proof["faults"] == proof["fallbacks"] == 0, "full portable interval")
    require(r["report"]["checked"] is True and r["report"]["substeps"] == ref["substeps"]
            and r["acceptedSeconds"] == ref["acceptedSeconds"], "accepted interval")
    raw = decode(row["checkpoint"]["stateBytes"])
    require(sha(raw) == r["stateHash"] == row["checkpoint"]["stateHash"], "checkpoint")
    state = json.loads(raw)
    require(len(state["meshes"]) == len(packet["expected"]) == len(state["fine"]), "mesh count")
    errors = {}

    def check(name, a, b, tolerance=1e-12):
        err = abs(a - b)
        require(math.isfinite(err) and err <= tolerance, name)
        errors[name] = max(errors.get(name, 0), err)

    def field(name, a, b):
        x, y = decode(a), decode(b)
        require(len(x) == len(y) and len(x) % 8 == 0, name + " size")
        for (v,), (w,) in zip(struct.iter_unpack("<d", x), struct.iter_unpack("<d", y)):
            check(name, v, w)

    def nodes(d):
        return {k: sorted(v) for k, v in (d or {}).items()}

    for i, (mesh, expected) in enumerate(zip(state["meshes"], packet["expected"])):
        require(mesh["id"] == expected["id"], "mesh identity")
        field("positionErrorM", mesh["p"], expected["p"])
        field("previousErrorM", mesh["prev"], expected["prev"])
        field("historyError", mesh["strain"], expected["history"])
        if expected.get("fine") is not None:
            field("fineHistoryError", state["fine"][i], expected["fine"])
        require(nodes(mesh.get("contactNodes")) == nodes(expected["nodes"]), "tactile nodes")
        check("forceErrorN", (mesh.get("contactEstimate") or {}).get("forceN", 0), expected["forceN"], 1e-10)
    for key in ("workBoundJ", "capsuleWorkJ", "handleWorkJ", "unresolvedJ"):
        if key in ref:
            check("workErrorJ", r["report"][key], ref[key])
    require(len(r["handles"]) == len(ref["handles"]), "handle count")
    for h, expected in zip(r["handles"], ref["handles"]):
        require(h["id"] == expected["id"], "handle identity")
        check("handleForceErrorN", h["forceEstimateN"], expected["forceEstimateN"], 1e-10)
        check("handleSlipErrorM", h["slipM"], expected["slipM"])
    sensory = sha(wire([r["sensory"], r["handles"], r["seams"]]))
    return state["fine"], dict(parity=errors, checkpointBytes=len(raw), sensorySha256=sensory)


def inputs(data, parent):
    if parent is None:
        return data
    skin, fine = parent
    local = dict(data["localPhysical"])
    if skin and local["skin"]:
        changed = dict(local["skin"])
        for key in ("p", "prev"):
            if changed[key] == skin["p"]:
                del changed[key]
        if changed["order"] == skin["order"]:
            del changed["order"]
        local["skin"] = changed
    local["fine"] = [{"parent": True} if v and v == fine[i] else v for i, v in enumerate(local["fine"])]
    return dict(data, localPhysical=local)


def load():
    packets = []
    for i in (2, 3, 4):
        raw = (ROOT / f"benchmarks/qualified-private/physical-frame-{i}.json").read_bytes()
        require(sha(raw) == PACKETS[i], "pinned input")
        packet = json.loads(raw)
        require(packet["schema"] == 1 and packet["frame"] == i and packet["reference"]["checked"] is True,
                "packet identity")
        packet["size"] = len(raw)
        if packets:
            def chart(asset):
                return [(m["id"], m["revision"], len(m["p"]), len(m["faces"])) for m in asset["meshes"]]
            asset, first = packet.pop("asset"), packets[0]["asset"]
            require(chart(asset) == chart(first) and asset["localPhysical"]["skin"] == first["localPhysical"]["skin"],
                    "persistent chart")
            del asset
        packets.append(packet)
    return packets


def run(binary):
    start = ms()
    packets = load()
    loaded = ms()
    env = {k: v for k, v in os.environ.items() if not k.startswith("TEXTILE_")}
    env.update(TEXTILE_GPU_BUFFER_BYTES=str(1 << 30))
    rows = []
    with subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          cwd=ROOT, env=env) as native:
        fds = (native.stdout.fileno(), native.stdin.fileno())
        config = dict(TEXTILE_PHYSICAL_LOCAL="1", TEXTILE_GPU_DEVICE="portable",
                      TEXTILE_GPU_POLICY="benchmark", TEXTILE_GPU_PROTOCOL="variational-v2",
                      TEXTILE_GPU_READ_FD=str(fds[0]), TEXTILE_GPU_WRITE_FD=str(fds[1]))

        def local(epoch):
            return Channel(["node", str(ROOT / "textile_session_worker.mjs")], memory_bytes=4 << 30,
                           timeout=300, pass_fds=fds, device_env=config)

        c = None
        try:
            c = Coordinator(packets[0].pop("asset"), "actual-enrolled-native", local,
                            body_frame="initial", checkpoint_frames=1)
            channel = c.channel
            ready = ms()
            initial = dict(wallMs=ready-loaded, bytesOut=channel.sent, bytesIn=channel.received,
                           stateSha256=c.state_hash)
            parent = None
            for seq, packet in enumerate(packets, 1):
                begin, sent, received = ms(), channel.sent, channel.received
                value = inputs(packet["input"], parent)
                prepared = ms()
                pending = c.propose_local(value)
                proposed = ms()
                r = pending["receipt"]
                require(r["seq"] == seq and r["previousHash"] == c.state_hash and c.seq == seq-1, "parent")
                fine, metrics = verify(pending, packet)
                verified = ms()
                ack = c.finish_local(seq=seq, state_hash=r["stateHash"], input_hash=r["inputHash"], accept=True)
                done = ms()
                require(ack["accepted"] and ack["seq"] == seq and ack["stateHash"] == r["stateHash"] == c.state_hash,
                        "commit")
                parent = (packet["input"]["localPhysical"]["skin"], fine) if r.get("localReferences") == 1 else None
                rows.append(dict(frame=packet["frame"], seq=seq, packetSha256=PACKETS[packet["frame"]],
                                 packetBytes=packet["size"], stateSha256=r["stateHash"], acceptedSeconds=r["acceptedSeconds"],
                                 prepareMs=prepared-begin, proposalMs=proposed-prepared, computeMs=r["computeMs"],
                                 verifyMs=verified-proposed, settleMs=done-verified, updateMs=done-begin,
                                 bytesOut=channel.sent-sent, bytesIn=channel.received-received,
                                 deltaCodec=r["stateDelta"]["codec"], last_local_profile=getattr(c, "last_local_profile", None),
                                 **metrics))
                del pending, r
            totals = {key: sum(row[key] for row in rows) for key in (
                "prepareMs", "proposalMs", "computeMs", "verifyMs", "settleMs", "updateMs", "acceptedSeconds",
                "bytesOut", "bytesIn")}
        finally:
            if c is not None:
                c.close()
            native.stdin.close()
            try:
                native.wait(timeout=10)
            except subprocess.TimeoutExpired:
                native.kill()
                native.wait()
        require(native.returncode == 0, "native exit")
    return dict(scope="portable enrolled coordinator channel, one session", packetLoadMs=loaded-start,
                initial=initial, rows=rows, totals=totals, totalWallMs=ms()-start)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.binary.resolve(strict=True)), allow_nan=False))
