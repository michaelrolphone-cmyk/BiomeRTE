"""Renderer feedback for rigid handling. Plans predict, solved pads authorize.

At closure wait for measured opposition. Advance one existing 120 Hz solver
output interval at a time under load, with no catch-up across stale frames.
Keep the room clock moving while a physical boundary waits for observation.
"""
import math
from copy import deepcopy
import grasp
import room_paths


def _parts(a):
    return a.get('phases') or [{'motion':a}]


def _window(part):
    k=part['action'];d=part['duration']
    if 'grasp' in part:
        track=part['grasp'];rows=track['samples']
        closed=[i for i,r in enumerate(rows) if r[14]==1. and r[16]>0]
        if closed:
            dt=d/(len(rows)-1)
            return closed[0]*dt,closed[-1]*dt,track['id']
    if k in ('open_closet','close_closet'):return .18*d,.80*d,'closet-handle'
    if k=='switch_lamp':return .5*d,.5*d,'switch'
    if k=='ring_light':
        if part['target']=='move':return 1.,d-1.,'mast'
        if part['target'] in ('mount','unmount'):return 1.1,d-1.1,'cradle'


def _select(a,index):
    c=a['rigidContact']
    offset=0.
    for i,phase in enumerate(_parts(a)):
        part=phase['motion']
        window=_window(part) if i>=index else None
        if window:
            start,end,key=window
            if i and not start:
                # Resolve exact joins to the newly started segment even after
                # addition to an absolute IEEE-754 wall-clock timestamp.
                start=math.ulp(a['start']+offset)
            if end==part['duration'] and i+1<len(_parts(a)):
                end-=math.ulp(a['start']+offset+end)
            c.update(index=i,key=key,offset=offset,until=offset+start,
                     end=offset+end,confirmed=False)
            return
        offset+=part['duration']
    c.pop('until',None)


def prepare(a):
    a['rigidContact']=dict(serial=0,accepted=0)
    _select(a,0)
    if 'until' not in a['rigidContact']:a.pop('rigidContact')


def limit(a,now):
    end=(a.get('rigidContact') or {}).get('until')
    return min(now,a['start']+end) if end is not None else now


def tick(a,now):
    c=a['rigidContact']
    if c.get('failure'):return c['failure']
    if 'until' not in c:return
    bound=a['start']+c['until']
    if now>=bound:
        a['start']=now-c['until']
        # Match the existing native dressing feedback timeout.
        if now-c.setdefault('waitingSince',bound)>45:
            c['failure']='No current hand measurement at '+c['key']
            return c['failure']


def _ticket(a,c):
    return f"{a['id']}/{c['index']}/{c['serial']}"


def project(frame,a,at):
    c=a['rigidContact']
    if 'until' not in c:return
    elapsed=at-a['start']
    if elapsed+1e-6>=c['until']:frame['gripPhaseId']=_ticket(a,c)
    if elapsed+1e-6<c['offset']:return
    grip=frame.get('grip')
    if grip and (not c['confirmed'] or c.get('failure')):
        # Fingers approach without claiming support or exciting bristles.
        grip['contact']=False
        for h in grip['hands']:h['force']=0.
    if c['key']=='cradle' and 'gripPhaseId' in frame:
        phase=_parts(a)[c['index']]['motion']
        frame['ringLight']['mounted']=phase['target']=='unmount' and not c['confirmed']
        frame['phoneHeld']=not frame['ringLight']['mounted']


def _vec(p,n=3):
    return isinstance(p,list) and len(p)==n and all(type(x) in (float,int) and math.isfinite(x) for x in p)


def _phone_local(p,pose):
    # Inverse of the solved handset mesh rotation, in Three.js xyzw order.
    x,y,z,w=pose['rotation']
    a,b,c=[v-u for v,u in zip(p,pose['position'])]
    u,v,t=2*(y*c-z*b),2*(z*a-x*c),2*(x*b-y*a)
    return [a-w*u+y*t-z*v,b-w*v+z*u-x*t,c-w*t+x*v-y*u]


def _dot(a,b):
    return sum(x*y for x,y in zip(a,b))


