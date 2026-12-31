"""Choose extra Cycles exposures from the immutable Room shutter timeline.

This runs before rendering. Signals describe changes in the recorded rig,
handset, lights and props, not a visibility analysis of the final pixels.
"""
import math


def _number(value, default=0.):
    return value if type(value) in (float, int) and math.isfinite(value) else default


def _smooth(t, start=0., end=1.):
    u = min(1., max(0., (t-start)/(end-start)))
    return u*u*(3-2*u)


def _joints(features, joints, weight):
    for name, axes in (joints or {}).items():
        if isinstance(axes, (list, tuple)):
            for axis, degrees in enumerate(axes):
                key = ('joint', name, axis)
                features[key] = features.get(key, 0.) + weight*_number(degrees)/30


def _body(features, state, t):
    motor = state.get('motor') or {}
    for axis, value in enumerate(motor.get('reach') or ()):
        features['reach',axis] = _number(value)/.18
    pose = motor.get('pose')
    if pose:
        # garments.js packs one quaternion per bone then pelvis translation.
        # q and -q represent the same rotation. Project onto q*q^T so even
        # a sign change near half a turn cannot create a false motion peak.
        for i in range(0, len(pose)-3, 4):
            q = pose[i:i+4]
            norm = sum(x*x for x in q)
            if norm:
                for j in range(4):
                    for k in range(j+1):
                        features['rotation',i,j,k] = q[j]*q[k]/norm/.23
        for axis, value in enumerate(pose[-3:]):
            features['pelvis',axis] = value/.20
        return
    track = state.get('motionTrack')
    if track:
        # Sample the moving pose like performTrack in web/motion.js. The
        # complete list of knots can be unchanged for the whole recording.
        i = next((i for i,k in enumerate(track) if k['at'] >= t), len(track))
        a, b = track[max(i-1,0)], track[min(i,len(track)-1)]
        u = (t-a['at'])/(b['at']-a['at']) if a['at'] != b['at'] else 0.
        u = u*u*u*(u*(u*6-15)+10)
        _joints(features, a.get('joints'), 1-u)
        _joints(features, b.get('joints'), u)
        features['pitch'] = ((1-u)*a.get('pitch',0)+u*b.get('pitch',0))/30
    elif state.get('joints'):
        envelope = _smooth(t,.04,.28)*(1-_smooth(t,.72,.96)) if state.get('action')=='pose' else 1.
        _joints(features, state['joints'], envelope)


