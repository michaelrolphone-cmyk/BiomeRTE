"""Short-lived sensory observations from the resident's authenticated rig."""
import json
import math
import motor
import effects
from pathlib import Path
import select
import subprocess
import time

GROOM_SECONDS = 2.6
ZONES = ('leftFront', 'rightFront', 'leftBack', 'rightBack')


def groom_targets(s):
    # Sides are anatomical. Her left hand supports a held phone.
    sides = ('right',) if s['phoneHeld'] else ('left','right')
    return [f'{side}_{section}_{gesture}'
            for side in sides for section in ('temple','side','length','back')
            # The braid has one spine over the left shoulder. Both temples
            # still have loose locks, even with the lengths tied together.
            if s.get('hair')!='HairBraid' or section=='temple'
            or (side=='left' and section in ('side','length'))
            for gesture in ('tuck','sweep','drape','lift','release')
            if gesture!='release' or f'{side}_{section}' in s.get('hairSet',{})]


def standby_needed(world, now):
    if getattr(world,'execution_service',None) is not None:return False
    if world.s['paused'] or world.fit.held:
        return False
    if world.fit.motion:
        return getattr(world, 'fit_source', None) == 'standby'
    return now - getattr(world, 'renderer_fit_at', -10) > 1.5


def receive(world, data, now, source='renderer'):
    """Called with the world lock. A missing hair sample must not discard cloth."""
    s = world.s
    action = s['activity'] or {}
    scope=data.get('sampleScope')
    if scope is not None and (scope!='body-before-room' or source!='renderer'
            or any(k in data for k in ('motorReport','tool','articulation','gripped'))):
        # Passive body measurements are not a room/material/motor receipt.
        return False
    clock = data.get('clock')
    if (not s.get('silk') or data.get('revision') != s['roomRevision']
            or data.get('actionId') != action.get('id', '')
            or data.get('outfit') != s['outfit'] or type(clock) not in (int, float)
            or data.get('fitMotionId', '') != (world.fit.motion or {}).get('id', '')):
        return False
    # Passive body proposals and receipts use the accepted material owner
    # clock. Wall seconds consumed computing it are not elapsed motion.
    checkpoint=s.get('_wardrobeCheckpoint') or {}
    passive=not action and not world.fit.motion and checkpoint.get('sha256')
    accepted=checkpoint.get('frameClock')
    reference=max(s['clock'],accepted) if passive and type(accepted) in (int,float) and math.isfinite(accepted) else s['clock']+(0. if s['paused'] else max(0.,now-s['time']))
    lag=reference-clock
    if not -.05 <= lag <= 1.5:
        return False
    prior = getattr(world, 'fit_source', None)
    if source == 'standby' and not standby_needed(world, now):
        return False
    # A second solver must never supply the post-release evidence for the
    # first solver's grip. Viewer input cancels the reach before this point.
    if world.fit.motion and prior and prior != source:
        return False
    import articulation
    articulation_ok=source=='renderer' and articulation.receive(world,data.get('articulation'),now,clock)
    if 'motorReport' in data:
        if s['paused'] and not action.get('manualRoomCommand'):return False
        with world.db:
            if not motor.report(world,data['motorReport'],now):
                return False
            if source=='renderer':
                world.renderer_fit_at=now
            world.persist()
        return True
    # Hair and physical contact measurements are passive, independent of
    # the brain pause. Existing autonomous cloth work remains frozen.
    cloth = False if s['paused'] else world.fit.report(s, data, now)
    if cloth:
        if source == 'renderer':
            world.renderer_fit_at = world.fit.at
        if prior and prior != source:
            world.fit.release(now)
        world.fit_source = source
        world.fit.sample_scope=scope or ('body-standby' if source=='standby' else 'room-frame')
        world.fit_samples = getattr(world, 'fit_samples', 0) + 1
    if cloth: effects.sense(world,now,True)
    tool=data.get('tool')
    tool_ok=False
    if source=='renderer' and isinstance(tool,dict):
        import tool_contact
        try:
            sites=tool_contact.validate_sites(tool.get('sites',[]))
            world.tool_sites=sites;world.tool_sites_revision=s['roomRevision']
            tool_ok=bool(sites)
        except ValueError:pass
        observed=tool.get('contact')
        if source=='renderer' and tool_contact.observe_groom(action,observed):tool_ok=True
        fields=('frames','contacts','engagedGuides','travelMm','displacementMm','gripFrames')
        if (isinstance(observed,dict) and action.get('action')=='tool_contact'
                and observed.get('actionId')==action.get('id') and observed.get('tool')==action.get('target')
                and all(type(observed.get(k)) in (int,float) and math.isfinite(observed[k]) and observed[k]>=0 for k in fields)):
            prior=getattr(world,'observed_tool_contact',None) or {}
            if prior.get('actionId')!=action['id'] or observed['frames']>=prior.get('frames',0):
                world.observed_tool_contact={k:observed[k] for k in fields}
                world.observed_tool_contact.update(actionId=action['id'],tool=observed['tool'],surface=observed.get('surface'),
                                                   revision=s['roomRevision'],observedAt=now)
                tool_ok=True
    sample = data.get('hair')
    if (not isinstance(sample, dict) or sample.get('style') != s.get('hair')
            or action.get('action') == 'hair'
            or any(type(sample.get(k)) is not int or not 0 <= sample[k] <= 100 for k in ZONES)
            or sum(sample[k] for k in ZONES) != 100
            or (getattr(world,'hair_revision',None)==s['roomRevision']
                and (clock < getattr(world,'hair_clock',-1) or
                     not s['paused'] and clock==getattr(world,'hair_clock',-1)))):
        return cloth or tool_ok or articulation_ok
    world.hair_clock = clock
    world.hair_revision=s['roomRevision']
    world.hair_at = now - max(0., lag)
    world.hair_sample = {k: sample[k] for k in ('style', *ZONES)}
    world.hair_sample_scope=scope or ('body-standby' if source=='standby' else 'room-frame')
    world.hair_samples = getattr(world, 'hair_samples', 0) + 1
    effects.sense(world,now,cloth)
    return True


