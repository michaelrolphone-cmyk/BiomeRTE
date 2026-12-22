"""Turn voluntary viewing into hypotheses. Never submits an action or phone input."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import select
import struct
import subprocess
import tempfile
import time

import motor
import imitation
import motor_net as nn

IDENTITY = [0.,0.,0.,1.]
ZERO = [0.]*nn.SENSORS
DOWN = (0.,-1.,0.)
UP = (0.,1.,0.)
JOINTS = (0,8,20,24,32,36,44,48,56,60)
TIKTOK = {'com.zhiliaoapp.musically','com.ss.android.ugc.trill'}


def sub(a,b):
    return [x-y for x,y in zip(a,b)]


def mix(a,b,t):
    return [x+(y-x)*t for x,y in zip(a,b)]


def dot(a,b):
    return sum(x*y for x,y in zip(a,b))


def unit(a):
    n=math.hypot(*a)
    if n<1e-6:
        raise ValueError('degenerate joint')
    return [x/n for x in a]


def cross(a,b):
    return [a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]]


def inv(q):
    return [-q[0],-q[1],-q[2],q[3]]


def mul(a,b):
    return unit([v+a[3]*b[i]+b[3]*a[i] for i,v in enumerate(cross(a,b))]+
                [a[3]*b[3]-dot(a[:3],b[:3])])


def rotate(q,v):
    c=cross(q,v)
    return [x+2*(q[3]*c[i]+y) for i,(x,y) in enumerate(zip(v,cross(q,c)))]


def align(a,b):
    a,b=unit(a),unit(b)
    if dot(a,b)<-.99999:
        return unit(cross(a,(0,0,1) if abs(a[2])<.95 else UP))+[0.]
    return unit(cross(a,b)+[1+dot(a,b)])


def frame(right_to_left,vertical):
    x=unit(right_to_left)
    y=unit(cross(cross(x,vertical),x))
    yaw=align((1,0,0),x)
    return mul(align(rotate(yaw,UP),y),yaw)


def retarget(xyz,heading):
    """Apple root-relative points to the enrolled rig's local bone rotations."""
    if len(xyz)!=13 or any(not motor.vector(v,3,4) for v in xyz):
        raise ValueError('invalid skeleton')
    hip=sub(xyz[0],xyz[1])
    shoulder=sub(xyz[2],xyz[3])
    torso=sub(mix(xyz[2],xyz[3],.5),mix(xyz[0],xyz[1],.5))
    if not .16<math.hypot(*torso)<1.2 or not .10<math.hypot(*shoulder)<.85:
        raise ValueError('invalid body dimensions')
    if heading is None:
        lateral=mix(hip,shoulder,.5)
        heading=math.atan2(lateral[2],lateral[0])
    # Remove the initial camera azimuth once, retaining later turns.
    view=[0,math.sin(heading/2),0,math.cos(heading/2)]
    pelvis=mul(view,frame(hip,torso))
    chest=mul(view,frame(shoulder,torso))
    neck=rotate(inv(chest),rotate(view,sub(xyz[12],mix(xyz[2],xyz[3],.5))))
    pose=pelvis+IDENTITY+mul(inv(pelvis),chest)+align(UP,neck)+IDENTITY
    low=0.
    for side in (0,1):
        for start,bend,end,parent,a,b in ((2,4,6,chest,.2328,.2136),(0,8,10,pelvis,.4128,.3576)):
            u=rotate(view,unit(sub(xyz[bend+side],xyz[start+side])))
            v=rotate(view,unit(sub(xyz[end+side],xyz[bend+side])))
            upper=align(DOWN,rotate(inv(parent),u))
            lower=align(DOWN,rotate(inv(mul(parent,upper)),v))
            # Orient the foot along the initial floor plane in stance.
            tip=IDENTITY
            base=.072*rotate(pelvis,(1 if side==0 else -1,0,0))[1] if start==0 else .45*rotate(chest,UP)[1]
            y=base+a*u[1]+b*v[1]
            if start==0:
                tip=mul(inv(mul(mul(parent,upper),lower)),view_yaw(rotate(pelvis,(1,0,0))))
            low=min(low,base+a*u[1]-.055,y-(.067 if start==0 else .084))
            pose+=upper+lower+tip
    low=min(low,.56*rotate(chest,UP)[1]-.12)
    return pose+[0.,max(.16,-low),0.],heading


def view_yaw(x):
    a=-math.atan2(x[2],x[0])/2
    return [0,math.sin(a),0,math.cos(a)]


def blend(a,b,t):
    out=[]
    for i in range(0,68,4):
        q,r=a[i:i+4],b[i:i+4]
        out+=unit(mix(q,r if dot(q,r)>=0 else [-v for v in r],t))
    return out+mix(a[-3:],b[-3:],t)


