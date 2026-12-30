"""Explicit owner-commanded SenseNova room actions, separate from the resident planner."""
from copy import deepcopy
import hashlib,json,math,threading,time,uuid
import inference_observations
import resident_interface as interface
import procedural_memory
import resident_sleep
import sensenova_provider as sp
import remote_sensenova as remote
import sensenova_spatial as spatial

# Test scope: physical room/body effects only. Native capability descriptions
# classify the offered actions; no app or task-specific procedures are added.
OUTSIDE={"phone","phone_result","read","text","room_read","room_message","memory",
         "review_experience","review_progress","decision_assist","photo","video","media_status"}
BODY=("x","z","yaw","distance","posture","energy","outfit","hair","hairSet","makeup","makeupLayers",
      "expression","expressionStrength","faceChannels","joints","jointAngles","jointOffsets","nativeBodyPose","nativeBodyPosture","pose","phoneHeld",
      "phoneLocation","phoneAccess","lamp","closetOpen","ringLight","roomRevision","action","target","progress")
GEOMETRY=("x","z","yaw","posture","outfit","hair","hairSet","makeup","makeupLayers","expression",
          "faceChannels","joints","jointAngles","jointOffsets","nativeBodyPose","nativeBodyPosture","pose","phoneHeld","phoneLocation","lamp","closetOpen","ringLight","roomRevision")
# Inputs to registered placement, facial, pose and material grounding. A
# capture must not clone chat, device commands, journals or model histories.
GROUNDING=(*GEOMETRY,"objects","textiles","quiltSurface","physicalEpoch","lipRig",
           "portrait","silk","distance","closetSlide","fabricHold")
TERMINAL={"operation-complete","operation-failed","no-change-observed","effect-unverified","not-started","no-action-selected","goal-reported-complete","error"}

def is_room_action(action):
    return isinstance(action,str) and action not in OUTSIDE and (action in interface.ROOM_EFFECTS or action in interface.ROOM_VARIANT_EFFECTS)

def available_room(available):
    return {k:deepcopy(v) for k,v in available.items() if is_room_action(k)}

def facts(world,now,measured=None):
    import world as native
    import grasp
    s=world.s; measured=world.snapshot(now,room_only=True) if measured is None else measured
    body={k:deepcopy(measured[k] if k in measured else s[k]) for k in BODY if k in measured or k in s}
    names=native.objects(s);placement={}
    for key,name in names.items():
        position=grasp.pose(s,key)
        placement[key]={"name":name,"position":list(position),"support":next((other for other in grasp.OBJECTS if other!=key and grasp._supports(s,other,key)),None)}
    if 'quilt' in placement:
        import room_fabric
        placement['quilt']['fabric']=room_fabric.observe(s,now)
    if s.get('textiles'):
        import textiles
        placement['textiles']=textiles.observe(s)
    return {"body":body,"objects":placement,"appearance":deepcopy(world.appearance(now))}

def geometry(f):
    objects={}
    for key,obj in f['objects'].items():
        if key=='quilt':
            objects[key]=dict(name=obj.get('name'),holding=(obj.get('fabric') or {}).get('held'))
        elif key=='textiles':
            # As with the quilt, continuous settling must not invalidate
            # every pending decision. Dispatch resolves the selected UV
            # against the *current* surface and still needs a contact receipt.
            objects[key]=dict(pieces=[(m['id'],m.get('revision'),m.get('anchor')) for m in obj['pieces']],
                              holds={side:(r['id'],r.get('uv')) for side,r in obj['holds'].items()},
                              tools=[t['id'] for t in obj['tools']],joins=[j['id'] for j in obj['joins']])
        else:objects[key]={name:v for name,v in obj.items() if name!='fabric'}
    return {"body":{k:f["body"][k] for k in GEOMETRY if k in f["body"]},"objects":objects}

