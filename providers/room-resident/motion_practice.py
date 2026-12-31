"""Response learning for voluntary native actions. No action dispatch.

Keep the kinematic prior independent. Fit next measured contact/constraint
signals and tracking residuals using only the *preceding* observation and
current command. No root translation, force estimate or success label is
inferred from visual proximity.
"""
from copy import deepcopy
import math
import motor_net as nn


def multiply(q,r):
    x,y,z,w=q
    a,b,c,d=r
    v=[w*a+d*x+y*c-z*b,w*b+d*y+z*a-x*c,w*c+d*z+x*b-y*a,w*d-x*a-y*b-z*c]
    n=math.hypot(*v)
    return [x/n for x in v]


def difference(actual,target):
    """Shortest rotation in the bone's local tangent space, radians."""
    q=multiply([-x for x in actual[:3]]+[actual[3]],target)
    if q[3]<0:q=[-x for x in q]
    n=math.hypot(*q[:3])
    scale=2*math.atan2(n,q[3])/n if n else 0.
    return [x*scale for x in q[:3]]


def rotate(q,delta):
    a=math.hypot(*delta)
    k=math.sin(.5*a)/a if a else 0.
    return multiply(q,[x*k for x in delta]+[math.cos(.5*a)])


def signals(observation):
    """Stable feature identities. A list index is not a material/contact ID."""
    s={}
    def put(key,v):
        if type(v) in (int,float) and math.isfinite(v):s[key]=v
    for k in ('floorClearance','supportClearance'):
        put(k,(observation.get('support') or {}).get(k))
    for k,v in (observation.get('nativeFlex') or {}).items():put('flex/'+k,v)
    tactile=observation.get('tactile') or {}
    textile=observation.get('textileContact') or {}
    for side in ('left','right'):
        palm=(observation.get('positions') or {}).get('Hand'+side[0].upper())
        if palm:
            # Distances transfer across translations and yaw.
            for name,position in (observation.get('objects') or {}).items():
                if len(position)>=3:put('distanceM/'+side+'/'+name,math.dist(palm,position[:3]))
        if tactile.get('status')=='measured':
            row=(tactile.get('hands') or {}).get(side) or {}
            if row.get('measured'):
                put('proxyCount/'+side,row.get('overlapCount'))
                put('clearanceM/'+side,(row.get('closest') or {}).get('clearanceM'))
        current=observation.get('padFeedback')
        t=((current['readings'] if current else textile.get('touches')) or {}).get(side) or {}
        if type(t.get('held')) is bool:s['held/'+side]=int(t['held'])
        put('padGapM/'+side,t.get('gap'))
        put('slipM/'+side,t.get('slipM'))
        if type(t.get('lost')) is bool:s['lost/'+side]=int(t['lost'])
    for name,row in (textile.get('surfaces') or {}).items():
        if row.get('accepted') is False:continue
        for key in ('kineticFriction','staticFriction','massKg','kineticJ'):
            put(key+'/'+name,row.get(key))
    for name,row in (textile.get('panels') or {}).items():put('tension/'+name,row.get('tension'))
    # The physical interaction controller owns opposition and obstruction.
    # Do not reconstruct a grasp from the hand-to-object distance.
    rigid=observation.get('rigidContact') or {}
    if (rigid.get('clock') is not None and rigid['clock']==observation.get('clock')
            and rigid.get('status') in ('measured-grasp','measured-touch','lost-contact',
                                        'contact-missed','obstructed')):
        put('objectDisplacementM',rigid.get('displacementM'))
        for row in rigid.get('hands',[]):
            side=row.get('hand')
            if side not in ('left','right'):continue
            put('rigidGapM/'+side,row.get('gapM'))
            if type(row.get('opposed')) is bool and row.get('gapM') is not None:
                s['opposed/'+side]=int(row['opposed'])
            if row.get('obstruction'):s['blocked/'+side]=1
    quilt=observation.get('beddingContact') or {}
    if quilt.get('accepted') and quilt.get('grip'):put('slipM/bedding',quilt.get('handSlipM'))
    return s


def _inputs(prior,targets,face,body):
    x=signals(prior)
    for k,row in targets.items():
        for i,v in enumerate(row):x[f'command/{k}/{i}']=v
    for k,v in face.items():x['expression/'+k]=v
    if body:
        for i in range(0,nn.BONES*4,4):
            for j,v in enumerate(difference([0.,0.,0.,1.],body[i:i+4])):
                x[f'pose/{i//4}/{j}']=v
    return x


