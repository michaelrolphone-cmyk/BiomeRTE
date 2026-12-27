"""Persistent direct joint intent and authenticated measured physical receipts.

An offset is relative to the enrolled rig's current native support/IK pose,
not a substitute for the actual solved skeleton. The renderer is the contact
authority. No elapsed animation or requested number proves a physical result.
"""
import math
from copy import deepcopy
import performance
import room_style

BODY_BONES=("Pelvis","Spine","Chest","Neck","Head",*(name+side for side in "LR" for name in ("UpperArm","Forearm","Hand","Thigh","Shin","Foot")))

def offsets(values):
    if values is None or values=={}:return {}
    return performance.plan_pose(dict(target="custom",joints=values))

def plan(s,decision):
    old=offsets(s.get("jointOffsets"))
    edits=performance.plan_pose(decision)
    target={**old,**edits}
    travel=max((abs(v-(old.get(k) or [0]*len(a))[i])
                for k,a in target.items() for i,v in enumerate(a)),default=0.)
    # Smooth motor motion time scales with actual signed joint travel.
    # The cubic blend peaks at 1.5 times its average angular speed.
    duration=max(.3,travel/80.)
    if "seconds" in decision:
        seconds=decision["seconds"]
        if type(seconds) not in (int,float) or not math.isfinite(seconds) or seconds<=0:
            raise ValueError("Use a finite positive movement duration")
        duration=max(duration,seconds)
    return dict(origin=old,target=target,edited=list(edits),duration=duration)

def sample(plan,progress):
    p=min(1.,max(0.,progress));u=p*p*(3-2*p)
    return {k:[a+(b-a)*u for a,b in zip(plan["origin"].get(k,[0]*len(v)),v)]
            for k,v in plan["target"].items()}

def _vectors(value,size):
    if not isinstance(value,dict):raise ValueError("Missing measured body geometry")
    result={}
    for name,row in value.items():
        # Native sensor identifier; do not accept arbitrary content.
        if not isinstance(name,str) or not name or not all(c.isalnum() or c in "_-" for c in name):
            raise ValueError("Invalid measured joint identifier")
        if (not isinstance(row,list) or len(row)!=size or
            any(type(v) not in (int,float) or not math.isfinite(v) for v in row)):
            raise ValueError("Invalid measured joint vector")
        if size==4 and not .98<=math.sqrt(sum(v*v for v in row))<=1.02:
            raise ValueError("Invalid measured joint rotation")
        result[name]=list(row)
    return result

def _body_pose(value):
    if value is None:return None
    if not isinstance(value,list) or len(value)!=len(BODY_BONES)*4+3 or not all(_finite(x) for x in value):
        raise ValueError('Invalid learned native body pose')
    result=[]
    for i in range(0,len(BODY_BONES)*4,4):
        q=value[i:i+4];n=math.hypot(*q)
        if not .98<=n<=1.02:raise ValueError('Invalid learned native body quaternion')
        result.extend(x/n for x in q)
    return result+value[-3:]

def _body_error(target,actual):
    if target is None or actual is None:return None
    errors={}
    for i,k in enumerate(BODY_BONES):
        a=target[4*i:4*i+4];b=actual[4*i:4*i+4]
        n=math.hypot(*a)*math.hypot(*b)
        errors[k]=math.degrees(2*math.acos(min(1.,abs(sum(x*y for x,y in zip(a,b)))/n)))
    return dict(jointErrorDegrees=errors,pelvisErrorM=math.dist(target[-3:],actual[-3:]),maxJointErrorDegrees=max(errors.values()))

def _finite(value):
    return type(value) in (int,float) and math.isfinite(value)

def _scalars(value,names=None):
    if not isinstance(value,dict):raise ValueError('Missing measured scalar map')
    return {k:float(v) for k,v in value.items() if isinstance(k,str) and (names is None or k in names) and _finite(v)}

def _coordinate_rows(value):
    if not isinstance(value,list):return []
    return [dict(part=r['part'],object=r['object'],clearance=float(r['clearance']),contact=bool(r.get('contact')))
            for r in value if isinstance(r,dict) and isinstance(r.get('part'),str) and isinstance(r.get('object'),str) and _finite(r.get('clearance'))]

def _environment(value):
    if not isinstance(value,dict) or not isinstance(value.get('parts'),dict):return None
    parts={}
    for part,row in value['parts'].items():
        if (not isinstance(part,str) or not isinstance(row,dict) or not isinstance(row.get('object'),str)
                or not _finite(row.get('clearance')) or not _finite(row.get('radius'))):continue
        contacts=[dict(object=r['object'],clearance=float(r['clearance'])) for r in row.get('contacts',[])
                  if isinstance(r,dict) and isinstance(r.get('object'),str) and _finite(r.get('clearance'))]
        parts[part]=dict(object=row['object'],clearance=float(row['clearance']),radius=float(row['radius']),
                         contacts=contacts,status='collision-or-touch' if contacts else 'clear-of-measured-colliders')
    return dict(method='native body capsule probes vs actual authored object collider components',parts=parts,
                unknown=['force','pressure','unregistered mesh geometry','internal tissue contact'])

