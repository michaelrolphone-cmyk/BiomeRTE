"""Replay portable CPU and pair guarded CUDA receipts by exact workload.

The only executable helper built here is the repository's portable solver.
CUDA always runs separately through device_interval_guard.py. See
DEVICE_CONTACT_REPLAY.md for capture, arm setup and reporting.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
CASES = ("0", "1", "2", "3", "4", "quilt")
ERROR_LIMITS = dict(positionErrorM=1e-12, previousErrorM=1e-12, historyError=1e-12,
                    fineHistoryError=1e-12, forceErrorN=1e-10, handleForceErrorN=1e-10,
                    handleSlipErrorM=1e-12, workErrorJ=1e-12)


def require(value, message):
    if not value:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fixture(case):
    require(case in CASES, "Unknown case")
    return ("quilt", 0) if case == "quilt" else ("enrolled-packet", int(case))


def portable(binary, case):
    name, index = fixture(case)
    script = ROOT / f"benchmarks/device-{name}.mjs"
    env = dict(PATH=os.environ["PATH"], TEXTILE_GPU_DEVICE="portable",
               TEXTILE_GPU_POLICY="benchmark", TEXTILE_GPU_PROTOCOL="variational-v2",
               TEXTILE_PHYSICAL_LOCAL="1", TEXTILE_GPU_BUFFER_BYTES=str(1 << 30))
    with subprocess.Popen([binary], cwd=ROOT, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as proc:
        fds = proc.stdout.fileno(), proc.stdin.fileno()
        env.update(TEXTILE_GPU_READ_FD=str(fds[0]), TEXTILE_GPU_WRITE_FD=str(fds[1]))
        start = time.monotonic()
        try:
            output = subprocess.check_output(["node", "--v8-pool-size=1", script, "--case", str(index)],
                                             cwd=ROOT, env=env, pass_fds=fds)
            elapsed = time.monotonic() - start
            proc.stdin.close()
            require(proc.wait(timeout=10) == 0, "Portable solver failed")
        finally:
            if proc.poll() is None:
                proc.terminate()
    return dict(fixture=name, case=index, binary=sha(binary), fixture_sha256=sha(script),
                node_wall_s=elapsed, report=json.loads(output))


def cpu(directory, cases):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    for case in cases:
        packet = "folded-quilt.json" if case == "quilt" else f"physical-frame-{case}.json"
        require((ROOT / "benchmarks/qualified-private" / packet).is_file(), "Missing " + packet)
        require(not (directory / f"{case}.json").exists(), f"Receipt already exists for {case}")
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / "portable"
        subprocess.run(["c++", "-O3", "-std=c++17", "-ffp-contract=off",
                        "native/textile_gpu/solver.cpp", "-o", binary], cwd=ROOT, check=True)
        for case in cases:
            row = portable(binary, case)
            with (directory / f"{case}.json").open("x") as f:
                json.dump(row, f, allow_nan=False)
            print(f"{case}: {row['report']['wallMs']:.3f} ms", flush=True)


def finite(v):
    return type(v) in (int, float) and math.isfinite(v) and v >= 0


def digest(v):
    return isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v)


def summarize(row, case, device):
    require((row["fixture"], row["case"]) == fixture(case), f"Wrong fixture for {case}")
    r = row["report"]
    for v in (row["binary"], row["fixture_sha256"], r["packetSha256"],
              r["stateSha256"], r["sensorySha256"]):
        require(digest(v), f"Invalid identity for {case}")
    folded = case == "quilt"
    proof = r["device"] if folded else r["numerical"]
    require(proof["device"] == device and proof["fallbacks"] == proof["faults"] == 0 and
            proof["attempts"] > 0, f"Incomplete {device} receipt for {case}")
    wall = r["wallMs"]
    require(finite(wall) and wall > 0 and finite(row["node_wall_s"]), "Invalid update time")
    result = dict(binary=row["binary"], wallMs=wall, nodeWallMs=row["node_wall_s"] * 1000,
                  attempts=proof["attempts"], updateMs=wall)
    if folded:
        require(r["rejected"] is (r["acceptedSeconds"] == 0) and r["seq"] >= 0 and
                len(r["results"]) == 1 and r["results"][0]["free"] is False,
                "Missing stored quilt acceptance or rollback")
        result.update(rejected=r["rejected"], seq=r["seq"], shapes=r["shapes"],
                      errors=r["results"][0]["errors"], rollbacks=proof["rollbacks"])
    else:
        require(r["frame"] == int(case) and r["acceptedSeconds"] > 0 and
                proof["deviceIntervals" if device == "cuda" else "portableIntervals"] == 1,
                "Missing completed native interval")
        errors = {k: r[k] for k in ERROR_LIMITS}
        require(all(finite(v) and v <= ERROR_LIMITS[k] for k, v in errors.items()),
                "Physical error exceeds acceptance gate")
        if case in ("2", "3"):
            require(r["handleCount"] > 0 and len(r["reference"]["handles"]) == r["handleCount"],
                    "Absent enrolled load")
        if case == "4":
            require(r["handleCount"] == 0, "Missing enrolled release")
        result.update(errors=errors, handleCount=r["handleCount"],
                      nodeMemberships=sum(sum(v.values()) for v in r["nodes"]),
                      **{k: r[k] for k in ("computeMs", "packetDecodeMs", "assetSerializationMs",
                                          "sessionInitMs", "independentVerificationMs", "commitMs")})
        require(all(finite(result[k]) for k in result if k.endswith("Ms")), "Invalid stage timing")
        result["updateMs"] += result["independentVerificationMs"] + result["commitMs"]
    if device == "cuda":
        profile, peak = r["profile"], row["peak"]
        require(profile and profile["kernels"] and digest(row["native_source_sha256"]) and
                digest(row["gpu_sha256"]), "Missing guarded CUDA profile or source identity")
        stats = profile["stats"]
        require(stats["device"] == "cuda" and stats["precision"] == "binary64" and
                stats["faults"] == stats["fallbacks"] == 0 and
                stats["attempts"] == proof["attempts"], "Unaccounted CUDA execution")
        fields = ("kernelMs", "boundaryMs", "setupMs", "peakBufferBytes", "callBytes", "replyBytes")
        require(all(finite(stats[k]) for k in fields) and
                all(finite(x["deviceMs"]) and finite(x["hostInclusiveMs"]) for x in profile["kernels"]),
                "Invalid CUDA timing")
        require(all(finite(peak[k]) for k in ("samples", "util", "vram", "cuda_rss", "node_rss")) and
                peak["samples"] > 0 and peak["util"] <= 100, "Invalid guarded utilization samples")
        result.update(nativeSourceSha256=row["native_source_sha256"], driver=row["driver"],
                      phases=profile["kernels"], peak=peak, trialWallMs=row["trial_wall_s"] * 1000,
                      **{k: stats[k] for k in fields})
        for k in ("cooperativeDescent", "capsuleSchedule", "skinSchedule", "contactSchedule"):
            if k in profile:
                result[k] = profile[k]
    return result


def compare(case, cpu, baseline, candidate):
    rows = cpu, baseline, candidate
    reports = [r["report"] for r in rows]
    require(len({r["fixture_sha256"] for r in rows}) == 1, "Different fixture code")
    for key in ("packetSha256", "acceptedSeconds"):
        require(len({r[key] for r in reports}) == 1, f"Different {key}")
    for key in ("gpu_sha256", "driver"):
        require(baseline[key] == candidate[key], f"Different {key}")
    for key in ("stateSha256", "sensorySha256"):
        require(reports[1][key] == reports[2][key], f"CUDA output drift in {key}")
    c = summarize(cpu, case, "portable")
    b = summarize(baseline, case, "cuda")
    a = summarize(candidate, case, "cuda")
    require(b["attempts"] == a["attempts"], "CUDA trial count changed")
    result = dict(case=case, packetSha256=reports[0]["packetSha256"],
                  fixtureSha256=cpu["fixture_sha256"], acceptedSeconds=reports[0]["acceptedSeconds"],
                  cudaStateAndSensoryExact=True, cpu=c, baseline=b, candidate=a)
    if case != "quilt" or not a["rejected"]:
        result.update(wallSpeedupVsCpu=c["wallMs"]/a["wallMs"],
                      wallSpeedupVsCuda=b["wallMs"]/a["wallMs"],
                      updateSpeedupVsCpu=c["updateMs"]/a["updateMs"],
                      updateSpeedupVsCuda=b["updateMs"]/a["updateMs"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    run = commands.add_parser("cpu")
    run.add_argument("output", type=Path)
    pair = commands.add_parser("compare")
    for d in ("cpu", "baseline", "candidate"):
        pair.add_argument(d, type=Path)
    for cmd in (run, pair):
        cmd.add_argument("--cases", choices=CASES, nargs="+", default=CASES)
    args = parser.parse_args()
    if args.operation == "cpu":
        os.umask(0o077)
        cpu(args.output, args.cases)
    else:
        comparisons = [compare(case, *(json.loads((d / f"{case}.json").read_bytes()) for d in
                                       (args.cpu, args.baseline, args.candidate))) for case in args.cases]
        print(json.dumps(dict(schema=1, cases=comparisons), allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
