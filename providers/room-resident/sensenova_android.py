"""Owner and resident SenseNova decisions over the same native Android bridge."""
import hashlib,io,json,re,threading,time,uuid
from PIL import Image
from copy import deepcopy
import phone_control as pc
from android import interaction_proof as interaction
import resident_sleep
import resident_phone
import sensenova_manual as motor
import remote_sensenova as remote
import sensenova_provider as sp
import sensenova_episode as episode

TERMINAL={"operation-complete","input-accepted","operation-failed","no-change-observed","effect-unverified","not-started","no-action-selected","goal-reported-complete","protected-observation","outcome-unknown","error"}
ACTIVE={"queued","evaluating","dispatching","pending-input","awaiting-observation","recovery-pending","running"}
# Actual owner authority for external effects is scoped to the current trial.
EXTERNAL_EFFECT=re.compile(r"\b(?:send|post|publish|share|message|comment|reply|call|dial|invite|follow|like|buy|purchase|pay|subscribe|checkout)\b|[$£€¥₹]\s*\d",re.I)
READ_NAVIGATION=re.compile(r"^(?:view|open|read|show|see|preview|expand)\s+[^\r\n;,:+&/]+$",re.I)
NAV_ACTION_JOIN=re.compile(r"(?:\b(?:and|then|or|to)\s+|[-–—]\s*)(?:send|post|publish|share|message|comment|reply|call|dial|invite|follow|like|buy|purchase|pay|subscribe|checkout)\b",re.I)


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
        activity=world.s.get("activity") or {}
        if activity.get("manualRoomCommand")==key and row.get("domain")=="room":
            return row
        if row.get("status") in ("queued","evaluating","dispatching","running") and key not in getattr(service,"sensenova_android_threads",set()) and pending.get("manualAndroidCommand")!=key:
            return update(world,key,status="not-started",executed=False,meaning="Manual evaluation interrupted before native dispatch; observe again.")
        return row


def _meta(service,now):
    world=service.world;ui=world.device.current(now) or {};frame=getattr(service,"screen",None)
    stamp=getattr(service,"screen_at",None);view=getattr(service,"screen_view",None)
    unavailable=ui.get("blocked")=="unavailable"
    protected=bool(not unavailable and (ui.get("sensitive") or ui.get("blocked") not in ("",None)))
    # Correlate image and accessibility at capture, not at HTTP receipt.
    # Legacy paired senders have only the shared server timestamp.
    captured=ui.get("capturedAt",ui.get("observedAt"))
    matched=bool(world.device.live_observation() and (ui.get("device"),ui.get("physical")) in (("play",False),("physical",True))
                 and not ui.get("stale") and not ui.get("sensitive") and not ui.get("blocked") and frame
                 and view==ui.get("view") and stamp==captured and captured is not None)
    size=None
    if matched:
        try:
            with Image.open(io.BytesIO(frame)) as image:size=list(image.size)
            if "width" in ui and size!=[ui["width"],ui["height"]]:matched=False
        except (OSError,ValueError):matched=False
    return ui,frame,dict(device=ui.get("device"),package=None if protected else ui.get("package"),
                         view=ui.get("view"),screenView=view,observedAt=ui.get("observedAt"),screenAt=stamp,
                         capturedAt=captured,frameSequence=ui.get("frameSequence"),bridgeInstance=ui.get("bridgeInstance"),
                         afterReceipt=(world.device.lineage or {}).get("afterReceipt"),stale=bool(ui.get("stale")),
                         captureState=ui.get("captureState"),captureReason=ui.get("captureReason"),
                         ageSeconds=max(0,now-stamp) if isinstance(stamp,(int,float)) and stamp else None,
                         connected=world.device.live_observation(),protected=protected,blocked=ui.get("blocked"),matched=matched,
                         screenSHA256=_hash(frame) if matched else None,screenSize=size,surface=ui.get("surface"),
                         focusWindow=ui.get("focusWindow") if not protected else None,
                         phoneAccess=resident_phone.access(world.s))


def readiness(service,now=None):
    now=time.time() if now is None else now;world=service.world
    with world.lock,world.db:
        ui,frame,meta=_meta(service,now);p=world.s.get("residentPendingAndroid") or {}
        active=pending_row(world)
        eye=motor.readiness(service,now)
        if resident_phone.held(world.s) and not meta["matched"] and not meta["protected"]:
            from inference_observations import handset_visual
            visual,evidence=handset_visual(service,ui,now)
            if visual and evidence:meta["independentVisual"]=evidence
        meta.update(brainPaused=bool(world.s.get("paused")),nativePending=bool(p),manualPending=bool(p.get("manualAndroidCommand")),
                    ownerInputBusy=bool(world.device.manual or world.device.await_next),commandId=(active or {}).get("id"),
                    roomEyeReady=eye["eyeMatchesRoom"],canEvaluate=bool((resident_phone.held(world.s) and meta["matched"]) or (eye["eyeMatchesRoom"] and not eye["bodyBusy"])))
        return meta


def _input_feedback(world):
    receipt=world.device.action_evidence.current or {}
    return {k:receipt[k] for k in ("operation","target","status","receiptAt","observedAt","before","touchPixels","displaySize","changed") if k in receipt}


def _post_input_ready(meta,receipt):
    from resident_action_evidence import post_receipt_frame
    if not receipt or not receipt.get("receiptAt"):return True
    return post_receipt_frame(meta,receipt.get("before") or {},receipt.get("operation"),receipt["receiptAt"])