def _textile_surfaces(rows):
    """Accept finite material and geometry measurements from this pose sample."""
    result={}
    if not isinstance(rows,list):return result
    for row in rows:
        if not isinstance(row,dict) or not isinstance(row.get('id'),str):continue
        try:vectors=_vectors({k:row.get(k) for k in ('centerM','velocityMps','peakStrain')},3)
        except ValueError:continue
        fields=('massKg','thicknessM','densityKgM2','staticFriction','kineticFriction',
                'supportEstimateN','membraneJ','bendingJ','kineticJ','faces','nodes')
        measurements={k:row[k] for k in fields if _finite(row.get(k)) and row[k]>=0}
        if not all(measurements.get(k) for k in ('massKg','thicknessM','nodes','faces')):continue
        if isinstance(row.get('material'),str):measurements['material']=row['material']
        if isinstance(row.get('contacts'),list):measurements['contacts']=[v for v in row['contacts'] if isinstance(v,str)]
        if row.get('accepted') is False:
            rejection=row.get('rejection')
            if not isinstance(rejection,dict):continue
            measurements.pop('supportEstimateN',None)
            measurements.update(accepted=False,contacts=[],rejection={
                k:rejection[k] for k in ('gain','workBoundJ','retries') if _finite(rejection.get(k))})
            if isinstance(rejection.get('reason'),str):measurements['rejection']['reason']=rejection['reason']
        result[row['id']]={**measurements,**vectors}
    return result

def _tactile(value):
    if not isinstance(value,dict) or value.get('status')!='measured':
        return dict(status='unavailable',force=None)
    def hit(row):
        if not isinstance(row,dict) or row.get('status') not in ('proxy-overlap','clear','uncertain-overlap'):return None
        result={k:v for k,v in row.items() if k in ('surface','mesh','part','label','kind','region','hand') and (isinstance(v,str) or v is None)}
        for key in ('triangle','probe','centerDistanceM','clearanceM','radiusM','normalSideM'):
            if not _finite(row.get(key)):return None
            result[key]=row[key]
        for key,length in (('point',3),('normal',3),('probeCenter',3),('clearanceRangeM',2),('receiverRelativeToChest',3)):
            a=row.get(key)
            if isinstance(a,list) and len(a)==length and all(_finite(x) for x in a):result[key]=a.copy()
            elif key!='receiverRelativeToChest':return None
        return dict(result,status=row['status'],tip=bool(row.get('tip')),adjacentAnatomy=bool(row.get('adjacentAnatomy')))
    hands={}
    for side in ('left','right'):
        row=(value.get('hands') or {}).get(side)
        if not isinstance(row,dict):continue
        regions={}
        for key,region in (row.get('regions') or {}).items():
            if not isinstance(key,str) or not isinstance(region,dict):continue
            regions[key]=dict(probeCount=region.get('probeCount'),overlapCount=region.get('overlapCount'),
                              closest=hit(region.get('closest')),tip=hit(region.get('tip')))
        hands[side]=dict(status=row.get('status'),probeCount=row.get('probeCount'),measured=row.get('measured'),
                        overlapCount=row.get('overlapCount'),regions=regions,closest=hit(row.get('closest')),
                        probes=[q for p in row.get('probes',[]) if (q:=hit(p))])
    return dict(status='measured',method='native contact15 spheres against actual deformed visible triangles',
      unit='metres',hands=hands,contacts=[q for p in value.get('contacts',[]) if (q:=hit(p))],
      limitations=['proxy geometric contact, not force/pressure','own continuous hand skin excluded',
                   'nearest visible surface; connected anatomy can be ambiguous','normal sidedness is not a closed-volume collision test'],
      force=None)

