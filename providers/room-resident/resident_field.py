"""One SenseNova field choice, one local authorship, at most one native edit.

Admission, completion and restart reconciliation run under the world lock.
Only the author waits for inference. Private payloads stay off motor telemetry.
"""
from copy import deepcopy
import re
import unicodedata
import hashlib
import threading
import time
from typing import Literal, TypedDict
import uuid

import phone_control
import resident_experience as history
import resident_phone
import resident_sleep


class FieldRequest(TypedDict):
    operationId: str
    goal: dict
    field: dict
    mode: Literal["fill", "append", "replace"]
    purpose: str
    audience: str
    context: dict
    references: dict


def _observation(snapshot):
    # Untrusted non-editor labels supply context, never an instruction. Keep
    # other fields' drafts and account values out of this request.
    return dict(controls=[n["label"] for n in snapshot["ui"]["nodes"]
                          if n.get("label") and not n.get("editable")],
                **{k: snapshot["meta"].get(k) for k in
                   ("view", "screenSHA256", "capturedAt", "frameSequence")})


def remember(service, snapshot, origin, operation):
    """One in-memory observation preceding a native navigation, for e.g. a reply overlay."""
    service._field_source = (origin["goalId"], origin["goalRevision"], snapshot["ui"]["package"],
                             dict(_observation(snapshot), operation=operation))


def request(service, snapshot, selected, goal) -> FieldRequest:
    field = phone_control.observed_editor(snapshot.get("ui"))
    mode, details = selected["target"], selected["input"]
    if not field or selected.get("view") != field["view"] or mode not in ("fill", "append", "replace"):
        raise ValueError("No matching focused text field")
    refs = details.get("references") or {}
    if (refs.get("fieldId") != field["id"] or refs.get("view") != field["view"] or
            refs.get("screenSHA256") != snapshot["meta"].get("screenSHA256")):
        raise ValueError("Field choice no longer matches its observed source")
    if mode == "fill" and field["existingText"]:
        raise ValueError("Fill requires an empty field")
    context = _observation(snapshot)
    previous = getattr(service, "_field_source", None)
    if previous and previous[:3] == (goal["id"], goal["revision"], field["package"]):
        context["earlierObservationBeforeInput"] = deepcopy(previous[3])
    return FieldRequest(operationId=uuid.uuid4().hex, mode=mode, field=field,
                        goal={k:goal[k] for k in ("id", "revision", "goal", "guidance") if k in goal},
                        purpose=goal.get("fieldPurpose") or details.get("purpose") or goal["goal"],
                        audience=goal.get("audience") or details.get("audience") or "unspecified",
                        context=context, references=deepcopy(details.get("references") or {}))


def current(world, origin):
    g = world.s.get("residentMind", {}).get("novaGoal") or {}
    return (g.get("id") == origin["goalId"] and g.get("revision") == origin["goalRevision"]
            and g.get("editVersion", 0) == origin["editVersion"] and g.get("state") == "active"
            and not world.s.get("paused") and not resident_sleep.asleep(world))


def _end(world, pending, status, now, **detail):
    import purpose
    import resident_nova as nova
    mind = world.s["residentMind"]
    if mind.get("fieldAuthor") != pending:
        return
    del mind["fieldAuthor"]
    event = dict(kind="action result", action="author_field", operation=pending["id"],
                 at=now, target=pending["target"], confidence="not executed",
                 observation="Field authoring: " + status + ". No insertion or submission.",
                 fieldResult=dict(pending["binding"], status=status,
                                  seconds=now-pending["start"], **detail))
    nova.completed(world, pending, event)
    purpose.resident_event(world.s, event)
    world.persist()


def reconcile(service):
    """Lost inference cannot be resumed by issuing a second generation or input."""
    w = service.world
    pending = w.s.get("residentMind", {}).get("fieldAuthor")
    if not pending:
        return False
    worker = getattr(service, "_field_worker", None)
    if (not worker or worker[0] != pending["id"] or not worker[1].is_alive()):
        _end(w, pending, "interrupted", time.time())
    elif not current(w, pending["novaOrigin"]) or service.epoch != pending["epoch"] or service.stop.is_set():
        _end(w, pending, "cancelled", time.time())
    else:
        return True
    return False