def _box_distance(point,half):
    return math.hypot(*(max(0,abs(v)-r) for v,r in zip(point,half)))


def _fixture(frame,key,local):
    return grasp.tool_point(key,grasp.pose(frame,key),local)


def door(frame):
    # Match the rod geometry and travel of the actual wardrobe door.
    d=frame['action']=='open_closet'
    start=frame.get('closetSlide',float(frame['closetOpen']))
    t=frame['progress'];f=grasp._ease((t-.18)/.62)
    amount=start+(float(d)-start)*f
    frame['closetSlide']=amount
    center=_fixture(frame,'closet',[.815*amount,-.063,.354])
    axis=grasp.rotate_local([1.,0.,0.],grasp.pose(frame,'closet')[3])
    w=grasp._ease((t-.01)/.17)*grasp._ease((.99-t)/.19)
    def pad(sign,y):
        return [center[i]+sign*(.020+.017*(1-w))*axis[i]+(y if i==1 else 0.) for i in range(3)]
    h=dict(side=-1,axis=axis,center=center,thumb=pad(1,.02),
           fingers=[pad(-1,.015*(1.5-i)) for i in range(4)],weight=w,close=w)
    frame['grip']=dict(id='closet-handle',hands=[h],contact=w==1.)


def _switch(frame,record):
    center=_fixture(frame,'vanity',[-.69,.422,.218])
    side='right' if frame['phoneHeld'] else 'left'
    probes=record['tactile'].get('hands',{}).get(side,{}).get('probes',[])
    yaw=grasp.pose(frame,'vanity')[3]
    nearest=min((_box_distance(grasp.rotate_local([x-y for x,y in zip(p['probeCenter'],center)],-yaw),
                               [.023,.0125,.0285])-p['radiusM'] for p in probes if p.get('tip')),default=None)
    obstruction=room_paths.measure_obstruction(frame,record['positions'],side,center,('vanity',))
    return dict(hand=side,surfaceCenter=center,gapM=nearest,obstruction=obstruction,
                opposed=nearest is not None and nearest<=0 and not obstruction)


def swept_blocker(frame,key,start,end,exclude):
    """Sweep the moving item's core and exterior in room coordinates.

    A turn can obstruct a corner even while its centre remains clear.
    Pre-existing overlap (e.g. a drawer seated in its cabinet) is not a
    new collision. No unrelated volume is removed for a support transfer.
    """
    boxes=list(room_paths._reach_boxes(frame,exclude))
    half=[r/2 for r in grasp.OBJECTS[key]['size']]
    def point(p,local):
        return grasp.tool_point(key,p,local,p[4] if len(p)>4 else 0.)
    for x in (-1,0,1):
        for y in (-1,0,1):
            for z in (-1,0,1):
                local=[v*r for v,r in zip((x,y,z),half)]
                previous=point(start,local);current=point(end,local)
                radius=min(half) if x==y==z==0 else 0.
                # The catalogue carries micrometre-quantized poses.
                if current[1]<radius-1e-6 and current[1]<previous[1]-1e-6:return 'floor'
                if current[1]>grasp.ROOM_TOP-radius or abs(current[0])+radius>grasp.ROOM_HALF_X or abs(current[2])+radius>grasp.ROOM_HALF_Z:
                    return 'room boundary'
                previous[1]=max(radius,previous[1]);current[1]=max(radius,current[1])
                blocked=room_paths._barrier(boxes,previous,current,radius)
                if blocked and room_paths._barrier(boxes,previous,previous,radius)!=blocked:return blocked
    return None


def _transfer_obstruction(frame,track,c):
    dt=6*grasp.DT
    i=round((c['until']-c['offset'])/dt)
    row=track['samples'][i+1]
    end=row[8:12]
    key=track['id']
    if key=='brush' or 'tool' in grasp.OBJECTS[key]:end.append(row[13])
    moving={key:end,**grasp._transport(end,track['src'],track['linked'])}
    for item,p in moving.items():
        obstruction=swept_blocker(frame,item,frame['objects'][item],p,moving)
        if obstruction:return obstruction


