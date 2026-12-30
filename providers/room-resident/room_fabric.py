"""Native point-grip commands and measured bedding state. Rendering is the
single physics authority; an elapsed animation never proves a successful grip."""
import base64,binascii,math,json,re,struct,time
from pathlib import Path
from copy import deepcopy
import grasp
COLS,ROWS=17,19
REST=json.loads((Path(__file__).parent/'web/room_fabric_rest.json').read_text())['xyz']
def material_coordinates(s):
    q=s.get('quiltSurface')
    if q:return q['positions']
    # Cold start or an older save: this is the authored rest geometry for
    # planning the first reach only. Success still requires incoming contact.
    base=grasp.OBJECTS['quilt']['center'];x,y,z,r=grasp.pose(s,'quilt');c=math.cos(r);d=math.sin(r);pts=[]
    for px,py,pz in zip(REST[::3],REST[1::3],REST[2::3]):
        ax,az=px-base[0],pz-base[2];pts.extend((1000*(x+ax*c+az*d),1000*(y+py-base[1]),1000*(z+az*c-ax*d)))
    return pts
ACTIONS=('grasp_fabric','move_fabric','release_fabric')
def numbers(v,n):
    return isinstance(v,(list,tuple)) and len(v)==n and all(type(x) in (int,float) and math.isfinite(x) for x in v)
def surface_point(s,uv):
    p=material_coordinates(s)
    x,y=uv[0]*(COLS-1),uv[1]*(ROWS-1);i,j=min(COLS-2,int(x)),min(ROWS-2,int(y))
    a,b=x-i,y-j
    cell=((j*COLS+i,(1-a)*(1-b)),(j*COLS+i+1,a*(1-b)),((j+1)*COLS+i,(1-a)*b),((j+1)*COLS+i+1,a*b))
    return [sum(p[3*n+c]*w for n,w in cell)/1000 for c in range(3)]
def choices(s):
    if not s.get('silk'):return {}
    return {k:['quilt'] for k in (ACTIONS[1:] if s.get('fabricHold') else ACTIONS[:1])}
def plan(s,d):
    k=d['action'];hold=s.get('fabricHold');side=(hold or {}).get('hand',d.get('hand','right'))
    if side not in ('left','right'):raise ValueError('Choose left or right hand')
    if side=='left' and s.get('phoneHeld'):raise ValueError('The left hand is holding the phone')
    if k=='move_object':
        # Compatibility with existing object relocation: carry by a material
        # point, not by applying a rigid transform to all quilt vertices.
        goal=grasp.destination(s,'quilt',d.get('destination'))
        source=s if s.get('quiltSurface') else dict(s,quiltSurface={'positions':material_coordinates(s)})
        chosen=(hold or {}).get('uv')
        if chosen is None:
            chosen=min(([i/(COLS-1),j/(ROWS-1)] for j in range(ROWS) for i in range(COLS)),
                key=lambda uv:math.dist([s['x'],s['z']],[surface_point(source,uv)[0],surface_point(source,uv)[2]]))
        uv=chosen;start=surface_point(s,uv);old=grasp.pose(s,'quilt')
        goal=[start[i]+goal[i]-old[i] for i in range(3)];k='carry_fabric'
    elif k=='grasp_fabric':
        uv=d.get('point')
        if not numbers(uv,2) or any(v<0 or v>1 for v in uv):raise ValueError('Choose a material coordinate [u,v] on this sheet')
        start=goal=surface_point(s,uv)
    else:
        if not hold:raise ValueError('No measured cloth grip')
        uv=hold['uv'];start=surface_point(s,uv)
        goal=d.get('destination') if k=='move_fabric' else start
        if not numbers(goal,3):raise ValueError('Use the room point [x,y,z] in metres')
    dur=(2 if k=='carry_fabric' else 1.05)+math.dist(start,goal)/.55
    return dur,dict(action=k,hand=side,uv=list(uv),start=start,goal=list(goal))
