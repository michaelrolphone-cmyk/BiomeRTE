"""Append-only, provenance-labelled motion episodes; collection only, never training.

All source evidence stays in its original tables. Each extraction has its own
immutable manifest and content revision. Physical clocks are not WAN arrival
clocks. A command, an actual movement, a target's movement and achievement are
separate observations; missing evidence is None, never reconstructed.
"""
import collections
import hashlib
import json
import logging
import math
import sqlite3
import time
import zlib
from copy import deepcopy

VERSION = "motion-episodes-v1"
FEATURE_SCHEMA = "native-physical-keyframes-v1"
LABEL_SCHEMA = "observed-operation-outcomes-v1"
MANIFEST = {
    "datasetVersion": VERSION,
    "featureSchema": FEATURE_SCHEMA,
    "labelSchema": LABEL_SCHEMA,
    "tensorInputSchema": None,
    "tensorOutputSchema": None,
    "trainingEnabled": False,
    "units": "native source units; world positions metres, native clock/progress as recorded",
    "episodeIdentity": "native operation ID; nonexecuted selections aggregate exact goal ID/revision or thought/manual receipt",
    "selection": {
        "admission": "one actual physical operation, not idle, digital Android input or instant configuration",
        "keyframes": "first, last, nearest quarter/half/three-quarter actual phase, largest observed joint displacement, categorical hold/contact/constraint/revision transitions",
        "retention": "all raw source references stay queryable; selected full measured records copied; no interpolation, no hard maximum",
        "nonexecution": "one revision group for repeated no-execution selections; update on semantic change or goal/revision closure; exact event references retained",
    },
    "labels": {
        "success": "explicit verified native operation witness, not broad goal achievement",
        "failure": "recorded operation failure, with execution/actual motion described separately",
        "measured-completion": "recorded completion with actual measurement, intended effect not independently verified",
        "no-op": "explicit nonexecution/no action selected; no motion or positive example claimed",
        "unknown": "missing, uncertain, contradictory or incomplete evidence",
    },
}
LOG = logging.getLogger(__name__)
EVENT_KINDS = {"decision and dispatch result", "action result", "action not executed",
               "physical selection", "resident physical goal", "historical decision"}
MANUAL_TERMINAL = {"operation-complete", "operation-failed", "not-started",
                   "input-accepted", "no-change-observed", "effect-unverified",
                   "no-action-selected", "goal-reported-complete", "error",
                   "action-unavailable", "selection-unavailable", "outcome-unknown"}
WORLD_FIELDS = ("x", "z", "yaw", "distance", "posture", "clock", "physicalEpoch",
                "roomRevision", "phoneHeld", "phoneLocation", "objects", "outfit",
                "wardrobeFitScales", "nativeBodyPose", "nativeBodyPosture",
                "jointOffsets", "faceChannels", "expression", "hair", "hairSet",
                "makeup", "makeupLayers", "lamp", "closetOpen", "ringLight", "fabricHold")
PLAN_FIELDS = ("action", "target", "start", "duration", "poses", "destination",
               "destinationLabel", "articulationPlan", "facePlan", "fabricOperation",
               "textileOperation", "rigidContact", "motor", "groom", "lookTarget",
               "requireGroomContact", "limitedPose", "physicalFrame", "ownerGarment")
INTENT_FIELDS = ("intent", "expectedEffect", "originalIntent", "intentionId",
                 "goalId", "goalRevision", "thoughtId")
PARAM_FIELDS = ("action", "target", "hand", "uv", "point", "start", "goal",
                "x", "y", "z", "yaw", "pitch", "roll", "pressure", "seconds",
                "duration", "destination", "position", "joints", "jointOffsets",
                "jointAngles", "faceChannels", "bodyPose", "pose", "movement",
                "name", "label", "approach", "articulationPlan", "facePlan",
                "fabricOperation", "textileOperation")
MOTION_FIELDS = ("movement", "travelM", "rootDisplacementM", "root", "elapsedS", "actualHand",
                 "approach", "evidence", "physicalFrame", "posture", "bodyPose")
TARGET_FIELDS = ("requestedM", "materialM", "materialDisplacementM",
                 "objectDisplacementM", "object", "destination", "target", "objectPosition", "finalPosition")
CONTACT_FIELDS = ("contact", "grip", "hand", "contactNodes", "contactTest",
                  "handToClothMm", "padToClothMm", "padSeparationMm",
                  "indexRadiusMm", "thumbRadiusMm", "effect", "force",
                  "slipM", "verification", "gripState", "hands", "measuredSupportSamples", "reading", "obstruction")
