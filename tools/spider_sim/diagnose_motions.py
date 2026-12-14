"""Save source-pinned per-leg diagnostics for all travel directions and jump."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path

from experiment import HERE, load_inputs
from gaits import LOCOMOTION_BOUNDS
from maneuvers import Body, JUMP_CLEARANCE, trial

NAMES = {"forward": "forward", "backward": "back", "shift_left": "left",
         "shift_right": "right", "turn_left": "ccw", "turn_right": "cw", "jump": "jump"}


def run(job):
    robot, suite, name, params = job
    rows = []
    for case in suite["train"]:
        scene = {"qualification": suite.get("qualification", {}),
                 **suite["terrains"][case["terrain"]], **case}
        if name == "jump":
            scene.pop("ridge_mm", None)
        try:
            rows.append(trial(Body(robot, scene), NAMES[name], params))
        except (ValueError, ArithmeticError) as exc:
            rows.append({"case": case["id"], "passed": False, "error": str(exc)})
    return name, {"params": params, "cases": rows}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--forward-seed", type=Path)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--suite", type=Path, default=HERE / "profiles/carpet_v3.json")
    args = p.parse_args()
    robot, suite = load_inputs(suite_path=args.suite)
    initial = {k: v[2] for k, v in LOCOMOTION_BOUNDS.items()}
    if args.forward_seed:
        initial.update(json.loads((args.forward_seed / "state.json").read_text())["best"]["params"])
    jobs = []
    for name in NAMES:
        params = ({k: v[2] for k, v in JUMP_CLEARANCE.items()}
                  if name == "jump" else dict(initial))
        if name in ("turn_left", "turn_right"):
            params.update(side_bias=0.0, front_ratio=1.0)
        jobs.append((robot, suite, name, params))
    with ProcessPoolExecutor(args.workers) as pool:
        results = dict(pool.map(run, jobs))
    payload = {"source": {name: hashlib.sha256((HERE / name).read_bytes()).hexdigest()
                           for name in ("gaits.py", "playback.py", "maneuvers.py", "clearance.py", "physics.py")},
               "suite": suite, "results": results, "hardware_status": "unverified"}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2) + "\n")
    for name, result in results.items():
        print(name, json.dumps([{key: row.get(key) for key in (
            "case", "passed", "x_mm", "y_mm", "yaw_deg", "gap_mm", "air_ms", "error")}
            | {"feet_pass": row.get("foot_clearance", {}).get("passed"),
               "feet_quality": row.get("foot_clearance", {}).get("quality")}
            for row in result["cases"]]), flush=True)


if __name__ == "__main__":
    main()