def sample(p,cmd,progress):
    if cmd.get('approachSeconds'):
        progress=max(0,(progress*cmd['duration']-cmd['approachSeconds'])/(cmd['duration']-cmd['approachSeconds']))
    k=cmd['action'];u=min(1,max(0,(progress-.20)/.63 if k=='carry_fabric' else progress));u=u*u*(3-2*u);side=1 if cmd['hand']=='left' else -1
    at=[a+(b-a)*u for a,b in zip(cmd['start'],cmd['goal'])]
    weight=min(1,progress/.55) if k=='grasp_fabric' else (max(0,1-progress)/.5 if k=='release_fabric' and progress>.5 else 1)
    close=min(1,max(0,(progress-.35)/.3)) if k=='grasp_fabric' else (max(0,1-progress/.5) if k=='release_fabric' else 1)
    if k=='carry_fabric':weight=min(1,max(0,progress/.16),max(0,(1-progress)/.12));close=min(1,max(0,(progress-.08)/.08),max(0,(.90-progress)/.05))
    angle=p.get('yaw',0);axis=[side*math.cos(angle),0,-side*math.sin(angle)];row=[math.sin(angle),0,math.cos(angle)]
    gap=.01+.012*(1-close)
    thumb=[v+d*gap for v,d in zip(at,axis)]
    fingers=[[v-d*gap+j*.016*t for v,d,t in zip(at,axis,row)] for j in range(4)]
    p['grip']=dict(id='quilt',held=close,pitch=0,contact=bool(p.get('fabricHold')),hands=[
        dict(side=side,center=at,axis=axis,thumb=thumb,fingers=fingers,close=close,weight=weight,force=0)])
def apply_sample(p,a=None):
    cmd=(a or {}).get('fabricOperation');hold=p.get('fabricHold')
    if cmd:
        p['fabricOperation']=cmd
        # Keep the planned point in the operation for diagnostics. While
        # reaching, aim the existing IK at the latest material measurement.
        # Once held, following the material would conceal a slipping grip.
        q=p.get('quiltSurface')
        if (cmd['action']=='grasp_fabric' and not hold and q
                and q.get('mechanics',{}).get('accepted') is True):
            cmd=dict(cmd,goal=surface_point(p,cmd['uv']))
        sample(p,cmd,p['progress'])
    elif hold and not p.get('grip'):
        at=hold['handPosition'];sample(p,dict(action='held',hand=hold['hand'],start=at,goal=at),1)
def valid_material_clock(clock):
    if not isinstance(clock,dict) or set(clock)!={'attemptedSteps','acceptedSteps','acceptedAt'}:return False
    attempts,steps,at=clock['attemptedSteps'],clock['acceptedSteps'],clock['acceptedAt']
    if type(attempts)!=int or type(steps)!=int or not 0<=steps<=attempts<2**53:return False
    if not steps:return at is None
    return type(at) in (int,float) and 0<at<2**53

def valid_progress(q,old):
    # One report may include several accepted intervals and end in a
    # rollback. Only the accepted prefix can move the material boundary.
    clock=q['materialClock']
    if not valid_material_clock(clock) or 'dynamics' not in q:return False
    accepted=q.get('mechanics',{}).get('accepted')
    if type(accepted)!=bool:return False
    if q.get('settled') and (not accepted or q.get('grip') or q.get('viewerHolding')):return False
    prior=old.get('materialClock') or {}
    attempted=clock['attemptedSteps']-prior.get('attemptedSteps',0)
    advanced=clock['acceptedSteps']-prior.get('acceptedSteps',0)
    if attempted<=0 or not 0<=advanced<=attempted:return False
    if accepted and not advanced or not accepted and advanced==attempted:return False
    if not advanced:
        if clock['acceptedAt']!=prior.get('acceptedAt'):return False
        if old.get('dynamics') and any(q[k]!=old[k] for k in ('dynamics','positions','previous')):return False
    return True

def material_observation(clock,settled,accepted,now):
    """Wall age belongs to the solver sample, independent of the camera."""
    at=clock['acceptedAt']
    return dict(**clock,ageSeconds=now-at if at is not None and now>=at else None,
                acceptedSeconds=clock['acceptedSteps']/45,
                rejectedSteps=clock['attemptedSteps']-clock['acceptedSteps'],
                settled=settled,lastAttemptAccepted=accepted)

