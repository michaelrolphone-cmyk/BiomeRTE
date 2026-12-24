"""Portable light and handset cradle, measured from the supporting surface."""
import math

import grasp
import room_paths


PARAMETER_UNITS = {
    'height': 'Inches of extension above the 20 cm collapsed head, measured from its supporting surface (0–84 inches; actual clearance matters).',
    'pan': 'Degrees: 0 faces +Z, 90 faces +X, -90 faces -X.',
    'tilt': 'Degrees: positive aims upward, negative downward.',
    'kelvin': 'Color temperature in kelvins: 2700 warm, 6500 cool.',
    'brightness': 'Percent of full light output.',
    'x': 'Horizontal X position in room metres.',
    'z': 'Horizontal Z position in room metres.',
}
SET_DESCRIPTION = ('Adjust light settings. Height is inches of extension above the 20 cm collapsed head; '
                   'pan and tilt are degrees (0 pan faces +Z, 90 faces +X; positive tilt is up), '
                   'brightness is percent, color temperature is kelvins.')
MOVE_DESCRIPTION = ('Move to floor, vanity or bench. Give both x and z in room metres, or omit both for a clear spot. '
                    'Existing height, pan, tilt, light state, brightness and color are retained; '
                    'the chosen position must have physical clearance.')
GUIDE = (SET_DESCRIPTION + ' ' + MOVE_DESCRIPTION +
         ' Mount picks up the phone and secures it; unmount returns it to your hand.')
LIMITS = dict(height=(0,84),pan=(-180,180),tilt=(-90,90),kelvin=(2700,6500),brightness=(0,100))
# Open floor at the end of the rug, with alternate positions if rearranged.
FLOOR = ((-.94,2.10),(1.22,-1.05),(2.26,.05),(-1.46,1.66),(.50,2.14))
BASE_RADIUS = .098
HEAD_RADIUS = .17


def mounted(s):
    return bool((s.get('ringLight') or {}).get('mounted'))


def facing(s,x,z):
    light=s['ringLight']
    return math.atan2(light['x']-x,light['z']-z)


def _surface(s,support):
    if support=='bench' and 'cushion' in grasp.supported(s,'bench'):
        return 'cushion'
    return support


def _surface_height(s,support,x,z):
    if support=='floor':
        cx,_,cz,h=grasp.pose(s,'rug')
        dx,dz=x-cx,z-cz
        u,v=math.cos(h),math.sin(h)
        return .009 if ((u*dx-v*dz)/1.84)**2+((v*dx+u*dz)/1.425)**2<=1 else 0.
    key=_surface(s,support)
    p=grasp.pose(s,key)
    w,_,d=grasp.OBJECTS[key]['size']
    dx,dz=x-p[0],z-p[2]
    u,v=math.cos(p[3]),math.sin(p[3])
    if abs(u*dx-v*dz)+BASE_RADIUS>w/2 or abs(v*dx+u*dz)+BASE_RADIUS>d/2:
        return None
    return grasp._top(key,p)


def _clear(s,x,y,z,height):
    if abs(x)>2.8 or abs(z)>2.3: return False
    center=y+.2+.0254*height
    if center+HEAD_RADIUS>2.93: return False  # 1 cm ceiling clearance
    # The master light switch is built into the vanity, outside the
    # movable-object catalog. Reserve its full round bezel.
    u,v,_=room_paths.anchored(s,'vanity',(-.54,-1.96,0.))
    if math.hypot(x-u,z-v)<BASE_RADIUS+.051: return False
    for key in grasp.OBJECTS:
        if key=='rug': continue
        cx,cy,cz,h=grasp.pose(s,key)
        w,b,d=grasp._size(key,h)
        if cy+b/2<=y+.001 or cy-b/2>center+HEAD_RADIUS: continue
        # A disc foot and slim mast can sit alongside a low cosmetic case
        # even when the larger swivel head projects over its edge.
        if key=='compact':
            # Its circular case and the upright mirror behind it do not
            # occupy the front corners of their combined bounding box.
            if math.hypot(x-cx,z-cz)<BASE_RADIUS+.07: return False
            u,v,_=room_paths.anchored(s,'compact',(.195,-2.24,0.))
            r=math.hypot(x-u,z-v)-.07
        else:
            r=math.hypot(max(0,abs(x-cx)-w/2),max(0,abs(z-cz)-d/2))
        if r<BASE_RADIUS+.002 or math.hypot(r,max(0,abs(center-cy)-b/2))<HEAD_RADIUS+.002:
            return False
    return True


