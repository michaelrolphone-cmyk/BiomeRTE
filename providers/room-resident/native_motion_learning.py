"""Explicit, reviewed motion learning from authenticated renderer receipts.

The evidence owner retains attempts (including failures). This adapter stores
fitted weights, supported observation domains, and operation provenance; no
recorded trajectory is used for playback. It never starts an action.
"""
from __future__ import annotations
from copy import deepcopy
import hashlib
import json
import math
from statistics import median
import motor_net as nn


def _number(v):
    return type(v) in (int,float) and math.isfinite(v)


def _vector(v):
    return isinstance(v,(list,tuple)) and bool(v) and all(_number(x) for x in v)


def _flatten(value,path,output):
    if _number(value):output[path]=float(value)
    elif type(value) is bool:output[path]=float(value)
    elif isinstance(value,dict):
        for k,v in value.items():
            if isinstance(k,str):_flatten(v,path+(k,),output)
    elif isinstance(value,(tuple,list)):
        for i,v in enumerate(value):_flatten(v,path+(i,),output)


def _sensors(sample):
    measured={}
    # Only achieved geometry and measured sensory fields, never requested
    # commands, predicted effects, or fabricated physical forces.
    for key in ('positions','localRotations','localPelvis','nativeControls',
                'face','support','tactile','environment','objects','phoneHeld','tissue','nativeContact','textileContact',
                'nativeFlex','availableRange','beddingContact'):
        if key in sample:
            value=sample[key]
            if key=='beddingContact':
                if not value.get('accepted') or not value.get('grip'):continue
                value={k:v for k,v in value.items() if k not in ('sequence','accepted')}
            if key=='tactile' and isinstance(value,dict) and value.get('status')=='measured':
                # Contact order and transient triangle IDs change as geometry
                # resolves. Never learn a probe queue position as a feature.
                value={'hands':{side:{k:v for k,v in row.items() if k not in ('probes','closest')}
                                for side,row in value.get('hands',{}).items()}}
            if key=='textileContact':
                value={k:v for k,v in value.items() if k!='sequence'}
                # A rejected trial exposes its last accepted geometry to the
                # observer. It is not evidence of a new achieved motion.
                if isinstance(value.get('surfaces'),dict):
                    value['surfaces']={k:v for k,v in value['surfaces'].items()
                                       if isinstance(v,dict) and v.get('accepted') is not False}
            if key=='localRotations' and isinstance(value,dict):
                # q and -q encode the same sensory state; use a stable lift
                # for input features independently of the trajectory targets.
                value={name:([-x for x in q] if _vector(q) and len(q)==4 and q[max(range(4),key=lambda i:abs(q[i]))]<0 else q)
                       for name,q in value.items()}
            _flatten(value,(key,),measured)
    # Distances provide placement cues invariant to world translation/yaw.
    import motion_practice
    for key,v in motion_practice.signals(sample).items():measured[('feedback',key)]=v
    return measured


def _controls(sample):
    result={}
    for name,value in (sample.get('nativeControls') or {}).items():
        if isinstance(name,str) and _vector(value):
            result[('joint',name)]=tuple(float(v) for v in value)
    for name,value in (sample.get('face') or {}).items():
        if isinstance(name,str) and _number(value):
            result[('face',name)]=(float(value),)
    return result


def _requested_names(sample):
    names=set()
    for field in ('requested','applied'):
        value=sample.get(field)
        if isinstance(value,dict):
            names.update(('joint',k) for k in value if isinstance(k,str))
            if isinstance(value.get('jointOffsets'),dict):
                names.update(('joint',k) for k in value['jointOffsets'])
            if isinstance(value.get('faceChannels'),dict):
                names.update(('face',k) for k in value['faceChannels'])
    if isinstance(sample.get('requestedFace'),dict):
        names.update(('face',k) for k in sample['requestedFace'] if isinstance(k,str))
    return names


MOTOR_BONES=('Pelvis','Spine','Chest','Neck','Head')+tuple(
    part+side for side in ('L','R') for part in ('UpperArm','Forearm','Hand','Thigh','Shin','Foot'))


