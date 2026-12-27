"""Walkable space and approach points in the current furniture layout."""
import math
import heapq

import grasp


def anchored(s, name, point):
    key = {'foot':'bed', 'window':'bench'}.get(name, name)
    if key not in s.get('objects', {}):
        return point
    x, _, z, h = grasp.pose(s,key)
    cx, _, cz = grasp.OBJECTS[key]['center']
    dx, dz = point[0]-cx, point[1]-cz
    return (x+dx*math.cos(h)+dz*math.sin(h), z+dz*math.cos(h)-dx*math.sin(h),
            point[2]+h)


def _obstacles(s):
    light=s.get('ringLight')
    if light and light['support']=='floor':
        x,z=light['x'],light['z']
        yield 'ringLight',(x-.37,x+.37,z-.37,z+.37)
    for t in s.get('textiles',{}).get('tools',[]):
        if t['kind']!='table':continue
        x,_,z=t['p']
        w,_,d=t['size']
        a,b=abs(math.sin(t['yaw'])),abs(math.cos(t['yaw']))
        dx,dz=(w*b+d*a)/2+.20,(d*b+w*a)/2+.20
        yield t['id'],(x-dx,x+dx,z-dz,z+dz)
    for key in grasp.OBJECTS:
        # Never put the rest box of a deforming sheet in the floor
        # navigation graph. Its live mesh still collides with the body.
        if key in ('rug','quilt'):
            continue
        # A prop actually resting on furniture is already covered by its
        # support footprint. If moved to the floor it becomes an obstacle,
        # regardless of whether its pose is an override or authored default.
        support=grasp.OBJECTS[key].get('support')
        if support and support!='rug' and grasp._supports(s,support,key):
            continue
        x, y, z, h = grasp.pose(s,key)
        w, height, d = grasp.OBJECTS[key]['size']
        if y-height/2 > 1.6 or y+height/2 < .085 or max(w,d)<.24:
            continue
        if key not in ('bed','bench','vanity','closet','ladder') and y-height/2 > .2:
            continue
        a, b = abs(math.sin(h)), abs(math.cos(h))
        dx, dz = (w*b+d*a)/2+.20, (d*b+w*a)/2+.20
        yield key,(x-dx,x+dx,z-dz,z+dz)


def obstacles(s):
    for _,box in _obstacles(s):
        yield box


def _inside(p,rect):
    return rect[0]<p[0]<rect[1] and rect[2]<p[1]<rect[3]


# Actual room dimensions and the existing walker clearance to its walls.
WALL_CLEARANCE = .245
def floor_bounds():
    x=grasp.ROOM_HALF_X-WALL_CLEARANCE
    z=grasp.ROOM_HALF_Z-WALL_CLEARANCE
    return -x,x,-z,z

def free(s,x,z):
    left,right,near,far=floor_bounds()
    return left<=x<=right and near<=z<=far and not any(_inside((x,z),o) for o in obstacles(s))

def floor_clear(s,x,z):
    return free(s,x,z) and grasp.platform(s,x,z)<=.02

def center_goal(yaw=0.):
    left,right,near,far=floor_bounds()
    return ((left+right)/2,(near+far)/2,yaw)

def nearest_floor(s, preferred=None, *, reachable=False):
    """Nearest real floor point, partitioned by current obstacle boundaries."""
    target=preferred if preferred is not None else center_goal()
    x,z,yaw=target
    if not all(isinstance(v,(int,float)) and math.isfinite(v) for v in target):
        x,z,yaw=center_goal()
    left,right,near,far=floor_bounds()
    clamp=lambda a,lo,hi:max(lo,min(hi,a))
    xs={clamp(x,left,right),left,right};zs={clamp(z,near,far),near,far}
    for a,b,c,d in obstacles(s):
        xs.update(clamp(v,left,right) for v in (a,b,a-.01,b+.01))
        zs.update(clamp(v,near,far) for v in (c,d,c-.01,d+.01))
    points={(tx,tz) for tx in xs for tz in zs}
    for tx,tz in sorted(points,key=lambda q:(math.dist(q,(x,z)),q)):
        if not floor_clear(s,tx,tz):continue
        goal=(tx,tz,yaw)
        if reachable:
            try:route(s,goal)
            except ValueError:continue
        return goal
    raise ValueError('No unobstructed floor placement is currently available')


