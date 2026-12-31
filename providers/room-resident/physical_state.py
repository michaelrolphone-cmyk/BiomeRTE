"""Clocked physical boundaries independent of semantic action completion.

A motion is always sampled from its immutable origin. The active checkpoint
holds elapsed physical work. Only finish materializes it into the idle state.
The pelvis is a *joint*, not the root of the room coordinate system.
"""
import math
import uuid
from copy import deepcopy

import articulation

ROOT = ('x','z','yaw','distance')
PASSIVE = {'wait','text','read','memory','sleep','phone_result','prefer_fit'}


def discontinuity(s, *, relocate=False):
    s['physicalEpoch']=uuid.uuid4().hex
    if not relocate:
        return
    s.pop('physicalStop',None)
    s.pop('fabricHold',None)
    q=s.get('quiltSurface')
    if q:
        q.update(grip=None)
        q.pop('gripOffset',None)
        q.pop('armGeometry',None)
    stock=s.get('textiles')
    if stock:
        stock['holds']={}


def initialize(s,a):
    if not s.get('silk') or a['action'] in PASSIVE:
        return
    a['physicalOrigin']={k:s[k] for k in ROOT}
    q=s.get('quiltSurface')
    if q and a.get('fabricOperation'):
        import room_fabric
        a['materialOrigin']=room_fabric.surface_point(s,a['fabricOperation']['uv'])
        a['surfaceSeq']=q.get('seq')


def elapsed(a,now):
    return max(0.,min(a['duration'],now-a['start']))


def numerical_owner_mismatches(current,owner,activity,*,elapsed_required):
    """A sampled trajectory time is not an immutable operation identifier.
    Preserve exact owner identity and the physical capture monotone bounds.
    """
    keys=("roomRevision","physicalEpoch","actionId")
    mismatches=[k for k in keys if current.get(k)!=owner.get(k)]
    if not elapsed_required:return mismatches
    requested=owner.get("physicalElapsed");now=current.get("physicalElapsed")
    if requested is None and now is None:return mismatches
    if not isinstance(activity,dict) or activity.get("id")!=owner.get("actionId") or not activity.get("physicalOrigin"):
        return [*mismatches,"physicalElapsed"]
    last=(activity.get("physicalFrame") or {}).get("elapsed",0.)
    duration=activity.get("duration")
    if not all(type(v) in (int,float) and math.isfinite(v) for v in (requested,now,last,duration)):
        return [*mismatches,"physicalElapsed"]
    # Same numerical tolerance as capture()'s physical frame boundary.
    if not (0<=requested<=duration+1e-6 and requested<=now+1e-6 and requested+1e-6>=last):
        mismatches.append("physicalElapsed")
    return mismatches