def _body_pose(sample):
    rotations=sample.get('localRotations')
    root=sample.get('localPelvis')
    if not isinstance(rotations,dict) or not _vector(root) or len(root)!=3:return None
    pose=[]
    for name in MOTOR_BONES:
        q=rotations.get(name)
        if not _vector(q) or len(q)!=4:return None
        norm=math.hypot(*q)
        if not norm:return None
        pose.extend(float(x)/norm for x in q)
    return pose+list(root)


def _trajectory(example):
    """Pairs of preceding measured state and next actually achieved control."""
    operation=example.get('operationId')
    samples=example.get('samples')
    if not isinstance(samples,list) or len(samples)<2:return []
    if any(not isinstance(s,dict) or s.get('operationId')!=operation or
           not _number(s.get('clock')) for s in samples):return []
    ordered=sorted(samples,key=lambda s:s['clock'])
    if ordered[-1]['clock']<=ordered[0]['clock']:return []
    clocks=[s['clock'] for s in ordered]
    progress=[s.get('progress') for s in ordered]
    if (all(_number(v) and 0<=v<=1 for v in progress) and
        all(b>=a for a,b in zip(progress,progress[1:])) and progress[-1]>progress[0]):
        phases=progress
    else:
        # Actual elapsed time is available even for a held native posture.
        # No frames, phase values, or clock times are synthesized.
        span=clocks[-1]-clocks[0]
        phases=[(t-clocks[0])/span for t in clocks]
    return [dict(operation=operation,phase=float(p),sensors=_sensors(before),
                 controls=_controls(after),requested=_requested_names(after),body=_body_pose(after),
                 posture=before.get('posture'),duration=clocks[-1]-clocks[0])
            for before,after,p in zip(ordered,ordered[1:],phases[1:])
            if after['clock']>before['clock']]


def _scale(values):
    center=sum(values)/len(values);low=min(values);high=max(values)
    width=max(abs(high-center),abs(low-center))
    return dict(center=center,scale=width if width>0 else 1.,min=low,max=high)


def _normalize(v,spec):
    return (v-spec['center'])/spec['scale']


def _channel_specs(rows):
    if not rows:return []
    common=set(rows[0]['controls'])
    for row in rows[1:]:common.intersection_update(row['controls'])
    selected=[]
    requested=set().union(*(r['requested'] for r in rows))
    for kind,name in sorted(common):
        vectors=[r['controls'][(kind,name)] for r in rows]
        size=len(vectors[0])
        if any(len(x)!=size for x in vectors):continue
        moved=any(max(v[i] for v in vectors)!=min(v[i] for v in vectors) for i in range(size))
        # A static incidental expression is context, not evidence that the
        # labeled motion owns that facial channel. Actual changed or explicitly
        # requested controls (including a hold or zero release) are learned.
        if moved or (kind,name) in requested:selected.append((kind,name,size))
    return selected


def _feature_specs(rows,channels,eligible=None):
    """Choose actual prior sensory inputs predictive of motion, not scenery.

    First remove the phase-only prediction on the training observations.
    Then choose non-redundant sensory directions that explain its remaining
    measured control error. Only the training split is consulted; the
    independent held-out operation/frame still decides whether conditioning
    helped. Eight slots are the existing native net's representation, not
    a cap on recorded body/tactile evidence or retained models.
    """
    common=set(rows[0]['sensors'])
    for row in rows[1:]:common.intersection_update(row['sensors'])
    if eligible is not None:common.intersection_update(eligible)
    targets=[_target(row,channels) for row in rows]
    phase=nn.train([[r['phase'],[0.]*nn.SENSORS,y,1.] for r,y in zip(rows,targets)])
    residual=[list(x-y for x,y in zip(target,nn.predict(phase,row['phase'],[0.]*nn.SENSORS)))
              for row,target in zip(rows,targets)]
    columns=[list(v) for v in zip(*residual)]
    candidates=[]
    for key in sorted(common,key=repr):
        xs=[r['sensors'][key] for r in rows]
        if min(xs)==max(xs):continue
        spec=_scale(xs);phi=[math.tanh(_normalize(v,spec)) for v in xs]
        center=sum(phi)/len(phi);phi=[v-center for v in phi]
        candidates.append((dict(path=list(key),**spec),phi))
    def dot(x,y):return math.fsum(a*b for a,b in zip(x,y))
    chosen=[];basis=[]
    for _ in range(nn.SENSORS):
        best=-1;winner=None
        for i,(spec,raw) in enumerate(candidates):
            vector=list(raw)
            for prior in basis:
                k=dot(vector,prior);vector=[x-k*y for x,y in zip(vector,prior)]
            norm=math.sqrt(dot(vector,vector))
            if norm<=1e-10:continue
            vector=[v/norm for v in vector]
            weights=[dot(target,vector) for target in columns]
            score=math.fsum(x*x for x in weights)
            if score>best:best=score;winner=(i,spec,vector,weights)
        if winner is None or best<=1e-12:break
        i,spec,vector,weights=winner;candidates.pop(i)
        chosen.append(spec);basis.append(vector)
        columns=[[x-w*v for x,v in zip(target,vector)] for target,w in zip(columns,weights)]
    return chosen


