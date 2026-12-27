"""Evidence for both sides of a delegation. No action selection or completion policy."""
from copy import deepcopy


def join(row, receipt):
    if (not receipt or row.get("action") != "phone" or not row.get("operation")
            or row["operation"] != receipt.get("operation")):
        return
    evidence = row.setdefault("deviceEvidence", {})
    evidence.update({k: deepcopy(receipt[k]) for k in
                     ("receiptAt", "observedAt", "at", "before", "after", "changed", "status", "observation")
                     if k in receipt})
    if receipt.get("status") == "post-input change observed" or receipt.get("confidence") == "observed change":
        row["effect"] = "post-input change observed"


def observe_device(mind, event):
    """Retain the observation after the device and short event ring move on."""
    goal = mind.get("novaGoal") or {}
    op = event.get("operation")
    if op and any(r.get("operation") == op for r in goal.get("recent", [])):
        goal["evidenceVersion"] = goal.get("evidenceVersion", 0) + 1
    for row in goal.get("recent", []):
        old = row.get("effect")
        join(row, event)
        if old != row.get("effect"):
            counts = goal.setdefault("measurements", {})
            if counts.get(old):
                counts[old] -= 1
                if not counts[old]:
                    del counts[old]
            counts[row["effect"]] = counts.get(row["effect"], 0) + 1
    join(mind.get("lastMotorResult", {}), event)
    join((goal.get("priorWork") or {}).get("latest", {}), event)


def record(mind, row):
    """Group consecutive operations by real capability and target across yields.

    Parameter bounds describe variation, never equivalence. Store the closed
    prefix and leave the last operation open for its native observation.
    """
    previous = mind.get("lastMotorResult")
    run = mind.get("motorRun")
    if run and previous and all(run.get(k) == row.get(k) for k in ("action", "target")):
        _accumulate(run, previous)
    else:
        mind["motorRun"] = dict(action=row["action"], target=row.get("target"),
                                operations=0, effects={}, firstGoal=row.get("goalId"))
    mind["lastMotorResult"] = deepcopy(row)


def _accumulate(run, row):
    run["operations"] += 1
    effect = row.get("effect", "unknown")
    counts = run["effects"]
    counts[effect] = counts.get(effect, 0) + 1
    if row.get("confidence") == "input accepted":
        run["accepted"] = run.get("accepted", 0) + 1
    for key, value in (row.get("parameters") or {}).items():
        if type(value) in (int, float):
            bounds = run.setdefault("parameterRanges", {}).setdefault(key, [value, value])
            bounds[:] = min(bounds[0], value), max(bounds[1], value)
    evidence = row.get("deviceEvidence") or {}
    before, after = evidence.get("before") or {}, evidence.get("after") or {}
    if before.get("package") and after.get("package"):
        field = "sameForeground" if before["package"] == after["package"] else "differentForeground"
        run[field] = run.get(field, 0) + 1


def view(mind, device=None):
    last = deepcopy(mind.get("lastMotorResult"))
    if not last or not mind.get("motorRun"):
        return {}
    join(last, (device or {}).get("lastReceipt"))
    run = deepcopy(mind["motorRun"])
    _accumulate(run, last)
    run["spansGoals"] = run.pop("firstGoal") != (mind.get("novaGoal") or {}).get("id")
    run["meaning"] = ("Consecutive delegated operations using this action and target, possibly with different inputs. "
                      "Changes may be incidental. Compare with the desired outcome and current scene.")
    return dict(method=run, last=last)
