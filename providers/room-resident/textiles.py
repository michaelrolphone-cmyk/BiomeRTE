"""Textile supplies, native motion and persistence. The source renderer owns contact."""
import math
import re
import uuid
from collections import defaultdict
from copy import deepcopy
import room_fabric

from textile_materials import FIELDS, MATERIALS, compose

# Tool frame at the grip, relative to a tabletop origin, metres.
TOOLS = {
 'table':((0,-.09,0),(1.22,.044,.70),.762),
 'machine':((.18,.025,-.12),(.36,.256,.19),.028),
 'scissors':((.22,0,.17),(.19,.014,.052),.008),
 'clip':((.41,0,.16),(.06,.014,.024),.007),
 'needle':((.43,0,.07),(.07,.003,.003),.002),
 'thread':((.50,0,.16),(.04,.068,.04),.034),
 'ripper':((.23,0,.26),(.10,.012,.015),.007),
 'tape':((.41,0,.26),(.08,.021,.06),.011),
}
ACTIONS=('take_textile','move_textile','release_textile','operate_tool','wear_textile','remove_textile')
JOINTS=['Neck','Spine','Pelvis','Head','ForearmL','ForearmR','HandL','HandR','ShinL','ShinR']
def number(x):
    return type(x) in (float,int) and math.isfinite(x)
def vector(v,n=3):
    return isinstance(v,list) and len(v)==n and all(number(x) for x in v)
def lookup(rows,key):
    return next((m for m in rows if m['id']==key),None)
def material(opts):
    name=opts.get('material','cotton')
    if not isinstance(name,str) or not name.strip():raise ValueError('Material needs a name')
    props=compose(name,opts.get('properties',{}))
    color=opts.get('color','#609ead');pattern=opts.get('pattern','solid')
    if not isinstance(color,str) or not re.fullmatch('#[0-9a-fA-F]{6}',color) or pattern not in ('solid','stripe','check','dots'):raise ValueError('Choose fabric colour and pattern')
    return dict(props,name=name,color=color,pattern=pattern)
