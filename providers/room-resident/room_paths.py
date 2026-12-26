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


def obstacles(s):
    light=s.get('ringLight')
    if light and light['support']=='floor':
        x,z=light['x'],light['z']
        yield x-.37,x+.37,z-.37,z+.37
    for t in s.get('textiles',{}).get('tools',[]):
        if t['kind']!='table':continue
        x,_,z=t['p']
        w,_,d=t['size']
        a,b=abs(math.sin(t['yaw'])),abs(math.cos(t['yaw']))
        dx,dz=(w*b+d*a)/2+.20,(d*b+w*a)/2+.20
        yield x-dx,x+dx,z-dz,z+dz
    for key in grasp.OBJECTS:
        if key not in grasp.OBJECTS or key=='rug':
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
        yield (x-dx,x+dx,z-dz,z+dz)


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


def route(s, dest):
    """Shortest clear polyline around the current inflated furniture edges."""
    source = (s['x'],s['z'])
    dest = tuple(dest[:2])
    boxes = list(obstacles(s))
    if not free(s,*dest) and not grasp.platform(s,*dest):
        raise ValueError('There is no standing space at that spot')
    # The target may be on top of a support. Permit climbing onto that
    # support without allowing a shortcut through unrelated furniture.
    if grasp.platform(s,*dest):
        boxes = [o for o in boxes if not _inside(dest,o)]
    def visible(p,q):
        return all(not _blocked(p,q,o) or (p==source and _inside(p,o)) for o in boxes)
    if visible(source,dest): return [dest]
    points = {dest}
    for left,right,near,far in boxes:
        for x in (left-.01,right+.01):
            for z in (near-.01,far+.01):
                if free(s,x,z): points.add((x,z))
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
    for i in range(24):
        a=math.pi*i/12
        for r in (.32,.43,.55,.64,.69):
            x=p[0]-(r+w*.44)*math.sin(a);z=p[2]-(r+d*.44)*math.cos(a);q=(x,z,a)
            if floor_clear(s,x,z) and grasp.reachable(s,key,q,p):
                floors.append((math.hypot(x-s['x'],z-s['z'])*.08+abs(r-.4),q))
            elif can_climb(x,z) and grasp.reachable(s,key,q,p):
                climbs.append((math.hypot(x-s['x'],z-s['z'])*.08+abs(r-.4),q))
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
