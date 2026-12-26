"""Explicit owner-commanded SenseNova Android decisions over the native bridge.
No Qwen planning, device-specific workflows, or simulated delivery receipts.
"""
import hashlib,io,json,re,threading,time,uuid
from PIL import Image
from copy import deepcopy
import phone_control as pc
import resident_sleep
import remote_sensenova as remote
import sensenova_provider as sp
import sensenova_episode as episode

TERMINAL={"operation-complete","operation-failed","not-started","no-action-selected","goal-reported-complete","protected-observation","outcome-unknown","error"}
ACTIVE={"queued","evaluating","dispatching","pending-input","awaiting-observation","recovery-pending"}
# Scope of this owner-directed test is free device interaction, not third-party
# communication, financial/identity authorization or protected screens.
EXTERNAL_EFFECT=re.compile(r"\b(?:send|post|publish|share|message|comment|reply|call|dial|invite|follow|buy|purchase|pay|subscribe|checkout)\b|[$£€¥₹]\s*\d",re.I)


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _table(world):
    world.db.execute("CREATE TABLE IF NOT EXISTS sensenova_android_commands (id TEXT PRIMARY KEY,status TEXT NOT NULL,receipt TEXT NOT NULL)")
    world.db.execute("CREATE INDEX IF NOT EXISTS sensenova_android_status ON sensenova_android_commands(status)")


def read(world,key):
    key=remote.check_id(key);_table(world)
    row=world.db.execute("SELECT receipt FROM sensenova_android_commands WHERE id=?",(key,)).fetchone()
    return json.loads(row[0]) if row else None


def write(world,row):
    _table(world)
    world.db.execute("INSERT OR REPLACE INTO sensenova_android_commands VALUES(?,?,?)",(row["id"],row["status"],json.dumps(row,ensure_ascii=False,allow_nan=False)))


def update(world,key,**values):
    with world.lock,world.db:
        row=read(world,key)
        if not row:raise ValueError("Unknown manual Android command")
        row.update(values,updatedAt=time.time());write(world,row);return row


def pending_row(world):
    _table(world)
    slots=",".join("?" for _ in ACTIVE)
    row=world.db.execute("SELECT receipt FROM sensenova_android_commands WHERE status IN ("+slots+") LIMIT 1",tuple(ACTIVE)).fetchone()
    return json.loads(row[0]) if row else None


def status(service,key):
    world=service.world
    with world.lock,world.db:
        row=read(world,key)
        if not row:raise ValueError("Unknown manual Android command")
        # An interrupted evaluator never silently resumes or replays a model
        # decision. A pending native command retains its original bridge ID.
        pending=world.s.get("residentPendingAndroid") or {}
        if row.get("status") in ("queued","evaluating","dispatching") and key not in getattr(service,"sensenova_android_threads",set()) and pending.get("manualAndroidCommand")!=key:
            return update(world,key,status="not-started",executed=False,meaning="Manual evaluation interrupted before native dispatch; observe again.")
        return row


def _meta(service,now):
    world=service.world;ui=world.device.current(now) or {};frame=getattr(service,"screen",None)
    stamp=getattr(service,"screen_at",None);view=getattr(service,"screen_view",None)
    unavailable=ui.get("blocked")=="unavailable"
    protected=bool(not unavailable and (ui.get("sensitive") or ui.get("blocked") not in ("",None)))
    # Paired Play bridge assigns the *same timestamp* to UI and JPEG. Do
    # not accept renderer/owner spectator captures or a historical buffer.
    matched=bool(world.device.live_observation() and ui.get("device")=="play" and not ui.get("physical")
                 and not ui.get("sensitive") and not ui.get("blocked") and frame and view==ui.get("view")
                 and stamp==ui.get("observedAt"))
    size=None
    if matched:
        try:
            with Image.open(io.BytesIO(frame)) as image:size=list(image.size)
        except (OSError,ValueError):matched=False
    return ui,frame,dict(device=ui.get("device"),package=None if protected else ui.get("package"),
                         view=ui.get("view"),screenView=view,observedAt=ui.get("observedAt"),screenAt=stamp,
                         ageSeconds=max(0,now-stamp) if isinstance(stamp,(int,float)) and stamp else None,
                         connected=world.device.live_observation(),protected=protected,blocked=ui.get("blocked"),matched=matched,
                         screenSHA256=_hash(frame) if matched else None,screenSize=size,surface=ui.get("surface"))