def _blocked(a,b,box):
    start, end = 0., 1.
    for i in (0,1):
        dx = b[i]-a[i]
        lo,hi = box[2*i:2*i+2]
        if abs(dx)<1e-8:
            if not lo<a[i]<hi: return False
            continue
        u,v = (lo-a[i])/dx,(hi-a[i])/dx
        start, end = max(start,min(u,v)), min(end,max(u,v))
    return start<end


def _support_at(s,key,point):
    if key not in ('bench','bed','vanity','ladder'):return False
    x,_,z,h=grasp.pose(s,key)
    dx,dz=point[0]-x,point[1]-z
    w,_,d=grasp.OBJECTS[key]['size']
    return (abs(dx*math.cos(h)-dz*math.sin(h))<=w/2 and
            abs(dx*math.sin(h)+dz*math.cos(h))<=d/2)


def _leaving(p,q,box):
    # Legacy saves and owner moves can leave the origin inside a clearance
    # margin. Permit exiting by a nearest face, never crossing the obstacle.
    depth=(p[0]-box[0],box[1]-p[0],p[1]-box[2],box[3]-p[1])
    delta=(q[0]-p[0],p[0]-q[0],q[1]-p[1],p[1]-q[1])
    return any(d<=min(depth)+1e-9 and v<=-d for d,v in zip(depth,delta))


def route(s, dest):
    """Shortest clear polyline around the current inflated furniture edges."""
    source = (s['x'],s['z'])
    dest = tuple(dest[:2])
    # An elevated destination licenses the final segment onto that support
    # only. Never erase overlapping furniture or open a path through it.
    xmin,xmax,zmin,zmax=floor_bounds()
    if not (xmin<=dest[0]<=xmax and zmin<=dest[1]<=zmax):
        raise ValueError('There is no standing space inside the walls at that spot')
    boxes=list(_obstacles(s))
    landing={k for k,o in boxes if _inside(dest,o) and _support_at(s,k,dest)}
    departing={k for k,o in boxes if _inside(source,o) and _support_at(s,k,source)}
    for key,o in boxes:
        if _inside(dest,o) and key not in landing:
            raise ValueError('No standing space clear of '+key)
    def visible(p,q):
        return all(not _blocked(p,q,o) or (q==dest and k in landing) or
                   (p==source and (k in departing or _inside(p,o) and _leaving(p,q,o)))
                   for k,o in boxes)
    if visible(source,dest): return [dest]
    points = {dest}
    for _,(left,right,near,far) in boxes:
        for x in (left-.01,right+.01):
            for z in (near-.01,far+.01):
                if (xmin<=x<=xmax and zmin<=z<=zmax
                        and not any(_inside((x,z),o) for _,o in boxes)):points.add((x,z))
    work,visited = [(0.,source,[])],set()
    while work:
        cost,p,steps = heapq.heappop(work)
        if p==dest: return steps
        if p in visited: continue
        visited.add(p)
        for q in points-visited:
            if visible(p,q):
                heapq.heappush(work,(cost+math.dist(p,q),q,steps+[q]))
    raise ValueError('Furniture blocks the path')


def walk(s, goal):
    x,z,yaw = s['x'],s['z'],s['yaw']
    turns = []
    def turn(h):
        diff = math.atan2(math.sin(h-yaw),math.cos(h-yaw))
        turns.append((x,z,h,max(.08,abs(diff)/2.9),0.))
    for tx,tz in route(s,goal):
        dist = math.hypot(tx-x,tz-z)
        if dist<.005: continue
        heading = math.atan2(tx-x,tz-z)
        turn(heading)
        turns.append((tx,tz,heading,dist/.82,dist))
        x,z,yaw = tx,tz,heading
    turn(goal[2])
    return turns