def supply(s,opts):
    if (s.get('activity') or {}).get('textileOperation'):raise ValueError('A hand motion is still in progress')
    stock=deepcopy(s.get('textiles',dict(seq=0,serial=0,pieces=[],tools=[],seams=[],holds={},events=[])))
    kind=opts.get('kind','kit')
    n=opts.get('quantity',1)
    if type(n)!=int or n<1:raise ValueError('Quantity must be a positive integer')
    if kind=='fit':
        item=lookup(stock['pieces'],opts.get('id'))
        fit={k:opts.get(k,1) for k in ('width','length','depth','scale')}
        if not item or not all(number(x) and x>0 for x in fit.values()):raise ValueError('Choose a piece and positive dimensions')
        members={item['id']}
        if opts.get('assembly') is True:
            members=next((a['pieces'] for a in wardrobe(stock).values() if item['id'] in a['pieces']),members)
        for panel in stock['pieces']:
            if panel['id'] in members:
                panel['fit']=dict(fit,anchoring=opts.get('anchoring',True) is True)
        keys=[]
    elif kind=='material':
        item=lookup(stock['pieces'],opts.get('id'))
        if not item or 'material' not in opts:raise ValueError('Select a piece and a material')
        previous=item['material']
        replacement=material(dict(color=previous.get('color','#609ead'),pattern=previous.get('pattern','solid'),**{
            k:v for k,v in opts.items() if k in ('material','properties')}))
        # Fabric substitution deliberately changes areal density. It is
        # an owner edit, not a time step or an implicit loss of cloth.
        if 'mass' in item:item['mass']*=replacement['density']/previous['density']
        # The two internal strain laws have different state variables.
        # Retain each history through material edits without using a
        # Maxwell relaxation state as a tensile maximum, or vice versa.
        if ('tensileSoftening' in previous.get('response',{}))!=('tensileSoftening' in replacement['response']):
            active=item.pop('relaxedStrain',None)
            inactive=item.pop('inactiveStrain',None)
            if active is not None:item['inactiveStrain']=active
            if inactive is not None:item['relaxedStrain']=inactive
        item['material']=replacement
        item['revision']=item.get('revision',0)+1
        item.pop('contactEstimate',None)
        for seam in stock['seams']:
            if item['id'] not in (seam['a']['id'],seam['b']['id']):continue
            seam.pop('forceEstimateN',None)
            if 'threadSlackM' in seam:
                layers=[lookup(stock['pieces'],seam[k]['id']) for k in ('a','b')]
                seam['slack']=max(seam['threadSlackM'],sum(m['material']['thickness'] for m in layers)/2)
        keys=[]
    elif kind=='kit':keys=[*TOOLS,'panel']
    elif kind in (*TOOLS,'roll','panel','bedding'):keys=[kind]
    else:raise ValueError('Unknown supply')
    for i in range(n):
        for k in keys:
            stock['serial']+=1
            at=opts.get('center')
            if at is not None and not vector(at):raise ValueError('Expected room coordinates')
            if k in TOOLS:
                settings={}
                if k in ('needle','machine'):
                    settings=dict(threadAxialN=opts.get('threadAxialN',4),
                                  threadStrengthN=opts.get('threadStrengthN',12))
                    if not all(number(v) and v>0 for v in settings.values()):
                        raise ValueError('Thread axial rigidity and breaking load must be positive in N')
                pitch=opts.get('stitchPitchM',.004) if k=='machine' else .004
                if not number(pitch) or pitch<=0:raise ValueError('Machine feed pitch must be positive in metres')
                (x,y,z),size,bottom=TOOLS[k]
                point=at or [1.47+x,.85+y+bottom*(k!='table'),1.48+z]
                stock['tools'].append(dict(kind=k,id=k+'-'+str(stock['serial']),size=list(size),bottom=bottom,
                    grip=.012 if k in ('machine','table','scissors') else .004,p=[point[0],point[1]+i*(size[1]+.025),point[2]],
                    yaw=0,press=0,pitch=pitch,thread=12 if k=='thread' else 2 if k in ('machine','needle') else 0,
                    threadColor=opts.get('threadColor','#b73558'),**settings))
            else:
                bedding=k=='bedding'
                width=opts.get('width',1.50 if bedding else .42)
                length=opts.get('length',1.90 if bedding else .32)
                if not all(number(x) and x>0 for x in (width,length)):raise ValueError('Positive metre dimensions required')
                angle=0
                if bedding:
                    import grasp
                    x,y,z,angle=grasp.pose(s,'mattress')
                    point=at or [x,y+grasp.OBJECTS['mattress']['size'][1]/2+.28,z]
                else:point=at or [1.26,.89,1.48]
                stock['pieces'].append(dict(id='cloth-'+str(stock['serial']),width=width,length=length,
                    material=material(opts),form=k,angle=angle,center=[point[0],point[1]+i*.035,point[2]]))
    stock['epoch']=uuid.uuid4().hex
    s['textiles']=stock
    s['roomRevision']=uuid.uuid4().hex

def point(m,uv):
    if 'faces' not in m:return None
    def cross(a,b,c):return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    for f in m['faces']:
        a,b,c=[m['uv'][j] for j in f];d=cross(a,b,c)
        if abs(d)<1e-15:continue
        w=[x/d for x in (cross(uv,b,c),cross(a,uv,c),cross(a,b,uv))]
        if min(w)>=-1e-8:return [sum(m['p'][j][axis]*k for j,k in zip(f,w)) for axis in range(3)]
def choices(s):
    q=s.get('textiles')
    if not q or not s.get('silk') or not q.get('observation'):return {}
    held=list(dict.fromkeys(v['id'] for v in q['holds'].values()))
    free=any(h not in q['holds'] and (s.get('fabricHold') or {}).get('hand')!=h and
             not (h=='left' and s.get('phoneHeld')) for h in ('left','right'))
    take=([x['id'] for x in q['pieces']]+[x['id'] for x in q['tools'] if x['id'] not in held]) if free else []
    tools=[x['id'] for x in q['tools'] if x['id'] in held and x['kind']!='table']
    cloth=[x for x in q['pieces'] if x['id'] in held]
    fastened={k for article in wardrobe(q).values() if article['worn'] for k in article['pieces']}
    actions=dict(take_textile=take,move_textile=held,release_textile=held,operate_tool=tools,
                 wear_textile=[x['id'] for x in cloth],remove_textile=[x['id'] for x in cloth if x.get('anchor') or x['id'] in fastened])
    return {k:v for k,v in actions.items() if v}
