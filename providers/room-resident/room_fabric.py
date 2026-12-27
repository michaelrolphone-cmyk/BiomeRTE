"""Native point-grip commands and measured bedding state. Rendering is the
single physics authority; an elapsed animation never proves a successful grip."""
import math,json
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
        p['fabricOperation']=cmd;sample(p,cmd,p['progress'])
    elif hold and not p.get('grip'):
        at=hold['handPosition'];sample(p,dict(action='held',hand=hold['hand'],start=at,goal=at),1)
def observe(s):
    q=s.get('quiltSurface')
    if not q:return {'status':'awaiting rendered fabric'}
    uv=[[0,0],[1,0],[.5,.5],[0,1],[1,1]]
    return dict(status='measured',materialAxes='u across quilt, v from head edge to foot/fringe; room positions in metres',landmarks=[dict(uv=p,xyz=surface_point(s,p)) for p in uv],
                contactNodes=q['contacts'],held=q.get('grip'),shapeSequence=q['seq'])
def receive(world,data):
    s=world.s;a=s.get('activity') or {};q=data
    if not isinstance(q,dict) or not s.get('silk') or q.get('revision')!=s.get('roomRevision') or q.get('operationId')!=a.get('id',''):return False
    if (q.get('cols'),q.get('rows'))!=(COLS,ROWS) or type(q.get('seq'))!=int:return False
    for key in ('positions','previous'):
        v=q.get(key);n=COLS*ROWS*3
        if not isinstance(v,list) or len(v)!=n or any(type(i)!=int or abs(i)>1000000 for i in v):return False
    if not isinstance(q.get('contacts'),dict) or any((k=='quilt' or k not in grasp.OBJECTS and k not in {'resident','clothing','floor'}) or type(v)!=int or not 0<=v<=COLS*ROWS for k,v in q['contacts'].items()):return False
    if 'grip' not in q or any(k in q and type(q[k])!=bool for k in ('viewerHolding','settled')):return False
    grip=q.get('grip')
    if grip is not None and (not isinstance(grip,dict) or grip.get('hand') not in ('left','right') or not numbers(grip.get('uv'),2) or any(v<0 or v>1 for v in grip['uv'])):return False
    if q.get('hand') is not None and not numbers(q['hand'],3):return False
    old=s.get('quiltSurface') or {}
    if old.get('revision')==q['revision'] and old.get('operationId')==q['operationId'] and q['seq']<=old.get('seq',-1):return False
    # Only copy the validated schema, never arbitrary renderer fields into state.
    s['quiltSurface']={k:deepcopy(q[k]) for k in ('cols','rows','positions','previous','contacts','revision','operationId','seq','grip')}
    xyz=q['positions'];s['quiltSurface']['center']=[round((max(xyz[i::3])+min(xyz[i::3]))*.0005,4) for i in range(3)]
    cmd=a.get('fabricOperation');out=q.get('outcome')
    if cmd and out in ('held','moved','released','carried','missed','lost-contact','out-of-reach'):
        ok={'grasp_fabric':'held','move_fabric':'moved','release_fabric':'released','carry_fabric':'carried'}[cmd['action']]==out
        if ok and cmd['action'] not in ('release_fabric','carry_fabric'):ok=bool(grip and grip['hand']==cmd['hand'] and grip['uv']==cmd['uv'] and numbers(q.get('hand'),3))
        if ok and cmd['action'] in ('release_fabric','carry_fabric'):ok=not grip
        if ok and cmd['action']=='move_fabric':ok=math.dist(surface_point(s,cmd['uv']),cmd['goal'])<.09
        a['fabricReceipt']={'ok':ok,'outcome':out}
        if ok and grip:s['fabricHold']={**deepcopy(grip),'handPosition':list(q['hand'])}
        elif not grip:s.pop('fabricHold',None)
    return True

def approach(s,cmd):
    import room_paths
    # Try a nearby stance for this material point, not the quilt's rigid
    # bounding-box edge. Other postures retain their own actual joint reach.
    if s['posture']!='standing' or cmd['action']=='release_fabric':return []
    x,y,z=cmd['start'] if cmd['action'] in ('grasp_fabric','carry_fabric') else cmd['goal']
    if math.hypot(x-s['x'],z-s['z'])<.45:return []
    options=[]
    # A tabletop may prevent the usual close stance. Choose another
    # clear radius, leaving the actual reach decision to the solved hand.
    for reach in ((.32,.44,.56,.64) if cmd['action']=='take_textile' else (.32,)):
        for i in range(24):
            yaw=math.tau*i/24
            X,Z=x-reach*math.sin(yaw),z-reach*math.cos(yaw)
            if not room_paths.free(s,X,Z) and (cmd['action']=='take_textile' or
                  not(abs(X)<=2.76 and abs(Z)<=2.26 and grasp.platform(s,X,Z)>.12)):continue
            try:steps=room_paths.walk(s,(X,Z,yaw))
            except ValueError:continue
            options.append((sum(v[3] for v in steps)+2*grasp.platform(s,X,Z),steps))
        if options:break
    return min(options,key=lambda v:v[0])[1] if options else []