def approach(s,key,center=None,*,floor_only=False):
    """Grounded reach stance; prefer clear floor, never enter furniture by accident."""
    p = center or grasp.pose(s,key)
    goal = grasp.stance(s,key,p)
    def reachable(q):
        if not grasp.reachable(s,key,q,p):return False
        try:route(s,q)
        except ValueError:return False
        return True
    if floor_clear(s,*goal[:2]) and reachable(goal):return goal
    floors=[];climbs=[]
    # General existing support-aware approach remains available for high
    # objects when no floor reach exists. Handset access is ordinary standing
    # floor reach, not an implicit climb into furniture. Explicit support
    # movement/sitting retains its separate native semantics.
    def can_climb(x,z):
        return (not floor_only and key!="phone" and abs(x)<2.79 and abs(z)<2.25
                and grasp.platform(s,x,z)>.25 and key not in ('bed','bench','vanity','ladder')
                and not grasp.heavy(key))
    if can_climb(*goal[:2]) and reachable(goal):climbs.append((0.,goal))
    w,h,d=grasp.OBJECTS[key]['size']
    arm=reach_model(s,'left' if key=='phone' else 'right')
    for i in range(24):
        a=math.pi*i/12
        for r in arm.stance_samples():
            x=p[0]-(r+w*.44)*math.sin(a);z=p[2]-(r+d*.44)*math.cos(a);q=(x,z,a)
            if floor_clear(s,x,z) and grasp.reachable(s,key,q,p):
                floors.append((math.hypot(x-s['x'],z-s['z'])*.08+abs(r-arm.long),q))
            elif can_climb(x,z) and grasp.reachable(s,key,q,p):
                climbs.append((math.hypot(x-s['x'],z-s['z'])*.08+abs(r-arm.long),q))
    for _,q in sorted(floors)+sorted(climbs):
        if reachable(q):return q
    raise ValueError('No free approach within reach of '+grasp.OBJECTS[key]['name'])

def reachable_rest(s,key):
    """Find a physically supported place accessible from standing floor."""
    original=grasp.pose(s,key)
    try:
        dest=grasp.destination(s,key,original)
        return dest,approach(s,key,dest,floor_only=True)
    except ValueError:pass
    # Preserve the intended parent support if a different reachable spot
    # on that surface is available; otherwise inspect actual support surfaces.
    preferred=grasp.OBJECTS[key].get('support')
    candidates=[]
    if preferred:candidates.append(preferred)
    candidates.extend(k for k in grasp.OBJECTS if k!=key and k!=preferred)
    candidates.append('floor')
    options=[]
    for support in candidates:
        try:
            dest=grasp.destination(s,key,support)
            stance=approach(s,key,dest,floor_only=True)
            if support==preferred:return dest,stance
            options.append((math.dist(stance[:2],(s['x'],s['z'])),support,dest,stance))
        except ValueError:continue
    if options:
        _,_,dest,stance=min(options)
        return dest,stance
    raise ValueError('No physically reachable supported place for '+grasp.OBJECTS[key]['name'])


def clear_practice_spot(s, preferred):
    """Find open floor near the rug after the resident rearranges the room."""
    boxes = list(obstacles(s))
    x,z,yaw = preferred
    # A held pose can extend well beyond the body footprint. Favour a full
    # arm's clearance before falling back to a narrower space.
    for extra in (.54, .30, .12):
        for radius in (0, .25, .5, .75, 1., 1.25, 1.5, 2., 2.5, 3.):
            for i in range(24 if radius else 1):
                tx = x+radius*math.sin(i*math.pi/12)
                tz = z+radius*math.cos(i*math.pi/12)
                if abs(tx)>2.76-extra or abs(tz)>2.26-extra: continue
                if all(not _inside((tx,tz),(a-extra,b+extra,c-extra,d+extra))
                       for a,b,c,d in boxes):
                    return tx,tz,yaw
    return preferred


def _current(s,reading,op_key):
    return (reading.get('revision')==s.get('roomRevision')
            and reading.get(op_key,'')==(s.get('activity') or {}).get('id',''))


def _arm(s,hand):
    """Only world-space measurements from the current action and revision."""
    rec=s.get('_nativeReach') or {}
    suffix=hand[0].upper()
    if (rec.get('status')=='measured' and _current(s,rec,'actionId')
            and rec.get('posture')==s.get('posture','standing')):
        points=rec['positions']
        if all(n+suffix in points for n in ('UpperArm','Forearm','Hand')):
            probes=(rec.get('tactile') or {}).get('hands',{}).get(hand,{}).get('probes',[])
            return points,probes,'native'
    cloth=s.get('quiltSurface') or {}
    if _current(s,cloth,'operationId'):
        points={name+side[0].upper():arm[node] for side,arm in cloth.get('armGeometry',{}).items()
                for name,node in (('UpperArm','shoulder'),('Forearm','elbow'),('Hand','wrist'))}
        if 'UpperArm'+suffix in points:return points,[],'quilt arm geometry'
    return {},[],'rig calibration'


