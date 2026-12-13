"""Operate on a saved experiment without copying its original CLI flags."""

import argparse
import json
from pathlib import Path

import mujoco as mj
import numpy as np

from experiment import HERE, cases
from physics import Arena
from train import benchmark, fingerprint, lock, optimize, save


def read(folder, filename):
    return json.loads((folder / filename).read_text())


def checked(folder):
    cfg = read(folder, "config.json")
    if (
        cfg["source"] != fingerprint()
        or cfg["mujoco"] != mj.__version__
        or cfg["numpy"] != np.__version__
    ):
        raise ValueError(
            "Source or dependency mismatch. Use the original version to replay."
        )
    return cfg


def replay(folder, cfg, case_name, mode):
    data = read(folder, "benchmark.json")
    if read(folder, "state.json")["generation"] != data["generation"]:
        raise ValueError("Benchmark is stale. Resume this run to rebuild.")
    scene = next(
        a
        for a in cases(cfg["robot"], cfg["suite"], "holdout")
        if a.scene["id"] == case_name
    )
    frames = []
    result = scene.run(data["controllers"][mode], data["seconds"], frames)
    old = next(r for r in data["cases"][mode] if r["case"] == case_name)
    if abs(result["mm"] - old["mm"]) > 0.01 or result["failed"] != old["failed"]:
        raise ArithmeticError("Replay mismatch. Preserve the original benchmark.")
    return result, frames


def stress(cfg, params):
    # Deliberately outside nominal ranges. This is a sensitivity sweep, not a battery model.
    rows = []
    for power in (1.0, 0.7, 0.5, 0.35, 0.27, 0.2, 0.13):
        a = Arena(
            cfg["robot"],
            dict(
                id="stress",
                power=power,
                contact_ms=22,
                friction=1.5,
                ridge_mm=7,
                payload_g=45,
            ),
        )
        rows.append(
            dict(power=power, carpet=a.run("carpet", 6.6), trained=a.run(params, 6.6))
        )
    return rows


def report(folder, cfg, case):
    data = read(folder, "benchmark.json")
    state = read(folder, "state.json")
    curve = []
    for i in range(1, state["generation"] + 1):
        trials = read(folder, f"gen-{i:04}.json")
        curve.append(max(c["score"] for c in trials))
    frames = {}
    for mode in ("carpet", "trained"):
        _, trace = replay(folder, cfg, case, mode)
        frames[mode] = [
            np.rint(frame["mm"]).astype(int).tolist() for frame in trace[::2]
        ]
    power = stress(cfg, state["best"]["params"])
    save(folder / "stress.json", power)
    payload = dict(
        bench=data,
        case=case,
        frames=frames,
        curve=curve,
        stress=power,
        firmware=cfg["robot"]["sources"]["firmware"],
        population=cfg["population"],
        seed=cfg["seed"],
        engine=cfg["mujoco"],
        training_cases=len(cfg["suite"]["train"]),
    )
    page = (
        (HERE / "report.html")
        .read_text()
        .replace(
            "__DATA__",
            json.dumps(payload, separators=(",", ":"), allow_nan=False).replace(
                "<", "\\u003c"
            ),
        )
    )
    (folder / "report.html").write_text(page)
    print("Report and stress sweep saved in", folder)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["status", "resume", "replay", "report"])
    p.add_argument("folder", type=Path)
    p.add_argument("--case", default=None)
    p.add_argument(
        "--mode", choices=["trained", "stand", "carpet", "factory"], default="trained"
    )
    p.add_argument("--more", type=int, default=1)
    p.add_argument("--workers", type=int, default=3)
    a = p.parse_args()
    folder = a.folder.resolve()
    if not (folder / "config.json").is_file():
        p.error("No saved experiment here")
    if a.action == "status":
        print(json.dumps(read(folder, "state.json"), indent=2))
        return
    with lock(folder):
        cfg = checked(folder)
        case = a.case or cfg["suite"]["holdout"][0]["id"]
        if a.action == "resume":
            if a.more < 0:
                p.error("--more must be nonnegative")
            gen = (
                read(folder, "state.json")["generation"]
                if (folder / "state.json").exists()
                else 0
            )
            duration = (
                read(folder, "benchmark.json")["seconds"]
                if (folder / "benchmark.json").exists()
                else 11
            )
            state = optimize(folder, cfg, gen + a.more, a.workers)
            benchmark(folder, cfg, state, duration)
        if a.action == "replay":
            result, frames = replay(folder, cfg, case, a.mode)
            save(folder / "replay.json", dict(result=result, frames=frames))
            print(json.dumps(result))
        else:
            report(folder, cfg, case)


if __name__ == "__main__":
    main()
