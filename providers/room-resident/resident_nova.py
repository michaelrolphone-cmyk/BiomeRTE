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
        "description": ("Optional ongoing physical delegation. Give SenseNova an outcome in your own "
                        "words. It sees the room and independently chooses successive movements. "
                        "Only send the physical goal suitable for the remote worker. Omit to leave "
                        "work alone. You can revise, pause, resume or end it while doing other things."),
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


def view(mind, now, availability=None):
    g = mind.get("novaGoal") or {}
    result = dict(revision=g.get("revision", 0), worker=availability or "no worker observed",
                  meaning="Optional ongoing physical work. Omission continues it. Reviews are observations, "
                          "not required approvals. A movement or a yield cannot establish goal success.")
    if not g:
        return result
    for k in ("id", "goal", "state", "expectedEffect", "reviewEvery", "reviewSeconds", "outcomes", "measurements",
              "updated", "intentionId", "inFlight", "attentionEventId", "mapStatus"):
        if k in g:
            result[k] = deepcopy(g[k])
    pending = g["outcomes"] - g["reportedThrough"]
    due = pending and (pending >= g["reviewEvery"] or now-g["lastReportAt"] >= g["reviewSeconds"]
                       or g["state"] != "active")
    if g.get("recent"):
        result["latest"] = deepcopy(g["recent"][-1])
    if due:
        batch = [deepcopy(r) for r in g["recent"] if r["ordinal"] > g["reportedThrough"]]
        result["review"] = dict(through=g["outcomes"], newOutcomes=pending, results=batch,
                                earlierInHistory=pending-len(batch),
                                meaning="Compare actual changes with your aim. You may reconsider it. "
                                        "All operations remain in experience history.")
        result.pop("latest", None)
    return result


def apply(world, update, observation, ticket, now, intention=None):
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
    if replacing and intention:
        new["intentionId"] = intention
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
                goalRevision=new["revision"], intent=goal, expectedEffect=new.get("expectedEffect"),
                previousGoalId=g.get("id"), outcome=state))
    return "Physical goal " + state


def _record(g, row):
    g["outcomes"] += 1
    # Preserve the distribution even if many operations finish before a
    # thought returns. No rating, reward, veto or goal status follows from it.
    counts = g.setdefault("measurements", {})
    key = row.get("effect") or row.get("confidence") or "no operation"
    counts[key] = counts.get(key, 0) + 1
    g["recent"].append(dict(row, ordinal=g["outcomes"]))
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
    memory.link_operation(world.s["residentMind"], origin.get("intentionId"), op, origin["thoughtId"], activity["action"])
    history.put(world.db, dict(kind="decision and dispatch result", source="resident SenseNova",
                at=now, operation=op, action=activity["action"], target=activity.get("target"),
                intent=g["goal"], outcome="started", expectedEffect=g.get("expectedEffect"), **origin))


def completed(world, activity, event):
    """Attach the original identity, including after a revision or a restart."""
    origin = activity["novaOrigin"]
    event.update(origin)
    g = _goal(world)
    if not g or g["id"] != origin["goalId"]:
        return
    if g.get("inFlight") == activity["id"]:
        g.pop("inFlight")
    effect = history.physical_effect(event) or {}
    row = {k: event[k] for k in ("operation", "goalRevision", "at", "action", "target",
                                 "confidence", "observation", "fabricContact") if k in event}
    row.update(effect=effect.get("status", "unknown"), changes=effect.get("changes", {}))
    if "energy" in effect:
        row["energy"] = effect["energy"]
    _record(g, row)


def _notice(world, g, origin, status, now, operation=None, placement=None):
    row = dict(at=now, goalRevision=origin["goalRevision"], observation=status)
    if operation:
        row.update(action=operation["action"], target=operation.get("target",""), confidence="not executed")
    if placement:
        row["placementFeedback"] = placement
    _record(g, row)
    history.put(world.db, dict(row, kind="physical selection", source="resident SenseNova", **origin))
    world.persist()


def ready_provider(data):
    """Discover an already-running worker. Never create, start, extend or repair a rental."""
    import remote_sensenova as remote
    for candidate in remote.status(data):
        if candidate.get("status") == "ready" and not candidate.get("released"):
            p = remote.RemoteDecisionProvider(data, candidate["id"])
            command = remote.control_request(p.path)
            if not (p.path/"stop").exists() and (command or {}).get("desired") != "stopped":
                return p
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


def _feedback(g):
    # Only motor telemetry. No internal dialogue, private notes, identity
    # bindings, images from other apps or linguistic review are exported.
    return [{k: r[k] for k in ("action", "target", "effect", "changes", "confidence", "ordinal", "placementFeedback") if k in r}
            for r in g["recent"] if "action" in r]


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
        if not motor.readiness(service)["eyeMatchesRoom"]:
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
        if not snap:return "awaiting matching eye"
        goal = g["goal"]
        snap["residentGoal"] = True
        snap["telemetry"]["previousPhysicalEffects"] = _feedback(g)
        chart = resident_spatial.view(w.db, w.s["residentMind"], goal)
        evidence = resident_atlas.focused_evidence(chart)
        if evidence:
            snap["telemetry"]["recalledPhysicalEvidence"] = evidence
        origin = dict(goalId=g["id"], goalRevision=g["revision"], thoughtId=g["thoughtId"])
        if g.get("intentionId"):
            origin["intentionId"] = g["intentionId"]
    advisor = resident_atlas.wrap(_ObservedProvider(service, stamp, provider), chart, goal=goal)
    service.brain["physicalWorker"] = "considering the scene"
    try:
        selected, _ = hybrid.select(advisor,mixed,goal)
        operation=selected.get("operation") if selected.get("domain")=="room" else (
            None if selected.get("target") in ("none","done") else dict(action="phone",target=selected["target"],input=selected["input"],view=selected.get("view")))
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
    with w.lock, w.db:
        if not _current(service, stamp):
            return "superseded"
        now = time.time()
        if motor.geometry(motor.facts(w, now)) != motor.geometry(snap["facts"]):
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
            _notice(w, g, origin, "No further physical operation selected. Outcome unverified.", now)
            return "yielded"
        android_action=operation.get("action")=="phone"
        available=w.choices(now,room_only=not android_action)
        if (operation["action"] not in available or
                (available[operation["action"]] and operation.get("target") not in available[operation["action"]])):
            return "scene changed"
        decision = resident_interface.decode({"operation": operation, "intent": goal})
        try:
            if android_action:
                ui,_=hybrid.validate_input(service,selected,mixed,now)
                decision["view"]=ui["view"]
                w.begin(decision,now,resident=True,observed_android=ui,nova_origin=origin)
            else:w.begin(decision, now, resident=True, nova_origin=origin)
        except ValueError as error:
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
                            thoughtId=g["thoughtId"]), status, time.time())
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

