"""Persistent, phase-indexed feedback for the resident's physical routines."""
import math

STEPS = 32
BINS = 24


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
            skill = s.get('motorSkills', {}).get(name, {})
            model = dict(name=name, index=index, offset=offset, seconds=part['duration'],
                         dress=dress, serial=0, seen={}, retries=0)
            if dress:
                # Short and Pink use the very same camisole.
                shared = {s['outfit'],part['target']}=={'Pink','Short'}
                routes = [('upper',False)] if not shared and s['outfit']!='Swim' else []
                routes += [('lower',False),('lower',True)]
                if not shared and part['target']!='Swim':
                    routes.append(('upper',True))
                model.update(routes=routes, step=0, misses=0, attempt=1, shared=shared)
            else:
                # Allocate more time where the last performances showed foot slip.
                curve = [0.]
                for i in range(BINS):
                    curve.append(curve[-1]+1+skill.get('bins',{}).get(str(i),{}).get('slip',0))
                model['curve'] = [v/curve[-1] for v in curve]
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
    if m['dress']:
        route, step = divmod(m['step'], STEPS)
        layer, incoming = m['routes'][route]
        point = STEPS-1-step if incoming else step
        one_piece = (a['target'] if incoming else s['outfit'])=='Swim'
        if one_piece and point>=4:
            # Additional height along the torso, before gathering at the hips.
            point = point if point<=13 else 13+(point-13)*27/18
        key = str(m['step'])
        cmd.update(layer=layer, onePiece=one_piece, shared=m['shared'], incoming=incoming, point=point,
                   attempt=m['attempt'], retry=m['misses'], bias=skill.get('bins',{}).get(key,[0]*6))
        progress = m['step']/(len(m['routes'])*STEPS)
    else:
        p = min(1,max(0,(now-a['start']-m['offset'])/m['seconds']))
        c = m['curve']
        i = next((i for i in range(BINS) if c[i+1]>=p),BINS-1)
        progress = (i+(p-c[i])/(c[i+1]-c[i]))/BINS
        bins = skill.get('bins',{})
        cmd.update(bin=i, correction=bins.get(str(i),{}).get('correction',[0,0]),
                   following=bins.get(str(min(BINS-1,i+1)),{}).get('correction',[0,0]),
                   blend=progress*BINS-i, joints=bins.get(str(i),{}).get('joints'),
                   nextJoints=bins.get(str(i+1),{}).get('joints'))
    return progress, cmd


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
    if m['dress']:
        error = data.get('error')
        gap = data.get('gap')
        residual = data.get('residual')
        if not vector(error,6,2) or not vector([gap,residual],2,3) or min(gap,residual)<0:
            return False
    else:
        i = data.get('bin')
        delta = data.get('drift')
        joints = data.get('joints')
        if (not vector(joints,24,1.001) or any(abs(math.hypot(*joints[j:j+4])-1)>.001
                                               for j in range(0,24,4))):
            return False
        if (type(i)!=int or not 0<=i<BINS or not vector(delta,2,1)
                or abs(command(s,a,now)[1]['bin']-i)>max(2,math.ceil(1.5*BINS/m['seconds']))):
            return False
    book = s.setdefault('motorSkills',{})
    if len(book)>=48 and m['name'] not in book:
        del book[next(iter(book))]
    skill = book.setdefault(m['name'],dict(runs=0,retries=0,bins={}))
    bins = skill['bins']
    m['serial'] += 1
    if m['dress']:
        key = str(m['step'])
        point = command(s,a,now)[1]['point']
        # Learn the signed reach residual for each hand, in local metres.
        if point>=4:
            bins[key] = [round(max(-.05,min(.05,b+.45*e)),5)
                         for b,e in zip(bins.get(key,[0]*6),error)]
        m['last'] = now-a['start']
        if (point>=4 and gap>.048) or residual>.036:
            m['misses'] += 1
            if m['misses']%8==0 and gap>.048:
                skill['retries'] += 1
                m['attempt'] += 1
                m['retries'] += 1
            if m['misses']>=64:
                m['failed']='Could not hold or clear the '+command(s,a,now)[1]['layer']+' garment'
        else:
            m['step'] += 1
            m['misses'] = 0
            m['attempt'] = 1
            if m['step']==len(m['routes'])*STEPS:
                m['done'] = True
                a['start'] = now-m['offset']-m['seconds']
    else:
        # Aggregate stance errors once per phase, independent of renderer rate.
        row = m['seen'].setdefault(str(i),[0.,0.,0,joints,1.])
        # Keep the most stable actual pose observed in each time bin.
        if math.hypot(*delta)<row[4]:
            row[3:] = [joints,math.hypot(*delta)]
        row[0] += delta[0]
        row[1] += delta[1]
        row[2] += 1
    return True


def finish(s,a,error):
    m = a.get('motor')
    if not m:
        return
    skill = s.get('motorSkills',{}).get(m['name'])
    if not skill:
        return
    if not error and (m.get('done') or len(m['seen'])>=BINS//2):
        skill['runs'] += 1
        for key,(dx,dz,count,joints,loss) in m['seen'].items():
            row = skill['bins'].setdefault(key,dict(correction=[0,0],slip=0.))
            if loss<=row.get('loss',2):
                row.update(joints=joints,loss=loss)
            row['correction'] = [round(max(-.035,min(.035,c-.45*d/count)),5)
                                 for c,d in zip(row['correction'],[dx,dz])]
            row['slip'] = round(.6*row['slip']+.4*min(.65,math.hypot(dx,dz)*15/count),4)
    s['lastPractice'] = dict(name=m['name'],runs=skill['runs'],retries=skill['retries'],
                             phases=len(skill['bins']),error=error or '')