def hair(world, now):
    s = world.s
    style = s.get('hair')
    reading = dict(style=style, status='unavailable')
    sample = getattr(world, 'hair_sample', None)
    if not sample or sample['style'] != style or (s['activity'] or {}).get('action') == 'hair':
        return reading
    age = now - world.hair_at
    if 0 <= age <= 2.6:
        return dict(sample,status='measured',sampleScope=getattr(world,'hair_sample_scope','unknown'))
    if age >= 0:
        reading.update(lastMeasured=sample.copy(), ageSeconds=round(age, 1),sampleScope=getattr(world,'hair_sample_scope','unknown'))
    return reading


def diagnostics(world, now):
    """Owner-only. No thought text, images or phone data."""
    return dict(world.appearance(now), fitSamples=getattr(world, 'fit_samples', 0),
                hairSamples=getattr(world, 'hair_samples', 0),
                source=getattr(world, 'fit_source', None),
                recent=world.fit.history[-12:])


def geometry(world, now):
    """Pass only pose and wardrobe inputs to the local solver."""
    from world import sample
    state = sample(world.s, now)
    keys = ('silk clock physicalEpoch physicalStop physicalElapsed motionDuration roomRevision outfit hair hairSet hairContactPlaced hairMotion makeup action actionId target progress '
            'x z yaw distance posture objects platform phoneHeld step walkSegment moving '
            'grip touch lens captureKind joints jointOffsets directArticulation directExpression policyGeneration nativeBodyPose nativeBodyPosture policyBodyPose motionTrack sequence paused motor').split()
    pose = {k: state[k] for k in keys if k in state}
    if world.fit.motion:
        pose['fitMotion'] = world.fit.sample(now)
    return pose


def _read(proc, stop, timeout):
    end = time.monotonic() + timeout
    while not stop.is_set() and time.monotonic() < end:
        if select.select([proc.stdout], [], [], .25)[0]:
            line = proc.stdout.readline(4096)
            if not line.endswith(b'\n'):
                raise OSError('solver ended')
            return json.loads(line)
    raise TimeoutError('solver timeout')


def standby(service):
    """Solve the enrolled mesh locally if the graphics process stalls.

    Keep one request in flight. Never wait for Node while holding the world
    lock. A healthy browser takes priority and an unused child exits.
    """
    world, stop = service.world, service.stop
    cmd = ['node', str(Path(__file__).with_name('appearance_rig.mjs')),
           str((service.data/'models/portrait.gz').resolve()), service.portrait]
    def needed():
        return (not (service.fabric and service.fabric[-1]['phase'] != 'end')
                and standby_needed(world, time.time()))
    while getattr(world,'execution_service',None) is None and not stop.wait(.15):
        with world.lock:
            if not needed():
                continue
        try:
            with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL) as proc:
                try:
                    if _read(proc, stop, 65) != {'ready': True}:
                        raise ValueError('solver failed to start')
                    last = time.monotonic()
                    while not stop.is_set() and getattr(world,'execution_service',None) is None:
                        start = time.monotonic()
                        with world.lock:
                            pose = geometry(world, time.time()) if needed() else None
                        if pose is None:
                            if start - last > 45:
                                break
                            stop.wait(.15)
                            continue
                        last = start
                        proc.stdin.write(json.dumps(pose, separators=(',', ':')).encode()+b'\n')
                        proc.stdin.flush()
                        data = _read(proc, stop, 8)
                        with world.lock:
                            if needed():
                                receive(world, data, time.time(), 'standby')
                            warm = not world.fit.fresh(world.s, time.time())
                        interval = .08 if warm or pose.get('fitMotion') else .14 if pose['moving'] else .28
                        stop.wait(max(.01, interval - (time.monotonic() - start)))
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(2)
                        except subprocess.TimeoutExpired:
                            proc.kill()
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            if not stop.is_set():
                print('Room standby solver retry', type(exc).__name__, flush=True)
                stop.wait(4)
