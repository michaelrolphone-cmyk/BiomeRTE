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
import resident_sleep

# Reporting cadence only. Neither value limits work or requires a response.
REVIEW_EVERY = 4
REVIEW_SECONDS = 60


def schema():
    return {
        "type": "object", "additionalProperties": False,
        "description": ("Delegate an outcome, including unmet prerequisites, to SenseNova. It chooses "
                        "movements and held-phone inputs from live views. Avoid assuming a control or "
                        "prior effect exists. Share only a remote-safe goal. Omit to leave work alone "
                        "or revise, pause, resume or end it while doing other things."),
        "properties": {
            "goal": {"type": "string"},
            "expectedEffect": {"type": "string", "description": "Your prediction for comparison locally."},
            "state": {"type": "string", "enum": ["active", "paused", "ended"]},
            "reviewEvery": {"type": "integer", "minimum": 1, "description": "Report after this many outcomes."},
            "reviewSeconds": {"type": "integer", "minimum": 1, "description": "Also report outstanding results at this interval."},
        }
    }


def _goal(world):
    return world.s.get("residentMind", {}).get("novaGoal") or {}


def _results(mind, device=None):
    """Join late device evidence only by native operation ID, never by goal or timing."""
    g = mind.get("novaGoal") or {}
    rows = deepcopy(g.get("recent", []))
    receipts = {r["operation"]: r for r in mind.get("observations", [])
                if r.get("kind") == "device observation" and r.get("operation")}
    current = (device or {}).get("lastReceipt") or {}
    if current.get("operation"):
        receipts[current["operation"]] = current
    for row in rows:
        receipt = receipts.get(row.get("operation"))
        if not receipt or row.get("action") != "phone":
            continue
        row["deviceEvidence"] = {k: receipt[k] for k in
                ("receiptAt", "observedAt", "at", "before", "after", "changed", "status", "observation")
                if k in receipt}
        if receipt.get("status") == "post-input change observed" or receipt.get("confidence") == "observed change":
            row["effect"] = "post-input change observed"
    return rows


def view(mind, now, availability=None, device=None):
    g = mind.get("novaGoal") or {}
    result = dict(revision=g.get("revision", 0), worker=availability or "no worker observed",
                  meaning="Goal is the latest delegation. Intent and prediction are subjective. An input, "
                          "change, yield or model completion report alone cannot establish success. "
                          "Don't repeat a submission merely because confirmation is missing.")
    if not g:
        return result
    for k in ("id", "goal", "state", "expectedEffect", "reviewEvery", "reviewSeconds", "outcomes", "measurements",
              "updated", "intentionId", "inFlight", "pendingOperation", "attentionEventId", "mapStatus",
              "originalIntent", "intentSource", "sourceMessageIds", "priorWork", "statusCounts"):
        if k in g:
            result[k] = deepcopy(g[k])
    pending = g["outcomes"] - g["reportedThrough"]
    due = pending and (pending >= g["reviewEvery"] or now-g["lastReportAt"] >= g["reviewSeconds"]
                       or g["state"] != "active")
    rows = _results(mind, device)
    if rows:
        result["latest"] = rows[-1]
        # An advisory yield must never erase the preceding actual operation.
        if not rows[-1].get("operation"):
            previous = next((r for r in reversed(rows) if r.get("operation")), None)
            if previous:
                result["lastOperation"] = previous
    if due:
        batch = [r for r in rows if r["ordinal"] > g["reportedThrough"]]
        if any(r is result.get("lastOperation") for r in batch):
            result.pop("lastOperation")
        result["review"] = dict(through=g["outcomes"], newOutcomes=pending, results=batch,
                                earlierInHistory=pending-len(batch),
                                meaning="Compare actual changes with your aim. You may reconsider it. "
                                        "All operations remain in experience history.")
        result.pop("latest", None)
    return result


