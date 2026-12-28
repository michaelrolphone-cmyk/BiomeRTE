"""Body-relative cloth observations. Preferences persist, sensor readings do not."""
import math
import uuid

import appearance
import performance


def regions(outfit):
    return [k for k in performance.adjustments(outfit)
            if k not in ('smooth', 'both_trouser_cuffs') and not (outfit == 'Swim' and k == 'hem')]


def tolerance(name):
    # Millimetres. A loose hem can move further than a narrow shoulder tape.
    if name.endswith('_strap'):
        return 12
    if name == 'waist':
        return 18
    return 25 if name == 'hem' else 22


def correction(name, position, goal):
    up = goal[0] - position[0]
    out = goal[1] - position[1] if name.endswith('_strap') else 0
    # A newly donned strap rides higher and closer to the neck before
    # sliding onto the shoulder. Treat the supported shoulder as an interval,
    # so the hand never pushes a naturally settling strap off the shoulder.
    if name.endswith('_strap') and goal == [0, 0] and position[1] <= 0:
        out = max(0, out - 34)
        if position[1] < -4:
            up = max(0, up) + min(0, up + 19)
    return up, out


def preferred(state, name):
    return state.get('fitPreferences', {}).get(state['outfit'], {}).get(name, [0, 0])


REACH_SECONDS = 2.5


def _available(body, action, start, end):
    """Which hands can be borrowed over this interval of the foreground action?"""
    if action.get('groom') and start < appearance.GROOM_SECONDS:
        return set()
    kind = action.get('action')
    if body['posture'] == 'lying' or kind not in (None, 'wait', 'walk', 'look', 'express',
            'memory', 'dance', 'pose', 'practice', 'routine', 'explore'):
        return set()
    free = {'R'} if body['phoneHeld'] else {'L', 'R'}
    # Protect an intentional hand pose, a balance and every approach to
    # floor support or flight, including the transfer between key poses.
    def reserve(frame):
        if (frame.get('support', 'both') != 'both' or frame.get('hands')
                or frame.get('jump') or frame.get('pitch')):
            free.clear()
        for key, angles in frame.get('joints', {}).items():
            if key.startswith(('UpperArm', 'Forearm', 'Hand', 'Thumb', 'Index', 'Middle', 'Ring', 'Little')):
                if any(abs(v) > (16 if key.startswith('UpperArm') else 5) for v in angles):
                    free.discard(key[-1])
    if kind == 'pose':
        if action.get('target') == 'balance':
            return set()
        reserve(action)
    track = action.get('motionTrack', ())
    for prev, node in zip(track, track[1:]):
        if prev['at'] * action['duration'] <= end and node['at'] * action['duration'] >= start:
            reserve(prev)
            reserve(node)
    return free


def hands(state, name, now, seconds=REACH_SECONDS):
    """Choose a free hand without reserving or stretching the foreground timeline."""
    action = state['activity'] or {}
    if action.get('action') in ('adjust', 'change'):
        return []  # An explicit garment instruction owns the whole sequence.
    elapsed = max(0., now - action.get('start', now))
    moving = action.get('action') not in (None, 'wait')
    if action.get('phases'):
        # A walk to another task is usable until its next grasp or transition.
        # The enclosing state may still show a phone that was put down earlier.
        free = {'L', 'R'}
        for phase in action['phases']:
            part = phase['motion']
            if elapsed < part['duration']:
                free &= _available(phase['before'], part, max(0., elapsed), elapsed + seconds)
                if elapsed + seconds <= part['duration']:
                    break
            elapsed -= part['duration']
    else:
        free = _available(state, action, elapsed, elapsed + seconds)
    if name.endswith('_cuff'):
        # Trouser cuffs need a planted crouch. Sleeves need the other arm offered.
        if moving or len(free) != 2 or state['posture'] != 'standing':
            return []
        left = name.startswith('left_')
        return ['L' if left == ('trouser' in name) else 'R']
    options = ['both'] if name == 'waist' and len(free) == 2 and not moving else []
    # Prefer the opposite hand for a shoulder reach. Keep the other arm
    # swinging on a walk or dance, even when both hands are available.
    return options + [h for h in ('LR' if name == 'right_strap' else 'RL') if h in free]


# Fractions of a full day's energy. Seated recovery is deliberately
# slower than reclining, and neither replaces sleep.
def energy_rate(posture, action):
    if action == 'sleep':
        return 1/27000
    if action in (None, 'phone', 'phone_result', 'read', 'text', 'wait', 'memory', 'look'):
        if posture == 'lying':
            return 1/43200
        if posture == 'sitting':
            return 1/72000
    return -1/63000


def energy_sense(state):
    # Sensory input only. No action, threshold or posture preference.
    rate = energy_rate(state['posture'], (state.get('activity') or {}).get('action'))
    return dict(fraction=round(state['energy'], 4), changePerHour=round(rate * 3600, 4))