SCHEMAS = (
    """CREATE TABLE IF NOT EXISTS motion_dataset_manifests(
      version TEXT PRIMARY KEY, body TEXT NOT NULL, created REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS motion_dataset_cursor(
      version TEXT PRIMARY KEY, events INTEGER NOT NULL DEFAULT 0,
      outcomes INTEGER NOT NULL DEFAULT 0, boundaries INTEGER NOT NULL DEFAULT 0,
      manual INTEGER NOT NULL DEFAULT 0, contexts INTEGER NOT NULL DEFAULT 0,
      active TEXT, goal TEXT, goal_revision INTEGER, goal_state TEXT,
      initialized INTEGER NOT NULL DEFAULT 0,
      checked REAL, error TEXT)""",
    """CREATE TABLE IF NOT EXISTS motion_dataset_contexts(
      operation TEXT NOT NULL, stage TEXT NOT NULL, digest TEXT NOT NULL,
      observed REAL NOT NULL, body BLOB NOT NULL,
      PRIMARY KEY(operation,stage,digest))""",
    """CREATE TABLE IF NOT EXISTS motion_dataset_event_refs(
      seq INTEGER NOT NULL, identity TEXT NOT NULL, operation TEXT, goal TEXT,
      revision INTEGER, thought TEXT, kind TEXT NOT NULL, action TEXT, target TEXT,
      PRIMARY KEY(seq,identity))""",
    "CREATE INDEX IF NOT EXISTS motion_dataset_by_operation ON motion_dataset_event_refs(operation)",
    "CREATE INDEX IF NOT EXISTS motion_dataset_by_goal ON motion_dataset_event_refs(goal,revision)",
    "CREATE INDEX IF NOT EXISTS motion_dataset_by_thought ON motion_dataset_event_refs(thought)",
    """CREATE TABLE IF NOT EXISTS motion_dataset_episodes(
      version TEXT NOT NULL, episode TEXT NOT NULL, revision INTEGER NOT NULL,
      digest TEXT NOT NULL, occurred REAL, label TEXT NOT NULL,
      raw_samples INTEGER NOT NULL, selected_samples INTEGER NOT NULL,
      created REAL NOT NULL, body BLOB NOT NULL,
      PRIMARY KEY(version,episode,revision), UNIQUE(version,episode,digest))""",
    """CREATE TABLE IF NOT EXISTS motion_dataset_faults(
      version TEXT NOT NULL, source TEXT NOT NULL, reference TEXT NOT NULL,
      error TEXT NOT NULL, observed REAL NOT NULL,
      PRIMARY KEY(version,source,reference,error))""",
)