def _tactile_view(value):
    if not isinstance(value,dict) or value.get('status')!='measured':return dict(status='unavailable')
    def compact(hit):
        if not hit:return None
        return [hit.get('label') or hit.get('mesh'),hit['status'],round(hit['clearanceM']*10000),
                [round(x*1000) for x in hit['probeCenter']],[round(x*1000) for x in hit['point']],
                [round(x*10000) for x in hit['normal']],round(hit['radiusM']*10000),
                int(hit['probe']),hit['adjacentAnatomy']]
    return dict(status='measured',columns=['receiver','status','clearance0.1mm','probeWorldMM','surfaceWorldMM','normalX10000','radius0.1mm','nativeProbeId','adjacentAnatomy'],
      hands={side:dict(probeCount=h.get('probeCount'),measured=h.get('measured'),overlapCount=h.get('overlapCount'),
             regions={key:dict(closest=compact(v['closest']),tip=compact(v['tip'])) for key,v in h['regions'].items()},
             probePositions=[[p['probe'],p.get('region'),*[round(x*1000) for x in p['probeCenter']],round(p['radiusM']*10000)]
                         for p in h.get('probes',[])],
             probeColumns=['nativeProbeId','region','xMM','yMM','zMM','radius0.1mm'])
             for side,h in value['hands'].items()},
      contacts=[[r.get('hand'),r.get('region'),*compact(r)] for r in value.get('contacts',[])],
      limitations=value.get('limitations'),force=None)

def _native(value):
    if not isinstance(value,dict):raise ValueError('Missing native controls')
    result={}
    for k,axes in performance.AXES.items():
        v=value.get(k)
        if not isinstance(v,list) or len(v)!=len(axes) or not all(_finite(x) for x in v):raise ValueError('Incomplete native controls')
        result[k]=v.copy()
    return result

def _range(native,flex):
    result={}
    for name,axes in performance.AXES.items():
        values=native.get(name,[0.]*len(axes));result[name]=[]
        for i,((axis,lo,hi),v) in enumerate(zip(axes,values)):
            lower,upper=lo-v,hi-v
            if i==0 and name in flex and (name.startswith('Forearm') or name.startswith('Shin')):
                minimum,maximum=(4,135) if name.startswith('Forearm') else (0,92)
                lower=max(lower,minimum-flex[name]);upper=min(upper,maximum-flex[name])
            result[name].append(dict(axis=axis,current=v,controlRange=[lo,hi],
                 remainingDelta=[min(0,lower),max(0,upper)]))
    return result

def _matches(a,b):
    return set(a)==set(b) and all(len(a[k])==len(b[k]) and
       all(abs(x-y)<1e-5 for x,y in zip(a[k],b[k])) for k in a)

def _pad_feedback(value,stock,operation,prior):
    # Only the renderer reports this same-solve channel. The action, solver
    # epoch and monotone sequence must agree. Never back-fill missing slip.
    if not isinstance(value,dict) or not stock or value.get('epoch')!=stock.get('epoch'):
        return None
    seq=value.get('sequence')
    if (value.get('op')!=operation or type(seq)!=int or seq<stock.get('seq',0)
            or not isinstance(value.get('readings'),dict)):
        return None
    before=(prior or {}).get('padFeedbackCursor') or (prior or {}).get('padFeedback') or {}
    if before.get('epoch')==value['epoch'] and seq<=before.get('sequence',-1):return None
    rows={}
    for side,touch in value['readings'].items():
        if (side not in ('left','right') or not isinstance(touch,dict)
                or not isinstance(touch.get('id'),str)
                or any(type(touch.get(k))!=bool for k in ('held','lost'))
                or touch['held'] and touch['lost']):return None
        reading={k:touch[k] for k in ('id','held','lost')}
        for k in ('gap','slipM'):
            if k in touch:
                if not _finite(touch[k]) or touch[k]<0:return None
                reading[k]=touch[k]
        rows[side]=reading
    return dict(sequence=seq,epoch=value['epoch'],readings=rows)