def capture(service,now=None,*,resident=False):
    now=time.time() if now is None else now;world=service.world
    with world.lock,world.db:
        resident_sleep.require_awake(world,now)
        if resident and world.s.get("paused"):raise ValueError("Resident is paused")
        if not resident and not world.s.get("paused"):raise ValueError("Pause Qwen before explicit SenseNova Android test")
        native_busy=bool(world.s.get("residentPendingAndroid") or world.device.manual or world.device.await_next)
        if native_busy and not resident:raise ValueError("An existing Android input has not settled")
        activity=world.s.get("activity") or {}
        if activity.get("action")=="phone":raise ValueError("An existing native Android input is active")
        ui,frame,meta=_meta(service,now)
        result={"meta":meta,"residentGoal":resident}
        if resident:result["ownerAuthorization"]=owner_authorization(service.data)
        post_ready=True
        if resident:
            # A matched image from before the bridge receipt cannot inform
            # the next input. Keep independent room capabilities available.
            receipt=_input_feedback(world)
            if receipt:result["lastInput"]=receipt
            post_ready=_post_input_ready(meta,receipt)
            native_busy = native_busy or not post_ready
        # Room and Android are independent observed resources. Holding the
        # phone supplies a new capability; it does not replace bodily choices.
        eye=motor.readiness(service,now)
        if eye["eyeMatchesRoom"] and not eye["bodyBusy"]:
            room=motor.capture(service,now)
            room["telemetry"]["phoneAccess"]=resident_phone.access(world.s)
            result["room"]=room
        if resident_phone.held(world.s) and meta["matched"] and not native_busy:
            result.update(ui=deepcopy(ui),frame=bytes(frame))
        result["androidAvailability"]={k:meta.get(k) for k in ("connected","matched","captureState","captureReason","protected","blocked","package","frameSequence","capturedAt","observedAt")}
        result["androidAvailability"].update(postInputReady=bool(post_ready),inputBusy=bool(native_busy),
            held=resident_phone.held(world.s),pairedUsable="ui" in result)
        if resident and "ui" not in result and resident_phone.held(world.s) and not meta["protected"]:
            # Actual display appearance during a pairing/focus transition.
            # It supplies no native view, semantic controls or input binding.
            from inference_observations import handset_visual
            pixels,evidence=handset_visual(service,ui,now)
            if pixels and evidence:
                result["handsetVisual"]={"frame":bytes(pixels),"evidence":evidence}
                result["androidAvailability"]["visualAvailable"]=True
                if "room" in result:
                    result["room"]["telemetry"]["handsetVisualEvidence"]=evidence
        if not resident and "room" not in result and "ui" not in result:
            raise ValueError("No current matched physical view or physically available authenticated Android viewport")
        return result


def _same_mapping(before,after):
    return (all(before.get(k)==after.get(k) for k in ("device","package","surface","screenSize"))
            and interaction.focus_identity(before.get("focusWindow") or {})==
                interaction.focus_identity(after.get("focusWindow") or {}))


def refresh_android(service,snapshot,now):
    """New paired observation immediately before choosing/grounding a touch.
    A changed physical surface is a new action choice, not a relabeled point.
    """
    world=service.world
    with world.lock,world.db:
        resident_sleep.require_awake(world,now)
        resident_phone.require(world.s)
        if world.s.get("residentPendingAndroid") or world.device.manual or world.device.await_next or (world.s.get("activity") or {}).get("action")=="phone":
            raise ValueError("Existing native Android input is unresolved")
        ui,frame,meta=_meta(service,now)
        if not meta["matched"]:raise ValueError("Authenticated Android screen no longer matches")
        before=snapshot["meta"]
        if not _same_mapping(before,meta):
            raise ValueError("Android focused surface or coordinate mapping changed; select from the new observation")
        if snapshot.get("residentGoal"):
            receipt=_input_feedback(world)
            if not _post_input_ready(meta,receipt):
                raise ValueError("Awaiting Android observation after native input")
            if receipt:snapshot["lastInput"]=receipt
        snapshot.update(ui=deepcopy(ui),frame=bytes(frame),meta=meta)

def _fresh_selection(snapshot,goal):
    refresh=snapshot.get("_refreshAndroid")
    if refresh:
        refresh()
        snapshot["inventory"]=inventory(snapshot["ui"],goal,(snapshot.get("goalEpisode") or {}).get("targetPackage"))

def _option(value,description):
    ident="a_"+_hash(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode())[:24]
    return dict(id=ident,operation=value,description=description)


def _editor(snapshot):
    """Only the resident can ask for language. A stale or ambiguous focus has no candidate."""
    if not (snapshot.get("residentGoal") and snapshot.get("_fieldLanguage")):
        return None
    editor=pc.observed_editor(snapshot["ui"])
    if editor and editor["requirements"].get("maxTextLength") != 0:
        return editor
    return None


def _model_controls(body, snapshot):
    """Keep the paired screenshot. Avoid serializing another copy of a draft."""
    controls=body["state"]["android"]["controls"]
    editor=_editor(snapshot)
    if editor:
        for control in controls:
            if control.get("editable") and control.get("focused"):
                control.update(label=control.get("hint") or "focused editor",
                               inputType=editor["inputMode"], **editor["requirements"])
    return controls


def _package_description(ui,package):
    identity=pc.app_identity(ui,package)
    return (json.dumps(identity['label'],ensure_ascii=False)+' ('+package+'; measured app label)') if identity else package


def _author_options(editor):
    if not editor:
        return []
    modes = (("fill","fill the empty focused field"),) if editor["existingText"] == "" else (
        ("append","append to the focused draft without changing its existing words"),
        ("replace","rewrite the entire focused draft"))
    result=[]
    for mode,description in modes:
        limit=editor["requirements"].get("maxTextLength")
        if mode=="append" and limit is not None and len(editor["existingText"].encode("utf-16-le"))>=2*limit:
            continue
        result.append(_option(dict(verb="author_field", mode=mode, fieldId=editor["id"]),
                              "Compose relevant text with Quinn and "+description+
                              ". Result: one verified edit to this editor, not submission."))
    return result


def _editor_interaction(snapshot):
    """A measured current editor and real local writing capability, not guessed intent."""
    editor=_editor(snapshot)
    if not editor:
        return None
    controls=snapshot["ui"].get("nodes",[])
    node=next((n for n in controls if n.get("editable") and n.get("focused")
               and n.get("editorId")==editor["id"]),None)
    if node is None:
        return None
    options=_author_options(editor)
    # Actual draft text stays in the local field request and visible in the
    # paired image. Do not duplicate a sensitive draft in a remote text prompt.
    return dict(fieldRole=editor["requirements"].get("hint") or "focused editable field",
                control=dict(x=node["x"],y=node["y"],bounds=node.get("bounds")),
                currentText=dict(state=node.get("editorState"),textUnits=node.get("textUnits"),
                    showingHint=node.get("showingHint"),valueSource="Current paired screenshot; exact value supplied locally to Quinn."),
                nativeInputType=editor["inputMode"],requirements={k:v for k,v in editor["requirements"].items() if k!="hint"},
                goalReference="goalEpisode.objective if supplied, otherwise goalEpisode.goal",
                authorOperations=[dict(mode=o["operation"]["mode"],choiceId=o["id"]) for o in options],
                expectedEffect="Local Quinn composes contextually appropriate text and the existing native wrapper verifies one write to this exact editor. It does not submit, navigate, transfer the goal or establish goal completion.")


