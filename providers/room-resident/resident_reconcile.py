"""An observed receipt or concurrent goal edit may warrant one fresh decision.

Use explicit relationships only. No text matching, claim validation, automatic
worker instructions or dispatch. Both calls retain the same thought ID.
"""


def goal_identity(goal):
    goal=goal or {}
    return dict(id=goal.get('id'),revision=goal.get('revision',0),editVersion=goal.get('editVersion',0))


def current_goal(world):
    return (world.s.get('residentMind') or {}).get('novaGoal') or {}


def dispatch_current(observation, world):
    """Refresh only a superseded goal identity/edit, not every motor update.

    Called at the existing admission boundary under the world lock. Does not
    wait for another lane or prevent work on a live goal.
    """
    return (observation.get('sleepWindow') or
            goal_identity(observation.get('novaGoal'))==goal_identity(current_goal(world)))


def explicit_delegation(proposal):
    operation=proposal.get('operation',proposal)
    if isinstance(operation,dict) and operation.get('action')=='delegate':
        edit=operation.get('delegation')
        other=proposal.get('novaGoal')
        if edit is None:
            edit=other
        elif other is not None and other!=edit:
            return None  # The existing decoder will reject conflicting edits.
        if isinstance(edit,dict) and edit:
            return edit
    return None


def proposal_view(edit):
    """A model-authored alternative, not observed state or a pending command."""
    if not isinstance(edit,dict):
        return {}
    # Keep just the typed intended result and authored coordination context.
    # Predictions, text fields, private reasoning and motor parameters are not
    # copied into the active decision as if they were independent observations.
    return {k:edit[k] for k in ('goal','objective','targetPackage','state','change','guidance','milestoneId')
            if isinstance(edit.get(k),str)}


def conflict(observation, live):
    before=observation.get('novaGoal') or {}
    if goal_identity(before)!=goal_identity(live):
        return 'goal changed'
    if any(before.get(k,0 if k in ('outcomes','evidenceVersion') else None)!=live.get(k,0 if k in ('outcomes','evidenceVersion') else None)
           for k in ('outcomes','evidenceVersion','inFlight','concurrentOperations','state')):
        return 'progress changed'
    return None


def delegation_conflict(observation, live, edit):
    """Mirror the existing compare-and-swap rejection for an explicit edit.

    The first-class decoder defaults its state to active. A same-goal
    pause/end or explicit replace that CAS already permits should not be
    delayed by an unnecessary reconsideration. An obsolete identity always
    needs a fresh choice.
    """
    before=observation.get('novaGoal') or {}
    a,b=goal_identity(before),goal_identity(live)
    if (a['id'],a['revision'])!=(b['id'],b['revision']):
        return 'goal changed'
    if edit.get('state','active') in ('paused','ended'):
        return None
    if a['editVersion']!=b['editVersion']:
        return 'goal changed'
    if edit.get('change')!='replace' and conflict(observation,live):
        return 'progress changed'
    return None


def unapplied(edit, observation, live, reason, ticket):
    change=conflict(observation,live)
    proposal=proposal_view(edit)
    # A current admitted field request can defer a new direction even if
    # no evidence counter changed during this thought. Keep the exact local
    # alternative, tied to the dependency, rather than mislabel it stale.
    deferred=live.get("deferredFieldDirection") or {}
    if (deferred.get("thoughtId")==ticket and deferred.get("executed") is False
            and deferred.get("dependencyOperation")):
        return dict(deferred,conflict="field operation unresolved",receipt=reason)
    strategy=live.get("deferredStrategyDirection") or {}
    if strategy.get("thoughtId")==ticket and strategy.get("executed") is False:
        import resident_nova
        return dict(resident_nova.public_strategy_direction(strategy),
                    conflict="field operation unresolved" if strategy.get("fieldOperation") else "native operation unresolved",receipt=reason)
    if not change or not proposal:
        return None
    return dict(thoughtId=ticket,observedGoal=goal_identity(observation.get('novaGoal')),
                currentGoal=goal_identity(live),conflict=change,proposal=proposal,receipt=reason,
                executed=False,meaning='Unapplied model proposal; reconsider against current observations. Not an instruction or a fact.')


def _relation(observation, proposal):
    operation = proposal.get("operation", proposal)
    if not isinstance(operation, dict):
        return None
    if explicit_delegation(proposal):
        return "delegation proposal"
    if operation.get("action") not in ("room_message", "text", "think"):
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


def _same_intention(proposal,live):
    value=proposal.get("intention")
    return (not isinstance(value,dict) or
            (not value.get("new") and value.get("id") in (None,live.get("intentionId"))))


def changed(observation, proposal, world):
    """Compare the admitted snapshot with just the live receipt counters."""
    before = observation.get("novaGoal") or {}
    if observation.get("sleepWindow"):
        return None
    explicit=explicit_delegation(proposal)
    if not before.get("id") and not explicit:
        return None
    relation = _relation(observation, proposal)
    if not relation:
        return None
    with world.lock:
        live = current_goal(world)
        if explicit:
            # The current field operation has an actual unresolved receipt.
            # Re-inference before that receipt cannot settle the dependency.
            # Apply will retain this alternative only if the same goal/edit
            # identity still owns the transaction; otherwise the CAS applies.
            import resident_nova
            if (goal_identity(before)==goal_identity(live)
                    and resident_nova.field_direction_dependency(world,explicit)):
                return None
            # A first-class delegate uses the same optional, single fresh
            # reconsideration path even across goal IDs. The old proposal is
            # never applied and the current goal remains authoritative.
            if _same_intention(proposal,live) and resident_nova.strategic_direction_current(world,observation,explicit):
                # Another long inference would chase routine progress.
                return None
            why=delegation_conflict(observation,live,explicit)
            if not why:
                return None
            return dict(source="Quinn/Nova coordination",relation=relation,goalId=live.get('id'),
                        observedGoal=goal_identity(before),currentGoal=goal_identity(live),
                        conflict=why,unappliedProposal=proposal_view(explicit),
                        previousOutcomes=before.get('outcomes',0),
                        previousEvidenceVersion=before.get('evidenceVersion',0))
        if goal_identity(before)!=goal_identity(live):
            return None
        import resident_nova
        if _same_intention(proposal,live) and resident_nova.strategic_direction_current(world,observation,proposal.get("novaGoal")):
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
    if change.get('relation')=='delegation proposal':
        # The actual goal/receipt remains in the rebuilt snapshot. An earlier
        # idea is offered solely as an unapplied alternative from this thought.
        # If the current goal advanced again, say so; do not transplant old
        # operation evidence or silently select the proposal.
        context['freshEvidence']=dict(change,latestGoal=goal_identity(context.get('novaGoal')),
            meaning=('The previous delegation proposal was not applied. Current goal and observed outcome '
                     'remain authoritative. Consider the unapplied alternative, revise it, keep the current '
                     'direction or move on. It is not a current world fact or an instruction.'))
        return
    if (context.get("novaGoal") or {}).get("id") == change["goalId"]:
        context["freshEvidence"] = dict(change, meaning=(
            "New evidence arrived during this thought. No proposal from this thought has been applied. "
            "Decide afresh from the current observations and the worker's actual result. "
            "You can keep your course, change direction or move on."))
