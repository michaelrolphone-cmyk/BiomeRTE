"""One host, one real solver, alternating fresh owners. No WAN or device provisioning."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import zlib


ROOT = Path(__file__).resolve().parents[1]
NODE = os.environ.get("NODE", "node")


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def wire(obj):
    return json.dumps(obj, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def run(raw, backend, binary, policy):
    env = {k: v for k, v in os.environ.items() if not k.startswith("TEXTILE_GPU_")}
    started = time.perf_counter()
    helper = worker = None
    fds = ()
    try:
        if backend != "cpu":
            helper = subprocess.Popen([str(binary)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            fds = helper.stdout.fileno(), helper.stdin.fileno()
            env.update(TEXTILE_GPU_READ_FD=str(fds[0]), TEXTILE_GPU_WRITE_FD=str(fds[1]),
                       TEXTILE_GPU_POLICY=policy, TEXTILE_GPU_DEVICE=backend)
        worker = subprocess.Popen([NODE, "textile_session_worker.mjs"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, pass_fds=fds, env=env, cwd=ROOT)
        if helper:
            helper.stdin.close()
            helper.stdout.close()
        asset = wire(raw["asset"])
        identity = dict(protocol="textile-session/2", assetHash=sha(asset),
                        epoch="isolated", kernel="qualification")

        def call(kind, **fields):
            worker.stdin.write(wire(dict(identity, kind=kind, **fields)) + b"\n")
            worker.stdin.flush()
            r = json.loads(worker.stdout.readline())
            require(all(r.get(k) == v for k, v in identity.items()), r.get("reason", "Identity mismatch"))
            return r

        body = "fold-body-0"
        result = call("init", asset=asset.decode(), bodyFrame=body)
        previous = result["stateHash"]
        state = base64.b64decode(result["checkpoint"]["stateBytes"], validate=True)
        require(sha(state) == previous, "Invalid seed")
        plan = []
        for i, x in enumerate(raw["inputs"], 1):
            plan.append(wire(dict(x, previousBodyFrame=body, checkpoint=i % 3 == 0,
                                  geometry=i == len(raw["inputs"]))).decode())
            body = x["bodyFrame"]
        payload = wire(plan)
        begin = time.perf_counter()
        result = call("batch", seq=1, previousHash=previous, inputs=payload.decode(),
                      inputsHash=sha(payload))
        rows, checks = result["frames"], []
        require(len(rows) == len(plan) and result["rejected"] is None, "Expected a complete accepted interval")
        for i, r in enumerate(rows):
            x = raw["inputs"][i]
            require(r["seq"] == i + 1 and r["previousHash"] == previous and
                    r["inputHash"] == sha(plan[i].encode()) and r["bodyFrame"] == x["bodyFrame"] and
                    r["report"]["checked"] and not r["report"].get("rejected") and
                    r["report"].get("accepted", True) and r["acceptedSeconds"] == x["dt"], "Input chain")
            delta = r["stateDelta"]
            xor = zlib.decompress(base64.b64decode(delta["data"], validate=True))
            require(len(xor) == delta["length"] and delta["baseHash"] == previous, "Delta")
            state = bytes(a ^ b for a, b in zip(xor, state.ljust(len(xor), b"\0")))
            previous = sha(state)
            require(previous == r["stateHash"], "State identity")
            if "checkpoint" in r:
                require(state == base64.b64decode(r["checkpoint"]["stateBytes"]), "Checkpoint")
            checks.append(sha(wire({k: v for k, v in r.items() if k not in ("computeMs", "stateDelta")})))
        ack = call("batchCommit", **{k: result[k] for k in (
            "inputsHash", "fromSeq", "initialHash", "seq", "stateHash", "bodyFrame")})
        wall = 1000 * (time.perf_counter() - begin)
        require(ack["kind"] == "batch-committed" and ack["stateHash"] == previous, "No commit")
        acc = result.get("accelerator")
        if backend != "cpu":
            require(acc and acc["device"] == backend and acc["calls"] > 0 and not acc["errors"], str(acc))
        accepted = sum(r["acceptedSeconds"] for r in rows)
        return dict(backend=backend, policy=policy, initMs=(begin - started) * 1000,
                    wallMs=wall, acceptedSeconds=accepted, rate=1000 * accepted / wall,
                    computeMs=[r["computeMs"] for r in rows], hashes=checks,
                    state=previous, accelerator=acc)
    finally:
        for p in (worker, helper):
            if p:
                p.stdin.close()
                p.stdout.close()
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()


if __name__ == "__main__":
    device, executable = sys.argv[1:3]
    require(device in ("portable", "metal", "cuda"), "Explicit test backend required")
    binary = Path(executable).resolve()
    frames = int(sys.argv[3]) if len(sys.argv) > 3 else 6
    raw = json.loads(subprocess.check_output([NODE, "benchmarks/textile_session_fixture.mjs", str(frames)], cwd=ROOT))
    results = []
    for arm in ("cpu", device, device, "cpu", "auto"):
        actual = device if arm == "auto" else arm
        r = run(raw, actual, binary, "auto" if arm == "auto" else "benchmark")
        require(not results or results[0]["hashes"] == r["hashes"], "Changed physics")
        results.append(r)
    files = ["web/textile_contact.js", "textile_gpu.mjs", "textile_session_worker.mjs",
             "benchmarks/textile_session_fixture.mjs", "benchmarks/textile_gpu_session.py"]
    print(json.dumps(dict(binary=sha(binary.read_bytes()), files={f: sha((ROOT / f).read_bytes()) for f in files},
                         node=subprocess.check_output([NODE, "--version"], text=True).strip(),
                         vertices=raw["vertices"], faces=raw["faces"], frames=frames, results=results)))
