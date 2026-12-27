"""Sparse visual controls, labelled skill priors and supervised practice."""
import base64
import math
import re
from collections import Counter
import motor_net as nn
from performance import AXES
from room_style import CHANNELS, LIP_FIELDS, SIGNED

ZERO=[0.]*nn.SENSORS
DIGITS=('Thumb','Index','Middle','Ring','Little')
FACE=CHANNELS+LIP_FIELDS
LIMITS={f'{d}{s}.{i}':hi for d in DIGITS for s in 'LR'
        for i,hi in enumerate((40,45) if d=='Thumb' else (60,80,55,22))}
LIMITS.update({k:1 for k in FACE+('head_pitch','head_roll','head_yaw')})


def clip(x,lo=0,hi=1):
    return min(hi,max(lo,x))


def bounds(pts):
    xs,ys=zip(*pts)
    return min(xs),min(ys),max(xs)-min(xs),max(ys)-min(ys)


def hand_key(raw):
    if raw.startswith('VNHLK'):
        short=raw[5:]
        if short=='WRI':return 'wrist'
        return dict(T='thumb',I='index',M='middle',R='ring',P='little').get(short[:1],'')+short[1:].lower()
    return re.sub('[^a-z]','',raw.lower()).replace('pinky','little')


def controls(obs):
    f=obs.get('face',{})
    # Vision uses independent axes normalized to the enclosing image. The
    # worker has already applied the face-box ratio, not the pixel aspect.
    if obs.get('box') and obs.get('aspect'):
        f={k:[[x,y*obs['aspect']] for x,y in region] for k,region in f.items()}
    out={}
    if f.get('outer') and f.get('inner'):
        x,y,w,h=bounds(f['outer'])
        opening=bounds(f['inner'])[3]
        if w>.08:
            out.update(jawOpen=opening/.22,lipPart=opening/.10,lipSeal=1-opening/.035,
                       pucker=(.32-w)/.15,funnel=(h-w*.35)/.15,press=(.09-h)/.06,
                       upperLip=(h-.1)/.14,lowerLip=(h-.1)/.14)
            for s,pt in [('R',min(f['outer'])),('L',max(f['outer']))]:
                lift=(pt[1]-y-h*.45)/.07
                out['smile'+s]=lift
                out['frown'+s]=-lift
                out['stretch'+s]=(w-.35)/.17
                out['dimple'+s]=lift*.5
    for s in 'LR':
        if not f.get('eye'+s):
            continue
        x,y,w,h=bounds(f['eye'+s])
        if w<.04:continue
        aperture=h/w
        out['blink'+s]=(.21-aperture)/.14
        out['wide'+s]=(aperture-.36)/.21
        out['squint'+s]=(.31-aperture)/.18
        if 'smile'+s in out:
            out['cheekRaise'+s]=max(0,out['smile'+s])*.55
        if f.get('brow'+s):
            rise=(bounds(f['brow'+s])[1]-y)/w
            out['browUp'+s]=(rise-.55)/.32
            out['browDown'+s]=(.48-rise)/.26
        if f.get('pupil'+s) and aperture>.19:
            u,v=f['pupil'+s][0]
            out['offset'+s+'X']=(u-x-w*.5)/(.29*w)
            out['offset'+s+'Y']=(v-y-h*.5)/(.5*h)
    if obs.get('angles'):
        pitch,yaw,roll=obs['angles']
        for axis,(name,v) in enumerate(zip(('pitch','yaw','roll'),(pitch,yaw,roll))):
            if type(v) in (float,int) and math.isfinite(v):
                _,lo,hi=AXES['Head'][axis]
                out['head_'+name]=clip(v,math.radians(lo),math.radians(hi))
    for s,raw in obs.get('hands',{}).items():
        pts={hand_key(k):(x,y*obs.get('aspect',1))
             for k,(x,y) in raw.items()}
        for d in DIGITS:
            chain=['wrist']+[d.lower()+j for j in (('cmc','mp','ip','tip') if d=='Thumb' else ('mcp','pip','dip','tip'))]
            for i in range(1 if d=='Thumb' else 0,3):
                a,b,c=[pts.get(k) for k in chain[i:i+3]]
                if None in (a,b,c):continue
                u,v=math.dist(a,b),math.dist(b,c)
                if min(u,v)<.004:continue
                bend=math.degrees(math.acos(clip((math.dist(a,c)**2-u*u-v*v)/(2*u*v),-1,1)))
                key=f'{d}{s}.{i-int(d=="Thumb")}'
                out[key]=min(bend,AXES[d+s][i-int(d=='Thumb')][2])/LIMITS[key]
            wrist=pts.get('wrist')
            if d!='Thumb' and wrist and 'middlemcp' in pts and chain[1] in pts:
                def direction(p):return math.atan2(p[1]-wrist[1],p[0]-wrist[0])
                diff=direction(pts[chain[1]])-direction(pts['middlemcp'])
                _,lo,hi=AXES[d+s][3]
                out[f'{d}{s}.3']=clip(math.sin(diff)*2*(1 if s=='L' else -1),lo/22,hi/22)
    return {k:round(clip(v,-1 if k in SIGNED or k.startswith('head_') or k.endswith('.3') else 0),4)
            for k,v in out.items() if k in LIMITS and math.isfinite(v)}


