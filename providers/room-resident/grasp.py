"""Deterministic contact trials and object transport in the room's metric frame.

Motion intents prescribe hand motion. Object positions are integrated separately,
including in the exploratory grip trials. Only the resulting trajectory, never a
parenting constraint, crosses the renderer boundary.
"""
import json
import math
import effects
from pathlib import Path

OBJECTS = json.loads((Path(__file__).parent / 'web/objects.json').read_text())
G = 9.81
HZ = 120
DT = 1 / HZ
PI = math.pi
# Exact native room collision volume, also used for registered spatial maps.
ROOM_HALF_X = 3.005
ROOM_HALF_Z = 2.505
ROOM_TOP = 2.94
PAD_CLEARANCES = (.014, .016, .019, .021)
# Match the neutral sole-to-crown calibration in web/body.js. Only body
# landmarks scale. Tool dimensions and support elevations stay in metres.
PORTRAIT_SCALE = 1.3716 / 1.54102


def pose(s, key):
    if key not in OBJECTS:
        raise ValueError('Unknown room object')
    if key=='quilt' and (s.get('quiltSurface') or {}).get('center'):
        return [*s['quiltSurface']['center'],s.get('objects',{}).get(key,[0,0,0,0])[3]]
    return list(s.get('objects', {}).get(key, [*OBJECTS[key]['center'], 0])[:4])


def heavy(key):
    return OBJECTS[key]['mass'] >= 15 or key == 'rug'


def _size(key, yaw=0):
    w, h, d = OBJECTS[key]['size']
    a, b = abs(math.sin(yaw)), abs(math.cos(yaw))
    return w*b+d*a, h, w*a+d*b


def _top(key, p):
    return p[1] + OBJECTS[key].get('surface', OBJECTS[key]['size'][1]/2)


def _supports(s, base, item):
    p, q = pose(s, base), pose(s, item)
    w, h, d = OBJECTS[base]['size']
    u,_,v=rotate_local([q[0]-p[0],0.,q[2]-p[2]],-p[3])
    if abs(u) > w*.5+.02 or abs(v) > d*.5+.02:
        return False
    # Authored soft goods, recessed shelves and cushions can intersect their
    # support's coarse collision box. Preserve the original relative offsets.
    a, b = OBJECTS[base]['center'], OBJECTS[item]['center']
    if OBJECTS[item].get('support') == base and all(
            abs(value-(b[i]-a[i])) < .025 for i,value in enumerate((u,q[1]-p[1],v))):
        return True
    return (p[1] < q[1] and abs(q[1]-OBJECTS[item]['size'][1]/2-_top(base, p)) < .018
            and (base != 'rug' or OBJECTS[item]['mass'] < 9))


def supported(s, key):
    found, todo = [], [key]
    while todo:
        base = todo.pop()
        for item in OBJECTS:
            if item == key or item in found or (s.get('phoneHeld') and item == 'phone'):
                continue
            if _supports(s, base, item):
                found.append(item)
                todo.append(item)
    return found


def _clamp(x, lo, hi):
    return min(hi, max(lo, x))


def _local(body, x, y, z):
    bx, bz, yaw = body[:3]
    a, b = math.sin(yaw), math.cos(yaw)
    return [bx+x*b+z*a, y, bz+z*b-x*a]


def rotate_local(v,yaw,pitch=0.):
    x,y,z=v;a,b=math.sin(pitch),math.cos(pitch);y,z=y*b-z*a,y*a+z*b
    a,b=math.sin(yaw),math.cos(yaw)
    return [x*b+z*a,y,z*b-x*a]


def tool_point(key,p,local,pitch=0.):
    q=rotate_local(local,p[3],pitch)
    return [p[i]+q[i] for i in range(3)]


def _edge(key, p, body):
    if "tool" in OBJECTS[key]:return tool_point(key,p,OBJECTS[key]["tool"]["handle"])
    w, h, d = _size(key, p[3])
    x, y, z = p[:3]
    if max(w, d) > .28 or key=='closet_plant':
        x += _clamp(body[0]-x, -.46*w, .46*w)
        z += _clamp(body[1]-z, -.46*d, .46*d)
        y = _clamp(.91, y-h*.38, y+h*.38)
    if key == 'brush':
        y -= .02
    elif key=='closet_plant':
        z += .045
    elif key == 'clock':
        y -= .047
    elif key=='bin_1':
        x += .025
    return [x, y, z]


