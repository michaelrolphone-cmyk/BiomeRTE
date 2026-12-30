"""Evidence for both sides of a delegation. No action selection or completion policy."""
from copy import deepcopy


def join(row, receipt):
    if (not receipt or row.get("action") != "phone" or not row.get("operation")
            or row["operation"] != receipt.get("operation")):
        return
    evidence = row.setdefault("deviceEvidence", {})
    evidence.update({k: deepcopy(receipt[k]) for k in
                     ("receiptAt", "observedAt", "at", "before", "after", "changed", "status", "observation", "visualComparison")
                     if k in receipt})
    from resident_experience import affordance_delta
    affordances=affordance_delta(receipt)
    if affordances:evidence["affordanceChanges"]=affordances
    # Old bridge logs can include a linked later screen despite an explicit
    # rejection or uncertainty. Retain the observation without crediting it.
    if (row.get("executed", True) is True and row.get("confidence") == "input accepted"
            and (receipt.get("status") == "post-input change observed" or receipt.get("confidence") == "observed change")):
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


def _selection_run(previous, run, row):
    # A rejected choice is evidence about an attempted method, not evidence
    # that a motor command ran. Generic yields are tracked separately and do
    # not erase the preceding rejected method or manufacture an action.
    if row.get("executed") is not False or not isinstance(row.get("action"), str):
        return previous, run
    same = run and previous and all(run.get(k) == row.get(k) for k in ("action", "target"))
    if not same:
        run = dict(action=row["action"], target=row.get("target"), attempts=0,
                   statuses={}, firstGoal=row.get("goalId"), firstAt=row.get("at"), spansGoals=False)
    run["attempts"] += 1
    status = row.get("status", "unspecified")
    run["statuses"][status] = run["statuses"].get(status, 0) + 1
    if run.get("firstGoal") and row.get("goalId") and row["goalId"] != run["firstGoal"]:
        run["spansGoals"] = True
    run["lastAt"] = row.get("at")
    return deepcopy(row), run


def _selection_history(mind):
    previous = deepcopy(mind.get("lastRejectedMotorChoice"))
    run = deepcopy(mind.get("motorSelectionRun"))
    if not previous and not run:
        # Existing deployments may have only a rolling recent goal excerpt.
        # Recover exactly that surviving evidence without implying that it
        # represents the entire historic undertaking.
        goal = mind.get("novaGoal") or {}
        for original in goal.get("recent", ()):
            if original.get("operation"):
                continue
            row = dict(original, goalId=original.get("goalId") or goal.get("id"))
            previous, run = _selection_run(previous, run, row)
        if run:
            run["priorCoverage"] = "Surviving recent goal excerpt; earlier full receipts remain in the experience journal."
    return previous, run


def record_selection(mind, row):
    if row.get("executed") is not False or not isinstance(row.get("action"), str):
        return
    previous, run = _selection_history(mind)
    previous, run = _selection_run(previous, run, row)
    mind["lastRejectedMotorChoice"], mind["motorSelectionRun"] = previous, run


def view(mind, device=None):
    result = {}
    last = deepcopy(mind.get("lastMotorResult"))
    if last and mind.get("motorRun"):
        # Recover surviving exact operation evidence, never use a different current display.
        for receipt in mind.get("observations", []):
            if receipt.get("kind")=="device observation" and receipt.get("operation")==last.get("operation"):
                join(last, receipt)
        join(last, (device or {}).get("lastReceipt"))
        run = deepcopy(mind["motorRun"])
        _accumulate(run, last)
        run["spansGoals"] = run.pop("firstGoal") != (mind.get("novaGoal") or {}).get("id")
        run["meaning"] = ("Consecutive delegated operations using this action and target, possibly with different inputs. "
                          "Changes may be incidental. Compare with the desired outcome and current scene.")
        result.update(method=run, last=last)
    rejected, selection = _selection_history(mind)
    if rejected and selection:
        selection.pop("firstGoal", None)
        selection["meaning"] = ("Rejected choices of this action and target across revisions. "
                                "These are not dispatched operations, movement, contact or achievement. "
                                "The most recent reason belongs to its recorded source (native constraint or selection report), not proof of contact. Reassess current conditions.")
        if last:
            selection["lastDispatchedOperationAt"] = last.get("at")
        result.update(selectionMethod=selection, lastRejectedChoice=rejected)
    return result