def readiness(service,now=None):
    """Read-only owner diagnostics: no image, task, model call or phone feed."""
    now=time.time() if now is None else now
    world=service.world
    with world.lock:
        revision=world.s.get("roomRevision")
        eye,eye_revision,stamp,_=inference_observations.eye(service,now)
        present=bool(eye)
        activity=world.s.get("activity") or world.s.get("executionPending") or {}
        return dict(brainPaused=bool(world.s.get("paused")),bodyBusy=bool(activity),
                    activityId=activity.get("id"),roomRevision=revision,eyeRevision=eye_revision,
                    eyeObservedAt=stamp,eyeAgeSeconds=max(0,now-stamp) if present and stamp else None,
                    eyePresent=present,eyeMatchesRoom=bool(present and eye_revision is not None and revision==eye_revision))

def capture(service,now=None):
    now=time.time() if now is None else now;world=service.world
    with world.lock,world.db:
        resident_sleep.require_awake(world,now)
        if world.s.get("activity") or world.s.get("executionPending"):raise ValueError("Body is currently performing another action; no movement started")
        eye,rev,stamp,material=inference_observations.eye(service,now)
        current=world.s.get("roomRevision")
        if not eye or rev is None or rev!=current:raise ValueError("Resident first-person eye view is unavailable or does not match the current room revision")
        observed=world.snapshot(now,room_only=True);measured=facts(world,now,observed);available=observed["available"]
        metadata={"camera":"resident first-person eyes","roomRevision":rev,"observedAt":stamp}
        metadata["materialState"]=material
        if isinstance(metadata["observedAt"],(int,float)):metadata["ageSeconds"]=max(0,now-metadata["observedAt"])
        import articulation
        model_appearance=inference_observations.appearance(eye)
        if model_appearance is None:
            model_appearance=dict(measured['appearance'],articulation=articulation.model_view(measured['appearance'].get('articulation')))
        else:
            metadata['bodyFrame']=eye.meta['bodyFrame']
        telemetry={"body":measured["body"],"objects":measured["objects"],"appearance":model_appearance,
                   "eyeObservation":metadata,"capabilities":interface.capability_effects(available),"nativeMotionModels":articulation.learned_catalog(world.s)}
        import resident_motor_feedback
        work=resident_motor_feedback.physical_status(observed.get("physicalWork"),world.s.get("lastPhysicalOutcome"),remote=True)
        if work:telemetry["physicalWork"]=work
        return {"telemetry":telemetry,"facts":measured,"available":available,"eye":eye,
                "nativeObservation":{k:observed[k] for k in ("lipRig","toolContactSurfaces") if k in observed},
                "geometryState":deepcopy({k:world.s[k] for k in GROUNDING if k in world.s})}

def recall(world,snapshot,goal):
    if not snapshot or 'learned_motion' not in snapshot.get('available',{}):
        return
    with world.lock:
        procedural_memory.include_matches(world.s,snapshot['available'],goal)
        snapshot['telemetry']['proceduralMemory']=procedural_memory.context(world.s,goal,2304)


def _option(value,description):
    key="a_"+hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()[:24]
    return {"id":key,"operation":value,"description":description}

def choose(provider,snapshot,question,options,stages):
    if not options:raise ValueError("No native options for this decision")
    # Respect the provider's actual choice protocol, not an arbitrary task cap.
    while True:
        candidates={row["id"]:row for row in options}
        payload,_=sp.build_request({},"Room observation","verify",images={"room":snapshot["eye"]})
        views=sp.view_fields(payload)
        payload["state"]={**snapshot["telemetry"],**views}
        payload["questions"]={f"choice_{i//sp.MAX_OPTIONS}":{"type":"choice","instructions":question,
             "criteria":{r["id"]:r["description"] for r in options[i:i+sp.MAX_OPTIONS]}} for i in range(0,len(options),sp.MAX_OPTIONS)}
        result=provider.predict(payload);advice=sp.interpret_response(result,"choice",candidates)
        stages.append({"question":question,"advice":advice,"providerMetrics":result.get("providerMetrics"),"transportMetrics":result.get("transportMetrics")})
        if advice.get("selected"):return advice["selected"]["operation"]
        options=[v["candidate"] for v in advice["finalists"]]