def platform(s, x, z):
    # Walkers take a step on the edge before transferring weight to the
    # higher surface. A matching reverse descent prevents root pops.
    level = 0.
    for key in ('bed','bench','ladder','vanity'):
        p = pose(s,key)
        w,h,d = OBJECTS[key]['size']
        u,_,v=rotate_local([x-p[0],0.,z-p[2]],-p[3])
        if key == 'ladder':
            if abs(u) <= w/2 and abs(v) <= d/2+.12:
                level = max(level, _top(key,p)*_ease((d/2+.12-v)/.33))
            continue
        clearance = min(w*.5-abs(u),d*.5-abs(v))
        if clearance < -.1:
            continue
        y = _top(key,p)
        for pad in ('mattress','cushion','quilt'):
            # A raised sheet isn't a new platform under the resident's feet.
            if pad=='quilt' and s.get('quiltSurface'):continue
            if _supports(s,key,pad) or key=='bed' and pad=='quilt' and _supports(s,'mattress',pad):
                y = max(y,_top(pad, pose(s,pad)))
        level = max(level, y*_ease((clearance+.1)/.27))
    return level


def reachable(s, key, body, center=None):
    """Optimistic stance estimate only, not evidence of contact."""
    import room_paths
    state=s if all(n in s for n in ('x','z','yaw')) else dict(s,x=body[0],z=body[1],yaw=body[2])
    hand='left' if key=='phone' else 'right'
    return room_paths.reach_model(state,hand,exclude=(key,)).possible(
        body,_edge(key,center or pose(s,key),body))


def stance(s, key, center=None):
    p = center or pose(s, key)
    x, _, z = p[:3]
    if key == "clock" and p[1] > 1.6:
        u, _, v, _ = pose(s, "ladder")
        candidate = (u+.115, v+.12, math.atan2(x-u-.115, z-v-.12))
        if reachable(s,key,candidate,p):
            return candidate
    if key=='string_lights' and p[1]>1.95:
        # Stand below the middle of the strand to use both hands.
        u, _, v, _ = pose(s,'vanity')
        return (u,v+.13,PI)
    if key in ('closet_plant','bin_1','bin_2') and p[1] > 1.95:
        u, _, v, _ = pose(s,'ladder')
        # Align the feet on the upper tread before reaching over the rim.
        # Standing at its centre put the thumb outside the plant's pot.
        u += _clamp(x-u,-.122,.122)
        v -= .094
        candidate = (u,v,math.atan2(x-u,z-v))
        if reachable(s,key,candidate,p):
            return candidate
    if key in ('phone', 'brush') and 'vanity' in OBJECTS:
        v = pose(s, 'vanity')
        c = OBJECTS['vanity']['center']
        vanity = (.12+v[0]-c[0], -1.54+v[2]-c[2], PI)
        if reachable(s, key, vanity, p):
            return vanity
    w, h, d = _size(key, p[3])
    options = []
    for a, b in ((0, 1), (0, -1), (1, 0), (-1, 0)):
        # A long, low edge requires a closer stance for the squat.
        gap = .28 if max(w,d)>1 and p[1]+h*.38<.32 else .36
        u = x+a*(gap+w/2)
        v = z+b*(gap+d/2)
        options.append((u, v, math.atan2(-a, -b)))
    def score(body):
        u, v, _ = body
        cost = .1*math.hypot(u-s['x'], v-s['z'])
        if not reachable(s,key,body,p):
            cost += 30
        if abs(u) > 2.69 or abs(v) > 2.2:
            cost += 100
        for other in OBJECTS:
            if other == key or other == 'rug':
                continue
            o = pose(s, other)
            ow, _, od = _size(other, o[3])
            if o[1] > .12 and abs(u-o[0]) < ow/2+.22 and abs(v-o[2]) < od/2+.22:
                cost += 10
        return cost
    return min(options, key=score)


def _fits(s, key, p, exclude):
    x, y, z, yaw = p
    w, h, d = _size(key, yaw)
    bottom = y-h/2
    if abs(x)+w/2 > ROOM_HALF_X or abs(z)+d/2 > ROOM_HALF_Z or bottom < -.002 or y+h/2 > ROOM_TOP:
        return False
    grounded = abs(bottom) < .015
    for other in OBJECTS:
        if other in exclude or (other == 'phone' and s.get('phoneHeld')):
            continue
        q = pose(s, other)
        ow, oh, od = _size(other, q[3])
        dx, dz = abs(x-q[0]), abs(z-q[2])
        if dx >= (w+ow)/2 or dz >= (d+od)/2:
            continue
        top = _top(other, q)
        if dx < ow*.5 and dz < od*.5 and abs(bottom-top) < .015:
            grounded = True
        elif bottom < top-.005 and y+h/2 > q[1]-oh/2+.005 and other != 'rug' and key != 'rug':
            # An overhanging decoration can already overlap the coarse
            # bounds of a cabinet. Permit a slide that reduces this overlap.
            old = pose(s,key)
            if (heavy(key) and old[1]==y and old[3]==yaw and
                    dx>=abs(old[0]-q[0]) and dz>=abs(old[2]-q[2]) and
                    (dx>abs(old[0]-q[0]) or dz>abs(old[2]-q[2]))):
                continue
            return False
    return grounded