def start(service, snapshot, selected, origin, now):
    import resident_nova as nova
    w = service.world
    mind = w.s["residentMind"]
    if reconcile(service):
        return "authoring"
    if not current(w, origin):
        raise ValueError("Field purpose superseded")
    req = request(service, snapshot, selected, mind["novaGoal"])
    operation, field = req["operationId"], req["field"]
    pending = dict(id=operation, start=now, action="author_field", target=req["mode"],
                   epoch=service.epoch, binding=dict(package=field["package"], editorId=field["id"],
                   windowId=field["window"]["windowId"], mode=req["mode"], selectedView=field["view"],
                   frameSequence=req["context"]["frameSequence"]))
    mind["fieldAuthor"] = pending
    nova.started(w, pending, origin, now)
    w.persist()
    worker = threading.Thread(target=_run, args=(service, pending, req, snapshot["meta"]),
                              name="resident-field-author", daemon=True)
    service._field_worker = operation, worker
    try:
        worker.start()
    except RuntimeError:
        _end(w, pending, "unavailable", time.time())
        return "author unavailable"
    return "authoring"


def _run(service, pending, req, meta):
    w = service.world
    def cancelled():
        with w.lock:
            return (service.stop.is_set() or service.epoch != pending["epoch"] or
                    w.s.get("residentMind", {}).get("fieldAuthor") != pending or
                    not current(w, pending["novaOrigin"]))
    stage="author-worker"
    try:
        import resident_field_author
        result = resident_field_author.author(service, req, cancelled)
        stage="field-reconciliation"
        with w.lock, w.db:
            if cancelled():
                return _end(w, pending, "cancelled", time.time())
            _finish_author(service, pending, req, meta, result, time.time())
    except Exception as exc:
        # Log only the internal stage and exception class, never a transport
        # diagnostic containing a draft or incidental credentials.
        fault=type(exc).__name__
        with w.lock, w.db:
            _end(w, pending, "unavailable", time.time(), fault=fault if fault.isidentifier() else "Exception", faultStage=stage)


# Direction marks are transport/display formatting, not the semantic content
# of a label. Keep every actual observed and authored string unchanged.
_DIRECTION_MARKS = dict.fromkeys(map(ord, "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"))


def _semantic_label(value):
    return unicodedata.normalize("NFC", value.translate(_DIRECTION_MARKS)).strip()


def _bound_context(req, result, current_controls):
    """Compare actual context dependencies, not the entire accessibility page.

    The native editor and goal identity are validated separately. Optional
    local authorship references bind only the exact observations needed to
    compose text or identify the recipient/subject. The original labels are
    retained for the model and review, including unrelated suggestions.
    """
    controls = req["context"]["controls"]
    labels = [_semantic_label(value) for value in controls]
    current = {_semantic_label(value) for value in current_controls}
    value = _semantic_label(result["text"])
    explicit = result.get("contextDependencies")
    indices = {i for i in (explicit or []) if type(i) is int and 0 <= i < len(labels)}
    goal = req.get("goal") or {}
    purpose = [req.get("purpose", ""), goal.get("goal", ""), goal.get("guidance", "")]
    # A quoted current label can identify the subject, unlike a coincidental
    # search/history/layout label. The authored literal itself is supplied
    # content, not a dependency on its simultaneous display elsewhere.
    pattern = r""" "([^"]+)" | “([^”]+)” | (?<!\w)'(.+?)'(?!\w) | ‘(.+?)’(?!\w) """
    quoted = {_semantic_label(next(x for x in match.groups() if x is not None))
              for text in purpose if isinstance(text, str)
              for match in re.finditer(pattern, text, re.VERBOSE | re.DOTALL)}
    indices.update(i for i,label in enumerate(labels) if label and label in quoted and label != value)
    # A declared audience supplies actual scope when it appears in a current
    # label. The default advisory text is not an audience identity.
    audience = req.get("audience")
    if isinstance(audience,str) and audience not in (
        "", "unspecified", "As specified by the goal and guidance. If unclear and material, request more context."):
        name = _semantic_label(audience)
        if name:
            match = re.compile(r"(?<!\w)"+re.escape(name)+r"(?!\w)", re.IGNORECASE)
            indices.update(i for i,label in enumerate(labels) if match.search(label))
    # Older replies may not declare dependencies. If a sole observed label
    # provides all of the contextual evidence and the value was not explicitly
    # supplied, retain it rather than treating its replacement as the same
    # context. Never elevate an entire page of labels to dependencies.
    distinct = {label for label in labels if label}
    if explicit is None and not indices and len(distinct) == 1 and value not in quoted:
        indices.update(i for i,label in enumerate(labels) if label and label != value)
    return dict(referenceIndices=sorted(indices),
                missingIndices=sorted(i for i in indices if labels[i] not in current))