def _variant(available,observation,operation):
    schema=interface.schema(available,observation);action=operation["action"];target=operation.get("target")
    for variant in interface.operation_variants(schema):
        props=variant["properties"]
        if action not in props["action"]["enum"]:continue
        if "target" in props and "enum" in props["target"] and target not in props["target"]["enum"]:continue
        return variant,schema.get("$defs",{})
    raise ValueError("No native typed schema for selected operation")

def _validate(value,schema,defs):
    if "$ref" in schema:return _validate(value,defs[schema["$ref"].rsplit("/",1)[1]],defs)
    if "oneOf" in schema:
        successes=0
        for branch in schema["oneOf"]:
            try:_validate(value,branch,defs);successes+=1
            except ValueError:pass
        if successes!=1:raise ValueError("Argument does not match exactly one native type")
        return
    if "enum" in schema and value not in schema["enum"]:raise ValueError("Argument outside native options")
    t=schema.get("type")
    valid={"string":isinstance(value,str),"integer":type(value)==int,"number":type(value) in (int,float) and math.isfinite(value),
           "boolean":type(value)==bool,"array":isinstance(value,list),"object":isinstance(value,dict)}
    if isinstance(t,str) and t in valid and not valid[t]:raise ValueError("Argument does not match native type")
    if t in ("integer","number"):
        if "minimum" in schema and value<schema["minimum"] or "maximum" in schema and value>schema["maximum"]:raise ValueError("Argument outside native range")
    if t=="object":
        props=schema.get("properties",{})
        if any(k not in value for k in schema.get("required",[])) or (schema.get("additionalProperties") is False and set(value)-set(props)):raise ValueError("Missing or unexpected native argument")
        for k,v in value.items():
            if k in props:_validate(v,props[k],defs)
    if t=="array":
        if len(value)<schema.get("minItems",0) or "maxItems" in schema and len(value)>schema["maxItems"]:raise ValueError("Argument outside native array contract")
        for item in value:_validate(item,schema.get("items",{}),defs)

def _destinations(snapshot,target):
    import world as native,grasp
    s=snapshot["geometryState"];options=[]
    for name in dict.fromkeys([*native.places(s),*native.objects(s),"floor"]):
        if name==target:continue
        try:grasp.destination(s,target,name)
        except (ValueError,KeyError):continue
        options.append(name)
    return options

class PlacementFeedback(ValueError):
    def __init__(self,message,stages,operation,feedback):
        super().__init__(message)
        self.stages=stages;self.operation=operation;self.feedback=feedback


def _ground(provider,snapshot,question,image,metadata,stages):
    # Upstream structured Box accepts exactly one image. That one image
    # contains the registered simulator plan together with the actual eye.
    payload,_=sp.build_request({},question,"bbox",images={"placement":image})
    views=sp.view_fields(payload)
    payload["state"]={**snapshot["telemetry"],"placementRegistration":metadata,**views}
    response=provider.predict(payload)
    stage={"question":question,"registration":metadata,"providerMetrics":response.get("providerMetrics"),
           "transportMetrics":response.get("transportMetrics")}
    stages.append(stage)
    stage["advice"]=sp.interpret_response(response,"bbox",{})
    return stage["advice"]["box"]