def readiness(service,now=None):
    now=time.time() if now is None else now;world=service.world
    with world.lock,world.db:
        ui,frame,meta=_meta(service,now);p=world.s.get("residentPendingAndroid") or {}
        active=pending_row(world)
        meta.update(brainPaused=bool(world.s.get("paused")),nativePending=bool(p),manualPending=bool(p.get("manualAndroidCommand")),
                    ownerInputBusy=bool(world.device.manual or world.device.await_next),commandId=(active or {}).get("id"))
        return meta


def capture(service,now=None):
    now=time.time() if now is None else now;world=service.world
    with world.lock,world.db:
        resident_sleep.require_awake(world,now)
        if not world.s.get("paused"):raise ValueError("Pause Qwen before explicit SenseNova Android test")
        if world.s.get("residentPendingAndroid") or world.device.manual or world.device.await_next:raise ValueError("An existing Android input has not settled")
        activity=world.s.get("activity") or {}
        if activity.get("action")=="phone":raise ValueError("An existing native Android input is active")
        ui,frame,meta=_meta(service,now)
        if not meta["matched"]:raise ValueError("Protected, disconnected, or unmatched authenticated emulator viewport; no inference or input sent")
        return dict(ui=deepcopy(ui),frame=bytes(frame),meta=meta)


def _option(value,description):
    ident="a_"+_hash(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode())[:24]
    return dict(id=ident,operation=value,description=description)


def options(ui):
    menu=pc.direct_action_menu(ui,pc.targets(ui))
    result=[]
    for label,entry in menu.items():
        verb=entry["verb"]
        # The native owner route cannot compose media; no fictional action.
        if verb=="compose":continue
        value=deepcopy(entry)
        result.append(_option(value,label))
    result.extend([_option(dict(verb="done",index=-1),"Visible evidence establishes the entire owner goal is completed; no physical input."),
                   _option(dict(verb="none",index=-1),"No physical input is appropriate on this observed screen; goal completion is not established.")])
    return result


def text_candidates(goal):
    """Extract literal contiguous spans, not invented text or app aliases."""
    ranges=list(re.finditer(r"\S+",goal))
    values=[]
    for a in range(len(ranges)):
        for b in range(a,len(ranges)):
            text=goal[ranges[a].start():ranges[b].end()].strip(' \t\r\n.,!?;:"“”')
            if not text or text in values:continue
            try:value=pc.clean_text(text)
            except ValueError:continue
            if value==text:values.append(value)
    return values


def arguments(verb,ui,goal):
    values=[]
    if verb in ("open","install","store"):
        apps=ui.get("apps",[]);catalog=ui.get("catalog",[])
        packages=apps if verb=="open" else [x for x in catalog if x not in apps] if verb=="install" else list(dict.fromkeys([*apps,*catalog]))
        values.extend(_option({"package":x},f"{verb} exact package {x}") for x in packages)
    if verb in ("store","type","replace"):
        values.extend(_option({"text":x},f"Exact owner-supplied literal {x}") for x in text_candidates(goal))
    if verb=="browse":
        for value in re.findall(r"https://[^\s<>]+",goal):
            try:clean=pc.clean_input("browse",{"url":value.strip('.,!?;')},ui)
            except ValueError:continue
            values.append(_option(clean,"Exact owner-supplied public URL "+clean["url"]))
    return values


def payload(snapshot,question,kind="bbox"):
    # Only the actual Android screen, current package, compact controls and
    # causal manual effect; never 3D Room, conversations, or resident memory.
    ui=snapshot["ui"];body,_=sp.build_request({"android":ui},question,"bbox" if kind=="bbox" else "verify",images={"android":snapshot["frame"]})
    controls=[{k:n[k] for k in ("label","hint","bounds","x","y","clickable","editable","focused","selected","checked") if k in n} for n in ui.get("nodes",[])]
    body["state"]={"observedViews":body["state"]["observedViews"],"android":{"package":ui.get("package"),"view":ui["view"],"controls":controls},
                   "goalEpisode":snapshot.get("goalEpisode")}
    return body


def choose(provider,snapshot,question,values,stages):
    if not values:raise ValueError("No genuine literal native input options in the owner goal/observation")
    while True:
        candidates={r["id"]:r for r in values}
        body=payload(snapshot,question,"choice")
        body["questions"]={f"choice_{i//sp.MAX_OPTIONS}":{"type":"choice","instructions":question,
           "criteria":{r["id"]:r["description"] for r in values[i:i+sp.MAX_OPTIONS]}} for i in range(0,len(values),sp.MAX_OPTIONS)}
        result=provider.predict(body);advice=sp.interpret_response(result,"choice",candidates)
        stages.append(dict(kind="choice",advice=advice,providerMetrics=result.get("providerMetrics"),transportMetrics=result.get("transportMetrics")))
        if advice.get("selected"):return advice["selected"]["operation"]
        values=[v["candidate"] for v in advice["finalists"]]


