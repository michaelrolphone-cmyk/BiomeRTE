"""Independent, repeatable searches for lateral travel, yaw and contact-free flight."""

import argparse
import hashlib
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from experiment import HERE, load_inputs, robust
from maneuvers import Body, WALK, JUMP, trial
from train import config, lock, save

FAMILIES = {"strafe": ("left", "right"), "turn": ("ccw", "cw"), "jump": ("jump",)}


def scenarios(spec, group, family, substeps=10):
    suite = spec["suite"]
    for row in suite[group]:
        scene = {"qualification": suite.get("qualification", {}),
                 **suite["terrains"][row["terrain"]], **row}
        # Flight clearance is measured from the floor plane. No raised seams here.
        if family == "jump":
            scene.pop("ridge_mm", None)
        yield Body(spec["robot"], scene, substeps)


def initialize(spec):
    global training
    training = {key: list(scenarios(spec, "train", key)) for key in FAMILIES}
    training["jump"].extend(scenarios(spec, "train", "jump", 20))


def assess(job):
    family, params = job
    try:
        rows = [trial(a, k, params) for a in training[family] for k in FAMILIES[family]]
    except ValueError as exc:
        return dict(params=params, score=-1000.0, passes=0, invalid_program=str(exc))
    return dict(
        params=params, score=robust(rows), passes=sum(r["passed"] for r in rows)
    )


def configuration(robot, suite, seed, population):
    spec = config(robot, suite, seed, population, None)
    del spec["seconds"]
    for f in ("maneuvers.py", "skills.py"):
        spec["source"][f] = hashlib.sha256((HERE / f).read_bytes()).hexdigest()
    return spec


def validate(folder, spec, champions):
    result = {}
    for family, names in FAMILIES.items():
        for name in names:
            params = champions[family]["params"]
            runs = [trial(a, name, params) for a in scenarios(spec, "holdout", family)]
            for r, a in zip(runs, scenarios(spec, "holdout", family, 20)):
                r["fine"] = trial(a, name, params)
            result[name] = runs
    save(folder / "maneuvers.json", result)
    print(json.dumps(summary(result), indent=1))


def summary(result):
    out = {}
    for name, rows in result.items():
        key = (
            "rise_mm"
            if name == "jump"
            else "turn_deg" if name in FAMILIES["turn"] else "lateral_mm"
        )
        win = [r for r in rows if r["passed"] and r.get("fine", {}).get("passed", True)]
        out[name] = {
            "passes": len(win),
            "total": len(rows),
            "median_passed_"
            + key: round(float(np.median([r[key] for r in win])), 2) if win else None,
        }
    return out


def optimize(folder, spec, generations, workers):
    n = spec["population"]
    if n < 4 or workers < 1 or generations < 1:
        raise ValueError("Invalid search budget")
    cfg = folder / "skills-config.json"
    statefile = folder / "skills-state.json"
    if (folder / "config.json").exists():
        raise ValueError("Choose a separate directory from the forward run")
    if cfg.exists():
        if json.loads(cfg.read_text()) != spec:
            raise ValueError("Run inputs changed")
    else:
        if statefile.exists():
            raise ValueError("Missing run configuration")
        save(cfg, spec)
    state = (
        json.loads(statefile.read_text())
        if statefile.exists()
        else dict(generation=0, best={}, distribution={})
    )
    if generations < state["generation"]:
        raise ValueError("Generation target precedes checkpoint")
    with ProcessPoolExecutor(workers, initializer=initialize, initargs=(spec,)) as pool:
        for gen in range(state["generation"], generations):
            report = {}
            for i, family in enumerate(FAMILIES):
                limits = JUMP if family == "jump" else WALK
                rng = np.random.default_rng([spec["seed"], gen, i])
                default = [(m - l) / (h - l) for l, h, m in limits.values()]
                mean, std = state["distribution"].get(family, (default, 0.31))
                pop = np.clip(rng.normal(mean, std, (n, len(limits))), 0, 1)
                pop[0] = mean
                pop[-max(1, n // 6) :] = rng.random((max(1, n // 6), len(limits)))
                jobs = [
                    (
                        family,
                        {
                            k: round(float(l + (h - l) * x), 6)
                            for (k, (l, h, _)), x in zip(limits.items(), u)
                        },
                    )
                    for u in pop
                ]
                rows = list(pool.map(assess, jobs))
                report[family] = rows
                ranking = sorted(range(n), key=lambda j: rows[j]["score"], reverse=True)
                top = rows[ranking[0]]
                if (
                    family not in state["best"]
                    or top["score"] > state["best"][family]["score"]
                ):
                    state["best"][family] = top
                elites = pop[ranking[: max(2, n // 4)]]
                state["distribution"][family] = [
                    elites.mean(0).tolist(),
                    np.maximum(0.06, elites.std(0)).tolist(),
                ]
            state["generation"] = gen + 1
            save(folder / f"round-{gen+1:04}.json", report)
            save(statefile, state)
            print(
                "generation",
                gen + 1,
                {k: round(v["score"], 2) for k, v in state["best"].items()},
                flush=True,
            )
    validate(folder, spec, state["best"])


def read_run(folder):
    spec = json.loads((folder / "skills-config.json").read_text())
    if spec != configuration(
        spec["robot"], spec["suite"], spec["seed"], spec["population"]
    ):
        raise ValueError("Mismatch in source or physics version")
    return spec, json.loads((folder / "skills-state.json").read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--seed", type=int, default=271)
    parser.add_argument("--population", type=int, default=12)
    parser.add_argument("--generations", type=int, default=6)
    parser.add_argument("--robot", type=Path, default=HERE / "profiles/lafvin.json")
    parser.add_argument("--suite", type=Path, default=HERE / "profiles/carpet_v3.json")
    args = parser.parse_args()
    spec = configuration(
        *load_inputs(args.robot, args.suite), args.seed, args.population
    )
    with lock(args.run):
        optimize(args.run, spec, args.generations, args.workers)


if __name__ == "__main__":
    main()