def destination(s, key, support=None):
    """Find an unoccupied support location or validate a concrete center."""
    p = pose(s, key)
    exclude = set(supported(s, key)) | {key}
    if support=='closet' and OBJECTS[key].get('outfit'):
        c = OBJECTS['closet']['center']
        v = pose(s,'closet')
        return [q+u-a for q,u,a in zip(OBJECTS[key]['center'],v,c)]+[v[3]]
    if support == 'bench' and _supports(s,'bench','cushion'):
        support = 'cushion'
    if support == 'bed' and _supports(s,'bed','mattress'):
        support = 'quilt' if not s.get('quiltSurface') and _supports(s,'mattress','quilt') else 'mattress'
    if isinstance(support, (tuple, list)):
        if len(support) != 4 or any(type(v) not in (int, float) or not math.isfinite(v)
                                    for v in support) or abs(support[3]) > 2*PI:
            raise ValueError('Give a finite object center and yaw')
        if heavy(key) and abs(support[1]-p[1]) > .01:
            raise ValueError('Heavy furniture needs a level slide')
        if _fits(s, key, support, exclude):
            return list(support)
        raise ValueError('Object would be unsupported or collide at that position')
    w, h, d = _size(key, p[3])
    if key=='string_lights' and not support:
        return [p[0],p[1]-.072,p[2]+.035,p[3]]
    if not support or key == support or heavy(key):
        # A short shift preserves a stable grasp as the resident shuffles.
        for dist in (.2, .12, .075, .045):
            for dx, dz in ((0, 1), (1, 0), (-1, 0), (0, -1)):
                trial = [p[0]+dx*dist, p[1], p[2]+dz*dist, p[3]]
                if _fits(s, key, trial, exclude) and (not heavy(key) or not support or key == support):
                    return trial
        if not support or key == support:
            support = 'floor'
    if support in ('window','door','floor'):
        x, z = {'window':(-1.9,1.2),'door':(2.12,1.82),'floor':(.16,1.34)}[support]
        span_x, span_z, y = 1., 1., 0.
    elif isinstance(support, str) and support in OBJECTS and support not in exclude:
        q = pose(s, support)
        x, z, y = q[0], q[2], _top(support, q)
        sw, _, sd = _size(support, q[3])
        span_x, span_z = sw-w, sd-d
        if span_x < -.04 or span_z < -.04:
            raise ValueError('That surface is too small')
    else:
        raise ValueError('Choose a supporting object or a spot on the floor')
    for j in (.36, .24, 0, -.23, -.39, .46):
        for i in (0, .22, -.22, .4, -.4, .12, -.12, .31, -.31, .48, -.48):
            trial = [x+i*span_x, y+h/2, z+j*span_z, p[3]]
            if math.dist(p[:3], trial[:3]) > .04 and _fits(s, key, trial, exclude):
                return trial
    if support=='floor':
        # Use the entire physically valid floor when the convenient nearby
        # spots are occupied. Partition the center domain by actual obstacle
        # faces, not an arbitrary sampled room grid.
        return _clear_floor(s,key,p,exclude,x,z)
    raise ValueError('No clear supported placement there')


