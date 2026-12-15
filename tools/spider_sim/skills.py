"""Independent, resumable searches for the complete named motion bank."""

import argparse
import hashlib
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from experiment import HERE, load_inputs, robust
from maneuvers import Body, JUMP_CLEARANCE, trial as movement_trial
from gaits import LOCOMOTION_BOUNDS
from playback import maneuver_program, compress_program
import named_actions
from train import config, lock, save

FAMILIES = {
    "forward": ("forward",), "backward": ("back",),
    "shift_left": ("left",), "shift_right": ("right",),
    "turn_left": ("ccw",), "turn_right": ("cw",), "jump": ("jump",),
    **{name: (name,) for name in named_actions.NAMES},
}


def limits_for(name):
    if name in named_actions.NAMES:
        return named_actions.bounds(name)
    return JUMP_CLEARANCE if name == "jump" else LOCOMOTION_BOUNDS


def trial(body, name, params, record=False, **kwargs):
    if name == "stand":
        return named_actions.assess_stand(body, params, record=record, **kwargs)
    if name in named_actions.NAMES:
        return named_actions.trial(body, name, params, record=record, **kwargs)
    return movement_trial(body, name, params, record=record, **kwargs)


def exact_program(robot, family, params, playback):
    """Optimize the representation the bank will actually execute."""
    program = (named_actions.program(robot, family, params) if family in named_actions.NAMES
               else maneuver_program(robot, family, params, playback["frame_ms"]))
    return compress_program(program, playback["max_error_deg"],
                            repeat=family not in (*named_actions.NAMES, "jump"))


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
    global training, training_spec
    training_spec = spec
    training = {key: [body for substeps in spec["playback"]["physics_substeps"]
                     for body in scenarios(spec, "train", key, substeps)]
                for key in spec["actions"]}


def assess(job):
    family, params = job
    try:
        program = exact_program(training_spec["robot"], family, params, training_spec["playback"])
        rows = []
        for body in training[family]:
            for name in FAMILIES[family]:
                row = trial(body, name, params, program_override=program)
                row["integration_ms"] = body.model.opt.timestep * 1000
                rows.append(row)
    except (ValueError, ArithmeticError) as exc:
        return dict(params=params, score=-1000.0, passes=0, invalid_program=str(exc))
    return dict(
        params=params, score=robust(rows), passes=sum(r["passed"] for r in rows),
        total=len(rows), failed_cases=[{
            k: r[k] for k in ("case", "integration_ms", "passed", "x_mm", "y_mm", "yaw_deg", "speed_mm_s",
                             "tilt_deg", "gap_mm", "air_ms", "rise_mm", "stable", "named_checks",
                             "peak_com_rise_mm", "peak_upward_com_velocity_mm_s",
                             "peak_min_toe_gap_mm") if k in r
        } for r in rows if not r["passed"]]
    )


def configuration(robot, suite, seed, population, actions=None, seeds=None, playback=None):
    spec = config(robot, suite, seed, population, None)
    del spec["seconds"]
    for f in ("maneuvers.py", "skills.py", "named_actions.py"):
        spec["source"][f] = hashlib.sha256((HERE / f).read_bytes()).hexdigest()
    selected = list(FAMILIES) if actions is None else list(actions)
    if not selected or len(set(selected)) != len(selected) or set(selected) - set(FAMILIES):
        raise ValueError("Actions must be unique registered motion names")
    spec["actions"] = selected
    spec["initial_parameters"] = seeds or {}
    spec["playback"] = (dict(frame_ms=20, max_error_deg=1.0, physics_substeps=[10, 20])
                        if playback is None else dict(playback))
    if (set(spec["playback"]) != {"frame_ms", "max_error_deg", "physics_substeps"}
            or spec["playback"]["frame_ms"] not in (20, 40)
            or not np.isfinite(spec["playback"]["max_error_deg"])
            or spec["playback"]["max_error_deg"] < 0
            or spec["playback"]["physics_substeps"] != [10, 20]):
        raise ValueError("Training requires declared compression and both integration steps")
    return spec


