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
                'face','support','tactile','environment','objects','phoneHeld'):
        if key in sample:_flatten(sample[key],(key,),measured)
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
    return names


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
                 controls=_controls(after),requested=_requested_names(after),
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
        expressive=kind=='face' and any(v[0]!=0 for v in vectors)
        if moved or expressive or (kind,name) in requested:selected.append((kind,name,size))
    return selected


def _feature_specs(rows):
    """Choose informative measured inputs up to the existing net's 8 slots."""
    common=set(rows[0]['sensors'])
    for row in rows[1:]:common.intersection_update(row['sensors'])
    by_operation={}
    for i,row in enumerate(rows):by_operation.setdefault(row['operation'],[]).append(i)
    candidates=[]
    for key in common:
        xs=[r['sensors'][key] for r in rows]
        if min(xs)==max(xs):continue
        spec=_scale(xs)
        normalized=[_normalize(v,spec) for v in xs]
        variance=sum(v*v for v in normalized)/len(xs)
        # More evidence of differing initial conditions is useful, but
        # single-trajectory variation is explicitly not generalization.
        means=[sum(normalized[i] for i in group)/len(group) for group in by_operation.values()]
        diversity=max(means)-min(means)
        candidates.append((diversity,variance,repr(key),dict(path=list(key),**spec)))
    candidates.sort(key=lambda x:(-x[0],-x[1],x[2]))
    return [x[3] for x in candidates[:nn.SENSORS]]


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


def fit(label,examples,previous=None):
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
        if status not in ('verified','measured') or outcome.get('error') or outcome.get('ok') is False:
            record['training']='excluded non-success or unverified evidence'
        else:
            rows=_trajectory(e)
            if rows:
                groups.append(rows);record['training']='verified motion' if status=='verified' else 'reviewed measured motion only'
            else:record['training']='insufficient measured trajectory'
        provenance.append(record)
    reply=dict(label=label,operationIds=[r['operationId'] for r in provenance],provenance=provenance)
    all_rows=[r for group in groups for r in group]
    if not groups or not _coverage(all_rows):
        return dict(reply,status='insufficient measured coverage',sampleCount=len(all_rows))
    old=(previous or {}).get('nativeMotion') or {}
    prior_operations={r['operationId'] for r in old.get('provenance',[]) if r.get('training') in ('verified motion','reviewed measured motion only')}
    train_rows,test_rows,validation=_split(groups,prior_operations)
    if not train_rows or not test_rows:return dict(reply,status='insufficient held-out evidence',sampleCount=len(all_rows))
    channel_keys=_channel_specs(all_rows)
    if not channel_keys:return dict(reply,status='no observed direct joint or facial controls',sampleCount=len(all_rows))
    channels=[dict(kind=kind,name=name,size=size,
                    scale=[_scale([r['controls'][(kind,name)][i] for r in train_rows]) for i in range(size)])
              for kind,name,size in channel_keys]
    features=_feature_specs(train_rows)
    tuples=[[r['phase'],_input(r,features),_target(r,channels),1.] for r in train_rows]
    prior=None
    held_operations={r['operation'] for r in test_rows}
    if not (held_operations & prior_operations) and old.get('channels')==channels and old.get('features')==features:
        prior=(previous.get('nets') or {}).get('direct')
    try:
        candidate=nn.train(tuples,prior)
        error=_loss(candidate,test_rows,channels,features)
        phase_only=nn.train([[p,[0.]*nn.SENSORS,y,w] for p,_,y,w in tuples])
        phase_error=_loss(phase_only,test_rows,channels,[])
        baseline=math.sqrt(sum(y*y for r in test_rows for y in _target(r,channels))/
                           (len(test_rows)*sum(c['size'] for c in channels)))
    except (ArithmeticError,ValueError,TypeError,IndexError,KeyError):
        return dict(reply,status='native regressor could not fit measured trajectory',sampleCount=len(all_rows))
    metric=dict(kind=validation,heldOutRows=len(test_rows),heldOutOperations=sorted(held_operations),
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
    postures=sorted({r['posture'] for r in train_rows if isinstance(r['posture'],str)})
    meta=dict(label=label,channels=channels,features=features,validation=metric,
              postures=postures,trainingOperations=len(groups),sampleCount=len(all_rows),
              effectEvidence='verified only for referenced verified receipts; measured trajectories are not contact proof',
              provenance=provenance)
    durations=[group[0]['duration'] for group in groups]
    model=dict(version=(previous or {}).get('version',0)+1,runs=(previous or {}).get('runs',0),
               nets={'direct':candidate},nativeMotion=meta,durationSeconds=median(durations),
               durationRange=[min(durations),max(durations)])
    if previous:
        # Preserve previous fitted model weights and provenance, without
        # replay frames or a size-based eviction rule.
        model['previousVersions']=deepcopy(previous.get('previousVersions',[]))+[
            {k:deepcopy(v) for k,v in previous.items() if k!='previousVersions'}]
    return dict(reply,status='trained',model=model,validation=metric,sampleCount=len(all_rows))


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
        if previous and not previous.get('nativeMotion'):
            raise ValueError("Existing unrelated skill uses this name")
        rows=examples(world,refs)
    if {r.get('operationId') for r in rows}!=set(refs):raise ValueError("Stored operation reference missing")
    if previous:
        old={(r['operationId'],r['sampleCount'],r['outcomeDigest']) for r in previous['nativeMotion']['provenance']}
        current={(r['operationId'],len(r.get('samples') or []),
                  hashlib.sha256(json.dumps(r.get('outcome') or {},sort_keys=True,allow_nan=False).encode()).hexdigest()) for r in rows}
        if old==current:
            return dict(status='already trained',label=label,name=name,version=previous['version'],
                        operationIds=refs,durationSeconds=previous['durationSeconds'],
                        durationRange=previous['durationRange'],validation=previous['nativeMotion']['validation'])
    result=fit(label,rows,previous)
    model=result.pop('model',None)
    if model is not None:
        with world.lock,world.db:
            if world.s is not state or world.s.get('motorSkills',{}).get(name)!=previous:
                return dict(result,status='skill changed during fitting; not replaced')
            world.s.setdefault('motorSkills',{})[name]=model
            world.persist()
        result.update(name=name,version=model['version'],durationSeconds=model['durationSeconds'],
                      durationRange=model['durationRange'])
    return result


def infer(skill,phase,observation):
    """Candidate local controls from real current observations; no dispatch."""
    meta=skill.get('nativeMotion') or {}
    net=(skill.get('nets') or {}).get('direct')
    if not net or not meta:return dict(status='no fitted native motion model')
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
        pred=nn.predict(net,phase,_input({'sensors':current},features))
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
                sensoryConditioned=bool(features),phaseOnly=not bool(features),
                validatedSensoryImprovement=bool((meta.get('validation') or {}).get('sensoryImprovement') and features),
                scope='observed input range; no claim for unseen contexts' if features else 'phase-conditioned fitted motion; sensory generalization not established',
                effectEvidence=meta.get('effectEvidence'),
                validation=meta.get('validation'))
    status='measured domain' if domain['supported'] else 'candidate; sensory domain unverified'
    return dict(status=status,domain=domain,jointOffsets=offsets,faceChannels=face)