def recovery_sample(world, request, now, sample):
    """Read-only exact sample of the current admitted trajectory.
    Cold origin is safe only before any durable physical frame has advanced.
    A retained body frame permits explicit cold material reconstruction there.
    Later requests remain at or ahead of the actual accepted boundary.
    """
    if type(request) is not dict or set(request)!={'roomRevision','physicalEpoch','actionId','physicalElapsed','initial'} or type(request['initial']) is not bool:
        return {'mode':'superseded'}
    a=world.s.get('activity') or {}
    current=world.snapshot(now)
    boundary=a.get('physicalFrame')
    if request['initial'] and boundary:
        # A cold renderer may reconstruct missing fitted state at the exact
        # already-durable body pose. It is NOT a new physical action sample
        # or proof that the lost garment velocities/history were restored.
        if (request['physicalElapsed']!=0 or world.s.get('paused') or
            numerical_owner_mismatches(current,request,a,elapsed_required=False) or
            not a.get('physicalOrigin')):
            return {'mode':'superseded'}
        # These controllers require their own current measurement to resume.
        # Retrying a historical sample forever would block that measurement.
        if a.get('learnedMotion') or a.get('articulationPlan') or a.get('facePlan'):
            return {'mode':'unavailable'}
        t=boundary.get('elapsed');clock=boundary.get('clock')
        if not all(type(x) in (int,float) and math.isfinite(x) for x in (t,clock,current.get('physicalElapsed'))) or not 0<=t<=current['physicalElapsed']+1e-6:
            return {'mode':'unavailable','reasonCode':'missing-accepted-body-pose','reason':'Exact accepted body boundary unavailable'}
        try:pose=articulation._body_pose(boundary.get('pose'))
        except ValueError:return {'mode':'unavailable','reasonCode':'missing-accepted-body-pose','reason':'Exact accepted body pose unavailable'}
        if pose is None:return {'mode':'unavailable','reasonCode':'missing-accepted-body-pose','reason':'Exact accepted body pose unavailable'}
        p=sample(world.s,a['start']+t)
        p.update(clock=clock,physicalElapsed=t,physicalRecoveryPose=pose)
        return {'mode':'resume','state':p}
    if numerical_owner_mismatches(current,request,a,elapsed_required=True) or world.s.get('paused'):
        return {'mode':'superseded'}
    if not a.get('physicalOrigin') or a.get('learnedMotion') or a.get('articulationPlan') or a.get('facePlan'):
        return {'mode':'unavailable' if request['initial'] else 'superseded'}
    t=request['physicalElapsed']
    if request['initial'] and t!=0:return {'mode':'superseded'}
    p=sample(world.s,a['start']+t)
    # The historical trajectory's material time, not a new wall timestamp.
    p['clock']=current['clock']-current['physicalElapsed']+t
    return {'mode':'sample','state':p}


def capture(s,a,packet,*,record=None):
    """Accept solved geometry only for this operation and monotone clock.

    Room coordinates are reconstructed from the admitted trajectory, never
    obtained by interpreting a joint or an unconstrained renderer coordinate
    as an owner relocation. Phase progress is local, elapsed is global.
    """
    if packet.get('physicalEpoch',s.get('physicalEpoch'))!=s.get('physicalEpoch'):
        return False
    frame=packet.get('physicalFrame')
    if frame is None or not a.get('physicalOrigin'):
        return True
    if not isinstance(frame,dict) or frame.get('id')!=a.get('id') or frame.get('epoch')!=s.get('physicalEpoch'):
        return False
    try:
        clock=frame['clock']
        t=frame['elapsed']
        if not all(type(x) in (int,float) and math.isfinite(x) for x in (clock,t)):return False
        if not 0<=t<=a['duration']+1e-6:return False
        if record is not None and abs(clock-record['clock'])>1e-5:return False
        old=a.get('physicalFrame')
        if old and (clock<old['clock'] or t+1e-6<old['elapsed']):return False
        pose=articulation._body_pose(frame.get('pose'))
        # Store only normalized native local transforms. Do not infer missing
        # controls from commands, or persist arbitrary fields from a packet.
        boundary=dict(id=a['id'],clock=clock,elapsed=min(a['duration'],t),pose=pose)
        if record is not None:
            if record.get('bodyPoseActual'):
                boundary['pose']=articulation._body_pose(record['bodyPoseActual'])
            record['physicalFrame']=deepcopy(boundary)
        a['physicalFrame']=boundary
        return True
    except (KeyError,TypeError,ValueError,OverflowError):
        return False


def recover(world,a,now):
    """A restart must not turn wall time offline into physical progress."""
    if not a.get('physicalOrigin') or a.get('learnedMotion') or a.get('articulationPlan') or a.get('facePlan'):
        return
    s=world.s
    boundary=a.get('physicalFrame')
    if boundary:
        t=boundary['elapsed']
        s['clock']=max(s['clock'],boundary['clock'])
    else:
        t=elapsed(a,s['pauseTime'] if s.get('paused') and 'pauseTime' in s else s['time'])
    a['start']=now-t
    s['time']=now
    if s.get('paused'):s['pauseTime']=now