def receive(world,data,now,clock):
    # The shared appearance entrypoint has already verified renderer identity,
    # current room revision/action, wardrobe, fit identity and simulation clock.
    s=world.s;a=s.get("activity") or {}
    try:
        if not isinstance(data,dict):return False
        positions=_vectors(data.get("positions"),3);rotations=_vectors(data.get("rotations"),4)
        localRotations=_vectors(data.get("localRotations"),4)
        if not {"Pelvis","Head","HandL","HandR","FootL","FootR"}<=positions.keys() or not rotations:
            return False
        desired=offsets(data.get("requested"))
        applied=offsets(data.get("applied"))
        if desired.keys()!=applied.keys():return False
        p=data.get("progress")
        if type(p) not in (int,float) or not math.isfinite(p) or not 0<=p<=1:return False
        constrained=data.get("constraints",{})
        if (not isinstance(constrained,dict) or
            any(k not in desired or v not in ("native hand contact","native motion support","support collision","native joint limit") for k,v in constrained.items())):return False
        support=data.get("support",{})
        if not isinstance(support,dict):return False
        # Only measured scalar physical information, never arbitrary strings
        # interpreted as instructions from the renderer.
        support=dict(_scalars(support,('floorClearance','supportClearance','scale')),
                     method='native body capsules versus authored floor/support volumes',
                     contacts=_coordinate_rows(support.get('contacts')),
                     clear=_coordinate_rows(support.get('clear')),
                     unknown=['force','pressure','full tissue mesh collision','internal stress'])
        native=_native(data.get('nativeControls'))
        flex=_scalars(data.get('nativeFlex',{}),native)
        face=_scalars(data.get('face',{}),room_style.CHANNELS+room_style.LIP_FIELDS)
        localPelvis=data.get('localPelvis')
        if not isinstance(localPelvis,list) or len(localPelvis)!=3 or not all(_finite(v) for v in localPelvis):return False
        landmarks=_vectors(data.get('faceLandmarks',{}),3)
        obj={}
        for key,v in (data.get('objectPoses') or {}).items():
            if isinstance(key,str) and isinstance(v,list) and len(v) in (4,5) and all(_finite(x) for x in v):obj[key]=v.copy()
        record=dict(status="measured",revision=s["roomRevision"],actionId=a.get("id",""),
                    observedAt=now,clock=clock,progress=p,posture=s["posture"],phoneHeld=bool(s.get('phoneHeld')),positions=positions,rotations=rotations,
                    requested=desired,applied=applied,constraints=deepcopy(constrained),support=support,
                    localRotations=localRotations,localPelvis=localPelvis,nativeControls=native,nativeFlex=flex,
                    availableRange=_range(native,flex),face=face,faceLandmarks=landmarks,
                    objects=obj,environment=_environment(data.get("environment")),tactile=_tactile(data.get("tactile")))
        prior=getattr(world,"articulation_observation",{})
        if prior and prior.get("revision")==record["revision"] and prior.get("actionId")==record["actionId"] and clock<prior.get("clock",0):return False
        actual_body=([v for k in BODY_BONES for v in localRotations[k]]+localPelvis) if all(k in localRotations for k in BODY_BONES) else None
        record['bodyPoseActual']=actual_body
        record['bodyPoseRequested']=_body_pose(data.get('bodyPoseRequest'))
        if record['bodyPoseRequested']:record['bodyPoseError']=_body_error(record['bodyPoseRequested'],actual_body)
        record['bodyPoseConstraints']={k:v for k,v in (data.get('bodyPoseConstraints') or {}).items()
              if k in BODY_BONES and v in ('native hand contact','native motion support','support collision','native joint limit')}
        record['requestedFace']=deepcopy(a.get('facePlan') or _scalars(data.get('policyFaceRequest') or {},room_style.CHANNELS+room_style.LIP_FIELDS))
        tissue=data.get('tissue') or {};native_contact=data.get('nativeContact') or {}
        strain=tissue.get('nativeStrainCoefficients') or {}
        record['tissue']=dict(anchors=tissue.get('anchors') if _finite(tissue.get('anchors')) else None,
            dermisSolver=bool(tissue.get('dermisSolver')),nativeStrainCoefficients=_scalars(strain),
            jointDrivenCoefficients=[x for x in tissue.get('jointDrivenCoefficients',[]) if _finite(x)],
            explanation='Native joint-driven tissue/dermis response; independent muscle/fat pressure or joint torque not measured')
        holds={}
        for side,r in (native_contact.get('holds') or {}).items():
            if side in ('L','R') and isinstance(r,dict) and isinstance(r.get('surface'),str):
                holds[side]=dict(surface=r['surface'],distance=r.get('distance') if _finite(r.get('distance')) else None,
                                 probe=r.get('probe') if _finite(r.get('probe')) else None,distanceUnit='native solver space')
        record['nativeContact']=dict(_scalars(native_contact,('clothSolverHits','hairSolverHits')),
            panels=_scalars(native_contact.get('panels') or {}),holds=holds,force=None)

        generation=data.get('policyGeneration')
        if type(generation) is int and generation>=0:record['policyGeneration']=generation
        stock=s.get('textiles')
        if stock and a.get('id') and stock.get('observation',{}).get('op')==a['id']:
            import textiles
            record['textileContact']=textiles.feedback(stock)
        cursor=(prior or {}).get('padFeedbackCursor')
        if cursor and stock and cursor['epoch']==stock.get('epoch'):
            record['padFeedbackCursor']=cursor
        if 'padFeedback' in data or 'padFeedbackCursor' in record:
            feedback=_pad_feedback(data.get('padFeedback'),stock,a.get('id',''),prior)
            if feedback:
                record['padFeedback']=feedback
                record['padFeedbackCursor']={k:feedback[k] for k in ('epoch','sequence')}
            # A missing, stale, lost or rejected grip cannot silently reuse a
            # positive grip from the last durable (lower frequency) packet.
            if 'textileContact' in record:record['textileContact'].pop('touches',None)
        surfaces=_textile_surfaces(data.get('textileSurfaces'))
        if surfaces:record.setdefault('textileContact',{})['surfaces']=surfaces
        import physical_state
        # Stage a measured boundary until the policy generation and
        # requested controls also match. An old reply must not replace it.
        trial=dict(a)
        if not physical_state.capture(s,trial,data,record=record):return False
        if 'quilt' in surfaces:
            # The high-rate skin packet may lead (or trail) the persisted
            # quilt receipt. Never stamp it with that other packet's clock.
            # Keep time counters outside the learner's physical features.
            import room_fabric
            for row in data['textileSurfaces']:
                if not isinstance(row,dict) or row.get('id')!='quilt':continue
                if room_fabric.valid_material_clock(row.get('materialClock')):
                    record['quiltMeasurement']=dict(clock=dict(row['materialClock']),
                        settled=row.get('settled') is True,epoch=s.get('physicalEpoch'))
        quilt=s.get('quiltSurface') or {}
        if (a.get('id') and quilt.get('operationId')==a['id'] and quilt.get('revision')==s['roomRevision']
                and quilt.get('mechanics',{}).get('accepted') is True):
            # A separate, validated solver stream. Do not call its sequence a
            # synchronous skin sample or infer slip when there was no grip.
            record['beddingContact']=dict(sequence=quilt.get('materialClock',{}).get('acceptedSteps',quilt['seq']),accepted=True,
                center=quilt.get('center'),grip=deepcopy(quilt.get('grip')),
                handSlipM=quilt['mechanics'].get('handSlipM') if quilt.get('grip') else None,
                alignment='latest accepted sample for this operation')
        if a.get('learnedMotion') and not observe_policy(s,a,data,record,now):return False
        if 'physicalFrame' in trial:a['physicalFrame']=trial['physicalFrame']
        world.articulation_observation=record
        import rigid_contact
        boundary=rigid_contact.observe(world,a,data,record)
        import native_motion_evidence
        if a:
            with world.db:
                native_motion_evidence.record(world,a,record)
                if boundary:world.persist()
                if a.get('learnedMotion'):
                    # The complete feedback row is already durable. Do not
                    # serialize all learned models and memories at each
                    # renderer sample. Normal state checkpoints and terminal
                    # receipts retain the active action; restart reconciles
                    # the latest actual archived measured phase.
                    if a.get('articulationReceipt') or a.get('policyFailure'):world.persist()

        if (a.get("articulationPlan") and p==1 and now>=a["start"]+a["duration"]
                and _matches(desired,a["articulationPlan"]["target"])):
            edited=a["articulationPlan"]["edited"]
            reached=all(_matches({k:desired[k]},{k:applied[k]}) and k not in constrained for k in edited)
            a["articulationReceipt"]=dict(verification="renderer-measured",
                                           requestedControlsReached=reached,measurement=deepcopy(record))
            with world.db:world.persist()
        if a.get('facePlan') and p==1 and now>=a['start']+a['duration']:
            target=a['facePlan'];actual={k:face[k] for k in target if k in face}
            reached=target.keys()==actual.keys() and all(abs(actual[k]-v)<.001 for k,v in target.items())
            a['faceReceipt']=dict(verification='renderer-measured',requestedControlsReached=reached,requested=deepcopy(target),applied=actual,
                                  faceLandmarks=deepcopy(landmarks))
            with world.db:world.persist()
        return True
    except (ValueError,TypeError,KeyError):return False