def _flexion(record,joint,lo,hi):
    """Intersect anatomical limits with the remaining measured flexion."""
    angle=record.get('nativeFlex',{}).get(joint)
    axes=record.get('availableRange',{}).get(joint)
    if angle is not None and axes:
        left,right=axes[0]['remainingDelta']
        a,b=max(lo,angle+left),min(hi,angle+right)
        if a<=b:return a,b
    return lo,hi


class ReachModel:
    """Predict a *candidate* arm configuration. Only the solved pads can grip.

    Match the native posture search (web/hands.js), link radii and flexion
    limits (web/articulation.js). Sample world measurements before planning,
    without rotating or moving them into a proposed stance.
    """
    def __init__(self,s,hand,exclude=()):
        self.state=s
        self.exclude=exclude
        self.side=1 if hand=='left' else -1
        self.standing=s.get('posture','standing')=='standing'
        self.origin=s.get('x'),s.get('z'),s.get('yaw')
        points,probes,self.source=_arm(s,hand)
        reading=s['_nativeReach'] if self.source=='native' else {}
        side=hand[0].upper()
        shoulder=self.shoulder=points.get('UpperArm'+side)
        wrist=self.wrist=points.get('Hand'+side)
        # Same fallback links as body.js and hands.js when the first native
        # sample hasn't arrived. Never describe these lengths as measured.
        scale=self.scale=grasp.PORTRAIT_SCALE if s.get('silk') else 1.
        self.upper,self.lower=.293*scale,.264*scale
        self.hip,self.rise,self.half_span=.89*scale,.443*scale,.179*scale
        self.knees=[]
        if shoulder:
            elbow=points['Forearm'+side]
            self.upper,self.lower=math.dist(shoulder,elbow),math.dist(elbow,wrist)
            other=points.get('UpperArm'+('R' if side=='L' else 'L'))
            if other:
                self.half_span=math.dist(shoulder,other)/2
                if 'Pelvis' in points:
                    midpoint=[(u+v)/2 for u,v in zip(shoulder,other)]
                    self.rise=math.dist(midpoint,points['Pelvis'])
            if self.standing and 'Pelvis' in points and all(k+side in points for k in ('Foot','Shin','Thigh')):
                thigh,knee,foot=(points[k+side] for k in ('Thigh','Shin','Foot'))
                self.hip=(math.dist(thigh,knee)+math.dist(knee,foot)
                          +abs(points['Pelvis'][1]-thigh[1])+max(0,foot[1]-grasp.platform(s,*self.origin[:2])))
                for limb in ('L','R'):
                    if not all(k+limb in points for k in ('Foot','Shin','Thigh')):continue
                    a,b,c=(points[k+limb] for k in ('Thigh','Shin','Foot'))
                    thigh,shin=math.dist(a,b),math.dist(b,c)
                    _,limit=_flexion(reading,'Shin'+limb,0.,92.)
                    chord2=thigh**2+shin**2+2*thigh*shin*math.cos(math.radians(limit))
                    self.knees.append((thigh+shin,chord2))
        # Contact15 fingertip positions take precedence over the closed grip
        # calibration (20 mm opening, web/hands.js). Need both opposing pads.
        pads={p['region'].lower():p['probeCenter'] for p in probes if p.get('tip') and p.get('region')}
        self.pad=math.hypot(.0365,.0715,.0295)*scale*(1.14 if s.get('silk') else 1.)
        self.pad_source='closed grip calibration'
        if 'thumb' in pads and 'index' in pads:
            self.pad=math.dist(wrist,[(x+y)/2 for x,y in zip(pads['thumb'],pads['index'])])
            self.pad_source='native thumb and index probes'
        def chord(flex):
            return math.hypot(self.upper+self.lower*math.cos(math.radians(flex)),
                              self.lower*math.sin(math.radians(flex)))
        lo,hi=_flexion(reading,'Forearm'+side,4.,135.)
        self.short,self.long=chord(hi),chord(lo)
        self.boxes=None

    def stance_samples(self):
        # Sample flexion from the folded to the extended elbow. Include
        # some forward hinge when reaching across a wide support.
        for i in range(6):
            yield self.short+(self.long-self.short)*i/5+self.pad
        yield self.long+self.pad+self.rise*math.sin(.5)-.065*.5*self.scale

    def possible(self,body,target,floor=None):
        """Conservative broad phase for repeated integration samples."""
        x,z,yaw=body[:3]
        if floor is None:floor=grasp.platform(self.state,x,z)
        dx,dz=target[0]-x,target[2]-z
        c,d=math.cos(yaw),math.sin(yaw)
        lateral=abs(dx*c-dz*d-self.side*self.half_span)
        front=dx*d+dz*c
        dy=target[1]-floor
        if not self.standing and self.shoulder:
            return math.dist(self.shoulder,target)<=self.long+self.pad
        # Enclose all supported bends, squats and lateral shifts. The
        # full solver below tests the *same* bend in all three axes.
        shift=.20*self.scale
        travel=self.rise*math.sin(1.274)-.065*1.25*self.scale
        high=self.hip+self.rise
        low=self.hip+self.rise*math.cos(1.274)-(.475+.065*1.25)*self.scale
        # A point hanging below a platform can still be reached over its
        # edge. Only the physical floor is an unconditional lower bound.
        return (target[1]>=0 and math.hypot(max(0,lateral-shift),
                max(0,front-travel,-front-.12*.475*self.scale),max(0,dy-high,low-dy))
                <=self.long+self.pad+.015*self.scale)

    def _shoulders(self,body,target):
        if self.shoulder and tuple(body[:3])==self.origin:yield self.shoulder
        if not self.standing:return
        x,z,yaw=body[:3]
        floor=grasp.platform(self.state,x,z)
        c,d=math.cos(yaw),math.sin(yaw)
        lateral=(target[0]-x)*c-(target[2]-z)*d
        offset=self.side*self.half_span
        shift=max(-.20*self.scale,min(.20*self.scale,(lateral-offset)*.78))
        for i in range(26):
            bend=i*.05
            y=floor+self.hip+self.rise*math.cos(.024+bend)-.065*bend*self.scale
            squat=max(0,min(.475*self.scale,y-self.long-target[1]+.035*self.scale))
            # A planted leg cannot shorten past its knee angle. Account
            # for both lateral load transfer and the pelvis moving back.
            for length,chord2 in self.knees:
                offset2=shift**2+(.065*bend*self.scale+.12*squat)**2
                drop=length-math.sqrt(max(0.,chord2-offset2))
                squat=min(squat,max(0.,drop-.065*bend*self.scale))
            forward=self.rise*math.sin(.024+bend)-.065*bend*self.scale-.12*squat
            yield x+(offset+shift)*c+forward*d,y-squat,z-(offset+shift)*d+forward*c

    def solve(self,body,target):
        """Find a reachable elbow circle, then test arm and hand corridors."""
        if self.boxes is None:self.boxes=list(_reach_boxes(self.state,self.exclude))
        blocked=None
        for shoulder in self._shoulders(body,target):
            span=math.dist(shoulder,target)
            if not max(0,self.short-self.pad)<=span<=self.long+self.pad or not span:continue
            for elbow,wrist in self._links(shoulder,target,span,body[2]):
                obstruction=(_barrier(self.boxes,shoulder,elbow,.056)
                             or _barrier(self.boxes,elbow,wrist,.044)
                             or _barrier(self.boxes,wrist,target,0.))
                if not obstruction:
                    return dict(reachable=True,shoulder=shoulder,elbow=elbow,wrist=wrist)
                blocked=obstruction
        return dict(reachable=False,obstruction=blocked)

    def _links(self,shoulder,target,span,yaw):
        # Resolve the wrist above a support or on the shoulder side of
        # the pad pair. Project the rig's elbow hint onto its hinge circle.
        if min(self.upper,self.lower)<=0:return
        direction=[(u-v)/span for u,v in zip(shoulder,target)]
        c,d=math.cos(yaw),math.sin(yaw)
        hint=(self.side*.55*c-.64*d,-.91,-self.side*.55*d-.64*c)
        for offset in ((0,1,0),direction,(self.side*c,0,-self.side*d)):
            wrist=[x+self.pad*f for x,f in zip(target,offset)]
            distance=math.dist(shoulder,wrist)
            if not self.short<=distance<=self.long:continue
            axis=[(w-s)/distance for w,s in zip(wrist,shoulder)]
            along=(self.upper**2+distance**2-self.lower**2)/(2*distance)
            radius=math.sqrt(max(0,self.upper**2-along**2))
            for pole in (hint,(0,1,0)):
                dot=sum(x*y for x,y in zip(axis,pole))
                tangent=[x-dot*y for x,y in zip(pole,axis)]
                length=math.hypot(*tangent)
                if length<1e-9:continue
                elbow=[p+along*a+radius*r/length for p,a,r in zip(shoulder,axis,tangent)]
                yield elbow,wrist


