"""Resident-owned, asynchronous physical goals. No rental, planning or action policy.

The world lock serializes goal changes and native motion commits. Remote inference
uses an immutable snapshot outside that lock. A changed goal invalidates unfinished
proposals, never rewrites the history of an already committed movement.
"""
from copy import deepcopy
import threading
import time
import uuid

import resident_experience as history
import resident_motor_feedback
import resident_phone
import resident_sleep
import resident_progress
import resident_field
import resident_delegation as delegation

# Reporting cadence only. Neither value limits work or requires a response.
REVIEW_EVERY = 4
REVIEW_SECONDS = 60


def schema():
    return {
        "type": "object", "additionalProperties": False,
        "description": ("Optional change to independent work. Omit while it proceeds. "
                        "Share a larger outcome and an optional intermediate objective, not a sequence of taps. "
                        "If changing the approach to the same undertaking, keep its goal and edit objective/guidance, or explicitly revise its wording. "
                        "Only replace when choosing a different undertaking. Private notes and reasoning remain local."),
        "properties": {
            "goal": {"type": "string", "description": "Self-contained larger physical or Android outcome. Include relevant constraints. The worker cannot see your reply. If the undertaking continues, omit goal and supply objective (and the current goalId); a different larger goal may replace the undertaking. Leave method to the worker."},
            "goalId": {"type":"string","description":"Optional exact current novaGoal.id if editing that same undertaking; retains its identity, source links and existing outcomes. Do not copy an old ID for a different undertaking."},
            "guidance": {"type": "string", "description": "Context or correction for the next choice. Omit goal to retain it. Empty clears."},
            "sourceMessageIds": {"type":"array","items":{"type":"integer","minimum":1},"description":"Optional actual Room input IDs that inform this undertaking; local source links only, not new permission or remote text."},
            **delegation.schema_fields(),
            "fieldPurpose": {"type": "string", "description": "Optional local context for text SenseNova may ask you to draft. No navigation or submission."},
            "audience": {"type": "string", "description": "Intended reader or destination for a requested draft, if known. Local only."},
            "change": {"type": "string", "enum": ["revise", "replace"],
                       "description": "Revise: retain the same undertaking and its source links even if goal wording changes. Replace: explicitly choose a different undertaking, including cancelling an unresolved field handoff. While a field request awaits its receipt, a new direction is deferred. A same-authority prospective strategy is applied after its actual receipt; other alternatives remain available for reconsideration. An objective/guidance-only edit normally needs neither."},
            "reason": {"type": "string", "description": "Local rationale for changing course, such as new evidence."},
            "expectedEffect": {"type": "string", "description": "Your prediction for comparison locally."},
            "state": {"type": "string", "enum": ["active", "paused", "ended"],
                      "description": "Change only. Active starts or resumes physical work and may cause another attempt. Omit to leave work alone."},
            "reviewEvery": {"type": "integer", "minimum": 1, "description": "Report after this many outcomes."},
            "reviewSeconds": {"type": "integer", "minimum": 1, "description": "Also report outstanding results at this interval."},
        }
    }


def _goal(world):
    return world.s.get("residentMind", {}).get("novaGoal") or {}


def _pending(owner, *, prior=False):
    """Read existing single-operation checkpoints and overlapping receipts."""
    first = owner.get("priorMotorPending" if prior else "pendingOperation")
    return ([first] if first else []) + owner.get("priorConcurrentOperations" if prior else "concurrentOperations", [])


def _set_pending(owner, rows, *, prior=False):
    # Keep the original scalar fields for old readers. Never let admitting
    # a second resource replace the physical operation awaiting a receipt.
    key = "priorMotorPending" if prior else "pendingOperation"
    extra = "priorConcurrentOperations" if prior else "concurrentOperations"
    if rows:
        owner[key] = rows[0]
    else:
        owner.pop(key, None)
    if len(rows)>1:
        owner[extra] = rows[1:]
    else:
        owner.pop(extra, None)
    if not prior:
        if rows:
            owner["inFlight"] = rows[0]["operation"]
        else:
            owner.pop("inFlight", None)


FIELD_DIRECTION_DEFERRED = "Physical direction deferred until the existing field operation has a receipt."


def _field_dependency(world, goal):
    """Only an actual current pending editor operation owns this dependency."""
    if goal.get("state")!="active" or not goal.get("id"):
        return None
    rows={r.get("operation"):r for r in _pending(goal)
          if r.get("operation") and r.get("goalId")==goal["id"]
          and r.get("goalRevision")==goal["revision"]}
    if not rows:
        return None
    mind=world.s.get("residentMind") or {}
    author=mind.get("fieldAuthor") or {}
    candidates=[(author,"awaiting authorship")]
    for key in ("activity","residentPendingAndroid"):
        candidate=world.s.get(key) or {}
        if (candidate.get("novaOrigin") or {}).get("fieldEdit"):
            candidates.append((candidate,"awaiting native field readback"))
    for pending,phase in candidates:
        ident=pending.get("id")
        origin=pending.get("novaOrigin") or {}
        if (ident in rows and origin.get("goalId")==goal["id"]
                and origin.get("goalRevision")==goal["revision"]
                and origin.get("editVersion",0)==goal.get("editVersion",0)):
            if phase=="awaiting authorship":
                if pending.get("action")!="author_field" or rows[ident].get("action")!="author_field":
                    continue
            elif (origin.get("fieldEdit") or {}).get("operation")!=ident:
                continue
            return dict(operation=ident, phase=phase)
    return None


def _owned_native_android(world, goal):
    """The same delegated native phone operation still owns its receipt."""
    if goal.get("state") != "active" or not goal.get("id"):
        return None
    rows={r.get("operation"):r for r in _pending(goal)
          if r.get("operation") and r.get("action")=="phone"
          and r.get("goalId")==goal["id"] and r.get("goalRevision")==goal["revision"]}
    for key in ("activity","residentPendingAndroid"):
        candidate=world.s.get(key) or {}
        origin=candidate.get("novaOrigin") or {}
        ident=candidate.get("id")
        if (candidate.get("action")=="phone" and ident in rows
                and origin.get("goalId")==goal["id"]
                and origin.get("goalRevision")==goal["revision"]
                and origin.get("editVersion",0)==goal.get("editVersion",0)):
            field=(origin.get("fieldEdit") or {}).get("operation")==ident
            return dict(operation=ident,phase="awaiting native field readback" if field
                        else "awaiting native Android receipt")
    return None


def field_direction_dependency(world, update, intention=None):
    """A proposal is not a cancellation of an admitted editor transaction.

    Do not infer whether two sentences describe the same undertaking. An
    explicit replace or stop remains a real direction change. The ordinary
    goal/edit CAS and actual editor verification remain authoritative.
    """
    if (not isinstance(update,dict) or update.get("change")=="replace"
            or update.get("state") in ("paused","ended")):
        return None
    goal=_goal(world)
    if update.get("goalId") and update["goalId"]!=goal.get("id"):
        return None
    changed=False
    for key in ("goal","objective","guidance","fieldPurpose","audience",
                "targetPackage","milestoneId","proceduralGuidance","expectedEffect","state"):
        supplied=update.get(key)
        if isinstance(supplied,str):
            value=supplied if key=="expectedEffect" else supplied.strip()
            if value!=(goal.get(key) or ""):
                changed=True
    for key in ("sourceMessageIds","knowledgeRefs"):
        if isinstance(update.get(key),list) and update[key]!=(goal.get(key) or []):
            changed=True
    for key in ("reviewEvery","reviewSeconds"):
        if type(update.get(key)) is int and update[key]>0 and update[key]!=goal.get(key):
            changed=True
    if (intention and goal.get("intentionId") and intention!=goal["intentionId"]
            and ("goal" in update or update.get("milestoneId"))):
        # An explicitly selected different existing intention already defines
        # a new undertaking in the ordinary goal identity semantics.
        return None
    return _field_dependency(world, goal) if changed else None


def _defer_field_direction(world, goal, update, observed, ticket, now, dependency):
    import resident_reconcile
    # Only a local alternative; the native worker's actual goal/edit version
    # and exact request stay unchanged. Older proposals remain in history.
    proposal=resident_reconcile.proposal_view(update)
    for key in ("fieldPurpose","audience","sourceMessageIds","knowledgeRefs","reviewEvery","reviewSeconds"):
        if key in update:
            proposal[key]=deepcopy(update[key])
    record=dict(thoughtId=ticket,at=now,currentGoal=resident_reconcile.goal_identity(goal),
                observedGoal=resident_reconcile.goal_identity(observed),dependencyOperation=dependency["operation"],
                phase=dependency["phase"],status="pending field outcome",proposal=proposal,executed=False,
                meaning="Unapplied direction. The admitted field operation continues unchanged. Reconsider this proposal alongside its actual terminal receipt; nothing is automatically applied.")
    # A later deferred edit of this exact operation replaces the earlier
    # alternative under the same existing goal/edit reconciliation. Do not
    # leave an older prospective strategy waiting to overwrite it.
    strategy=goal.get("deferredStrategyDirection") or {}
    if dependency["operation"] in strategy.get("dependencyOperations",()):
        goal.pop("deferredStrategyDirection",None)
    goal["deferredFieldDirection"]=record
    history.put(world.db,dict(kind="physical goal proposal deferred",eventId=ticket+":field-deferred",
        goalId=goal["id"],goalRevision=goal["revision"],**record))
    return FIELD_DIRECTION_DEFERRED