def ground(provider,snapshot,question,swipe,stages):
    body=payload(snapshot,question)
    if swipe:
        body["questions"]={"start":{"type":"box","instructions":question+" Ground the exact START point of this swipe."},
                           "end":{"type":"box","instructions":question+" Ground the exact END point of this swipe."}}
    result=provider.predict(body)
    if swipe:
        if set(result.get("answers",{}))!={"start","end"}:raise ValueError("Swipe grounding lacks both native endpoints")
        start,end=(sp.interpret_response(dict(result,answers={"result":result["answers"][k]}),"bbox",{}) for k in ("start","end"))
        data=dict(start["center1000"],x2=end["center1000"]["x"],y2=end["center1000"]["y"]);boxes=[start,end]
    else:
        a=sp.interpret_response(result,"bbox",{});data=a["center1000"];boxes=[a]
    stages.append(dict(kind="bbox",boxes=boxes,providerMetrics=result.get("providerMetrics"),transportMetrics=result.get("transportMetrics")))
    return data


def safe_operation(ui,target,data):
    if not pc.resident_effect_safe(ui,target,data):raise ValueError("Selected input involves a protected device/account or financial effect")
    # Check actual control geometry, not goal keywords. Unknown/raw visual
    # game controls remain available under the explicitly free-device scope.
    if target in ("tap","hold","enter"):
        hit=pc.control(ui,target,data)
        if hit and EXTERNAL_EFFECT.search(hit.get("label","")):raise ValueError("External communication or paid action not authorized for this test")
        if target in ("tap","hold"):
            for n in ui.get("nodes",[]):
                if (n.get("clickable") and pc.inside_control(n,data) and EXTERNAL_EFFECT.search(n.get("label",""))):
                    raise ValueError("Touch overlaps unauthorized external effect")
    return True


def select(provider,snapshot,goal):
    stages=[];ui=snapshot["ui"]
    question=("Owner goal: "+goal+". Select the next genuinely available Android action from this actual screen. "
              "Only free installation, navigation and local play are authorized here; no purchase, login, credential, post or message. "
              "Choose completion only when the visible effect supports the entire goal.")
    entry=choose(provider,snapshot,question,options(ui),stages);verb=entry["verb"]
    if verb in ("none","done"):return dict(target=verb),stages
    index=entry.get("index",-1)
    if verb in ("open","install","store","type","replace","browse"):
        data=choose(provider,snapshot,"Owner goal: "+goal+". Select the exact available literal input for "+verb+".",arguments(verb,ui,goal),stages)
    elif verb in pc.TOUCH and index<0:
        data=ground(provider,snapshot,"Owner goal: "+goal+". Ground the next "+verb+" precisely on the observed Android screenshot.",verb=="swipe",stages)
    else:data={}
    if index>=0:data,binding=pc.direct_action_input(ui,entry,data)
    else:
        data=pc.clean_input(verb,data,ui);binding=None
    safe_operation(ui,verb,data)
    return dict(target=verb,input=data,view=ui["view"],control=binding,visual=bool(verb in pc.TOUCH and index<0)),stages