def _prior_control_paths(channels):
    # Generic physical feedback: every output may observe its *own previous
    # achieved* control or skeleton coordinate. This is not an action label,
    # desired target, or task-specific script.
    paths=set()
    for c in channels:
        if c['kind']=='joint':
            paths.update(('nativeControls',c['name'],i) for i in range(c['size']))
        elif c['kind']=='face':paths.add(('face',c['name']))
        elif c['kind']=='body':
            for bone in MOTOR_BONES:paths.update(('localRotations',bone,i) for i in range(4))
            paths.update(('localPelvis',i) for i in range(3))
    return paths

def _data(rows,channels,features):
    # The shared motor net scales tanh units by .09. Balance sparse native
    # observations against the sensory ridge, then compare on held-out rows.
    return [[r['phase'],_input(r,features),_target(r,channels),1./.09 if features else 1.] for r in rows]


def _select_features(rows,channels):
    full=_feature_specs(rows,channels)
    prior=_feature_specs(rows,channels,_prior_control_paths(channels))
    # Qualify complexity solely inside the training split. Hold out real
    # time samples from each training operation, not the outer operation.
    groups={}
    for r in rows:groups.setdefault(r['operation'],[]).append(r)
    train=[];validation=[]
    for group in groups.values():
        for i,r in enumerate(group):
            (validation if i%5==2 and i<len(group)-1 else train).append(r)
    if not train or not validation:return full,'training residual relevance'
    best=None;seen=set()
    for name,features in (('prior measured controls',prior),('full measured sensory candidates',full)):
        for i in range(1,len(features)+1):
            candidate=features[:i];identity=tuple(tuple(x['path']) for x in candidate)
            if identity in seen:continue
            seen.add(identity)
            try:
                net=nn.train(_data(train,channels,candidate))
                loss=_loss(net,validation,channels,candidate)
            except (ArithmeticError,ValueError,KeyError):continue
            result=(loss,len(candidate),name,candidate)
            if math.isfinite(loss) and (best is None or result[:2]<best[:2]):best=result
    if best:return best[3],best[2]
    return full,'training residual relevance'

def _split(groups,prior_operations):
    # Entire independent attempt held out where possible. When refining,
    # reserve a genuinely new operation rather than prior-fit evidence.
    if len(groups)>1:
        fresh=[i for i,g in enumerate(groups) if g[0]['operation'] not in prior_operations]
        i=fresh[-1] if fresh else len(groups)-1
        return [x for j,group in enumerate(groups) if j!=i for x in group],groups[i],'held-out-operation'
    rows=groups[0];test=[r for i,r in enumerate(rows) if i%5==2 and i<len(rows)-1]
    train=[r for i,r in enumerate(rows) if i%5!=2 or i==len(rows)-1]
    return train,test,'held-out-frames'


def _coverage(rows):
    # Retain the existing motor_net.fit minimum and phase-coverage criterion;
    # this is a requirement for this existing regressor, not a catalog cap.
    phases=sorted(r['phase'] for r in rows)
    return (len(phases)>=14 and phases[0]<=.1 and phases[-1]>=.9
            and max(b-a for a,b in zip(phases,phases[1:]))<=.15)