def reach_model(s,hand,exclude=()):
    return ReachModel(s,hand,exclude)


def _fixture_parts(s,key):
    """Authored non-legacy cabinet parts, relative to the catalogue pivot.

    The recesses in bedroom.js are open volumes. Drawers are separate
    moving objects. The door has two tracks, only one of which slides.
    Each row is centre, size and edge radius in local metres.
    """
    if key=='closet':
        yield (0,-.024,-.308),(1.85,2.378,.058),.012
        for x in (-.893,.893):yield (x,-.003,.006),(.064,2.416,.603),.016
        for y,h,w in ((.076,.146,1.84),(.436,.036,1.838),(1.928,.044,1.84),(2.385,.083,1.892)):
            yield (0,y-1.213,.004),(w,h,.624),.011
        yield (0,-.933,.009),(.02,.265,.55),.006
        yield (.429,-.033,.228),(.867,1.445,.052),.013
        yield (.427,-.032,.258),(.751,1.32,.016),.008
        yield (0,.680,.288),(1.749,.023,.043),0.
        yield (-.002,.588,.032),(1.742,.038,.038),.019
        slide=.815*s.get('closetSlide',float(bool(s.get('closetOpen'))))
        yield (slide-.424,-.030,.312),(.772,1.34,.015),0.
        for x in (-.849,0):yield (slide+x,-.030,.312),(.06,1.432,.042),.009
        for y in (.491,1.87):yield (slide-.423,y-1.213,.312),(.875,.058,.042),.008
        yield (slide,-.063,.354),(.028,.238,.028),.014
    elif key=='bench':
        yield (-.291,0,0),(.03,.416,2.12),.01
        for y in (.027,.389):yield (-.025,y-.21,0),(.559,.05,2.12),.016
        for z in (-1.03,-.335,.335,1.03):yield (-.025,0,z),(.559,.36,.035),.008
    elif key=='vanity':
        yield (0,.362,0),(1.65,.056,.596),.021
        yield (0,.269,-.255),(1.563,.167,.024),.008
        yield (0,.193,.008),(1.563,.015,.55),.007
        for x in (-.771,-.256,.256,.771):yield (x,.27,.008),(.014,.15,.55),.006
        for x in (-.75,.75):
            for z in (-.222,.223):yield (x,-.063,z),(.084,.654,.084),.042