STRATEGY_DIRECTION_DEFERRED = "Physical strategy deferred until its current native operation has a receipt."


def strategic_direction_current(world, observation, update):
    """A prospective outcome may change amid routine observed receipts."""
    import resident_reconcile
    g = _goal(world)
    before = observation.get("novaGoal") or {}
    if (not isinstance(update,dict) or not g.get("id") or g.get("state")!="active"
            or before.get("state")!="active"
            or resident_reconcile.goal_identity(before)!=resident_reconcile.goal_identity(g)
            or update.get("state","active")!="active" or update.get("change")=="replace"
            or (update.get("goalId") and update["goalId"]!=g["id"])):
        return False
    # These typed fields describe an outcome, milestone or destination, not
    # the input coordinates or a claim about the current screen.
    if not any(isinstance(update.get(k),str) and update[k].strip()!=(g.get(k) or "")
               for k in ("goal","objective","targetPackage","milestoneId")):
        return False
    turns=observation.get("roomTurns")
    if not isinstance(turns,dict):
        return False
    for sender,key in (("owner","latestOwnerMessageId"),("coach","latestCoachMessageId")):
        if key not in turns or world.db.execute(
                "SELECT max(id) FROM messages WHERE sender=?",(sender,)).fetchone()[0]!=turns[key]:
            return False
    return True


def _strategy_dependencies(goal):
    # Already admitted operations, not a generic busy flag or screen age.
    return [r["operation"] for r in _pending(goal) if r.get("operation")
            and r.get("goalId")==goal.get("id") and r.get("goalRevision")==goal.get("revision")]


def _strategy_receipt_dependency(world,goal):
    # The native receipt may terminate before its matching paired observation.
    # Only the exact current delegated accepted operation can own this wait.
    evidence=getattr(getattr(world,"device",None),"action_evidence",None)
    receipt=(getattr(evidence,"current",None) or {})
    op=receipt.get("operation")
    if not op or receipt.get("status")!="input accepted; effect pending":
        return None
    if any(r.get("operation")==op and r.get("goalId")==goal.get("id")
           and r.get("goalRevision")==goal.get("revision")
           and r.get("editVersion")==goal.get("editVersion",0)
           and r.get("action")=="phone" and r.get("executed") is True
           and r.get("status")=="input-accepted" for r in goal.get("recent",())):
        return op
    return None


def _strategy_snapshot(observation, intention):
    # Store only original authority/version/citation information required to
    # reapply the selected typed direction. No old image or current-state claim.
    import resident_working_memory
    g=observation["novaGoal"]
    keys=("id","revision","editVersion","state","outcomes","inFlight","concurrentOperations",
          "evidenceVersion","intentionId")
    noted=(observation.get("residentMind") or {}).get("workingMemory",{}).get("intentions",{})
    ids={intention,g.get("intentionId")}
    versions={i:{"plan":{"version":(noted[i].get("plan") or {}).get("version")}}
              for i in ids if i and i in noted}
    return dict(novaGoal={k:deepcopy(g[k]) for k in keys if k in g},
                roomTurns={k:observation["roomTurns"][k] for k in ("latestOwnerMessageId","latestCoachMessageId")},
                inputEvents=list(resident_working_memory.source_events(observation).values()),
                residentMind={"workingMemory":{"intentions":versions}},transportNovaReview=None)


def public_strategy_direction(record):
    return {k:deepcopy(record[k]) for k in ("thoughtId","at","currentGoal","observedGoal",
            "dependencyOperations","fieldOperation","dependencyPhase","status","proposal","executed","meaning") if k in record}


def _defer_strategy_direction(world, goal, update, observation, ticket, now, intention, intent, *, field_dependency=None):
    import resident_reconcile
    pending=_strategy_dependencies(goal)
    linked=_strategy_receipt_dependency(world,goal)
    if linked and linked not in pending:pending.append(linked)
    if field_dependency and field_dependency["operation"] not in pending:
        pending.append(field_dependency["operation"])
    record=dict(thoughtId=ticket,at=now,currentGoal=resident_reconcile.goal_identity(goal),
        observedGoal=resident_reconcile.goal_identity(observation.get("novaGoal")),
        dependencyOperations=pending,status="pending native receipt",
        proposal=resident_reconcile.proposal_view(update),executed=False,
        meaning="Model-selected prospective direction. Current admitted native operations continue unchanged. Apply the direction only after their receipts, if the same goal, owner input and plan still govern.",
        edit=deepcopy(update),snapshot=_strategy_snapshot(observation,intention),intention=intention,intent=intent)
    if field_dependency:
        record.update(fieldOperation=field_dependency["operation"],dependencyPhase=field_dependency["phase"])
    # The newest valid model-selected prospective direction is now the
    # pending alternative; older field proposals remain in the journal.
    goal.pop("deferredFieldDirection",None)
    goal["deferredStrategyDirection"]=record
    history.put(world.db,dict(kind="physical strategy proposal deferred",eventId=ticket+":strategy-deferred",
                goalId=goal["id"],goalRevision=goal["revision"],**public_strategy_direction(record)))
    return STRATEGY_DIRECTION_DEFERRED


def _settle_strategy_direction(world, now):
    # Existing correlated observation boundary, before another motor choice.
    # Apply a previously model-selected goal edit, never a native input.
    g=_goal(world)
    record=g.get("deferredStrategyDirection")
    if not record:
        return None
    if _strategy_dependencies(g):
        return "awaiting current native strategy dependency"
    g.pop("deferredStrategyDirection",None)
    old_id,old_revision=g["id"],g["revision"]
    observation=record["snapshot"]
    update=record["edit"]
    if strategic_direction_current(world,observation,update):
        result=apply(world,update,observation,record["thoughtId"],now,
                     record.get("intention"),record.get("intent"),strategy_receipt_ready=True)
    else:
        result="Strategy authority changed since proposal; not applied."
    history.put(world.db,dict(kind="physical strategy proposal settled",
                at=now,goalId=old_id,goalRevision=old_revision,thoughtId=record["thoughtId"],
                dependencyOperations=record["dependencyOperations"],status=result,
                executed=False,meaning="Goal-edit receipt only, not a native action or outcome."))
    world.persist()
    return "strategy handoff settled"


def _scroll_feedback(mapping):
    # Native measured scroll identities survive in the action journal. Do not
    # infer a region from coincident endpoints or the current screen.
    if not isinstance(mapping, dict) or mapping.get("source") != "measured-scroll-region":
        return None
    keys = ("regionId", "fingerDirection", "regionBounds")
    return {k:deepcopy(mapping[k]) for k in keys} if all(k in mapping for k in keys) else None


def _restore_scroll_feedback(db, rows):
    """Recover only exact, previously recorded identities in the recent excerpt."""
    if db is None:
        return
    pending = {row["operation"]:row for row in rows
               if row.get("operation") and row.get("action")=="phone"
               and row.get("target")=="swipe" and row.get("localization")=="measured-scroll-region"
               and not row.get("scrollRegion")}
    if not pending:
        return
    import json
    keys = ["operation:"+op for op in pending]
    query = ("SELECT body FROM "+history.TABLE+" WHERE "+history.EPISODE_SQL
             +" IN ("+",".join("?" for _ in keys)+") ORDER BY seq")
    for (body,) in db.execute(query, keys):
        event = json.loads(body)
        row = pending.get(event.get("operation"))
        if (row is not None and event.get("kind")=="action result"
                and event.get("action")=="phone" and event.get("target")=="swipe"
                and all(event.get(k)==row.get(k) for k in ("goalId","goalRevision","parameters"))):
            region = _scroll_feedback(event.get("visualMapping"))
            if region:
                row["scrollRegion"] = region


def _results(mind, device=None, db=None):
    """Join late device evidence only by native operation ID, never by goal or timing."""
    g = mind.get("novaGoal") or {}
    rows = deepcopy(g.get("recent", []))
    receipts = {r["operation"]: r for r in mind.get("observations", [])
                if r.get("kind") == "device observation" and r.get("operation")}
    current = (device or {}).get("lastReceipt") or {}
    if current.get("operation"):
        receipts[current["operation"]] = current
    for row in rows:
        # Old checkpoints called an accepted input or unchanged endpoint
        # complete. Clarify these excerpts without rewriting the journal.
        if row.get("status")=="operation-complete":
            if row.get("confidence")=="input accepted":
                row["status"]="input-accepted"
            elif row.get("effect")=="unchanged":
                row.update(status="no-change-observed",observation="No change in measured physical state.")
        resident_progress.join(row, receipts.get(row.get("operation")))
    _restore_scroll_feedback(db, rows)
    return rows


def _uncertain(row):
    # A matching observation can itself say the result is unknown. Its
    # presence alone never upgrades evidence of execution or delivery.
    return bool(row and (row.get("status") == "outcome-unknown" or
                         ("executed" in row and row["executed"] is None)))