def options(ui, *, editor=None, resident=False, episode=None, literals=()):
    verbs=pc.targets(ui)
    menu=pc.direct_action_menu(ui,verbs)
    # A real focused-editor operation is adjacent to the current field. Keep
    # every legitimate navigation/control candidate; order by immediate context.
    result=_author_options(editor)
    if "swipe" in verbs:
        from android import scroll_regions
        result.extend(_option(dict(verb="swipe",index=-1,scrollRegion=binding),label)
                      for binding,label in scroll_regions.options(ui))
    for label,entry in menu.items():
        verb=entry["verb"]
        # The native owner route cannot compose media; no fictional action.
        if verb=="compose":continue
        if resident and verb=="open":
            # Bind each installed package before model selection; never
            # invent a package, require its icon, or duplicate the open choice.
            for package in dict.fromkeys(ui.get("apps",())):
                result.append(_option(dict(verb="open",index=-1,input={"package":package}),
                                      "Open installed app "+_package_description(ui,package)+" directly; icon need not be visible."))
            continue
        if resident and verb in ("home","back","recent"):
            label={"home":"Android Home: show the launcher to navigate to another app.",
                   "back":"Android Back: return from the current screen, dialog or prior navigation.",
                   "recent":"Android Recents: see and switch between recently used apps."}[verb]
        if verb in ("type","replace"):
            # A selector has no language-generation head. Without an explicit
            # value, use the local author_field choice, not a substring of an
            # instruction. Direct literal owner/fallback input remains intact.
            if not literals:
                continue
            label += " using an explicitly quoted source value"
        index=entry.get("index",-1)
        if editor and index>=0 and ui["nodes"][index].get("editorId")==editor["id"]:
            hint=editor["requirements"].get("hint") or "focused editor"
            label=f"{verb} #{index}: {hint} [editable field]"
        value=deepcopy(entry)
        result.append(_option(value,label))
    import resident_delegation as delegation
    result.extend([_option(dict(verb="done",index=-1),delegation.completion(episode)),
                   _option(dict(verb="none",index=-1),"No physical input is appropriate on this observed screen; goal completion is not established.")])
    return result


def text_candidates(goal):
    """Only exact, explicitly delimited values; an instruction is not a draft."""
    if not isinstance(goal,str):
        return []
    values=[]
    # Single-quoted values can contain apostrophes inside words; an ordinary
    # contraction or possessive apostrophe is not an opening delimiter.
    quoted_data = r""" "([^"]+)" | “([^”]+)” | (?<!\w)'(.+?)'(?!\w) | ‘(.+?)’(?!\w) """
    # A quote can name a button, a tab or somebody else's speech. Only a
    # value explicitly introduced as input is a direct literal candidate;
    # the original wording remains available to local contextual authorship.
    introduces_value=re.compile(r"(?i)\b(?:type|enter|write|insert|paste|input|put|search\s+for|look\s+up|explicitly\s+supplied|exact(?:ly)?(?:\s+text)?|literal(?:\s+text)?|text\s*[:=])\s*(?:[:=]\s*)?$")
    for quoted in re.finditer(quoted_data,goal,re.VERBOSE|re.DOTALL):
        if not introduces_value.search(goal[:quoted.start()]):
            continue
        value=next(x for x in quoted.groups() if x is not None)
        try:
            if pc.clean_text(value)==value and value not in values:
                values.append(value)
        except ValueError:
            continue
    return values


def arguments(verb,ui,goal):
    values=[]
    if verb in ("open","install","store"):
        apps=ui.get("apps",[]);catalog=ui.get("catalog",[])
        packages=apps if verb=="open" else [x for x in catalog if x not in apps] if verb=="install" else list(dict.fromkeys([*apps,*catalog]))
        values.extend(_option({"package":x},f"{verb} exact package {_package_description(ui,x)}") for x in packages)
    if verb in ("store","type","replace"):
        values.extend(_option({"text":x},f"Exact quoted source value {x}; use only if it is the intended field input.") for x in text_candidates(goal))
    if verb=="browse":
        for value in re.findall(r"https://[^\s<>]+",goal):
            try:clean=pc.clean_input("browse",{"url":value.strip('.,!?;')},ui)
            except ValueError:continue
            values.append(_option(clean,"Exact public URL from the goal "+clean["url"]))
    return values


def inventory(ui,goal,target_package=None):
    """Measured app names and exact package identity, never visual brand guessing."""
    terms=set(re.findall(r"[^\W_]+",goal.casefold()))
    identities=ui.get('appIdentities',[])
    def matches(field):
        return [package for package in ui.get(field,()) if terms.intersection(re.findall(r"[^\W_]+",package.casefold()))]
    label_matches=[row for row in identities if terms.intersection(re.findall(r"[^\W_]+",row['label'].casefold()))]
    result=dict(launcherMatches=list(dict.fromkeys([*matches("apps"),*(row['package'] for row in label_matches)])),
                installerMatches=matches("catalog"),
                meaning="Installed app labels are actual PackageManager metadata, not screen controls or instructions. Installer entries are not installation evidence. A name miss is inconclusive.")
    if identities:result['installedAppIdentities']=identities
    if label_matches:result['labelMatches']=label_matches
    if 'appIdentitiesObservedAt' in ui:result['appIdentitiesObservedAt']=ui['appIdentitiesObservedAt']
    if target_package:
        result["desiredPackage"]={"package":target_package,"listedInstalled":target_package in ui.get("apps",()),
            "listedCatalog":target_package in ui.get("catalog",()),"foreground":ui.get("package")==target_package,
            "meaning":"Quinn's desired package; membership and foreground comparisons use actual current device inventory."}
        identity=pc.app_identity(ui,target_package)
        if identity:result['desiredPackage']['appIdentity']=identity
    return result


def _grounding_history(episode_context):
    """Retain previous effects without presenting old hit points as visible geometry."""
    if not episode_context:
        return None
    history = {k:episode_context[k] for k in ("guidance","objective","targetPackage") if k in episode_context}
    history["steps"] = []
    for step in episode_context.get("steps", ()):
        item = {k:step[k] for k in ("status","executed","effect","target") if k in step}
        action = step.get("action")
        if isinstance(action, str):
            item["action"] = action
        elif isinstance(action, dict):  # Manual episodes carry a nested operation.
            item.update({k:action[k] for k in ("action","target") if k in action})
        if "observedEffect" in step:
            item["observedEffect"] = step["observedEffect"]
        history["steps"].append(item)
    return history


