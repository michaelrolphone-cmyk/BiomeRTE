"""Small, typed projections for independent motor choices. No action policy."""
import math

import resident_phone


_SIDES = ("left", "right")
_CONTACTS = (
    "measured-grasp", "measured-touch", "transfer-obstructed", "obstructed",
    "contact-missed", "contact-unverified", "not-observed", "lost-contact",
    "integration-rejected", "no measured effect", "held", "released", "moved",
    "carried", "missed", "out-of-reach", "wrong-contact", "unrequested-contact",
    "unknown",
)
_TESTS = ("no-hand-measurement", "pads-not-opposed", "arm-obstructed",
          "cloth-outside-opposing-pads", "hand-outside-cloth-grip", "contact-established")


def current_holds(state):
    """Registered possession at capture time. An empty list makes no reach claim."""
    result = {side: [] for side in _SIDES}
    if resident_phone.held(state):
        result["left"].append("phone")
    hand = (state.get("fabricHold") or {}).get("hand")
    if hand in _SIDES:
        result[hand].append("fabric")
    shop = state.get("textiles") or {}
    for side, grip in shop.get("holds", {}).items():
        if side in _SIDES and grip:
            tool = any(t["id"] == grip["id"] for t in shop.get("tools", []))
            result[side].append("tool" if tool else "textile")
    return result


def _numbers(source, *keys):
    return {k: source[k] for k in keys if type(source.get(k)) in (int, float)
            and math.isfinite(source[k])}


def _hand_reading(source):
    # Native rigid contacts use gapM. Textile pad measurements are in metres.
    result = _numbers(source, "gapM", "seatGapM", "distance", "padGap")
    if source.get("hand") in _SIDES:
        result["hand"] = source["hand"]
    if type(source.get("opposed")) is bool:
        result["opposed"] = source["opposed"]
    if source.get("obstruction"):
        result["obstructed"] = True
    return result


def prior_contact(row):
    """Keep plans, actual travel and contact distinct. Never relay error prose.

    The renderer's closest sample can precede a loss of support. Only the last
    sample describes final contact, and only an explicit grip field can report
    possession. A moved material point by itself establishes neither.
    """
    physical = row.get("physical") or {}
    diagnostic = row.get("fabricContact") or {}
    last = diagnostic.get("last") or {}
    if not diagnostic and not any(k in physical for k in ("contact", "approach", "grip")):
        return {}
    result = _numbers(physical, "travelM", "materialDisplacementM", "objectDisplacementM")
    if physical.get("movement") in ("performed", "not-started", "no root travel"):
        result["movement"] = physical["movement"]
    if physical.get("contact") in _CONTACTS:
        result["contact"] = physical["contact"]
    if physical.get("hand") in _SIDES:
        result["hand"] = physical["hand"]
    approach = physical.get("approach") or {}
    if approach.get("status") in ("obstructed", "unreachable", "in-place", "posture-limited",
                                  "planned", "release"):
        result["approach"] = approach["status"]
    if approach.get("obstruction") or physical.get("obstruction"):
        result["obstructed"] = True
    if physical.get("gripState") in ("held", "released"):
        result["gripState"] = physical["gripState"]
    if "grip" in physical and physical["grip"] is None:
        result["gripObserved"] = False
    elif isinstance(physical.get("grip"), dict) and physical["grip"].get("hand") in _SIDES:
        result["gripObserved"] = True
    if last.get("contactTest") in _TESTS:
        result["contactTest"] = last["contactTest"]
    result.update(_numbers(last, "targetDriftMm", "padToClothMm", "handToClothMm"))
    hands = physical.get("hands") or []
    reading = physical.get("reading") or diagnostic.get("reading")
    if isinstance(reading, dict):
        hands = [*hands, reading]
    readings = [_hand_reading(r) for r in hands if isinstance(r, dict)]
    if any(readings):
        result["hands"] = [r for r in readings if r]
    return result
