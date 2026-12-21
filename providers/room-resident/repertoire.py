"""Build, vary and recall movements. Only the world commits a finished practice."""
from copy import deepcopy
from random import Random
import re

import movement
import performance

DISCIPLINES = {'yoga': movement.YOGA, 'gymnastics': movement.GYMNASTICS}


def choices(s):
    saved = s.get('repertoire', {})
    return dict(practice=[*movement.POSES, *(n for n, v in saved.items() if v['kind'] == 'pose')],
                routine=[*movement.ROUTINES, *(n for n, v in saved.items() if v['kind'] == 'routine')],
                explore=['pose', 'routine'])


def summary(s):
    """The model can recall anything by name without ingesting whole skeletons."""
    return {name: {k: deepcopy(v) for k, v in entry.items() if k != 'frame'}
            for name, entry in s.get('repertoire', {}).items()}


def _name(raw):
    if not isinstance(raw, str) or not re.fullmatch(r'[^\W_][\w -]{0,39}', raw.strip()):
        raise ValueError('Use a short movement name with letters, digits, spaces, dashes or underscores')
    return re.sub(r'[_ -]+', '_', raw.casefold().strip()).rstrip('_')


def _pose(book, name):
    if name in movement.POSES:
        return movement.POSES[name]
    if book.get(name, {}).get('kind') == 'pose':
        return book[name]['frame']
    raise ValueError('Use a pose listed under practice')


def _routine(book, name):
    if name in movement.ROUTINES:
        return movement.ROUTINES[name]
    if book.get(name, {}).get('kind') == 'routine':
        return book[name]['steps']
    raise ValueError('Use a listed routine')


def _distance(a, b):
    # Sum of squared, normalized joint travel, independent of axis range.
    p, q = a['joints'], b['joints']
    return sum(((x - y) / (hi - lo)) ** 2 for joint in sorted(p.keys() | q.keys())
               for x, y, (_, lo, hi) in zip(p.get(joint, [0]*4), q.get(joint, [0]*4),
                                           performance.AXES[joint]))


def _grounded(frame):
    return frame.get('support') not in ('hands', 'four') and not frame.get('flight')


def _vary(frame, rng, edits):
    # Preserve the trained support chain. Inversions need the original hand
    # placement and are still available as whole steps in learned routines.
    if not _grounded(frame):
        raise ValueError('Use a standing base or include the fitted floor pose or jump in a routine')
    result = deepcopy(frame)
    joints = result['joints']
    if edits is not None:
        joints.update(performance.plan_pose(dict(target='custom', joints=edits)))
    else:
        side = rng.choice('LR')
        for joint in ('UpperArm'+side, 'Forearm'+side, 'Head'):
            axes = performance.AXES[joint]
            values = joints.setdefault(joint, [0]*len(axes))
            i = rng.randrange(len(axes))
            _, lo, hi = axes[i]
            amount = rng.randint(9, 22) if joint != 'Head' else rng.randint(4, 11)
            delta = rng.choice((-amount, amount))
            if not lo <= values[i] + delta <= hi:
                delta = -delta
            values[i] += delta
    result['joints'] = performance.plan_pose(dict(target='custom', joints=joints))
    return result


def _invent_pose(book, poses, base, edits, rng):
    if not base:
        # Explicit joint compositions begin at neutral. Free exploration
        # searches variations of both learned and trained balances.
        if edits is not None:
            return dict(kind='pose', frame=dict(joints=performance.plan_pose(
                dict(target='custom', joints=edits))))
        base = rng.choice([n for n in poses if _grounded(_pose(book, n))])
    source = _pose(book, base)
    if edits is not None:
        frame = _vary(source, rng, edits)
    else:
        candidates = [_vary(source, rng, None) for _ in range(12)]
        # Select a new variation by distance to its nearest remembered pose.
        frame = max(candidates, key=lambda f: min(_distance(f, _pose(book, n)) for n in poses))
    return dict(kind='pose', base=base, frame=frame)


def _compose(book, poses, base, steps, rng):
    if steps is not None:
        if not isinstance(steps, list) or not 2 <= len(steps) <= 8:
            raise ValueError('Provide 2 to 8 pose names for a routine')
        steps = [_name(n) for n in steps]
        for n in steps:
            _pose(book, n)
    else:
        # Follow a familiar routine with a new middle section, or start from
        # one of her own poses. Prefer short, fluent transitions over jumps.
        previous = list(_routine(book, base)) if base else []
        pool = [n for n in poses if _grounded(_pose(book, n))]
        personal = [n for n in pool if n in book]
        steps = previous[:1] or [rng.choice(personal or pool)]
        for _ in range(len(previous)-2 if len(previous)>2 else rng.randint(2, 4)):
            current = _pose(book, steps[-1])
            options = [p for p in pool if p not in steps and p not in previous]
            if not options:
                options = [p for p in pool if p != steps[-1]]
            rank = sorted(options, key=lambda n: _distance(current, _pose(book, n)))
            steps.append(rng.choice(rank[:4]))
        if previous:
            steps.append(previous[-1])
    return dict(kind='routine', steps=steps, **({'base': base} if base else {}))


def plan(s, decision):
    """Return a motion and a copy-on-write notebook for the final receipt."""
    menu = choices(s)
    action, target = decision.get('action'), decision.get('target')
    if not isinstance(action, str) or target not in menu.get(action, []):
        raise ValueError('Choose a listed practice, routine or exploration')
    book = s.get('repertoire', {}).copy()
    name = target
    if action == 'explore':
        rng = Random(f"{s.get('turns', 0)}/{len(book)}/{target}")
        used = set(menu['practice'] + menu['routine'] + performance.POSES) | DISCIPLINES.keys()
        if 'name' in decision:
            name = _name(decision['name'])
            if name in used:
                raise ValueError('Choose a fresh name or replay the saved movement')
        else:
            i = 1
            while f'my_{target}_{i}' in used:
                i += 1
            name = f'my_{target}_{i}'
        base = _name(decision['base']) if 'base' in decision else ''
        candidates = menu['practice']
        discipline = base if base in DISCIPLINES else ''
        if discipline:
            candidates = DISCIPLINES[discipline]
            base = ''
        if target == 'pose':
            if 'steps' in decision:
                raise ValueError('Use steps for a routine')
            entry = _invent_pose(book, candidates, base, decision.get('joints'), rng)
        else:
            if 'joints' in decision:
                raise ValueError('Save a pose before including it in a routine')
            if base:
                _routine(book, base)
            entry = _compose(book, candidates, base, decision.get('steps'), rng)
        if discipline:
            entry['discipline'] = discipline
        if 'seconds' in decision:
            entry['seconds'] = decision['seconds']
        book[name] = dict(entry, plays=0)
    if name in book:
        book[name] = dict(book[name], plays=book[name]['plays']+1)
    routine = action == 'routine' or (action == 'explore' and target == 'routine')
    steps = _routine(book, name) if routine else [name]
    frames = [deepcopy(_pose(book, n)) for n in steps]
    seconds = decision.get('seconds', book.get(name, {}).get('seconds'))
    duration, track = movement.plan(frames, seconds=seconds)
    return duration, track, book, name
