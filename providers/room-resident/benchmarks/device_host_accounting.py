"""Reconcile the exact enrolled Mac and RTX receipts without running the solver."""
import hashlib
import json
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "benchmarks/results"


def require(ok, context):
    if not ok:
        raise ValueError(context)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def partition(row, cold):
    boundary = row if cold else row["nativeBoundary"]
    proposal = row["wallMs" if cold else "proposalMs"]
    stages = dict(
        dispatch=proposal - row["computeMs"],
        nonNativeSolver=row["computeMs"] - boundary["boundaryMs"],
        nativeCall=boundary["boundaryMs"],
        verification=row["independentVerificationMs" if cold else "verifyMs"],
        settlement=row["commitMs" if cold else "settleMs"],
    )
    if cold:
        stages.update(decode=row["packetDecodeMs"], asset=row["assetSerializationMs"],
                      session=row["sessionInitMs"], outsideNode=row["trialWallMs"] - row["nodeWallMs"])
        # The cold entry point does not measure input encoding separately.
        stages["nodeResidual"] = row["nodeWallMs"] - sum(
            v for k, v in stages.items() if k != "outsideNode")
    else:
        stages["encode"] = row["inputMs"]
    total = row["trialWallMs"] if cold else row["updateMs"]
    require(all(v >= 0 for v in stages.values()) and abs(sum(stages.values()) - total) < .001,
            "Inconsistent timer nesting")
    phases = {p["phase"]: p for p in row["phases"]}
    return dict(totalMs=total, exclusiveWallMs=stages, inclusiveDeviceMs=boundary["kernelMs"],
                topologySetupMs=boundary["setupMs"], pipeRequestBytes=boundary["callBytes"],
                pipeReplyBytes=boundary["replyBytes"],
                deviceBytes={k: phases[k]["bytes"] for k in ("upload", "download", "deviceCopy")})


def reconcile():
    paths = {k: RESULTS / (k + "-20261228.json") for k in (
        "host-overhead-runtime", "host-overhead", "ordered-contacts-rtx", "cuda-full-enrolled")}
    inventory, mac, rtx, earlier = [json.loads(path.read_text()) for path in paths.values()]
    for group in ("runtime", "qualification"):
        for name, expected in inventory[group].items():
            require(digest(ROOT / name) == expected, "Source differs from qualified tree: " + name)
    enrolled = digest(ROOT / "benchmarks/device-enrolled-packet.mjs")
    native = {p.relative_to(ROOT).as_posix(): digest(p)
              for p in sorted((ROOT / "native/textile_gpu").iterdir())
              if p.is_file() and p.suffix in {".py", ".mm", ".cu", ".hpp", ".cpp"}}
    native_sha = hashlib.sha256(json.dumps(native, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    integrated = mac["runs"]["integrated"]
    require(mac["source"] == inventory["revision"], "Different Mac revision")
    old = {r["case"]: r for r in earlier["baseline_unprofiled"] + earlier["parallel_loaded"]
           if r.get("fixture") == "enrolled-packet"}
    require(len(rtx["cases"]) == 5, "Missing independent RTX cases")
    cold = []
    for i, case in enumerate(rtx["cases"]):
        require(int(case["case"]) == i and case["fixtureSha256"] == enrolled, "Wrong cold entry point")
        require(case["packetSha256"] == integrated[f"cold{i}"]["rows"][0]["packetSha256"]
                == old[i]["report"]["packetSha256"], "Different enrolled packet")
        require(case["cudaStateAndSensoryExact"] and case["acceptedSeconds"] == 1/240,
                "Missing CUDA parity or interval")
        a = case["candidate"]
        require(a["nativeSourceSha256"] == native_sha and
                a["binary"] == rtx["cases"][0]["candidate"]["binary"],
                "Changed native manifest or executable")
        cold.append(dict(frame=i, packetSha256=case["packetSha256"],
                         historicalTrialMs=old[i]["trial_wall_s"] * 1000,
                         historicalProposalMs=old[i]["report"]["wallMs"],
                         historicalArm="baseline_unprofiled" if i < 2 else "parallel_loaded",
                         pairedCpuProposalMs=case["cpu"]["wallMs"], proposalMs=a["wallMs"],
                         peakBufferBytes=a["peakBufferBytes"], peakHelperVRAMBytes=a["peak"]["vram"],
                         **partition(a, True)))
    chain = rtx["persistentWarm"]
    for arm in ("cpu", "baseline", "candidate"):
        rows = chain[arm]["rows"]
        require(len(rows) == len(integrated["chain"]["rows"]) == 3, "Incomplete trajectory")
        for i, (a, b) in enumerate(zip(rows, integrated["chain"]["rows"])):
            require(all(a[k] == b[k] for k in ("frame", "seq", "stateSha256",
                                                "sensorySha256", "acceptedSeconds")),
                    "Changed accepted state or sensory history")
            n = a["numerical"]
            require(n["faults"] == n["fallbacks"] == 0 and
                    n["portableIntervals" if arm == "cpu" else "deviceIntervals"] == 1,
                    "Not a full native interval")
            if i and arm != "cpu":
                require(a["nativeBoundary"]["uploads"] == a["nativeBoundary"]["checkpointRebases"] == 0
                        and a["nativeBoundary"]["setupMs"] == a["checkpointWireBytes"] == 0,
                        "Warm reinitialization or duplicate checkpoint")
    series = [dict(frame=r["frame"], **partition(r, False)) for r in chain["candidate"]["rows"]]
    warm = {arm: mean(r["updateMs"] for r in chain[arm]["rows"][1:]) for arm in chain}
    return dict(schema=1, inputs={k: digest(p) for k, p in paths.items()},
                source=rtx["source"], nativeManifest=native, nativeDigest=native_sha,
                binary=rtx["cases"][0]["candidate"]["binary"],
                coldGuarded=cold, persistentUpdates=series, warmMeanMs=warm,
                exactStateAndSensoryMatchesPerArm=3)


if __name__ == "__main__":
    print(json.dumps(reconcile(), indent=2, allow_nan=False))