def _input(row,features):
    values=[_normalize(row['sensors'][tuple(f['path'])],f) if tuple(f['path']) in row['sensors'] else 0. for f in features]
    return values+[0.]*(nn.SENSORS-len(values))


def _target(row,channels):
    result=[]
    for c in channels:
        v=row['controls'][(c['kind'],c['name'])]
        result.extend(_normalize(x,s) for x,s in zip(v,c['scale']))
    return result


def _loss(net,rows,channels,features):
    squares=[]
    for r in rows:
        y=_target(r,channels);out=nn.predict(net,r['phase'],_input(r,features))
        squares.extend((a-b)**2 for a,b in zip(y,out))
    return math.sqrt(sum(squares)/len(squares))


def _fit_track(label,examples,previous=None,body=False):
    """Pure numerical fitting; the caller owns reviewed operation references."""
    if not isinstance(label,str) or not label.strip():raise ValueError("Provide the model's intended skill label")
    label=label.strip()
    provenance=[];groups=[];seen=set()
    for e in examples:
        if not isinstance(e,dict):raise ValueError("Expected stored native motion example")
        op=e.get('operationId')
        if not isinstance(op,str) or not op or op in seen:raise ValueError("Expected distinct stored operation references")
        seen.add(op)
        outcome=e.get('outcome') or {};status=outcome.get('status','unknown')
        if outcome.get('operationId',op)!=op:raise ValueError("Operation receipt identity differs")
        record=dict(operationId=op,status=status,action=e.get('action'),
                    sampleCount=len(e.get('samples') or []),
                    outcomeDigest=hashlib.sha256(json.dumps(outcome,sort_keys=True,allow_nan=False).encode()).hexdigest())
        # Explicit selection by label permits measured motion study, but a
        # measured-only attempt never becomes a verified contact/task effect.
        receipt=outcome.get('receipt') or {}
        if (status not in ('verified','measured') or outcome.get('error') or outcome.get('ok') is False
                or receipt.get('receiptStatus')=='measured-partial' or receipt.get('uncertain')
                or receipt.get('id',op)!=op or receipt.get('ok') is False):
            record['training']='excluded non-success or unverified evidence'
        else:
            rows=_trajectory(e)
            if rows:
                groups.append(rows);record['training']='verified motion' if status=='verified' else 'reviewed measured motion only'
            else:record['training']='insufficient measured trajectory'
        provenance.append(record)
    reply=dict(label=label,operationIds=[r['operationId'] for r in provenance],provenance=provenance)
    if body:
        # Full skeletal observation, not direct-offset commands, is required.
        # Lift each quaternion continuously within its operation and align
        # episode starts against the first observed episode, never against a
        # fabricated neutral pose.
        anchor=None
        complete=[]
        for group in groups:
            rows=[r for r in group if r['body'] is not None]
            previous_pose=anchor
            for r in rows:
                y=list(r['body'])
                if previous_pose is not None:
                    for i in range(0,nn.BONES*4,4):
                        if sum(a*b for a,b in zip(y[i:i+4],previous_pose[i:i+4]))<0:
                            y[i:i+4]=[-x for x in y[i:i+4]]
                if anchor is None:anchor=list(y)
                previous_pose=y
                r['controls']={('body','motorPose'):tuple(y)}
                r['requested']={('body','motorPose')}
            if rows:complete.append(rows)
        covered={r['operation'] for group in complete for r in group}
        for receipt in provenance:
            if receipt['training'] in ('verified motion','reviewed measured motion only') and receipt['operationId'] not in covered:
                receipt['training']='insufficient complete skeletal evidence'
        groups=complete
    all_rows=[r for group in groups for r in group]
    if not groups or not _coverage(all_rows):
        return dict(reply,status='insufficient measured coverage',sampleCount=len(all_rows))
    old=(previous or {}).get('nativeMotion') or {}
    prior_operations={r['operationId'] for r in old.get('directProvenance',old.get('provenance',[])) if r.get('training') in ('verified motion','reviewed measured motion only')}
    train_rows,test_rows,validation=_split(groups,prior_operations)
    if not train_rows or not test_rows:return dict(reply,status='insufficient held-out evidence',sampleCount=len(all_rows))
    # A held-out sample cannot introduce new outputs or supply a missing
    # feature as if it were a measured zero.
    channel_keys=_channel_specs(train_rows)
    test_rows=[r for r in test_rows if all(len(r['controls'].get((k,n),()))==size for k,n,size in channel_keys)]
    if not test_rows:return dict(reply,status='insufficient held-out channels',sampleCount=len(all_rows))
    if not channel_keys:return dict(reply,status='no observed skeletal pose' if body else 'no observed direct joint or facial controls',sampleCount=len(all_rows))
    channels=[dict(kind=kind,name=name,size=size,
                    scale=[_scale([r['controls'][(kind,name)][i] for r in train_rows]) for i in range(size)])
              for kind,name,size in channel_keys]
    features,feature_selection=_select_features(train_rows,channels)
    if any(tuple(f['path']) not in row['sensors'] for row in test_rows for f in features):
        features=[];feature_selection='required sensory readings unavailable in validation'
    tuples=_data(train_rows,channels,features)
    prior=None
    held_operations={r['operation'] for r in test_rows}
    if not (held_operations & prior_operations) and old.get('channels')==channels and old.get('features')==features:
        prior=(previous.get('nets') or {}).get('direct')
    try:
        candidate=nn.train(tuples,prior)
        error=_loss(candidate,test_rows,channels,features)
        phase_only=nn.train(_data(train_rows,channels,[]))
        phase_error=_loss(phase_only,test_rows,channels,[])
        baseline=math.sqrt(sum(y*y for r in test_rows for y in _target(r,channels))/
                           (len(test_rows)*sum(c['size'] for c in channels)))
    except (ArithmeticError,ValueError,TypeError,IndexError,KeyError):
        return dict(reply,status='native regressor could not fit measured trajectory',sampleCount=len(all_rows))
    metric=dict(kind=validation,featureSelection='training-only residual and complexity selection: '+feature_selection,heldOutRows=len(test_rows),heldOutOperations=sorted(held_operations),
                priorWeightsUsed=bool(prior),normalizedRMSE=error,
                phaseOnlyRMSE=phase_error,meanBaselineRMSE=baseline,
                sensoryImprovement=bool(features and error<phase_error))
    if features and math.isfinite(phase_error) and (not math.isfinite(error) or phase_error<error):
        # Keep the actually better learned model; never claim sensory
        # adaptation if the held-out measurements do not support it.
        candidate=phase_only;features=[];metric['selected']='phase-only';metric['normalizedRMSE']=phase_error
    else:metric['selected']='sensory-conditioned' if features else 'phase-only'
    # The model must at least improve on a constant mean on measured held-out
    # outputs; a numeric tie is legitimate for a held static pose.
    if not math.isfinite(metric['normalizedRMSE']) or metric['normalizedRMSE']>baseline+1e-8:
        return dict(reply,status='held for measured validation',sampleCount=len(all_rows),validation=metric)
    # Categorical posture is a domain descriptor; do not demand exact equality
    # of continuous joint/position measurements packaged as an object.
    if body:
        # Report actual geodesic rotation errors, and root-position error in
        # local renderer units, in addition to dimensionless regression loss.
        angles=[];roots=[]
        for r in test_rows:
            raw=nn.predict(candidate,r['phase'],_input(r,features))
            scale=channels[0]['scale']
            pred=[v*t['scale']+t['center'] for v,t in zip(raw,scale)]
            a=nn.rotation_error(pred,r['controls'][('body','motorPose')])
            angles.append(a);roots.append(math.dist(pred[-3:],r['controls'][('body','motorPose')][-3:]))
        if not all(math.isfinite(x) for x in angles+roots):
            return dict(reply,status='invalid held-out skeletal rotation',sampleCount=len(all_rows))
        metric.update(meanWorstJointRadians=sum(angles)/len(angles),maxWorstJointRadians=max(angles),
                      meanPelvisError=sum(roots)/len(roots),maxPelvisError=max(roots),
                      bones=list(MOTOR_BONES),poseSize=nn.POSE)
    # The outer test describes generalization of the pre-refit model.
    # The installed domain must also include the subsequently reviewed rows.
    def poses(rows):
        return sorted({r['posture'] for r in rows if isinstance(r['posture'],str)})
    metric.update(trainingPostures=poses(train_rows),heldOutPostures=poses(test_rows))
    postures=poses(train_rows+test_rows)
    meta=dict(label=label,channels=channels,features=features,validation=metric,
              postures=postures,trainingOperations=len(groups),sampleCount=len(all_rows),
              effectEvidence='verified only for referenced verified receipts; measured trajectories are not contact proof',
              provenance=provenance)
    # Qualify before refitting, then include the newly reviewed operation.
    # Previously this operation was always held out of the installed weights.
    installed=train_rows+test_rows
    candidate=nn.train(_data(installed,channels,features),
                       prior if features else None)
    metric.update(refitRows=len(installed),scope='validation of pre-refit candidate')
    if features:
        meta['phaseFallback']=nn.train([[r['phase'],[0.]*nn.SENSORS,_target(r,channels),1.] for r in installed])
    durations=[group[0]['duration'] for group in groups]
    meta.update(durationSeconds=median(durations),durationRange=[min(durations),max(durations)])
    model=dict(version=(previous or {}).get('version',0)+1,runs=(previous or {}).get('runs',0),
               nets={'direct':candidate},nativeMotion=meta,durationSeconds=median(durations),
               durationRange=[min(durations),max(durations)])
    return dict(reply,status='trained',model=model,validation=metric,sampleCount=len(all_rows))