def _clear_floor(s,key,p,exclude,preferred_x,preferred_z):
    w,h,d=_size(key,p[3]);xmin,xmax=-ROOM_HALF_X+w/2,ROOM_HALF_X-w/2
    zmin,zmax=-ROOM_HALF_Z+d/2,ROOM_HALF_Z-d/2
    if xmin>xmax or zmin>zmax:raise ValueError('Object does not fit within the room')
    xs={xmin,xmax,_clamp(preferred_x,xmin,xmax)}
    zs={zmin,zmax,_clamp(preferred_z,zmin,zmax)}
    for other in OBJECTS:
        if other in exclude or other=='rug' or key=='rug' or (other=='phone' and s.get('phoneHeld')):continue
        q=pose(s,other);ow,oh,od=_size(other,q[3])
        # Only solid overlap with the placed body's actual height matters.
        if _top(other,q)<=.005 or h<=q[1]-oh/2+.005:continue
        xs.update(_clamp(q[0]+sign*(ow+w)/2,xmin,xmax) for sign in (-1,1))
        zs.update(_clamp(q[2]+sign*(od+d)/2,zmin,zmax) for sign in (-1,1))
    def points(values):
        ordered=sorted(values)
        return set(ordered)|{(a+b)/2 for a,b in zip(ordered,ordered[1:])}
    positions=sorted(((x,z) for x in points(xs) for z in points(zs)),
                     key=lambda q:(math.dist(q,(preferred_x,preferred_z)),q))
    for u,v in positions:
        target=[u,h/2,v,p[3]]
        if math.dist(p[:3],target[:3])<=.04 or not _fits(s,key,target,exclude):continue
        # A placement with no physically reachable approach cannot be an
        # automatic carry destination. Keep the actual native collision test.
        if all(k in s for k in ('x','z','yaw')) and not heavy(key):
            import room_paths
            try:room_paths.route(s,room_paths.approach(s,key,target))
            except ValueError:continue
        return target
    raise ValueError('No clear supported placement there')


def _ease(t):
    v = _clamp(t, 0., 1.)
    return v*v*(3-2*v)


def _mix(a, b, f):
    return [u+f*(v-u) for u,v in zip(a,b)]


def _angle(a):
    return math.atan2(math.sin(a), math.cos(a))


def _arc(a, b, t, height=0.):
    v = _mix(a, b, _ease(t))
    v[1] += height*math.sin(PI*t)**2
    return v


def _handle(key, p, body, axis, count,pitch=0.):
    # Project each contact site into the actual moving object's bounds. A
    # wide arm span cannot confer a grip outside a thin edge or small handle.
    if "tool" in OBJECTS[key]:
        return tool_point(key,p,OBJECTS[key]["tool"]["handle"],pitch)
    x,y,z = _edge(key,p,body)
    if count == 2:
        w, _, d = _size(key,p[3])
        spread = min(.18,max(w,d)*.31)
        x = p[0]+_clamp(x-p[0]+axis[0]*spread,-w*.48,w*.48)
        z = p[2]+_clamp(z-p[2]+axis[2]*spread,-d*.48,d*.48)
    return [x,y,z]


def _tool_axes(key,p,body,side,pitch):
    shaft=rotate_local(OBJECTS[key]["tool"]["shaft"],p[3],pitch)
    axis=[side*math.cos(body[2]),0.,-side*math.sin(body[2])]
    dot=sum(a*b for a,b in zip(axis,shaft))
    axis=[a-b*dot for a,b in zip(axis,shaft)]
    norm=math.hypot(*axis)
    if norm<1e-6:
        axis=[shaft[2],0.,-shaft[0]];norm=math.hypot(*axis)
    if norm<1e-6:axis=[float(side),0.,0.];norm=1.
    return [a/norm for a in axis],shaft


def _hands(key, body, target, close, weight, held, pitch, force, count):
    yaw = body[2]
    a, b = math.sin(yaw), math.cos(yaw)
    w, h, d = OBJECTS[key]['size']
    span = min(.044, OBJECTS[key].get('grip', w))
    # Small clearances as the soft pads compress. During approach the
    # articulations are open and no impulse can be transmitted.
    pad_center = span/2+.006
    gap = pad_center+.017*(1-close)
    hands = []
    for side in ((1, -1) if count == 2 else ((1,) if key == 'phone' else (-1,))):
        axis = [side*b, 0., -side*a]
        fan = ([-a,0,-b] if span >= .036 else [a,0,b]) if h < .057 else [0,1,0]
        if "tool" in OBJECTS[key]:axis,fan=_tool_axes(key,target,body,side,pitch)
        x,y,z = _handle(key, target, body, axis, count,pitch)
        c = [x, y, z]
        if key == "phone":
            beta = PI*.5-2.31*held
            fan = [-a*math.sin(beta),math.cos(beta),-b*math.sin(beta)]
        def pad(offset, apart):
            return [v+u*offset+f*apart for v,u,f in zip(c, axis, fan)]
        thumb = pad(gap, .023)
        fingers = [pad(-pad_center-clearance*(1-close), .015*(1.5-i))
                   for i,clearance in enumerate(PAD_CLEARANCES)]
        if key == 'phone':
            # First pinch across the exposed case rim. Roll the phone into the
            # palm while sliding fingers under the case as it clears the table.
            ph = PI*.5*(held-1)-.837*held
            def handset(rx, ry, rz):
                return _local(body, -rx, ry*math.cos(ph)-rz*math.sin(ph),
                              -ry*math.sin(ph)-rz*math.cos(ph))
            def pad_on_phone(p):
                u,v,r = handset(*p)
                return [x+u-body[0], y+v, z+r-body[1]]
            thumb = _mix(thumb, pad_on_phone((-.040,-.008,.011)), held)
            fingers = [_mix(v, pad_on_phone(p), held) for v,p in zip(fingers, (
                (.008,.021,-.009), (.020,.009,-.011), (.032,-.003,-.01), (.033,-.025,-.01)))]
        if key == 'brush':
            # Brush axis rotates with the handle. Move digit centers along
            # that shaft rather than through the spreading bristles.
            for q in [thumb, *fingers, c]:
                u = q[1]-target[1]
                q[1] = target[1]+u*math.cos(pitch)
                q[0] += u*math.sin(pitch)*a
                q[2] += u*math.sin(pitch)*b
        hands.append(dict(side=side, center=c, axis=axis, thumb=thumb, fingers=fingers,
                          close=close, weight=weight, force=force))
    return hands


