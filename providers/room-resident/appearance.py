"""Short-lived sensory observations from the resident's authenticated rig."""

ZONES = ('leftFront', 'rightFront', 'leftBack', 'rightBack')


def receive(world, data, now):
    """Called with the world lock. A missing hair sample must not discard cloth."""
    s = world.s
    action = s['activity'] or {}
    clock = data.get('clock')
    if (not s.get('silk') or s['paused'] or data.get('revision') != s['roomRevision']
            or data.get('actionId') != action.get('id', '')
            or data.get('outfit') != s['outfit'] or type(clock) not in (int, float)
            or data.get('fitMotionId', '') != (world.fit.motion or {}).get('id', '')):
        return False
    lag = s['clock'] + max(0., now - s['time']) - clock
    if not -.05 <= lag <= 1.5:
        return False
    cloth = world.fit.report(s, data, now)
    if cloth:
        world.fit_samples = getattr(world, 'fit_samples', 0) + 1
    sample = data.get('hair')
    if (not isinstance(sample, dict) or sample.get('style') != s.get('hair')
            or action.get('action') == 'hair'
            or any(type(sample.get(k)) is not int or not 0 <= sample[k] <= 100 for k in ZONES)
            or sum(sample[k] for k in ZONES) != 100
            or clock <= getattr(world, 'hair_clock', -1)):
        return cloth
    world.hair_clock = clock
    world.hair_at = now - max(0., lag)
    world.hair_sample = {k: sample[k] for k in ('style', *ZONES)}
    world.hair_samples = getattr(world, 'hair_samples', 0) + 1
    return True


def hair(world, now):
    s = world.s
    style = s.get('hair')
    reading = dict(style=style, status='unavailable')
    sample = getattr(world, 'hair_sample', None)
    if not sample or sample['style'] != style or (s['activity'] or {}).get('action') == 'hair':
        return reading
    age = now - world.hair_at
    if not s['paused'] and 0 <= age <= 2.6:
        return dict(sample, status='measured')
    if age >= 0:
        reading.update(lastMeasured=sample.copy(), ageSeconds=round(age, 1))
    return reading


def diagnostics(world, now):
    """Owner-only. No thought text, images or phone data."""
    return dict(world.appearance(now), fitSamples=getattr(world, 'fit_samples', 0),
                hairSamples=getattr(world, 'hair_samples', 0),
                recent=world.fit.history[-12:])