def interrupt(s,a,now,sample):
    """Commit the accepted portion only, without applying success effects."""
    boundary=a.get('physicalFrame')
    if a.get('notExecuted') and not boundary:return
    if not a.get('physicalOrigin') and not (a.get('poses') or a.get('phases') or a.get('grasp') or a.get('ringTarget')):
        return
    at=now
    if boundary:
        at=a['start']+boundary['elapsed']
    elif s.get('paused') and not a.get('manualRoomCommand'):
        at=min(now,s.get('pauseTime',now))
    p=sample(s,at)
    for k in (*ROOT,'posture','ringLight','objects','closetSlide'):
        if k in p:s[k]=deepcopy(p[k])
    if a.get('phases'):
        # Only the completed phase prefix has taken effect.
        for k in ('phoneHeld','closetOpen','outfit','hair','hairSet'):
            if k in p:s[k]=deepcopy(p[k])
    if boundary and boundary.get('pose'):
        s['physicalStop']=dict(pose=boundary['pose'],posture=p['posture'])
    elif a.get('physicalOrigin') and at>a['start']:
        s.pop('physicalStop',None)


def report(s,a,error):
    start=a.get('physicalOrigin')
    if not start:return None
    frame=a.get('physicalFrame')
    dist=s['distance']-start['distance']
    delta=math.hypot(s['x']-start['x'],s['z']-start['z'])
    receipt=a.get('fabricReceipt') or {}
    cmd=a.get('fabricOperation') or a.get('textileOperation') or {}
    result=dict(root={k:round(s[k],5) for k in ROOT},posture=s['posture'],
                travelM=round(dist,5),rootDisplacementM=round(delta,5),
                evidence='renderer frame' if frame else 'world trajectory only',
                movement='performed' if delta or dist or s['yaw']!=start['yaw'] else
                'not-started' if a.get('notExecuted') and not frame else 'no root travel')
    if frame:result['elapsedS']=round(frame['elapsed'],4)
    if a.get('rigidContact'):
        import rigid_contact
        witness=rigid_contact.receipt(a)
        result.update(contact=witness['status'],object=witness['object'],
                      measuredSupportSamples=witness['acceptedSamples'])
        for key in ('gripState','obstruction','objectPosition','finalPosition'):
            if key in witness:result[key]=witness[key]
        delta=witness.get('finalDisplacementM',witness.get('displacementM'))
        if delta is not None:result['objectDisplacementM']=round(delta,5)
        result['hands']=[{k:v for k,v in row.items() if k in
                          ('hand','gapM','seatGapM','obstruction','opposed','surfaceCenter')}
                         for row in witness.get('hands',[])]
    if cmd:
        result.update(contact=receipt.get('outcome','unknown'),hand=cmd.get('hand'))
        if 'approach' in cmd:result['approach']=deepcopy(cmd['approach'])
        if 'start' in cmd:result['requestedM']=cmd['start']
        diagnostic=(receipt.get('contactDiagnostic') or {}).get('last') or {}
        reading=(receipt.get('contactDiagnostic') or {}).get('reading')
        if reading:result['reading']=reading
        for key in ('actualHand','target','handToClothMm','padToClothMm','contactTest','padSeparationMm','thumbRadiusMm','indexRadiusMm'):
            if key in diagnostic:result[key]=diagnostic[key]
    if a.get('fabricOperation'):
        import room_fabric
        q=s.get('quiltSurface') or {}
        if q.get('operationId')==a['id']:
            result['grip']=q.get('grip')
            point=room_fabric.surface_point(s,cmd['uv'])
            result['materialM']=point
            if 'materialOrigin' in a:
                result['materialDisplacementM']=round(math.dist(point,a['materialOrigin']),5)
            result['contactNodes']=q.get('contacts')
            if not q.get('grip') and error and result.get('materialDisplacementM',0)>0:
                result['effect']='material moved without confirmed grip; cause unknown'
    return result