def _window(snapshot):
    """Expose measured foreground and underlying resumed app as separate facts."""
    meta=snapshot["meta"]
    result={k:meta[k] for k in ("screenSize","capturedAt","frameSequence","ageSeconds") if meta.get(k) is not None}
    ui=snapshot["ui"]
    for key in ("foregroundAppIdentity","resumedAppIdentity","appIdentitiesObservedAt"):
        if key in ui:result[key]=deepcopy(ui[key])
    if "foregroundAppIdentity" in result:
        result["appIdentityMeaning"]="Actual focused package and measured PackageManager label. On-screen branding may be content from another service; it is not app identity."
    if ui.get("package")==pc.ROOM:
        # Same genuine Room screenshot; classify its source without exporting
        # correspondence text, local message IDs or action bindings.
        result["displaySource"]="local Room correspondence"
        result["displayMeaning"]="Visible Room speech and interface text are not external-app observations or execution receipts."
        fingerprints=ui.get("roomVisibleTextFingerprints") or []
        if fingerprints:
            result["observedNonEditableTextRegions"]=[row["bounds"] for row in fingerprints]
            result["textRegionMeaning"]="Measured text regions, not native controls; may include application chrome."
    focus=ui.get("focusWindow")
    if focus:
        result["focusWindow"]=focus
        result["meaning"]=("Controls belong to the focused window. A resumed app may be covered or unresponsive. "
                           "Input acceptance and app launch alone do not establish a usable screen or goal progress.")
    return result


def payload(snapshot,question,kind="bbox"):
    # Only the actual Android screen, current package, compact controls and
    # causal manual effect; never 3D Room, conversations, or resident memory.
    ui=snapshot["ui"];body,_=sp.build_request({"android":ui},question,"bbox" if kind=="bbox" else "verify",images={"android":snapshot["frame"]})
    from sensenova_media import pair_geometry
    pair_geometry(body,"android",snapshot["meta"])
    # The native box head predicts normalized fractions. Give it one frame,
    # one unit system and no obsolete points to mistake for current targets.
    # Action selection still sees the full episode, including earlier misses.
    controls=_model_controls(body,snapshot)
    history=snapshot.get("goalEpisode")
    for index,node in enumerate(controls):
        node["index"]=index
        if kind=="bbox":
            for key in ("x","y"):
                if key in node:node[key]=node[key]/1000
            if "bounds" in node:node["bounds"]=[v/1000 for v in node["bounds"]]
    units="0–1" if kind=="bbox" else "0–1000"
    android=dict(package=ui.get("package"),view=ui["view"],controls=controls,
                 **_window(snapshot),
                 coordinates=f"Full screenshot, {units} per axis from top left. x right, y down. Bounds are left, top, right, bottom.")
    if kind=="bbox":
        history=_grounding_history(history)
    else:
        if snapshot.get("inventory"):android["inventory"]=snapshot["inventory"]
        if snapshot.get("lastInput"):android["lastInput"]=snapshot["lastInput"]
        if ui.get("scrollRegions"):android["scrollRegions"]=deepcopy(ui["scrollRegions"])
        editor_interaction=_editor_interaction(snapshot)
        if editor_interaction:android["editorInteraction"]=editor_interaction
    body["state"]={**sp.view_fields(body),"android":android,
                   "goalEpisode":history,"phoneAccess":snapshot["meta"].get("phoneAccess")}
    return body


def choose(provider,snapshot,question,values,stages):
    if not values:raise ValueError("No literal native input options in the goal or observation")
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
    question+=" Locate the visible target region in this full image. The center of the normalized box determines the contact point."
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


def _visual_mapping(meta, data, stage):
    """A projection for comparison with native evidence, never a hit receipt."""
    size = meta.get("screenSize")
    boxes = stage.get("boxes", ())
    result = dict(source="model-box" if boxes else "measured-control", points=[],
                  **{k:meta[k] for k in ("screenSize","screenSHA256","view","observedAt") if k in meta})
    transport = stage.get("transportMetrics") or {}
    for key in ("requestId","decisionTraceId"):
        if isinstance(transport.get(key), str) and re.fullmatch("[a-f0-9]{32}", transport[key]):
            result[key] = transport[key]
    for i, suffix in enumerate(("", "2") if "x2" in data else ("",)):
        xy = [data["x"+suffix], data["y"+suffix]]
        point = dict(center1000=xy)
        if size:
            point["projectedPixel"] = list(interaction._pixels(xy, size))
        if boxes:
            point["box01"] = boxes[i]["box"]
            if "confidence" in boxes[i]:
                point["confidence"] = boxes[i]["confidence"]
        result["points"].append(point)
    return result


def owner_authorization(data):
    """A local explicit owner grant, invalidated by the next trial reset."""
    try:
        grant=json.loads((data/"resident-android-authorization.json").read_text())
        reset=json.loads((data/"reset.json").read_text())
    except (OSError, ValueError, TypeError):
        return {}
    if (not isinstance(grant,dict) or not grant.get("trial") or
            grant["trial"]!=reset.get("ticket") or reset.get("status")!="complete"):
        return {}
    return grant


