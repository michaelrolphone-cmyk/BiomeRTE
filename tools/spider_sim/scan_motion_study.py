"""Reproduce the bounded body-scan search and physical comparison.

No controller, actuator, network connection or hardware deployment is used.
The room model consumes actual evaluated body poses in ``room_model_inputs``.
"""

import argparse
import hashlib
import importlib.metadata
import itertools
import json
from pathlib import Path
import platform
import time

import scan_motion
from named_actions import reference_program


HERE = Path(__file__).parent
SENSOR_OFFSET = (.046, 0., .032)  # Same explicit nominal prior as navigation.py.


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")
    temporary.replace(path)


def scene(suite, case):
    return {**suite["terrains"][case["terrain"]], **case}


def run_search(robot, suite, output):
    """Select max worst-case direction coverage/time among feasible candidates.

    This finite search is a model optimum within these25 candidates, not a
    proof of a globally optimal physical mapping motion. Its case IDs and
    candidate grids are explicit so another study can extend them.
    """
    cases = [next(c for c in suite["train"] if c["id"] == name)
             for name in ("train-rug-release", "train-hard", "known-v2-low-output")]
    grids = {
        "coarse": [dict(hip_deg=h, fold_deg=f, support_deg=-20., transition_ms=700, hold_ms=600)
                   for h, f in itertools.product((8, 14, 20), (22, 30, 38))],
        "timing": [dict(hip_deg=h, fold_deg=f, support_deg=-20., transition_ms=t, hold_ms=d)
                   for h, f, t, d in itertools.product((20, 26), (22, 24), (400, 600), (400, 600))],
    }
    all_rows = []
    for label, candidates in grids.items():
        started, rows = time.monotonic(), []
        for params in candidates:
            program = scan_motion.program(robot, params)
            results = []
            for case in cases:
                result = scan_motion.evaluate(robot, scene(suite, case), program,
                                              sensor_position_body_m=SENSOR_OFFSET)
                result.pop("sensor_frames")
                results.append(result)
            passed = all(r["passed"] for r in results)
            score = min(r["angular_coverage"]["solid_angle_sr"] / r["duration_s"]
                        for r in results) if passed else -1.
            row = dict(params=params, passed=passed, score=score, results=results)
            rows.append(row)
            all_rows.append(row)
            print(json.dumps(dict(stage="search", grid=label, candidate=len(rows),
                                  passed=passed, score=score)), flush=True)
            write(output / f"search-{label}.json", dict(rows=rows, wall_s=time.monotonic() - started))
    feasible = [r for r in all_rows if r["passed"]]
    if not feasible:
        raise RuntimeError("No physically feasible candidate in the declared search")
    return max(feasible, key=lambda r: r["score"])["params"]


def source_hashes():
    paths = [HERE / p for p in ("scan_motion.py", "scan_motion_study.py", "physics.py",
                                "gaits.py", "maneuvers.py", "playback.py", "clearance.py",
                                "named_actions.py", "profiles/lafvin.json", "profiles/carpet_v3.json",
                                "evidence/all-motion-v19/spider-qualified-15.json")]
    paths.append(HERE.parents[1] / "providers/robot-vision/spider_factory_routines.py")
    return {str(path.relative_to(HERE.parents[1])): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in paths}


def study(output, *, search=False):
    robot = json.loads((HERE / "profiles/lafvin.json").read_text())
    suite = json.loads((HERE / "profiles/carpet_v3.json").read_text())
    params = run_search(robot, suite, output) if search else dict(scan_motion.DEFAULTS)
    selected = scan_motion.program(robot, params)
    started = time.monotonic()
    rows, baselines, repeats, inputs, programs = [], [], [], {}, {"mapping_sweep": selected}
    for group in ("train", "holdout"):
        for case in suite[group]:
            for substeps in (10, 20):
                result = scan_motion.evaluate(robot, scene(suite, case), selected, substeps=substeps,
                                              sensor_position_body_m=SENSOR_OFFSET)
                if case["id"] == "train-rug-release" and substeps == 20:
                    inputs["optimized"] = dict(result)
                result.pop("sensor_frames")
                result["group"] = group
                rows.append(result)
                print(json.dumps(dict(stage="qualification", case=case["id"],
                                      integration_ms=result["integration_ms"], passed=result["passed"])), flush=True)
    reference = reference_program("fighting")
    trained = json.loads((HERE / "evidence/all-motion-v19/spider-qualified-15.json").read_text())["fighting"]
    training_cases = [next(c for c in suite["train"] if c["id"] == name)
                      for name in ("train-rug-release", "train-hard", "known-v2-low-output")]
    trained_result = None
    for label, candidate in (("factory_fighting", reference), ("trained_fighting", trained)):
        programs[label] = candidate
        for case in training_cases:
            for substeps in (10, 20):
                result = scan_motion.evaluate(robot, scene(suite, case), candidate, substeps=substeps,
                                              sensor_position_body_m=SENSOR_OFFSET)
                if case["id"] == "train-rug-release" and substeps == 20:
                    if label == "factory_fighting":
                        inputs["factory"] = dict(result)
                    else:
                        trained_result = dict(result)
                result.pop("sensor_frames")
                result["baseline"] = label
                baselines.append(result)
    for case in (training_cases[0], training_cases[-1]):
        for substeps in (10, 20):
            result = scan_motion.evaluate(robot, scene(suite, case), selected, substeps=substeps, cycles=3,
                                          sensor_position_body_m=SENSOR_OFFSET)
            result.pop("sensor_frames")
            repeats.append(result)
            print(json.dumps(dict(stage="preserved_state_repeats", case=case["id"],
                                  integration_ms=result["integration_ms"], passed=result["passed"])), flush=True)
    result = dict(schema="spider.mapping-sweep-physics/1",
                  qualification=dict(program=selected, results=rows, passed=all(r["passed"] for r in rows)),
                  baselines=baselines, room_model_inputs=inputs, programs=programs,
                  trained_fighting=trained_result,
                  persistent_repeats=dict(results=repeats, passed=all(r["passed"] for r in repeats)),
                  provenance=dict(source_sha256=source_hashes(),
                                  runtime=dict(python=platform.python_version(),
                                               **{p: importlib.metadata.version(p) for p in ("numpy", "mujoco")}),
                                  physical_model="Existing unmeasured geometry, load, torque and carpet priors",
                                  source_scope="Physical scan from achieved stand; no hardware execution",
                                  search_executed=search, wall_s=time.monotonic() - started,
                                  selection="Best worst-case usable solid angle / seconds within declared25-candidate grid",
                                  limitations=["Forward sensor mount and offset are explicit nominal priors.",
                                               "C3 read timestamps do not expose per-zone integration times.",
                                               "Stable capture windows reduce motion distortion; they do not certify range accuracy.",
                                               "A local body sweep cannot resolve every room occlusion or see a whole room.",
                                               "Arbitrary prior pose to scan transitions were not qualified."]))
    write(output / "physics.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--search", action="store_true", help="Rerun both explicit search grids before qualification")
    args = parser.parse_args()
    result = study(args.output, search=args.search)
    print(json.dumps(dict(qualified=result["qualification"]["passed"],
                          persistent_repeats=result["persistent_repeats"]["passed"],
                          output=str(args.output / "physics.json"))), flush=True)


if __name__ == "__main__":
    main()
