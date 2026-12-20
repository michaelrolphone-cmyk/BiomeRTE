"""Body-relative cloth observations. Preferences persist, sensor readings do not."""
import math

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


def hand(state, name):
    if state['posture'] == 'lying':
        return None
    if name == 'waist' and not state['phoneHeld']:
        return 'both'
    left = name.startswith('left_')
    if name.endswith('_cuff'):
        if state['phoneHeld'] or state['posture'] != 'standing':
            return None
        if 'trouser' in name:
            return 'L' if left else 'R'
        return 'R' if left else 'L'
    # The phone occupies the left hand. Reach across to a shoulder strap.
    return 'R' if state['phoneHeld'] or not name.startswith('right_') else 'L'


class Fit:
    def __init__(self):
        self.clock = self.at = None
        self.outfit = None
        self.offsets = {}
        self.since = {}
        self.held = False
        self.rest_until = 0.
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
        if not self.fresh(state, now) or held or self.held:
            self.release(now)
        self.clock, self.at = clock, now - max(0, current - clock)
        self.outfit, self.held, self.offsets = state['outfit'], held, positions
        if held or now < self.rest_until or a.get('action') not in (None, 'wait', 'prefer_fit'):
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
        if not self.fresh(state, now):
            return info
        info['millimetres'] = {k: {'at': pos.copy(), 'prefer': self.goal(state, k).copy()}
                               for k, pos in self.offsets.items()}
        shifted = [k for k, v in self.offsets.items()
                   if math.hypot(*correction(k, v, self.goal(state, k))) >= tolerance(k)]
        info['status'] = ('held' if self.held else 'adjusting' if (state['activity'] or {}).get('action') == 'adjust'
                          else 'settling' if now < self.rest_until
                          else 'shifted' if shifted else 'comfortable')
        if shifted:
            info['shifted'] = shifted
        return info

    def preference(self, state, name, setting, now):
        if (not self.fresh(state, now) or self.held or now < self.rest_until or name not in self.offsets):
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
                or (state['activity'] or {}).get('action') not in (None, 'wait')):
            return
        best = 0
        candidate = None
        for name, (start, _) in self.since.items():
            side = hand(state, name)
            if not side or now < self.cooldown.get(name, 0):
                continue
            delta = correction(name, self.offsets[name], self.goal(state, name))
            distance = math.hypot(*delta)
            score = distance / tolerance(name)
            # Require multiple samples. Large slips need less dwell time.
            if score < 1 or self.at - start < (0.65 if score >= 2 else 1.5) or score <= best:
                continue
            best = score
            scale = min(.85, 32 / distance)
            candidate = dict(target=name, fitHand=side, fitDelta=[round(d*scale, 1) for d in delta],
                             fitBefore=distance, fitOutfit=state['outfit'])
        return candidate

    def settle(self, state, action, now, interrupted=False):
        """Only a post-release observation can confirm a successful correction."""
        name = action['target']
        position = self.offsets.get(name)
        outcome = 'unconfirmed'
        if (not interrupted and self.fresh(state, now) and not self.held and position is not None
                and action['fitOutfit'] == self.outfit and self.at >= action['start'] + action['duration']):
            distance = math.hypot(*correction(name, position, self.goal(state, name)))
            if distance < tolerance(name):
                outcome = 'comfortable'
            elif distance < action['fitBefore'] - 3:
                outcome = 'improved'
            else:
                outcome = 'unchanged'
        ok = outcome in ('comfortable', 'improved')
        self.misses[name] = 0 if ok else min(5, self.misses.get(name, 0) + 1)
        self.cooldown[name] = now + (10 if ok else 10 * 2**self.misses[name])
        self.last = dict(target=name, result=outcome)
        self.release(now)
        return ok
