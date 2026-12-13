"""Forward controllers. All return logical angles in firmware GPIO order, 50 Hz."""

from pathlib import Path

import numpy as np

HZ = 50
STAND = np.array([60, 90, 90, 120, 120, 90, 90, 60], float)
PLANT = np.array([70, 90, 90, 110, 110, 90, 90, 70], float)
# Name: (minimum, maximum, initial value)
BOUNDS = dict(
    stride_deg=(12, 48, 32),
    lift_deg=(12, 38, 25),
    period_s=(0.56, 1.64, 1.1),
    duty=(0.52, 0.8, 0.65),
    rear_phase=(-0.18, 0.18, 0.0),
    sweep_deg=(0, 6, 2),
    front_ratio=(0.8, 1.2, 1),
    stance_deg=(-6, 6, 0),
)


def targets(profile, controller, count):
    if controller == "stand":
        return np.tile(STAND, (count, 1))
    if isinstance(controller, str):
        data = np.loadtxt(
            Path(__file__).with_name("reference.csv"), dtype=str, delimiter=","
        )
        rows = data[data[:, 0] == controller, 2:].astype(float)
        if rows.shape != (220, 8):
            raise ValueError("Missing or incomplete firmware reference")
        # The first 11 beats start in stand. Later cycles wrap from the final beat.
        i = np.arange(count)
        return rows[np.where(i < 110, i, 110 + i % 110)]

    if set(controller) != set(BOUNDS) or any(
        not lo <= controller[k] <= hi for k, (lo, hi, _) in BOUNDS.items()
    ):
        raise ValueError("Gait parameters outside search space")
    p = controller
    t = np.arange(count) / HZ
    phase = t / p["period_s"]
    duty = p["duty"]
    out = np.tile(PLANT, (count, 1))
    for leg in profile["legs"]:
        hip, knee = leg["channels"]
        front = leg["pivot_mm"][0] > 0
        right = leg["pivot_mm"][1] < 0
        phi = (phase + 0.5 * (front != right) + (0 if front else p["rear_phase"])) % 1
        swing = np.maximum(0, (phi - duty) / (1 - duty))
        step = p["stride_deg"] * (p["front_ratio"] if front else 1)
        # Planted feet sweep back. Free feet rise and then overtake the body.
        stroke = np.where(phi < duty, 0.5 - phi / duty, -0.5 * np.cos(np.pi * swing))
        rock = p["sweep_deg"] * np.maximum(0, np.sin(2 * np.pi * swing)) ** 2
        offset = (1 if front else -1) * p["stance_deg"]
        out[:, hip] += (1 if right else -1) * (step * stroke - rock + offset)
        out[:, knee] += leg["lift_sign"] * p["lift_deg"] * np.sin(np.pi * swing) ** 2
    return np.rint(STAND + np.minimum(1, t[:, None] / 0.24) * (out - STAND))