def _placement(provider,snapshot,goal,operation,stages,optional):
    import grasp
    prefix="Your ongoing physical goal: " if snapshot.get("residentGoal") else "Owner command: "
    state=snapshot["geometryState"];target=operation["target"]
    names=snapshot["facts"]["objects"]
    planes={p.support:p for p in spatial.support_planes(state,target,names)}
    choices=[]
    for support,plane in planes.items():
        choices.append(_option({"field":"destination","spatialSupport":support,"orient":False},
                               f"Exact placement on {support}: choose any center on its metric surface, preserve orientation"))
        choices.append(_option({"field":"destination","spatialSupport":support,"orient":True},
                               f"Exact placement on {support}: choose center and a new facing direction"))
    for support in _destinations(snapshot,target):
        choices.append(_option({"field":"destination","value":support},
                               f"{support!r} (automatic native clear location; no control over its exact position)"))
    if optional:
        choices.append(_option({"field":"destination","default":True},"Use native default / leave unspecified"))
    if not choices:raise ValueError("No native support placement exists")
    selected=choose(provider,snapshot,prefix+goal+"; select the destination and placement method for "+target+
                    ". Exact placement controls where the object goes; automatic placement picks a clear location for you.",choices,stages)
    if "spatialSupport" not in selected:
        return selected.get("value")
    support=selected["spatialSupport"];plane=planes[support]
    yaw=grasp.pose(state,target)[3];feedback={"support":support,"target":target}
    try:
        if selected.get("orient"):
            image,meta=spatial.make_heading(state,target,snapshot["eye"])
            box=_ground(provider,snapshot,prefix+goal+"; for "+target+
                        ", locate a point on the circular dial in the desired facing direction from its center. The dial is a metric orientation diagram, the adjacent image is the resident eye.",image,meta,stages)
            yaw=spatial.heading(meta,box);stages[-1]["selectedYawRadians"]=yaw
        image,reg,meta=spatial.make_plan(state,target,plane,snapshot["eye"],yaw,names)
        box=_ground(provider,snapshot,prefix+goal+"; locate the intended center of "+target+
                    " on the marked "+support+" rectangle in the metric support plan, taking account of the existing object positions. The right-hand image is the resident's actual eye. Ground the proposed placement region, not the object's present position. The bounding-box center is the exact placement point.",image,meta,stages)
        feedback.update(box=box,roomRevision=meta["roomRevision"])
        x,z=reg.point(box)
        feedback["proposedDestination"]=[x,plane.height+grasp.OBJECTS[target]["size"][1]/2,z,yaw]
        value=spatial.position(state,target,reg,box,yaw)
        stages[-1]["placement"]={"status":"native-destination-valid",**feedback,"destination":value}
        return value
    except ValueError as e:
        feedback.update(status="not-started",reason=str(e))
        if stages:stages[-1]["placementFeedback"]=feedback
        raise PlacementFeedback(str(e),stages,deepcopy(operation),feedback) from e


