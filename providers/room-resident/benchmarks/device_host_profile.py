"""Replay the five private, matched, enrolled cases on the host CPU.

The retained CUDA qualification goes through device_interval_guard.py.
This launcher never opens a network connection or touches the live room.
"""
from pathlib import Path
import hashlib
import json
import os
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
PACKETS = (
    "ba3bfaaf6a078aa5e34d619e48cbd3e3e640123a69576a7e98500bc70e3e8d42",
    "72379b231da25d3364dd2861bea923f91a46199675d9fc6be02bd916bcda8065",
    "ea045ce84e8c05c152c300dc4088a678194f9cd075c8fee95c81cc591f341a5b",
    "fc3f493585359716b62c21c378cdc8f36103ffc1810a93de29035eef45c68a38",
    "0d39a5f7fa27298bd3a5e1f4f0ce89e2ed7c5b3f1255b5af5c88227c8851aa89",
)
RUNS = {"cold0": ["0"], "cold1": ["1"], "chain": ["2", "--chain"],
        "replay": ["1", "--replay"], "cold2": ["2"], "cold3": ["3"], "cold4": ["4"]}


def run(binary, args):
    started = time.monotonic()
    env = {k: v for k, v in os.environ.items() if not k.startswith("TEXTILE_")}
    env.update(TEXTILE_GPU_PROTOCOL="variational-v2", TEXTILE_GPU_DEVICE="portable",
               TEXTILE_GPU_POLICY="benchmark", TEXTILE_NATIVE_HOST_PROFILE="1",
               TEXTILE_HOST_PROFILE="1", TEXTILE_PHYSICAL_LOCAL="1",
               TEXTILE_GPU_BUFFER_BYTES=str(1 << 30))
    with subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          cwd=ROOT, env=env) as helper:
        fds = (helper.stdout.fileno(), helper.stdin.fileno())
        env.update(TEXTILE_GPU_READ_FD=str(fds[0]), TEXTILE_GPU_WRITE_FD=str(fds[1]))
        try:
            raw = subprocess.check_output(["node", "benchmarks/device-host-packet.mjs",
                                           "--case", *args], cwd=ROOT, env=env,
                                          pass_fds=fds, timeout=300)
        finally:
            helper.stdin.close()
            if helper.poll() is None:
                try:
                    helper.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    helper.kill()
                    helper.wait()
        if helper.returncode:
            raise RuntimeError("Native helper failed")
    elapsed = 1000 * (time.monotonic() - started)
    result = json.loads(raw)
    result["totalWallMs"] = elapsed
    for row in result["rows"]:
        if row["packetSha256"] != PACKETS[row["frame"]]:
            raise RuntimeError("Packet changed during trial")
    return result


if __name__ == "__main__":
    for i, digest in enumerate(PACKETS):
        packet = ROOT / f"benchmarks/qualified-private/physical-frame-{i}.json"
        if hashlib.sha256(packet.read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"Unexpected enrolled packet {i}")
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / "solver"
        subprocess.run(["c++", "-O3", "-std=c++17", "-ffp-contract=off",
                        "native/textile_gpu/solver.cpp", "-o", binary], check=True, cwd=ROOT)
        print(json.dumps({name: run(binary, args) for name, args in RUNS.items()},
                         allow_nan=False))