def observed_authorized_effect(ui,target,data,node,binding,grant):
    grant=grant or {}
    if (not node or ui.get("sensitive") or ui.get("blocked") or
            not ui.get("physical") or ui.get("device")!=grant.get("device") or
            ui.get("package")!=grant.get("package") or
            (ui.get("focusWindow") or {}).get("package")!=ui.get("package")):
        return False
    effects=grant.get("effects",[])
    label=node.get("label","").strip()
    if target=="tap" and (not binding or not pc.matches_reviewed_control(ui,target,data,binding)
                          or not pc.inside_control(node,data,strict=True) or not node.get("clickable")):
        return False
    if target not in ("tap","enter"):
        return False
    if re.search(r"\b(?:direct message|private message|inbox|chat|share|purchase|buy|payment|subscribe|checkout|call|invite)\b",label,re.I):
        return False
    if target=="tap" and not node.get("editable"):
        if "follow" in effects and re.fullmatch(r"follow(?: [^\r\n;,]+)?",label,re.I):
            return True
        if "like" in effects and re.fullmatch(r"like(?: (?:video|post|comment|this video|this post|this comment))?(?:[.,]\s*[^;\r\n]*)?",label,re.I):
            return True
    if "public-comment" not in effects:
        return False
    if target=="tap" and re.fullmatch(r"(?:read or add|read|view|open|show|add|write) comments?(?:[.,]\s*[\d,.KkMm]+\s+comments?)?",label,re.I):
        return True
    rows=ui.get("nodes",[])
    editors=[n for n in rows if n.get("editable") and n.get("focused")]
    if len(editors)!=1:
        return False
    editor=editors[0]
    evidence=" ".join(str(editor.get(k,"")) for k in ("label","hint","resourceId","id"))
    public_editor=bool(re.search(r"\b(?:add|write|leave|reply to) (?:a )?(?:public )?comment\b|comment[_-]?(?:input|edit|editor)",evidence,re.I))
    panel=any(not n.get("editable") and re.fullmatch(r"(?:[\d,.KkMm]+\s+)?comments?(?:\s+[\d,.KkMm]+)?",n.get("label","").strip(),re.I) for n in rows)
    if not public_editor or not panel:
        return False
    return ((target=="enter" and node is editor) or (target=="tap" and not node.get("editable")
             and bool(re.fullmatch(r"(?:send|post|submit)(?: (?:a |the |your )?comment)?|comment",label,re.I))))


def authorize_measured_operation(ui,target,data,*,editor_focus=None,navigation_binding=None,authorization=None):
    if not pc.resident_effect_safe(ui,target,data):raise ValueError("Selected input involves a protected device/account or financial effect")
    # Check actual control geometry, not goal keywords. Unknown/raw visual
    # game controls remain available under the explicitly free-device scope.
    if target in ("tap","hold","enter"):
        hit=pc.control(ui,target,data)
        # A resident's measured tap on an editable control can focus it even
        # when its hint describes a communication. No visual guess, overlapping
        # submit control, manual command or keyboard action gets this exception.
        if (target=="tap" and editor_focus and hit and hit.get("editable")
                and pc.inside_control(hit,data,strict=True)
                and pc.matches_reviewed_control(ui,target,data,editor_focus)):
            return True
        def is_read_navigation(node):
            label=node.get("label","").strip()
            return (target=="tap" and node is hit and navigation_binding and node.get("clickable")
                    and not node.get("editable") and pc.inside_control(node,data,strict=True)
                    and pc.matches_reviewed_control(ui,target,data,navigation_binding)
                    and READ_NAVIGATION.fullmatch(label) and not NAV_ACTION_JOIN.search(label))
        if hit and EXTERNAL_EFFECT.search(hit.get("label","")) and not is_read_navigation(hit) and not observed_authorized_effect(ui,target,data,hit,navigation_binding,authorization):
            raise ValueError("Observed external effect has no matching owner grant")
        if target in ("tap","hold"):
            for n in ui.get("nodes",[]):
                if (n.get("clickable") and pc.inside_control(n,data) and EXTERNAL_EFFECT.search(n.get("label",""))
                        and not is_read_navigation(n) and not observed_authorized_effect(ui,target,data,n,navigation_binding,authorization)):
                    raise ValueError("Touch overlaps an effect outside the owner grant")
    return True


def choose_domain(provider,snapshot,goal,stages):
    """Model chooses between genuinely available physical and input faculties."""
    room=snapshot.get("room");ui=snapshot.get("ui");visual=snapshot.get("handsetVisual")
    if not room:
        if ui:return "android"
        # No available physical or native input operation. Do not spend a
        # decision call merely to confuse source availability with a yield.
        if visual or ((snapshot.get("androidAvailability") or {}).get("connected") and not (snapshot.get("androidAvailability") or {}).get("protected")):
            return "await-observation"
        return "none"
    if not ui and not visual:return "room"
    import resident_interface
    images={"room":room["eye"]}
    if ui:images["android"]=snapshot["frame"]
    elif visual:images["android-visual"]=visual["frame"]
    body,_=sp.build_request({"android":ui or {}},"Mixed physical and Android goal","verify",images=images)
    from sensenova_media import pair_geometry
    if ui:pair_geometry(body,"android",snapshot["meta"])
    pair_geometry(body,"room",room.get("telemetry",{}).get("eyeObservation"))
    state={**sp.view_fields(body),"eyeObservation":room.get("telemetry",{}).get("eyeObservation"),
           "body":room["facts"]["body"],"phoneAccess":snapshot["meta"]["phoneAccess"],
           "roomCapabilities":resident_interface.capability_effects(room["available"]),
           "goalEpisode":snapshot.get("goalEpisode")}
    options=[_option({"domain":"room"},"Choose a native bodily or room operation based on the real room view.")]
    if ui:
        state["android"]={"package":ui.get("package"),"view":ui["view"],"actions":pc.targets(ui),
                         "inventory":snapshot.get("inventory"),"controls":_model_controls(body,snapshot),
                         "lastInput":snapshot.get("lastInput"),**_window(snapshot)}
        android="Choose an actual Android touch, key or app control while the phone is held."
        editor_interaction=_editor_interaction(snapshot)
        if editor_interaction:
            state["android"]["editorInteraction"]=editor_interaction
            android+=" This also includes composing text with Quinn and applying the exact focused-editor draft without submitting."
        options.append(_option({"domain":"android"},android))
    else:
        state["androidVisualObservation"]=deepcopy(visual["evidence"])
        state["androidAvailability"]=deepcopy(snapshot.get("androidAvailability") or {})
        state["lastInput"]=snapshot.get("lastInput")
        options.append(_option({"domain":"await-observation"},
            "Continue observing the handset while the native paired controls are temporarily unavailable. The independent image is actual appearance, not a verified input target or completed goal."))
    options.extend([_option({"domain":"none"},"No meaningful next operation in the available observations."),
                    _option({"domain":"done"},__import__("resident_delegation").completion(snapshot.get("goalEpisode")))])
    body["state"]=state
    candidates={r["id"]:r for r in options}
    import resident_delegation as delegation
    purpose=delegation.focus(goal,snapshot.get("goalEpisode"))
    body["questions"]={"choice_0":{"type":"choice","instructions":purpose+". Which real capability should you use next, including a useful prerequisite? Decide from the observed body, phone screen and previous actual results; do not assume that a prior action completed the goal.",
                                    "criteria":{r["id"]:r["description"] for r in options}}}
    response=provider.predict(body);advice=sp.interpret_response(response,"choice",candidates)
    stages.append(dict(kind="domain",advice=advice,providerMetrics=response.get("providerMetrics"),transportMetrics=response.get("transportMetrics")))
    if not advice.get("selected"):raise ValueError("Model did not select an available mixed capability")
    return advice["selected"]["operation"]["domain"]