def fit(label,examples,previous=None):
    direct=_fit_track(label,examples,previous)
    body_prior=None
    if previous and previous.get('nativeMotion',{}).get('body') and previous.get('nets',{}).get('bodyPose'):
        body_prior=dict(version=previous['version'],runs=previous.get('runs',0),
                        nativeMotion=previous['nativeMotion']['body'],
                        nets={'direct':previous['nets']['bodyPose']})
    body=_fit_track(label,examples,body_prior,body=True)
    if 'model' not in direct and 'model' not in body:
        return dict(direct,bodyStatus=body['status'])
    primary=direct if 'model' in direct else body
    result=dict(primary)
    model=deepcopy(primary['model'])
    if 'model' not in direct:
        model['nativeMotion'].pop('phaseFallback',None)
        model['nets']={};model['nativeMotion']['channels']=[];model['nativeMotion']['features']=[]
        model['nativeMotion']['validation']=None
    if 'model' in body:
        model['nets']['bodyPose']=body['model']['nets']['direct']
        model['nativeMotion']['body']=body['model']['nativeMotion']
    # An independent track that lacks new qualified measurements must not
    # erase earlier learned weights or falsely attribute them to new evidence.
    if previous:
        for key in ('direct','bodyPose'):
            if key not in model['nets'] and key in previous.get('nets',{}):
                model['nets'][key]=deepcopy(previous['nets'][key])
                if key=='bodyPose':model['nativeMotion']['body']=deepcopy(previous['nativeMotion']['body'])
                else:
                    for field in ('channels','features','validation','postures','trainingOperations','effectEvidence','phaseFallback'):
                        model['nativeMotion'][field]=deepcopy(previous['nativeMotion'].get(field))
                    model['nativeMotion']['directProvenance']=deepcopy(previous['nativeMotion'].get('directProvenance',previous['nativeMotion']['provenance']))
        for field in ('motionRig','practice','practiceModel','trials'):
            if field in previous:model[field]=deepcopy(previous[field])
        model['version']=previous['version']+1;model['runs']=previous.get('runs',0)
        model['previousVersions']=deepcopy(previous.get('previousVersions',[]))+[
            {k:deepcopy(v) for k,v in previous.items() if k!='previousVersions'}]
    if 'model' in direct:
        model['nativeMotion']['directProvenance']=direct['model']['nativeMotion']['provenance']
    model['nativeMotion']['coverage']={'direct':direct['status'],'bodyPose':body['status']}
    result.update(model=model,validation=model['nativeMotion']['validation'],
                  bodyValidation=model['nativeMotion'].get('body',{}).get('validation'),
                  bodyStatus=body['status'],directStatus=direct['status'])
    return result