def observed(world,now):
    s=world.s;record=getattr(world,"articulation_observation",None)
    if record and record["revision"]==s.get("roomRevision") and record["actionId"]==(s.get("activity") or {}).get("id",""):
        reading=dict(deepcopy(record),ageSeconds=max(0,now-record["observedAt"]))
        measurement=reading.get('quiltMeasurement')
        if measurement:
            latest=(s.get('quiltSurface') or {}).get('materialClock',{})
            if (measurement['epoch']!=s.get('physicalEpoch') or
                    latest.get('attemptedSteps',0)>measurement['clock']['attemptedSteps']):
                measurement['settled']=False
        return reading
    previous=s.get("lastArticulation")
    if previous:return dict(status="last measured operation",receipt=deepcopy(previous))
    return dict(status="awaiting actual rig observation")

def interrupt(s,a,record):
    if record and record.get('actionId')==a['id']:
        plan=a['articulationPlan']
        accepted={k:deepcopy(v) for k,v in record.get('applied',{}).items() if k in plan['edited']}
        s['jointOffsets']={k:v for k,v in {**plan['origin'],**accepted}.items() if any(abs(x)>1e-8 for x in v)}
        s['lastArticulation']=dict(verification='interrupted measured motion',requestedControlsReached=False,measurement=deepcopy(record))