def _delivery_counts(goal, rows):
    """Count actual deliveries separately from the review cursor.

    A later revision can receive an old operation's terminal report. Count
    only matching origins, even if the two instructions have the same text.
    Never extrapolate from the bounded excerpt to the entire journal.
    """
    def belongs(row):
        return (goal.get("id") and row.get("goalId")==goal["id"]
                and goal.get("revision") is not None and row.get("goalRevision")==goal["revision"])
    result=dict(inputAccepted=0, physicalReceipt=0, notExecuted=0, executionUnknown=0,
                awaitingReceipt=sum(1 for r in _pending(goal) if belongs(r)))
    for row in rows:
        if not belongs(row):
            continue
        if row.get("executed") is False:
            result["notExecuted"]+=1
        elif row.get("status")=="operation-failed":
            result["failureReports"]=result.get("failureReports",0)+1
        elif row.get("operation") and row.get("executed") is True:
            result["inputAccepted" if row.get("action")=="phone" else "physicalReceipt"]+=1
        else:
            result["executionUnknown"]+=1
    result["scope"]="Current revision in recent records only. No count proves goal completion."
    return result


def _prior_result(row):
    """A past selection report must retain its source when the goal changes."""
    result = {k:deepcopy(row[k]) for k in
              ("operation", "goalId", "goalRevision", "action", "target", "at", "status", "effect",
               "confidence", "executed", "goalOutcome", "observationSource", "deviceEvidence",
               "intentionId", "milestoneId", "planVersion", "objective", "scrollRegion")
              if k in row}
    # Keep the original assertion in the journal, not as a fresh observation.
    if "observation" in row and row.get("observationSource") != "model selection report":
        result["observation"] = row["observation"]
    return result


def _coverage(g):
    # Legacy reportedThrough meant aggregate notification, not proof of
    # individual outcome delivery. Do not retroactively invent evidence.
    legacy=g.get("legacyAggregateThrough",g.get("reportedThrough",0) if "aggregateReportedThrough" not in g else 0)
    aggregate=g.get("aggregateReportedThrough",legacy)
    ranges=g.get("presentedOutcomeRanges",[])
    contiguous=ranges[0][1] if ranges and ranges[0][0]==1 else 0
    count=sum(b-a+1 for a,b in ranges)
    return aggregate,ranges,contiguous,count,legacy


def review_coverage(g):
    aggregate,ranges,contiguous,count,legacy=_coverage(g)
    result=dict(aggregateNoticeThrough=aggregate,detailPresentedThrough=contiguous,
                detailPresentedRanges=deepcopy(ranges),detailPresentedCount=count,
                unpresentedDetailCount=max(0,g.get("outcomes",0)-count),
                meaning="Aggregate notice and individual outcome presentation are separate. These receipts do not establish model attention, understanding or success.")
    if legacy:result["legacyAggregateThroughWithoutDetailReceipt"]=legacy
    if g.get("id"):result["historyLookup"]="goal:"+g["id"]+":0"
    return result


def _review_receipt(goal):
    review=goal.get("review") or {}
    through=review.get("through")
    if type(through) is not int or through<0:return None
    ident=goal.get("id")
    ordinals=sorted({row["ordinal"] for row in review.get("results",[]) if isinstance(row,dict)
                        and row.get("goalId") in (None,ident)
                        and type(row.get("ordinal")) is int and 0<row["ordinal"]<=through})
    return dict(goalId=ident,goalRevision=goal.get("revision",0),through=through,presentedOrdinals=ordinals)


def _merge_ranges(previous,ordinals):
    combined=sorted([tuple(r) for r in previous]+[(n,n) for n in ordinals])
    result=[]
    for first,last in combined:
        if result and first<=result[-1][1]+1:
            result[-1][1]=max(result[-1][1],last)
        else:result.append([first,last])
    return result


def view(mind, now, availability=None, device=None):
    g = mind.get("novaGoal") or {}
    result = dict(revision=g.get("revision", 0), worker=availability or "no worker observed",
                  meaning="Goal is the latest delegation. Intent and prediction are subjective. An input, "
                          "change, yield or model completion report alone cannot establish success. "
                          "Don't repeat a submission merely because confirmation is missing.")
    if not g:
        return result
    for k in ("id", "goal", "state", "expectedEffect", "reviewEvery", "reviewSeconds", "outcomes", "measurements",
              "updated", "intentionId", "inFlight", "pendingOperation", "concurrentOperations", "attentionEventId", "mapStatus",
              "originalIntent", "intentSource", "sourceMessageIds", "priorWork", "statusCounts", "fieldPurpose", "audience",
              "guidance", "reason", "editVersion", "evidenceVersion", "deferredFieldDirection", "strategyHandoff", *delegation.VIEW_FIELDS):
        if k in g:
            result[k] = deepcopy(g[k])
    deferred=result.get("deferredFieldDirection") or {}
    if g.get("deferredStrategyDirection"):
        strategy=public_strategy_direction(g["deferredStrategyDirection"])
        op=strategy.get("fieldOperation")
        row=next((p for p in _pending(g) if op and p.get("operation")==op),None)
        if row and row.get("status")=="awaiting field readback":
            strategy["dependencyPhase"]="awaiting native field readback"
        elif not row and op:
            terminal=next((p for p in reversed(g.get("recent",())) if p.get("operation")==op),None)
            if terminal and terminal.get("fieldResult"):
                strategy["dependencyPhase"]="terminal field receipt"
        result["deferredStrategyDirection"]=strategy
    if deferred.get("status")=="pending field outcome":
        pending_row=next((p for p in _pending(g) if p.get("operation")==deferred.get("dependencyOperation")),None)
        if pending_row and pending_row.get("status")=="awaiting field readback":
            deferred["phase"]="awaiting native field readback"
    aggregate,_,_,_,_=_coverage(g)
    pending = g["outcomes"] - aggregate
    if g.get("outcomes"):result["reviewCoverage"]=review_coverage(g)
    due = pending and (pending >= g["reviewEvery"] or now-g["lastReportAt"] >= g["reviewSeconds"]
                       or g["state"] != "active")
    rows = _results(mind, device)
    result["recentDelivery"] = _delivery_counts(g, rows)
    evidence = resident_progress.view(mind, device)
    if "method" in evidence:
        result["method"] = evidence["method"]
        if not any(r.get("operation") for r in rows):
            result["lastOperation"] = evidence["last"]
    if "selectionMethod" in evidence:
        result["selectionMethod"] = evidence["selectionMethod"]
        result["lastRejectedChoice"] = evidence["lastRejectedChoice"]
    if mind.get("priorMotorPending"):
        result["earlierOperationInFlight"] = deepcopy(mind["priorMotorPending"])
        if mind.get("priorConcurrentOperations"):
            result["otherEarlierOperationsInFlight"] = deepcopy(mind["priorConcurrentOperations"])
    if rows:
        result["latest"] = rows[-1]
        # An advisory yield must never erase the preceding actual operation.
        if not rows[-1].get("operation"):
            previous = next((r for r in reversed(rows) if r.get("operation")), None)
            if previous:
                result["lastOperation"] = previous
    # Summarize the evidential limit even when the full row moves to
    # a review or a later model assertion is the most recent event.
    # A declined choice with an action name is still not a dispatch. Keep
    # the preceding receipt and its uncertainty visible even after a yield.
    last = next((r for r in reversed(rows) if r.get("operation")), None)
    if not last and g.get("id") and (evidence.get("last") or {}).get("goalId") == g["id"]:
        last = evidence["last"]
    if not last:
        last = next((r for r in reversed(rows) if r.get("action")), None)
    if last:
        if last.get("operation"):
            result["operationLookup"] = "operation:" + str(last["operation"])
        if last.get("executed") is False:
            result["lastAttempt"] = "Did not execute. Consider what the obstacle changes about possible methods."
        elif last.get("status") == "operation-failed":
            result["lastAttempt"] = ("Android reported failure. Delivery is unconfirmed. Check the current screen before retrying."
                                     if last.get("action") == "phone" else "The native operation reported failure.")
        elif _uncertain(last):
            result["lastAttempt"] = ("Attempted. Execution and delivery are unknown. The effect may already have occurred. "
                                     "State the uncertainty when asked. Resuming the original goal risks a duplicate. "
                                     "To investigate, specify an observation without repeating the attempted action.")
        elif last.get("confidence") == "input accepted":
            result["lastAttempt"] = "Input accepted. Assess observed effects separately from the desired result."
        elif last.get("status") in ("no-change-observed", "effect-unverified"):
            result["lastAttempt"] = "No physical change established. The desired result remains unverified."
        if result.get("lastAttempt") and _scope(g, last) != "same delegation":
            result["lastAttempt"] = "Historical operation (" + _scope(g, last) + "). " + result["lastAttempt"]
    if due:
        batch = [r for r in rows if r["ordinal"] > aggregate]
        if any(r is result.get("lastOperation") for r in batch):
            result.pop("lastOperation")
        result["review"] = dict(through=g["outcomes"], newOutcomes=pending, results=batch,
                                earlierInHistory=pending-len(batch),
                                historyLookup="goal:"+g["id"]+":0",
                                meaning="Aggregate notice through this outcome; only listed details are presented. "
                                        "Earlier or omitted details remain locally recallable. Compare actual changes if useful.")
        result.pop("latest", None)
    return result


