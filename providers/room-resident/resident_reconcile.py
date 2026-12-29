"""A same-delegation receipt may warrant one fresh decision before dispatch.

Use explicit relationships only. No text matching, claim validation, new
worker instructions, or durable state. Both calls retain the same thought ID.
"""


def _relation(observation, proposal):
    operation = proposal.get("operation", proposal)
    if not isinstance(operation, dict) or operation.get("action") not in ("room_message", "text", "think"):
        return None
    goal = observation["novaGoal"]
    intention = proposal.get("intention")
    same = (isinstance(intention, dict) and not intention.get("new")
            and intention.get("id") and intention["id"] == goal.get("intentionId"))
    edit = proposal.get("novaGoal")
    if isinstance(edit, dict):
        # Let an explicit stop or change of subject take effect promptly.
        if edit.get("state") in ("paused", "ended") or edit.get("change") == "replace":
            return None
        if "goal" in edit and edit["goal"] != goal.get("goal") and not (same or edit.get("change") == "revise"):
            return None
        if any(key in edit for key in ("goal", "guidance", "state")):
            return "delegation edit"
    if operation["action"] == "think":
        return None
    if same:
        return "same intention"
    refs = operation.get("replyToMessageIds")
    if not isinstance(refs, list):
        return None
    ids = {i for i in refs if type(i) is int}
    if ids.intersection(goal.get("sourceMessageIds", ())):
        return "delegation source"
    # A draft can refer back to the Room announcement issued with this
    # delegation. This connects the subject but does not make our own
    # message an incoming reply target. Room validation is unchanged.
    mind = observation.get("residentMind") or {}
    original = mind.get("novaGoal") or {}
    if original.get("id") == goal["id"] and original.get("thoughtId"):
        for decision in reversed(mind.get("decisions", ())):
            if decision.get("id") == original["thoughtId"] and decision.get("action") == "text":
                receipt = decision.get("feedback")
                if isinstance(receipt, dict) and receipt.get("ok") and receipt.get("transport") == "room-direct":
                    if receipt.get("messageId") in ids:
                        return "delegation announcement"
                    if ids.intersection(receipt.get("replyToMessageIds", ())):
                        return "same Room thread"
    return None


def changed(observation, proposal, world):
    """Compare the admitted snapshot with just the live receipt counters."""
    before = observation.get("novaGoal") or {}
    if observation.get("sleepWindow") or not before.get("id"):
        return None
    relation = _relation(observation, proposal)
    if not relation:
        return None
    with world.lock:
        live = (world.s.get("residentMind") or {}).get("novaGoal") or {}
        if any(before.get(k) != live.get(k) for k in ("id", "revision", "editVersion")):
            return None
        # Worker activity, in-flight dispatch, review timers and unrelated
        # scene updates cannot trigger reconsideration. evidenceVersion
        # advances only on an operation-linked Android observation.
        outcomes = before.get("outcomes", 0)
        version = before.get("evidenceVersion", 0)
        if live.get("outcomes", 0) <= outcomes and live.get("evidenceVersion", 0) <= version:
            return None
        return dict(source="SenseNova", relation=relation, goalId=before["id"],
                    previousOutcomes=outcomes, previousEvidenceVersion=version)


def annotate(context, change):
    # Admission can wait for cache. Never transfer an old goal's evidence to
    # a new one, or inject an unsent claim into correspondence or memory.
    if (context.get("novaGoal") or {}).get("id") == change["goalId"]:
        context["freshEvidence"] = dict(change, meaning=(
            "New evidence arrived during this thought. No proposal from this thought has been applied. "
            "Decide afresh from the current observations and the worker's actual result. "
            "You can keep your course, change direction or move on."))