def transition(plan,prior,record,bones):
    errors={}
    for k in plan['joints']:
        if k not in record['requested'] or k not in record['applied']:continue
        for i,(v,w) in enumerate(zip(record['requested'][k],record['applied'][k])):
            errors[f'joint/{k}/{i}']=v-w
    for k in plan['face']:
        if k in record['requestedFace'] and k in record['face']:
            errors['face/'+k]=record['requestedFace'][k]-record['face'][k]
    q=record.get('bodyPoseRequested')
    r=record.get('bodyPoseActual')
    if q and r:
        for j,k in enumerate(bones):
            if k not in plan.get('bodyChannels',bones):continue
            i=4*j
            for axis,x in enumerate(difference(r[i:i+4],q[i:i+4])):
                errors[f'rotation/{k}/{axis}']=x
    effects={k:v for k,v in signals(record).items() if k.startswith(('clearanceM/','proxyCount/','lost/','held/','slipM/','padGapM/'))}
    effects['constraint']=int(bool(record.get('constraints') or record.get('bodyPoseConstraints')))
    return dict(inputs=_inputs(prior,record['requested'],record['requestedFace'],q),
                errors=errors,effects=effects,posture=prior.get('posture'),priorClock=prior.get('clock'),
                version=plan['version'],skill=plan['skill'])


def _features(inputs,features):
    values=[]
    for key,low,high in features:
        v=inputs.get(key)
        if v is None or not low-1e-8<=v<=high+1e-8:return None
        values.append(2*(v-low)/(high-low)-1)
    return values+[0.]*(nn.SENSORS-len(values))


def _predict(head,p,inputs):
    if not head:return {}
    values=_features(inputs,head['features'])
    if values is None:return {}
    predicted=nn.predict(head['net'],p,values)
    return {k:min(hi,max(lo,x)) for (k,lo,hi),x in zip(head['outputs'],predicted)}