def apply(world, update, observation, ticket, now, intention=None, intent=None, *, strategy_receipt_ready=False):
    """Observe review delivery once. Only explicit resident edits change a goal."""
    g = _goal(world)
    observed = observation.get("novaGoal") or {}
    same = (observed.get("revision", 0) == g.get("revision", 0)
            and observed.get("id") == g.get("id"))
    if g and "aggregateReportedThrough" not in g:
        # Upgrade legacy aggregate-only watermark without declaring any
        # historical detail presented or changing the resident's goal.
        aggregate,_,_,_,legacy=_coverage(g)
        g.update(aggregateReportedThrough=aggregate,reportedThrough=0,
                 presentedOutcomeRanges=[],legacyAggregateThrough=legacy)
    receipt=observation.get("transportNovaReview",_review_receipt(observed))
    if (g and same and receipt and receipt.get("goalId")==g["id"] and
            receipt.get("goalRevision")==g["revision"] and
            type(receipt.get("through")) is int and 0<=receipt["through"]<=g["outcomes"]):
        aggregate,previous,_,_,legacy=_coverage(g)
        ordinals=[n for n in receipt.get("presentedOrdinals",[]) if type(n) is int and 0<n<=receipt["through"]]
        merged=_merge_ranges(previous,ordinals)
        new_aggregate=max(aggregate,receipt["through"])
        if new_aggregate!=aggregate or merged!=previous:
            detail_through=merged[0][1] if merged and merged[0][0]==1 else 0
            g.update(aggregateReportedThrough=new_aggregate,reportedThrough=detail_through,
                     presentedOutcomeRanges=merged,legacyAggregateThrough=legacy,lastReportAt=now)
            history.put(world.db,dict(kind="physical review presented",thoughtId=ticket,at=now,
                goalId=g["id"],goalRevision=g["revision"],through=detail_through,
                aggregateThrough=new_aggregate,presentedOrdinals=sorted(set(ordinals)),
                coverage=review_coverage(g)))
    if not isinstance(update, dict) or not update:
        return None
    if not same:
        return "A newer physical goal is in effect. This proposal was superseded."
    goal = update.get("goal", g.get("goal"))
    memory=world.s.get("residentMind",{}).get("workingMemory",{})
    records=memory.get("intentions",{})
    requested=update["milestoneId"].strip() if isinstance(update.get("milestoneId"),str) else None
    if requested:
        import resident_plan
        plan_id=intention or g.get("intentionId")
        if resident_plan.superseded(memory,plan_id,requested,observation,ticket):
            # A stale name cannot supply a different operation. An explicit
            # objective or stop still stands on its own without that link.
            if not update.get("objective") and update.get("state") not in ("paused","ended"):
                return "Milestone changed since observation. Reconsider with the current plan."
            requested=""
    # An explicit selection of a known milestone in an explicitly chosen
    # intention can provide its exact authored larger outcome. No guessed
    # owner task, hidden auto-advance or action when selection is omitted.
    if "goal" not in update and intention and intention!=g.get("intentionId") and requested:
        record=records.get(intention) or {}
        if resident_plan.resolve(record,requested):goal=record.get("description")
        elif g.get("intentionId"):goal=None
    if not isinstance(goal, str) or not goal.strip():
        return "No physical goal supplied. Existing state unchanged."
    goal = goal.strip()
    # Preserve explicit identity without guessing from similar words.
    changed = goal != g.get("goal")
    # A current exact ID is an explicit lineage link, never a text-similarity guess.
    named_goal = update.get("goalId")
    if named_goal and named_goal != g.get("id"):
        return "That goal identity is not current. Reconsider with the current undertaking."
    continuing = (update.get("change") == "revise" or
                  (named_goal and named_goal == g.get("id")) or
                  (intention and intention == g.get("intentionId") and update.get("change") != "replace"))
    # Different intentions can use identical wording and local milestone IDs.
    # Keep earlier dispatches and their pending receipts with their own goal.
    switching = bool(intention and g.get("intentionId") and intention!=g["intentionId"]
                     and (requested or "goal" in update))
    replacing = not g or update.get("change") == "replace" or switching or (changed and not continuing)
    strategy_handoff=None
    if g and update.get("state") not in ("paused", "ended"):
        if observed.get("editVersion", 0) != g.get("editVersion", 0):
            return "Newer guidance is in effect. This proposal was superseded."
        # A qualified prospective direction uses the same exact handoff for
        # an admitted field operation as for any other owned native operation.
        # Its authorship -> native insertion keeps the operation ID; neither
        # phase is cancelled. Other field edits keep the existing advisory
        # reconsideration behavior, with no automatic application.
        strategic=not switching and strategic_direction_current(world,observation,update)
        dependency=field_direction_dependency(world,update,intention)
        if dependency:
            if strategic:
                return _defer_strategy_direction(world,g,update,observation,ticket,now,intention,intent,
                                                 field_dependency=dependency)
            return _defer_field_direction(world,g,update,observed,ticket,now,dependency)
        # Prospective direction is not a stale input. Route the next real
        # choice through fresh observation and actual intervening receipts.
        if strategic and (_strategy_dependencies(g) or
                (not strategy_receipt_ready and _strategy_receipt_dependency(world,g))):
            return _defer_strategy_direction(world,g,update,observation,ticket,now,intention,intent)
        advanced=(observed.get("outcomes", 0) != g["outcomes"] or observed.get("inFlight") != g.get("inFlight")
                or observed.get("concurrentOperations") != g.get("concurrentOperations")
                or observed.get("evidenceVersion", 0) != g.get("evidenceVersion", 0))
        if (changed or any(k in update for k in ("guidance","fieldPurpose","audience","sourceMessageIds",*delegation.FIELDS)) or update.get("state") == "active") and (advanced or strategy_receipt_ready) and update.get("change") != "replace":
            if not strategic:
                return "Physical progress changed since observation. Reconsider with current evidence."
            # This authority is the current undertaking, not an implicit
            # replacement based on rewording. Explicit replacement or a
            # different intention still follows the existing identity rules.
            replacing=False
            strategy_handoff=dict(observedThrough=observed.get("outcomes",0),admittedThrough=g["outcomes"],
                 observedEvidenceVersion=observed.get("evidenceVersion",0),admittedEvidenceVersion=g.get("evidenceVersion",0),
                 meaning="Quinn chose this future direction before all of these later receipts. Use current observations and linked actual outcomes for the next choice; the strategy's premises are not verified facts.")

    state = update.get("state", "active" if replacing else g["state"])
    if state not in ("active", "paused", "ended", "yielded"):
        return "Invalid goal state"
    if not replacing and state == "active" and observed.get("state") != g.get("state") and "state" in update:
        return "Physical status changed since observation. The current status is available."
    new = dict(g) if not replacing else dict(id=uuid.uuid4().hex, outcomes=0, recent=[],
            reportedThrough=0, aggregateReportedThrough=0, presentedOutcomeRanges=[], legacyAggregateThrough=0,
            lastReportAt=now, reviewEvery=REVIEW_EVERY, reviewSeconds=REVIEW_SECONDS)
    new.update(goal=goal, state=state)
    if changed and g and not replacing:
        new["priorWork"] = {k:g[k] for k in ("id", "revision", "goal", "state", "objective") if k in g}
    # Exact explicitly linked message IDs, not a guessed current purpose.
    linked_sources=None
    source_quote=None
    if isinstance(update.get("sourceMessageIds"),list):
        from resident_working_memory import source_events
        sources=source_events(observation)
        linked_sources=[mid for mid in dict.fromkeys(i for i in update["sourceMessageIds"] if type(i) is int)
                        if mid in sources or mid in g.get("sourceMessageIds",[])]
        if linked_sources:
            quotes=[]
            for mid in linked_sources:
                row=world.db.execute("SELECT sender,body FROM messages WHERE id=?",(mid,)).fetchone()
                if row and row[0] in ("owner","coach"):quotes.append(row[1])
            if len(quotes)==len(linked_sources):source_quote="\n".join(quotes)
    if replacing:
        mind = world.s.get("residentMind", {})
        linked = mind.get("workingMemory", {}).get("intentions", {}).get(intention) or {}
        if intention:
            new["intentionId"] = intention
        if intention and intention == g.get("intentionId") and g.get("originalIntent") not in (None,"","delegate","think"):
            new.update({k:g[k] for k in ("originalIntent", "intentSource", "sourceMessageIds") if k in g})
        elif linked.get("description"):
            new.update(originalIntent=linked["description"], intentSource="resident intention",
                       sourceMessageIds=linked.get("sources", []))
        elif isinstance(intent, str) and intent.strip() and intent.strip() not in ("delegate","think"):
            new.update(originalIntent=intent.strip(), intentSource="resident decision")
        elif source_quote:
            new.update(originalIntent=source_quote,intentSource="explicit source message quotation")
        else:
            new.update(originalIntent=goal, intentSource="initial delegation")
        if g:
            if g.get("pendingOperation"):
                rows = _pending(mind, prior=True) + [dict(row, goalId=g["id"]) for row in _pending(g)]
                _set_pending(mind, rows, prior=True)
            previous = _results(mind, observation.get("androidOperation"))
            prior = dict(id=g["id"], goal=g["goal"], state=g["state"])
            if previous:
                prior["latest"] = _prior_result(previous[-1])
            new["priorWork"] = prior
    if changed:
        for key in ("guidance", "fieldPurpose", "audience", "expectedEffect",*delegation.VIEW_FIELDS):
            new.pop(key, None)
    for key in ("fieldPurpose", "audience"):
        if isinstance(update.get(key), str):
            if update[key].strip():
                new[key] = update[key].strip()
            else:
                new.pop(key, None)
    if isinstance(update.get("guidance"), str):
        advice = update["guidance"].strip()
        if advice:
            new["guidance"] = advice
        else:
            new.pop("guidance", None)
    if linked_sources is not None and (linked_sources or not update["sourceMessageIds"]):
        # A linked revision can cite additional sources without erasing its
        # earlier provenance. Explicit empty still means clear, and a new
        # undertaking does not inherit unrelated source links.
        new["sourceMessageIds"]=(list(dict.fromkeys([*(g.get("sourceMessageIds") or []), *linked_sources]))
                                 if linked_sources and not replacing else linked_sources)
        if source_quote and new.get("originalIntent") in (None,"delegate","think"):
            new.update(originalIntent=source_quote,intentSource="explicit source message quotation")
    delegation.update(new,update,world)
    if requested is not None or new.get("objective")!=g.get("objective"):
        # A newly authored independent objective cannot inherit the previous
        # milestone. An unresolved or cleared ID cannot keep its old outcome.
        if new.get("milestoneId") and "objective" not in update:new.pop("objective",None)
        for key in ("milestoneId","planVersion","unresolvedMilestoneId"):new.pop(key,None)
        if requested:
            # Explicitly attach a newly chosen plan to an unbound existing
            # delegation for future selections only; old receipts remain unbound.
            if not new.get("intentionId") and intention and resident_plan.resolve(records.get(intention),requested):
                new["intentionId"]=intention
                linked=records[intention]
                if new.get("originalIntent") in (None,"delegate","think"):
                    new.update(originalIntent=linked["description"],intentSource="resident intention")
            record=records.get(new.get("intentionId")) or {}
            resolved=resident_plan.resolve(record,requested)
            if resolved:
                item,version=resolved
                new.update(milestoneId=requested,planVersion=version)
                if "objective" not in update:new["objective"]=item["outcome"]
            else:new["unresolvedMilestoneId"]=requested
    objective_changed=new.get("objective")!=g.get("objective")
    milestone_changed=any(new.get(k)!=g.get(k) for k in ("milestoneId","planVersion"))
    destination_changed=new.get("targetPackage")!=g.get("targetPackage")
    if objective_changed or milestone_changed or destination_changed:new.pop("expectedEffect",None)
    if objective_changed and g and not replacing and not changed:
        new["priorWork"]={k:g[k] for k in ("id","revision","goal","state","objective") if k in g}
        new["priorWork"]["meaning"]="Earlier intended objective, not an observed result."
    if isinstance(update.get("expectedEffect"), str):
        new["expectedEffect"] = update["expectedEffect"]
    for key in ("reviewEvery", "reviewSeconds"):
        if type(update.get(key)) is int and update[key] > 0:
            new[key] = update[key]
    if new == g:
        return "Physical goal unchanged"
    # A subsequent accepted direction is authoritative; the previous unapplied
    # alternative and exact field outcome remain in the experience journal.
    new.pop("deferredFieldDirection",None)
    new.pop("deferredStrategyDirection",None)
    new.pop("strategyHandoff",None)
    if strategy_handoff:
        new["strategyHandoff"]=strategy_handoff
    if isinstance(update.get("reason"), str) and update["reason"].strip():
        new["reason"] = update["reason"].strip()
    else:
        new.pop("reason", None)
    # Advice affects the next perception, without invalidating a selection.
    # A different destination supersedes a selection still being inferred
    # against the old package, just as a different objective does.
    redirects = replacing or changed or objective_changed or milestone_changed or destination_changed or state != g.get("state")
    new.update(revision=g.get("revision", 0)+int(redirects),
               editVersion=g.get("editVersion", 0)+1, thoughtId=ticket, updated=now)
    if not redirects:
        # A selection outside the world lock still references this dict.
        g.clear()
        g.update(new)
        new = g
    world.s.setdefault("residentMind", {})["novaGoal"] = new
    history.put(world.db, dict(kind="resident physical goal", thoughtId=ticket, at=now, goalId=new["id"],
                goalRevision=new["revision"], intent=goal, originalIntent=new.get("originalIntent"),
                intentionId=new.get("intentionId"), expectedEffect=new.get("expectedEffect"), sourceMessageIds=new.get("sourceMessageIds"),
                previousGoalId=g.get("id"), outcome=state, guidance=new.get("guidance"),
                reason=new.get("reason"), editVersion=new["editVersion"], redirect=redirects,
                 **({"strategyHandoff":strategy_handoff} if strategy_handoff else {}),
                **{k:new[k] for k in delegation.VIEW_FIELDS if k in new}))
    return "Physical goal " + state