def plan(s,d):
    q=s['textiles'];key=d['target'];kind=d['action']
    existing=[h for h,v in q['holds'].items() if v['id']==key]
    if kind!='take_textile' and len(existing)>1 and not d.get('hand'):raise ValueError('Select which hand to move')
    hand=d.get('hand',existing[0] if existing and kind!='take_textile' else 'right')
    if hand not in ('left','right') or hand=='left' and s.get('phoneHeld') or (s.get('fabricHold') or {}).get('hand')==hand:
        raise ValueError('Choose an available hand')
    m=lookup(q['pieces'],key);tool=lookup(q['tools'],key)
    if kind=='take_textile':
        if tool and existing:raise ValueError('Tool is already held')
        if hand in q['holds']:raise ValueError('Hand already gripping a piece or tool')
        uv=d.get('point')
        if m and not vector(uv,2):raise ValueError('Select a material point in metres')
        start=point(m,uv) if m else tool['p']
        if start is None:raise ValueError('Point lies outside the remaining fabric')
    else:
        held=q['holds'].get(hand)
        if not held or held['id']!=key:raise ValueError('No measured grip')
        start=held.get('intent',held['at']);uv=held.get('uv')
    goal=d.get('destination') if kind=='move_textile' else start
    yaw=d.get('yaw',(tool or {}).get('yaw',0));pressure=d.get('pressure',1)
    joint=d.get('joint','Spine')
    if not vector(goal) or not number(yaw) or not number(pressure) or not 0<=pressure<=1 or joint not in JOINTS:
        raise ValueError('Invalid grip target, angle, joint or pressure')
    cmd=dict(action=kind,id=key,hand=hand,start=start,goal=goal,pressure=pressure,joint=joint,yaw=yaw)
    if m:cmd['uv']=uv
    if tool:cmd['fromYaw']=tool['yaw']
    return 1.2+math.dist(start,goal)/.36,cmd

def apply_sample(p,a=None):
    q=p.get('textiles');cmd=(a or {}).get('textileOperation')
    if not q:return
    if cmd and cmd['action']=='take_textile' and 'uv' in cmd:
        # A material point can slide during the approach. Refresh the
        # motor target from the latest accepted surface, leaving both the
        # command and the cloth unchanged. Contact still comes from IK.
        m=lookup(q['pieces'],cmd['id'])
        hold=q['holds'].get(cmd['hand'])
        target=hold.get('intent') if hold else point(m,cmd['uv']) if m else None
        if target is not None:cmd=dict(cmd,goal=target)
    if cmd:p['textileOperation']=cmd
    hands=[]
    for side in ('left','right'):
        if cmd and cmd['hand']==side:
            op=cmd;u=p['progress']
            if op.get('approachSeconds'):
                u=max(0,(u*op['duration']-op['approachSeconds'])/(op['duration']-op['approachSeconds']))
            p['textileProgress']=u
        elif side in q['holds']:
            held=q['holds'][side];goal=held.get('intent',held['at'])
            op=dict(action='held',start=goal,goal=goal,hand=side);u=1
        else:continue
        if p.get('grip') and any(h['side']==(1 if side=='left' else -1) for h in p['grip']['hands']):continue
        pose={'yaw':p['yaw']}
        mode={'take_textile':'grasp_fabric','release_textile':'release_fabric'}.get(op['action'],'move_fabric')
        room_fabric.sample(pose,dict(op,action=mode,approachSeconds=0),u)
        row=pose['grip']['hands'][0]
        # Use the calibrated 20–49 mm finger opposition range. A tool is
        # held with the handles apart, leaving mechanical travel to squeeze.
        target=op.get('id') or q['holds'].get(side,{}).get('id')
        tool=lookup(q['tools'],target)
        if tool:
            if op['action']=='move_textile':
                theta=math.remainder(op['yaw']-op['fromYaw'],math.tau)*min(1,max(0,(u-.35)/.6))
                c,d=math.cos(theta),math.sin(theta)
                for pt in [row['thumb'],*row['fingers']]:
                    x,z=pt[0]-row['center'][0],pt[2]-row['center'][2]
                    pt[0]=row['center'][0]+x*c+z*d
                    pt[2]=row['center'][2]+z*c-x*d
                x,_,z=row['axis'];row['axis']=[x*c+z*d,0,z*c-x*d]
            squeeze=0
            if op['action']=='operate_tool':
                squeeze=min(1,max(0,(u-.25)/.38),max(0,(1-u)/.24))*op['pressure']
            # Match the physical handle radius used by Workshop.gripRadius.
            # Preserve calibrated handle travel on hinged tools. A slender
            # shaft cannot be opposed with the jaw opening of the scissors.
            open_half=max(.010,tool.get('grip',tool['size'][1]/2)+.005)
            half=open_half-(open_half-.010)*squeeze
            if op['action']=='release_textile':half+=.008*min(1,2*u)
            elif op['action']=='take_textile':half+=.007*(1-row['close'])
            for i,d in enumerate(row['axis']):
                change=row['center'][i]+d*half-row['thumb'][i]
                row['thumb'][i]+=change
                for finger in row['fingers']:finger[i]-=change
        else:
            panel=lookup(q['pieces'],target)
            if panel:row['materialThicknessM']=panel['material']['thickness']
        hands.append(row)
    if hands:
        grip=p.setdefault('grip',dict(id='textiles',held=1,pitch=0,hands=[]))
        grip['hands'].extend(hands)