def _positions(s,support,d):
    if 'x' in d or 'z' in d:
        if any(type(d.get(k)) not in (int,float) or not -3<=d[k]<=3 for k in ('x','z')):
            raise ValueError('Give both x and z in room metres')
        yield d['x'],d['z']
    elif support=='floor':
        yield from FLOOR
        # A rearranged room can occupy all preset spots on first upgrade.
        for row in range(-5,6):
            for column in range(-6,7):
                yield column*.4,row*.4
    else:
        cx,_,cz,h=grasp.pose(s,support)
        # Try the gap between the phone and brush before scanning the top.
        for dz in ((.148,.16,.12,.06,0.,-.08,-.16) if support=='vanity' else (0.,.15,-.15,.30,-.30)):
            for dx in ([-.11]+[i*.025 for i in range(-27,29)] if support=='vanity' else [.135,.08,0.,-.08]):
                yield cx+dx*math.cos(h)+dz*math.sin(h),cz+dz*math.cos(h)-dx*math.sin(h)


def _place(s,d,light):
    support=d.get('support','floor')
    if support not in ('floor','vanity','bench'):
        raise ValueError('Choose floor, vanity or bench')
    for x,z in _positions(s,support,d):
        y=_surface_height(s,support,x,z)
        if y is None: continue
        height=d.get('height',light.get('height',round((1.39-y-.20)/.0254,1)))
        if not _clear(s,x,y,z,height): continue
        if support=='floor' and math.hypot(x-s['x'],z-s['z'])<.39 and 'x' not in d: continue
        tx,tz,_=room_paths.anchored(s,'rug',(0.,.76,0.))
        light.update(support=support,x=x,z=z,baseY=y,height=height,
                     pan=d.get('pan',light.get('pan',round(math.degrees(math.atan2(tx-x,tz-z)),2))),
                     tilt=d.get('tilt',light.get('tilt',0.)))
        return light
    raise ValueError('No clear supported placement. Try a lower height or another spot.')


def initial(s):
    light=dict(on=False,kelvin=4500,brightness=65,mounted=False)
    return _place(s,{},light)


def stance(s,light):
    """Approach the front of the clamp, lowering the head before handoff."""
    reach_scale = grasp.PORTRAIT_SCALE / (1.524 / 1.54102) if s.get('portrait') else 1.
    for step in range(13):
        for side in (1,-1):
            a=math.radians(light['pan']+side*step*15)
            for nominal_gap in ((.44,.51) if light['support']=='floor' else (.44,.51,.58,.65)):
                gap=nominal_gap*reach_scale
                x=light['x']+gap*math.sin(a)
                z=light['z']+gap*math.cos(a)
                if room_paths.free(s,x,z):
                    return x,z,math.atan2(light['x']-x,light['z']-z)
    raise ValueError('No free approach to the light')


def plan(s,d):
    t=d['target']
    light=s['ringLight'].copy()
    for key,(lo,hi) in LIMITS.items():
        if key in d:
            if type(d[key]) not in (int,float) or not lo<=d[key]<=hi:
                raise ValueError(f'Choose {key} from {lo} to {hi}')
            light[key]=d[key]
    if 'on' in d:
        if type(d['on'])!=bool: raise ValueError('Use true or false for on')
        light['on']=d['on']
    if t!='move' and {'x','z','support'} & d.keys():
        raise ValueError('Use move for a different position')
    if t=='move':
        _place(s,d,light)
        # Once lifted, its former footprint is walkable.
        moving=dict(s,ringLight=None)
        steps=room_paths.walk(moving,stance(moving,light))
        poses=[(s['x'],s['z'],s['yaw'],2.,0.),*steps]
        return 4.+sum(p[3] for p in steps),poses,light
    # A newly displaced prop must never prevent unlatching the handset
    # or switching off the light. Recheck clearance when extending it.
    if 'height' in d and not _clear(s,light['x'],light['baseY'],light['z'],light['height']):
        raise ValueError('The light needs more clearance. Try a lower height or move it.')
    if t in ('mount','unmount'):
        if t=='mount' and not s['phoneHeld']: raise ValueError('Pick up the phone first')
        light['mounted']=t=='mount'
        return 4.,[],light
    return 1.4+abs(light['height']-s['ringLight']['height'])/32,[],light