def _fit(rows,previous):
    """Select phase or prior-sense fit on withheld transitions. Rank and
    normalize on training data only. Unseen inputs outside range abstain."""
    train=[row for i,row in enumerate(rows) if i%4!=2]
    test=[row for i,row in enumerate(rows) if i%4==2]
    if len(train)<4 or not test:return None
    keys=sorted(set.intersection(*(set(y) for p,x,y in train)))
    if not keys:return None
    if not previous and not any(abs(y[k])>1e-9 for p,x,y in train for k in keys):
        return None
    outputs=[]
    for k in keys:
        values=[y[k] for p,x,y in train]
        outputs.append([k,min(values),max(values)])
    def normal(values):
        mean=sum(values)/len(values)
        m=math.hypot(*(v-mean for v in values))
        return [(v-mean)/m for v in values] if m>1e-9 else []
    columns=[normal([y[k] for p,x,y in train]) for k in keys]
    candidates=[]
    for k in sorted(set.intersection(*(set(x) for p,x,y in train))):
        values=[x[k] for p,x,y in train]
        col=normal(values)
        if not col:continue
        impact=sum(sum(a*b for a,b in zip(col,other))**2 for other in columns if other)
        if impact>1e-8:candidates.append((-impact,[k,min(values),max(values)]))
    ranked=[spec for _,spec in sorted(candidates)[:nn.SENSORS]]
    scale={k:max(abs(lo),abs(hi),1e-6) for k,lo,hi in outputs}
    def score(model):
        errors=[]
        for p,x,y in test:
            pred=_predict(model,p,x)
            errors.extend(((v-pred.get(k,0.))/scale[k])**2 for k,v in y.items() if k in scale)
        return math.sqrt(sum(errors)/len(errors)) if errors else None
    base=score(None)
    if base is None:return None
    candidates=[]
    for size in dict.fromkeys([0,min(1,len(ranked)),len(ranked)]):
        selected=ranked[:size]
        # Sparse native episodes need wider receptive fields than full video.
        # Zero prior selects the basis without prescribing a response.
        width=min(12,max(3,len(train)//4))
        prior=dict(width=width,size=len(keys),weights=nn.encode([[0.]*len(keys)]*(width+nn.SENSORS)))
        if previous and previous['features']==selected and [v[0] for v in previous['outputs']]==keys:
            prior=previous['net']
        data=[[p,_features(x,selected),[y[k] for k in keys],12.] for p,x,y in train]
        model=dict(outputs=outputs,features=selected,net=nn.train(data,prior))
        candidates.append((score(model),size,model))
    loss,_,winner=min(candidates,key=lambda x:x[:2])
    old=score(previous)
    if loss>min(base,old)+1e-9:return None
    winner['validation']=dict(kind='held-out transitions within operation',testRows=len(test),
        normalizedRMSE=loss,phaseOnlyRMSE=candidates[0][0],zeroRMSE=base,previousRMSE=old)
    return winner


def adjust(skill,observation,p,targets,face,body,bones):
    """Propose bounded internal commands only. The native solver decides contact."""
    heads=skill.get('practiceModel',{}).get(observation.get('posture'),{})
    if not heads:return {}
    inputs=_inputs(observation,targets,face,body)
    errors=_predict(heads.get('errors'),p,inputs)
    for k,row in targets.items():
        for i in range(len(row)):row[i]+=max(-3.,min(3.,errors.get(f'joint/{k}/{i}',0.)))
    for k in face:face[k]+=max(-.04,min(.04,errors.get('face/'+k,0.)))
    if body and errors:
        for j,k in enumerate(bones):
            delta=[errors.get(f'rotation/{k}/{axis}',0.) for axis in range(3)]
            factor=min(1.,math.radians(3)/max(1e-8,math.hypot(*delta)))
            i=j*4
            body[i:i+4]=rotate(body[i:i+4],[v*factor for v in delta])
    actual_inputs=_inputs(observation,targets,face,body)
    prediction=_predict(heads.get('effects'),p,actual_inputs)
    for key,head in heads.items():
        if key.startswith('touch/') and key[6:] in actual_inputs:
            prediction.update(_predict(head,p,actual_inputs))
    return dict(predictedResponse=prediction,
                corrected=bool(errors),meaning='Estimated response only. The renderer measures actual motion and contact.')


def refine(skill,plan,samples,outcome):
    """One terminal update. No recursive practice, goal change or dispatch."""
    op=outcome['operationId']
    rows=[]
    for sample in samples:
        data=sample.get('practiceTransition')
        if (not data or sample.get('operationId')!=op or data.get('skill')!=plan['skill']
            or data.get('version')!=plan['version'] or sample.get('status')!='measured'
            or sample['clock']<=data['priorClock'] or data['posture']!=sample.get('posture')):continue
        rows.append((sample['progress'],data))
    if not rows or not rows[0][1]['posture']:return None
    posture=rows[0][1]['posture']
    if any(d['posture']!=posture for p,d in rows):return None
    model=deepcopy(skill)
    heads=model.setdefault('practiceModel',{}).setdefault(posture,{})
    # Partial, constrained and failed attempts teach response prediction only.
    constrained=any(d['effects']['constraint'] for p,d in rows)
    lost=any(v for p,d in rows for k,v in d['effects'].items() if k.startswith('lost/'))
    complete=(outcome['status'] in ('verified','measured') and outcome.get('ok') is True
              and outcome['receipt'].get('receiptStatus')=='renderer-measured'
              and outcome['receipt'].get('articulation',{}).get('requestedControlsReached') is True
              and not constrained and not lost and rows[-1][0]==1.)
    summary=dict(operationId=op,modelVersion=plan['version'],posture=posture,transitions=len(rows),
                 status=outcome['status'],tracking={},tactile={},contact='no task success inferred',
                 inverseEligible=complete,updated=[])
    for group in ('effects','errors'):
        values=[(p,d['inputs'],d[group]) for p,d in rows]
        stats={}
        for p,x,y in values:
            prediction=_predict(heads.get(group),p,x)
            for k,v in y.items():
                unit=k.split('/')[0]
                ref=stats.setdefault(unit,[0,0.,0.])
                ref[0]+=1;ref[1]+=v*v;ref[2]+=(v-prediction.get(k,0.))**2
        summary['tracking' if group=='errors' else 'tactile']={
            unit:dict(count=n,rms=math.sqrt(error/n),priorPredictionRMSE=math.sqrt(loss/n))
            for unit,(n,error,loss) in stats.items()}
        if group=='errors' and not complete:continue
        if group=='effects':
            # Touch can begin or end halfway through a movement. Learn each
            # intermittent channel from consecutive measurements. Never label
            # a missing or rejected solve as zero slip or a negative grip.
            keys={key for _,_,y in values for key in y if key.startswith(
                ('held/', 'lost/', 'slipM/', 'padGapM/'))}
            for key in sorted(keys):
                name='touch/'+key
                supported=[(p,x,{key:y[key]}) for p,x,y in values if key in y and key in x]
                contact=_fit(supported,heads.get(name))
                if contact and any(contact[k]!=heads.get(name,{}).get(k)
                                   for k in ('net','features','outputs')):
                    contact.update(operationId=op,transitions=len(supported))
                    heads[name]=contact
                    summary['updated'].append(name)
            values=[(p,x,{k:v for k,v in y.items() if k not in keys}) for p,x,y in values]
        head=_fit(values,heads.get(group))
        if head and any(head[k]!=heads.get(group,{}).get(k) for k in ('net','features','outputs')):
            head['operationId']=op
            heads[group]=head
            summary['updated'].append(group)
    for side in ('left','right'):
        rows_with_contact=[d['effects'] for p,d in rows if 'held/'+side in d['effects']]
        if rows_with_contact:
            slips=[r['slipM/'+side] for r in rows_with_contact if 'slipM/'+side in r]
            summary.setdefault('workshop',{})[side]=dict(
                samples=len(rows_with_contact),heldSamples=sum(r['held/'+side] for r in rows_with_contact),
                lossSamples=sum(r.get('lost/'+side,0) for r in rows_with_contact),
                peakSlipM=max(slips,default=None))
    model['trials']=skill.get('trials',0)+1
    model['runs']=skill.get('runs',0)+int(complete)
    model['version']=skill['version']+1
    model['practice']=summary
    return model