def wardrobe(stock):
    """Group attached panels by permanent joins, preserving every source ID."""
    pieces={m['id']:m for m in stock['pieces']}
    neighbours=defaultdict(set)
    for join in stock['seams']:
        if join['kind']!='stitch':continue
        a,b=join['a']['id'],join['b']['id']
        neighbours[a].add(b);neighbours[b].add(a)
    articles={};seen=set()
    # Prefer the original article ID even if a stitch partner precedes
    # it in inventory. New assemblies are available before first fitting.
    for key,m in sorted(pieces.items(),key=lambda pair:not pair[1].get('article')):
        if key in seen or not (m.get('article') or neighbours.get(key)):continue
        members=set();pending=[key]
        while pending:
            cur=pending.pop()
            if cur in members:continue
            members.add(cur);pending.extend(neighbours[cur]-members)
        seen.update(members)
        articles[key]=dict(material=m['material'],fit=m.get('fit',{}),pieces=sorted(members),
            massKg=sum(pieces[k].get('mass',0) for k in members),
            worn=any(pieces[k].get('anchor') and pieces[k].get('fit',{}).get('anchoring',True) for k in members))
    return articles

SEAM_FIELDS = ('stiffnessNPerM','strengthN','forceEstimateN','spacingM','threadSlackM')

def rejected(obs):
    return obs.get('failed') is True or obs.get('integration',{}).get('accepted') is False

def feedback(q):
    """Latest confirmed solver sample. Never substitute the intended grip or destination."""
    obs=q['observation']
    if rejected(obs):
        # The restored positions are still authoritative. Their previous
        # reactions and tactile events are not measurements of this step.
        return dict(sequence=q['seq'],accepted=False,touches={},reading=None,panels={},seamMechanics={},joins={})
    return dict(sequence=q['seq'],touches=obs.get('touches',{}),reading=obs.get('reading'),
                panels={m['id']:dict(tension=m.get('tension'),contacts=m.get('contacts',{}),
                    contactEstimate=m.get('contactEstimate')) for m in q['pieces']},
                seamMechanics={j['id']:{k:j[k] for k in SEAM_FIELDS if k in j} for j in q['seams']},
                joins={j['id']:j.get('strain') for j in q['seams']})