def _side(key,hand,frame,data,record):
    side='left' if hand['side']==1 else 'right'
    result=dict(hand=side,opposed=False)
    pads=(data.get('rigidPads') or {}).get(side) or {}
    probes=(record.get('tactile',{}).get('hands',{}).get(side) or {}).get('probes',[])
    tips=[p for p in probes if p.get('tip') and p['radiusM']>0]
    if not tips or not isinstance(pads,dict) or not all(_vec(pads.get(k)) for k in ('thumb','index')):return result
    # Match each solved anatomical pad to its own tip sphere. A command
    # target or a nearby wrist does not supply a contact measurement.
    pair=[min(tips,key=lambda p:math.dist(pads[k],p['probeCenter'])) for k in ('thumb','index')]
    if pair[0]['probe']==pair[1]['probe'] or pair[0].get('region')==pair[1].get('region'):return result
    points=[p['probeCenter'] for p in pair]
    radii=[p['radiusM'] for p in pair]
    result.update(thumb=points[0],index=points[1],apertureM=math.dist(*points))
    target=[(a+b)*.5 for a,b in zip(*points)]
    exclude={'mast':('ringLight',),'cradle':('ringLight','phone'),'closet-handle':('closet',)}.get(key,(key,))
    if key in grasp.OBJECTS:
        exclude+=tuple(grasp.supported(frame,key))
    positions=record.get('positions') or {}
    if not all(positions.get(k+side[0].upper()) for k in ('Hand','Forearm','UpperArm')):return result
    obstruction=room_paths.measure_obstruction(frame,positions,side,target,exclude)
    if obstruction:
        result['obstruction']=obstruction
        return result
    if key in ('phone','cradle'):
        pose=data.get('phonePose') or {}
        if not isinstance(pose,dict) or not _vec(pose.get('position')) or not _vec(pose.get('rotation'),4) or abs(math.hypot(*pose['rotation'])-1)>.001:
            return result
        # Case extents in the handset frame, not the resting flat AABB.
        half=[.0375,.0765,.006]
        local=[_phone_local(p,pose) for p in points]
        gaps=[_box_distance(p,half)-r for p,r in zip(local,radii)]
        opposed=any(a*b<0 and abs(a)>=h-radii[0] and abs(b)>=h-radii[1]
                    for a,b,h in zip(*local,half))
        if key=='cradle':
            light=frame['ringLight']
            seat=[light['x'],light['baseY']+.20+.0254*light['height'],light['z']]
            result['seatGapM']=math.dist(seat,pose['position'])
            # Gap between the 75 mm case and rubber-lined 76 mm jaws.
            if frame['ringPhoneMix']>=1.-1e-6:
                opposed=opposed and result['seatGapM']<=.0005
            result['caseCenter']=pose['position'].copy()
    else:
        # Finite handle collision proxy, derived from the asset's grip,
        # shaft, pitch and pose, independent of commanded fingertip locations.
        axis=[0.,1.,0.]
        if key in ('mast','closet-handle'):
            center=hand['center']
            radius,extent=(.017,.14) if key=='mast' else (.014,.119)
        else:
            obj=grasp.OBJECTS[key]
            pos=frame['objects'][key]
            body=frame['x'],frame['z'],frame['yaw']
            pitch=frame['grip'].get('pitch',0.)
            center=grasp._handle(key,pos,body,hand['axis'],len(frame['grip']['hands']),pitch)
            radius=min(.044,obj.get('grip',obj['size'][0]))/2
            extent=min(obj['size'][1]/2,.09)
            if 'tool' in obj:
                axis=grasp.rotate_local(obj['tool']['shaft'],pos[3],pitch)
                extent=obj['size'][2]/2-abs(_dot(obj['tool']['handle'],obj['tool']['shaft']))
            elif key=='brush':
                axis=grasp.rotate_local(axis,body[2],pitch)
                center=[pos[i]-.02*axis[i] for i in range(3)]
            elif obj['size'][1]<.057:
                axis=grasp.rotate_local([0.,0.,1.],body[2])
                extent=obj['size'][2]/2
        vectors=[[x-y for x,y in zip(p,center)] for p in points]
        along=[_dot(v,axis) for v in vectors]
        radial=[[x-u*d for x,u in zip(v,axis)] for v,d in zip(vectors,along)]
        gaps=[math.hypot(max(0.,math.hypot(*v)-radius),max(0.,abs(d)-extent))-r
              for v,d,r in zip(radial,along,radii)]
        # The compressive line must lie in both Coulomb friction cones.
        mu=grasp.OBJECTS.get(key,{}).get('friction',.68)
        line=[a-b for a,b in zip(*radial)]
        opposed=all(math.hypot(*v)>0 and sign*_dot(line,v)>0 and
                    sign*_dot(line,v)>=math.hypot(*line)*math.hypot(*v)/math.hypot(1,mu)
                    for sign,v in zip((1,-1),radial))
        result['surfaceCenter']=center
    result.update(gapM=max(gaps),opposed=opposed and max(gaps)<=0)
    return result