def _blend(src,end,f):
    out=src.copy()
    for key in (*LIMITS,'x','z','baseY'):
        delta=end[key]-src[key]
        if key=='pan': delta=(delta+180)%360-180
        out[key]=src[key]+delta*f
    out['pan']=(out['pan']+180)%360-180
    if f>=.5: out.update(on=end['on'],support=end['support'])
    return out


def _grip(p,light,weight):
    # Opposing finger pads encircle the lower mast. Leave the phone hand
    # free, including when the handset is already latched in the clamp.
    axis=[-math.cos(p['yaw']),0.,math.sin(p['yaw'])]
    center=[light['x'],light['baseY']+.28,light['z']]
    def pad(sign,y):
        return [center[0]+sign*.021*axis[0],center[1]+y,center[2]+sign*.021*axis[2]]
    hand=dict(side=-1,axis=axis,center=center,thumb=pad(1,.02),
              fingers=[pad(-1,.015*(1.5-i)) for i in range(4)],weight=weight,close=weight)
    return dict(id='ring_light',hands=[hand],contact=weight==1)


def sample(p,a):
    src,end=p['ringLight'],a['ringTarget']
    f=p['progress']
    t=f*a['duration']
    remaining=a['duration']-t
    ease=grasp._ease
    light=_blend(src,end,ease(f))
    if a['target']=='move':
        # Collapse for transport, close the fingers, lift clear of the
        # tabletop, walk along the planned path, then reverse on arrival.
        h=p['yaw']
        carried=dict(light,x=p['x']+.37*math.sin(h),z=p['z']+.37*math.cos(h),baseY=.88,
                     height=14.,tilt=0.)
        if t<2. or remaining<2.:
            dt=min(t,remaining)
            floor=src if t<2. else end
            prepared=dict(floor,height=14.,tilt=0.)
            light=_blend(_blend(floor,prepared,ease(dt/.7)),carried,ease((dt-1.)/1.))
            light['baseY']=floor['baseY']+(.88-floor['baseY'])*ease((dt-1.)/.72)
        else: light=carried
        p['grip']=_grip(p,light,ease((min(t,remaining)-.45)/.55))
    elif a['target'] in ('mount','unmount'):
        # Bring even a fully extended cradle down to chest height and
        # face it towards the approaching hand before exchanging the phone.
        chest=1.08*(grasp.PORTRAIT_SCALE/(1.524/1.54102) if p.get('portrait') else 1.)
        ready=dict(light,height=max(0.,(chest-light['baseY']-.2)/.0254),
                   pan=math.degrees(p['yaw'])%360-180,tilt=0.)
        light=_blend(light,ready,ease(min(t,remaining)/1.1))
        mix=ease((t-1.1)/1.8)
        if a['target']=='unmount': mix=1.-mix
        light['mounted']=mix>=1.
        p.update(phoneHeld=mix<1.,ringPhoneMix=mix)
    p['ringLight']=end.copy() if f>=1 else light


def follow(s,p,track):
    """Keep the foot planted through a furniture slide or a cushion move."""
    light=p['ringLight']
    key=_surface(s,light['support'])
    if key=='floor':
        if track['id']=='rug':
            light['baseY']=_surface_height(p,'floor',light['x'],light['z'])
        return
    if key!=track['id'] and key not in track['linked']: return
    x,y,z,yaw=grasp.pose(s,key)
    u,v,w,h=grasp.pose(p,key)
    dx,dz=light['x']-x,light['z']-z
    c,b=math.cos(h-yaw),math.sin(h-yaw)
    light.update(x=u+dx*c+dz*b,z=w+dz*c-dx*b,baseY=light['baseY']+v-y,
                 pan=(light['pan']+math.degrees(h-yaw)+180)%360-180)