def select(provider,snapshot,goal,arguments=None):
    available=snapshot["available"];stages=[];effects=interface.capability_effects(available)
    if not available:return None,stages
    # Resident goals and manual owner commands share the native affordances.
    # Their authors, dispatch paths and receipts are independent.
    resident=snapshot.get("residentGoal") is True
    first="Your ongoing physical goal: " if resident else "Owner's manual room command: "
    prefix="Your ongoing physical goal: " if resident else "Owner command: "
    options=[_option({"action":action},action+": "+json.dumps(effects.get(action),ensure_ascii=False)) for action in available]
    options.append(_option({"action":None},"No applicable physical operation. Goal completion is not established."))
    from resident_delegation import completion
    episode=snapshot.get("telemetry",{}).get("delegation") or {}
    options.append(_option({"action":None,"done":True},completion(episode) if resident and episode.get("objective") else "The observed scene supports the entire requested outcome. No further action."))
    question=first+goal+"; select the native physical action that advances it, including a needed prerequisite. Rely on the actual scene."
    if resident:
        # The native action list depends on pose and position. The action
        # chooser otherwise sees location names only after selecting travel.
        destinations=available.get("walk")
        if destinations:
            question+=" Offered destinations for walk (subject to route validation): "+", ".join(map(str,destinations))+"."
        question+=(" What is still missing from the outcome? Position, posture and occupied hands affect which "
                   "interactions are offered. A failed contact can follow successful travel. Use the current "
                   "state and previous effects to judge whether another method would help.")
    operation=choose(provider,snapshot,question,options,stages)
    action=operation["action"]
    if operation.get("done"):stages[-1]["reportedComplete"]=True
    if action is None:return None,stages
    targets=available[action]
    if targets:
        selected=choose(provider,snapshot,prefix+goal+"; select exact native target for "+action,
                        [_option({"action":action,"target":v},str(v)+": "+str((effects.get(action) or {}).get(v,"") if isinstance(effects.get(action),dict) else "")) for v in targets],stages)
        operation.update(selected)
    variant,defs=_variant(available,snapshot["nativeObservation"],operation);props=variant["properties"]
    supplied=arguments or {}
    if not isinstance(supplied,dict) or set(supplied)-(set(props)-{"action","target"}):raise ValueError("Arguments do not belong to selected native action")
    for field,description in props.items():
        if field in ("action","target"):continue
        if field in supplied:
            _validate(supplied[field],description,defs);operation[field]=supplied[field];continue
        if action=="pose" and operation.get("target")=="custom" and field=="joints":
            import pose_grounding
            values=pose_grounding.select(snapshot,prefix+goal,
                lambda question,options:choose(provider,snapshot,question,[_option(value,label) for value,label in options],stages),
                lambda question,image,metadata:_ground(provider,snapshot,question,image,metadata,stages))
            if not values:return None,stages
            operation[field]=values
            continue
        if action=='express' and operation.get('target')=='custom' and field=='faceChannels':
            import face_grounding
            values=face_grounding.select(snapshot,prefix+goal,
                lambda question,options:choose(provider,snapshot,question,[_option(value,label) for value,label in options],stages),
                lambda question,image,metadata:_ground(provider,snapshot,question,image,metadata,stages))
            if not values:return None,stages
            operation[field]=values
            continue
        values=description.get("enum")
        if action in ('take_textile','move_textile','operate_tool') and field in ('point','destination','yaw','pressure'):
            import fabric_grounding
            operation[field]=fabric_grounding.select(snapshot,goal,action,lambda question,image,meta:_ground(provider,snapshot,question,image,meta,stages),operation['target'],field,operation.get('hand'))
            continue
        if (field=='point' and action=='grasp_fabric') or (field=='destination' and action=='move_fabric'):
            import fabric_grounding
            operation[field]=fabric_grounding.select(snapshot,goal,action,lambda question,image,meta:_ground(provider,snapshot,question,image,meta,stages))
            continue
        if field=="destination" and action=="move_object":
            value=_placement(provider,snapshot,goal,operation,stages,field not in variant.get("required",[]))
            if value is not None:operation[field]=value
            continue
        if description.get("type")=="boolean":values=[True,False]
        if values:
            choices=[_option({"field":field,"value":v},repr(v)) for v in values]
            if field not in variant.get("required",[]):choices.append(_option({"field":field,"default":True},"Use native default / leave unspecified"))
            chosen=choose(provider,snapshot,prefix+goal+"; for "+str(operation)+", select "+field,choices,stages)
            if "value" in chosen:operation[field]=chosen["value"]
        elif field in variant.get("required",[]):raise ValueError("Selected native action needs an explicit typed "+field+" argument")
    _validate(operation,variant,defs)
    return operation,stages

def _table(world):
    world.db.execute("CREATE TABLE IF NOT EXISTS sensenova_manual_commands (id TEXT PRIMARY KEY,receipt TEXT NOT NULL)")
def read(world,key):
    key=remote.check_id(key);_table(world);row=world.db.execute("SELECT receipt FROM sensenova_manual_commands WHERE id=?",(key,)).fetchone()
    return json.loads(row[0]) if row else None
def write(world,row):
    _table(world);world.db.execute("INSERT OR REPLACE INTO sensenova_manual_commands VALUES(?,?)",(row["id"],json.dumps(row,ensure_ascii=False,allow_nan=False)))