def apply(world, update, observation, ticket, now, intention=None, intent=None):
    """Observe review delivery once. Only explicit resident edits change a goal."""
    g = _goal(world)
    observed = observation.get("novaGoal") or {}
    same = (observed.get("revision", 0) == g.get("revision", 0)
            and observed.get("id") == g.get("id"))
    if g and same and observed.get("review"):
        through = observed["review"]["through"]
        if g["reportedThrough"] < through <= g["outcomes"]:
            g.update(reportedThrough=through, lastReportAt=now)
            history.put(world.db, dict(kind="physical review presented", thoughtId=ticket, at=now,
                        goalId=g["id"], goalRevision=g["revision"], through=through))
    if not isinstance(update, dict) or not update:
        return None
    if not same:
        return "A newer physical goal is in effect. This proposal was superseded."
    goal = update.get("goal", g.get("goal"))
    if not isinstance(goal, str) or not goal.strip():
        return "No physical goal supplied. Existing state unchanged."
    goal = goal.strip()
    replacing = goal != g.get("goal")
    state = update.get("state", "active" if replacing else g["state"])
    if state not in ("active", "paused", "ended", "yielded"):
        return "Invalid goal state"
    if not replacing and state == "active" and observed.get("state") != g.get("state") and "state" in update:
        return "Physical status changed since observation. The current status is available."
    new = dict(g) if not replacing else dict(id=uuid.uuid4().hex, outcomes=0, recent=[],
            reportedThrough=0, lastReportAt=now, reviewEvery=REVIEW_EVERY, reviewSeconds=REVIEW_SECONDS)
    new.update(goal=goal, state=state)
    if replacing:
        mind = world.s.get("residentMind", {})
        linked = mind.get("workingMemory", {}).get("intentions", {}).get(intention) or {}
        if intention:
            new["intentionId"] = intention
        if intention and intention == g.get("intentionId") and g.get("originalIntent"):
            new.update({k:g[k] for k in ("originalIntent", "intentSource", "sourceMessageIds") if k in g})
        elif linked.get("description"):
            new.update(originalIntent=linked["description"], intentSource="resident intention",
                       sourceMessageIds=linked.get("sources", []))
        elif isinstance(intent, str) and intent.strip():
            new.update(originalIntent=intent.strip(), intentSource="resident decision")
        else:
            new.update(originalIntent=goal, intentSource="initial delegation")
        if g:
            previous = _results(mind, observation.get("androidOperation"))
            prior = dict(id=g["id"], goal=g["goal"], state=g["state"])
            if previous:
                prior["latest"] = {k:previous[-1][k] for k in
                        ("operation", "action", "target", "at", "status", "effect", "observation") if k in previous[-1]}
            new["priorWork"] = prior
    if isinstance(update.get("expectedEffect"), str):
        new["expectedEffect"] = update["expectedEffect"]
    for key in ("reviewEvery", "reviewSeconds"):
        if type(update.get(key)) is int and update[key] > 0:
            new[key] = update[key]
    if new == g:
        return "Physical goal unchanged"
    new.update(revision=g.get("revision", 0)+1, thoughtId=ticket, updated=now)
    world.s.setdefault("residentMind", {})["novaGoal"] = new
    history.put(world.db, dict(kind="resident physical goal", thoughtId=ticket, at=now, goalId=new["id"],
                goalRevision=new["revision"], intent=goal, originalIntent=new.get("originalIntent"),
                intentionId=new.get("intentionId"), expectedEffect=new.get("expectedEffect"),
                previousGoalId=g.get("id"), outcome=state))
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


def started(world, activity, origin, now):
    """Called inside World.begin before the same SQLite commit as the motion."""
    import resident_working_memory as memory
    g = _goal(world)
    activity["novaOrigin"] = origin
    op = activity["id"]
    g["inFlight"] = op
    parameters = _parameters(activity)
    g["pendingOperation"] = dict(operation=op, action=activity["action"], target=activity.get("target"),
                                 parameters=parameters, at=now, status="started, awaiting receipt")
    memory.link_operation(world.s["residentMind"], origin.get("intentionId"), op, origin["thoughtId"], activity["action"])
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
    confidence = event.get("confidence")
    if confidence == "not executed":
        status, executed = "not-started", False
    elif confidence == "unknown":
        status, executed = "outcome-unknown", None
    elif confidence == "observed failure":
        status, executed = "operation-failed", None if activity["action"] == "phone" else True
    elif confidence in ("input accepted", "observed"):
        status, executed = "operation-complete", True
    else:
        status, executed = "outcome-unknown", None
    event.update(status=status, executed=executed, goalOutcome="unverified", parameters=_parameters(activity))
    if activity.get("interactionValidation") or activity.get("nativeInteractionValidation"):
        event["interactionValidation"]={"dispatch":activity.get("interactionValidation"),"native":activity.get("nativeInteractionValidation")}
    g = _goal(world)
    if not g or g["id"] != origin["goalId"]:
        return
    if g.get("inFlight") == activity["id"]:
        g.pop("inFlight")
        g.pop("pendingOperation", None)
    effect = history.physical_effect(event) or {}
    row = {k: event[k] for k in ("operation", "goalId", "goalRevision", "at", "action", "target",
                                 "confidence", "observation", "fabricContact", "physical", "status", "executed",
                                 "goalOutcome", "parameters","interactionValidation") if k in event}
    row.update(effect=effect.get("status", "unknown"), changes=effect.get("changes", {}))
    if "energy" in effect:
        row["energy"] = effect["energy"]
    _record(g, row)


