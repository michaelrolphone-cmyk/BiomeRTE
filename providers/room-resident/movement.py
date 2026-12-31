"""Fitted movements and elapsed-time choreography for the resident's rig."""
import json
from pathlib import Path

import performance

YOGA = ('mountain', 'chair', 'tree', 'warrior_ii', 'goddess', 'triangle', 'high_lunge', 'star',
        'downward_dog', 'plank')
GYMNASTICS = ('salute', 'scale', 'arabesque', 'passe', 'tuck', 'straddle', 'handstand')
POSES = json.loads(Path(__file__).with_name('movement.json').read_text())
for _jump in ('tuck', 'straddle'):
    POSES[_jump]['flight'] = True

ROUTINES = {
    'yoga_flow': ['mountain', 'chair', 'high_lunge', 'warrior_ii', 'triangle', 'tree', 'mountain'],
    'yoga_floor': ['mountain', 'chair', 'downward_dog', 'plank', 'downward_dog', 'chair', 'mountain'],
    'sun_stretch': ['mountain', 'star', 'goddess', 'star', 'chair', 'mountain'],
    'balance_beam': ['salute', 'passe', 'arabesque', 'scale', 'salute'],
    'floor_routine': ['salute', 'tuck', 'arabesque', 'handstand', 'straddle', 'salute'],
    'gymnastics_flow': ['salute', 'scale', 'passe', 'straddle', 'tuck', 'salute'],
}


def _validated(frame):
    if not isinstance(frame, dict):
        raise ValueError('A movement needs joint controls')
    support = frame.get('support', 'both')
    if support not in ('L', 'R', 'both', 'hands', 'four'):
        raise ValueError('Unknown support')
    if support == 'four':
        if frame not in (POSES['plank'], POSES['downward_dog']):
            raise ValueError('Use a fitted pose when supported on all four limbs')
        return dict(joints=performance.plan_pose(dict(joints=frame.get('joints'))),
                    support=support, pitch=frame['pitch'])
    if support == 'hands' and frame != POSES['handstand']:
        raise ValueError('Use the fitted handstand for inverted support')
    return dict(joints=performance.plan_pose(dict(joints=frame.get('joints'))), support=support)


def plan(frames, seconds=None):
    """Use requested time for holds. Keep transfers and ballistic arcs intact."""
    if not isinstance(frames, list) or not 1 <= len(frames) <= 8:
        raise ValueError('A movement has one to eight poses')
    if seconds is not None and type(seconds) is not int:
        raise ValueError('Use whole seconds for a movement')
    nodes = []
    elapsed = 0.
    holds = []

    def add(dt, pose):
        nonlocal elapsed
        elapsed += dt
        nodes.append(dict(pose, at=elapsed))

    def hold(pose):
        holds.append(len(nodes))
        add(0, pose)

    add(0, {})
    for frame in frames:
        pose = _validated(frame)
        if pose['support'] == 'four':
            if len(nodes) == 1:
                add(.9, POSES['chair'])
            add(1.65, pose)
            hold(pose)
            if len(holds) == len(frames):
                add(1.65, POSES['chair'])
        elif pose['support'] == 'hands':
            # Lower both palms before transferring the support point. Reverse
            # through the same fold on exit, including during a mixed routine.
            reach = dict(joints={**pose['joints'], 'Spine': [38, 0, 0], 'Chest': [38, 0, 0]},
                         pitch=84)
            for side in 'LR':
                reach['joints'].update({'Thigh'+side: [100, 0, 0], 'Shin'+side: [70],
                                        'Foot'+side: [-40, 0, 0]})
            pose.update(pitch=180, hands=1)
            add(.9, POSES['salute'])
            add(1.25, reach)
            add(.18, dict(reach, hands=1))
            add(1.3, pose)
            hold(pose)
            add(1.3, dict(reach, hands=1))
            add(.18, reach)
            add(1.25, POSES['salute'])
        elif frame.get('flight'):
            # The full jump lasts 540 ms. Do not stretch gravity or freeze
            # in midair when someone requests a longer performance.
            add(.9, POSES['chair'])
            add(.38, POSES['salute'])
            add(.27, dict(pose, jump=.54))
            add(.27, POSES['salute'])
            add(.42, POSES['chair'])
            add(.72, POSES['salute'])
            hold(POSES['salute'])
        else:
            add(1.3, pose)
            hold(pose)
    add(1.15, {})
    if seconds is None:
        pause = 2.8 if len(frames) == 1 else 1.35
    else:
        pause = max(.25, (min(120, seconds)-elapsed)/len(holds))
    duration = round(elapsed + pause*len(holds), 6)
    for i, node in enumerate(nodes):
        node['at'] = round((node['at'] + pause*sum(i >= p for p in holds))/duration, 9)
    return duration, nodes