def _reach_boxes(s,exclude):
    # Room-local oriented volumes. Split deck and headboard just as in
    # collisionShapes. Never extrude a headboard through the entire bed.
    def box(key,p,yaw,size,fillet=0.):
        c,d=math.cos(yaw),math.sin(yaw)
        w,h,b=(v/2 for v in size)
        x,y,z=p
        dx,dz=abs(c)*w+abs(d)*b,abs(c)*b+abs(d)*w
        bounds=(x-dx,x+dx,y-h,y+h,z-dz,z+dz)
        return bounds,(key,p,c,d,(w,h,b),fillet)
    for key,obj in grasp.OBJECTS.items():
        if key in exclude or key in ('quilt','rug') or (key=='phone' and s.get('phoneHeld')):continue
        if obj.get('outfit') and obj['outfit']==s.get('outfit'):continue
        x,y,z,h=grasp.pose(s,key)
        if key in ('closet','bench','vanity'):
            for offset,size,r in _fixture_parts(s,key):
                u,v,w=grasp.rotate_local(offset,h)
                yield box(key,(x+u,y+v,z+w),h,size,r)
        elif key=='bed':
            for dy,dz,size,r in ((-.038,-1.085,(1.78,1.23,.12),.045),(-.430,.025,(1.72,.218,2.24),.055)):
                yield box(key,(x+math.sin(h)*dz,y+dy,z+math.cos(h)*dz),h,size,r)
        else:
            fillet={'mattress':.092,'cushion':.045}.get(key,0.)
            yield box(key,(x,y,z),h,obj['size'],fillet)
    light=s.get('ringLight')
    if light and 'ringLight' not in exclude:
        x,z=light['x'],light['z']
        base=light.get('baseY',0)
        height=.2+.0254*light.get('height',0)
        yield box('ringLight',(x,base+height/2,z),0,(.028,height,.028))
        yield box('ringLight',(x,base+height,z),math.radians(light.get('pan',0)),(.34,.34,.04))
    for tool in (s.get('textiles') or {}).get('tools',[]):
        if tool['id'] in exclude:continue
        x,y,z=tool['p']
        if tool['kind']=='table':
            c,d=math.cos(tool['yaw']),math.sin(tool['yaw'])
            for dx in (-.56,.56):
                for dz in (-.30,.30):
                    leg=(x+c*dx+d*dz,y-.39,z-d*dx+c*dz)
                    yield box(tool['id'],leg,tool['yaw'],(.04,.70,.04))
            y-=tool['size'][1]/2
        yield box(tool['id'],(x,y,z),tool['yaw'],tool['size'])