def _opposition(key, body, obj, hands, held, pitch, count, floor, models):
    """Test predicted pad locations against opposite faces of each handle.

    The contact envelope includes a six-millimetre fingertip radius and the
    measured lateral fit error of the articulated rig. Slipping past the lip
    or missing a finger row eliminates contact regardless of motor effort.
    """
    if len(hands) != count:
        return False
    width = min(.044, OBJECTS[key].get('grip',OBJECTS[key]['size'][0]))
    a, b = math.sin(body[2]), math.cos(body[2])
    for hand in hands:
        if hand['weight'] < .98:
            return False
        side = hand['side']
        axis = (side*b,0.,-side*a)
        is_tool="tool" in OBJECTS[key]
        if is_tool:axis,_=_tool_axes(key,obj,body,side,pitch)
        x,y,z = _handle(key,obj,body,axis,count,pitch)
        if key=='brush':
            y = obj[1]-.02*math.cos(pitch)
            x -= .02*math.sin(pitch)*a
            z -= .02*math.sin(pitch)*b
        if not models[side].possible(body,(x,y,z),floor):
            return False
        gap = width*.5+.006
        def touches(p, sign):
            u,v,w = p[0]-x,p[1]-y,p[2]-z
            normal = sign*sum(q*r for q,r in zip((u,v,w),axis)) if is_tool else sign*side*(u*b-w*a)
            tangential=u*u+v*v+w*w-normal*normal if is_tool else v*v+(u*a+w*b)**2
            # During the roll a thumb can move from the case edge across
            # the bezel; at least one finger must remain on the other edge.
            tolerance = .012+(.004*held if key=='phone' else 0)
            return (normal>0 and abs(normal-gap)<=tolerance and
                    tangential <= .037**2)
        if not touches(hand['thumb'],1) or not any(touches(p,-1) for p in hand['fingers']):
            return False
    return True


def _contact(mass, count, friction, pressure, close, slip, opposing=True):
    """Opposed pad contacts. Return the available sticking force in newtons."""
    if not opposing or slip > .033:
        return 0.
    # Pressure commands a compression of compliant pads once the open gap is
    # fully consumed. Angular finger flexion brings the lateral pads in last.
    thumb = max(0., pressure*close - 6000*.017*(1-close))
    fingers = sum(max(0., pressure*close-6000*gap*(1-close))*.25
                  for gap in PAD_CLEARANCES)
    return 2*count*friction*min(thumb, fingers)


def _probe(mass, count, friction, pressure, drag):
    """Make a 14 mm test tug against the actual load and measure slippage."""
    x = v = 0.
    # Reserve acceleration for the carry. Test a horizontal tug for bulky loads
    # and a vertical pull for smaller objects.
    gravity = G*(.42 if drag else 1.55)
    for idx in range(1, 19):
        t = idx/18
        goal = .014*_ease(t)
        limit = _contact(mass,count,friction,pressure,1,abs(x-goal))/mass
        a = min(limit, gravity + 1700*(goal-x) - 57*v)
        v += DT*(a-gravity)
        x += DT*v
        if x < 0:
            x = v = 0.
    return max(0., .014-x)