def train(world,label,operationIds):
    """Refine only at explicit model/owner selection of real stored references."""
    from native_motion_evidence import examples
    if not isinstance(label,str) or not label.strip():raise ValueError("Provide the model's intended skill label")
    label=label.strip()
    if not isinstance(operationIds,(list,tuple)) or not operationIds or any(not isinstance(x,str) or not x for x in operationIds):
        raise ValueError("Select completed native operation references")
    refs=list(dict.fromkeys(operationIds));name='articulation '+label
    with world.lock:
        previous=deepcopy(world.s.get('motorSkills',{}).get(name))
        state=world.s
        rig=state.get('motionRig')
        if previous and not previous.get('nativeMotion'):
            raise ValueError("Existing unrelated skill uses this name")
        if previous and previous.get('motionRig') and previous['motionRig']!=rig:
            raise ValueError("The stored motion requires a different enrolled rig")
        # Cumulative explicit reviews. No automatic labeling of other episodes.
        old_meta=(previous or {}).get('nativeMotion') or {}
        old=old_meta.get('provenance',[])
        prior_refs=[r['operationId'] for r in old]
        refs=list(dict.fromkeys(prior_refs+refs))
        rows=examples(world,refs)
    if {r.get('operationId') for r in rows}!=set(refs):raise ValueError("Stored operation reference missing")
    for row in rows:
        if any(s.get('motionRig') and s['motionRig']!=rig for s in [row.get('outcome',{}),*row.get('samples',[])]):
            raise ValueError("Selected observations require a different enrolled rig")
    if previous:
        old_ids={(r['operationId'],r['sampleCount'],r['outcomeDigest']) for r in old}
        current={(r['operationId'],len(r.get('samples') or []),
                  hashlib.sha256(json.dumps(r.get('outcome') or {},sort_keys=True,allow_nan=False).encode()).hexdigest()) for r in rows}
        if old_ids==current:
            return dict(status='already trained' if previous.get('nets') else 'retained partial evidence',
                        label=label,name=name,version=previous['version'],operationIds=refs,
                        durationSeconds=previous.get('durationSeconds'),durationRange=previous.get('durationRange'),
                        validation=old_meta.get('validation'),bodyValidation=old_meta.get('body',{}).get('validation'),
                        coverage=old_meta.get('coverage'))
    result=fit(label,rows,previous)
    model=result.pop('model',None)
    if previous and previous.get('nets') and not any(
            r['operationId'] not in prior_refs and r['training'] in ('verified motion','reviewed measured motion only')
            for r in result['provenance']):
        return dict(result,status='prior model preserved; no new eligible measured trajectory')
    if model is None and not (previous or {}).get('nets'):
        # Even a short or unsuccessful attempt can be named and recalled for
        # later review. With no fitted controls it is never offered for use.
        model=dict(version=(previous or {}).get('version',0)+1,runs=0,nets={},
                   nativeMotion=dict(label=label,status='partial',channels=[],features=[],
                                     provenance=result['provenance'],coverage=result['status']))
        result['provisional']=True
    if model is not None:
        with world.lock,world.db:
            if world.s is not state or world.s.get('motorSkills',{}).get(name)!=previous:
                return dict(result,status='skill changed during fitting; not replaced')
            book=world.s.setdefault('motorSkills',{})
            if hasattr(book,'catalog'):
                # Immutable SQLite parents retain complete history. Avoid
                # embedding unbounded copies inside every new live revision.
                model.pop('previousVersions',None)
            if rig:model['motionRig']=rig
            book[name]=model
            world.persist()
        result.update(name=name,version=model['version'],durationSeconds=model.get('durationSeconds'),
                      durationRange=model.get('durationRange'))
    return result