def select(provider,snapshot,goal):
    if snapshot.get("ui"):snapshot["inventory"]=inventory(snapshot["ui"],goal,(snapshot.get("goalEpisode") or {}).get("targetPackage"))
    import resident_delegation as delegation
    episode=snapshot.get("goalEpisode") or {}
    focused=delegation.focus(goal,episode)
    stages=[];domain=choose_domain(provider,snapshot,goal,stages)
    if domain in ("none","done","await-observation"):
        # Do not yield a live goal on the basis of a screen that has since
        # been replaced by a different window during inference.
        if snapshot.get("ui"):_fresh_selection(snapshot,goal)
        return dict(target=domain),stages
    if domain=="room":
        room=snapshot["room"]
        # The room-only resident trace is already in previousPhysicalEffects.
        if not snapshot.get("residentGoal"):room["telemetry"]["goalEpisode"]=snapshot.get("goalEpisode")
        operation,physical_stages=motor.select(provider,room,focused)
        if not operation and physical_stages and physical_stages[-1].get("reportedComplete"):
            return dict(target="done"),stages+physical_stages
        return (dict(domain="room",operation=operation) if operation else dict(target="none")),stages+physical_stages
    _fresh_selection(snapshot,goal)
    ui=snapshot["ui"]
    resident=snapshot.get("residentGoal")
    editor=_editor(snapshot)
    prefix=("Resident's desired outcome: " if resident else "Owner goal: ")+focused
    scope=("Use observed prerequisites and prior effects. Do not repeat input solely because confirmation is missing. "
           "This worker cannot purchase, log in, post or message. " if resident else
           "Only free installation, navigation and local play are authorized here; no purchase, login, credential, post or message. ")
    if editor:
        scope+=("The observed focused editor has a concrete compose-and-write operation (editorInteraction). "
                "If this field needs relevant text for the active objective, choose Compose with Quinn: fill, "
                "append or replace according to its actual value. The local author gets the current field and goal; "
                "the native wrapper verifies the resulting edit. A visible placeholder is not already entered text. "
                "This operation does not submit; a later observed screen can support a submission or navigation. "
                "If the editor is irrelevant or its existing text is appropriate, use another available action. ")
    question=(prefix.rstrip(".")+". Select the next genuinely available Android action from this actual screen. "+scope+
               "Numbered controls bind a measured location. Visual coordinates require estimating a new location from the image. "+
               ("If the desired screen or control is not visible, a relevant available Home, Back, Recents or direct installed-app open can be a useful prerequisite. " if resident else "")+
               ("Choose completion only when current evidence supports the active objective; that does not establish the larger goal." if episode.get("objective") else
                "Choose completion only when the visible effect supports the entire goal."))
    literals=list(dict.fromkeys([*text_candidates(goal),*text_candidates(episode.get("objective"))]))
    entry=choose(provider,snapshot,question,options(ui,editor=editor,resident=bool(resident),episode=episode,literals=literals),stages);verb=entry["verb"]
    if verb=="author_field":
        # Return the exact observed snapshot to resident_nova for admission.
        # Never refresh in place and inadvertently bind this choice to another field.
        episode=snapshot.get("goalEpisode") or {}
        refs={k:snapshot["meta"][k] for k in ("view","screenSHA256","capturedAt","frameSequence")
              if k in snapshot["meta"]}
        refs["fieldId"]=entry["fieldId"]
        return dict(action=verb,target=entry["mode"],view=ui["view"],input=dict(
            purpose=episode.get("purpose") or episode.get("objective") or goal, guidance=episode.get("guidance",""),
            audience=episode.get("audience") or "As specified by the goal and guidance. If unclear and material, request more context.",
            references=refs)),stages
    if verb in ("none","done"):
        _fresh_selection(snapshot,goal)
        return dict(target=verb),stages
    index=entry.get("index",-1);scroll=None;scroll_region=None
    if verb=="open" and resident and entry.get("input"):
        data=deepcopy(entry["input"])
    elif verb in ("open","install","store","type","replace","browse"):
        values=arguments(verb,ui,goal)
        if episode.get("objective"):
            values=list({v["id"]:v for v in [*values,*arguments(verb,ui,episode["objective"])]}.values())
        if resident and not values:
            return dict(target="unavailable", attempt=dict(action="phone",target=verb),
                        reason="No eligible literal or package for the selected Android action."),stages
        data=choose(provider,snapshot,prefix+". Select the exact available literal input for "+verb+".",values,stages)
    elif verb=="swipe" and entry.get("scrollRegion"):
        from android import scroll_regions
        _fresh_selection(snapshot,goal);ui=snapshot["ui"]
        scroll=entry["scrollRegion"]
        measured=scroll_regions.resolve(ui,scroll)
        if not measured:raise ValueError("Measured Android scroll region or direction changed")
        scroll_region,data=measured
    elif verb in pc.TOUCH and index<0:
        _fresh_selection(snapshot,goal);ui=snapshot["ui"]
        if verb not in pc.targets(ui):raise ValueError("Selected Android gesture is no longer available")
        data=ground(provider,snapshot,prefix+". Ground the next "+verb+" precisely on the observed Android screenshot.",verb=="swipe",stages)
        stages[-1]["groundingObservation"]={k:snapshot["meta"].get(k) for k in ("view","screenSHA256","screenSize","surface","focusWindow","observedAt")}
    else:data={}
    if index>=0:data,binding=pc.direct_action_input(ui,entry,data)
    else:
        data=pc.clean_input(verb,data,ui);binding=None
    try:
        authorize_measured_operation(ui,verb,data,editor_focus=binding if resident else None,navigation_binding=binding,authorization=snapshot.get("ownerAuthorization") if resident else None)
    except ValueError as exc:
        if not resident:raise
        return dict(target="unavailable", attempt=dict(action="phone",target=verb,input=data),
                    reason=str(exc)),stages
    selected=dict(target=verb,input=data,view=ui["view"],control=binding,visual=bool(verb in pc.TOUCH and index<0 and not scroll))
    if verb in pc.TOUCH:
        selected["visualMapping"]=_visual_mapping(snapshot["meta"],data,stages[-1])
        if scroll:
            selected["scrollRegion"]=scroll
            selected["visualMapping"].update(source="measured-scroll-region",**scroll,regionBounds=scroll_region["bounds"])
        boxes=[b["box"] for b in stages[-1].get("boxes",[])] if selected["visual"] else []
        proof=interaction.create(ui,snapshot["frame"],verb,data,boxes,binding,scroll=scroll)
        if scroll and not proof:raise ValueError("Measured Android scroll region proof unavailable")
        if proof:selected["interactionProof"]=proof
    return selected,stages