def _record(g, row):
    g["outcomes"] += 1
    # Preserve the distribution even if many operations finish before a
    # thought returns. No rating, reward, veto or goal status follows from it.
    counts = g.setdefault("measurements", {})
    key = row.get("effect") or row.get("confidence") or "no operation"
    counts[key] = counts.get(key, 0) + 1
    statuses = g.setdefault("statusCounts", {})
    status = row.get("status", "unspecified")
    statuses[status] = statuses.get(status, 0) + 1
    excerpt=dict(row,ordinal=g["outcomes"])
    if excerpt.get("interactionValidation"):
        from android.interaction_proof import summary
        excerpt["interactionValidation"]=summary(excerpt["interactionValidation"])
    g["recent"].append(excerpt)
    # The full trace lives in the indexed experience journal. Keep only a
    # compact rolling excerpt in the state serialized on every world tick.
    del g["recent"][:-8]
    return excerpt["ordinal"]


def started(world, activity, origin, now):
    """Called inside World.begin before the same SQLite commit as the motion."""
    import resident_working_memory as memory
    g = _goal(world)
    if origin.get("fieldEdit"):
        return resident_field.native_started(world, activity, origin)
    activity["novaOrigin"] = origin
    op = activity["id"]
    parameters = _parameters(activity)
    row = dict(operation=op, action=activity["action"], target=activity.get("target"),
               parameters=parameters, at=now, status="started, awaiting receipt")
    row.update({k:origin[k] for k in ("goalId","goalRevision","intentionId","milestoneId","planVersion")
                if k in origin})
    _set_pending(g, _pending(g)+[row])
    memory.link_operation(world.s["residentMind"], origin.get("intentionId"), op, origin["thoughtId"], activity["action"],origin=origin)
    history.put(world.db, dict(kind="decision and dispatch result", source="resident SenseNova",
                at=now, operation=op, action=activity["action"], target=activity.get("target"),
                intent=g["goal"], parameters=parameters, outcome="started", expectedEffect=g.get("expectedEffect"), interactionValidation=activity.get("interactionValidation"), **origin))


def _parameters(activity):
    # Keep the actual gesture, without copying composed text or URLs.
    data = activity.get("input") or {}
    result = {k:data[k] for k in ("x", "y", "x2", "y2", "package") if k in data}
    for key in ("x", "y", "z", "pitch", "yaw", "roll", "pressure", "seconds"):
        if type(activity.get(key)) in (int, float):
            result.setdefault(key, activity[key])
    contact=activity.get("fabricOperation") or activity.get("textileOperation") or activity
    for key in ("hand","uv","point","start","goal"):
        value=contact.get(key)
        if key=="hand" and value in ("left","right"):result[key]=value
        elif isinstance(value,(list,tuple)) and len(value) in (2,3) and all(type(x) in (float,int) for x in value):
            result[key]=list(value)
    destination = activity.get("destination")
    if isinstance(destination, (list, tuple)) and all(type(x) in (float, int) for x in destination):
        result["destination"] = list(destination)
    return result