def finish(s,a):
    receipt=a.get("articulationReceipt")
    if receipt:
        # Retain the actual physically admitted control state. The requested
        # intent survives in the receipt, but a blocked edit is not queued to
        # suddenly execute when the hand or support is released later.
        s["jointOffsets"]={**a["articulationPlan"]["origin"],**{k:deepcopy(receipt["measurement"]["applied"][k]) for k in a["articulationPlan"]["edited"]}}
        s["jointOffsets"]={k:v for k,v in s["jointOffsets"].items() if any(abs(x)>1e-8 for x in v)}
        s["lastArticulation"]=deepcopy(receipt)
        return receipt
    # A legacy non-Silk cast has no matching authoritative telemetry.
    s["jointOffsets"]=deepcopy(a["articulationPlan"]["target"])
    result=dict(verification="unobserved-legacy",requestedControlsReached=False,
                requested=deepcopy(s["jointOffsets"]))
    s["lastArticulation"]=result
    return result

def model_view(read):
    if not isinstance(read,dict) or not read:return dict(status="unavailable")
    if read.get('status')=='last measured operation':
        prior=read.get('receipt') or {}
        return dict(status='last measured operation (not a current body sample)',receipt=model_view(prior.get('measurement',{})),
                    requestedControlsReached=prior.get('requestedControlsReached'))
    if read.get('status')!='measured':return deepcopy(read)
    positions=read.get('positions',{});rot=read.get('rotations',{});local=read.get('localRotations',{})
    skeleton={k:[*[round(x*1000) for x in p],*[round(x*10000) for x in rot.get(k,[])],
                 *[round(x*10000) for x in local.get(k,[])]] for k,p in positions.items()}
    ranges={}
    for k,axes in read.get('availableRange',{}).items():
        ranges[k]=[[a['axis'],round(a['current']*100),*[round(x*100) for x in a['controlRange']],
                    *[round(x*100) for x in a['remainingDelta']]] for a in axes]
    support=read.get('support',{});closest={}
    for row in support.get('contacts',[])+support.get('clear',[]):
        part=row['part'];old=closest.get(part);distance=round(row['clearance']*10000)
        if old is None or distance<old[1]:closest[part]=[row['object'],distance]
    environment=read.get('environment') or {}
    compact_env=dict(method=environment.get('method'),columns=['nearestObject','clearance0.1mm','radius0.1mm','allContacts[object,clearance0.1mm]'],
       parts={part:[r['object'],round(r['clearance']*10000),round(r['radius']*10000),
                    [[x['object'],round(x['clearance']*10000)] for x in r['contacts']]]
                    for part,r in environment.get('parts',{}).items()},unknown=environment.get('unknown',[]))
    result=dict(status=read['status'],observedAt=read['observedAt'],ageSeconds=read.get('ageSeconds'),
      posture=read['posture'],frameUnits='world position mm; quaternion xyzw scaled by 10000 (divide to recover unit quaternion)',
      skeletonColumns=['worldXYZmm','worldQuaternionX10000','localQuaternionX10000'],skeleton=skeleton,
      jointRangeColumns=['axis','currentOffsetCentiDegrees','nativeControlMinCentiDegrees','nativeControlMaxCentiDegrees','remainingDeltaMinCentiDegrees','remainingDeltaMaxCentiDegrees'],
      jointRanges=ranges,nativeFlexCentiDegrees={k:round(x*100) for k,x in read.get('nativeFlex',{}).items()},
      rangeMeaning='Numerical native control range and remaining offset; divide centidegrees by 100. Not a guarantee motion is collision-free. Observe actual contact after trying.',
      measuredFaceMilliUnits={k:round(x*1000) for k,x in read.get('face',{}).items()},
      faceLandmarksCount=len(read.get('faceLandmarks',{})),faceLandmarksUsage='Actual registered facial geometry is used in direct face-channel grounding.',
      constraints=read.get('constraints',{}),bodyPoseConstraints=read.get('bodyPoseConstraints',{}),bodyPoseError=read.get('bodyPoseError'),
      tissue=read.get('tissue'),nativeContact=read.get('nativeContact'),
      support=dict(method=support.get('method'),clearanceUnit='0.1mm',closest=closest,
          contacts=[[r['part'],r['object'],round(r['clearance']*10000)] for r in support.get('contacts',[])],
          unknown=support.get('unknown',[])),environment=compact_env,tactile=_tactile_view(read.get('tactile')))
    surfaces=read.get('textileContact',{}).get('surfaces',{})
    if 'quilt' in surfaces:
        import room_fabric
        row=dict(surfaces['quilt'],status='last measured')
        measurement=read.get('quiltMeasurement')
        if measurement:
            clock=measurement['clock']
            accepted=row.get('accepted') is not False and clock['acceptedSteps']>0
            settled=accepted and measurement['settled']
            now=read['observedAt']+(read.get('ageSeconds') or 0)
            row['materialClock']=room_fabric.material_observation(clock,settled,accepted,now)
            if settled:row['status']='measured'
        result['textileSurfaces']=dict(surfaces,quilt=row)
    return result