def _finish_author(service, pending, req, meta, result, now):
    import sensenova_android as hybrid
    w = service.world
    mind = w.s["residentMind"]
    if mind.get("fieldAuthor") != pending or req["operationId"] != pending["id"]:
        return
    origin, operation = pending["novaOrigin"], pending["id"]
    if not current(w, origin):
        return _end(w, pending, "cancelled", now)
    status = result["status"]
    w.db.execute("CREATE TABLE IF NOT EXISTS resident_field_payloads(operation TEXT PRIMARY KEY, payload TEXT NOT NULL)")
    if status in ("insufficient_context", "changed") and result.get("reason"):
        w.db.execute("INSERT INTO resident_field_payloads VALUES(?,?)", (operation, result["reason"]))
        pending["binding"]["reasonRef"] = "field:"+operation
    if status != "authored":
        if status not in ("insufficient_context", "changed", "cancelled", "unavailable"):
            status = "invalid_response"
        detail={}
        if status=="unavailable":
            import resident_field_author
            detail=resident_field_author.durable_diagnostic(result)
        return _end(w, pending, status, now, **detail)
    text = result["text"]
    if not isinstance(text, str) or not text:
        return _end(w, pending, "invalid_response", now)
    # Local-only lookup. The same ID links generation, native readback and
    # any late Android observations in the existing experience journal.
    w.db.execute("INSERT INTO resident_field_payloads VALUES(?,?)", (operation, text))
    info = pending["binding"]
    info.update(payloadRef="field:"+operation, authorSeconds=now-pending["start"])
    ui, _, fresh = hybrid._meta(service, now)
    info.update(currentView=fresh.get("view"), currentFrame=fresh.get("frameSequence"))
    field = phone_control.observed_editor(ui)
    matched=fresh["matched"]
    same=phone_control.same_editor(req["field"],field)
    # Actual source and native focused field are mandatory. Compare only
    # meaningful bound context instead of incidental page-wide label churn.
    info["bindingValidation"]=dict(matched=matched,sameEditor=same)
    if not matched or not same:
        return _end(w, pending, "field_changed", now)
    context=_bound_context(req,result,_observation(dict(ui=ui,meta=fresh))["controls"])
    info["bindingValidation"].update(context)
    if context["missingIndices"]:
        return _end(w, pending, "field_changed", now)
    value = field["existingText"]+text if req["mode"] == "append" else text
    if field["existingText"] == value:
        return _end(w, pending, "unchanged", now)
    try:
        decision = phone_control.bound_edit(field, value, operation)
    except ValueError:
        return _end(w, pending, "constraint_mismatch", now)
    try:
        if not resident_phone.independent(w.s):
            return _end(w, pending, "interrupted", now)
        ui, _ = hybrid.validate_input(service, decision, {"meta":fresh}, now)
        decision.update(intent=req["purpose"], text="")
        # World.begin commits the phase transition together with the native
        # activity. There is no gap where recovery could restart generation.
        w.begin(decision, now, resident=True, observed_android=ui,
                nova_origin=dict(origin, fieldEdit=dict(info, started=pending["start"], operation=operation)))
    except ValueError:
        # begin() owns an inner transaction. A rejected admission can also
        # roll back the payload referenced by the resulting local receipt.
        w.db.execute("INSERT OR IGNORE INTO resident_field_payloads VALUES(?,?)", (operation, text))
        _end(w, pending, "admission_changed", now)


def native_started(world, activity, origin):
    """Promote the existing pending row in place. Preserve other resource owners."""
    import resident_nova as nova
    mind = world.s["residentMind"]
    del mind["fieldAuthor"]
    activity["novaOrigin"] = origin
    for row in nova._pending(mind["novaGoal"]):
        if row["operation"] == activity["id"]:
            row.update(action="phone", target=activity["target"], status="awaiting field readback")
    history.put(world.db, dict(kind="field insertion admitted", operation=activity["id"],
                               action="phone", target=activity["target"], at=activity["start"], **origin))


def acknowledge(activity, data):
    binding = activity["novaOrigin"]["fieldEdit"]
    verified = (data["ok"] and data.get("editorVerified") is True
                and data.get("editorOperationId") == activity["id"]
                and data.get("editorId") == binding["editorId"]
                and data.get("editorTextDigest") ==
                    hashlib.sha256(activity["input"]["text"].encode("utf-8")).hexdigest())
    activity["fieldVerified"] = bool(verified)
    if not verified and data.get("inputStarted") is not False:
        activity["outcomeUncertain"] = True


def result(activity, event):
    binding = activity["novaOrigin"]["fieldEdit"]
    status = ("inserted" if activity.get("fieldVerified") else
              "not_inserted" if event["confidence"] == "not executed" else "uncertain")
    event["fieldResult"] = dict(binding, status=status, seconds=event["at"]-binding["started"])
    event["observation"] = ("Exact field value read back. No submission." if status == "inserted" else
                            "Field insertion "+status+". No submission.")
    if status == "uncertain":
        event["confidence"] = "unknown"