def _learn(prior, mass, count, friction, drag):
    """Retain the first reliable grip and adapt if a tray's load changes."""
    force = max(.09, prior.get('force', .09))
    probes = []
    for i in range(9):
        slip = _probe(mass, count, friction, force, drag)
        probes.append([round(force, 5), round(slip, 6)])
        if slip < .0028:
            break
        force = min(142., force*(1.5+1.25*slip/.014))
    return force, probes


def _instructions(s, key, dest, mode, path, drag,tool_path=None):
    body = [s['x'], s['z'], s['yaw']]
    src = pose(s,key)
    floor = platform(s,body[0],body[1])
    scale = PORTRAIT_SCALE if s.get('portrait') else 1.
    if mode in ('release','pick'):
        hand = [*_local(body,.121*scale,1.042*scale+floor,.273*scale), _angle(body[2]+PI)]
        if mode == 'release':
            src = hand
        else:
            dest = hand
    if mode in ('apply','remove','tool_contact'):
        dest = src[:]
    dest = list(dest or pose(s,key))
    if mode == 'move' and drag and abs(dest[1]-src[1]) > .01:
        raise ValueError('Heavy furniture needs a level slide')
    # Each waypoint gives an intended grasp path. Samples of the independent
    # rigid body are computed later from the contacts and gravity.
    way = []
    def add(sec, p, b=body, lift=0., held=0., pitch=0.):
        way.append((sec,list(p),list(b),lift,held,pitch))
    if mode in ('pick','release'):
        add(.91, dest, lift=.076, held=float(mode=='pick'))
    elif mode=='tool_contact':
        if not tool_path:raise ValueError("No observed contact stroke")
        last=src[:3]
        for index,point in enumerate(tool_path):
            # The measured guide determines exact points; speed is the
            # physical stroke or approach pace rather than a task routine.
            contact=0<index<len(tool_path)-1
            speed=.15 if contact else .45
            gap=math.dist(last,point[:3])
            add(max(.2,gap/speed),point[:4],pitch=point[4])
            last=point[:3]
        add(max(.8,math.dist(last,src[:3])/.45),src)
    elif mode in ('apply','remove'):
        def tip(x,y,z):
            return [*_local(body,x*scale,(y-.001)*scale-.04+floor,z*scale+.092), body[2]]
        # A brush recovered from the floor needs a deeper crouch and a
        # slower recovery than one from the vanity.
        approach = max(1., math.dist(src[:3],tip(-.015,1.421,.111)[:3])/.8)
        add(approach,tip(-.015,1.421,.111),pitch=-1.16)
        for point in ((.016,1.421,.111),(-.034,1.438,.106),(-.028,1.462,.104),
                      (.028,1.462,.104),(.034,1.438,.106),(.008,1.437,.115)):
            add(.36*effects.pace(s,point), tip(*point),pitch=-1.16)
        add(approach,dest)
    elif drag:
        dx, dz = dest[0]-src[0], dest[2]-src[2]
        add(max(.9,math.hypot(dx,dz)/.23),dest,[body[0]+dx,body[1]+dz,body[2]])
    else:
        if not path and not reachable(s,key,body,dest):
            import room_paths
            v=room_paths.approach(s,key,dest)
            path=[step[:4] for step in room_paths.walk(s,v)]
        if not path:
            add(max(.97,math.dist(src[:3],dest[:3])/.52),dest,lift=.17)
        else:
            w,h,d = OBJECTS[key]['size']
            reach = .31 + min(.38, d*.24)
            def carry(b):
                return [*_local(b,0,max(1.07,h*.5+.32)+platform(s,b[0],b[1]),reach),src[3]]
            start = carry(body)
            add(max(.86,math.dist(start[:3],src[:3])/.72),start,lift=.068)
            def transport(b,sec):
                nonlocal body
                gap = math.dist(carry(body)[:3],carry(b)[:3])
                add(max(.3, 1.12*sec, math.sqrt(gap*.9), gap/.89,
                        abs(_angle(b[2]-body[2]))/1.6),carry(b),b)
                body = b
            for x,z,yaw,sec in path:
                b = [x,z,yaw]
                # Complete a climb or descent near its physical edge rather
                # than crossing the room with goods still at shelf height.
                distance = math.dist(body[:2],b[:2])
                level = platform(s,*body[:2])
                if distance > .85 and abs(level-platform(s,x,z)) > .25:
                    f = .54/distance if level>.25 else 1-.54/distance
                    transport(_mix(body,b,f),sec*f)
                    sec *= 1-f
                transport(b,sec)
            add(max(.9,math.dist(carry(body)[:3],dest[:3])/.7),dest,body,lift=.075)
    return src, dest, way