def completed(world, activity, event):
    """Attach the original identity, including after a revision or a restart."""
    origin = activity["novaOrigin"]
    event.update(origin)
    if origin.get("fieldEdit"):
        resident_field.result(activity, event)
    confidence = event.get("confidence")
    effect = history.physical_effect(event) or {}
    if confidence == "not executed":
        status, executed = "not-started", False
    elif confidence == "unknown":
        status, executed = "outcome-unknown", None
    elif confidence == "observed failure":
        status, executed = "operation-failed", None if activity["action"] == "phone" else True
    elif confidence == "input accepted":
        status, executed = "input-accepted", True
    elif confidence == "observed" and activity["action"] != "phone":
        status = {"changed": "operation-complete", "unchanged": "no-change-observed"}.get(
            effect.get("status"), "effect-unverified")
        executed = True
        if status != "operation-complete":
            event["observation"] = ("No change in measured physical state." if status == "no-change-observed"
                                    else "Physical effect unverified.")
    else:
        status, executed = "outcome-unknown", None
    event.update(status=status, executed=executed, goalOutcome="unverified", parameters=_parameters(activity))
    if activity.get("interactionValidation") or activity.get("nativeInteractionValidation"):
        event["interactionValidation"]={"dispatch":activity.get("interactionValidation"),"native":activity.get("nativeInteractionValidation")}
    g = _goal(world)
    if not g:
        return
    _set_pending(g, [row for row in _pending(g) if row["operation"] != activity["id"]])
    row = {k: event[k] for k in ("operation", "goalId", "goalRevision", "editVersion", "at", "action", "target",
                                 "confidence", "observation", "fabricContact", "physical", "status", "executed",
                                 "goalOutcome", "parameters","interactionValidation", "fieldResult","objective",
                                  "intentionId","milestoneId","planVersion") if k in event}
    row.update(effect=effect.get("status", "unknown"), changes=effect.get("changes", {}))
    if row.get("fieldResult"):
        row["effect"] = "field " + row["fieldResult"]["status"]
        deferred=g.get("deferredFieldDirection") or {}
        if (g.get("id")==origin.get("goalId") and deferred.get("dependencyOperation")==activity["id"]):
            deferred.update(status="field settled; reconsider with actual outcome",phase="terminal",
                            fieldOutcome=dict(operation=activity["id"],status=row["fieldResult"]["status"],at=event.get("at")),
                            meaning="The prior direction remains unapplied. The actual field result is available; choose whether it still makes sense or move on.")
    if "energy" in effect:
        row["energy"] = effect["energy"]
    if origin.get("visualMapping"):
        row["localization"] = origin["visualMapping"]["source"]
        region = _scroll_feedback(origin["visualMapping"])
        if region:
            row["scrollRegion"] = region
    mind = world.s["residentMind"]
    _set_pending(mind, [p for p in _pending(mind, prior=True)
                        if p["operation"] != activity["id"]], prior=True)
    compact = dict(row)
    if compact.get("interactionValidation"):
        from android.interaction_proof import summary
        compact["interactionValidation"] = summary(compact["interactionValidation"])
    resident_progress.record(mind, compact)
    if g["id"] == origin["goalId"]:
        event["ordinal"]=_record(g, row)
    elif (g.get("priorWork") or {}).get("id") == origin["goalId"]:
        g["priorWork"]["latest"] = _prior_result(compact)


def _notice(world, g, origin, status, now, operation=None, placement=None, *, outcome="not-started", reason_source="selection/admission result"):
    row = dict(at=now, goalId=origin["goalId"], goalRevision=origin["goalRevision"],
               observation=status, observationSource=reason_source, status=outcome,
               executed=False, goalOutcome="model-reported; unverified" if outcome=="goal-reported-complete" else "unverified")
    for key in ("intentionId","milestoneId","planVersion","providerRequestId"):
        if key in origin:row[key]=origin[key]
    if origin.get("objective"):
        row["objective"]=origin["objective"]
        if outcome=="objective-reported-complete":row["objectiveOutcome"]="model-reported; unverified"
    if operation:
        row.update(action=operation["action"], target=operation.get("target",""), confidence="not executed",
                   parameters=_parameters(operation))
        if operation.get("approach"):
            row["physical"]=dict(movement="not-started",approach=operation["approach"])
        if operation.get("interactionValidation"):row["interactionValidation"]=operation["interactionValidation"]
    if placement:
        row["placementFeedback"] = placement
    compact = dict(row)
    if compact.get("interactionValidation"):
        from android.interaction_proof import summary
        compact["interactionValidation"] = summary(compact["interactionValidation"])
    resident_progress.record_selection(world.s["residentMind"], compact)
    row["ordinal"]=_record(g, row)
    event=dict(row, kind="physical selection", source="resident SenseNova", **origin)
    if origin.get("intentionId") and origin.get("milestoneId"):
        # Declined selection is an actual report, never execution or success.
        import resident_working_memory
        event["eventId"]="nova-report:"+str(g["id"])+":"+str(row["ordinal"])
        resident_working_memory.record_outcome(world.s["residentMind"],event)
    history.put(world.db,event)
    world.persist()


def ready_provider(data, *, now=None):
    """Discover existing serving compute under the native local lease contract."""
    import json
    from pathlib import Path
    import remote_sensenova as remote
    now = time.time() if now is None else now
    # The budget guardian owns the actual stop. Do not query the rental API,
    # create a provider, or interpret a model/action failure as an outage.
    if (Path(data)/"vast-compute"/"budget-stop.json").exists():
        return None
    for candidate in remote.status(data):
        if candidate.get("status") != "ready" or candidate.get("released"):
            continue
        try:
            p = remote.RemoteDecisionProvider(data, candidate["id"])
            command = remote.control_request(p.path)
            state = p.state()
            lease = json.loads((p.path/"vast-lease.json").read_text())
            if (state.get("status") == "ready" and state.get("connection") and
                not (p.path/"stop").exists() and (command or {}).get("desired") != "stopped" and
                lease.get("state") == "active" and isinstance(lease.get("deadline"), (int,float)) and
                now < lease["deadline"] and lease.get("computeState") in (None,"running")):
                return p
        except (OSError,ValueError,KeyError,TypeError):
            # A missing or inconsistent local custody receipt cannot establish
            # current provider availability. Another valid provider may exist.
            continue
    return None


class Superseded(Exception):
    pass


def _occupied(w):
    return w.s.get("executionPending") or w.s.get("activity")


def _independent_android(w):
    return (resident_phone.independent(w.s) and not w.s.get("residentPendingAndroid")
            and not w.device.manual and not w.device.await_next)


def _stamp(service, g):
    w = service.world
    return (service.epoch, g["id"], g["revision"], w.s["roomRevision"],
            (_occupied(w) or {}).get("id"))


def _current(service, stamp):
    w = service.world
    g = _goal(w)
    return (not service.stop.is_set() and not resident_sleep.asleep(w) and not w.s["paused"]
            and not getattr(w, "dm_active", False)
            and g.get("state") == "active" and stamp == _stamp(service, g)
            and (not _occupied(w) or _independent_android(w)))


class _ObservedProvider:
    """Discard a stale proposal even between the action and target questions."""
    def __init__(self, service, stamp, provider):
        self.service, self.stamp, self.provider = service, stamp, provider
        self.receipts = []
        self.supports_attention_atlas = getattr(provider, "supports_attention_atlas", True)

    def predict(self, payload):
        with self.service.world.lock:
            if not _current(self.service, self.stamp):
                raise Superseded()
        delegation.orient(payload)
        response = self.provider.predict(payload)
        transport = response.get("transportMetrics") or {}
        if transport.get("requestId"):
            self.receipts.append({k:transport[k] for k in ("requestId", "decisionTraceId", "wallSeconds")
                                  if k in transport and isinstance(transport[k], (int, float, str))})
            self.receipts[-1]["decisions"] = delegation.receipt_decisions(payload,response)
        return response


def _feedback(rows):
    # Only motor telemetry. No internal dialogue, private notes, identity
    # bindings, images from other apps or linguistic review are exported.
    steps = []
    for r in rows:
        item = {k:r[k] for k in ("action", "target", "status", "executed", "effect", "ordinal", "parameters",
                                 "goalRevision", "at", "observationSource", "goalOutcome",
                                 "confidence", "changes", "placementFeedback", "localization", "scrollRegion", "physical", "fabricContact") if k in r}
        if r.get("interactionValidation"):item["interactionValidation"]=r["interactionValidation"]
        if r.get("fieldResult"):
            item["fieldResult"] = {k:r["fieldResult"][k] for k in ("mode","status")}
            item["fieldResult"]["submitted"] = False
        contact = resident_motor_feedback.prior_contact(r)
        if contact:
            item["finalContact"] = contact
        device = r.get("deviceEvidence") or {}
        if device:
            item["device"] = {k:device[k] for k in ("receiptAt", "observedAt", "at", "status", "changed",
                                                    "before", "after") if k in device}
        steps.append(item)
    return steps


def _scope(goal, row):
    # Never use equal revision numbers, similar goals or timing as identity.
    if not row.get("goalId") or not goal.get("id"):
        return "unattributed history"
    if goal["id"] != row["goalId"]:
        return "different delegation"
    if row.get("goalRevision") is not None and goal.get("revision") != row["goalRevision"]:
        return "earlier revision"
    return "same delegation"


def _episode(goal, results, evidence):
    """Project just the delegated work and measured effects for the worker.

    A report ordinal is local to this goal. Native IDs used to join evidence,
    private notes and correspondence stay on the host.
    """
    summary = dict(priorSteps=goal["outcomes"], statusCounts=deepcopy(goal.get("statusCounts", {})),
                   recentDelivery=_delivery_counts(goal, results),
                   goalOutcome="Unverified. Steps count reports, including declined choices and model claims. "
                               "Measure progress from actual effects. Missing confirmation alone is no reason to repeat input.")
    episode = dict(goal=goal["goal"], revision=goal["revision"], steps=_feedback(results), summary=summary)
    episode.update(delegation.remote(goal))
    if goal.get("strategyHandoff"):
        episode["strategyHandoff"]=deepcopy(goal["strategyHandoff"])
    if goal.get("guidance"):
        episode["guidance"] = goal["guidance"]
    last = next((r for r in reversed(results) if r.get("operation")), None)
    if "method" in evidence:
        # The rolling result excerpt can end with nothing but rejected choices.
        # A global fallback may also belong to a completely different goal.
        episode["method"] = evidence["method"]
        if not last:
            last = evidence["last"]
            episode["previousOperation"] = dict(_feedback([last])[0], scope=_scope(goal, last))
    if last and last.get("status") == "operation-failed":
        summary["lastDispatch"] = ("Android reported failure. Delivery is unconfirmed. Check current evidence before retrying."
                                   if last.get("action") == "phone" else "The native operation reported failure.")
    elif _uncertain(last):
        summary["lastDispatch"] = (
            "Unconfirmed. The previous action may have taken effect. Look for evidence without duplicating it. "
            "Resuming work is not evidence of failure.")
    if "selectionMethod" in evidence:
        rejected = evidence["lastRejectedChoice"]
        # Preserve real admission feedback across revisions without recirculating
        # model assertions as if they were a newly observed physical constraint.
        scope = _scope(goal, rejected)
        episode["selectionMethod"] = dict(evidence["selectionMethod"], latestScope=scope)
        report = {k:deepcopy(rejected[k]) for k in
                  ("action", "target", "status", "executed", "observationSource", "parameters", "physical",
                   "placementFeedback", "at", "goalRevision", "goalOutcome") if k in rejected}
        if rejected.get("observationSource") in ("native placement rejection", "native operation admission",
                                                  "field admission") and "observation" in rejected:
            report["observation"] = rejected["observation"]
        episode["lastRejectedChoice"] = dict(report, scope=scope)
    return episode


