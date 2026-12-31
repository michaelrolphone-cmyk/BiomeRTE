"""Repeat range evidence for one settled pose, scan session, receiver and boot."""
import math


MAX_SAMPLES = 9
_ZONE_IDS = frozenset(str(zone) for zone in range(64))


def _interval(depth):
    # ST DS13754 Table 21: 8x8 errors up to ±15 mm at short range and
    # ±11% over 200 mm. Use overlapping bands as a conservative repeat test.
    error = .015 if depth <= .2 else .11 * depth
    return depth - error, depth + error


def _mode(samples):
    """Largest group with a common depth interval; adjacent bands cannot chain."""
    bands = [_interval(depth) for _, depth in samples]
    best = []
    for lower, _ in bands:
        group = [sample for sample, (low, high) in zip(samples, bands) if low <= lower <= high]
        if len(group) > len(best):
            best = group
    return best


def _selection(samples):
    group = _mode(samples)
    remaining = [sample for sample in samples if sample not in group]
    second_count = len(_mode(remaining))
    size = len(samples)
    result = dict(axial_z_m=None, measurement_tick_us=None, sample_count=size,
                  support_count=len(group), alternate_support_count=second_count)
    if size == 1:
        status, reason = "single", "one_valid_capture"
    elif len(group) < 2 or (len(remaining) > 1 and len(group) < 3 * len(remaining)):
        reason = "competing_repeats" if second_count >= 2 and len(group) >= 2 else "inconsistent_captures"
        return dict(result, status="ambiguous", reason=reason)
    else:
        status, reason = "consistent", "dominant_repeat" if remaining else "repeat_agreement"
    # A medoid is an observed range. On an exact tie use the later capture.
    tick, depth = min(group, key=lambda row: (sum(abs(row[1] - other[1]) for other in group), -row[0]))
    return dict(result, axial_z_m=depth, measurement_tick_us=tick, status=status, reason=reason)


def update_zone_evidence(previous, tick_us, observations):
    """Incorporate one unique exposure and return JSON-safe evidence and selections.

    The caller owns session/pose identity and supplies only native status-qualified
    axial ranges. Missing zones carry no information. Previous evidence is immutable.
    """
    if type(tick_us) is not int or tick_us < 0:
        raise ValueError("invalid_stationary_range_tick")
    old_tick = previous.get("last_tick_us", -1)
    history = dict(previous.get("zones", {}))
    if tick_us > old_tick:
        for key, depth in observations.items():
            zone = str(key)
            if (zone not in _ZONE_IDS or type(depth) not in (int, float)
                    or not math.isfinite(depth) or not .02 <= depth <= 4.1):
                raise ValueError("invalid_stationary_zone_range")
            history[zone] = [*history.get(zone, ())[-(MAX_SAMPLES - 1):], [tick_us, depth]]
    state = dict(last_tick_us=max(old_tick, tick_us), zones=history)
    return state, {zone: _selection(samples) for zone, samples in history.items()}