def _features(state):
    # One normalized unit is a significant excursion. Positions are metres,
    # body yaw is radians, ring pan/tilt and joint edits are degrees.
    f = {}
    t = min(1., max(0., _number(state.get('progress'))))
    for key in ('x','z','platform'):
        f[key] = _number(state.get(key))/.25
    def angle(key, radians, tolerance):
        f[key,'cos'] = math.cos(radians)/tolerance
        f[key,'sin'] = math.sin(radians)/tolerance
    angle('yaw', _number(state.get('yaw')), .4)
    _body(f, state, t)

    # Ignore script IDs, time, raw progress and passive breathing. These
    # fields alone say nothing about an actual change to the image.
    for key in ('posture','phoneHeld','closetOpen','outfit','hair','makeup'):
        if key in state:
            f[key,state[key]] = 1.
    blend = _smooth(t)
    for suffix, weight in (('',1-blend), ('Target',blend)):
        name = state.get('expression'+suffix, state.get('expression'))
        strength = _number(state.get('expressionStrength'+suffix), _number(state.get('expressionStrength'),1.))
        if name and name != 'Rest':
            key = ('expression',name)
            f[key] = f.get(key,0.) + weight*strength/.5
        channels = state.get('faceChannels'+suffix, state.get('faceChannels')) or {}
        for name, value in channels.items():
            key = ('face',name)
            f[key] = f.get(key,0.) + weight*_number(value)/.45
    for name, value in ((state.get('motor') or {}).get('controls') or {}).items():
        f['motor',name] = _number(value)/(.3 if name.startswith('head_') else .5)

    grip = state.get('grip') or {}
    if grip.get('id'):
        f['grip',grip['id']] = 1.
        f['contact'] = float(bool(grip.get('contact')))
        f['held'] = _number(grip.get('held'))/.6
        for hand in grip.get('hands') or ():
            for axis, value in enumerate(hand.get('center') or ()):
                f['grasp',hand.get('side'),axis] = _number(value)/.14
    f['toolContact'] = float(bool(state.get('toolContact')))
    for name, pose in (state.get('objects') or {}).items():
        if isinstance(pose, (list, tuple)):
            for axis, value in enumerate(pose[:3]):
                f['position',name,axis] = _number(value)/(.08 if name=='phone' else .16)
            if len(pose)>3:
                angle(('prop',name), _number(pose[3]), .5)

    ring = state.get('ringLight') or {}
    f['mounted'] = float(bool(ring.get('mounted')))
    if ring.get('mounted') or ring.get('on'):
        for key in ('x','z'):
            f['ring',key] = _number(ring.get(key))/.12
        f['ringY'] = (_number(ring.get('baseY'))+.0254*_number(ring.get('height')))/.12
        angle('pan',math.radians(_number(ring.get('pan'))),.30)
        f['tilt'] = _number(ring.get('tilt'))/16
    f['ringOn'] = float(bool(ring.get('on')))
    if ring.get('on'):
        f['brightness'] = _number(ring.get('brightness'))/30
        f['kelvin'] = _number(ring.get('kelvin'))/1200
    lamp = bool(state.get('lamp'))
    if state.get('action')=='switch_lamp' and t>.5:
        lamp = not lamp
    f['lamp'] = float(lamp)
    for name, value in (state.get('room') or {}).items():
        if type(value) in (int,float):
            target = (state.get('roomTarget') or {}).get(name)
            f['room',name] = (value+blend*(_number(target,value)-value))/30
        elif isinstance(value,str):
            f['room',name,value] = 1.
    return f


def select_keyframes(plan, mandatory):
    """Retain every window boundary and subdivide intervals with motion peaks."""
    anchors = sorted(set(mandatory))
    timeline = plan.get('timeline')
    if timeline is None:
        return anchors
    if len(timeline) != plan['frames']:
        raise ValueError('Incomplete recorded timeline')
    state = dict(plan['state'])
    frames = []
    for change in timeline:
        # Match createStudio's shallow delete-before-assign replay exactly.
        for key in change['remove']:
            state.pop(key,None)
        state.update(change['set'])
        frames.append(_features(state))

    # Discard constant and sub-threshold tracks (usually most of the room).
    keys = set().union(*(row.keys() for row in frames))
    signals = []
    for key in keys:
        values = [row.get(key,0.) for row in frames]
        if max(values)-min(values) >= 1.:
            signals.append(values)
    if not signals:
        return anchors

    # Leave the four history frames at each Wan join free of extra anchors.
    # Quarter-second separation also suppresses nearby duplicate peaks.
    gap = max(5,round(plan['fps']/4))
    radius = max(1,round(plan['fps']/8))
    pending = list(zip(anchors,anchors[1:]))
    while pending:
        left,right = pending.pop()
        def importance(i):
            arrival = departure = jump = error = speed = 0.
            u = (i-left)/(right-left)
            for values in signals:
                a,v,b = values[left],values[i],values[right]
                arrival = max(arrival,abs(v-a))
                departure = max(departure,abs(v-b))
                jump = max(jump,abs(v-values[i-1]))
                error = max(error,abs(v-(a+u*(b-a))))
                speed = max(speed,abs(values[i+radius]-values[i-radius]))
            # A turn may involve arriving along one axis and leaving along
            # another. Compare the whole pose with each enclosing exposure.
            # A fast but straight path needs less subdivision than a turn.
            novelty = min(arrival,departure)
            score = max(jump,min(novelty,error),min(novelty/3,speed))
            return round(score,8), round(novelty,8), -abs(2*i-left-right)
        if right-left >= 2*gap:
            peak = max(range(left+gap,right-gap+1),key=importance)
            if importance(peak)[0] >= 1.:
                anchors.append(peak)
                pending.extend(((left,peak),(peak,right)))
    return sorted(anchors)