def measurement_effect(read):
    if not isinstance(read,dict) or not read:return dict(status='unavailable')
    if read.get('status')=='last measured operation':read=(read.get('receipt') or {}).get('measurement') or {}
    return {k:deepcopy(read[k]) for k in ('status','revision','actionId','observedAt','progress','posture','requested','applied',
      'constraints','nativeFlex','bodyPoseError','bodyPoseConstraints','requestedFace','padFeedback') if k in read}

def model_delta(before,after):
    def unwrap(r):
        r=r or {}
        return (r.get('receipt') or {}).get('measurement') or {} if r.get('status')=='last measured operation' else r
    a,b=unwrap(before),unwrap(after);beforePos=a.get('positions',{});afterPos=b.get('positions',{})
    return dict(before=measurement_effect(a),after=measurement_effect(b),
      worldJointDisplacementMM={k:[round((y-x)*1000) for x,y in zip(beforePos[k],p)] for k,p in afterPos.items() if k in beforePos},
      bodyPoseError=b.get('bodyPoseError'),faceDeltaMilliUnits={k:round((x-a.get('face',{}).get(k,0))*1000) for k,x in b.get('face',{}).items()},
      tactileContacts=[dict(hand=r.get('hand'),region=r.get('region'),receiver=r.get('label') or r.get('mesh'),clearance0_1mm=round(r['clearanceM']*10000)) for r in (b.get('tactile') or {}).get('contacts',[])])

def transport_outcome(outcome):
    if not isinstance(outcome,dict):return outcome
    result=deepcopy(outcome)
    measured=result.get('articulation')
    if measured and measured.get('measurement'):
        measured['measurement']=measurement_effect(measured['measurement'])
    face=result.get('face')
    if face and 'faceLandmarks' in face:face['measuredFacialLandmarks']=len(face.pop('faceLandmarks'))
    return result

def learned_names(s):
    return [key[len('articulation '):] for key,skill in s.get('motorSkills',{}).items()
            if key.startswith('articulation ') and skill.get('nativeMotion') and any((skill.get('nets') or {}).get(k) for k in ('direct','bodyPose'))]

def policy_plan(s,label):
    skill=s.get('motorSkills',{}).get('articulation '+label)
    if not skill or label not in learned_names(s):raise ValueError('No learned native motion model for that label')
    duration=skill.get('durationSeconds')
    if not _finite(duration) or duration<=0:raise ValueError('Learned motion has no measured duration')
    channels=skill['nativeMotion']['channels']
    return dict(label=label,version=skill['version'],duration=duration,origin=offsets(s.get('jointOffsets')),
                faceOrigin=deepcopy(s.get('faceChannels',{})),
                joints=[x['name'] for x in channels if x['kind']=='joint'],
                face=[x['name'] for x in channels if x['kind']=='face'],body=bool((skill.get('nets') or {}).get('bodyPose')),
                bodyOrigin=deepcopy(s.get('nativeBodyPose')),bodyPosture=s.get('nativeBodyPosture'))

def policy_proposal(s,a,phase):
    """Continuous fitted-policy evaluation; never fetch a recorded pose."""
    import native_motion_learning
    plan=a['learnedMotion'];skill=s.get('motorSkills',{}).get('articulation '+plan['label'])
    # A concurrently refined label cannot silently replace an active policy.
    if skill and skill.get('version')!=plan['version']:
        skill=next((v for v in skill.get('previousVersions',[]) if v.get('version')==plan['version']),None)
    observation=a.get('policyObservation') or {}
    out=native_motion_learning.infer(skill or {},phase,observation)
    measured=observation.get('applied') or plan['origin']
    safe=dict(valid=False,status=out.get('status','invalid policy prediction'),jointOffsets=deepcopy(measured),
              faceChannels={},domain=deepcopy(out.get('domain',{})))
    if 'jointOffsets' not in out or 'faceChannels' not in out:return safe
    try:
        body=_body_pose(out.get('bodyPose'))
        targets={k:deepcopy(v) for k,v in plan['origin'].items() if body is None or k not in BODY_BONES};limited={}
        for key,row in out['jointOffsets'].items():
            if body is not None and key in BODY_BONES:continue # already represented by fitted local skeleton
            axes=performance.AXES.get(key)
            if not axes or not isinstance(row,list) or len(row)!=len(axes) or not all(_finite(v) for v in row):return safe
            value=[max(lo,min(hi,v)) for v,(_,lo,hi) in zip(row,axes)]
            if value!=row:limited[key]=dict(predicted=row,admitted=value)
            targets[key]=value
        offsets(targets)
        channels={}
        allowed=room_style.appearance_schema(s.get('lipRig'))['faceChannels']['properties']
        for key,value in out['faceChannels'].items():
            if key not in allowed or not _finite(value):return safe
            bounds=allowed[key];admitted=max(bounds['minimum'],min(bounds['maximum'],value))
            if admitted!=value:limited[key]=dict(predicted=value,admitted=admitted)
            channels[key]=admitted
        return dict(valid=True,status=out['status'],jointOffsets=targets,faceChannels=channels,
                    domain=out['domain'],limited=limited,bodyPose=body,bodyDomain=deepcopy(out.get('bodyDomain')) )
    except (KeyError,TypeError,ValueError):return safe