def _json(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode()
def _digest(x):
    return hashlib.sha256(x).hexdigest()
def _pack(x):
    return zlib.compress(_json(x), 6)
def _unpack(x):
    return json.loads(zlib.decompress(x))
def _fields(x, names):
    return {k:deepcopy(x[k]) for k in names if k in x} if isinstance(x,dict) else {}
def _dict(x):
    return x if isinstance(x,dict) else {}
def _string(x):
    return x if isinstance(x,str) and x else None
def _real(x):
    return x if type(x) in (int,float) and math.isfinite(x) else None
def _tables(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
def physical_action(action,target=None):
    # Use the actual existing capability taxonomy, not a task-specific
    # classifier. Android-only inputs and configuration are not body motions.
    if not isinstance(action,str) or action in {"phone","phone_result","sleep"}:
        return False
    from resident_sensorimotor import NON_MOTOR
    if action in NON_MOTOR or action=="ring_light" and target=="set":
        return False
    import resident_interface as interface
    return action in interface.ROOM_EFFECTS or action in interface.ROOM_VARIANT_EFFECTS

MANIFEST_JSON=_json(MANIFEST).decode()

def initialize(db):
    # Fast path on ordinary state persistence. DDL only when establishing
    # a new version. Never modify the immutable definition in place.
    try:
        existing=db.execute("SELECT body FROM motion_dataset_manifests WHERE version=?",(VERSION,)).fetchone()
        cursor=db.execute("SELECT 1 FROM motion_dataset_cursor WHERE version=?",(VERSION,)).fetchone()
    except sqlite3.OperationalError:
        existing=cursor=None
    if existing and existing[0]!=MANIFEST_JSON:
        raise ValueError("Motion dataset version must change with its manifest")
    if existing and cursor:return
    for statement in SCHEMAS:db.execute(statement)
    db.execute("INSERT OR IGNORE INTO motion_dataset_manifests VALUES(?,?,?)",(VERSION,MANIFEST_JSON,time.time()))
    db.execute("INSERT OR IGNORE INTO motion_dataset_cursor(version) VALUES(?)",(VERSION,))

def _isolated(db, fn):
    # Do not let collection create a motor gate or commit an existing World
    # transaction. On failure, the original evidence remains durable and a
    # later refresh can retry. Error details do not copy private payloads.
    opened=False
    try:
        db.execute("SAVEPOINT motion_dataset_write");opened=True
        result=fn()
        db.execute("RELEASE motion_dataset_write");opened=False
        return result
    except Exception as exc:
        if opened:
            try:
                db.execute("ROLLBACK TO motion_dataset_write")
                db.execute("RELEASE motion_dataset_write")
            except sqlite3.Error:pass
        LOG.warning("Motion episode collection deferred: %s",type(exc).__name__)
        try:
            db.execute("UPDATE motion_dataset_cursor SET error=? WHERE version=?",
                       (type(exc).__name__,VERSION))
        except sqlite3.Error: pass
        return None

def _context(db, operation, stage, now, value):
    initialize(db)
    body=_pack(value)
    return db.execute("INSERT OR IGNORE INTO motion_dataset_contexts VALUES(?,?,?,?,?)",
                      (operation,stage,_digest(_json(value)),now,body)).rowcount

def admit(db, action, decision, state, now, origin=None):
    return _isolated(db,lambda:_admit(db,action,decision,state,now,origin))

def _admit(db, action, decision, state, now, origin=None):
    if not physical_action(action.get("action"),action.get("target")) or not action.get("id"):
        return
    # Preserve the actual command before execution, not a predicted endpoint.
    plan=_fields(action,PLAN_FIELDS)
    if isinstance(action.get("phases"),list):
        plan["phases"]=[_fields(_dict(p).get("motion"),PLAN_FIELDS) for p in action["phases"]]
    learned=action.get("learnedMotion")
    if isinstance(learned,dict):
        plan["learnedMotion"]=_fields(learned,("id","name","revision","generation","skillId","label"))
    value=dict(source="native admission",operation=action["id"],at=now,
               action=action["action"],target=action.get("target",""),
               intention=_fields(decision,INTENT_FIELDS),origin=_fields(origin,INTENT_FIELDS),
               command=_fields(decision,PARAM_FIELDS),planned=plan,
               worldBefore=_fields(state,WORLD_FIELDS),
               observedDecisionState=_fields(action.get("residentExperienceBefore"),WORLD_FIELDS),
               actor="owner-assisted" if action.get("ownerGarment") else
                     "manual Room command" if action.get("manualRoomCommand") else
                     "resident" if action.get("autonomousResident") else "native Room operation")
    return _context(db,action["id"],"admitted",now,value)

def finish(db, action, outcome, state, now, error):
    return _isolated(db,lambda:_finish(db,action,outcome,state,now,error))

def _finish(db, action, outcome, state, now, error):
    if not physical_action(action.get("action"),action.get("target")) or not action.get("id"):
        return
    value=dict(source="native terminal receipt",operation=action["id"],at=now,
               action=action["action"],target=action.get("target",""),
               notExecuted=action.get("notExecuted"),uncertain=action.get("outcomeUncertain"),
               error=error,receipt=deepcopy(outcome),
               fabricReceipt=deepcopy(action.get("fabricReceipt")),
               groomReceipt=deepcopy(action.get("groomReceipt")),
               worldAfter=_fields(state,WORLD_FIELDS))
    return _context(db,action["id"],"completed",now,value)

def _event_row(seq,identity,body):
    return (seq,identity,json.loads(body))
def _events(db,condition,params=()):
    q=("SELECT e.seq,e.identity,e.body FROM motion_dataset_event_refs i "
       "JOIN resident_experience_events e ON e.seq=i.seq AND e.identity=i.identity WHERE "+condition+" ORDER BY e.seq")
    return [_event_row(*r) for r in db.execute(q,params)]
def _event_ref(row):
    seq,identity,event=row
    return {"table":"resident_experience_events","seq":seq,"sha256":identity,
            "kind":event.get("kind")}

def _event_values(row):
    # Exact observed evidence, not model reasoning or private Android text.
    _,_,e=row
    return dict(ref=_event_ref(row), **_fields(e,("kind","source","operation","at","action","target",
        "intent","originalIntent","expectedEffect","intentionId","thoughtId","goalId","goalRevision",
        "status","executed","goalOutcome","confidence","observation","outcome","parameters",
        "world","worldBefore","worldAfter","before","after","physical","fabricContact","nativeMotionEvidence")))

def _goals(db,events):
    keys={(e.get("goalId"),e.get("goalRevision")) for _,_,e in events
          if _string(e.get("goalId")) and type(e.get("goalRevision")) is int}
    out=[]
    for goal,rev in sorted(keys):
        out.extend(_events(db,"i.goal=? AND i.revision=? AND i.kind='resident physical goal'",(goal,rev)))
    return out

def _categorical(record):
    # Aggregate sensor contact identities, not per-probe triangles, exact
    # coordinates or fluctuating pressure. All detailed data remains raw.
    n=_dict(record.get("nativeContact"))
    t=_dict(record.get("textileContact"))
    grip=_dict(_dict(record.get("beddingContact")).get("grip"))
    pad=_dict(_dict(record.get("padFeedback")).get("readings"))
    touched=set()
    for row in _dict(record.get("tactile")).get("contacts") or []:
        if not isinstance(row,dict):continue
        if (_real(row.get("clearanceM")) is not None and row["clearanceM"]<=0
                or row.get("status") in ("contact","overlap","touching")):
            touched.add(tuple(str(row.get(k,"")) for k in ("hand","kind","mesh","surface")))
    def contacts(x):
        return sorted({str(c.get("object","")) for c in x if isinstance(c,dict)})
    def hold_ids(x):
        if isinstance(x,dict):return tuple(sorted(str(k) for k,v in x.items() if v is not False and v is not None))
        if isinstance(x,list):return tuple(sorted({str(_dict(v).get("id") or _dict(v).get("item") or v) if not isinstance(v,dict) or v.get("id") or v.get("item") else "held" for v in x}))
        return ()
    env=set()
    for part in _dict(_dict(record.get("environment")).get("parts")).values():
        if isinstance(part,dict):env.update(contacts(part.get("contacts") or []))
    surfaces=sorted((name,_dict(row).get("accepted"),tuple(sorted(str(k) for k in _dict(_dict(row).get("contacts")))))
                    for name,row in _dict(t.get("surfaces")).items())
    return (record.get("posture"),record.get("phoneHeld"),record.get("revision"),
            _dict(record.get("quiltMeasurement")).get("epoch"),record.get("status"),
            tuple(sorted(_dict(record.get("constraints")))),
            tuple(sorted(_dict(record.get("bodyPoseConstraints")))),
            hold_ids(n.get("holds")),tuple(sorted(touched)),tuple(sorted(env)),
            tuple(contacts(_dict(record.get("support")).get("contacts") or [])),
            t.get("accepted"),tuple(surfaces),grip.get("hand"),
            tuple(sorted((side,_dict(v).get("id"),_dict(v).get("held"),_dict(v).get("lost")) for side,v in pad.items())))

def _frame_ref(op, clock, progress, raw, value):
    f=_dict(value.get("physicalFrame"))
    q=_dict(value.get("quiltMeasurement"));qc=_dict(q.get("clock"))
    return dict(table="native_motion_samples",operation=op,clock=clock,progress=progress,
                sha256=_digest(raw),bodyRevision=value.get("revision"),
                physicalFrame=_fields(f,("id","clock","elapsed")),
                quiltMeasurement={"epoch":q.get("epoch"),"clock":qc,"settled":q.get("settled")} if q else None,
                materialAlignment="separate measured stream; use the recorded material clock, never arrival time" if q else None)

def _distance2(a,b):
    if not isinstance(a,(list,tuple)) or not isinstance(b,(list,tuple)) or len(a)!=3 or len(b)!=3:
        return -1
    if not all(_real(x) is not None for x in (*a,*b)):return -1
    return sum((x-y)**2 for x,y in zip(a,b))

def _keyframes(db,op,tables):
    if "native_motion_samples" not in tables:return [],[]
    keep={};refs=[];prev=None;prior_sig=None;start=None
    milestones={phase:None for phase in (.25,.50,.75)}
    peaks={part:None for part in ("Pelvis","HandL","HandR","any joint")}
    def add(entry,reason):
        ref,value=entry
        key=(ref["clock"],ref["progress"],ref["sha256"])
        if key not in keep:keep[key]=dict(ref=ref,reasons=set(),measurement=value)
        keep[key]["reasons"].add(reason)
    for clock,progress,raw in db.execute(
        "SELECT clock,progress,body FROM native_motion_samples WHERE operation=? ORDER BY clock,progress",(op,)):
        value=_unpack(raw)
        ref=_frame_ref(op,clock,progress,raw,value);refs.append(ref)
        entry=(ref,value)
        sig=_categorical(value)
        positions=_dict(value.get("positions"))
        if prev is None:
            add(entry,"earliest actual observation");start=positions
        elif sig!=prior_sig:
            add(prev,"before observed contact/support/revision transition")
            add(entry,"after observed contact/support/revision transition")
        for phase in milestones:
            if _real(progress) is None:continue
            distance=abs(progress-phase)
            old=milestones[phase]
            if old is None or distance<old[0]:milestones[phase]=(distance,entry)
        for part in peaks:
            d=(max((_distance2(start.get(k),v) for k,v in positions.items()),default=-1)
               if part=="any joint" else _distance2(start.get(part),positions.get(part)))
            if d>=0 and (peaks[part] is None or d>peaks[part][0]):peaks[part]=(d,entry)
        prev=entry;prior_sig=sig
    if prev:add(prev,"latest actual observation")
    for phase,v in milestones.items():
        if v:add(v[1],"nearest measured phase "+str(phase))
    for part,v in peaks.items():
        if v and v[0]>0:add(v[1],"largest observed displacement: "+part)
    frames=[]
    for item in sorted(keep.values(),key=lambda x:(x["ref"]["clock"],x["ref"]["progress"])):
        frames.append(dict(ref=item["ref"],reasons=sorted(item["reasons"]),measurement=item["measurement"]))
    return refs,frames

def _boundaries(db,op,tables):
    if "native_motion_boundaries" not in tables:return []
    return [dict(ref={"table":"native_motion_boundaries","operation":op,"stage":stage,"sha256":_digest(raw)},
                 measurement=_unpack(raw)) for stage,raw in db.execute(
                 "SELECT stage,body FROM native_motion_boundaries WHERE operation=? ORDER BY CASE stage WHEN 'before' THEN 0 WHEN 'after' THEN 1 ELSE 2 END",(op,))]

def _contexts(db,op):
    return [dict(ref={"table":"motion_dataset_contexts","operation":op,"stage":stage,"sha256":digest},
                 record=_unpack(raw)) for stage,digest,raw in db.execute(
                 "SELECT stage,digest,body FROM motion_dataset_contexts WHERE operation=? ORDER BY observed,rowid",(op,))]

def _manual_value(key,raw):
    m=json.loads(raw)
    return dict(ref={"table":"sensenova_manual_commands","id":key,"sha256":_digest(raw.encode())},
                **_fields(m,("operationId","sessionId","continueFrom","createdAt","updatedAt","completedAt",
                             "command","status","executed","remainingGoal","meaning","actualResult",
                             "before","after","changes","outcome")),
                selected=_fields(m.get("selected"),PARAM_FIELDS))
def _manual_records(db,op,tables):
    if "sensenova_manual_commands" not in tables:return []
    return [_manual_value(key,raw) for key,raw in db.execute(
        "SELECT id,receipt FROM sensenova_manual_commands WHERE json_extract(receipt,'$.operationId')=? ORDER BY id",(op,))]

def _native_outcome(db,op,tables):
    if "native_motion_outcomes" not in tables:return None
    row=db.execute("SELECT finished,body FROM native_motion_outcomes WHERE operation=?",(op,)).fetchone()
    return dict(ref={"table":"native_motion_outcomes","operation":op,"sha256":_digest(row[1])},
                record=_unpack(row[1])) if row else None

def _verified_receipt(receipt, fabric=None):
    receipt=_dict(receipt)
    if receipt.get("ok") is False or receipt.get("uncertain") is True:return False
    art=_dict(receipt.get("articulation"));face=_dict(receipt.get("face"))
    rigid=_dict(receipt.get("rigidContact"));tool=_dict(receipt.get("toolContact"))
    return (art.get("requestedControlsReached") is True and art.get("fittedBodyStatus")!="measured" and receipt.get("receiptStatus")!="measured-partial"
            or face.get("requestedControlsReached") is True and receipt.get("receiptStatus")!="measured-partial"
            or tool.get("verification")=="observed-contact"
            or _dict(fabric).get("ok") is True
            or (type(rigid.get("acceptedSamples")) is int and rigid["acceptedSamples"]>0 and
                rigid.get("gripState") in ("held","released") and not rigid.get("error") and receipt.get("ok") is True))

def _labels(outcome,contexts,events,manual,frames,boundaries,active):
    n=_dict(_dict(outcome).get("record"))
    completion=[c["record"] for c in contexts if c["ref"]["stage"]=="completed"]
    terminal=[e for e in events if e.get("kind")=="action result"]+[m for m in manual if m.get("status") in MANUAL_TERMINAL]
    statuses=[e.get("status") for e in terminal]+[n.get("status")]
    confidence=[e.get("confidence") for e in terminal]
    no_exec=any(e.get("executed") is False for e in terminal) or any(e.get("notExecuted") is True for e in completion)
    executed=any(e.get("executed") is True for e in terminal)
    uncertain=any(e.get("uncertain") is True for e in completion) or "outcome-unknown" in statuses or "unknown" in confidence or "effect-unverified" in statuses
    failed=n.get("status")=="failed" or "operation-failed" in statuses or "observed failure" in confidence or any(bool(c.get("error")) for c in completion)
    verified=n.get("status")=="verified" or _verified_receipt(n.get("receipt")) or any(_verified_receipt(c.get("receipt"),c.get("fabricReceipt")) for c in completion)
    # An explicit operation verification and a later contradictory terminal
    # receipt cannot both be treated as a positive label.
    conflict=(verified and (failed or "no-change-observed" in statuses)) or (no_exec and executed)
    measured=bool(frames or boundaries or any(e.get("worldBefore") is not None and e.get("worldAfter") is not None for e in terminal)
                  or any(m.get("before") is not None and m.get("after") is not None and m.get("changes") for m in manual))
    complete=bool(n or completion or terminal or any(b["ref"]["stage"]=="after" for b in boundaries))
    if conflict or uncertain:
        label="unknown"
    elif no_exec:
        label="no-op"
    elif failed:
        label="failure"
    elif "no-change-observed" in statuses or "input-accepted" in statuses:
        label="unknown"
    elif verified:
        label="success"
    elif complete and measured:
        label="measured-completion"
    else:
        label="unknown"
    return dict(schema=LABEL_SCHEMA,label=label,operationSucceeded=True if label=="success" else False if label=="failure" else None,
                execution="not-executed" if no_exec and not conflict else "executed" if executed else
                    "native measurement available; execution/effect not inferred" if frames else "unknown",
                actualTrajectoryMeasured=bool(frames),terminal=complete,active=active,
                goalAchievement="unverified",conflictingEvidence=conflict,
                outcomeUncertain=uncertain,sourceStatuses=[s for s in statuses if s is not None])

def _operation(db,op,tables,active):
    native=_native_outcome(db,op,tables)
    contexts=_contexts(db,op)
    manual=_manual_records(db,op,tables)
    boundaries=_boundaries(db,op,tables)
    # Index-only classification avoids reading unrelated conversation or
    # Android event payloads. Only exact physical operation rows are joined.
    metadata=[dict(action=a,target=t) for a,t in db.execute(
        "SELECT DISTINCT action,target FROM motion_dataset_event_refs WHERE operation=?",(op,))]
    candidates=([_dict(_dict(native).get("record"))]+[c["record"] for c in contexts]+metadata+
        [_dict(m.get("selected")) for m in manual]+[_dict(b["measurement"].get("command")) for b in boundaries])
    act=next((c for c in candidates if physical_action(c.get("action"),c.get("target"))),None)
    if not act and not any(c.get("action") for c in candidates) and "native_motion_samples" in tables:
        first=db.execute("SELECT body FROM native_motion_samples WHERE operation=? ORDER BY clock,progress LIMIT 1",(op,)).fetchone()
        if first:
            row=_unpack(first[0])
            if physical_action(row.get("action"),row.get("target")):act=row
    if not act:return None
    erows=_events(db,"i.operation=?",(op,)) if "resident_experience_events" in tables else []
    action=act["action"];target=act.get("target","")
    erecords=[_event_values(e) for e in erows]
    terminal=bool(native or any(c["ref"]["stage"]=="completed" for c in contexts) or
                  any(e.get("kind")=="action result" for e in erecords) or any(m.get("status") in MANUAL_TERMINAL for m in manual) or
                  any(b["ref"]["stage"]=="after" for b in boundaries))
    if not terminal and active==op:return None
    refs,frames=_keyframes(db,op,tables)
    if not terminal and not refs and not boundaries:return None
    goals=[_event_values(e) for e in _goals(db,erows)] if erows else []
    label=_labels(native,contexts,erecords,manual,frames,boundaries,active==op)
    physical=[dict(ref=e["ref"],measurement=e["physical"]) for e in erecords if isinstance(e.get("physical"),dict)]
    for c in contexts:
        p=_dict(c["record"].get("receipt")).get("physical")
        if isinstance(p,dict):physical.append(dict(ref=c["ref"],measurement=p))
    intentions=[]
    for e in erecords+goals:
        v=_fields(e,INTENT_FIELDS)
        if any(v.get(k) is not None for k in ("intent","originalIntent","expectedEffect","goalId","intentionId")):
            intentions.append(dict(ref=e["ref"],values=v))
    for c in contexts:
        if c["ref"]["stage"]=="admitted":
            record=c["record"];v=dict(_dict(record.get("intention")),**_dict(record.get("origin")))
            if v:intentions.append(dict(ref=c["ref"],values=v))
    for m in manual:
        if m.get("command"):intentions.append(dict(ref=m["ref"],values={"manualCommand":m["command"]}))
    times=[_real(x.get("at")) for x in erecords+goals]+[_real(c["record"].get("at")) for c in contexts]+[_real(_dict(_dict(native).get("record")).get("started"))]+[_real(m.get("createdAt")) for m in manual]
    return dict(datasetVersion=VERSION,featureSchema=FEATURE_SCHEMA,labelSchema=LABEL_SCHEMA,
        episode="operation:"+op,kind="native-operation",operationId=op,action=action,target=target,
        occurred=min((v for v in times if v is not None),default=None),label=label,
        intention=intentions or None,goals=goals,
        inputs=dict(admissions=[c for c in contexts if c["ref"]["stage"]=="admitted"],
                    observedDecisions=[e for e in erecords if e.get("kind") in ("decision and dispatch result","historical decision")],
                    endpointBefore=[dict(ref=e["ref"],world=e.get("worldBefore",e.get("before"))) for e in erecords if e.get("worldBefore") is not None or e.get("before") is not None],
                    manualSelected=[dict(ref=m["ref"],selected=m.get("selected"),before=m.get("before")) for m in manual],
                    earliestMeasured=frames[0]["ref"] if frames else None),
        outputs=dict(executedTrajectory=frames,nativeOutcome=native,terminalReceipts=[c for c in contexts if c["ref"]["stage"]=="completed"],
                     actionResults=[e for e in erecords if e.get("kind")=="action result"],manualReceipts=manual,
                     executedMovement=[dict(ref=p["ref"],values=_fields(p["measurement"],MOTION_FIELDS)) for p in physical],
                     targetMotion=[dict(ref=p["ref"],values=_fields(p["measurement"],TARGET_FIELDS)) for p in physical],
                     contact=[dict(ref=p["ref"],values=_fields(p["measurement"],CONTACT_FIELDS)) for p in physical]),
        evidence=dict(rawSampleRefs=refs,boundaries=boundaries,experienceRefs=[e["ref"] for e in erecords],
                      note="Missing channel/trajectory is unknown. Frame clocks, epochs and accepted material ticks are independent; never join by receipt arrival."),
        counts=dict(rawSamples=len(refs),selectedSamples=len(frames)))

def _selection_episode(key,events,goals=(),manual=()):
    records=[_event_values(e) for e in events]
    variants={}
    for e in records:
        val=_fields(e,("action","target","status","parameters","executed","goalOutcome"))
        token=_digest(_json(val))
        row=variants.setdefault(token,dict(values=val,count=0,first=e["ref"],last=e["ref"]))
        row["count"]+=1;row["last"]=e["ref"]
    for m in manual:
        val=dict(m.get("selected") or {},status=m.get("status"),executed=m.get("executed"))
        token=_digest(_json(val))
        row=variants.setdefault(token,dict(values=val,count=0,first=m["ref"],last=m["ref"]))
        row["count"]+=1;row["last"]=m["ref"]
    goal_records=[_event_values(e) for e in goals]
    intentions=[dict(ref=e["ref"],values=_fields(e,INTENT_FIELDS)) for e in goal_records+records if _fields(e,INTENT_FIELDS)]
    intentions += [dict(ref=m["ref"],values={"manualCommand":m["command"]}) for m in manual if m.get("command")]
    times=[_real(e.get("at")) for e in records]+[_real(m.get("createdAt")) for m in manual]
    return dict(datasetVersion=VERSION,featureSchema=FEATURE_SCHEMA,labelSchema=LABEL_SCHEMA,
        episode=key,kind="nonexecuted-selection",operationId=None,
        occurred=min((v for v in times if v is not None),default=None),
        label=dict(schema=LABEL_SCHEMA,label="no-op",operationSucceeded=None,execution="not-executed",
                   actualTrajectoryMeasured=False,terminal=True,goalAchievement="unverified"),
        intention=intentions or None,goals=goal_records,
        inputs=dict(selectionVariants=list(variants.values()),earliestMeasured=None),
        outputs=dict(executedTrajectory=[],nativeOutcome=None,executedMovement=[],targetMotion=[],contact=[],
                     selectionReceipts=records,manualReceipts=list(manual)),
        evidence=dict(rawSampleRefs=[],boundaries=[],experienceRefs=[e["ref"] for e in records],
                      note="Actual nonexecution only. No positive or failed executed trajectory asserted."),
        counts=dict(rawSamples=0,selectedSamples=0))

def _goal_selection(db,goal,rev,current_goal):
    explicit=any(physical_action(a,t) for a,t in db.execute(
        "SELECT DISTINCT action,target FROM motion_dataset_event_refs WHERE goal=? AND revision=?",(goal,rev)))
    if not explicit:return None
    rows=_events(db,"i.goal=? AND i.revision=?",(goal,rev))
    selected=[row for row in rows if row[2].get("kind")=="physical selection" and row[2].get("executed") is False
              and (physical_action(row[2].get("action"),row[2].get("target")) or row[2].get("action") is None)]
    if not selected:return None
    goals=[row for row in rows if row[2].get("kind")=="resident physical goal"]
    item=_selection_episode("goal-selection:"+_digest(_json([goal,rev])),selected,goals)
    # Keep an active repeated no-op group compact. Exact source events
    # remain durable; publish a new aggregate on semantic change/closure.
    item["groupFinalized"]=(current_goal!=(goal,rev,"active"))
    item["selectionClasses"]=sorted({str((r[2].get("action"),r[2].get("target"),r[2].get("status"),r[2].get("goalOutcome"))) for r in selected})
    return item

def _thought_selection(db,seq):
    rows=_events(db,"i.seq=?",(seq,))
    selected=[r for r in rows if r[2].get("kind")=="action not executed" and physical_action(r[2].get("action"),r[2].get("target"))]
    if not selected:return None
    # Exact thought identity only; do not infer linkage from time or wording.
    first=selected[0][2];thought=_string(first.get("thoughtId"))
    history=_events(db,"i.thought=? AND i.kind='decision and dispatch result'",(thought,)) if thought else []
    history=[r for r in history if r[2].get("operation") is None and r[2].get("action")==first.get("action")]
    item=_selection_episode("thought-selection:"+str(seq),selected)
    if history:
        records=[_event_values(r) for r in history]
        item["inputs"]["decisionRefs"]=records
        for record in records:
            v=_fields(record,INTENT_FIELDS)
            if v:item["intention"]=(item["intention"] or [])+[dict(ref=record["ref"],values=v)]
    return item

def _manual_selection(db,key):
    row=db.execute("SELECT receipt FROM sensenova_manual_commands WHERE id=?",(key,)).fetchone()
    if not row:return None
    m=_manual_value(key,row[0])
    if m.get("operationId") or m.get("status") not in MANUAL_TERMINAL or m.get("executed") is not False:return None
    action=_dict(m.get("selected")).get("action")
    if action and not physical_action(action,_dict(m.get("selected")).get("target")):return None
    return _selection_episode("manual-selection:"+key,[],manual=[m])

def _store(db,item):
    if not item:return 0
    key=item["episode"];raw=_json(item);digest=_digest(raw)
    if key.startswith("goal-selection:") and item.get("groupFinalized") is False:
        prior=db.execute("SELECT body FROM motion_dataset_episodes WHERE version=? AND episode=? ORDER BY revision DESC LIMIT 1",(VERSION,key)).fetchone()
        if prior:
            previous=_unpack(prior[0])
            if (previous.get("groupFinalized") is False and previous.get("selectionClasses")==item.get("selectionClasses") and
                previous.get("goals")==item.get("goals")):return 0
    if db.execute("SELECT 1 FROM motion_dataset_episodes WHERE version=? AND episode=? AND digest=?",(VERSION,key,digest)).fetchone():
        return 0
    rev=db.execute("SELECT coalesce(max(revision),0)+1 FROM motion_dataset_episodes WHERE version=? AND episode=?",(VERSION,key)).fetchone()[0]
    db.execute("INSERT INTO motion_dataset_episodes VALUES(?,?,?,?,?,?,?,?,?,?)",
               (VERSION,key,rev,digest,item.get("occurred"),item["label"]["label"],item["counts"]["rawSamples"],
                item["counts"]["selectedSamples"],time.time(),zlib.compress(raw,6)))
    return 1

def _cursor_rows(db,table,column,old,fields,tables):
    if table not in tables:return [],0
    top=db.execute("SELECT coalesce(max("+column+"),0) FROM "+table).fetchone()[0]
    if top<old:old=0
    rows=list(db.execute("SELECT "+column+","+fields+" FROM "+table+" WHERE "+column+">? ORDER BY "+column,(old,)))
    return rows,top

def _fault(db,source,ref,exc):
    db.execute("INSERT OR IGNORE INTO motion_dataset_faults VALUES(?,?,?,?,?)",
               (VERSION,source,str(ref),type(exc).__name__,time.time()))

def refresh(db,state,*,full=False):
    initialize(db)
    tables=_tables(db)
    old=db.execute("SELECT events,outcomes,boundaries,manual,contexts,active,goal,goal_revision,goal_state,initialized FROM motion_dataset_cursor WHERE version=?",(VERSION,)).fetchone()
    evc,oc,bc,mc,cc,prior_active,prior_goal,prior_rev,prior_state,initialized=old
    full=full or not initialized
    if full:evc=oc=bc=mc=cc=0
    operation=_dict(state.get("activity"))
    active=operation.get("id") if physical_action(operation.get("action"),operation.get("target")) else None
    dirty=set();goals=set();thoughts=set();manuals=set()
    current=_dict(_dict(state.get("residentMind")).get("novaGoal"))
    current_goal=(_string(current.get("id")),current.get("revision") if type(current.get("revision")) is int else None,_string(current.get("state")))
    if (prior_goal,prior_rev,prior_state)!=current_goal and prior_goal and prior_rev is not None:goals.add((prior_goal,prior_rev))
    if prior_active and prior_active!=active:dirty.add(prior_active)
    event_cols=["identity","json_valid(body)"]+[
        "CASE WHEN json_valid(body) THEN json_extract(body,'$."+name+"') END"
        for name in ("kind","operation","operationId","goalId","goalRevision","thoughtId","action","target")]
    events,evc=_cursor_rows(db,"resident_experience_events","seq",evc,",".join(event_cols),tables)
    for seq,identity,valid,kind,operation,operation_id,g,rev,thought,action,target in events:
        if not valid:
            _fault(db,"resident_experience_events",seq,ValueError());continue
        if kind not in EVENT_KINDS:continue
        op=_string(operation) or _string(operation_id)
        g=_string(g);thought=_string(thought);rev=rev if type(rev) is int else None
        action=_string(action);target=_string(target)
        db.execute("INSERT OR IGNORE INTO motion_dataset_event_refs VALUES(?,?,?,?,?,?,?,?,?)",
                   (seq,identity,op,g,rev,thought,kind,action,target))
        # A later exact linked intent can revise an existing operation.
        # Do not load unrelated payloads just to discover action type.
        if op and (physical_action(action,target) or db.execute(
            "SELECT 1 FROM motion_dataset_episodes WHERE version=? AND episode=? LIMIT 1",(VERSION,"operation:"+op)).fetchone()):
            dirty.add(op)
        if g and rev is not None:goals.add((g,rev))
        if kind=="action not executed" and physical_action(action,target):thoughts.add(seq)
    for table,old_cursor in (("native_motion_outcomes",oc),("native_motion_boundaries",bc),("motion_dataset_contexts",cc)):
        rows,top=_cursor_rows(db,table,"rowid",old_cursor,"operation",tables)
        dirty.update(op for _,op in rows)
        if table=="native_motion_outcomes":oc=top
        elif table=="native_motion_boundaries":bc=top
        else:cc=top
    rows,mc=_cursor_rows(db,"sensenova_manual_commands","rowid",mc,"id,receipt",tables)
    for _,key,raw in rows:
        try:
            m=json.loads(raw);op=_string(m.get("operationId"))
            if op:dirty.add(op)
            else:manuals.add(key)
        except (ValueError,TypeError,KeyError) as exc:_fault(db,"sensenova_manual_commands",key,exc)
    if full and "native_motion_samples" in tables:
        dirty.update(r[0] for r in db.execute("SELECT DISTINCT operation FROM native_motion_samples"))
    wrote=0
    jobs=[("operation",x,lambda x=x:_operation(db,x,tables,active)) for x in sorted(dirty)]
    if "resident_experience_events" in tables:
        jobs += [("goal-selection",g+":"+str(r),lambda g=g,r=r:_goal_selection(db,g,r,current_goal)) for g,r in sorted(goals)]
        jobs += [("thought-selection",str(x),lambda x=x:_thought_selection(db,x)) for x in sorted(thoughts)]
    if "sensenova_manual_commands" in tables:
        jobs += [("manual-selection",x,lambda x=x:_manual_selection(db,x)) for x in sorted(manuals)]
    for source,reference,make in jobs:
        try:wrote+=_store(db,make())
        except (ValueError,TypeError,KeyError,IndexError,zlib.error,OverflowError) as exc:
            _fault(db,source,reference,exc)
    # Quiet state checkpoints need no new dataset write or timestamp churn.
    # Advances of unrelated source cursors remain recorded for recovery.
    if not full and not jobs and (evc,oc,bc,mc,cc,active,*current_goal)==tuple(old[:9]):
        return 0
    db.execute("""UPDATE motion_dataset_cursor SET events=?,outcomes=?,boundaries=?,
                  manual=?,contexts=?,active=?,goal=?,goal_revision=?,goal_state=?,initialized=1,checked=?,error=NULL WHERE version=?""",
               (evc,oc,bc,mc,cc,active,*current_goal,time.time(),VERSION))
    return wrote

def collect_safely(db,state):
    return _isolated(db,lambda:refresh(db,state))

def metrics(db):
    try:return _metrics(db)
    except sqlite3.Error:return dict(status="collection metrics unavailable",trainingEnabled=False,datasetVersion=VERSION)

def _metrics(db):
    if "motion_dataset_episodes" not in _tables(db):
        return dict(status="awaiting collection",trainingEnabled=False,datasetVersion=VERSION)
    rows=db.execute("""WITH current AS (
              SELECT episode,max(revision) AS rev FROM motion_dataset_episodes WHERE version=? GROUP BY episode)
              SELECT e.label,count(*),coalesce(sum(e.raw_samples),0),coalesce(sum(e.selected_samples),0),
              coalesce(sum(length(e.body)),0) FROM motion_dataset_episodes e JOIN current c ON e.episode=c.episode AND e.revision=c.rev
              WHERE e.version=? GROUP BY e.label""",(VERSION,VERSION)).fetchall()
    latest=sum(r[1] for r in rows)
    revs,storage=db.execute("SELECT count(*),coalesce(sum(length(body)),0) FROM motion_dataset_episodes WHERE version=?",(VERSION,)).fetchone()
    ctx,ctx_bytes=db.execute("SELECT count(*),coalesce(sum(length(body)),0) FROM motion_dataset_contexts").fetchone()
    faults=db.execute("SELECT count(*) FROM motion_dataset_faults WHERE version=?",(VERSION,)).fetchone()[0]
    cursor=db.execute("SELECT checked,error FROM motion_dataset_cursor WHERE version=?",(VERSION,)).fetchone()
    return dict(status="collecting" if cursor and cursor[0] and not cursor[1] else "collection pending or deferred",
                datasetVersion=VERSION,featureSchema=FEATURE_SCHEMA,labelSchema=LABEL_SCHEMA,trainingEnabled=False,
                episodes=latest,labels={r[0]:r[1] for r in rows},episodeRevisions=revs,
                rawSampleReferences=sum(r[2] for r in rows),selectedKeyframes=sum(r[3] for r in rows),
                compressedLatestEpisodeBytes=sum(r[4] for r in rows),compressedAllEpisodeBytes=storage,
                admissionAndCompletionRecords=ctx,compressedContextBytes=ctx_bytes,
                compressedDatasetPayloadBytes=storage+ctx_bytes,indexedEventReferences=db.execute("SELECT count(*) FROM motion_dataset_event_refs").fetchone()[0],faults=faults,lastCheckedAt=cursor[0] if cursor else None,
                lastError=cursor[1] if cursor else None)

def episodes(db,version=VERSION,*,all_revisions=False):
    """Read exact immutable episode payloads; intentionally no model fitting."""
    if all_revisions:
        sql="SELECT episode,revision,digest,body FROM motion_dataset_episodes WHERE version=? ORDER BY occurred,episode,revision"
        params=(version,)
    else:
        sql="""SELECT e.episode,e.revision,e.digest,e.body FROM motion_dataset_episodes e
               JOIN (SELECT episode,max(revision) AS rev FROM motion_dataset_episodes WHERE version=? GROUP BY episode) c
                 ON e.episode=c.episode AND e.revision=c.rev WHERE e.version=? ORDER BY e.occurred,e.episode"""
        params=(version,version)
    for key,revision,digest,body in db.execute(sql,params):
        yield dict(episode=key,revision=revision,digest=digest,record=_unpack(body))