def update(world,key,**values):
    with world.lock,world.db:
        row=read(world,key)
        if not row:raise ValueError("Unknown manual command")
        row.update(values,updatedAt=time.time());write(world,row);return row
def status(world,key):
    with world.lock,world.db:
        row=read(world,key)
        if not row:raise ValueError("Unknown manual command")
        return row

def validate_dispatch(world,key,operation):
    row=read(world,key)
    selected=(row or {}).get("selected") or {}
    if not row or row.get("status")!="dispatching" or interface.decode({"operation":selected})!=operation:
        raise ValueError("Manual movement requires its exact owner command dispatch receipt")

def run(service,key,provider):
    world=service.world
    try:
        provider=resident_sleep.ManualProvider(service,provider)
        row=status(world,key);snapshot=capture(service)
        recall(world,snapshot,row['command'])
        if row.get("continueFrom"):
            prior=status(world,row["continueFrom"])
            snapshot["telemetry"]["previousManualEffect"]={k:deepcopy(prior.get(k)) for k in ("selected","actualResult","changes","outcome","meaning","placementFeedback")}
            # Full per-frame measurements remain in the owner operation
            # receipt and learning evidence. Keep the active model context
            # registered and numeric rather than duplicating an entire face.
            previous=snapshot['telemetry']['previousManualEffect']
            import articulation
            body=(previous.get('changes') or {}).get('appearance',{}).get('articulation')
            if body:previous['changes']['appearance']['articulation']=articulation.model_delta(body.get('before'),body.get('after'))
            previous['outcome']=articulation.transport_outcome(previous.get('outcome'))
        update(world,key,status="evaluating",before=snapshot["facts"],eyeObservation=snapshot["telemetry"]["eyeObservation"])
        operation,stages=select(provider,snapshot,row["command"],row.get("arguments"))
        if operation is None:
            if stages and stages[-1].get("reportedComplete"):
                return update(world,key,status="goal-reported-complete",decisions=stages,executed=False,remainingGoal=row["command"],meaning="SenseNova reports completion. No physical action taken. Outcome unverified.")
            return update(world,key,status="no-action-selected",decisions=stages,executed=False,remainingGoal=row["command"],meaning="SenseNova chose no physical action; command completion is not independently established.")
        with world.lock,world.db:
            # Revalidate measured state, not elapsed time. Never interrupt another action or execute against a changed scene.
            provider.check()
            current=facts(world,time.time())
            if world.s.get("activity") or world.s.get("executionPending") or geometry(current)!=geometry(snapshot["facts"]):
                return update(world,key,status="not-started",selected=operation,decisions=stages,executed=False,remainingGoal=row["command"],meaning="Physical scene changed during evaluation; continue from the current observation.")
            available=world.choices(time.time(),room_only=True)
            if not procedural_memory.offered(world.s,available,operation):
                return update(world,key,status="not-started",selected=operation,decisions=stages,executed=False,remainingGoal=row["command"],meaning="Native action no longer available.")
            update(world,key,status="dispatching",selected=operation,decisions=stages,executed=False)
            action=world.begin(interface.decode({"operation":operation}),time.time(),manual_room_command=key)
            service.epoch+=1
            if (world.s.get('executionPending') or {}).get('id')==action:
                return update(world,key,status="dispatching",operationId=action,executed=False,remainingGoal=row["command"])
            return update(world,key,status="running",operationId=action,executed=True,remainingGoal=row["command"])
    except Exception as error:
        with world.lock,world.db:
            current=world.s.get("activity") or {};receipt=status(world,key)
            if current.get("manualRoomCommand")==key:
                return update(world,key,status="running",operationId=current["id"],executed=True,meaning="Native action started; receipt reconciliation was required",remainingGoal=receipt["command"])
            if receipt.get("status") in TERMINAL:return receipt
        evidence={}
        if isinstance(error,PlacementFeedback):
            evidence={"selected":error.operation,"decisions":error.stages,"placementFeedback":error.feedback}
        return update(world,key,status="not-started" if isinstance(error,ValueError) else "error",executed=False,
                      meaning=str(error),remainingGoal=receipt["command"],**evidence)

