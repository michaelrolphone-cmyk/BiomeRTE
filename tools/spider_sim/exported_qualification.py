"""Qualify exact integer motion-bank playback in free-body contact simulation."""

import numpy as np

from gaits import PLANT
from maneuvers import Body, Flight, score_trial
from playback import sample_program


def evaluate_exported_program(robot, suite, name, program, *, bank=None):
    import named_actions
    if name in named_actions.NAMES:
        return named_actions.evaluate_program(robot, suite, name, program, start_programs=bank)
    direction = {"turn_left": "ccw", "turn_right": "cw",
                 "shift_left": "left", "shift_right": "right",
                 "backward": "back"}.get(name, name)
    if direction not in ("forward", "back", "left", "right", "cw", "ccw", "jump"):
        raise ValueError("No physical qualification criterion for this named action")
    jumping = direction == "jump"
    playback = sample_program(program, cycles=None if jumping else 4,
                              repeat=not jumping, tick_ms=10)
    commands = np.asarray(playback["targets_deg"], dtype=float)
    results = {key: [] for key in ("cases", "fine_cases", "training_cases", "training_fine_cases")}
    for group, result_key, label, substeps in (
            ("holdout", "cases", "verification", 10),
            ("holdout", "fine_cases", "verification", 20),
            ("train", "training_cases", "training", 10),
            ("train", "training_fine_cases", "training", 20)):
        for case in suite.get(group, []):
            scene = {"qualification": suite.get("qualification", {}),
                     **suite["terrains"][case["terrain"]], **case}
            # Existing jump physics qualification is explicitly a flat-surface
            # test. Pile release still applies; elevated seams do not.
            if jumping:
                scene.pop("ridge_mm", None)
            body = Body(robot, scene, substeps).reset()
            flight = Flight(body) if jumping else None
            for i, row in enumerate(commands[:-1]):
                if body.failed:
                    break
                q = (row - PLANT)[body.channels] * body.sign
                dt = (playback["times_ms"][i + 1] - playback["times_ms"][i]) / 1000
                # The firmware return is physical motion too. Observe it so
                # an open final swing closes with its actual lowering/drag.
                body.tick(q, flight, dt)
            # A finite named action stays at its final pose. Bounded walking
            # already returned to stand in the sampled firmware sequence.
            final_target = (commands[-1] - PLANT)[body.channels] * body.sign
            for _ in range(25):
                if body.failed:
                    break
                body.tick(final_target, flight)
            row = score_trial(body, direction, flight)
            row["integration_ms"] = body.model.opt.timestep * 1000
            row["servo_tick_ms"] = 10
            row["group"] = label
            results[result_key].append(row)
    return {
        "passed": bool(results["cases"]) and all(r["passed"] for rows in results.values() for r in rows),
        **results,
        "evaluation_scope": "training_and_verification",
        "cycles": 1 if jumping else 4,
        "frame_ms": program.get("frame_ms", 20),
        "assumptions": suite.get("assumptions", robot.get("sources", {}).get("assumptions", "")),
        "hardware_status": "unverified",
        "starting_state": "stand",
    }