def _link_input(snapshot, current, results):
    """Bind the handset's independent last input only by the real operation ID."""
    if not snapshot.get("lastInput"):
        return
    operation = (current or {}).get("operation")
    row = next((r for r in results if operation and r.get("operation") == operation), None)
    last = snapshot["lastInput"]
    last.pop("scope", None)
    last.pop("reportOrdinal", None)
    if row and "ordinal" in row:
        last["reportOrdinal"] = row["ordinal"]
    else:
        last["scope"] = "Device history. No link to the shown delegation reports."


def _observation_wait_key(g, snapshot, rows, *, explicitly_waiting=False):
    """Identify an actual missing native observation, not a task or time limit.

    An accepted input can have a late correlated observation. A model's
    no-action/done report while the post-input surface is unavailable does
    not establish a substantive yield. A paired current surface releases
    the wait; the model remains free to choose its next operation or yield.
    """
    meta = snapshot.get("meta") or {}
    availability = snapshot.get("androidAvailability") or {}
    if meta.get("protected") or availability.get("protected") or snapshot.get("ui"):
        return None
    receipt = snapshot.get("lastInput") or {}
    operation = receipt.get("operation")
    linked = next((row for row in rows if operation and row.get("operation")==operation
                   and row.get("goalId")==g.get("id") and row.get("goalRevision")==g.get("revision")
                   and row.get("action")=="phone" and row.get("executed") is True
                   and row.get("status")=="input-accepted"), None)
    pending = bool(linked and receipt.get("status")=="input accepted; effect pending")
    if not pending and not explicitly_waiting:
        return None
    # A missing paired surface (including a post-receipt frame that has not
    # arrived) is a measurement dependency. Separate observation-only pixels
    # cannot confer native target authority.
    return (g.get("id"), g.get("revision"), g.get("editVersion"), g.get("evidenceVersion"),
            operation if pending else None, receipt.get("receiptAt") if pending else None,
            meta.get("bridgeInstance"))


def _owned_post_input_wait(goal, snapshot, rows):
    """Wait only for correlated evidence from the current goal's accepted input."""
    operation=(snapshot.get("lastInput") or {}).get("operation")
    linked=next((row for row in rows if operation and row.get("operation")==operation
                 and row.get("goalId")==goal.get("id") and row.get("goalRevision")==goal.get("revision")
                 and row.get("editVersion")==goal.get("editVersion",0)
                 and row.get("action")=="phone" and row.get("executed") is True
                 and row.get("status")=="input-accepted"),None)
    if linked:
        return _observation_wait_key(goal,snapshot,rows)
    return None


def _current_android_snapshot(service, now, hybrid):
    meta = hybrid.readiness(service,now)
    receipt = hybrid._input_feedback(service.world)
    post_ready = hybrid._post_input_ready(meta,receipt)
    return dict(meta=meta,lastInput=receipt,
                ui=bool(meta.get("matched") and post_ready),
                androidAvailability=dict(protected=bool(meta.get("protected")),postInputReady=post_ready))


