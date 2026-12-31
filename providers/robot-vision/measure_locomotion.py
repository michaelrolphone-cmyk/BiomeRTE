"""Fit measured pulse distances and turning radii to a robot's installed body profile."""
import argparse
import fcntl
import json
import math
import statistics

import numpy as np
from pathlib import Path

from robot_profiles import model_definition, robot_identity
from vision_config import atomic_json


def positive(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError("positive_measurement_required")
    return value


def fit(model, trials):
    provenance = trials.get("provenance")
    if not isinstance(provenance, str) or not provenance.strip():
        raise ValueError("measurement_provenance_required")
    def measured(values):
        if len(values) < 2:
            raise ValueError("two_independent_tape_runs_required_per_measurement")
        return {"value":statistics.mean(values), "variance":statistics.variance(values),
                "qualification":"tape_measured", "samples":len(values), "provenance":provenance}
    locomotion = model["locomotion"]
    if locomotion["kind"] == "legged_gait":
        groups = {}
        for row in trials["gaits"]:
            action = row["action"]
            if action not in locomotion["actions"] or type(row["cycles"]) is not int:
                raise ValueError("invalid_gait_measurement")
            count = positive(row["cycles"])
            values = [row[k] for k in ("forward_m", "lateral_m", "yaw_rad", "elapsed_s")]
            if not all(type(v) in (float, int) and math.isfinite(v) for v in values):
                raise ValueError("invalid_gait_displacement")
            positive(values[3])
            groups.setdefault(action, []).append(np.asarray(values) / count)
        if not groups:
            raise ValueError("gait_measurements_required")
        residuals = []
        for action, values in groups.items():
            columns = np.asarray(values).T
            for key, column in zip(("stride_m", "lateral_m", "yaw_rad", "period_s"), columns):
                locomotion["actions"][action][key] = measured(column.tolist())
            residuals.extend(np.asarray(values)[:, :3]-np.mean(values, axis=0)[:3])
        locomotion["slip_model"] = {"qualification":"per_cycle_tape_residuals",
                                    "covariance": (np.asarray(residuals).T @ residuals /
                                                   (len(residuals)-len(groups))).tolist(),
                                    "provenance":provenance}
        model["revision"] += 1
        return model
    if locomotion["kind"] not in ("wheeled_ackermann", "wheeled_diff"):
        raise ValueError("unsupported_locomotion_kind")
    groups = {}
    vectors = {}
    for row in trials["straight"]:
        direction = row["direction"]
        if direction not in ("forward", "reverse") or type(row["pulses"]) is not int:
            raise ValueError("invalid_straight_run")
        duration = positive(row["applied_pulse_ms"])
        per_pulse = positive(row["distance_m"])/positive(row["pulses"])
        groups.setdefault((direction, duration), []).append(per_pulse)
        if "lateral_m" in row and "yaw_rad" in row:
            if not all(type(row[k]) in (float, int) and math.isfinite(row[k]) for k in ("lateral_m", "yaw_rad")):
                raise ValueError("invalid_tape_endpoint")
            vectors.setdefault((direction, duration), []).append([
                per_pulse if direction == "forward" else -per_pulse,
                row["lateral_m"]/row["pulses"], row["yaw_rad"]/row["pulses"]])
    if not groups:
        raise ValueError("straight_measurements_required")
    scale = locomotion.setdefault("distance_per_pulse_m", {})
    for (direction, duration), values in groups.items():
        bucket = measured(values)
        bucket.update(min_ms=duration, max_ms=duration)
        samples = vectors.get((direction, duration), [])
        if len(samples) == len(values):
            bucket["covariance"] = np.cov(samples, rowvar=False).tolist()
        scale.setdefault(direction, {})[str(duration)] = bucket
    radii = {}
    for row in trials["turn"]:
        if row["side"] not in ("left", "right"):
            raise ValueError("invalid_turn_side")
        radius = positive(row["arc_length_m"])/positive(abs(row["yaw_rad"]))
        radii.setdefault(row["side"], []).append(radius)
    for side, values in radii.items():
        locomotion["turn_radius_m"][side] = measured(values)
    for key in ("speed_m_s", "stopping_distance_m", "steering_response_s"):
        if key in trials:
            locomotion[key] = measured([positive(v) for v in trials[key]])
    model["revision"] += 1
    return model


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--trials", type=Path, required=True)
    args = parser.parse_args()
    with (args.state / "robot-instance.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        identity = robot_identity(json.loads((args.state / "config.json").read_text()))
        trials = json.loads(args.trials.read_text())
        if trials["robot_id"] != identity["robot_id"]:
            raise ValueError("measurement_robot_mismatch")
        model = fit(model_definition(args.state, identity), trials)
        atomic_json(args.state / "robot-model.json", model)


if __name__ == "__main__":
    main()