def _object_effect(value):
    # Keep the full timing evidence in both snapshots. A camera refresh,
    # duplicate report or older wall age alone is not a physical effect.
    if not isinstance(value,dict) or not isinstance(value.get('fabric'),dict):return value
    return dict(value,fabric={k:v for k,v in value['fabric'].items()
                              if k not in ('materialClock','reportSequence','status')})

def record_completion(world,activity,now,error):
    key=activity["manualRoomCommand"];row=read(world,key)
    if not row:return
    observation_error=None
    try:after=facts(world,now)
    except Exception as exc:
        after={};observation_error=type(exc).__name__
    before=row.get("before") or {}
    changes={}
    measured=False
    # Compare physical endpoints, not the operation clock, energy or a
    # renderer revision. Keep the full telemetry in the before/after pair.
    for group in ("body","objects") if not observation_error else ():
        a=before.get(group,{});b=after.get(group,{})
        if isinstance(a,dict) and isinstance(b,dict):
            fields=a.keys()&b.keys()
            if group=="body":fields-= {"energy","roomRevision","action","target","progress"}
            measured|=bool(fields)
            delta={k:{"before":a[k],"after":b[k]} for k in fields
                   if a[k]!=b[k] and (group!='objects' or _object_effect(a[k])!=_object_effect(b[k]))}
            if delta:changes[group]=delta
    receipt=world.s.get("lastOutcome") or {}
    if receipt.get("id")!=activity["id"]:receipt={}
    status=("operation-failed" if error or receipt.get("ok") is False else
            "effect-unverified" if not measured or receipt.get("ok") is not True else
            "operation-complete" if changes else "no-change-observed")
    result={"effect-unverified":"A matching result or comparable measurement is unavailable.",
            "no-change-observed":"No measured physical state change."}.get(status,world.s.get("last"))
    row.update(status=status,operationId=activity["id"],executed=True,
               outcome=deepcopy(receipt),actualResult=result,after=after,changes=changes,goalOutcome="unverified",
               completedAt=now,remainingGoal=row["command"],meaning="The native receipt and measured differences do not establish the manual goal.")
    if observation_error:row["meaning"]+=" Post-action telemetry unavailable ("+observation_error+")."
    write(world,row)
    if row.get('parentAndroidCommand'):
        import sensenova_android
        sensenova_android.room_completion(world,row,now)

def submit(service,spec):
    world=service.world;key=remote.check_id(spec.get("commandId") or uuid.uuid4().hex)
    command=spec.get("command");previous=spec.get("continueFrom")
    if previous:
        prior=status(world,previous)
        if prior.get("status") not in TERMINAL:raise ValueError("Previous manual operation has not resolved")
        if command is None:command=prior["command"]
    if not isinstance(command,str) or not command.strip():raise ValueError("Manual room command required")
    with world.lock,world.db:
        existing=read(world,key)
        if existing:
            if (existing["command"]!=command or existing.get("arguments")!=(spec.get("arguments") or {}) or
                    existing.get("sessionId")!=spec["sessionId"]):raise ValueError("Command ID already used")
            return existing
        resident_sleep.require_awake(world)
        session=remote.RemoteDecisionProvider(service.data,spec["sessionId"])
        if session.state().get("status")!="ready":raise ValueError("SenseNova rental is not ready")
        row=dict(id=key,sessionId=session.id,command=command,status="queued",executed=False,createdAt=time.time(),
                 arguments=spec.get("arguments") or {},continueFrom=previous,remainingGoal=command)
        write(world,row)
    threading.Thread(target=run,args=(service,key,session),daemon=True).start()
    return row