def _transport(p, src, linked):
    yaw = p[3]-src[3]
    a,b = math.sin(yaw),math.cos(yaw)
    return {k:[p[0]+x*b+z*a, p[1]+y, p[2]+z*b-x*a, angle+yaw]
            for k,(x,y,z,angle) in linked.items()}


def plan(s, key, destination=None, *, mode='move', path=(), free=None,tool_path=None):
    """Plan with trial contacts. Learning is committed only by finish()."""
    if mode == 'move' and destination is None:
        raise ValueError('Object transport requires a supported destination')
    if mode not in ('move','apply','remove','pick','release','tool_contact'):
        raise ValueError('Unknown grip operation')
    drag = heavy(key)
    src,dest,way = _instructions(s,key,destination,mode,path,drag,tool_path)
    linked = {}
    for child in supported(s,key) if mode=='move' else ():
        x,y,z,a = pose(s, child)
        linked[child] = [x-src[0],y-src[1],z-src[2],a]
    surfaces = []
    for other in OBJECTS:
        if other == key or other in linked or (other == 'phone' and s.get('phoneHeld')):
            continue
        q = pose(s,other)
        ow,oh,od = _size(other,q[3])
        surfaces.append((q[0],q[2],ow*.5,od*.5,_top(other,q)+OBJECTS[key]['size'][1]*.5))
    mass = OBJECTS[key]['mass']+sum(OBJECTS[k]['mass'] for k in linked)
    count = 2 if drag or mass > 1.2 or max(OBJECTS[key]['size'])>.35 else 1
    friction = OBJECTS[key].get('friction',.68)
    prior = s.get('graspSkills',{}).get(key,{})
    force, probes = _learn(prior,mass,count,friction,drag)
    body = [s['x'],s['z'],s['yaw']]
    held, pitch = float(mode=='release'), 0.
    actual_roll,actual_pitch=held,pitch
    import room_paths
    models={side:room_paths.reach_model(s,name,exclude=(key,))
            for side,name in ((1,'left'),(-1,'right'))}
    pos, vel = list(src), [0.]*4
    before = src[:]
    start = 0 if mode=='release' else .73
    end = .22 if mode=='pick' else .94
    pace = prior.get('pace', 1.)
    if pace > 1 and mode=='move':
        way = [(sec*pace, *rest) for sec,*rest in way]
    travel = sum(seg[0] for seg in way)
    steps = 6*math.ceil((start+travel+end)*HZ/6)
    idx, clock, distance = 0, 0., s.get('distance',0.)
    samples = []
    reason = ''
    peak_slip = 0.
    if mode != 'release' and not reachable(s,key,body,src):
        reason = 'The object is beyond reach'
    for frame in range(steps+1):
        t = frame*DT
        while idx < len(way)-1 and t-start-clock >= way[idx][0]:
            sec,before,body,_,held,pitch = way[idx]
            clock += sec
            idx += 1
        sec,nxt,b,arc,hold,tilt = way[idx]
        u = _clamp((t-start-clock)/sec,0.,1.)
        f = _ease(u)
        target = _arc(before,nxt,u,arc)
        target[3] = before[3]+_angle(nxt[3]-before[3])*f
        root = _mix(body,b,f)
        root[2] = body[2]+_angle(b[2]-body[2])*f
        phase = held+(hold-held)*f
        angle = pitch+(tilt-pitch)*f
        leave = t-start-travel
        close = (1. if mode=='release' else _ease((t-.43)/.24))
        weight = 1. if mode=='release' else _ease(t/.445)
        if mode != 'pick':
            close *= 1-_ease((leave-.17)/.19)
            weight *= 1-_ease((leave-.36)/.51)
        if frame == 0:
            prev = root
            last = target
        delta = math.dist(prev[:2],root[:2])
        distance += delta
        prev = root
        slip = math.dist(last[:3],pos[:3])
        opposed = False
        # Check the pad positions at the beginning of the integration step.
        # The commanded next hand target exerts force only via those contacts.
        if close > .01 and not reason:
            pads = _hands(key,root,last,close,weight,phase,angle,0,count)
            opposed = _opposition(key,root,pos,pads,phase,angle,count,platform(s,root[0],root[1]),models)
        cap = _contact(mass,count,friction,force,close,slip,opposed)
        if close==1 and not reason:
            peak_slip = max(peak_slip,slip)
            if slip > .033 or cap==0:
                reason = ('Fingertips missed the grip' if not opposed
                          else 'Lost opposing contact during transport')
                cap = 0
        if frame:
            g = G if not drag else 0.
            accel = [1700*(target[i]-pos[i])+57*((target[i]-last[i])*HZ-vel[i])
                     for i in range(3)]
            accel[1] += g
            # Moving a load across the floor also consumes Coulomb traction.
            traction = min(1., cap / (mass*(math.hypot(*accel)+(.24*G if drag else 0))+1e-9))
            for i in range(3):
                vel[i] += DT*(accel[i]*traction-(g if i==1 else 0))
                pos[i] += DT*vel[i]
            if cap:
                actual_roll,actual_pitch=phase,angle
                torque = 880*_angle(target[3]-pos[3])-42*vel[3]
                vel[3] += DT*torque*traction
                pos[3] += DT*vel[3]
            support = OBJECTS[key]['size'][1]*.5
            if drag:
                support = src[1]
            elif mode != "release" and (t <= start or reason) and math.hypot(pos[0]-src[0],pos[2]-src[2]) < .018:
                support = src[1]
            elif mode != 'pick' and math.hypot(pos[0]-dest[0],pos[2]-dest[2]) < .018 and leave > -.18 and pos[1] > dest[1]-.002:
                support = dest[1]
            elif reason:
                for x,z,rx,rz,top in surfaces:
                    if abs(pos[0]-x)<rx and abs(pos[2]-z)<rz and top <= pos[1]+.05:
                        support = max(support,top)
            if pos[1] <= support:
                pos[1],vel[1] = support,0.
                if not cap:
                    vel[0] *= .55
                    vel[2] *= .55
        if frame%6 == 0:
            if drag and free:
                objects = {**s.get('objects',{}), key:pos, **_transport(pos,src,linked)}
                if not free(dict(s,objects=objects),root[0],root[1]):
                    raise ValueError('Blocked footing for the two-handed slide')
            row = [*root,distance,*target,*pos,actual_roll,actual_pitch,close,weight,cap,delta*HZ]
            samples.append([round(v,6) for v in row])
        last = target
    if math.dist(pos[:3],dest[:3]) > .022:
        reason = reason or 'Object did not settle at destination'
    # A missed grasp is evidence, too. Slow subsequent transports after
    # contact loss; increase pressure only after a measured slip under load.
    missed = bool(reason and peak_slip > .002)
    if missed:
        force = min(142.,force*1.18)
    pace = min(1.65,pace*1.2) if reason else max(1.,pace*.95)
    skill = dict(force=force, pace=pace, lastFailure=reason, attempts=prior.get('attempts',0)+len(probes),
                 successes=prior.get('successes',0)+int(not reason), peakSlip=round(peak_slip,6))
    track = dict(id=key,mode=mode,src=src,linked=linked,hands=count,samples=samples,skill=skill,
                 probes=probes,passed=not reason,reason=reason)
    return dict(grasp=track, duration=steps*DT)