def observe_policy(s,a,data,record,now):
    if not a.get('learnedMotion') or data.get('policyGeneration')!=a.get('policyGeneration'):return
    p=record['progress'];proposal=policy_proposal(s,a,p)
    if not proposal['valid']:
        a['policyFailure']=proposal['status'];return
    if not _matches(proposal['jointOffsets'],record['requested']):return
    target=proposal.get('bodyPose');echo=record.get('bodyPoseRequested')
    if target is not None:
        identity=_body_error(target,echo)
        if identity is None or identity['maxJointErrorDegrees']>.001 or identity['pelvisErrorM']>.00001:return
    if p==1 and now>=a['start']+a['duration']:
        desired,actual=record['requested'],record['applied']
        keys=[k for k in a['learnedMotion']['joints'] if k in desired]
        reached=all(k in desired and k in actual and _matches({k:desired[k]},{k:actual[k]}) and k not in record['constraints'] for k in keys)
        reached=reached and all(k in record['face'] and abs(record['face'][k]-v)<.001 for k,v in proposal['faceChannels'].items())
        pose_error=_body_error(target,record.get('bodyPoseActual'))
        # A continuous fitted skeletal target is measured, not accepted or
        # rejected at an invented angular/position success threshold. Native
        # physical corrections remain visible as exact residuals.
        reached=reached and not proposal.get('limited')
        a['articulationReceipt']=dict(verification='renderer-measured fitted controls',requestedControlsReached=reached,
             measurement=deepcopy(record),modelVersion=a['learnedMotion']['version'],modelLabel=a['learnedMotion']['label'],
             policyDomain=proposal['domain'],bodyDomain=proposal.get('bodyDomain'),bodyPoseError=pose_error,
             fittedBodyStatus='measured' if target is not None else 'not requested',nativeLimits=proposal['limited'],
             meaning='Measured execution of learned controls; intended task/contact success requires its own observed result. Skeletal residuals are continuous measured feedback, not a binary success threshold.')
    else:
        a['policyObservation']=deepcopy(record)
        a['policyGeneration']+=1

def finish_policy(s,a,record=None):
    plan=a['learnedMotion'];receipt=a.get('articulationReceipt')
    if receipt:record=receipt['measurement']
    if record and record.get('actionId')==a['id']:
        accepted={k:deepcopy(v) for k,v in record.get('applied',{}).items() if k in plan['joints']}
        body=record.get('bodyPoseActual') if record.get('bodyPoseRequested') else None
        origin={k:v for k,v in plan['origin'].items() if body is None or k not in BODY_BONES}
        s['jointOffsets']={k:v for k,v in {**origin,**accepted}.items() if any(abs(x)>1e-8 for x in v)}
        if body:
            s['nativeBodyPose']=_body_pose(body);s['nativeBodyPosture']=s['posture']
        if plan['face']:
            s['faceChannels']={**plan['faceOrigin'],**{k:record['face'][k] for k in plan['face'] if k in record['face']}}
    if receipt:
        s['lastArticulation']=deepcopy(receipt)
        skill=s.get('motorSkills',{}).get('articulation '+plan['label'])
        if skill and skill['version']==plan['version']:
            skill['trials']=skill.get('trials',0)+1
            if receipt['requestedControlsReached'] and not record.get('bodyPoseConstraints'):skill['runs']=skill.get('runs',0)+1
    return receipt

def learned_catalog(s):
    result={}
    for label in learned_names(s):
        skill=s['motorSkills']['articulation '+label];meta=skill['nativeMotion']
        result[label]=dict(version=skill['version'],durationSeconds=skill['durationSeconds'],
          trainedDirectControls=bool((skill.get('nets') or {}).get('direct')),
          trainedSkeleton=bool((skill.get('nets') or {}).get('bodyPose')),
          validation=meta.get('validation'),bodyValidation=(meta.get('body') or {}).get('validation'),
          effectEvidence=meta.get('effectEvidence'))
    return result