def material_status(s):
    q=s.get('quiltSurface')
    if not q:return 'awaiting rendered fabric'
    if not q.get('mechanics'):
        # A legacy grid cannot establish an accepted sequence or a time.
        return 'last measured' if q.get('positions')!=q.get('previous') else 'measured'
    if not q['mechanics'].get('accepted'):return 'last measured'
    # An unchanged, settled sheet needs no touch or periodic proof of rest.
    # A moving sheet can only be described at its own last sample.
    unchanged=(q.get('settled') and q['revision']==s.get('roomRevision')
               and q.get('physicalEpoch')==s.get('physicalEpoch')
               and not (s.get('activity') or {}).get('fabricOperation'))
    return 'measured' if unchanged else 'last measured'

def observe(s,now=None):
    q=s.get('quiltSurface')
    if not q:return {'status':'awaiting rendered fabric'}
    uv=[[0,0],[1,0],[.5,.5],[0,1],[1,1]]
    result=dict(status=material_status(s),materialAxes='u across quilt, v from head edge to foot/fringe; room positions in metres',landmarks=[dict(uv=p,xyz=surface_point(s,p)) for p in uv],
                 contactNodes=q['contacts'],held=q.get('grip'),reportSequence=q['seq'])
    clock=q.get('materialClock')
    # A historical publication sequence is not an acceptance counter.
    result['shapeSequence']=clock['acceptedSteps'] if clock else None
    result['materialClock']=material_observation(clock,q.get('settled',False),q['mechanics']['accepted'],
                                                 time.time() if now is None else now) if clock else None
    if q.get('mechanics'):
        result['mechanics']={**q['mechanics'],'provenance':'Authored quilt, assumed material. Reaction forces are solver estimates.'}
    if q.get('armGeometry'):
        arms=deepcopy(q['armGeometry'])
        for side,arm in arms.items():
            arm['upperArmMm']=round(math.dist(arm['shoulder'],arm['elbow'])*1000,1)
            arm['forearmMm']=round(math.dist(arm['elbow'],arm['wrist'])*1000,1)
            # Facts about nearest sampled nodes; never limit what point the
            # model can choose or claim a grip before the renderer confirms.
            for joint in ('shoulder','wrist'):
                points=q['positions']
                node=min(range(COLS*ROWS),key=lambda i:math.dist(arm[joint],[v/1000 for v in points[3*i:3*i+3]]))
                point=[v/1000 for v in points[3*node:3*node+3]]
                arm['nearestMaterialTo'+joint.title()]={'uv':[node%COLS/(COLS-1),node//COLS/(ROWS-1)],'xyz':point,'distanceMm':round(math.dist(arm[joint],point)*1000,1)}
        result['armGeometry']={'revision':q['revision'],'current':q['revision']==s.get('roomRevision'),
            'arms':arms,'meaning':'Measured shoulder, elbow and wrist world points; upper and lower arm lengths are observed. Moving the torso or posture may change reach. Geometry is evidence, not an action restriction.'}
        for landmark in result['landmarks']:
            landmark['shoulderDistancesMm']={side:round(math.dist(arm['shoulder'],landmark['xyz'])*1000,1) for side,arm in arms.items()}
    return result
def contact_diagnostic(data,cmd):
    # Optional renderer evidence, not a new action gate.
    if not isinstance(data,dict) or type(data.get('attempts'))!=int or data['attempts']<1:return None
    result={'attempts':data['attempts']}
    for key in ('last','closest'):
        row=data.get(key)
        if not isinstance(row,dict) or row.get('hand')!=cmd['hand'] or row.get('uv')!=cmd['uv']:return None
        if row.get('contactTest') not in ('no-hand-measurement','pads-not-opposed','arm-obstructed','cloth-outside-opposing-pads','hand-outside-cloth-grip','contact-established'):return None
        if type(row.get('padMeasurement'))!=bool or not numbers(row.get('target'),3):return None
        if type(row.get('progress')) not in (int,float) or not math.isfinite(row['progress']) or not 0<=row['progress']<=1:return None
        clean={k:deepcopy(row[k]) for k in ('uv','hand','progress','target','padMeasurement','contactTest')}
        for field in ('plannedTarget','actualHand','thumb','index','shoulder','elbow','wrist'):
            if field in row:
                if not numbers(row[field],3):return None
                clean[field]=list(row[field])
        for field in ('targetDriftMm','handToClothMm','shoulderToClothMm','measuredArmPathMm','padSeparationMm','padToClothMm','thumbRadiusMm','indexRadiusMm'):
            if field in row:
                v=row[field]
                if type(v) not in (int,float) or not math.isfinite(v) or v<0:return None
                clean[field]=v
        result[key]=clean
    result['meaning']='Renderer measured physical contact attempts. Distances are millimetres, points are world metres. Measured arm path is an observed reach estimate, not proof of maximum reach or a new action constraint.'
    return result

def valid_checkpoint(q):
    d=q.get('dynamics')
    if not isinstance(d,dict) or d.get('format')!='f64le-v1' or set(d)-{'interactiveRest'}!={'format','data','stepSeconds','refinement','refinementPhase'}:return False
    if any(type(d.get(k))!=int or not 0<=d[k]<=limit for k,limit in (('refinement',7),('refinementPhase',3))):return False
    if 'interactiveRest' in d:
        edges=(COLS-1)*ROWS+(ROWS-1)*COLS+(COLS-1)*(ROWS-1)
        rest=d['interactiveRest']
        if not numbers(rest,edges) or any(v<0 for v in rest):return False
    if not numbers([d.get('stepSeconds')],1) or not 0<d['stepSeconds']<=1/45:return False
    # Two xyz samples and three branch strains per triangle.
    n=6*COLS*ROWS+6*(COLS-1)*(ROWS-1)
    if not isinstance(d.get('data'),str) or len(d['data'])!=4*((8*n+2)//3):return False
    try:
        raw=base64.b64decode(d['data'],validate=True)
    except (ValueError,binascii.Error):return False
    if len(raw)!=8*n:return False
    values=struct.unpack(f'<{n}d',raw)
    if not all(math.isfinite(x) for x in values):return False
    return all(abs(1000*x-y)<=.500000001 for x,y in zip(values,q['positions']+q['previous']))

def valid_mechanics(d):
    fields={'thicknessM','densityKgM2','massKg','peakAxialExtension','estimatedSupportN',
            'handForceEstimateN','handSlipM','membraneJ','bendingJ','kineticJ','gravityJ','totalJ',
            'unresolvedJ','workBoundJ','substeps','retries'}
    if not isinstance(d,dict) or type(d.get('accepted',False))!=bool:return False
    fields.update(k for k in ('importWorkJ','importCorrectionM','netWorkResidualJ','workToleranceJ') if k in d)
    quality=set(d)&{'quality','fullWorkChecked'}
    if quality and (quality!={'quality','fullWorkChecked'} or d['quality']!='interactive-position' or d['fullWorkChecked'] is not False):return False
    return (set(d)-{'accepted'}-quality==fields|{'material','checked'}
            and d['material']=='quilt' and type(d['checked'])==bool
            and numbers([d[k] for k in fields],len(fields))
            and all(type(d[k])==int and d[k]>=0 for k in ('substeps','retries')))

def acquisition(s,q,cmd):
    """Independently check a NEW witness before persisting a native grip.

    The contact point and pads must be contemporaneous. The diagnostic
    'closest' may describe an earlier failed attempt, never use it here.
    """
    import room_paths
    grip=q['grip']
    if not cmd or cmd['action'] not in ('grasp_fabric','carry_fabric'):return 'unrequested-contact'
    if cmd['hand']!=grip['hand'] or cmd['uv']!=grip['uv']:return 'wrong-contact'
    proof=q.get('support')
    if not q.get('physicalFrame') or not isinstance(proof,dict):return 'contact-unverified'
    if not q.get('mechanics',{}).get('accepted'):return 'integration-rejected'
    if not all(numbers(proof.get(k),3) for k in ('thumb','index','point')):return 'contact-unverified'
    a,b,point=proof['thumb'],proof['index'],proof['point']
    radii=[proof.get(k) for k in ('thumbRadiusM','indexRadiusM')]
    if not numbers(radii,2) or min(radii)<=0:return 'contact-unverified'
    # Mesh positions on the wire are nearest mm. Each interpolated
    # component has at most half a unit of quantization error.
    at=surface_point({'quiltSurface':q},grip['uv'])
    if max(abs(x-y) for x,y in zip(point,at))>.000500001:return 'wrong-contact'
    half=q['mechanics']['thicknessM']/2
    dot=sum((x-u)*(v-u) for x,u,v in zip(point,a,b))
    if not 0<dot<math.dist(a,b)**2 or any(math.dist(tip,point)>=r+half for tip,r in zip((a,b),radii)):
        return 'contact-missed'
    arm=(q.get('armGeometry') or {}).get(grip['hand']) if isinstance(q.get('armGeometry'),dict) else None
    if not isinstance(arm,dict) or not all(numbers(arm.get(k),3) for k in ('shoulder','elbow','wrist')):
        return 'contact-unverified'
    suffix=grip['hand'][0].upper()
    poses={k+suffix:arm[j] for k,j in zip(('UpperArm','Forearm','Hand'),('shoulder','elbow','wrist'))}
    if room_paths.measure_obstruction(s,poses,grip['hand'],point):return 'obstructed'
    return None


def valid_sleep_state(value):
    if not isinstance(value,dict) or set(value)!={'version','environment','profile','quietSeconds','checkpoint'} or value['version']!=1:
        return False
    criteria={'quietSeconds','driftM','peakOuterSpeedMps','rmsOuterSpeedMps','bulkVelocityMps','historyDrift','peakOuterThickness','rmsOuterThickness','windowPeakThickness','windowRmsThickness'}
    profile=value['profile'];checkpoint=value['checkpoint']
    if not isinstance(checkpoint,dict) or set(checkpoint) not in ({'seq'},{'seq','acceptedSteps'}) or any(type(n)!=int or n<0 for n in checkpoint.values()):return False
    return (isinstance(value['environment'],str) and isinstance(profile,dict) and set(profile)==criteria
        and all(type(v) in (int,float) and math.isfinite(v) and v>0 for v in profile.values())
        and type(value['quietSeconds']) in (int,float) and math.isfinite(value['quietSeconds'])
        and value['quietSeconds']>=profile['quietSeconds'])


def receive(world,data,*,checkpoint_only=False):
    s=world.s;a=s.get('activity') or {};q=data
    if not isinstance(q,dict) or not s.get('silk') or q.get('revision')!=s.get('roomRevision') or q.get('operationId')!=a.get('id',''):return False
    if (q.get('cols'),q.get('rows'))!=(COLS,ROWS) or type(q.get('seq'))!=int:return False
    for key in ('positions','previous'):
        v=q.get(key);n=COLS*ROWS*3
        if not isinstance(v,list) or len(v)!=n or any(type(i)!=int or abs(i)>1000000 for i in v):return False
    def known_contact(k):
        return (isinstance(k,str) and k!='quilt' and
                (k in grasp.OBJECTS or k in {'resident','clothing','floor','finger'} or
                 re.fullmatch(r'cloth-[0-9]+|wardrobe(?:[:./_-][a-zA-Z0-9. /:_-]+)?',k) or
                 any(t['id']==k for t in (s.get('textiles') or {}).get('tools',[]))))
    if not isinstance(q.get('contacts'),dict) or any(not known_contact(k) or type(v)!=int or not 0<=v<=COLS*ROWS for k,v in q['contacts'].items()):return False
    if 'dynamics' in q and not valid_checkpoint(q):return False
    if 'mechanics' in q and not valid_mechanics(q['mechanics']):return False
    if 'gripOffset' in q and (not q.get('grip') or not numbers(q['gripOffset'],3) or math.hypot(*q['gripOffset'])>.06500001):return False
    if 'grip' not in q or any(k in q and type(q[k])!=bool for k in ('viewerHolding','settled')):return False
    if 'sleepState' in q and (not valid_sleep_state(q['sleepState']) or not q.get('settled')
        or q.get('grip') or q.get('viewerHolding') or not q.get('dynamics')
        or not isinstance(q.get('materialClock'),dict)
        or q['sleepState']['checkpoint']!={'seq':q['seq'],'acceptedSteps':q['materialClock'].get('acceptedSteps')}
        or not q.get('mechanics',{}).get('checked') or q.get('mechanics',{}).get('accepted') is not True):return False
    grip=q.get('grip')
    if grip is not None and (not isinstance(grip,dict) or grip.get('hand') not in ('left','right') or not numbers(grip.get('uv'),2) or any(v<0 or v>1 for v in grip['uv'])):return False
    if q.get('hand') is not None and not numbers(q['hand'],3):return False
    old=s.get('quiltSurface') or {};marker=s.get('_materialCheckpoint') or {}
    # A final semantic receipt can promote the *exact same* already
    # durable material boundary once (as workshop does). Never re-advance
    # geometry or let a delayed altered packet claim a grip/outcome.
    fields=('cols','rows','positions','previous','contacts','revision','operationId','seq','grip',
            'dynamics','mechanics','gripOffset','materialClock','settled','physicalEpoch','sleepState')
    promote=(not checkpoint_only and marker.get('quiltSeq')==q['seq'] and
       marker.get('revision')==s.get('roomRevision') and marker.get('actionId')==a.get('id','') and
       marker.get('physicalEpoch')==s.get('physicalEpoch') and all(q.get(k)==old.get(k) for k in fields) and
       (q.get('armGeometry') or {})==(old.get('armGeometry') or {}))
    if not promote and old.get('revision')==q['revision'] and old.get('operationId')==q['operationId'] and q['seq']<=old.get('seq',-1):return False
    if checkpoint_only and (q.get('physicalEpoch')!=s.get('physicalEpoch') or q.get('mechanics',{}).get('accepted') is not True or q.get('mechanics',{}).get('checked') is not True or 'materialClock' not in q or 'dynamics' not in q):return False
    if 'materialClock' in q:
        if not promote and (q['seq']<=old.get('seq',-1) or not valid_progress(q,old)):return False
    elif 'materialClock' in old:
        # Never overwrite a clocked checkpoint with a delayed legacy report.
        return False
    import physical_state
    if not physical_state.capture(s,a,q):return False
    cmd=a.get('fabricOperation');out=q.get('outcome')
    if q.get('mechanics',{}).get('accepted') is False and out in ('held','moved','released','carried'):
        out='integration-rejected'
    prior=s.get('fabricHold') or {}
    retained=grip and all(prior.get(k)==grip[k] for k in ('hand','uv'))
    if grip and not retained and getattr(world,'native_contact',False):
        problem=acquisition(s,q,cmd)
        if problem:
            # Keep the measured geometry even when support is refused.
            # A subsequent idle renderer sees no hold and drops the constraint.
            grip=None
            q=dict(q,grip=None)
            q.pop('gripOffset',None)
            out=problem
    # Only copy the validated schema, never arbitrary renderer fields into state.
    s['quiltSurface']={k:deepcopy(q[k]) for k in ('cols','rows','positions','previous','contacts','revision','operationId','seq','grip')}
    for k in ('dynamics','mechanics','gripOffset','materialClock','settled','physicalEpoch','sleepState'):
        if k in q:s['quiltSurface'][k]=deepcopy(q[k])
    arms=q.get('armGeometry')
    if isinstance(arms,dict):
        clean={}
        for side in ('left','right'):
            arm=arms.get(side)
            if isinstance(arm,dict) and all(numbers(arm.get(k),3) for k in ('shoulder','elbow','wrist')):
                clean[side]={k:list(arm[k]) for k in ('shoulder','elbow','wrist')}
        if clean:s['quiltSurface']['armGeometry']=clean
    xyz=q['positions'];s['quiltSurface']['center']=[round((max(xyz[i::3])+min(xyz[i::3]))*.0005,4) for i in range(3)]
    if not grip and (out=='lost-contact' or checkpoint_only):s.pop('fabricHold',None)
    if not checkpoint_only and cmd and out in ('held','moved','released','carried','missed','lost-contact','out-of-reach','integration-rejected','obstructed','wrong-contact','unrequested-contact','contact-missed','contact-unverified'):
        ok={'grasp_fabric':'held','move_fabric':'moved','release_fabric':'released','carry_fabric':'carried'}[cmd['action']]==out
        if ok and cmd['action'] not in ('release_fabric','carry_fabric'):ok=bool(grip and grip['hand']==cmd['hand'] and grip['uv']==cmd['uv'] and numbers(q.get('hand'),3))
        if ok and cmd['action'] in ('release_fabric','carry_fabric'):ok=not grip
        if ok and cmd['action']=='move_fabric':ok=math.dist(surface_point(s,cmd['uv']),cmd['goal'])<.09
        a['fabricReceipt']={'ok':ok,'outcome':out}
        diagnostic=contact_diagnostic(q.get('contactDiagnostic'),cmd)
        if diagnostic:a['fabricReceipt']['contactDiagnostic']=diagnostic
        if ok and grip:s['fabricHold']={**deepcopy(grip),'handPosition':list(q['hand'])}
        elif not grip:s.pop('fabricHold',None)
    if promote:marker.pop('quiltSeq',None)
    return True

class ApproachError(ValueError):
    """A plan that cannot start. No elapsed action or failed grip is implied."""
    def __init__(self,report):
        self.approach=report
        super().__init__('Approach '+report['status']+' before movement. '+report['reason'])


def approach(s,cmd):
    """Plan against the actual material point. A stance never proves contact."""
    import room_paths
    action=cmd['action']
    if action=='release_fabric':
        cmd['approach']=dict(status='release')
        return []
    target=cmd['goal'] if action=='move_fabric' else cmd['start']
    model=room_paths.reach_model(s,cmd['hand'],exclude=(cmd.get('id'),))
    origin=model.origin
    info=cmd['approach']=dict(target=list(target),hand=cmd['hand'],posture=s['posture'],
        armSource=model.source,armLinksM=[model.upper,model.lower],wristToPadsM=model.pad,padSource=model.pad_source,
        origin=list(origin),reachIsEstimate=True)
    if model.wrist:
        info.update(wristDistanceM=math.dist(model.wrist,target),
                    shoulderDistanceM=math.dist(model.shoulder,target))
    def reject(status,reason):
        info.update(status=status,reason=reason)
        raise ApproachError(info)
    x,y,z=target
    if abs(x)>grasp.ROOM_HALF_X or abs(z)>grasp.ROOM_HALF_Z or not 0<=y<=grasp.ROOM_TOP:
        reject('unreachable','Requested material point is outside the room.')
    here=model.solve(origin,target)
    if here['reachable']:
        info.update(status='in-place',plannedDistanceM=0.)
        return []
    if not model.standing:
        # A seated or recumbent resident may extend the arm to its actual
        # limit for sensory feedback. No scripted stand, walk or attachment.
        info.update(status='posture-limited',plannedDistanceM=0.,
                    reason='No clear wrist solution in this posture. Reach in place only.')
        if here.get('obstruction'):info['obstruction']=here['obstruction']
        return []
    blocked=here.get('obstruction')
    candidates=[]
    # Search bearings and elbow extensions instead of assuming every body
    # has the same useful stance radius. Include the current floor position
    # facing the requested point, so a pure turn need not become a walk.
    bearing=math.atan2(x-origin[0],z-origin[1])
    goals=[(*origin[:2],bearing)]
    for i in range(24):
        yaw=bearing+math.tau*i/24
        for reach in model.stance_samples():
            goals.append((x-reach*math.sin(yaw),z-reach*math.cos(yaw),yaw))
    for goal in goals:
        floor=grasp.platform(s,*goal[:2])
        if not model.possible(goal,target,floor):continue
        if not room_paths.free(s,*goal[:2]) and not floor:
            blocked=blocked or 'standing clearance'
            continue
        # Penalize climbing. Visit nearer options first and stop once even
        # a direct walk could not improve on the current route.
        candidates.append((2*floor+math.dist(origin[:2],goal[:2])/.82,goal,floor))
    best=None
    for lower,goal,floor in sorted(candidates):
        if best and lower>=best[0]:break
        fit=model.solve(goal,target)
        if not fit['reachable']:
            blocked=fit.get('obstruction') or blocked
            continue
        try:steps=room_paths.walk(s,goal)
        except ValueError as error:
            blocked=str(error)
            continue
        cost=sum(step[3] for step in steps)+2*floor
        if not best or cost<best[0]:best=(cost,steps,goal)
    if not best:
        if blocked:
            info['obstruction']=blocked
            reject('obstructed','No clear route and supported reach found because of '+blocked+'.')
        reject('unreachable','No supported stance found within joint and hand reach.')
    _,steps,stance=best
    info.update(status='planned',stance=list(stance),plannedDistanceM=sum(step[4] for step in steps))
    return steps
