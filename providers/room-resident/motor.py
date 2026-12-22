"""Learned, labeled policies for the resident's physical routines."""
import math
import hashlib
import json
import motor_net as nn
import imitation
import performance

STEPS = 32
BINS = 24


def observed(s):
    return {name[6:]:{k:meta[k] for k in ('kind','seconds','views','labels')} | {'sources':len(meta['sources'])}
            | {k:meta[k] for k in ('popularity','context') if k in meta}
            | {'controls':len(skill.get('detail',{}).get('keys',[]))}
            for name,skill in sorted(s.get('motorSkills',{}).items(),key=lambda pair:imitation.priority(pair[1]),reverse=True)
            if name.startswith('dance ') and (meta:=skill.get('observed')) and skill.get('nets')}


def plan(s, action):
    if not s.get('silk'):
        return
    offset = 0.
    for index, phase in enumerate(action.get('phases', [])):
        part = phase['motion']
        kind = part['action']
        if kind == 'change' or kind in ('dance','pose','practice','routine','explore'):
            dress = kind == 'change'
            name = ('dress '+s['outfit']+' to '+part['target'] if dress else
                    'movement '+part['performed'] if part.get('performed') else kind+' '+part['target'])
            if kind=='pose' and part.get('joints'):
                # Never let a previous custom pose override a new joint request.
                spec = json.dumps(part['joints'],sort_keys=True).encode()
                name += ' '+hashlib.sha256(spec).hexdigest()[:12]
            model = dict(name=name, index=index, offset=offset, seconds=part['duration'],
                         dress=dress, serial=0, seen={}, retries=0, sensors=[0.]*nn.SENSORS, rows={},
                         costs=[], eyes=0, bias=[0.]*6)
            if dress:
                # Short and Pink use the very same camisole.
                source,target=s['outfit'],part['target']
                if source.startswith('Custom~') or target.startswith('Custom~'):
                    def slots(key):
                        items=performance.outfit_items(key)
                        return items or (('none',key) if key=='Swim' else (key,key))
                    oldTop,oldBottom=slots(source);newTop,newBottom=slots(target)
                    shared=oldTop==newTop
                    routes=[]
                    if oldTop!='none' and not shared:routes.append(('upper',False))
                    if oldBottom!='none' and oldBottom!=newBottom:routes.append(('lower',False))
                    if newBottom!='none' and oldBottom!=newBottom:routes.append(('lower',True))
                    if newTop!='none' and not shared:routes.append(('upper',True))
                    if not routes:continue
                else:
                    shared = {source,target}=={'Pink','Short'}
                    routes = [('upper',False)] if not shared and source!='Swim' else []
                    routes += [('lower',False),('lower',True)]
                    if not shared and target!='Swim':
                        routes.append(('upper',True))
                model.update(routes=routes, step=0, misses=0, attempt=1, shared=shared)
            action['motor'] = model
            return
        offset += part['duration']


def active(a, now):
    m = a.get('motor')
    return (m and not m.get('done') and now-a['start'] >= m['offset'] and
            (m['dress'] or now-a['start'] < m['offset']+m['seconds']))


def command(s, a, now):
    m = a['motor']
    skill = s.get('motorSkills',{}).get(m['name'],{})
    cmd = dict(name=m['name'], serial=m['serial'], runs=skill.get('runs',0))
    nets = skill.get('nets',{})
    cmd.update(version=skill.get('version',0),inferred=False)
    if m['dress']:
        route, step = divmod(m['step'], STEPS)
        layer, incoming = m['routes'][route]
        point = STEPS-1-step if incoming else step
        one_piece = (a['target'] if incoming else s['outfit'])=='Swim'
        if one_piece and point>=4:
            # Additional height along the torso, before gathering at the hips.
            point = point if point<=13 else 13+(point-13)*27/18
        net = nets.get(str(route))
        if net and m['misses']<8:
            reach = nn.predict(net,step/(STEPS-1),m.get('sensors',[0.]*nn.SENSORS))
            if valid_hands(reach):
                cmd.update(reach=reach,inferred=True)
        cmd.update(layer=layer, onePiece=one_piece, shared=m['shared'], incoming=incoming, point=point,
                   attempt=m['attempt'], retry=m['misses'], bias=m.get('bias',[0.]*6))
        progress = m['step']/(len(m['routes'])*STEPS)
    else:
        p = min(1,max(0,(now-a['start']-m['offset'])/m['seconds']))
        progress = p
        cmd.update(bin=min(BINS-1,int(p*BINS)),phase=p)
        net = nets.get('body')
        if net:
            pose = nn.predict(net,p,m.get('sensors',[0.]*nn.SENSORS))
            if valid_pose(pose,.58,1.45):
                cmd.update(pose=pose,inferred=True)
                if 'detail' in skill:
                    cmd['controls']=imitation.infer(skill,p,m['sensors'])
    return progress, cmd