def admit(service,key,operation,snapshot,now):
    resident_sleep.require_awake(service.world,now)
    world=service.world;ui,frame,meta=_meta(service,now)
    before=snapshot["meta"]
    if (not world.s.get("paused") or world.s.get("residentPendingAndroid") or world.device.manual or world.device.await_next
            or (world.s.get("activity") or {}).get("action")=="phone"):
        raise ValueError("Existing native Android input is unresolved")
    update(world,key,admissionObservation=meta)
    if not meta["matched"]:raise ValueError("Authenticated Android screen no longer matches")
    # The interaction revision, package, surface and actual screenshot
    # dimensions identify the normalized coordinate mapping. Animated pixels,
    # loading spinners, clocks or game motion do not by themselves move it.
    same_mapping=all(meta.get(k)==before.get(k) for k in ("device","package","view","surface","screenSize"))
    named=bool(operation.get("control") and pc.matches_reviewed_control(ui,operation["target"],operation["input"],operation["control"]))
    if operation.get("visual") and not same_mapping:
        raise ValueError("Android interaction view or coordinate mapping changed before visual input")
    if not same_mapping and not named and operation["target"] not in ("home","recent","back","open","store","browse","install"):
        raise ValueError("Android interaction view changed before input")
    if operation.get("control") and not named:raise ValueError("Named Android control changed before input")
    safe_operation(ui,operation["target"],operation["input"])
    fields=pc.plan(ui,dict(target=operation["target"],input=operation["input"],view=ui["view"]),owner=True)
    row=read(world,key)
    if not row or row["status"] not in ("evaluating","dispatching") or row.get("selected")!=operation:raise ValueError("Exact manual Android command receipt required")
    native=dict(id=uuid.uuid4().hex,action="phone",target=operation["target"],**fields,issued=False,
                manualAndroidCommand=key,manualAndroidVisual=operation.get("visual",False),manualAndroidControl=operation.get("control"),
                start=now,duration=0,recoveryPending=False)
    native["recoveryBinding"]=pc.recovery_binding(ui,native)
    world.s["residentPendingAndroid"]=native
    # Same durable slot, transactional with the receipt; no tasks/intent or Qwen.
    row.update(status="pending-input",operationId=native["id"],admittedAt=now,admitted=meta,executed=False,updatedAt=now)
    write(world,row);world.persist()
    return native["id"]


def run(service,key,provider):
    world=service.world
    try:
        provider=resident_sleep.ManualProvider(service,provider)
        row=status(service,key);snapshot=capture(service)
        with world.lock,world.db:
            past,integrity=episode.ancestry(lambda ident:read(world,ident),row.get("continueFrom"))
        snapshot["goalEpisode"]=episode.project(past,snapshot["meta"],row["command"],integrity,episode.history_target(provider))
        # Single compact projection per decision; canonical prior receipts
        # are left untouched and retrievable regardless of context budget.
        update(world,key,status="evaluating",before=snapshot["meta"],episodeContext=snapshot["goalEpisode"])
        operation,stages=select(provider,snapshot,row["command"])
        if operation["target"] in ("none","done"):
            return update(world,key,status="goal-reported-complete" if operation["target"]=="done" else "no-action-selected",
                          decisions=stages,selected=operation,executed=False,meaning="Model selected no input; goal completion is advisory, not a native execution receipt.")
        update(world,key,selected=operation,decisions=stages)
        while True:
            with world.lock,world.db:
                provider.check()
                _,_,meta=_meta(service,time.time())
                if meta["matched"] or meta["protected"] or not world.s.get("paused") or world.s.get("residentPendingAndroid") or world.device.manual or world.device.await_next:
                    admit(service,key,operation,snapshot,time.time())
                    break
                row=read(world,key)
                if row["status"]!="dispatching":update(world,key,status="dispatching",meaning="Selected operation retained while the authenticated screen recovers; no input sent.")
            time.sleep(.2)
        return status(service,key)
    except Exception as error:
        with world.lock,world.db:
            pending=world.s.get("residentPendingAndroid") or {}
            if pending.get("manualAndroidCommand")==key:return status(service,key)
            return update(world,key,status="not-started" if isinstance(error,ValueError) else "error",executed=False,meaning=str(error) if isinstance(error,ValueError) else type(error).__name__)
    finally:
        service.sensenova_android_threads.discard(key)


def submit(service,spec):
    world=service.world;key=remote.check_id(spec.get("commandId") or uuid.uuid4().hex)
    command=spec.get("command");previous=spec.get("continueFrom")
    if previous:
        prior=status(service,previous)
        if prior["status"] not in TERMINAL:raise ValueError("Previous Android operation has not resolved")
        if command is None:command=prior["command"]
    if not isinstance(command,str) or not command.strip():raise ValueError("Owner manual Android command required")
    with world.lock,world.db:
        old=read(world,key)
        if old:
            if old["command"]!=command or old["sessionId"]!=spec["sessionId"] or old.get("continueFrom")!=previous:raise ValueError("Command ID already used")
            return old
        active=pending_row(world)
        if active and status(service,active["id"])["status"] not in TERMINAL:raise ValueError("A manual Android command is still in progress")
        # Native capture proves actual current view and exclusivity pre-admission.
        capture(service)
        provider=remote.RemoteDecisionProvider(service.data,spec["sessionId"])
        if provider.state().get("status")!="ready":raise ValueError("SenseNova rental is not ready")
        row=dict(id=key,sessionId=provider.id,command=command,continueFrom=previous,status="queued",createdAt=time.time(),executed=False,remainingGoal=command)
        write(world,row)
        if not hasattr(service,"sensenova_android_threads"):service.sensenova_android_threads=set()
        service.sensenova_android_threads.add(key)
    threading.Thread(target=run,args=(service,key,provider),daemon=True).start()
    return row