def _notice(world, g, origin, status, now, operation=None, placement=None, *, outcome="not-started"):
    row = dict(at=now, goalRevision=origin["goalRevision"], observation=status, status=outcome,
               executed=False, goalOutcome="model-reported; unverified" if outcome=="goal-reported-complete" else "unverified")
    if operation:
        row.update(action=operation["action"], target=operation.get("target",""), confidence="not executed",
                   parameters=_parameters(operation))
        if operation.get("approach"):
            row["physical"]=dict(movement="not-started",approach=operation["approach"])
        if operation.get("interactionValidation"):row["interactionValidation"]=operation["interactionValidation"]
    if placement:
        row["placementFeedback"] = placement
    _record(g, row)
    history.put(world.db, dict(row, kind="physical selection", source="resident SenseNova", **origin))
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


def _current(service, stamp):
    w = service.world
    g = _goal(w)
    return (not service.stop.is_set() and not resident_sleep.asleep(w) and not w.s["paused"] and not w.s.get("activity")
            and g.get("state") == "active"
            and stamp == (service.epoch, g["id"], g["revision"], w.s["roomRevision"]))


class _ObservedProvider:
    """Discard a stale proposal even between the action and target questions."""
    def __init__(self, service, stamp, provider):
        self.service, self.stamp, self.provider = service, stamp, provider
        self.supports_attention_atlas = getattr(provider, "supports_attention_atlas", True)

    def predict(self, payload):
        with self.service.world.lock:
            if not _current(self.service, self.stamp):
                raise Superseded()
        return self.provider.predict(payload)


def _feedback(rows):
    # Only motor telemetry. No internal dialogue, private notes, identity
    # bindings, images from other apps or linguistic review are exported.
    steps = []
    for r in rows:
        item = {k:r[k] for k in ("action", "target", "status", "executed", "effect", "ordinal", "parameters",
                                 "confidence", "changes", "placementFeedback") if k in r}
        if r.get("interactionValidation"):item["interactionValidation"]=r["interactionValidation"]
        device = r.get("deviceEvidence") or {}
        if device:
            item["device"] = {k:device[k] for k in ("status", "changed", "before", "after") if k in device}
        steps.append(item)
    return steps