def sample(result, track, progress):
    rows = track['samples']
    t = _clamp(progress,0.,1.)*(len(rows)-1)
    i = min(int(t),len(rows)-2)
    row = _mix(rows[i],rows[i+1],t-i)
    key = track['id']
    body, target, pos = row[:3],row[4:8],row[8:12]
    held,pitch,close,weight,force,speed = row[12:]
    hands = _hands(key,body,target,close,weight,held,pitch,force,track['hands'])
    if key == 'brush' or 'tool' in OBJECTS[key]:
        pos.append(pitch)
    if key not in ('bed','bench','ladder','vanity'):
        result['platform'] = platform(result,body[0],body[1])
    result.update(x=body[0],z=body[1],yaw=body[2],distance=row[3],moving=speed>.003,
                  objects={**result.get('objects',{}),key:pos,**_transport(pos,track['src'],track['linked'])},
                  grip=dict(id=key, hands=hands, held=held,pitch=pitch,contact=force>0))


def finish(s, track):
    """Apply the measured pose, including failed grips, and retain trial feedback."""
    key = track['id']
    final = dict(objects=s.get('objects',{}))
    sample(final,track,1.)
    if track['mode']=='pick' and track['passed']:
        final['objects'] = s.get('objects',{})
    s.update({k:final[k] for k in ('x','z','yaw','distance','objects')})
    s['graspSkills'] = {**s.get('graspSkills',{}), key:track['skill']}
    return track['passed']