class Fit:
    def __init__(self, history=None):
        self.motion = None
        self.history = history if history is not None else []
        self.clock = self.at = None
        self.outfit = None
        self.offsets = {}
        self.since = {}
        self.held = False
        self.rest_until = 0.
        self.last_reach = float("-inf")
        self.cooldown = {}
        self.misses = {}
        self.last = None
        self.for_wear = {}
        self.adopt = {}

    def goal(self, state, name):
        return self.for_wear.get(name, preferred(state, name))

    def expect_adjustment(self, state, action, now):
        # Remember an intentional roll for this wearing only. Never adopt
        # a viewer drag or automatic correction as a permanent preference.
        if action.get('failure') or self.held:
            return
        target = action['target']
        names = ('left_trouser_cuff', 'right_trouser_cuff') if target == 'both_trouser_cuffs' else (target,)
        self.adopt = {k: now + 5 for k in names if k in regions(state['outfit'])}

    def fresh(self, state, now):
        return (self.at is not None and self.outfit == state['outfit']
                and 0 <= now - self.at <= 2.6)

    def release(self, now):
        self.since.clear()
        self.adopt.clear()
        self.rest_until = max(self.rest_until, now + 2.)

    def report(self, state, data, now):
        """Accept only a recent, ordered measurement of this exact rendered motion."""
        if not state.get('silk') or state['paused'] or not isinstance(data, dict):
            return False
        a = state['activity'] or {}
        clock, offsets, held = data.get('clock'), data.get('offsets'), data.get('held')
        motion = self.motion
        if (data.get('fitMotionId', '') != (motion['id'] if motion else '')
                or type(data.get('gripped', False)) is not bool):
            return False
        current = state['clock'] + max(0, now - state['time'])
        if (data.get('outfit') != state['outfit'] or a.get('action') == 'change'
                or data.get('actionId') != a.get('id', '') or type(held) is not bool
                or type(clock) not in (int, float) or not -.05 <= current - clock <= 1.5
                or self.clock is not None and clock <= self.clock
                or not isinstance(offsets, dict) or not offsets
                or offsets.keys() - set(regions(state['outfit']))):
            return False
        positions = {}
        for name, pair in offsets.items():
            if (not isinstance(pair, list) or len(pair) != 2 or
                    not all(type(v) in (int, float) and -500 <= v <= 500 for v in pair)):
                return False
            positions[name] = [round(v) for v in pair]
        if held or self.held:
            self.release(now)
        elif not self.fresh(state, now):
            # Fresh readings must settle again. Preserve a short, intentional
            # wear preference even if the renderer missed the actual roll.
            self.since.clear()
            self.rest_until = max(self.rest_until, now + 2.)
        self.clock, self.at = clock, now - max(0, current - clock)
        self.outfit, self.held, self.offsets = state['outfit'], held, positions
        if motion and held:
            self.cancel(now)
        elif motion and data.get('gripped') and self.at >= motion['start']:
            motion['gripped'] = True
        # Keep sensing drift while moving or while a hand is busy. The
        # scheduler tests hand availability separately when choosing a reach.
        if motion or held or now < self.rest_until or a.get('action') == 'adjust':
            self.since.clear()
            return True
        sustained = {}
        for name, pos in positions.items():
            if self.adopt.pop(name, 0) > now:
                self.for_wear[name] = pos.copy()
            delta = correction(name, pos, self.goal(state, name))
            distance = math.hypot(*delta)
            if distance <= tolerance(name) * .55:
                self.misses.pop(name, None)
            if distance < tolerance(name):
                continue
            # A swinging edge passing through both extremes is not steady drift.
            start, old = self.since.get(name, (self.at, delta))
            if sum(x*y for x, y in zip(old, delta)) < .6 * distance * math.hypot(*old):
                start, old = self.at, delta
            sustained[name] = start, old
        self.since = sustained
        return True

    def observe(self, state, now):
        info = {'outfit': state['outfit'], 'status': 'unavailable'}
        if self.last:
            info['lastCheck'] = self.last.copy()
        if self.at is None or self.outfit != state['outfit']:
            return info
        info['ageSeconds'] = round(max(0., now - self.at), 2)
        info['sampleScope']=getattr(self,'sample_scope','unknown')
        readings = {k: {'at': pos.copy(), 'prefer': self.goal(state, k).copy()}
                    for k, pos in self.offsets.items()}
        if not self.fresh(state, now):
            info.update(status='stale', lastKnownMillimetres=readings)
            return info
        info['millimetres'] = readings
        shifted = [k for k, v in self.offsets.items()
                   if math.hypot(*correction(k, v, self.goal(state, k))) >= tolerance(k)]
        info['status'] = ('held' if self.held else 'adjusting' if self.motion or (state['activity'] or {}).get('action') == 'adjust'
                          else 'settling' if now < self.rest_until
                          else 'shifted' if shifted else 'comfortable')
        if shifted:
            info['shifted'] = shifted
        return info

    def preference(self, state, name, setting, now):
        if (not self.fresh(state, now) or self.held or self.motion or now < self.rest_until or name not in self.offsets):
            raise ValueError('Wait for a fresh, released fit reading')
        if setting == 'current':
            return self.offsets[name].copy()
        if setting == 'neutral':
            return [0, 0]
        goal = self.goal(state, name).copy()
        if setting in ('higher', 'lower'):
            goal[0] += (1 if setting == 'higher' else -1) * (tolerance(name) + 4)
        elif name.endswith('_strap') and setting in ('inward', 'outward'):
            goal[1] += 16 if setting == 'outward' else -16
        else:
            raise ValueError('Choose a valid fit preference')
        if abs(goal[0]) > (125 if name.endswith('_cuff') else 55) or abs(goal[1]) > 35:
            raise ValueError('Choose a nearby comfortable position')
        return goal

    def plan(self, state, now):
        if (not self.fresh(state, now) or self.held or state['paused'] or now < self.rest_until
                or self.motion):
            return
        # Ignore small deviations while concentrating. Keep sensing and
        # allow an occasional free-hand correction for a sustained slip.
        focused = ((state.get('purpose') or {}).get('phase') in ('plan', 'act')
                   or (state.get('phoneTask') or {}).get('status') == 'active')
        best = 0
        candidate = None
        for name, (start, _) in self.since.items():
            available = hands(state, name, now)
            if not available or now < self.cooldown.get(name, 0):
                continue
            delta = correction(name, self.offsets[name], self.goal(state, name))
            distance = math.hypot(*delta)
            score = distance / tolerance(name)
            if focused:
                if score < 1.5 or self.at - start < (1.5 if score >= 2 else 6):
                    continue
                if now - self.last_reach < (15 if score >= 2.5 else 60):
                    continue
            # Require multiple samples. Large slips need less dwell time.
            if score < 1 or self.at - start < (0.65 if score >= 2 else 1.5) or score <= best:
                continue
            best = score
            scale = min(.85, 32 / distance)
            candidate = dict(target=name, fitHand=available[0], fitDelta=[round(d*scale, 1) for d in delta],
                             fitBefore=distance, fitOutfit=state['outfit'])
        return candidate

    def begin(self, state, now, plan):
        # Automatic corrections belong to this live solver only. A restarted
        # world must neither replay one nor displace the foreground receipt.
        self.last_reach = now
        self.motion = dict(id=uuid.uuid4().hex, start=now, duration=REACH_SECONDS,
                           activity=(state['activity'] or {}).get('action', 'idle'),
                           gripped=False, **plan)
        self.since.clear()

    def sample(self, now):
        a = self.motion
        return dict(id=a['id'], target=a['target'], fitHand=a['fitHand'], fitDelta=a['fitDelta'].copy(),
                    progress=max(0., min(1., (now-a['start'])/a['duration'])))

    def tick(self, state, now):
        a = self.motion
        if not a:
            return
        end = a['start'] + a['duration']
        if state['paused'] or state['outfit'] != a['fitOutfit'] or self.held:
            self.cancel(now)
        elif now >= end and self.fresh(state, now) and self.at >= end and a['target'] in self.offsets:
            # A moving garment may fall back into place by itself. A verified
            # tug needs both a real simulated grip and a post-release reading.
            distance = math.hypot(*correction(a['target'], self.offsets[a['target']],
                                              self.goal(state, a['target'])))
            self._finish(now, 'unconfirmed' if not a['gripped'] else
                         'comfortable' if distance < tolerance(a['target']) else
                         'improved' if distance < a['fitBefore'] - 3 else 'unchanged', distance)
        elif now >= end + 2.8:
            self._finish(now, 'unconfirmed')
        elif a['fitHand'] not in hands(state, a['target'], now, max(0., end-now)):
            # Even an open hand awaiting a final sample must yield immediately
            # to the next capture, grip or deliberate adjustment.
            self.cancel(now)

    def cancel(self, now):
        if self.motion:
            self._finish(now, 'interrupted')

    def _finish(self, now, outcome, distance=None):
        a, self.motion = self.motion, None
        name = a['target']
        self.last = dict(target=name, result=outcome)
        self.history.append(dict(id=a['id'], start=a['start'], end=now, activity=a['activity'],
                                 before=round(a['fitBefore'], 1),
                                 after=None if distance is None else round(distance, 1),
                                 gripped=a['gripped'], **self.last))
        del self.history[:-32]
        if outcome != 'interrupted':
            ok = outcome in ('comfortable', 'improved')
            self.misses[name] = 0 if ok else min(5, self.misses.get(name, 0) + 1)
            self.cooldown[name] = now + 10 * 2**self.misses[name]
        self.release(now)