def popularity(lines):
    counts=[]
    for line in lines:
        line=re.sub(r'(?i)\blike video[ .,]*','likes ',line)
        for m in re.finditer(r'(?i)(?:\b(likes?|views?|shares?|reposts?)\s*[:,]?\s*)?([0-9][0-9,]*(?:\.\d+)?)\s*([kmb])?(?:\s*(likes?|views?|shares?|reposts?)\b)?',line):
            if not (m[1] or m[4]):continue
            n=float(m[2].replace(',',''))*{'k':1e3,'m':1e6,'b':1e9,'':1}[(m[3] or '').lower()]
            counts.append(round(clip(math.log10(1+n)/8),3))
    return max(counts,default=None)


def context(obs,lines):
    """Approximate spatial descriptors. Do not retain grid pixels, text or faces."""
    scene={}
    for i,box in enumerate(obs.get('regions',[])[:3]):
        x,y,w,h=box
        scene['salient'+str(i)]=['left' if x<.35 else 'right' if x>.65 else 'center',
                                  'low' if y<.35 else 'high' if y>.65 else 'middle']
    for item in obs.get('objects',[]):
        x,y=item['x'],item['y']
        key=re.sub('[^a-z_ ]','',item['tag'].lower())[:28]
        if key:
            scene['possible '+key]=['left' if x<.35 else 'right' if x>.65 else 'center',
                                    'low' if y<.35 else 'high' if y>.65 else 'middle']
    tags=[re.sub('[^a-z_ ]','',v.lower())[:34] for v in obs.get('labels',[])]
    words=' '.join(lines+tags).lower().replace('_',' ')
    cues=re.findall(r'\b(?:braids?|bun|ponytail|bob|bangs|curls?|waves|updo|loose hair|tucked|layered|off shoulder|sleeveless|belted|cropped|oversized|eyeliner|lipstick|blush|mascara|eyeshadow|foundation)\b',words)
    if tags or cues:scene['clues']=list(dict.fromkeys(cues+tags))[:8]
    if obs.get('grid') and obs.get('box'):
        buf=base64.b64decode(obs['grid'])
        if len(buf)!=8640:return scene
        x,y,w,h=obs['box']
        def sample(u,v):
            px,py=x+u*w,1-y-v*h
            if not (0<=px<1 and 0<=py<1):return None
            i=4*(int(py*60)*36+int(px*36))
            return '#'+buf[i:i+3].hex()
        for k,u,v in [('hair',.5,1.07),('upper',.5,-.65),('waist',.5,-1.85),('lower',.5,-2.6)]:
            if color:=sample(u,v):scene[k]=color
        if w>.27:
            for k,region in [('lips','outer'),('shadow','eyeL'),('brows','browL')]:
                if obs.get('face',{}).get(region):
                    a,b,c,d=bounds(obs['face'][region])
                    if color:=sample(a+c/2,(b+d*.85)*w/h):scene[k]=color
            if color:=sample(.78,.39):scene['blush']=color
    return scene


def priority(skill):
    meta=skill.get('observed',{})
    return math.log1p(meta.get('views',0))+.8*(meta.get('popularity') or 0)


def infer(skill,p,sensors):
    model=skill.get('detail')
    if not model:return {}
    return {k:round(clip(v,-1 if k in SIGNED or k.startswith('head_') or k.endswith('.3') else 0),4)
            for k,v in zip(model['keys'],nn.predict(model['net'],p,sensors))}