def distance(a,b):
    # Quaternion signs are arbitrary. Compare rotations rather than pixels.
    return sum(1-min(1.,abs(dot(a[i:i+4],b[i:i+4])))**2 for i in JOINTS)/len(JOINTS)


def resample(seq,n):
    j=1
    samples=[]
    for i in range(n):
        t=seq[0][0]+i*(seq[-1][0]-seq[0][0])/(n-1)
        while j<len(seq)-1 and seq[j][0]<t:
            j+=1
        a,b=seq[j-1],seq[j]
        samples.append(blend(a[1],b[1],(t-a[0])/max(.001,b[0]-a[0])))
    return samples


def warp(ref,other):
    """Align repeated performances allowing different tempo and local timing."""
    n=len(ref)
    costs={(-1,-1):0.}
    prev={}
    for i in range(n):
        for j in range(max(0,i-n//4),min(n,i+n//4+1)):
            choices=[(costs.get(k,math.inf)+(0 if k==(i-1,j-1) else .003),k)
                     for k in [(i-1,j-1),(i-1,j),(i,j-1)]]
            cost,k=min(choices)
            costs[i,j]=cost+distance(ref[i],other[j])
            prev[i,j]=k
    k=n-1,n-1
    result=[None]*n
    while k!=(-1,-1):
        i,j=k
        result[i]=other[j] if result[i] is None else blend(result[i],other[j],.5)
        k=prev[k]
    return costs[n-1,n-1]/n,result


def segments(seq):
    # Temporal smoothing, followed by motion energy segmentation. A held
    # posture and an entire sequence can both be worth learning.
    if len(seq)<7 or seq[-1][0]-seq[0][0]<1.2:
        return
    duration=seq[-1][0]-seq[0][0]
    poses=resample(seq,min(72,max(24,round(duration*6))))
    poses=[poses[0]]+[blend(y,blend(x,z,.5),.35) for x,y,z in zip(poses,poses[1:],poses[2:])]+[poses[-1]]
    motion=sum(distance(poses[0],p) for p in poses)/len(poses)
    if motion<.009:
        if distance(poses[0],IDENTITY*17+[0,.84,0])>.026:
            yield 'pose',poses,max(4.,duration)
        return
    yield 'move' if duration<4.5 else 'routine',poses,duration
    if duration<4.5:
        return
    window=max(3,int(len(poses)*.55/duration))
    energy=[distance(poses[max(0,i-window)],poses[min(len(poses)-1,i+window)]) for i in range(len(poses))]
    cuts=[0]
    for i in range(window*2,len(poses)-window*2):
        if (i-cuts[-1]>=window*3 and energy[i]==min(energy[i-window:i+window+1])
                and energy[i]<max(energy)*.16):
            cuts.append(i)
    cuts.append(len(poses)-1)
    if len(cuts)>2:
        for a,b in list(zip(cuts,cuts[1:]))[:4]:
            part=poses[a:b+1]
            span=duration*(b-a)/(len(poses)-1)
            if span<1.15:
                continue
            kind='pose' if max(distance(part[0],p) for p in part)<.017 else 'move'
            yield kind,resample(list(enumerate(part)),24),max(3.,span)


def label(lines):
    """Prefer a movement-specific title, then a sound credit or visible tag."""
    candidates=[]
    for raw in lines:
        line=re.sub(r'@[\w.]+|https?://\S+','',raw[:100]).strip()
        for tag in re.findall(r'#([\w]{3,36})',line):
            if tag.lower() not in ('fyp','foryou','viral','trending','foryoupage','dance','yoga','gymnastics'):
                candidates.append((0 if re.search('dance|challenge|pose|flow|flip',tag,re.I) else 3,tag))
        title=re.search(r'(?:dance|pose|routine|tutorial|choreography)\s*[:–-]\s*([^#]+)',line,re.I)
        if title:
            candidates.append((0,title[1]))
        music=re.search(r'(?:[♪♫🎵]|(?:song|sound|music)\s*[:–-])\s*([^#]+)',line,re.I)
        if music and not line.lower().startswith('original sound'):
            candidates.append((1,music[1]))
        if re.search(r'\b(dance|routine|yoga|pose|flow|gymnastics|tutorial)\b',line,re.I):
            candidates.append((2,line.split('#')[0]))
    for _,value in sorted(candidates):
        safe=re.sub(r'[\W_]+','_',value.lower()).strip('_')[:32]
        if len(safe)>=3:
            return safe
    return ''


def learn(book,seq,lines,source):
    """Update a private copy of the model index. No raw video or captions saved."""
    name=label(lines)
    changes={}
    for kind,poses,seconds in segments(seq):
        closest=None
        for key,skill in book.items():
            meta=skill.get('observed')
            if not meta or meta['kind']!=kind or not skill.get('nets'):
                continue
            if kind!='pose' and not .55<seconds/meta['seconds']<1.82:
                continue
            anchor=skill['anchor']['body']
            ref=[nn.predict(anchor,i/(len(poses)-1),ZERO) for i in range(len(poses))]
            score,aligned=warp(ref,poses)
            same=name and name in meta['labels']
            if score<(.058 if same else .019) and (closest is None or score<closest[0]):
                closest=score,key,ref,aligned
        if closest:
            _,key,ref,aligned=closest
            original=book[key]
            meta=original['observed']
            if key in changes:
                continue
            weight=1/min(8,meta['views']+1)
            poses=[blend(a,b,weight) for a,b in zip(ref,aligned)]
            seconds=meta['seconds']*(1-weight)+seconds*weight
            aliases=list(dict.fromkeys(meta['labels']+([name] if name else [])))[:6]
            sources=list(dict.fromkeys(meta['sources']+[source]))[-12:]
            views=meta['views']+1
        else:
            if len(book)>=48 and not any(v.get('observed') and not v.get('runs') for v in book.values()):
                continue
            base='dance '+(name or 'observed')+'_'+kind
            key=base
            j=1
            while key in book:
                j+=1
                key=base+'_'+str(j)
            original={}
            views,aliases,sources=1,([name] if name else []),[source]
        rows=[[i/(len(poses)-1),ZERO,q,1.] for i,q in enumerate(poses)]
        net=nn.fit(rows,None,False)
        if not net or not all(motor.valid_pose(nn.predict(net,i/80,ZERO),.66,1.34) for i in range(81)):
            continue
        meta=dict(original.get('observed',{}),kind=kind,seconds=round(max(3.,min(24.,seconds)),2),views=views,labels=aliases,sources=sources)
        skill=dict(original,observed=meta,anchor={'body':net})
        if original.get('runs'):
            # Keep the resident's practice corrections. Only adapt them if
            # the new consensus is compatible with the practiced motion.
            if not nn.faithful(original['nets']['body'],net,False):
                continue
            refined=nn.train(rows,original['nets']['body'])
            if not nn.faithful(refined,net,False):
                continue
            net=refined
        else:
            skill.update(runs=0,retries=0,cost=2.1)
        skill.update(nets={'body':net},version=original.get('version',0)+1)
        changes[key]=book[key]=skill
    return changes


def extract(ui):
    if not ui or ui.get('sensitive') or ui.get('blocked') or ui.get('package') not in TIKTOK:
        return None
    nodes=ui.get('nodes',[])
    if any(n.get('editable') and n.get('focused') for n in nodes):
        return None
    labels=[n['label'] for n in nodes if not n.get('editable')]
    controls=' '.join(labels).casefold()
    if not re.search(r'\b(for you|following|share|like video|double.tap to like|original sound|repost|add to favorites)\b',controls):
        return None
    if re.search(r'\b(edit profile|send message|post now|edit video|add comment|direct messages)\b',controls):
        return None
    captions=[n['label'] for n in nodes if 525<=n.get('y',0)<=920 and n.get('x',1000)<820 and
              not n.get('editable') and not re.match(r'^(like|comments?|share|follow|save|home|profile|friends|inbox)\b',n['label'],re.I)]
    stable=' '.join(re.sub(r'\b[\d.,]+[km]?\b','',v.casefold()) for v in captions if len(v)>5)
    # Counts are preference evidence only. Exclude them from video identity.
    engagement=[n['label'] for n in nodes if n.get('x',0)>=820 and not n.get('editable')]
    return hashlib.sha256(stable.encode()).hexdigest()[:16],captions+engagement


def offer(app,now):
    # Caller holds the same lock as the display producer. Never wait for a
    # frame, decode or run Vision on the display or agent threads.
    w=app.world
    ui=w.device.current(now)
    if w.s['paused'] or w.device.manual or w.device.await_next or not w.s.get('phoneHeld') or not w.s.get('silk'):
        return None
    meta=extract(ui)
    if not meta or now-app.screen_at>.9:
        return None
    frame=app.display(now)
    if not frame or not frame.startswith((b'\xff\xd8',b'\x89PNG')):
        return None
    return app.screen_at,frame,meta


def install_worker():
    src=Path(__file__).with_name('watch_pose.swift')
    folder=Path.home()/'.local/share/biome-room/vision'
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    binary=folder/('pose-'+hashlib.sha256(src.read_bytes()).hexdigest()[:16])
    if not binary.exists():
        with tempfile.TemporaryDirectory(dir=folder) as d:
            tmp=Path(d)/'pose'
            subprocess.run(['xcrun','swiftc','-O',str(src),'-o',str(tmp)],timeout=150,
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
            os.replace(tmp,binary)
    return binary


class Collector:
    def __init__(self,world):
        self.world=world
        self.clear()

    def clear(self):
        self.seq=[]
        self.details=[]
        self.scenes=[]
        self.lines=[]
        self.source=self.heading=None

    def close(self):
        seq,lines,source=self.seq,self.lines,self.source
        details,scenes=self.details,self.scenes
        self.clear()
        if len(details)<7:
            return
        w=self.world
        with w.lock:
            book=dict(w.s.get('motorSkills',{}))
            versions={k:v.get('version') for k,v in book.items()}
            session=w.s
        changes=learn(book,seq,lines,source)
        imitation.decorate(book,changes,details,lines,source,label(lines),scenes)
        if not changes and not scenes:
            return
        with w.lock,w.db:
            if session is not w.s:
                return
            if scenes:
                imitation.remember(w.s,source,scenes,lines,label(lines))
            current=w.s.setdefault('motorSkills',{})
            active=((w.s.get('activity') or {}).get('motor') or {}).get('name')
            for k,v in changes.items():
                if k==active or current.get(k,{}).get('version')!=versions.get(k):
                    continue
                if k not in current and (len(current)>=48 or sum('observed' in x for x in current.values())>=32):
                    candidates=[name for name,x in current.items() if x.get('observed') and not x.get('runs')
                                and name!=active and name not in changes and name in versions
                                and versions[name]==x.get('version')]
                    if not candidates:
                        continue
                    victim=min(candidates,key=lambda name:imitation.priority(current[name]))
                    if imitation.priority(current[victim])>imitation.priority(v):continue
                    del current[victim]
                current[k]=v
            w.persist()

    def put(self,stamp,meta,observation):
        source,lines=meta
        if self.details and (source!=self.source or stamp-self.details[-1][0]>1.45 or
                             stamp-self.details[0][0]>=18 or len(self.details)>=144):
            self.close()
        self.source=source
        self.details.append((stamp,imitation.controls(observation)))
        self.lines=list(dict.fromkeys(self.lines+lines+observation.get('lines',[])))[:48]
        if scene:=imitation.context(observation,lines):
            self.scenes.append(scene)
        if not observation.get('xyz') or observation.get('confidence',0)<.35:
            return
        try:
            pose,heading=retarget(observation['xyz'],self.heading)
        except (ValueError,TypeError):
            return
        if self.seq and distance(self.seq[-1][1],pose)>.32:
            self.close()
            return
        self.heading,self.source=heading,source
        self.seq.append((stamp,pose))


def watch(app):
    """Bounded latest-frame consumer. No inference or capture on unrelated screens."""
    w=app.world
    stats=app.motion_learning=dict(status='idle',frames=0,poses=0)
    collector=Collector(w)
    proc=None
    last=ocr=0
    try:
        while not app.stop.wait(.105):
            try:
                now=time.time()
                with w.lock:
                    value=offer(app,now)
                if not value or value[0]<=last:
                    if now-last>1.2:
                        collector.close()
                        stats['status']='idle'
                    if proc and now-last>45:
                        proc.kill()
                        proc.wait()
                        proc=None
                    continue
                stamp,frame,meta=value
                last=stamp
                if not proc:
                    proc=subprocess.Popen([str(install_worker())],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL)
                read=stamp-ocr>=2 or meta[0]!=collector.source
                if read:ocr=stamp
                proc.stdin.write(struct.pack('>IB',len(frame),read)+frame)
                proc.stdin.flush()
                if not select.select([proc.stdout],[],[],45)[0]:
                    raise TimeoutError()
                result=json.loads(proc.stdout.readline(65536))
                stats.update(status='observing',frames=stats['frames']+1,
                             poses=stats['poses']+int(bool(result.get('xyz'))),
                             faces=stats.get('faces',0)+int(bool(result.get('face'))),
                             hands=stats.get('hands',0)+len(result.get('hands',{})))
                collector.put(stamp,meta,result)
            except (OSError,ValueError,ArithmeticError,TypeError,KeyError,subprocess.SubprocessError) as exc:
                stats.update(status='retrying',error=type(exc).__name__)
                collector.clear()
                if proc:
                    proc.kill()
                    proc.wait()
                    proc=None
                app.stop.wait(8)
    finally:
        if proc:
            proc.kill()
            proc.wait()