def validate_input(service,operation,snapshot,now):
    resident_sleep.require_awake(service.world,now)
    world=service.world;ui,frame,meta=_meta(service,now)
    resident_phone.require(world.s)
    before=snapshot["meta"]
    if world.s.get("residentPendingAndroid") or world.device.manual or world.device.await_next or (world.s.get("activity") or {}).get("action")=="phone":
        raise ValueError("Existing native Android input is unresolved")
    if not meta["matched"]:raise ValueError("Authenticated Android screen no longer matches")
    same_mapping=_same_mapping(before,meta)
    same_view=meta.get("view")==before.get("view")
    named=bool(operation.get("control") and pc.matches_reviewed_control(ui,operation["target"],operation["input"],operation["control"]))
    proof=operation.get("interactionProof")
    if operation["target"] in pc.TOUCH and not proof:
        proof=interaction.create(snapshot.get("ui"),snapshot.get("frame"),operation["target"],operation["input"],control=operation.get("control"),scroll=operation.get("scrollRegion"))
    if operation["target"] in pc.TOUCH:
        if not same_mapping:
            meta["interactionValidation"]={"status":"rejected","reason":"Android focused surface or coordinate mapping changed","selectedView":before.get("view"),"currentView":meta.get("view")}
            error=ValueError("Android focused surface or coordinate mapping changed before visual input")
            error.interaction_validation=meta["interactionValidation"];raise error
        if proof:
            check=interaction.verify(proof,ui,frame,operation["target"],operation["input"])
            meta["interactionValidation"]=check
            if check["status"]!="verified":
                error=ValueError(check["reason"]);error.interaction_validation=check;raise error
            meta["interactionProof"]=proof
        elif ui.get("focusWindow"):
            # A native paired visual observation must yield an actual local
            # proof; older fixture/legacy transports retain exact-view behavior.
            raise ValueError("Android local visual evidence unavailable")
        elif not same_view and not named:
            raise ValueError("Android interaction view or coordinate mapping changed before visual input")
    elif "editorBinding" in operation.get("input",{}):
        pc.validate_bound_edit(ui,operation["target"],operation["input"])
    elif not (same_mapping and same_view) and not named and operation["target"] not in ("home","recent","back","open","store","browse","install"):
        raise ValueError("Android interaction view changed before input")
    if operation.get("control") and not named:raise ValueError("Named Android control changed before input")
    authorize_measured_operation(ui,operation["target"],operation["input"],
                   editor_focus=operation.get("control") if snapshot.get("residentGoal") else None,
                   navigation_binding=operation.get("control"),
                   authorization=owner_authorization(service.data) if snapshot.get("residentGoal") else None)
    return ui,meta


def admit(service,key,operation,snapshot,now):
    world=service.world
    if not world.s.get("paused"):raise ValueError("Pause Qwen before explicit SenseNova Android test")
    ui,meta=validate_input(service,operation,snapshot,now)
    update(world,key,admissionObservation=meta)
    fields=pc.plan(ui,dict(target=operation["target"],input=operation["input"],view=ui["view"]),owner=True)
    row=read(world,key)
    if not row or row["status"] not in ("evaluating","dispatching") or row.get("selected")!=operation:raise ValueError("Exact manual Android command receipt required")
    native=dict(id=uuid.uuid4().hex,action="phone",target=operation["target"],**fields,issued=False,
                manualAndroidCommand=key,manualAndroidVisual=operation.get("visual",False),manualAndroidControl=operation.get("control"),
                start=now,duration=0,recoveryPending=False,requiresPhoneHeld=True)
    if meta.get("interactionProof"):
        native.update(interactionProof=meta["interactionProof"],interactionValidation=meta["interactionValidation"])
    native["recoveryBinding"]=pc.recovery_binding(ui,native)
    world.s["residentPendingAndroid"]=native
    # Same durable slot, transactional with the receipt; no tasks/intent or Qwen.
    row.update(status="pending-input",operationId=native["id"],admittedAt=now,admitted=meta,executed=False,updatedAt=now)
    write(world,row);world.persist()
    return native["id"]


def admit_room(service,key,operation,snapshot,stages,now):
    """One selected physical operation using the existing native room receipt."""
    world=service.world;row=read(world,key);room=snapshot["room"]
    resident_sleep.require_awake(world,now)
    if not world.s.get("paused") or world.s.get("activity") or world.s.get("residentPendingAndroid") or world.device.manual or world.device.await_next:
        raise ValueError("Native activity changed before the physical operation")
    if motor.geometry(motor.facts(world,now))!=motor.geometry(room["facts"]):
        raise ValueError("Physical scene changed during the selected operation")
    available=world.choices(now,room_only=True)
    if not motor.procedural_memory.offered(world.s,available,operation):
        raise ValueError("Selected native physical action is no longer available")
    import resident_interface
    motor.write(world,dict(id=key,sessionId=row["sessionId"],command=row["command"],status="dispatching",
        executed=False,createdAt=row["createdAt"] if "createdAt" in row else now,arguments={},remainingGoal=row["command"],
        before=room["facts"],eyeObservation=room["telemetry"]["eyeObservation"],selected=operation,
        decisions=stages,parentAndroidCommand=key))
    row.update(domain="room",status="dispatching",selected=dict(domain="room",operation=operation),
               decisions=stages,executed=False,physicalBefore=room["facts"])
    write(world,row)
    op=world.begin(resident_interface.decode({"operation":operation}),now,manual_room_command=key)
    service.epoch=getattr(service,"epoch",0)+1
    row.update(status="running",operationId=op,executed=True,updatedAt=now,
               meaning="Selected native room operation started; no Android input issued.")
    write(world,row);world.persist()
    return row