def _fit_columns(frames,keys,qualities,oldkeys,previous,*,views=1,sensors=None):
    """Fit output columns on their own visible rows with a common RBF basis.

    A sparse landmark is not a measurement of zero. Existing unsupported
    columns (including their sensor coefficients) survive a different view.
    """
    before=nn.decode(previous['weights'],len(oldkeys)) if previous else []
    width=previous['width'] if previous else max(12,min(48,round(len(frames)*.78)))
    channels=list(dict.fromkeys(oldkeys+keys))
    weights=[list(row)+[0.]*(len(channels)-len(oldkeys)) for row in before] if previous else [
        [0.]*len(channels) for _ in range(width+nn.SENSORS)]
    groups={}
    for k in keys:
        mask=tuple((i,q.get(k,1.)) for i,((p,f),q) in enumerate(zip(frames,qualities)) if k in f)
        groups.setdefault((k in oldkeys,mask),[]).append(k)
    for (known,mask),names in groups.items():
        idx=[channels.index(k) for k in names]
        prior=None
        if known:
            prior=dict(width=width,size=len(idx),weights=nn.encode([[row[j] for j in idx] for row in before]))
        rows=[]
        for i,confidence in mask:
            p,values=frames[i]
            target=[values[k] for k in names]
            if prior and views>1:
                target=[a+(b-a)/min(8,views) for a,b in zip(nn.predict(prior,p,ZERO),target)]
            rows.append([p,sensors[i] if sensors else ZERO,target,confidence])
        fitted=nn.train(rows,prior,width=width)
        for row,estimates in zip(weights,nn.decode(fitted['weights'],len(names))):
            for j,v in zip(idx,estimates):
                row[j]=v
    return channels,dict(width=width,size=len(channels),weights=nn.encode(weights))


def _masked_detail(frames,keys,qualities,old,views):
    previous=(old or {}).get('anchor') or (old or {}).get('net')
    oldkeys=(old or {}).get('keys',[])
    channels,anchor=_fit_columns(frames,keys,qualities,oldkeys,previous,views=views)
    net=anchor
    if old and old.get('practices'):
        # New vision changes the reference, not the already learned residual.
        weights=[list(a) for a in nn.decode(anchor['weights'],len(channels))]
        before=nn.decode(previous['weights'],len(oldkeys))
        practiced=nn.decode(old['net']['weights'],len(oldkeys))
        for row,a,b in zip(weights,practiced,before):
            for j in range(len(oldkeys)):
                row[j]+=a[j]-b[j]
        net=dict(anchor,weights=nn.encode(weights))
    return dict(old or {},keys=channels,anchor=anchor,net=net)


def decorate(book,changes,frames,lines,source,name,scenes,qualities=None):
    """Train independent detail tracks, also synchronized with whole sequences."""
    if not frames:return
    span=frames[-1][0]-frames[0][0]
    if span<1.2:return
    score=popularity(lines)
    scene={}
    for field in {k for v in scenes for k in v}:
        values=[v[field] for v in scenes if field in v]
        scene[field]=max(values,key=values.count)
    frames=[((t-frames[0][0])/span,f) for t,f in frames]
    qualities=qualities or [{} for _ in frames]
    support={}
    for k in sorted({k for p,f in frames for k in f}):
        phases=[p for p,f in frames if k in f]
        if (len(phases)>=max(6,len(frames)*.45) and phases[0]<=.2 and phases[-1]>=.8
                and max(b-a for a,b in zip(phases,phases[1:]))<=.3):
            support[k]=len(phases)
    keys=list(support)
    if any(abs(f[k])>.18 for p,f in frames for k in keys if k in f):
        kind='expression' if any(k in FACE for k in keys) else 'gesture'
        candidates=[]
        for k,skill in book.items():
            if skill.get('observed',{}).get('kind')!=kind or 'detail' not in skill:continue
            shared=set(keys)&set(skill['detail']['keys'])
            if len(shared)<len(keys)*.65:continue
            errors=[]
            for p,target in frames:
                if shared.isdisjoint(target):continue
                detail=skill['detail']
                predicted=dict(zip(detail['keys'],nn.predict(detail.get('anchor') or detail['net'],p,ZERO)))
                errors.append(max(abs(predicted[x]-target[x]) for x in shared.intersection(target)))
            if sum(errors)/len(errors)<.22:candidates.append((sum(errors)/len(errors),k))
        key=min(candidates)[1] if candidates else None
        if key:
            skill=dict(book[key])
            meta=skill['observed'].copy()
            meta.update(views=meta['views']+1,sources=list(dict.fromkeys(meta['sources']+[source])),
                        labels=list(dict.fromkeys(meta['labels']+([name] if name else []))))
        else:
            base='dance '+(name or 'observed')+'_'+kind
            key=base
            j=1
            while key in book or key in changes:
                j+=1
                key=base+'_'+str(j)
            # Backward-compatible shape. Native playback ignores the dummy body.
            neutral=[0.,0.,0.,1.]*17+[0.,.837,0.]
            net=nn.train([[i/23,ZERO,neutral,1.] for i in range(24)])
            skill=dict(nets={'body':net},anchor={'body':net},runs=0,retries=0,cost=2.1)
            meta=dict(kind=kind,views=1,sources=[source],labels=[name] if name else [],seconds=round(max(3.,span),2))
        meta.update(bodyChannels=[],bodyPrior='neutral compatibility placeholder')
        skill.update(observed=meta,version=skill.get('version',0)+1)
        changes[key]=skill
    for key,skill in changes.items():
        meta=skill['observed']
        if scene:meta['context']=scene
        if score is not None:meta['popularity']=max(score,meta.get('popularity',0))
        if not keys or meta['kind'] in ('move','pose') and span>=4.5 and meta['seconds']<span*.9:continue
        old=skill.get('detail')
        skill['detail']=_masked_detail(frames,keys,qualities,old,meta['views'])
        meta['detailSupport']=support