def _rounded_hit(axes,lo,hi,fillet,radius):
    """Exact minimum squared distance from the clipped segment to the core.

    The authored fillet and the capsule radii add. Between crossings of
    core face planes the squared distance is a quadratic in segment time.
    """
    cuts=[lo,hi]
    core=[]
    for p,q,r in axes:
        v=q-p
        core.append((p,v,r-fillet))
        if v:
            for plane in (fillet-r,r-fillet):
                t=(plane-p)/v
                if lo<t<hi:cuts.append(t)
    cuts.sort()
    for a,b in zip(cuts,cuts[1:]):
        terms=[]
        for p,v,r in core:
            m=p+v*(a+b)/2
            if abs(m)>r:terms.append((p-math.copysign(r,m),v))
        vv=sum(v*v for _,v in terms)
        t=min(b,max(a,-sum(x*v for x,v in terms)/vv)) if vv else a
        if sum((x+v*t)**2 for x,v in terms)<(fillet+radius)**2:return True
    return False


def _barrier(boxes,start,end,radius):
    """Clip the whole link against expanded oriented boxes in metres."""
    xmin,xmax=min(start[0],end[0])-radius,max(start[0],end[0])+radius
    ymin,ymax=min(start[1],end[1])-radius,max(start[1],end[1])+radius
    zmin,zmax=min(start[2],end[2])-radius,max(start[2],end[2])+radius
    if ymin<0:return 'floor'
    for (left,right,bottom,top,near,far),shape in boxes:
        if xmin>right or xmax<left or ymin>top or ymax<bottom or zmin>far or zmax<near:continue
        key,(x,y,z),c,d,(w,h,b),fillet=shape
        u,v=start[0]-x,start[2]-z
        l,m=end[0]-x,end[2]-z
        t0,t1=0.,1.
        axes=((u*c-v*d,l*c-m*d,w),(start[1]-y,end[1]-y,h),(u*d+v*c,l*d+m*c,b))
        for p,q,r in axes:
            r+=radius
            if abs(q-p)<1e-10:
                if abs(p)>=r:break
            else:
                lo,hi=(-r-p)/(q-p),(r-p)/(q-p)
                t0,t1=max(t0,min(lo,hi)),min(t1,max(lo,hi))
                if t0>=t1:break
        else:
            # These circular assemblies have an axial depth in the
            # catalogue but their bounding-box corners are empty air.
            if key in ('clock','vanity_mirror'):
                axis=0 if key=='clock' else 2
                if _disk_hit(axes,t0,t1,axis,radius):return key
                continue
            if not (radius or fillet) or _rounded_hit(axes,t0,t1,fillet,radius):return key
    return None


def _disk_hit(axes,lo,hi,axis,radius):
    # The slab pass already clipped to both end planes. Test the radial
    # minimum within that interval, including a segment normal to the face.
    (x,X,r),(y,Y,_)=tuple(row for i,row in enumerate(axes) if i!=axis)
    vx,vy=X-x,Y-y
    vv=vx*vx+vy*vy
    t=min(hi,max(lo,-(x*vx+y*vy)/vv)) if vv else lo
    return (x+t*vx)**2+(y+t*vy)**2<(r+radius)**2


def measure_obstruction(s,positions,hand,target,exclude=()):
    """Test the solved arm centreline, independent of planned wrist poses.

    Skin contact with a support is admissible. A segment crossing its
    interior is not. A missing segment is unknown and cannot verify grip.
    """
    side=hand[0].upper()
    chain=[positions.get(joint+side) for joint in ('UpperArm','Forearm','Hand')]+[target]
    boxes=list(_reach_boxes(s,exclude))
    for start,end in zip(chain,chain[1:]):
        if start is None or end is None:continue
        barrier=_barrier(boxes,start,end,0.)
        if barrier:return barrier
    return None