def observe(world,a,data,record):
    """Consume only this phase's outstanding boundary, once."""
    c=a.get('rigidContact') or {}
    if 'until' not in c or c.get('failure') or data.get('gripPhaseId')!=_ticket(a,c):return False
    from world import sample
    frame=sample(world.s,a['start']+c['until'])
    if abs(frame['progress']-record['progress'])>1e-5:return False
    if not isinstance(data.get('rigidPads',{}),dict):return False
    boundary=record.get('physicalFrame') or {}
    if 'elapsed' in boundary and abs(boundary['elapsed']-c['until'])>1e-5:return False
    part=_parts(a)[c['index']]['motion']
    key=c['key']
    hands=(frame.get('grip') or {}).get('hands') or []
    if key in grasp.OBJECTS:
        actual=record.get('objects',{}).get(key)
        predicted=frame['objects'][key]
        if not actual or len(actual)!=len(predicted) or math.dist(actual,predicted)>1e-5:
            c['failure']=key+': inconsistent object pose at hand measurement'
            return True
    if key=='switch':
        readings=[_switch(frame,record)]
    else:
        if key=='cradle':hands=[dict(side=1)]
        readings=[_side(key,h,frame,data,record) for h in hands]
    measured=bool(readings) and all(row['opposed'] for row in readings)
    status=('measured-grasp' if measured else 'obstructed' if any(r.get('obstruction') for r in readings) else 'lost-contact' if c['confirmed']
            else 'contact-unverified' if not readings or any(r.get('gapM') is None for r in readings)
            else 'contact-missed')
    if key=='switch' and measured:status='measured-touch'
    receipt=dict(object=key,phase=c['index'],status=status,hands=readings,clock=record['clock'])
    if key=='cradle' and readings[0].get('caseCenter'):
        previous=c.get('last') or {}
        case=readings[0]['caseCenter']
        receipt['objectPosition']=case
        if previous.get('phase')==c['index'] and previous.get('objectPosition'):
            dt=record['clock']-previous['clock']
            if dt>0:
                receipt['velocityMps']=[(x-y)/dt for x,y in zip(case,previous['objectPosition'])]
    if key in grasp.OBJECTS:
        receipt['objectPosition']=frame['objects'][key][:3]
        receipt['displacementM']=math.dist(receipt['objectPosition'],part['grasp']['src'][:3])
    record['rigidContact']=receipt
    c['last']=receipt
    c.pop('waitingSince',None)
    if not measured:
        c['failure']=key+': '+status
        return True
    c['accepted']+=1
    c['confirmed']=True
    c['serial']+=1
    # Never fast-forward a held boundary between clock ticks.
    a['start']=max(a['start'],record['observedAt']-c['until'])
    if c['until']+1e-6<c['end']:
        if 'grasp' in part:
            obstruction=_transfer_obstruction(frame,part['grasp'],c)
            if obstruction:
                receipt.update(status='transfer-obstructed',obstruction=obstruction)
                c['failure']=key+' transport blocked by '+obstruction
                return True
        c['until']=min(c['end'],c['until']+6*grasp.DT)
    else:
        _select(a,c['index']+1)
    return True


