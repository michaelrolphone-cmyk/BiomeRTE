"""Deterministic, restartable cross-entropy search. No hardware interfaces."""

import argparse
import concurrent.futures
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path

import mujoco as mj
import numpy as np

from experiment import BOUNDS, HERE, cases, decode, load_inputs, robust


def save(path, data):
    temp = path.with_suffix(".tmp")
    with temp.open("w") as f:
        json.dump(data, f, indent=2, sort_keys=True, allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    temp.replace(path)


def fingerprint():
    files = ("train.py", "physics.py", "experiment.py", "gaits.py", "reference.csv",
             "clearance.py", "playback.py")
    return {
        name: hashlib.sha256((HERE / name).read_bytes()).hexdigest() for name in files
    }


def config(robot, suite, seed, population, seconds):
    return dict(
        schema=1,
        robot=robot,
        suite=suite,
        seed=seed,
        population=population,
        seconds=seconds,
        source=fingerprint(),
        numpy=np.__version__,
        mujoco=mj.__version__,
    )


@contextlib.contextmanager
def lock(folder):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".lock").open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def init_worker(spec):
    global arenas, duration
    arenas = cases(spec["robot"], spec["suite"], "train")
    duration = spec["seconds"]


def evaluate(u):
    params = decode(u)
    try:
        rows = [a.run(params, duration) for a in arenas]
    except ValueError as exc:
        return {"params": params, "score": -1000.0, "cases": [], "invalid_program": str(exc)}
    return {"params": params, "score": robust(rows), "cases": rows}


def optimize(folder, spec, generations, workers):
    n = spec["population"]
    if n < 4 or generations < 1 or spec["seconds"] < 2 or workers < 1:
        raise ValueError(
            "Need population >=4, seconds >=2 and positive generations and workers"
        )
    if (folder / "config.json").exists():
        if json.loads((folder / "config.json").read_text()) != spec:
            raise ValueError(
                "Changed configuration, source or dependencies. Choose another run directory."
            )
    else:
        if (folder / "state.json").exists():
            raise ValueError("Missing configuration")
        save(folder / "config.json", spec)
    state_file = folder / "state.json"
    state = dict(
        generation=0,
        mean=[(v - lo) / (hi - lo) for lo, hi, v in BOUNDS.values()],
        std=[0.28] * len(BOUNDS),
        best=None,
    )
    if state_file.exists():
        state = json.loads(state_file.read_text())
    if generations < state["generation"]:
        raise ValueError("Generations is a total, below the saved generation")
    with concurrent.futures.ProcessPoolExecutor(
        workers, initializer=init_worker, initargs=(spec,)
    ) as pool:
        for gen in range(state["generation"], generations):
            rng = np.random.default_rng([spec["seed"], gen])
            pop = np.clip(
                rng.normal(state["mean"], state["std"], (n, len(BOUNDS))), 0, 1
            )
            pop[0] = state["mean"]
            pop[-max(1, n // 8) :] = rng.random((max(1, n // 8), len(BOUNDS)))
            results = list(pool.map(evaluate, pop))
            rank = np.argsort([-r["score"] for r in results], kind="stable")
            elites = pop[rank[: max(2, n // 5)]]
            winner = results[rank[0]]
            if not state["best"] or winner["score"] > state["best"]["score"]:
                state["best"] = winner
            state.update(
                generation=gen + 1,
                mean=elites.mean(0).tolist(),
                std=np.maximum(
                    0.055, 0.3 * np.array(state["std"]) + 0.7 * elites.std(0)
                ).tolist(),
            )
            save(folder / f"gen-{gen+1:04}.json", results)
            save(state_file, state)
            print(
                f'gen={gen+1} evaluations={(gen+1)*n} best={state["best"]["score"]:.3f}',
                flush=True,
            )
    return state


def benchmark(folder, spec, state, seconds):
    results = {}
    controllers = {
        "stand": "stand",
        "factory": "factory",
        "carpet": "carpet",
        "trained": state["best"]["params"],
    }
    for name, controller in controllers.items():
        results[name] = [
            a.run(controller, seconds)
            for a in cases(spec["robot"], spec["suite"], "holdout")
        ]
    # Test timestep sensitivity on the same holdouts, no feedback into search.
    fine = [
        a.run(controllers["trained"], seconds)
        for a in cases(spec["robot"], spec["suite"], "holdout", 20)
    ]
    error = float(
        np.max([abs(a["mm_s"] - b["mm_s"]) for a, b in zip(results["trained"], fine)])
    )
    stats = {}
    for k, rows in results.items():
        stats[k] = dict(
            median_mm_s=float(np.median([r["mm_s"] for r in rows])),
            worst_mm_s=min(r["mm_s"] for r in rows),
            failures=sum(r["failed"] for r in rows),
            robust=robust(rows),
        )
    pairs = list(zip(results["trained"], results["carpet"], results["factory"]))
    wins = sum(t["score"] > max(c["score"], f["score"]) for t, c, f in pairs)
    accepted = (
        not any(not row["locomotion_pass"] for row in fine)
        and wins > len(pairs) / 2
        and stats["trained"]["failures"] == 0
        and stats["trained"]["worst_mm_s"] > 0
        and all(row["locomotion_pass"] for row in results["trained"])
        and stats["trained"]["robust"]
        > max(stats[k]["robust"] for k in ("factory", "carpet"))
        and max(abs(r["mm"]) for r in results["stand"]) < 5
    )
    summary = dict(
        fine_trained=fine,
        max_timestep_delta_mm_s=error,
        seconds=seconds,
        generation=state["generation"],
        cases=results,
        controllers=controllers,
        summary=stats,
        wins=wins,
        simulation_pass=accepted,
    )
    save(folder / "benchmark.json", summary)
    print(json.dumps(stats), "wins", wins, "simulation_pass", accepted)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    p.add_argument("--robot", type=Path, default=HERE / "profiles/lafvin.json")
    p.add_argument("--suite", type=Path, default=HERE / "profiles/carpet_v3.json")
    p.add_argument("--seed", type=int, default=73)
    p.add_argument("--population", type=int, default=16)
    p.add_argument("--generations", type=int, default=10)
    p.add_argument("--seconds", type=float, default=4.4)
    p.add_argument("--benchmark-seconds", type=float, default=11)
    p.add_argument("--workers", type=int, default=3)
    a = p.parse_args()
    if a.benchmark_seconds < 2:
        p.error("benchmark must last at least 2 s")
    spec = config(*load_inputs(a.robot, a.suite), a.seed, a.population, a.seconds)
    with lock(a.run):
        state = optimize(a.run, spec, a.generations, a.workers)
        benchmark(a.run, spec, state, a.benchmark_seconds)


if __name__ == "__main__":
    main()
