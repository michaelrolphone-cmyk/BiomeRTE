"""Versioned inputs, deterministic scene construction and robust scoring."""

import json
from pathlib import Path

import numpy as np

from gaits import BOUNDS
from physics import Arena

HERE = Path(__file__).resolve().parent


def load_inputs(
    robot_path=HERE / "profiles/lafvin.json", suite_path=HERE / "profiles/suite.json"
):
    robot, suite = [json.loads(Path(p).read_text()) for p in (robot_path, suite_path)]
    if robot["schema"] != 1 or suite["schema"] != 1:
        raise ValueError("Unsupported profile schema")
    if sorted(c for leg in robot["legs"] for c in leg["channels"]) != list(range(8)):
        raise ValueError("Channels must map all eight outputs once")
    ids = set()
    for group in ("train", "holdout"):
        if not suite[group]:
            raise ValueError("Empty case group")
        for item in suite[group]:
            if item["id"] in ids:
                raise ValueError("Overlapping case ids")
            ids.add(item["id"])
    return robot, suite


def cases(robot, suite, group, substeps=10):
    return [
        Arena(robot, {"qualification": suite.get("qualification", {}),
                      **suite["terrains"][s["terrain"]], **s}, substeps)
        for s in suite[group]
    ]


def decode(unit):
    return {
        k: round(float(lo + (hi - lo) * x), 6)
        for (k, (lo, hi, _)), x in zip(BOUNDS.items(), unit)
    }


def robust(rows):
    values = [float(np.clip(r["score"], -500, 200)) for r in rows]
    score = float(0.55 * np.mean(values) + 0.45 * min(values))
    # A large gain in one condition cannot compensate for failing another.
    # Legacy score-only fixtures retain their original interpretation.
    qualified = bool(rows) and all(r.get("locomotion_pass", r.get("passed")) is True
                                   for r in rows)
    return score + (1000 if qualified else 0)