def dispatched(world,action,now):
    row=read(world,action["manualAndroidCommand"])
    if not row:return
    row.setdefault("dispatchHistory",[]).append(dict(operationId=action["id"],at=now,view=action.get("view")))
    row.update(status="pending-input",operationId=action["id"],dispatchedAt=now,executed=False,updatedAt=now,
               meaning="Bridge command issued. Waiting for actual native input receipt.")
    write(world,row)


def recovery_event(world,action,now,kind):
    row=read(world,action["manualAndroidCommand"])
    if row:
        row.setdefault("recoveryHistory",[]).append(dict(at=now,kind=kind,issued=bool(action.get("issued")),operationId=action["id"]))
        row.update(status="recovery-pending",updatedAt=now,meaning="Original Android operation retained for native receipt recovery; not blindly replayed.")
        write(world,row)


def native_receipt(world,action,now,error,data=None):
    row=read(world,action["manualAndroidCommand"])
    if not row:return
    evidence={k:data[k] for k in ("ok","inputStarted","uncertain","retryableBeforeInput","transportInterrupted") if isinstance(data,dict) and k in data}
    outcome=dict(id=action["id"],action="phone",target=action["target"],ok=not bool(error),inputStarted=evidence.get("inputStarted"),
                 uncertain=bool(action.get("outcomeUncertain")),notExecuted=bool(action.get("notExecuted") or not action.get("issued")),bridge=evidence,
                 manualIntervened=bool(action.get("manualIntervened")))
    row.update(status="awaiting-observation",receiptAt=now,outcome=outcome,updatedAt=now,
               actualResult=str(error) if error else "Android bridge accepted "+action["target"],
               executed=bool(action.get("issued") and not outcome["notExecuted"] and not outcome["uncertain"]),
               meaning="Native input receipt only; waiting for a fresh observed screen.")
    write(world,row)


def observe(service,now,raw=None):
    """Called only after the authenticated paired bridge frame is committed."""
    world=service.world;row=pending_row(world)
    if not row or row["status"]!="awaiting-observation" or now<row.get("receiptAt",0):return
    ui,frame,meta=_meta(service,now)
    outcome=row.get("outcome") or {}
    # Actual bridge packets carry afterReceipt only after the native ack was
    # accepted. Correlated post-input screens cannot be substituted by any
    # arbitrary fresh capture. For proven non-input/uncertain recovery, record
    # the recovered screen explicitly as uncorrelated instead of inventing it.
    correlated=bool(isinstance(raw,dict) and raw.get("afterReceipt")==row.get("operationId"))
    recovered=bool(row.get("correlatedUnavailableReceipt")==row.get("operationId"))
    if not correlated and not recovered and not (outcome.get("uncertain") or outcome.get("notExecuted")):return
    if meta.get("blocked")=="unavailable":
        if correlated:
            update(world,row["id"],correlatedUnavailableReceipt=row.get("operationId"),unavailableObservation=meta,
                   meaning="Native receipt retained; awaiting authenticated screen recovery, without replaying input.")
        return
    meta["correlatedReceipt"]=row.get("operationId") if correlated else None
    if recovered and not correlated:meta["recoveredAfterReceipt"]=row.get("operationId")
    if meta["protected"]:
        return update(world,row["id"],status="protected-observation",after=meta,completedAt=now,
                      meaning="Android input resolved; next screen is protected and was not sent to SenseNova.")
    if not meta["matched"]:return
    if meta["observedAt"]<row.get("receiptAt",0):return
    before=row.get("admitted") or row.get("before") or {};changes={}
    for k in ("package","view","screenSHA256"):
        if before.get(k)!=meta.get(k):changes[k]=dict(before=before.get(k),after=meta.get(k))
    final="outcome-unknown" if outcome.get("uncertain") else "not-started" if outcome.get("notExecuted") else "operation-complete" if outcome.get("ok") else "operation-failed"
    return update(world,row["id"],status=final,after=meta,observedChange=changes,changes={"android":changes},completedAt=now,
                  meaning="Actual refreshed screen observed; native input acceptance is not proof of install, play, or overall goal completion.")
