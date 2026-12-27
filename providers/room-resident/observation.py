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
from articulation import BODY_BONES
from phone_control import surface_structure
import resident_phone
import resident_sleep

IDENTITY = [0.,0.,0.,1.]
ZERO = [0.]*nn.SENSORS
DOWN = (0.,-1.,0.)
UP = (0.,1.,0.)
JOINTS = (0,8,12,20,24,32,36,44,48,56,60)
BODY_CHANNELS = tuple(BODY_BONES[i//4] for i in JOINTS)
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


def retarget(xyz,heading,*,sparse=False):
    """Apple root-relative points to the enrolled rig's local bone rotations."""
    if len(xyz)!=13 or any(not motor.vector(v,3,4) and not (sparse and v is None) for v in xyz):
        raise ValueError('invalid skeleton')
    if any(v is None for v in xyz[:4]):
        return None,heading,{}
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
    joints={'Pelvis':pelvis,'Chest':mul(inv(pelvis),chest)}
    if xyz[12] is not None:
        neck=rotate(inv(chest),rotate(view,sub(xyz[12],mix(xyz[2],xyz[3],.5))))
        joints['Neck']=align(UP,neck)
    low=0.
    for side in (0,1):
        for start,bend,end,parent,a,b in ((2,4,6,chest,.2328,.2136),(0,8,10,pelvis,.4128,.3576)):
            if xyz[bend+side] is None:continue
            names=('UpperArm','Forearm','Hand') if start==2 else ('Thigh','Shin','Foot')
            above,below,tip=(k+'LR'[side] for k in names)
            u=rotate(view,unit(sub(xyz[bend+side],xyz[start+side])))
            upper=align(DOWN,rotate(inv(parent),u))
            joints[above]=upper
            if xyz[end+side] is None:continue
            v=rotate(view,unit(sub(xyz[end+side],xyz[bend+side])))
            lower=align(DOWN,rotate(inv(mul(parent,upper)),v))
            joints[below]=lower
            # Orient the foot along the initial floor plane in stance.
            base=.072*rotate(pelvis,(1 if side==0 else -1,0,0))[1] if start==0 else .45*rotate(chest,UP)[1]
            y=base+a*u[1]+b*v[1]
            if start==0:
                joints[tip]=mul(inv(mul(mul(parent,upper),lower)),view_yaw(rotate(pelvis,(1,0,0))))
            low=min(low,base+a*u[1]-.055,y-(.067 if start==0 else .084))
    if sparse and None in xyz:
        return None,heading,{k:joints[k] for k in BODY_CHANNELS if k in joints}
    low=min(low,.56*rotate(chest,UP)[1]-.12)
    pose=[x for k in BODY_BONES for x in joints.get(k,IDENTITY)]+[0.,max(.16,-low),0.]
    if sparse:return pose,heading,{k:joints[k] for k in BODY_CHANNELS}
    return pose,heading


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
    if motion<.0015:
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


def learn(book,seq,lines,source,confidence=1.):
    """Update a private copy of the model index. No raw video or captions saved."""
    name=label(lines)
    changes={}
    for kind,poses,seconds in segments(seq):
        closest=None
        for key,skill in book.items():
            meta=skill.get('observed')
            if not meta or meta['kind']!=kind or not skill.get('nets') or not skill.get('anchor',{}).get('body'):
                continue
            if kind!='pose' and not .55<seconds/meta['seconds']<1.82:
                continue
            anchor=skill['anchor']['body']
            ref=[nn.predict(anchor,i/(len(poses)-1),ZERO) for i in range(len(poses))]
            score,aligned=warp(ref,poses)
            # A single disagreeing arm can disappear in a whole-body mean.
            if any(sum(abs(dot(a[j:j+4],b[j:j+4]))<.93 for a,b in zip(ref,aligned))>.25*len(ref)
                   for j in JOINTS):
                continue
            same=name and name in meta['labels']
            if score<(.058 if same else .019) and (closest is None or score<closest[0]):
                closest=score,key,ref,aligned
        if closest:
            _,key,ref,aligned=closest
            original=book[key]
            meta=original['observed']
            if key in changes:
                continue
            weight=confidence/(min(7,meta['views'])+confidence)
            poses=[blend(a,b,weight) for a,b in zip(ref,aligned)]
            seconds=meta['seconds']*(1-weight)+seconds*weight
            aliases=list(dict.fromkeys(meta['labels']+([name] if name else [])))
            sources=list(dict.fromkeys(meta['sources']+[source]))
            views=meta['views']+1
        else:
            base='dance '+(name or 'observed')+'_'+kind
            key=base
            j=1
            while key in book:
                j+=1
                key=base+'_'+str(j)
            original={}
            views,aliases,sources=1,([name] if name else []),[source]
        # Only compare like temporal supports. A segment cut from a longer
        # observation is not necessarily the same phase as an entire clip.
        fragment=None
        if not original and abs(seconds-(seq[-1][0]-seq[0][0]))<.01:
            fragment=_transfer(book,poses,seconds)
        rows=[[i/(len(poses)-1),ZERO,q,confidence] for i,q in enumerate(poses)]
        net=nn.fit(rows,None,False)
        if not net or not all(motor.valid_pose(nn.predict(net,i/80,ZERO),.66,1.34) for i in range(81)):
            continue
        meta=dict(original.get('observed',{}),kind=kind,seconds=round(max(3.,min(24.,seconds)),2),views=views,labels=aliases,sources=sources)
        meta['bodyChannels']=list(BODY_CHANNELS)
        if fragment:meta['fragmentPrior']=dict(skill=fragment,version=book[fragment]['version'])
        skill=dict(original,observed=meta,anchor={**original.get('anchor',{}),'body':net})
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
        skill.update(nets={**original.get('nets',{}),'body':net},version=original.get('version',0)+1)
        changes[key]=book[key]=skill
    return changes


def extract(ui):
    if not ui or ui.get('sensitive') or ui.get('blocked'):
        return None
    nodes=ui.get('nodes',[])
    if any(n.get('editable') and n.get('focused') for n in nodes):
        return None
    labels=[n['label'] for n in nodes if not n.get('editable')]
    controls=' '.join(labels).casefold()
    if ui.get('package') not in TIKTOK:
        # A play button alone does not establish voluntary media viewing.
        if (surface_structure(ui) or {}).get('surface') not in ('feed','media'):return None
    elif not re.search(r'\b(for you|following|share|like video|double.tap to like|original sound|repost|add to favorites)\b',controls):
        return None
    if re.search(r'\b(edit profile|send message|post now|edit video|add comment|direct messages)\b',controls):
        return None
    captions=[n['label'] for n in nodes if 525<=n.get('y',0)<=920 and n.get('x',1000)<820 and
              not n.get('editable') and not re.match(r'^(like|comments?|share|follow|save|home|profile|friends|inbox)\b',n['label'],re.I)]
    stable=' '.join(re.sub(r'\b[\d.,]+[km]?\b','',v.casefold()) for v in captions if len(v)>5)
    # Counts are preference evidence only. Exclude them from video identity.
    engagement=[n['label'] for n in nodes if n.get('x',0)>=820 and not n.get('editable')]
    if ui.get('package') not in TIKTOK:stable=str(ui.get('package'))+' '+stable
    return hashlib.sha256(stable.encode()).hexdigest()[:16],captions+engagement


def offer(app,now):
    # Caller holds the same lock as the display producer. Never wait for a
    # frame, decode or run Vision on the display or agent threads.
    w=app.world
    ui=w.device.current(now)
    if (w.s['paused'] or w.device.manual or w.device.await_next or resident_sleep.asleep(w,now)
            or not resident_phone.held(w.s) or not w.s.get('silk')):
        return None
    if not ui:return None
    if w.device.session_managed and ui.get('device')=='play':
        if (not w.device.live_observation() or app.screen_view!=ui.get('view')
                or app.screen_at!=ui.get('observedAt')):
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


def _probability(value):
    return float(value) if type(value) in (int,float) and 0<=value<=1 else 0.


def _detail(obs):
    """Face shape and finger angles are estimates from projected landmarks."""
    values=imitation.controls(obs)
    scores=obs.get('handConfidence',{})
    confidence={side:min(map(_probability,points.values()),default=0.)
                for side,points in scores.items()}
    face=_probability(obs.get('faceConfidence',.5))
    quality={k:confidence.get(k.split('.')[0][-1],.5) if '.' in k else face for k in values}
    return {k:v for k,v in values.items() if quality[k]>=.35},quality


def _projected_proximity(obs):
    """A possible overlap has no depth, tactile, force or identity evidence."""
    for box in obs.get('objects',[]):
        if not all(type(box.get(k)) in (int,float) and 0<=box[k]<=1 for k in ('x','y','width','height')):
            continue
        for side,points in obs.get('hands',{}).items():
            tips=[(imitation.hand_key(k),x,y) for k,(x,y) in points.items()
                  if imitation.hand_key(k).endswith('tip')]
            if not tips:continue
            gap,tip=min((math.hypot(max(0,abs(x-box['x'])-box['width']/2),
                                    max(0,abs(y-box['y'])-box['height']/2)),k) for k,x,y in tips)
            yield dict(hand=side,tip=tip,imageGap=round(gap,5),
                       possibleObject=re.sub('[^a-z_ ]','',box['tag'].lower())[:28],
                       classifierConfidence=_probability(box.get('confidence')))


def _body(obs,heading):
    xyz=obs.get('xyz') or []
    confidence=_probability(obs.get('confidence'))
    if len(xyz)!=13 or confidence<.35:return None,heading,{},0.
    scores=obs.get('jointConfidence')
    if isinstance(scores,list) and len(scores)==13:
        # Low 2D confidence must not validate a complete 3D hallucination.
        xyz=[v if _probability(q)>=.35 else None for v,q in zip(xyz,scores)]
        confidence=min(confidence,min((_probability(q) for q,v in zip(scores,xyz) if v),default=0.))
    try:
        pose,heading,parts=retarget(xyz,heading,sparse=True)
    except (ValueError,TypeError):
        return None,heading,{},0.
    if not parts:
        # A cropped torso cannot define local axes. Elbow/knee bend magnitude
        # is still invariant to camera and scale, but not a signed command.
        for side in (0,1):
            for name,start,bend,end in (('elbow',2,4,6),('knee',0,8,10)):
                a,b,c=[xyz[j+side] for j in (start,bend,end)]
                if None in (a,b,c):continue
                u,v=sub(b,a),sub(c,b)
                if min(math.hypot(*u),math.hypot(*v))>.001:
                    parts[name+'BendRad'+'LR'[side]]=[math.acos(imitation.clip(dot(unit(u),unit(v)),-1,1))]
    return pose,heading,parts,confidence


def _near(track,p):
    return any(abs(p-q)<.08 for q in track['support'])


def _match_fragment(book,samples,seconds):
    candidates=[]
    for key,record in book.items():
        if not record.get('partialTracks'):continue
        meta=record['observed']
        if not .55<seconds/max(.001,meta['seconds'])<1.82:continue
        errors=[]
        dynamic=False
        compatible=True
        for k in samples.keys() & record['partialTracks'].keys():
            track=record['partialTracks'][k]
            shared=[(p,v) for p,_,v,_ in samples[k] if _near(track,p)]
            if len(shared)<4:continue
            residual=[]
            for p,v in shared:
                estimate=nn.predict(track['net'],p,ZERO)
                if len(v)==4:
                    if math.hypot(*estimate)<.5:continue
                    estimate=unit(estimate)
                    if dot(estimate,v)<0:estimate=[-x for x in estimate]
                residual.append(math.dist(estimate,v))
                dynamic|=min(math.dist(v,shared[0][1]),math.dist(v,[-x for x in shared[0][1]])
                              if len(v)==4 else math.inf)>.15
            # Allow isolated outliers but not a consistently different limb.
            if residual and sum(e>.23 for e in residual)>.2*len(residual):
                compatible=False
                break
            errors.extend(residual)
        # Require a changing common feature. Shared rest channels or a label
        # cannot distinguish unrelated variants that happen to start alike.
        if compatible and dynamic and errors and sum(errors)/len(errors)<.10:
            candidates.append((sum(errors)/len(errors),key))
    return candidates[0][1] if len(candidates)==1 else None


def _transfer(book,poses,seconds):
    """A distinct corroborating view can use only supported fragment channels."""
    samples={k:[(i/(len(poses)-1),ZERO,q[j:j+4],1.) for i,q in enumerate(poses)]
             for j,k in zip(JOINTS,BODY_CHANNELS)}
    key=_match_fragment(book,samples,seconds)
    if key:
        for j,k in zip(JOINTS,BODY_CHANNELS):
            track=book[key]['partialTracks'].get(k)
            if not track:continue
            for pose,(p,_,q,_) in zip(poses,samples[k]):
                if not _near(track,p):continue
                v=nn.predict(track['net'],p,ZERO)
                if math.hypot(*v)<.5:continue
                v=unit(v)
                if dot(v,q)<0:v=[-x for x in v]
                if math.dist(q,v)<.23:pose[j:j+4]=unit(mix(q,v,.25))
    return key


def _fragment(book,rows,seconds,name,source):
    """Fit only visible controls. Do not give an incomplete prior a decoder."""
    samples={}
    for p,values,quality in rows:
        for k,v in values.items():
            samples.setdefault(k,[]).append([p,ZERO,v,quality[k]])
    if not samples:return {}
    key=_match_fragment(book,samples,seconds)
    record=book[key] if key else {}
    tracks=dict(record.get('partialTracks',{}))
    for k,observed in samples.items():
        prior=tracks.get(k,{})
        if len(observed[0][2])==4:
            ref=(nn.predict(prior['net'],observed[0][0],ZERO) if prior else observed[0][2])
            for row in observed:
                if dot(ref,row[2])<0:row[2]=[-x for x in row[2]]
                ref=row[2]
        tracks[k]=dict(net=nn.train(observed,prior.get('net')),samples=prior.get('samples',0)+len(observed),
                       support=sorted(set(prior.get('support',[]))|{round(row[0],3) for row in observed}))
    meta=record.get('observed',{})
    labels=list(dict.fromkeys(meta.get('labels',[])+([name] if name else [])))
    sources=list(dict.fromkeys(meta.get('sources',[])+[source]))
    if not key:
        key='fragment '+hashlib.sha256(json.dumps([source,rows],sort_keys=True).encode()).hexdigest()[:24]
        if key in book:return {}
    return {key:dict(version=record.get('version',0)+1,runs=0,partialTracks=tracks,
                     observed=dict(kind='fragment',seconds=seconds,views=meta.get('views',0)+1,
                                   labels=labels,sources=sources,bodyChannels=[]))}


class Collector:
    def __init__(self,world):
        self.world=world
        self.clear()

    def clear(self):
        self.seq=[]
        self.details=[]
        self.evidence=[]
        self.scenes=[]
        self.lines=[]
        self.source=self.heading=None

    def close(self):
        seq,lines,source=self.seq,self.lines,self.source
        details,scenes,evidence=self.details,self.scenes,self.evidence
        heading=self.heading
        self.clear()
        if not details:return
        w=self.world
        first=details[0][0]
        span=details[-1][0]-first
        name=label(lines)
        kinds={'fragment'}
        if seq:kinds.update(('move','pose','routine'))
        if any(f for t,f in details):kinds.update(('gesture','expression'))
        if not scenes and not any(r['body'] for r in evidence) and len(kinds)==1:return
        with w.lock:
            session=w.s
            rig=session.get('motionRig')
            catalog=session.get('motorSkills',{})
            book=(catalog.observation_candidates(kinds,name,span)
                  if hasattr(catalog,'observation_candidates') else dict(catalog))
            book={k:v for k,v in book.items() if not (rig and v.get('motionRig') and v['motionRig']!=rig)}
            versions={k:v.get('version') for k,v in book.items()}
        # Reject dense alignment over a long occlusion or mismatched endpoints.
        if seq and (seq[0][0]-first>span*.15 or details[-1][0]-seq[-1][0]>span*.15 or
                    any(b[0]-a[0]>span*.28 for a,b in zip(seq,seq[1:]))):
            seq=[]
        body_scores=[r['bodyScore'] for r in evidence if r['full']]
        changes=learn(book,seq,lines,source,sum(body_scores)/len(body_scores)) if seq else {}
        if len(details)>=7:
            imitation.decorate(book,changes,details,lines,source,name,scenes,[r['quality'] for r in evidence])
        # Fragment weights are indexed separately and never authorize execution.
        body_fit=any(s['observed']['bodyChannels'] for s in changes.values())
        detail_fit=set().union(*(s['observed'].get('detailSupport',{}) for s in changes.values()))
        rows=[]
        for (t,controls),r in zip(details,evidence):
            values={} if body_fit else dict(r['body'])
            quality={k:r['bodyScore'] for k in values}
            for k in controls.keys()-detail_fit:
                values[k]=[controls[k]]
                quality[k]=r['quality'][k]
            if values:rows.append(((t-first)/max(.001,span),values,quality))
        if rows:
            changes.update(_fragment(book,rows,span,name,source))
        if not changes and not scenes:return
        # Each catalog revision retains its source-specific mask. Numeric
        # signatures identify evidence, not unique people or camera angles.
        channels=sorted({k for r in evidence for k in r['body']}|{k for t,f in details for k in f})
        masks=[format(sum(1<<i for i,k in enumerate(channels) if k in r['body'] or k in f),'x')
               for (t,f),r in zip(details,evidence)]
        observed_times=[round(t-first,4) for t,f in details]
        contacts=[dict(item,seconds=observed_times[i]) for i,r in enumerate(evidence) for item in r['objects']]
        digest=hashlib.sha256(json.dumps([source,observed_times,evidence,[f for _,f in details]],
                                          sort_keys=True,allow_nan=False).encode()).hexdigest()
        provenance=dict(schema=1,sourceSignature=source,observationId=digest,capturedAt=first,
                        coordinates='Vision motion estimates, initial yaw removed, local xyzw; head rad, normalized controls',
                        cameraYawRad=heading,seconds=observed_times,channels=channels,visibilityHex=masks,
                        bodyConfidence=[r['bodyScore'] if r['body'] else None for r in evidence],
                        detailConfidence=[min((r['quality'][k] for k in f),default=None)
                                          for (_,f),r in zip(details,evidence)],
                        confidenceMeaning='Landmark estimates only. Missing legacy detail scores use weight 0.5.',
                        corroborated2D=sum(r['corroborated'] for r in evidence),
                        uncertainty=['depth and axial twist','world travel','floor and support','body proportions'],
                        projectedProximity=contacts,physicalContact='unknown')
        scores=body_scores+[r['quality'][k] for (t,f),r in zip(details,evidence) for k in f]
        if not scores:scores=[r['bodyScore'] for r in evidence if r['body']]
        for skill in changes.values():
            if rig:skill['motionRig']=rig
            skill['observed'].update(latestObservation=provenance,
                                     confidence=round(sum(scores)/len(scores),4) if scores else None,
                                     coverage=dict(frames=len(details),completeBody=len(body_scores),
                                                   visibleChannels=len(channels),contact='unknown'))
        with w.lock,w.db:
            if session is not w.s or rig!=w.s.get('motionRig'):return
            if scenes:
                imitation.remember(w.s,source,scenes,lines,name)
            current=w.s.setdefault('motorSkills',{})
            activity=w.s.get('activity') or {}
            active=(activity.get('motor') or {}).get('name')
            selected=(activity.get('learnedMotion') or {}).get('label')
            for k,v in changes.items():
                if k not in versions and k in current:
                    # The shortlist is not the namespace. Never overwrite a
                    # non-candidate with a coincidentally identical title.
                    base=k+'_'+digest[:12]
                    k=base
                    suffix=1
                    while k in current or k in changes:
                        suffix+=1
                        k=base+'_'+str(suffix)
                elif k in versions and current.get(k,{}).get('version')!=versions[k]:
                    continue
                if k==active or (selected and k=='dance '+selected):continue
                current[k]=v
            w.persist()

    def put(self,stamp,meta,observation):
        source,lines=meta
        if self.details and (source!=self.source or stamp-self.details[-1][0]>1.45 or
                             stamp-self.details[0][0]>=18 or len(self.details)>=144):
            self.close()
        if self.details and stamp<=self.details[-1][0]:return
        if observation.get('ambiguousSubject'):
            # No correspondence of largest face, hands and 3D subject.
            self.close()
            return
        pose,heading,parts,score=_body(observation,self.heading)
        if pose and self.seq and distance(self.seq[-1][1],pose)>.32:
            self.close()
            pose,heading,parts,score=_body(observation,None)
        self.source=source
        self.heading=heading
        controls,quality=_detail(observation)
        self.details.append((stamp,controls))
        self.evidence.append(dict(body=parts,bodyScore=score,full=bool(pose),quality=quality,
                                  corroborated=bool(parts and observation.get('jointConfidence')),
                                  objects=list(_projected_proximity(observation))))
        self.lines=list(dict.fromkeys(self.lines+lines+observation.get('lines',[])))[:48]
        if scene:=imitation.context(observation,lines):
            self.scenes.append(scene)
        if pose:self.seq.append((stamp,pose))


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