def step(service, provider=None):
    """One fresh perception/selection cycle. Only the native world executes it."""
    import resident_atlas
    import resident_interface
    import resident_spatial
    import sensenova_manual as motor
    import sensenova_android as hybrid
    w = service.world
    with w.lock:
        g = _goal(w)
        if resident_sleep.asleep(w):
            return "asleep"
        if g.get("state") != "active" or service.stop.is_set() or w.s["paused"]:
            return "idle"
        if w.s.get("activity"):
            return "body busy"
        if not motor.readiness(service)["eyeMatchesRoom"] and not hybrid.readiness(service)["canEvaluate"]:
            return "awaiting matching eye"
        stamp = (service.epoch, g["id"], g["revision"], w.s["roomRevision"])
    if provider is None:
        provider = ready_provider(service.data)
        if provider is None:
            return "awaiting ready SenseNova"
    with w.lock, w.db:
        if not _current(service, stamp):
            return "superseded"
        mixed=hybrid.capture(service,resident=True)
        snap=mixed.get("room")
        if not snap and not mixed.get("ui"):
            return "awaiting matching eye or Android view"
        goal = g["goal"]
        mind = w.s["residentMind"]
        steps = _feedback(_results(mind, w.device.action_evidence.context(w.s.get("activity"))))
        mixed["goalEpisode"] = dict(goal=goal, steps=steps, summary=dict(
                priorSteps=g["outcomes"], statusCounts=deepcopy(g.get("statusCounts", {})),
                goalOutcome="Unverified. Use present observations. Missing confirmation alone is no reason to repeat input."))
        chart = {}
        if snap:
            snap["residentGoal"] = True
            snap["telemetry"]["previousPhysicalEffects"] = steps
            chart = resident_spatial.view(w.db, mind, goal)
            evidence = resident_atlas.focused_evidence(chart)
            if evidence:
                snap["telemetry"]["recalledPhysicalEvidence"] = evidence
        origin = dict(goalId=g["id"], goalRevision=g["revision"], thoughtId=g["thoughtId"])
        if g.get("intentionId"):
            origin["intentionId"] = g["intentionId"]
    def refresh_android():
        with w.lock,w.db:
            if not _current(service,stamp):raise Superseded()
            hybrid.refresh_android(service,mixed,time.time())
    mixed["_refreshAndroid"]=refresh_android
    advisor = resident_atlas.wrap(_ObservedProvider(service, stamp, provider), chart, goal=goal)
    service.brain["physicalWorker"] = "considering the scene"
    try:
        selected, _ = hybrid.select(advisor,mixed,goal)
        operation=selected.get("operation") if selected.get("domain")=="room" else (
            None if selected.get("target") in ("none","done","unavailable") else dict(action="phone",target=selected["target"],input=selected["input"],view=selected.get("view")))
    except Superseded:
        return "superseded"
    except motor.PlacementFeedback as rejection:
        with w.lock, w.db:
            if not _current(service, stamp):
                return "superseded"
            if motor.geometry(motor.facts(w, time.time())) != motor.geometry(snap["facts"]):
                return "scene changed"
            _notice(w, g, origin, str(rejection), time.time(), rejection.operation, rejection.feedback)
            return "placement not executed"
    except ValueError as rejection:
        with w.lock,w.db:
            if not _current(service,stamp):return "superseded"
            _notice(w,g,origin,"Not executed: "+str(rejection),time.time())
            return "selection not executed"
    with w.lock, w.db:
        if not _current(service, stamp):
            return "superseded"
        now = time.time()
        if snap and motor.geometry(motor.facts(w, now)) != motor.geometry(snap["facts"]):
            return "scene changed"
        g["mapStatus"] = advisor.status
        if advisor.selection is not None:
            moved = resident_spatial.apply(w.db, w.s["residentMind"], {"eventId": advisor.selection},
                                           {"spatialAttention": chart}, "nova-"+uuid.uuid4().hex, now)
            if moved:
                g["attentionEventId"] = advisor.selection
                origin["attentionEventId"] = advisor.selection
        if operation is None:
            g["state"] = "yielded"
            status, observation = {
                "none": ("no-action-selected", "No physical operation selected. Outcome unverified."),
                "done": ("goal-reported-complete", "SenseNova reports completion. Outcome unverified."),
                "unavailable": ("action-unavailable", "Selected action unavailable. Outcome unverified.")
            }[selected["target"]]
            _notice(w, g, origin, selected.get("reason", observation), now, selected.get("attempt"), outcome=status)
            return "yielded"
        android_action=operation.get("action")=="phone"
        available=w.choices(now,room_only=not android_action)
        if (operation["action"] not in available or
                (available[operation["action"]] and operation.get("target") not in available[operation["action"]])):
            _notice(w, g, origin, "Action no longer available before execution.", now, operation,
                    outcome="action-unavailable")
            return "scene changed"
        decision = resident_interface.decode({"operation": operation, "intent": goal})
        try:
            if android_action:
                ui,admission=hybrid.validate_input(service,selected,mixed,now)
                decision["view"]=ui["view"]
                if admission.get("interactionValidation"):
                    operation["interactionValidation"]=admission["interactionValidation"]
                w.begin(decision,now,resident=True,observed_android=ui,nova_origin=origin,
                        visual_proof=admission.get("interactionProof"),visual_validation=admission.get("interactionValidation"))
            else:w.begin(decision, now, resident=True, nova_origin=origin)
        except ValueError as error:
            if hasattr(error,"interaction_validation"):operation["interactionValidation"]=error.interaction_validation
            if hasattr(error,"approach"):
                operation["approach"]=error.approach
            _notice(w, g, origin, "Not executed: "+str(error), now, operation)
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
            status = "selection unavailable ("+type(exc).__name__+")"
            # Provider errors can include private transport details. Retain
            # the error type once per run of identical faults, never the payload.
            w = service.world
            with w.lock, w.db:
                g = _goal(w)
                if (g.get("state") == "active" and not service.stop.is_set() and not w.s["paused"] and not resident_sleep.asleep(w)
                        and at_start == (g["id"], g["revision"], service.epoch)
                        and previous_fault != (at_start, status)):
                    _notice(w, g, dict(goalId=g["id"], goalRevision=g["revision"],
                            thoughtId=g["thoughtId"]), status, time.time(), outcome="selection-unavailable")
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