def observe(s):
    q=s.get('textiles')
    if not q:return {}
    entries=[]
    for m in q['pieces']:
        if not m.get('faces'):continue
        count=defaultdict(int)
        for f in m['faces']:
            for i,j in zip(f,f[1:]+f[:1]):count[tuple(sorted((i,j)))]+=1
        boundary=sorted({k for edge,n in count.items() if n==1 for k in edge})
        arms=q.get('observation',{}).get('shoulders',{})
        landmarks=boundary[::max(1,len(boundary)//6)]
        for origin in arms.values():landmarks.append(min(boundary,key=lambda i:math.dist(m['p'][i],origin)))
        entries.append(dict(id=m['id'],revision=m.get('revision'),parent=m.get('parent'),material=m['material']['name'],color=m['material']['color'],
            massKg=m['mass'],tension=m.get('tension'),contacts=list(m.get('contacts',{})),anchor=m.get('anchor'),
            contactEstimate=m.get('contactEstimate'),
            edges=[dict(point=m['uv'][i],xyz=m['p'][i],shoulderMetres={k:round(math.dist(v,m['p'][i]),3) for k,v in arms.items()}) for i in dict.fromkeys(landmarks)]))
    return dict(units='Room XYZ and original material UV in metres. Only boundary samples shown. Shoulder distance is not proof of reach. Forces are solver estimates in N. Seam strain is extension in metres.',
        pieces=entries,assemblies=[dict(id=k,pieces=a['pieces'],worn=a['worn']) for k,a in wardrobe(q).items()],tools=q['tools'],holds=q['holds'],measured=q.get('observation'),events=q['events'][-5:],
        joins=[{k:row[k] for k in ('id','kind','a','b','strain',*SEAM_FIELDS) if k in row} for row in q['seams']])

def valid_estimate(row, *fields):
    if not isinstance(row,dict):return False
    if any(k in row and (not number(row[k]) or row[k]<0) for k in fields):return False
    if 'uncertainty' in row:
        value=row['uncertainty']
        if not (isinstance(value,str) and value or number(value) and value>=0):return False
    return True

def _reference_area(ref,f):
    a,b,c=(ref[i] for i in f)
    x,y,z=(t-s for s,t in zip(a,b))
    u,v,w=(t-s for s,t in zip(a,c))
    return .5*math.hypot(y*w-z*v,z*u-x*w,x*v-y*u)

def _authored_partition(sources,children):
    """A cut partitions old faces in the print chart and in the rest metric.

    The renderer cannot introduce a new reference shape by conserving only
    a scalar area. The common case (motion alone) never needs a chart lookup.
    """
    old={m['id']:m for m in sources}
    if len(old)==len(children) and all(m['id'] in old and all(
            old[m['id']][key]==m[key] for key in ('faces','referenceP','uv')) for m in children):
        return True
    # Build a sparse UV grid for the old faces only on a topology change.
    width,length=sources[0]['width'],sources[0]['length']
    resolution=math.isqrt(sum(len(m['faces']) for m in sources))
    def cell(p):
        return math.floor(p[0]/width*resolution),math.floor(p[1]/length*resolution)
    def cross(a,b,c):
        return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    bins=defaultdict(list)
    remaining=[]
    for m in sources:
        for f in m['faces']:
            uv=[m['uv'][i] for i in f]
            det=cross(*uv)
            if abs(det)<1e-15:return False
            source=(len(remaining),uv,det,[m['referenceP'][i] for i in f])
            remaining.append(abs(det))
            x,y=zip(*(cell(p) for p in uv))
            for i in range(min(x),max(x)+1):
                for j in range(min(y),max(y)+1):bins[i,j].append(source)
    for m in children:
        for f in m['faces']:
            triangle=[m['uv'][i] for i in f]
            center=[sum(axis)/3 for axis in zip(*triangle)]
            for k,(a,b,c),det,reference in bins[cell(center)]:
                # All three rest points must interpolate on one source face,
                # including any attached edge duplicated by the blade.
                for p,index in zip(triangle,f):
                    weights=[d/det for d in (cross(p,b,c),cross(a,p,c),cross(a,b,p))]
                    if min(weights)<-1e-8:break
                    value=[sum(w*x for w,x in zip(weights,axis)) for axis in zip(*reference)]
                    if math.dist(value,m['referenceP'][index])>1e-9:break
                else:
                    remaining[k]-=abs(cross(*triangle))
                    break
            else:return False
    return all(abs(area)<1e-10 for area in remaining)

def validate(old,q):
    if q['epoch']!=old['epoch'] or type(q['seq'])!=int or q['seq']<=old['seq']:return False
    if type(q['serial'])!=int or q['serial']<old['serial']:return False
    if not all(isinstance(q.get(k),list) for k in ('pieces','tools','seams','events')):return False
    if not isinstance(q.get('holds'),dict) or not isinstance(q.get('observation'),dict):return False
    touches=q['observation'].get('touches',{})
    if not isinstance(touches,dict) or not all(valid_estimate(t,'forceEstimateN','slipM') for t in touches.values()):return False
    original={m.get('root',m['id']):m for m in old['pieces']}
    before={m['id']:m for m in old['pieces']}
    by_id={m['id']:m for m in q['pieces']}
    old_tools={t['id']:t for t in old['tools']}
    tools={t['id']:t for t in q['tools']}
    ids=[v['id'] for v in q['tools']+q['pieces']+q['seams']]
    if len(ids)!=len(set(ids)) or not all(re.fullmatch('[a-z]+-[0-9]+',k) for k in ids):return False
    if tools.keys()!=old_tools.keys() or not before.keys()<=by_id.keys():return False
    for k,t in tools.items():
        if any(t.get(field)!=old_tools[k].get(field) for field in ('kind','size','bottom','grip','pitch','threadAxialN','threadStrengthN')):return False
        if not vector(t['p']) or not all(number(t.get(field,0)) for field in ('yaw','press','vx','vy','vz','phase','feedLeft','thread')):return False
    totals=defaultdict(float)
    inherited=defaultdict(float)
    authored=defaultdict(list)
    for m in q['pieces']:
        # A detached child may have been assigned a different fabric from
        # its sibling. Follow only new cuts to the last accepted owner.
        parent=m;seen=set()
        while parent['id'] not in before:
            if parent['id'] in seen:return False
            seen.add(parent['id'])
            parent=by_id[parent['parent']]
        src=before[parent['id']];n=len(m['p'])
        if m['root']!=src.get('root',src['id']):return False
        if any(m[k]!=src[k] for k in ('material','width','length')):return False
        if m.get('fit')!=src.get('fit'):return False
        if m['id']!=m['root'] and (m['parent'] not in by_id or by_id[m['parent']]['root']!=m['root']):return False
        if not (n==len(m['prev'])==len(m['uv']) and m['faces']):return False
        if any(type(m.get(k,0))!=int or not 0<=m.get(k,0)<=limit
               for k,limit in (('refinement',7),('refinementPhase',3))):return False
        if 'stepSeconds' in m and (not number(m['stepSeconds']) or m['stepSeconds']<=0):return False
        if any(field in m and not vector(m[field],3*len(m['faces']))
               for field in ('relaxedStrain','inactiveStrain')):return False
        if ('inactiveStrain' in src)!=('inactiveStrain' in m):return False
        if 'contactEstimate' in m:
            estimate=m['contactEstimate']
            if not valid_estimate(estimate,'forceN') or 'forceN' not in estimate or 'uncertainty' not in estimate:return False
            if not isinstance(estimate.get('model'),str) or not estimate['model']:return False
        if not all(vector(v) for field in ['p','prev'] for v in m[field]):return False
        if not all(vector(v,2) and -1e-7<=v[0]<=src['width']+1e-7 and -1e-7<=v[1]<=src['length']+1e-7 for v in m['uv']):return False
        if ('referenceP' in m)!=('referenceP' in src):return False
        if m.get('periodU')!=src.get('periodU'):return False
        ref=m.get('referenceP')
        if 'referenceP' in m:
            if not isinstance(ref,list) or len(ref)!=n or not all(vector(p) for p in ref):return False
            authored[m['root']].append(m)
        area=0
        for f in m['faces']:
            if len(f)!=3 or not all(type(i)==int and 0<=i<n for i in f):return False
            a,b,c=(m['uv'][i] for i in f)
            tri=abs((a[0]-b[0])*(a[1]-c[1])-(a[1]-b[1])*(a[0]-c[0]))/2
            if tri<=1e-15:return False
            if ref is not None:
                tri=_reference_area(ref,f)
                if not math.isfinite(tri) or tri<=1e-15:return False
            area+=tri
        if not math.isclose(m['mass'],area*m['material']['density'],abs_tol=1e-10):return False
        totals[m['root']]+=area
        inherited[src['id']]+=area
        if m.get('anchor') and (m['anchor']['joint'] not in JOINTS or not vector(m['anchor']['offset']) or
                not vector(m['anchor']['uv'],2) or point(m,m['anchor']['uv']) is None):return False
    for key,source in before.items():
        if 'mass' in source and not math.isclose(inherited[key]*source['material']['density'],source['mass'],abs_tol=1e-10):
            return False
    for k,m in original.items():
        if k in authored:
            sources=[p for p in old['pieces'] if p.get('root',p['id'])==k]
            if not _authored_partition(sources,authored[k]):return False
            expected=sum(_reference_area(p['referenceP'],f) for p in sources for f in p['faces'])
        else:
            expected=m['width']*m['length']
        if not math.isclose(totals[k],expected,abs_tol=1e-9):return False
    for seam in q['seams']:
        if seam['kind'] not in ('clip','stitch') or seam['tool'] not in tools:return False
        if not valid_estimate(seam,*SEAM_FIELDS,'strain','slack'):return False
        if any(seam.get(k)==0 for k in ('stiffnessNPerM','strengthN')):return False
        for ref in (seam['a'],seam['b']):
            if not vector(ref['uv'],2) or point(by_id[ref['id']],ref['uv']) is None:return False
    for hand,r in q['holds'].items():
        if 'intent' in r and not vector(r['intent']):return False
        if hand not in ('left','right') or not vector(r['at']) or not vector(r['offset']) or not number(r['gap']):return False
        if r['id'] not in tools and (not vector(r['uv'],2) or point(by_id[r['id']],r['uv']) is None):return False
    return True

def receive(world,packet,*,checkpoint_only=False):
    s=world.s;old=s.get('textiles');a=s.get('activity') or {}
    if not old or not isinstance(packet,dict) or packet.get('revision')!=s['roomRevision']:return False
    try:
        q=packet['state'];obs=q['observation']
        fields=('epoch','serial','seq','pieces','seams','events','observation','holds','tools')
        if 'sleepState' in q:
            import room_fabric
            if not room_fabric.valid_sleep_state(q['sleepState']) or q.get('holds') or rejected(obs) or q['sleepState']['checkpoint']!={'seq':q.get('seq')}:return False

        marker=s.get('_materialCheckpoint') or {}
        # A final semantic report may promote the exact same already
        # durable intermediate workshop snapshot, once only.
        promote=not checkpoint_only and marker.get('shopSeq')==q.get('seq') and marker.get('revision')==s.get('roomRevision') and marker.get('actionId')==a.get('id','') and marker.get('physicalEpoch')==s.get('physicalEpoch') and all(q.get(k)==old.get(k) for k in (*fields,'sleepState'))
        if obs['op']!=a.get('id','') or not (promote or validate(old,q)):return False
        if checkpoint_only and (packet.get('physicalEpoch')!=s.get('physicalEpoch') or rejected(obs)):return False
        import physical_state
        if not physical_state.capture(s,a,packet):return False
        cmd=a.get('textileOperation')
        if rejected(obs):
            obs=q['observation']=dict(obs,effect=False,reading=None,touches={})
        if not checkpoint_only and cmd and obs.get('complete') is True and not a.get('fabricReceipt'):
            hand=cmd['hand'];key=cmd['id'];grip=q['holds'].get(hand);op=cmd['action']
            held=grip and grip['id']==key
            events=[e for e in q['events'] if e['seq']>cmd['after']]
            ok=obs.get('effect') is True
            if op=='release_textile':
                ok=ok and not grip and any(e['kind']=='released' and e['id']==key for e in events)
            elif op=='operate_tool':
                ok=ok and any(row['kind'] in ('cut','thread cut','stitch','clip','unclipped','unpicked','length','threaded','tape-start') and row.get('source')==key for row in events)
            elif op=='move_textile':
                ok=ok and held and math.dist(grip['at'],cmd['goal'])<.06
            elif op in ('wear_textile','remove_textile'):
                anchor=lookup(q['pieces'],key).get('anchor')
                if op=='wear_textile':
                    ok=ok and held and anchor and anchor['joint']==cmd['joint'] and anchor['uv']==grip['uv']
                else:
                    ok=ok and held and not anchor and not any(
                        item['worn'] and key in item['pieces'] for item in wardrobe(q).values())
            else:ok=ok and held and bool(obs['reading']['opposed'])
            a['fabricReceipt']=dict(ok=bool(ok),outcome=(events[-1]['kind'] if events else op) if ok else
                                      ('integration-rejected' if rejected(obs) else 'no measured effect'),
                                      contactDiagnostic=dict(reading=obs.get('reading'),events=events))
        s['textiles']={k:q[k] for k in fields}
        if 'sleepState' in q:s['textiles']['sleepState']=q['sleepState']
        if promote:marker.pop('shopSeq',None)
        return True
    except (TypeError,KeyError,IndexError,ValueError,AttributeError,OverflowError):return False