def receipt(a):
    c=a['rigidContact']
    result=deepcopy(c.get('last',dict(object=c['key'],status='not-observed')))
    result['acceptedSamples']=c['accepted']
    if result.get('phase') is not None and 'until' not in c and not c.get('failure'):
        part=_parts(a)[result['phase']]['motion']
        track=part.get('grasp')
        if track:
            result['gripState']='held' if track['mode']=='pick' and track['passed'] else 'released'
            result['finalPosition']=track['samples'][-1][8:11]
            result['finalDisplacementM']=math.dist(track['src'][:3],result['finalPosition'])
    if c.get('failure'):result['error']=c['failure']
    return result


def interrupt(s,a):
    """Release in place, retaining measured transport and inertial motion."""
    c=a['rigidContact']
    if 'until' not in c:return
    key=c['key']
    if key=='cradle' and c['confirmed']:
        # A failed handoff leaves the phone at the measured case position.
        report=c['last']
        if 'objectPosition' in report:
            s['phoneHeld']=False
            s['ringLight']['mounted']=False
            p=s['objects']['phone']=[*report['objectPosition'],s['yaw']]
            s.setdefault('releasedObjects',{})['phone']=dict(
                velocity=report.get('velocityMps',[0.,0.,0.]),linked={},src=p.copy())
        return
    if key not in grasp.OBJECTS or not c['confirmed'] or grasp.heavy(key):return
    part=_parts(a)[c['index']]['motion']
    track=part.get('grasp')
    if not track or key not in s.get('objects',{}):return
    if key=='phone':s['phoneHeld']=False
    elapsed=(a.get('physicalFrame') or {}).get('elapsed',c['until'])
    dt=part['duration']/(len(track['samples'])-1)
    i=max(0,min(len(track['samples'])-1,round((elapsed-c['offset'])/dt)))
    p=s['objects'][key];previous=track['samples'][max(i-1,0)][8:11]
    velocity=[(x-y)/dt for x,y in zip(p,previous)]
    s.setdefault('releasedObjects',{})[key]=dict(velocity=velocity,linked=track['linked'],src=track['src'])


def advance(s,dt):
    """Continuous floor/support and wall contact after losing a rigid grasp."""
    released=s['releasedObjects']
    for key,obj in list(released.items()):
        p=s['objects'][key]
        vel=obj['velocity']
        w,h,d=grasp._size(key,p[3])
        surfaces=[]
        for other in grasp.OBJECTS:
            if other==key or other in obj['linked'] or (other=='phone' and s.get('phoneHeld')):continue
            q=grasp.pose(s,other)
            ow,_,od=grasp._size(other,q[3])
            surfaces.append((q[0],q[2],ow/2,od/2,grasp._top(other,q)+h/2))
        remaining=dt
        while remaining>0.:
            step=min(remaining,grasp.DT)
            remaining-=step
            before=p[:3]
            vel[1]-=step*grasp.G
            for j in range(3):p[j]+=step*vel[j]
            for i,limit in ((0,grasp.ROOM_HALF_X-w/2),(2,grasp.ROOM_HALF_Z-d/2)):
                if abs(p[i])>limit:
                    p[i]=math.copysign(limit,p[i]);vel[i]=0.
            floor=h/2
            for x,z,rx,rz,top in surfaces:
                if before[1]+1e-6>=top and p[1]<=top and before[1]>p[1]:
                    f=(before[1]-top)/(before[1]-p[1])
                    if abs(before[0]+f*(p[0]-before[0])-x)<=rx and abs(before[2]+f*(p[2]-before[2])-z)<=rz:
                        floor=max(floor,top)
            if p[1]<=floor:
                # Inelastic normal impact and a Coulomb-limited tangent impulse.
                speed=math.hypot(vel[0],vel[2])
                mu=grasp.OBJECTS[key].get('friction',.68)
                keep=max(0.,1.-mu*abs(vel[1])/speed) if speed else 0.
                p[1]=floor;vel[1]=0.
                vel[0]*=keep;vel[2]*=keep
                if not keep:
                    del released[key]
                    break
        s['objects'].update(grasp._transport(p,obj['src'],obj['linked']))
    if not released:s.pop('releasedObjects')
