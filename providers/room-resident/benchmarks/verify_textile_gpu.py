"""Offline verification of saved Metal and CUDA qualification. No hardware use."""
import json
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent / "results" / "textile-gpu-20261227"


def read(path):
    return json.loads((ROOT/path).read_bytes())


def check(condition, message):
    if not condition:
        raise ValueError(message)


def main():
    meta = read("runtime.json")
    native = read("smoke.json")
    check(native["source"] == meta["files"]["native/textile_gpu/candidates.cpp"], "Native identity")
    for host in ("mac", "rental"):
        check(meta["cleanup"][host]["absent"] and meta["cleanup"][host]["verifiedFiles"] == len(meta["files"]) + len(meta[host]["binaries"]),
              host + " cleanup")
        check(native[host]["binaries"] == meta[host]["binaries"], host + " helper")
        checks = [r for r in native[host]["checks"] if "backend" in r]
        check({r["backend"] for r in checks} == set(meta[host]["binaries"]), host + " devices")
        for row in checks:
            check(row["queries"] == 944 and row["retainedExact"] == 4838 and row["overflowRows"] == 157,
                  host + " native sweep")
    count = frames = queries = 0
    for run in meta["runs"]:
        name = run["benchmark"]
        x = read(name)
        r = x["results"]
        device = name.split("-")[0].split(".")[0]
        verified = run["overlay"] == "verifiedOverlay"
        files = {**meta["files"], **(meta["verifiedOverlay"] if verified else {})}
        host = "mac" if device == "metal" else "rental"
        check(run["exit"] == 0 and x["binary"] == meta[host]["binaries"][device], name + " binary")
        check(all(files[f] == h for f, h in x["files"].items()), name + " source")
        check([a["backend"] for a in r] == ["cpu", device, device, "cpu", device], name + " order")
        check([a["policy"] for a in r] == ["benchmark"]*4+["auto"], name + " policy")
        for a in r:
            check(len(a["hashes"]) == x["frames"] and a["hashes"] == r[0]["hashes"] and
                  a["state"] == r[0]["state"], name + " physical receipts")
            check(a["wallMs"] > 0 and abs(a["acceptedSeconds"]-x["frames"]/45) < 1e-12, name + " time")
            if a["backend"] != "cpu":
                b = a["accelerator"]
                check(b["device"] == device and not b["errors"] and b["calls"] > 0, name + " dispatch")
                if verified:
                    check(b["queries"] == b["verifiedQueries"], name + " completeness")
                    queries += b["queries"]
            frames += x["frames"] if verified else 0
        cpu = mean(r[i]["wallMs"] for i in (0, 3))
        gpu = mean(r[i]["wallMs"] for i in (1, 2))
        count += int(verified)
        print(f"{name:32} CPU {cpu:8.2f} ms   GPU {gpu:8.2f} ms   {100*(gpu/cpu-1):+6.2f}%   auto {r[4]['wallMs']:8.2f} ms")
    check(count == 4 and queries == 289737 and frames == 100, "Final comparison coverage")
    tests = read("integration.json")
    control = set(tests["control"]["focused"]["failures"])
    check(len(control) == 8 and control == set(tests["workBalance"]["javascript"]["failures"]),
          "Control failure coverage")
    check(set(tests["integrated"]["javascript"]["failures"]) < control, "Integrated control failures")
    total = 0
    for workload in ("folded", "layers"):
        data = read(f"integrated-{workload}.json")
        rows = data["results"]
        check([a["backend"] for a in rows] == ["cpu", "portable", "portable", "cpu", "portable"],
              workload + " portable arms")
        for a in rows:
            check(len(a["hashes"]) == data["frames"] and a["hashes"] == rows[0]["hashes"]
                  and a["state"] == rows[0]["state"] and abs(a["acceptedSeconds"] - data["frames"]/45) < 1e-12,
                  workload + " portable receipts")
            if a["backend"] == "portable":
                acc = a["accelerator"]
                check(not acc["errors"] and acc["queries"] == acc["verifiedQueries"] > 0,
                      workload + " portable completeness")
                total += acc["queries"]
    check(total == 143763, "Integrated portable coverage")
    print(f"Integrated CPU cross-check matched {total} portable queries.")
    print(f"Matched every per-frame receipt within each host. Final runs cover {frames} accepted frames and {queries} queries.")


if __name__ == "__main__":
    main()
