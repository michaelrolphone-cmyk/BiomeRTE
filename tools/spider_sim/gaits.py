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

# The same release/advance/replant phases apply in every travel direction.
# Independent action searches can compensate the rectangular chassis and motor
# asymmetry; opposite directions do not have to share a winner.
PRE_SETTLE_LOCOMOTION_BOUNDS = {
    **BOUNDS,
    "stride_deg": (24, 48, 44),
    "period_s": (3.0, 4.68, 4.2),
    "front_ratio": (.70, 1.30, 1.044275),
    "side_bias": (-.35, .35, .195434),
}
SETTLED_LOCOMOTION_BOUNDS = {**PRE_SETTLE_LOCOMOTION_BOUNDS, "support_dwell": (.01, .04, .03)}
_SETTLED_INITIAL = dict(stride_deg=44, lift_deg=56, period_s=4.4, duty=.86,
                        rear_phase=.25, sweep_deg=3, front_ratio=1, stance_deg=0,
                        lift_share=.38, lower_share=.30, weight_shift_deg=27,
                        side_bias=0)
for _key, _value in _SETTLED_INITIAL.items():
    SETTLED_LOCOMOTION_BOUNDS[_key] = (*SETTLED_LOCOMOTION_BOUNDS[_key][:2], _value)
# Support-knee extension reduces the vertical load's knee moment arm. Its
# effect on carpet forces is still evaluated, not assumed beneficial. Keep
# both historical support schedules replayable by their exact parameter sets.
LOCOMOTION_BOUNDS = {**SETTLED_LOCOMOTION_BOUNDS, "plant_knee_deg": (-12., 0., -5.)}
_PLANTED_INITIAL = dict(stride_deg=48., period_s=4., duty=.82, front_ratio=.95,
                        weight_shift_deg=25., support_dwell=.01)
for _key, _value in _PLANTED_INITIAL.items():
    LOCOMOTION_BOUNDS[_key] = (*LOCOMOTION_BOUNDS[_key][:2], _value)
LOCOMOTION_SIGNS = {
    "forward": (1, 1, -1, -1), "back": (-1, -1, 1, 1),
    "left": (1, -1, 1, -1), "right": (-1, 1, -1, 1),
    "ccw": (1, 1, 1, 1), "cw": (-1, -1, -1, -1),
}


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


def settled_support_shift(phi, duty, amplitude, yaw_deg, dwell):
    """Hold the unloaded support direction before lift and after knee lowering.

    The original Gaussian transfer is retained for historical controllers.
    This controller uses the commanded four-foot stance interval to transfer support and
    leaves an explicit replant interval before the next transfer begins.
    """
    offsets = np.sort(phi[0])
    spacing = np.diff(np.r_[offsets, offsets[0] + 1.])
    if min(spacing) <= 1 - duty + 2 * dwell + 1e-8:
        raise ValueError("Support dwell requires a remaining commanded four-foot transfer interval")
    yaw = np.deg2rad(yaw_deg)
    radial = np.stack((np.cos(yaw), np.sin(yaw)), axis=1)
    tangent = np.stack((-np.sin(yaw), np.cos(yaw)), axis=1)
    held = (phi >= duty - dwell) | (phi <= dwell)
    remaining = (duty - dwell - phi) % 1
    elapsed = (phi - dwell) % 1
    next_leg = np.argmin(remaining, axis=1)
    previous = np.argmin(elapsed, axis=1)
    index = np.arange(len(phi))
    since = elapsed[index, previous]
    gap = since + remaining[index, next_leg]
    blend = smoothstep(since / np.maximum(gap, 1e-9))
    desired = -((1 - blend[:, None]) * radial[previous] + blend[:, None] * radial[next_leg])
    protected = np.any(held, axis=1)
    desired[protected] = -radial[np.argmax(held[protected], axis=1)]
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


def locomotion_targets(profile, direction, params, count):
    """GPIO targets for six independently optimized, weight-shifting walks.

    Translations rotate the whole forward cycle, including leg order and
    support transfer. Merely reversing a hip stroke leaves an asymmetric
    support sequence behind. Each rotated action is independently optimized
    and tested against the actual rectangular body and actuator priors.
    """
    if direction not in LOCOMOTION_SIGNS:
        raise ValueError("Unknown locomotion direction")
    bounds = next((b for b in (LOCOMOTION_BOUNDS, SETTLED_LOCOMOTION_BOUNDS,
                               PRE_SETTLE_LOCOMOTION_BOUNDS) if set(params) == set(b)), {})
    if (not bounds or any(
            not low <= params[key] <= high
            for key, (low, high, _) in bounds.items())):
        raise ValueError("Locomotion parameters outside search space")
    p = params
    # The declared training diagnostic cleared all five cases clockwise; its
    # mirror supplies the counterclockwise support order as well as the stroke.
    canonical = "cw" if direction in ("cw", "ccw") else "forward"
    t = np.arange(count) / HZ
    phase = np.maximum(0, t - .24) / p["period_s"]
    offsets = np.array([0, .5 + p["rear_phase"], .25, .25 + p["rear_phase"]])
    phi = (phase[:, None] + offsets) % 1
    swing = np.maximum(0, (phi - p["duty"]) / (1 - p["duty"]))
    free, lift, rock = swing_curve(swing, p["lift_share"], p["lower_share"])
    stroke = np.where(phi < p["duty"], .5 - phi / p["duty"], free)
    yaw = [leg["yaw"] for leg in profile["legs"]]
    shift = (settled_support_shift(phi, p["duty"], p["weight_shift_deg"], yaw, p["support_dwell"])
             if "support_dwell" in p else support_shift(phi, p["duty"], p["weight_shift_deg"], yaw))
    out = np.tile(PLANT, (count, 1))
    for i, leg in enumerate(profile["legs"]):
        hip, knee = leg["channels"]
        front, right = leg["pivot_mm"][0] > 0, leg["pivot_mm"][1] < 0
        size = p["stride_deg"] * (p["front_ratio"] if front else 1)
        size *= 1 + (1 if right else -1) * p["side_bias"]
        rest = (1 if right else -1) * (1 if front else -1) * p["stance_deg"]
        out[:, hip] += (LOCOMOTION_SIGNS[canonical][i] *
                          (size * stroke[:, i] - p["sweep_deg"] * rock[:, i])
                          + rest + shift[:, i])
        planted = p.get("plant_knee_deg", 0.)
        out[:, knee] += leg["lift_sign"] * (planted + (p["lift_deg"] - planted) * lift[:, i])
    out = np.rint(STAND + np.minimum(1, t[:, None] / .24) * (out - STAND))
    permutation = {"back": (3, 2, 1, 0), "left": (1, 3, 0, 2),
                   "right": (2, 0, 3, 1), "ccw": (2, 3, 0, 1)}.get(direction)
    if permutation is None:
        return out
    mapped = np.tile(PLANT, (count, 1))
    for dst, src in enumerate(permutation):
        target_leg, source_leg = profile["legs"][dst], profile["legs"][src]
        hip, knee = target_leg["channels"]
        source_hip, source_knee = source_leg["channels"]
        mapped[:, hip] += (out[:, source_hip] - PLANT[source_hip]) * (-1 if direction == "ccw" else 1)
        mapped[:, knee] += ((out[:, source_knee] - PLANT[source_knee]) *
                            source_leg["lift_sign"] * target_leg["lift_sign"])
    return mapped
