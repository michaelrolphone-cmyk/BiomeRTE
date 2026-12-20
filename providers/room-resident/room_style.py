"""Absolute, validated settings for the resident's virtual room."""
import re

SURFACES = ('walls', 'paneling', 'bedding', 'curtains', 'rug')
LIGHTS = ('ceiling', 'vanity', 'string')
TINTS = tuple(light + 'Color' for light in LIGHTS)
LEVELS = LIGHTS + ('daylight',)
ORIGINAL = {
    **dict.fromkeys(SURFACES, 'original'),
    'ceilingColor': '#ffb573', 'vanityColor': '#ffc282', 'stringColor': '#ffbd74',
    **dict.fromkeys(LIGHTS, 70), 'daylight': 100,
}
# Leave fields optional so one turn can edit anything from a single lamp to
# the complete palette. The world revalidates even with schema-free inference.
ROOM_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'properties': {
        **{key: {'type': 'string'} for key in SURFACES + TINTS},
        **{key: {'type': 'integer', 'minimum': 0, 'maximum': 100} for key in LEVELS},
        'power': {'type': 'boolean'},
    },
}


def validated_patch(values):
    if not isinstance(values, dict):
        raise ValueError('room must be an object')
    patch = {}
    for key, value in values.items():
        if key in SURFACES and value == 'original':
            pass
        elif key in SURFACES + TINTS:
            if not isinstance(value, str) or not re.fullmatch(r'#[a-fA-F0-9]{6}', value):
                raise ValueError(f'Use #RRGGBB for {key}')
            value = value.lower()
        elif key in LEVELS:
            if type(value) is not int or not 0 <= value <= 100:
                raise ValueError(f'{key} needs a whole percentage from 0 to 100')
        elif key == 'power':
            if type(value) is not bool:
                raise ValueError('power must be a boolean')
        else:
            raise ValueError('Unknown room property')
        patch[key] = value
    return patch


def plan_style(state, decision):
    """Resolve once. Retries, pauses and restarts reuse the exact target."""
    mode = decision.get('target') or 'custom'
    patch = validated_patch(decision.get('room', {}))
    if mode == 'custom':
        if not patch:
            raise ValueError('Supply one or more room settings for a custom change')
        # A positive brightness is also an instruction to turn the lights on.
        # Retinting a lamp alone never wakes a dark room.
        power = patch.pop('power', state['lamp'] or any(patch.get(k, 0) > 0 for k in LIGHTS))
        room = {**state['room'], **patch}
    else:
        if patch:
            raise ValueError('Use custom for a partial room edit')
        if mode == 'original':
            room, power = ORIGINAL.copy(), True
        elif mode == 'previous' and state.get('priorStyle'):
            prior = state['priorStyle']
            room, power = prior['room'].copy(), prior['lamp']
        else:
            raise ValueError('Unknown or unavailable room style')
    if room == state['room'] and power == state['lamp']:
        raise ValueError('These room settings are already active')
    return {'target': mode, 'roomTarget': room, 'lampTarget': power}


def apply_style(state, action):
    before = state['room']
    state['priorStyle'] = {'room': before, 'lamp': state['lamp']}
    state['room'] = action['roomTarget']
    state['lamp'] = action['lampTarget']
    changes = [f'{key}={value}' for key, value in state['room'].items() if value != before[key]]
    if state['lamp'] != state['priorStyle']['lamp']:
        changes.append('power=' + ('on' if state['lamp'] else 'off'))
    return 'style_room ' + ', '.join(changes)