def infer(skill,phase,observation):
    """Candidate local controls from real current observations; no dispatch."""
    meta=skill.get('nativeMotion') or {}
    nets=skill.get('nets') or {}
    net=nets.get('direct')
    if not meta or not (net or nets.get('bodyPose')):return dict(status='no fitted native motion model')
    if not _number(phase) or not 0<=phase<=1 or not isinstance(observation,dict):
        return dict(status='provide actual observation and phase in native domain')
    current=_sensors(observation);features=meta.get('features',[])
    missing=[];outside=[]
    for f in features:
        path=tuple(f['path']);value=current.get(path)
        if value is None:missing.append(f['path'])
        elif value<f['min'] or value>f['max']:outside.append(f['path'])
    posture=observation.get('posture')
    posture_known=not meta.get('postures') or (isinstance(posture,str) and posture in meta['postures'])
    try:
        fallback=meta.get('phaseFallback') if missing or outside or not posture_known else None
        pred=nn.predict(fallback or net,phase,_input({'sensors':current},[] if fallback else features)) if net else []
        offsets={};face={};index=0
        for c in meta['channels']:
            values=[p*s['scale']+s['center'] for p,s in zip(pred[index:index+c['size']],c['scale'])]
            if len(values)!=c['size'] or not all(_number(x) for x in values):return dict(status='model output invalid')
            index+=c['size']
            if c['kind']=='joint':offsets[c['name']]=values
            else:face[c['name']]=values[0]
    except (ValueError,TypeError,IndexError,KeyError,ArithmeticError):
        return dict(status='model output invalid')
    domain=dict(measuredFeatures=[f['path'] for f in features],missingFeatures=missing,
                outsideObservedRange=outside,postureObserved=posture_known,
                trainingOperations=meta.get('trainingOperations'),
                supported=not missing and not outside and posture_known,
                sensoryConditioned=bool(features and not fallback),phaseOnly=not features or bool(fallback),
                validatedSensoryImprovement=bool((meta.get('validation') or {}).get('sensoryImprovement') and features),
                scope='observed input range; no claim for unseen contexts' if features else 'phase-conditioned fitted motion; sensory generalization not established',
                effectEvidence=meta.get('effectEvidence'),
                validation=meta.get('validation'))
    status='measured domain' if domain['supported'] else 'candidate; sensory domain unverified'
    result=dict(status=status,domain=domain,jointOffsets=offsets,faceChannels=face)
    body=nets.get('bodyPose');body_meta=meta.get('body')
    if body and body_meta:
        fs=body_meta['features']
        missing_body=[f['path'] for f in fs if tuple(f['path']) not in current]
        outside_body=[f['path'] for f in fs if tuple(f['path']) in current and not f['min']<=current[tuple(f['path'])]<=f['max']]
        posture_body=not body_meta['postures'] or (isinstance(posture,str) and posture in body_meta['postures'])
        try:
            fallback=body_meta.get('phaseFallback') if missing_body or outside_body or not posture_body else None
            pred=nn.predict(fallback or body,phase,_input({'sensors':current},[] if fallback else fs))
            scales=body_meta['channels'][0]['scale']
            pose=[v*t['scale']+t['center'] for v,t in zip(pred,scales)]
            if len(pose)!=nn.POSE or not all(_number(v) for v in pose):raise ValueError('invalid pose')
            for i in range(0,nn.BONES*4,4):
                norm=math.hypot(*pose[i:i+4])
                if not norm:raise ValueError('zero quaternion')
                pose[i:i+4]=[v/norm for v in pose[i:i+4]]
            result['bodyPose']=pose
            result['bodyDomain']=dict(supported=not missing_body and not outside_body and posture_body,
                missingFeatures=missing_body,outsideObservedRange=outside_body,postureObserved=posture_body,
                measuredFeatures=[f['path'] for f in fs],bodyBones=list(MOTOR_BONES),
                sensoryConditioned=bool(fs and not fallback),phaseOnly=not fs or bool(fallback),
                trainingOperations=body_meta['trainingOperations'],validation=body_meta['validation'],
                effectEvidence=body_meta['effectEvidence'],
                scope='fitted local skeleton; physical contact/support and task-effect inference not established')
            if not net:
                result['domain']=result['bodyDomain']
                result['status']='measured domain' if result['bodyDomain']['supported'] else 'candidate; sensory domain unverified'
        except (ValueError,TypeError,IndexError,KeyError,ArithmeticError):
            result['bodyDomain']=dict(supported=False,status='invalid body model output')
            if not net:result['status']='model output invalid'
    return result
