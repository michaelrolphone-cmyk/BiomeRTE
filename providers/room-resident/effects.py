"""Learn local forward models from intervening in the simulated room."""
import math
from copy import deepcopy

# Calibrated in the brush planner's unscaled body coordinates (metres).
CENTERS=dict(lips=(.0,1.421,.111),blush=(.034,1.438,.106),shadow=(.028,1.462,.104),
             brows=(.028,1.472,.104),liner=(.028,1.457,.104),highlight=(.008,1.437,.115))


def predict(record,x):
    return sum(a*b for a,b in zip(record['weights'],x))


def update(s,key,x,y):
    # Online recursive least squares. A separate fit for each intervention
    # prevents garment movement being credited to a grooming gesture.
    models=s.setdefault('actionEffects',{})
    n=len(x)
    rec=models.setdefault(key,dict(trials=0,weights=[0.]*n,
            covariance=[[4.*int(i==j) for i in range(n)] for j in range(n)]))
    matrix=rec['covariance']
    z=[sum(a*b for a,b in zip(row,x)) for row in matrix]
    denom=1+sum(a*b for a,b in zip(z,x))
    residual=y-predict(rec,x)
    rec['weights']=[w+residual*v/denom for v,w in zip(z,rec['weights'])]
    rec['covariance']=[[a-z[i]*z[j]/denom for j,a in enumerate(row)] for i,row in enumerate(matrix)]
    rec.update(trials=rec['trials']+1,last=round(y,4),forecast=round(predict(rec,x),4),
               inputs=[round(a,4) for a in x])
    if len(models)>100:del models[next(iter(models))]


def pace(s,point):
    key=min(CENTERS,key=lambda k:math.dist(CENTERS[k],(abs(point[0]),*point[1:])))
    rec=s.get('actionEffects',{}).get('brush '+key)
    if not rec:return 1.
    # Select the shortest stroke that the learned contact model estimates
    # will leave near-complete coverage, balancing time against missed area.
    dose,travel=rec['inputs']
    return min((.85,1.,1.15,1.3),key=lambda t:(1-min(1,predict(rec,[t*dose,travel])))**2+.035*t)


def brush(s,track,goal,scale,floor,hz):
    """Estimate deposited pigment from simulated tip travel and contact time."""
    if not track['passed']:return
    base=s['makeupLayers']
    names=[k for k in CENTERS if base[k]!=goal['makeupLayers'][k]]
    dose={k:[0.,0.] for k in names}
    weights=[]
    last=None
    for r in track['samples']:
        x,z,yaw=r[:3]
        u,y,v=r[8:11]
        pitch=r[13]
        a,b=math.cos(yaw),math.sin(yaw)
        tip=(((u-x)*a-(v-z)*b)/scale,(y-floor+.10*math.cos(pitch))/scale+.001,
             ((u-x)*b+(v-z)*a+.10*math.sin(pitch))/scale)
        for k in names:
            d=math.dist((abs(tip[0]),tip[1],tip[2]),CENTERS[k])
            contact=max(0,1-(d/.023)**2)*min(1,r[16]*3)
            dose[k][0]+=contact*6/hz
            dose[k][1]+=contact*min(.012,math.dist(last or tip,tip))
        last=tip
        weights.append({k:round(1-math.exp(-6*t-52*travel),4) for k,(t,travel) in dose.items()})
    track['paint']=dict(base=deepcopy(base),requested=deepcopy(goal['makeupLayers']),weights=weights,dose=dose)
    goal['makeupLayers']=layers(track,1.)
    if track['mode']=='remove':
        for v in goal['makeupLayers'].values():
            if v['amount']<.01:v['amount']=0.
    if track['mode']=='remove' and any(v['amount'] for v in goal['makeupLayers'].values()):goal['makeup']='custom'


def layers(track,progress):
    p=track['paint']
    result=deepcopy(p['base'])
    for k,w in p['weights'][round(progress*(len(p['weights'])-1))].items():
        if not w:continue
        requested=p['requested'][k]
        v=result[k]
        alpha=v['amount']*(1-w)
        beta=requested['amount']*w
        if alpha+beta>0:
            def rgb(color):return bytes.fromhex(color[1:])
            v['color']='#'+bytes(round((a*alpha+b*beta)/(alpha+beta)) for a,b in zip(rgb(v['color']),rgb(requested['color']))).hex()
        v['amount']=round(alpha+beta,5)
    return result


def intervention_label(a):
    for phase in a.get('phases',[{'motion':a}]):
        tool=phase['motion'].get('toolContact')
        if tool:return ' '.join(str(tool[k]) for k in ('tool','surface','direction'))
    return a.get('groom') or a['target']


def finish(world,a,now,error):
    s=world.s
    if error:return
    for phase in a.get('phases',[{'motion':a}]):
        part=phase['motion']
        track=part.get('grasp',{})
        if not track.get('passed'):continue
        if 'paint' in track:
            p=track['paint']
            for k,x in p['dose'].items():
                before=p['base'][k]['amount']
                delta=p['requested'][k]['amount']-before
                if abs(delta)>.01:
                    update(s,'brush '+k,x,(s['makeupLayers'][k]['amount']-before)/delta)
        if track['mode']=='move':
            end=track['samples'][-1]
            for i,ax in enumerate('xyz'):
                update(s,'place '+track['id']+' '+ax,[1.,end[4+i]-track['src'][i]],end[8+i]-track['src'][i])
    if a['action'] in ('groom','hair','adjust','change','tool_contact') or a.get('groom'):
        world.pending_effect=(s['roomRevision'],now,intervention_label(a),
                              getattr(world,'effect_before',None))


def start(world,a,now):
    if not a:return
    if a['action'] in ('groom','hair','adjust','change','tool_contact') or a.get('groom'):
        world.effect_before=(deepcopy(getattr(world,'hair_sample',None)) if now-getattr(world,'hair_at',-100)<2 else None,
                            deepcopy(world.fit.offsets) if world.fit.fresh(world.s,now) else {},a['action'],world.s.get('outfit'))


def sense(world,now,cloth):
    pending=getattr(world,'pending_effect',None)
    if not pending:return
    revision,at,target,prior=pending
    s=world.s
    if not prior or s['roomRevision']!=revision or now-at>5 or s.get('activity'):
        world.pending_effect=None
        return
    if now-at<.3:return
    hair,offsets,action,outfit=prior
    if action in ('adjust','change'):
        if not cloth or not world.fit.fresh(s,now):return
        for region,(x,y) in world.fit.offsets.items():
            for j,v in enumerate((x,y)):
                start=offsets.get(region,[0,0])[j] if outfit==s['outfit'] else 0
                update(s,f'{action} {target} {region} {"xy"[j]}',[1.,start/100],v-start)
    elif hair and getattr(world,'hair_at',0)>at:
        for zone in ('leftFront','leftBack','rightFront','rightBack'):
            update(s,'hair '+target+' '+zone,[1.,hair[zone]/100],world.hair_sample[zone]-hair[zone])
    else:return
    world.pending_effect=None
    with world.db:world.persist()


def summary(s):
    return {k:{field:v[field] for field in ('trials','last','forecast','inputs')}
            for k,v in list(s.get('actionEffects',{}).items())[-12:]}