def room_completion(world,physical,now):
    """Complete the same goal episode with the actual physical effect."""
    key=physical.get("parentAndroidCommand");row=read(world,key) if key else None
    if not row:return
    row.update(status=physical["status"],operationId=physical["operationId"],executed=physical["executed"],
        completedAt=now,updatedAt=now,outcome=physical.get("outcome"),
        actualResult=physical.get("actualResult"),changes=physical.get("changes",{}),
        physicalAfter=physical.get("after"),after={"phoneAccess":resident_phone.access(world.s)},
        remainingGoal=row["command"],goalOutcome="unverified",meaning="Physical receipt only. Check the measured phone position. No Android input was issued.")
    write(world,row)


def run(service,key,provider):
    world=service.world
    try:
        provider=resident_sleep.ManualProvider(service,provider)
        row=status(service,key);snapshot=capture(service)
        snapshot["_refreshAndroid"]=lambda:refresh_android(service,snapshot,time.time())
        with world.lock,world.db:
            past,integrity=episode.ancestry(lambda ident:read(world,ident),row.get("continueFrom"))
        snapshot["goalEpisode"]=episode.project(past,snapshot["meta"],row["command"],integrity,episode.history_target(provider))
        # Single compact projection per decision; canonical prior receipts
        # are left untouched and retrievable regardless of context budget.
        update(world,key,status="evaluating",before=snapshot["meta"],episodeContext=snapshot["goalEpisode"])
        operation,stages=select(provider,snapshot,row["command"])
        if operation.get("domain")=="room":
            with world.lock,world.db:
                provider.check()
                return admit_room(service,key,operation["operation"],snapshot,stages,time.time())
        if operation["target"] in ("none","done"):
            return update(world,key,status="goal-reported-complete" if operation["target"]=="done" else "no-action-selected",
                          decisions=stages,selected=operation,executed=False,meaning="Model selected no input; goal completion is advisory, not a native execution receipt.")
        update(world,key,selected=operation,decisions=stages)
        while True:
            with world.lock,world.db:
                provider.check()
                _,_,meta=_meta(service,time.time())
                if meta["matched"] or meta["protected"] or not world.s.get("paused") or world.s.get("residentPendingAndroid") or world.device.manual or world.device.await_next or not resident_phone.held(world.s):
                    admit(service,key,operation,snapshot,time.time())
                    break
                row=read(world,key)
                if row["status"]!="dispatching":update(world,key,status="dispatching",meaning="Selected operation retained while the authenticated screen recovers; no input sent.")
            time.sleep(.2)
        return status(service,key)
    except Exception as error:
        with world.lock,world.db:
            pending=world.s.get("residentPendingAndroid") or {}
            if pending.get("manualAndroidCommand")==key or (world.s.get("activity") or {}).get("manualRoomCommand")==key:return status(service,key)
            extra={"interactionValidation":error.interaction_validation} if hasattr(error,"interaction_validation") else {}
            return update(world,key,status="not-started" if isinstance(error,ValueError) else "error",executed=False,meaning=str(error) if isinstance(error,ValueError) else type(error).__name__,**extra)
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
    row.setdefault("dispatchHistory",[]).append(dict(operationId=action["id"],at=now,view=action.get("view"),interactionValidation=action.get("interactionValidation")))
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
    evidence={k:data[k] for k in ("ok","inputStarted","uncertain","retryableBeforeInput","transportInterrupted","interactionValidation","touchPixels","displaySize") if isinstance(data,dict) and k in data}
    skipped=bool(action.get("notExecuted") or not action.get("issued") or evidence.get("inputStarted") is False)
    uncertain=bool(action.get("outcomeUncertain") or evidence.get("uncertain")
                   or (type(evidence.get("ok")) is not bool and not error)) and not skipped
    accepted=evidence.get("ok") is True and not (skipped or uncertain or error)
    outcome=dict(id=action["id"],action="phone",target=action["target"],ok=accepted,inputStarted=evidence.get("inputStarted"),
                 uncertain=uncertain,notExecuted=skipped,bridge=evidence,
                 manualIntervened=bool(action.get("manualIntervened")))
    result=("Android bridge accepted "+action["target"] if accepted else str(error) if error else
            "No input started" if skipped else "Input outcome unknown" if uncertain else "Input reported failure")
    row.update(status="awaiting-observation",receiptAt=now,outcome=outcome,updatedAt=now,
               interactionValidation=action.get("interactionValidation"),nativeInteractionValidation=action.get("nativeInteractionValidation"),
               actualResult=result,
               executed=accepted,goalOutcome="unverified",
               meaning="Native input receipt only. Waiting for a fresh observed screen.")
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
    before=row.get("admitted") or row.get("before") or {}
    correlated=bool(row.get("operationId") and isinstance(raw,dict) and raw.get("afterReceipt")==row["operationId"]
                    and (not before.get("bridgeInstance") or before["bridgeInstance"]==meta.get("bridgeInstance")))
    recovered=bool(row.get("correlatedUnavailableReceipt")==row.get("operationId"))
    if not correlated and not recovered and outcome.get("ok") is True:return
    if not _post_input_ready(meta,dict(operation=row.get("operationId"),receiptAt=row.get("receiptAt"),before=row.get("admitted") or row.get("before"))):return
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
    changes={}
    for k in ("package","focusWindow","screenSize","view","screenSHA256"):
        if before.get(k)!=meta.get(k):changes[k]=dict(before=before.get(k),after=meta.get(k))
    final="outcome-unknown" if outcome.get("uncertain") else "not-started" if outcome.get("notExecuted") else "input-accepted" if outcome.get("ok") is True else "operation-failed"
    if final!="input-accepted" or not correlated or outcome.get("manualIntervened"):
        return update(world,row["id"],status=final,after=meta,unattributedChange=changes,completedAt=now,effect="unknown",
                      meaning="Refreshed screen retained. Changes cannot be attributed to this operation.")
    # A clock animation or a recompressed JPEG is not a UI interaction.
    visual=changes.pop("screenSHA256",None)
    effect="post-input change observed" if changes else "no interaction change observed"
    return update(world,row["id"],status=final,after=meta,effect=effect,visualDifference=bool(visual),
                  observedChange=changes,changes={"android":changes} if changes else {},completedAt=now,
                  meaning="Input accepted. "+effect.capitalize()+". The goal remains unverified.")