def valid_hands(v):
    return (vector(v,6,2) and all(abs(v[i])<.45 and -.04<v[i+1]<1.84 and
            -.22<v[i+2]<.66 for i in (0,3)))


def valid_pose(v,lo=.998,hi=1.002):
    return (vector(v,nn.POSE,3) and .04<v[-2]<2.2 and
            all(lo<=math.hypot(*v[i:i+4])<=hi for i in range(0,4*nn.BONES,4)))


def vector(v,n,limit):
    return isinstance(v,list) and len(v)==n and all(type(x) in (int,float) and abs(x)<=limit for x in v)


def report(world, data, now):
    s = world.s
    a = s['activity'] or {}
    if not active(a,now) or not isinstance(data,dict):
        return False
    m = a['motor']
    if data.get('serial') != m['serial']:
        return False
    if 'rows' not in m:  # Finish an in-flight pre-upgrade attempt without replaying its bins.
        m.update(rows={},costs=[],eyes=0,sensors=[0.]*nn.SENSORS,bias=[0.]*6)
    cmd = command(s,a,now)
    visual = data.get('visual')
    if visual is not None and (not vector(visual,2,1) or min(visual)<0):
        return False
    # Motion-compensated image disagreement is optional on the headless rig.
    shake = visual[0]*visual[1] if visual else 0.
    if m['dress']:
        error, gap, residual = data.get('error'), data.get('gap'), data.get('residual')
        hands = data.get('hands')
        if (not vector(error,6,2) or not vector([gap,residual],2,3) or min(gap,residual)<0
                or hands is not None and not valid_hands(hands)):
            return False
        route, step = divmod(m['step'],STEPS)
        point = cmd[1]['point']
        bad = (point>=4 and gap>.048) or residual>.036
        if point>=4:
            m['bias'] = [max(-.05,min(.05,b+.45*e)) for b,e in zip(m['bias'],error)]
        m['last'] = now-a['start']
        if bad:
            m['misses'] += 1
            if m['misses']%8==0:
                m['attempt'] += 1
                m['retries'] += 1
            if m['misses']>=64:
                m['failed']='Could not hold or clear the '+cmd[1]['layer']+' garment'
        else:
            cost = (gap*10 if point>=4 else 0)+residual*8+.04*m['misses']+shake
            if hands:
                m['rows'].setdefault(str(route),[]).append(
                    [step/(STEPS-1),m['sensors'],hands,1/(1+cost)])
            m['costs'].append(cost)
            m.update(step=m['step']+1,misses=0,attempt=1,bias=[0.]*6)
            if m['step']==len(m['routes'])*STEPS:
                m['done'] = True
                a['start'] = now-m['offset']-m['seconds']
        m['sensors'] = [e*12 for e in error]+[min(1.,gap*10),shake]
    else:
        i, delta, pose = data.get('bin'), data.get('drift'), data.get('pose')
        p = data.get('phase')
        if (type(i)!=int or not 0<=i<BINS or not vector(delta,2,1) or not valid_pose(pose)
                or not vector([p],1,1) or p<0 or min(BINS-1,int(p*BINS))!=i
                or abs(cmd[0]-p)>1.55/m['seconds']
                or p<=m.get('lastPhase',-1)):
            return False
        skill=s.get('motorSkills',{}).get(m['name'],{})
        imitation.feedback(m,skill,data.get('controls'),p,1/(1+shake))
        slip = math.hypot(*delta)
        cost = min(2.,slip*14)+shake
        # Learn a stabilizing displacement from observed stance error.
        target = pose.copy()
        for k,d in zip((-3,-1),delta):
            target[k] -= max(-.025,min(.025,d*.45))
        m['seen'][str(i)] = True
        m['lastPhase'] = p
        m['costs'].append(cost)
        slot = str(min(nn.MAX_ROWS-1,int(p*nn.MAX_ROWS)))
        row = [p,m['sensors'],target,1/(1+cost)]
        if slot not in m['rows'] or row[-1]>m['rows'][slot][-1]:
            m['rows'][slot] = row
        m['sensors'] = [delta[0]*20,delta[1]*20,slip*10,*pose[-3:],pose[1],shake]
    m['serial'] += 1
    if visual:
        m['eyes'] += 1
    return True


