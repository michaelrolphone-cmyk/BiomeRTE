"""Export learned open-loop references only. No network or device interaction."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np

from gaits import PLANT, targets, HZ

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "firmware/spider/tools"))
from motion_bank import save


def program(q, loop=0):
    return {"frames": [row + [1000 // HZ] for row in np.rint(q).astype(int).tolist()], "loop": loop}


def generate(forward, skills=None, include_jump=False):
    config = json.loads((forward / "config.json").read_text())
    robot = config["robot"]
    reference = json.loads((HERE / "profiles/lafvin.json").read_text())
    if robot["legs"] != reference["legs"]:
        raise ValueError("unexpected actuator mapping")
    params = json.loads((forward / "state.json").read_text())["best"]["params"]
    ticks = round(params["period_s"] * HZ)
    # Quantize one period to the actuator sample grid to avoid a phase seam.
    params["period_s"] = ticks / HZ
    out = {"forward": program(targets(robot, params, ticks + 12), 12)}
    if skills:
        from maneuvers import gait
        if json.loads((skills / "skills-config.json").read_text())["robot"]["legs"] != robot["legs"]:
            raise ValueError("inconsistent actuator mappings")
        best = json.loads((skills / "skills-state.json").read_text())["best"]
        plan = [("turn", "ccw", "turn_left"), ("turn", "cw", "turn_right"),
                ("strafe", "left", "shift_left"), ("strafe", "right", "shift_right")]
        if include_jump:
            plan.append(("jump", "jump", "jump"))
        for family, direction, name in plan:
            q = gait(direction, best[family]["params"], cycles=2)
            intro = 0 if family == "jump" else int(np.ceil(len(q) * .13))
            if family != "jump":
                q = q[:len(q)//2 + intro]
            gpio = np.tile(PLANT, (len(q), 1))
            for i, leg in enumerate(robot["legs"]):
                hip, knee = leg["channels"]
                gpio[:, hip] += q[:, 2*i]
                gpio[:, knee] += leg["lift_sign"] * q[:, 2*i+1]
            out[name] = program(gpio, intro)
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("forward", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--skills", type=Path)
    p.add_argument("--include-jump", action="store_true")
    args = p.parse_args()
    if args.include_jump and not args.skills:
        p.error("jump requires --skills")
    motions = generate(args.forward, args.skills, args.include_jump)
    save(motions, args.output)
    args.output.with_suffix(".json").write_text(json.dumps(motions, indent=2) + "\n")
