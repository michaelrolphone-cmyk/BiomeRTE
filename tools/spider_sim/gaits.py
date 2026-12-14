"""Forward controllers. All return logical angles in firmware GPIO order, 50 Hz."""

from pathlib import Path

import numpy as np

HZ = 50
STAND = np.array([60, 90, 90, 120, 120, 90, 90, 60], float)
PLANT = np.array([70, 90, 90, 110, 110, 90, 90, 70], float)
# Name: (minimum, maximum, initial value)
LEGACY_BOUNDS = dict(
    stride_deg=(12, 48, 32),
    lift_deg=(12, 38, 25),
    period_s=(0.56, 1.64, 1.1),
    duty=(0.52, 0.8, 0.65),
    rear_phase=(-0.18, 0.18, 0.0),
    sweep_deg=(0, 6, 2),
    front_ratio=(0.8, 1.2, 1),
    stance_deg=(-6, 6, 0),
)

# Version-two search keeps a raised plateau while the foot advances. Old
# eight-parameter trajectories remain evaluable as explicit negative controls.
CLEARANCE_BOUNDS = dict(
    stride_deg=(18, 44, 32), lift_deg=(36, 60, 56),
    period_s=(2.4, 4.8, 4.0), duty=(0.76, 0.88, 0.82),
    rear_phase=(0.21, 0.29, 0.25), sweep_deg=(0, 6, 3),
    front_ratio=(0.9, 1.1, 1.0), stance_deg=(-4, 4, -4),
    lift_share=(0.22, 0.38, 0.30), lower_share=(0.18, 0.30, 0.24),
    weight_shift_deg=(4, 28, 22),
)

# Keep the eleven-parameter experiments replayable. Differential stroke adds
# heading correction without changing joint geometry or imposing body motion.
BOUNDS = {**CLEARANCE_BOUNDS, "side_bias": (-0.30, 0.30, 0.16)}
_INITIAL = dict(stride_deg=44.0, lift_deg=52.968566, period_s=4.0,
                duty=.854601, rear_phase=.220631, sweep_deg=3.142629,
                front_ratio=1.012027, stance_deg=-3.939088,
                lift_share=.38, lower_share=.202776, weight_shift_deg=25.231021)
for _key, _value in _INITIAL.items():
    BOUNDS[_key] = (*BOUNDS[_key][:2], _value)


def smoothstep(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def swing_curve(swing, lift_share, lower_share):
    """Unload/lift, advance at full lift, then lower with the hip held still."""
    if not 0 < lift_share < 1 - lower_share < 1:
        raise ValueError("Lift and lower phases must leave an advancing interval")
    rising = smoothstep(swing / lift_share)
    advance = smoothstep((swing - lift_share) / (1 - lower_share - lift_share))
    falling = smoothstep((swing - (1 - lower_share)) / lower_share)
    lift = rising * (1 - falling)
    # The reverse sweep ends before the advancing portion. It does not cut
    # away from the raised plateau or blend the advance into low-clearance lift.
    rock = rising * (1 - advance)
    return -0.5 + advance, lift, rock


def support_shift(phi, duty, amplitude, yaw_deg=(-45, -135, 45, 135)):
    """Shift the supported body away from the foot that is about to lift.

    A center-of-mass projection at the middle of a square is on each supporting
    triangle's edge. Lifting a knee alone can tip the body onto that same toe.
    Tangential hip motion of the planted legs supplies the weight transfer.
    This is a commanded shift; contact simulation must verify its achievement.
    """
    yaw = np.deg2rad(yaw_deg)
    radial = np.stack((np.cos(yaw), np.sin(yaw)), axis=1)
    tangent = np.stack((-np.sin(yaw), np.cos(yaw)), axis=1)
    distance = (phi - (duty + (1 - duty) / 2) + .5) % 1 - .5
    weights = np.exp(-(distance / .20) ** 4)
    desired = -(weights @ radial) / weights.sum(axis=1)[:, None]
    return -amplitude * desired @ tangent.T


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

    bounds = next((b for b in (BOUNDS, CLEARANCE_BOUNDS, LEGACY_BOUNDS)
                   if set(controller) == set(b)), {})
    if not bounds or set(controller) != set(bounds) or any(
        not lo <= controller[k] <= hi for k, (lo, hi, _) in bounds.items()
    ):
        raise ValueError("Gait parameters outside search space")
    p = controller
    t = np.arange(count) / HZ
    phase = (np.maximum(0, t - .24) if "lift_share" in p else t) / p["period_s"]
    duty = p["duty"]
    out = np.tile(PLANT, (count, 1))
    if "lift_share" in p:
        offsets = np.array([0, .5 + p["rear_phase"], .25, .25 + p["rear_phase"]])
        all_phi = (phase[:, None] + offsets) % 1
        shift = support_shift(all_phi, duty, p["weight_shift_deg"],
                              [leg["yaw"] for leg in profile["legs"]])
    for i, leg in enumerate(profile["legs"]):
        hip, knee = leg["channels"]
        front = leg["pivot_mm"][0] > 0
        right = leg["pivot_mm"][1] < 0
        phi = all_phi[:, i] if "lift_share" in p else (phase + 0.5 * (front != right) + (0 if front else p["rear_phase"])) % 1
        swing = np.maximum(0, (phi - duty) / (1 - duty))
        step = p["stride_deg"] * (p["front_ratio"] if front else 1)
        step *= 1 + (1 if right else -1) * p.get("side_bias", 0)
        # Planted feet sweep back. Free feet rise and then overtake the body.
        if "lift_share" in p:
            free_stroke, lift, rock = swing_curve(swing, p["lift_share"], p["lower_share"])
            rock *= p["sweep_deg"]
        else:
            free_stroke = -0.5 * np.cos(np.pi * swing)
            lift = np.sin(np.pi * swing) ** 2
            rock = p["sweep_deg"] * np.maximum(0, np.sin(2 * np.pi * swing)) ** 2
        stroke = np.where(phi < duty, 0.5 - phi / duty, free_stroke)
        offset = (1 if front else -1) * p["stance_deg"]
        out[:, hip] += (1 if right else -1) * (step * stroke - rock + offset)
        if "lift_share" in p:
            out[:, hip] += shift[:, i]
        out[:, knee] += leg["lift_sign"] * p["lift_deg"] * lift
    return np.rint(STAND + np.minimum(1, t[:, None] / 0.24) * (out - STAND))