def finish(s,a,error):
    m = a.get('motor')
    if not m or 'rows' not in m:
        return
    name = m['name']
    book = s.setdefault('motorSkills',{})
    skill = book.get(name,{})
    complete = m.get('done') if m['dress'] else len(m['seen'])>=BINS//2
    status = 'interrupted' if error else 'insufficient coverage'
    cost = round(sum(m['costs'])/len(m['costs']),5) if m['costs'] else None
    if m.get('failed') and skill.get('nets'):
        if skill.get('backup'):
            skill.update(skill.pop('backup'))
            status='rolled back'
        else:
            # Next attempt goes back to a supervised demonstration.
            skill.pop('nets')
            skill.pop('anchor',None)
            status='retraining needed'
    if complete and not error and cost is not None:
        parts = m['rows'] if m['dress'] else {'body':list(m['rows'].values())}
        nets = skill.get('nets',{})
        trained = {k:nn.fit(rows,nets.get(k),m['dress']) for k,rows in parts.items()}
        if name not in book and len(book)>=48:
            victim=next((k for k,v in book.items() if not v.get('observed') and k not in ('dance Steps','dance Dance')),None)
            if victim is None:
                return
            del book[victim]
        skill.pop('bins',None)
        book[name] = skill
        skill.update(runs=skill.get('runs',0)+1,retries=skill.get('retries',0)+m['retries'])
        anchor = skill.get('anchor',nets)
        if nets and cost>skill['cost']*1.35+.05:
            status='regression'
            if skill.get('backup'):
                skill.update(skill.pop('backup'))
                status='rolled back'
        elif len(trained)==(len(m['routes']) if m['dress'] else 1) and all(trained.values()):
            if anchor and not all(nn.faithful(net,anchor[k],m['dress']) for k,net in trained.items()):
                status='held for motion fidelity'
            elif nets and cost>skill['cost']+.005:
                status='held for sensor error'
            else:
                if nets:
                    skill['backup'] = {k:skill[k] for k in ('nets','cost','version')}
                skill.update(nets=trained,version=skill.get('version',0)+1,cost=cost)
                # The first learned model is the identity reference. No poses
                # from the demonstration are retained for generation.
                skill.setdefault('anchor',trained)
                imitation.refine(m,skill)
                status='trained'
        else:
            status='validation failed'
    s['lastPractice'] = dict(name=name,runs=skill.get('runs',0),retries=m['retries'],
                             version=skill.get('version',0),score=cost,visual=m['eyes'],
                             status=status,error=error or '')


def enroll(world,path,digest):
    """Import initial weights for this rig only. Never overwrite practiced skills."""
    if not path.is_file() or path.stat().st_size>500000:
        return
    try:
        seed = json.loads(path.read_text())
        if not isinstance(seed,dict) or seed.get('rig')!=digest:
            return
        skills = seed['skills']
        ready = {}
        for label in ('dance Steps','dance Dance'):
            if label not in skills:
                continue
            net,cost = skills[label]['net'],skills[label]['cost']
            if not (net['size']==nn.POSE and type(net['width'])==int and 12<=net['width']<=48
                    and vector([cost],1,4) and cost>=0):
                return
            weights = nn.decode(net['weights'],nn.POSE)
            if len(weights)!=net['width']+nn.SENSORS or any(
                    not math.isfinite(x) or abs(x)>20 for row in weights for x in row):
                return
            ready[label] = dict(body=net)
    except (ValueError,TypeError,KeyError,AttributeError,nn.struct.error,OSError):
        return
    with world.lock,world.db:
        book = world.s.setdefault('motorSkills',{})
        for label,nets in ready.items():
            if book.get(label,{}).get('version') or len(book)>=48:
                continue
            item = book.setdefault(label,dict(runs=0,retries=0))
            item.pop('bins',None)
            item.update(nets=nets,anchor=nets,version=1,cost=skills[label]['cost'])
        world.persist()