def step(service, provider=None):
    """One fresh perception/selection cycle. Only the native world executes it."""
    import resident_atlas
    import resident_interface
    import resident_spatial
    import sensenova_manual as motor
    import sensenova_android as hybrid
    w = service.world
    with w.lock, w.db:
        if getattr(w, "dm_active", False):
            return "TikTok conversations"
        if resident_field.reconcile(service):
            return "authoring"
        g = _goal(w)
        if resident_sleep.asleep(w):
            return "asleep"
        if g.get("state") != "active" or service.stop.is_set() or w.s["paused"]:
            return "idle"
        if g.get("deferredStrategyDirection"):
            if _strategy_dependencies(g):
                return "awaiting current native strategy dependency"
            # Same post-receipt observation dependency as the ordinary worker.
            # Applying a model-selected direction does not itself need provider
            # compute or an unrelated physical solver to finish.
            now=time.time()
            current=_current_android_snapshot(service,now,hybrid)
            current_device=w.device.action_evidence.context(w.s.get("residentPendingAndroid") or w.s.get("activity"))
            current_results=_results(w.s["residentMind"],current_device)
            if _owned_post_input_wait(g,current,current_results):
                return "awaiting current Android observation"
            return _settle_strategy_direction(w,now)
        occupied = _occupied(w)
        if occupied:
            if not _independent_android(w) or not hybrid.readiness(service)["matched"]:
                return "body busy"
        # A same-goal native input can be pending independently while the
        # body is idle. Do not replace the handset with a Room-only choice
        # before that exact operation (including field writes) has a receipt.
        dependency = _owned_native_android(w, g)
        if dependency:
            return dependency["phase"]
        if not occupied and not motor.readiness(service)["eyeMatchesRoom"] and not hybrid.readiness(service)["canEvaluate"]:
            return "awaiting matching eye"
        stamp = _stamp(service, g)
    if provider is None:
        provider = ready_provider(service.data)
        if provider is None:
            return "awaiting ready SenseNova"
    with w.lock, w.db:
        if not _current(service, stamp):
            return "superseded"
        dependency = _owned_native_android(w, _goal(w))
        if dependency:
            return dependency["phase"]
        mixed=hybrid.capture(service,resident=True)
        mixed["_fieldLanguage"] = True
        snap=mixed.get("room")
        if not snap and not mixed.get("ui"):
            return "awaiting matching eye or Android view"
        # A native transaction may own the body, never an independent Android
        # surface. Do not prompt repeatedly on an unchanged, declined choice.
        occupied = _occupied(w)
        deferred = None
        if occupied:
            meta = mixed["meta"]
            deferred = (stamp, g.get("editVersion"), g.get("evidenceVersion"), g["outcomes"],
                        meta.get("view"), meta.get("surface"), meta.get("screenSHA256"))
            if getattr(service, "_deferred_android", None) == deferred:
                return "body pending; no independent input selected"
        goal = g["goal"]
        motor.recall(w,snap,delegation.focus(goal,g))
        mind = w.s["residentMind"]
        device = w.device.action_evidence.context(w.s.get("residentPendingAndroid") or w.s.get("activity"))
        results = _results(mind, device, w.db)
        # The terminal native receipt can precede the corresponding paired
        # frame. An actual accepted same-goal input's unresolved observation
        # is a dependency, not a reason to pay for a Room-only decision.
        waiting = _owned_post_input_wait(g,mixed,results)
        if waiting:
            service._deferred_nova_observation = dict(key=waiting,explicit=False)
            return "awaiting current Android observation"
        deferred_observation = getattr(service,"_deferred_nova_observation",None)
        if deferred_observation:
            key = _observation_wait_key(g,mixed,results,explicitly_waiting=deferred_observation["explicit"])
            if key==deferred_observation["key"]:
                return "awaiting current Android observation"
            service._deferred_nova_observation = None
        evidence = resident_progress.view(mind, device)
        episode = mixed["goalEpisode"] = _episode(g, results, evidence)
        _link_input(mixed, w.device.action_evidence.current, results)
        work = (snap["telemetry"].get("physicalWork") if snap else
                resident_motor_feedback.physical_status(w.physical_work(),
                    w.s.get("lastPhysicalOutcome"), pending=occupied, remote=True))
        if work:
            episode["physicalWork"] = work
        if occupied:
            episode["summary"]["available"] = (
                "The body is occupied. Only independent Android operations are available. "
                "No input is appropriate if the next step depends on the pending result.")
        chart = {}
        if snap:
            snap["residentGoal"] = True
            snap["telemetry"].setdefault("body", {})["currentHolds"] = resident_motor_feedback.current_holds(w.s)
            snap["telemetry"]["previousPhysicalEffects"] = episode["steps"]
            snap["telemetry"]["delegation"] = {k:v for k,v in episode.items() if k not in ("steps", "goal","physicalWork")}
            snap["telemetry"]["supportEvidenceMeaning"] = (
                "Object support names are geometric classifications, not force or contact receipts. "
                "A null/unknown support means no support match was established; it is not evidence of hovering, "
                "falling, detachment or a gap. Use current observed geometry, fabric state and measured contact separately.")
            chart = resident_spatial.view(w.db, mind, goal)
            evidence = resident_atlas.focused_evidence(chart)
            if evidence:
                snap["telemetry"]["recalledPhysicalEvidence"] = evidence
        origin = dict(goalId=g["id"], goalRevision=g["revision"], thoughtId=g["thoughtId"],
                      editVersion=g.get("editVersion", 0))
        if g.get("intentionId"):
            origin["intentionId"] = g["intentionId"]
        for key in ("milestoneId","planVersion"):
            if key in g:origin[key]=g[key]
        if g.get("objective"):
            origin["objective"]=g["objective"]
    def refresh_android():
        with w.lock,w.db:
            if not _current(service,stamp):raise Superseded()
            hybrid.refresh_android(service,mixed,time.time())
            _link_input(mixed, w.device.action_evidence.current, results)
    mixed["_refreshAndroid"]=refresh_android
    observed_provider = _ObservedProvider(service, stamp, provider)
    advisor = resident_atlas.wrap(observed_provider, chart, goal=goal)
    service.brain["physicalWorker"] = "considering the scene"
    try:
        selected, _ = hybrid.select(advisor,mixed,goal)
        if observed_provider.receipts:
            origin["modelReceipts"] = observed_provider.receipts
        if selected.get("visualMapping"):
            origin["visualMapping"] = selected["visualMapping"]
        if selected.get("action") == "author_field":
            operation = selected
        elif selected.get("domain") == "room":
            operation = selected.get("operation")
        elif selected.get("target") in ("none", "done", "unavailable", "await-observation"):
            operation = None
        else:
            operation = dict(action="phone", target=selected["target"], input=selected["input"], view=selected.get("view"))
    except Superseded:
        return "superseded"
    except motor.PlacementFeedback as rejection:
        with w.lock, w.db:
            if not _current(service, stamp):
                return "superseded"
            _notice(w, g, origin, str(rejection), time.time(), rejection.operation, rejection.feedback, reason_source="native placement rejection")
            return "placement not executed"
    except ValueError as rejection:
        with w.lock,w.db:
            if not _current(service,stamp):return "superseded"
            _notice(w,g,origin,"Not executed: "+str(rejection),time.time(),reason_source="selection failure; no execution")
            return "selection not executed"
    with w.lock, w.db:
        if not _current(service, stamp):
            return "superseded"
        now = time.time()
        # Native admission below checks the current operation and target. An
        # unrelated scene change cannot invalidate Android or a named room action.
        g["mapStatus"] = advisor.status
        if advisor.selection is not None:
            moved = resident_spatial.apply(w.db, w.s["residentMind"], {"eventId": advisor.selection},
                                           {"spatialAttention": chart}, "nova-"+uuid.uuid4().hex, now)
            if moved:
                g["attentionEventId"] = advisor.selection
                origin["attentionEventId"] = advisor.selection
        if operation is None:
            if occupied:
                # The model declined the independent option. Keep the original
                # delegation and receipt owner intact while it is still running.
                service._deferred_android = deferred
                return "body pending; no independent input selected"
            explicitly_waiting = selected.get("target") == "await-observation"
            waiting = _observation_wait_key(g,mixed,results,explicitly_waiting=explicitly_waiting)
            if waiting:
                current_snapshot = _current_android_snapshot(service,now,hybrid)
                current_device = w.device.action_evidence.context(w.s.get("residentPendingAndroid") or w.s.get("activity"))
                current_results = _results(w.s["residentMind"],current_device)
                current_key = _observation_wait_key(g,current_snapshot,current_results,explicitly_waiting=explicitly_waiting)
                if current_key!=waiting:
                    return "Android observation changed; reobserve"
                service._deferred_nova_observation = dict(key=waiting,explicit=explicitly_waiting)
                # Retain that the selector declined while the observation was
                # missing. It is neither a motor outcome nor a goal completion.
                history.put(w.db,dict(kind="physical observation pending",source="resident SenseNova",
                    at=now,goalId=g["id"],goalRevision=g["revision"],thoughtId=g["thoughtId"],
                    status="awaiting-observation",executed=False,selectionReport=selected["target"],
                    pendingOperationId=(mixed.get("lastInput") or {}).get("operation"),
                    observationSource="native observation availability",
                    observation="Awaiting current paired handset observation; no new operation selected.",
                    modelReceipts=origin.get("modelReceipts",[])))
                w.persist()
                return "awaiting current Android observation"
            if explicitly_waiting:
                # A requested observation became available, or the native
                # surface is protected. Do not manufacture a completion.
                if _current_android_snapshot(service,now,hybrid).get("ui"):
                    return "Android observation changed; reobserve"
                selected=dict(selected,target="unavailable")
            g["state"] = "yielded"
            status, observation = {
                "none": ("no-action-selected", "No physical operation selected. Outcome unverified."),
                "done": ("goal-reported-complete", "SenseNova reports completion. Outcome unverified."),
                "unavailable": ("action-unavailable", "Selected action unavailable. Outcome unverified.")
            }[selected["target"]]
            # The selector names an unavailable action after checking native
            # input options or admission. Only none/done are model reports.
            source = "native operation admission" if selected["target"] == "unavailable" else "model selection report"
            if selected["target"]=="done" and g.get("objective"):
                status,observation="objective-reported-complete","SenseNova reports the intermediate objective complete. Larger goal and physical outcome remain unverified."
            _notice(w, g, origin, selected.get("reason", observation), now, selected.get("attempt"),
                    outcome=status, reason_source=source)
            return "yielded"
        if operation.get("action") == "author_field":
            try:
                return resident_field.start(service, mixed, selected, origin, now)
            except ValueError as error:
                _notice(w, g, origin, str(error), now, operation, reason_source="field admission")
                return "operation rejected"
        android_action=operation.get("action")=="phone"
        if occupied and not android_action:
            return "body busy"
        available=w.choices(now,room_only=not android_action)
        if not motor.procedural_memory.offered(w.s,available,operation):
            _notice(w, g, origin, "Action no longer available before execution.", now, operation,
                    outcome="action-unavailable", reason_source="current native availability")
            return "scene changed"
        decision = resident_interface.decode({"operation": operation, "intent": goal})
        try:
            if android_action:
                ui,admission=hybrid.validate_input(service,selected,mixed,now)
                decision["view"]=ui["view"]
                if admission.get("interactionValidation"):
                    operation["interactionValidation"]=admission["interactionValidation"]
                op = w.begin(decision,now,resident=True,observed_android=ui,nova_origin=origin,
                        visual_proof=admission.get("interactionProof"),visual_validation=admission.get("interactionValidation"))
                if operation["target"] in hybrid.pc.TOUCH:
                    resident_field.remember(service, mixed, origin, op)
                else:
                    service._field_source = None
            else:w.begin(decision, now, resident=True, nova_origin=origin)
        except ValueError as error:
            if hasattr(error,"interaction_validation"):operation["interactionValidation"]=error.interaction_validation
            if hasattr(error,"approach"):
                operation["approach"]=error.approach
            _notice(w, g, origin, "Not executed: "+str(error), now, operation, reason_source="native operation admission")
            return "operation rejected"
        return "started"


def _run(service):
    # One worker per resident, independent of the cadence of LM Studio.
    # Back off on transport faults without a retry limit or goal expiration.
    delay = 0.
    previous_fault = None
    while not service.stop.wait(delay):
        with service.world.lock:
            current = _goal(service.world)
            at_start = (current.get("id"), current.get("revision"), service.epoch)
        try:
            status = step(service)
            previous_fault = None
            delay = 2. if status == "awaiting ready SenseNova" else .35
        except Exception as exc:
            from sensenova_media import ProviderInputRejected
            rejected=isinstance(exc,ProviderInputRejected)
            status = "provider input rejected" if rejected else "selection unavailable ("+type(exc).__name__+")"
            # Provider errors can include private transport details. Retain
            # the error type once per run of identical faults, never the payload.
            w = service.world
            with w.lock, w.db:
                g = _goal(w)
                if (g.get("state") == "active" and not service.stop.is_set() and not w.s["paused"] and not resident_sleep.asleep(w)
                        and at_start == (g["id"], g["revision"], service.epoch)
                        and previous_fault != (at_start, status)):
                    origin=dict(goalId=g["id"],goalRevision=g["revision"],thoughtId=g["thoughtId"],
                                **{k:g[k] for k in ("intentionId","milestoneId","planVersion","objective") if k in g})
                    if rejected:
                        if exc.request_id:origin["providerRequestId"]=exc.request_id
                        _notice(w,g,origin,str(exc),time.time(),outcome="provider-input-rejected",
                                reason_source="authenticated provider input rejection; no decision or execution")
                    else:
                        _notice(w, g, origin, status, time.time(), outcome="selection-unavailable")
                    previous_fault = (at_start, status)
            delay = min(30., max(1., delay*2))
        service.brain["physicalWorker"] = status


def ensure_worker(service):
    """Called under the world lock, both on restore and after a goal edit."""
    if _goal(service.world).get("state") != "active":
        return
    worker = getattr(service, "resident_motor_worker", None)
    if worker is None or not worker.is_alive():
        worker = threading.Thread(target=_run, args=(service,), daemon=True, name="resident-SenseNova")
        service.resident_motor_worker = worker
        worker.start()