def validate(folder, spec, champions):
    result = {}
    for family in spec["actions"]:
        names = FAMILIES[family]
        for name in names:
            params = champions[family]["params"]
            program = exact_program(spec["robot"], family, params, spec["playback"])
            runs = [trial(a, name, params, program_override=program)
                    for a in scenarios(spec, "holdout", family)]
            for r, a in zip(runs, scenarios(spec, "holdout", family, 20)):
                r["fine"] = trial(a, name, params, program_override=program)
                r["playback"] = spec["playback"]
                r["compression"] = program.get("compression")
            result[name] = runs
    save(folder / "maneuvers.json", result)
    print(json.dumps(summary(result), indent=1))


def summary(result):
    out = {}
    for name, rows in result.items():
        key = (
            "rise_mm"
            if name == "jump"
            else "turn_deg" if name in ("cw", "ccw") else "lateral_mm"
        )
        win = [r for r in rows if r["passed"] and r.get("fine", {}).get("passed", True)]
        out[name] = {
            "passes": len(win),
            "total": len(rows),
            "median_passed_"
            + key: round(float(np.median([r[key] for r in win])), 2)
            if win and all(key in r for r in win) else None,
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
            report = (state.get("round_results", {})
                      if state.get("current_generation") == gen + 1 else {})
            for i, family in enumerate(spec["actions"]):
                if family in report:
                    continue
                limits = limits_for(family)
                rng = np.random.default_rng([spec["seed"], gen, i])
                seed_params = spec["initial_parameters"].get(family, {})
                default = [(seed_params.get(k, m) - l) / (h - l)
                           for k, (l, h, m) in limits.items()]
                mean, std = state["distribution"].get(family, (default, 0.24))
                pop = np.clip(rng.normal(mean, std, (n, len(limits))), 0, 1)
                pop[0] = mean
                if family in state["best"]:
                    pop[1] = [(state["best"][family]["params"][k] - l) / (h - l)
                              for k, (l, h, _) in limits.items()]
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
                # Save after every action as well as every generation. A crash
                # cannot discard all completed work in a sixteen-action round.
                state["current_generation"] = gen + 1
                state["last_action"] = family
                state["round_results"] = report
                save(statefile, state)
                print("action", family, "generation", gen + 1,
                      "best", round(state["best"][family]["score"], 2),
                      "passes", state["best"][family]["passes"], flush=True)
            state["generation"] = gen + 1
            save(folder / f"round-{gen+1:04}.json", report)
            state.pop("round_results", None)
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
        spec["robot"], spec["suite"], spec["seed"], spec["population"],
        spec.get("actions"), spec.get("initial_parameters"), spec.get("playback")
    ):
        raise ValueError("Mismatch in source or physics version")
    return spec, json.loads((folder / "skills-state.json").read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--seed", type=int, default=271)
    parser.add_argument("--population", type=int, default=12)
    parser.add_argument("--frame-ms", type=int, choices=(20, 40), default=20)
    parser.add_argument("--max-error-deg", type=float, default=1.0,
                        help="Train exact compressed bank targets; 0 requires lossless compression")
    parser.add_argument("--generations", type=int, default=6)
    parser.add_argument("--actions", nargs="+", choices=list(FAMILIES),
                        help="Explicit search subset; default is every bank action")
    parser.add_argument("--warm-start", type=Path,
                        help="Prior skills run used only as recorded initial parameters")
    parser.add_argument("--forward-seed", type=Path,
                        help="Prior forward run used to initialize all travel directions")
    parser.add_argument("--robot", type=Path, default=HERE / "profiles/lafvin.json")
    parser.add_argument("--suite", type=Path, default=HERE / "profiles/carpet_v3.json")
    args = parser.parse_args()
    seeds = {}
    if args.forward_seed:
        seed = json.loads((args.forward_seed / "state.json").read_text())["best"]["params"]
        seeds = {name: dict(seed) for name in list(FAMILIES)[:6]}
        for name in seeds:
            if name in ("turn_left", "turn_right"):
                seeds[name]["side_bias"] = 0.0
                seeds[name]["front_ratio"] = 1.0
    if args.warm_start:
        previous = json.loads((args.warm_start / "skills-state.json").read_text())["best"]
        seeds.update({name: row["params"] for name, row in previous.items() if name in FAMILIES})
    spec = configuration(*load_inputs(args.robot, args.suite), args.seed,
                         args.population, args.actions, seeds,
                         dict(frame_ms=args.frame_ms, max_error_deg=args.max_error_deg,
                              physics_substeps=[10, 20]))
    with lock(args.run):
        optimize(args.run, spec, args.generations, args.workers)


if __name__ == "__main__":
    main()