def feedback(m,skill,measured,phase,quality):
    if 'detail' not in skill or not isinstance(measured,dict):return
    predicted=infer(skill,phase,m['sensors'])
    anchor=nn.predict(skill['detail']['anchor'],phase,ZERO)
    target={}
    losses=[]
    for k,goal in zip(skill['detail']['keys'],anchor):
        v=measured.get(k)
        if type(v) in (float,int) and abs(v)<=1.01:
            losses.append((v-goal)**2)
            target[k]=predicted[k]+.4*clip(goal-v,-.25,.25)
    if losses:
        rows=m.setdefault('controlRows',{})
        rows[str(int(phase*64))]=[phase,m['sensors'],target,quality]
        m.setdefault('controlLoss',[]).append(sum(losses)/len(losses))


def refine(m,skill):
    # Pre-mask in-flight rows cannot distinguish measured and copied values.
    rows=sorted((r for r in m.get('controlRows',{}).values() if isinstance(r[2],dict)),key=lambda r:r[0])
    if len(rows)<10 or rows[0][0]>.15 or rows[-1][0]<.85:return
    d=skill['detail']
    loss=sum(m['controlLoss'])/len(m['controlLoss'])
    if loss>d.get('loss',1)*1.2+.002:return
    support={}
    for k in d['keys']:
        phases=[p for p,_,target,_ in rows if k in target]
        if len(phases)>=10 and phases[0]<=.15 and phases[-1]>=.85:support[k]=len(phases)
    if not support:return
    _,net=_fit_columns([(p,target) for p,_,target,_ in rows],list(support),
                       [dict.fromkeys(target,q) for _,_,target,q in rows],d['keys'],d['net'],
                       sensors=[s for _,s,_,_ in rows])
    for i in range(30):
        a,b=[nn.predict(n,i/29,ZERO) for n in (net,d['anchor'])]
        if max(abs(x-y) for x,y in zip(a,b))>.26:return
    skill['detail']=dict(d,net=net,loss=round(loss,6),practices=d.get('practices',0)+1,practiceSupport=support)


def remember(s,source,scenes,lines,name):
    # Recurring features are hypotheses. A region and a tag are not a
    # verified object bounding box. Keep the two kinds of evidence separate.
    book=s.setdefault('visualNotes',{})
    k=name or source
    entry=book.setdefault(k,dict(views=0,features={},examples=[]))
    entry['views']+=1
    entry['popularity']=max(popularity(lines) or 0,entry.get('popularity',0))
    seen=set()
    for scene in scenes:
        for field,value in scene.items():
            if field=='clues':
                seen.update('cue '+v for v in value if v)
            elif field.startswith('possible '):
                seen.add(field+' '+' '.join(value))
            elif field.startswith('salient'):
                seen.add('region '+' '.join(value))
            else:
                seen.add(field+' '+value)
    for feature in sorted(seen):
        counter=entry['features']
        counter[feature]=counter.get(feature,0)+1
    entry['features']=dict(Counter(entry['features']).most_common(36))
    if scenes[-1] not in entry['examples']:
        entry['examples']=(entry['examples']+[scenes[-1]])[-2:]
    if len(book)>40:del book[min(book,key=lambda x:book[x]['views']+book[x]['popularity'])]


def recall(s):
    records=s.get('visualNotes',{})
    return [dict(label=k,observations=e['views'],interest=e['popularity'],
                 cues=list(e['features'])[:9],latest=e['examples'][-1])
            for k,e in sorted(records.items(),key=lambda x:x[1]['popularity']+.2*math.log1p(x[1]['views']),reverse=True)[:5]]
