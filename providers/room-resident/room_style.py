"""Absolute, validated settings for the resident's virtual room."""
import re

# Named channels and ranges match Silk's expression16.js and presets16.json.
# Store sparse user edits; the model supplies the actual preset weights.
EXPRESSIONS = ('Rest', 'Joy', 'Laugh', 'Wonder', 'Concern', 'Sadness', 'Determined',
               'Skeptical', 'Purse', 'Duck face', 'Tongue out', 'In cheek',
               'Wink', 'Eye roll', 'Puff')
SIGNED = ('gazeX', 'gazeY', 'offsetRX', 'offsetRY', 'offsetLX', 'offsetLY')
CHANNELS = SIGNED + (
    'focus', 'blinkR', 'blinkL', 'squintR', 'squintL', 'wideR', 'wideL',
    'innerBrow', 'browUpR', 'browUpL', 'browDownR', 'browDownL', 'cheekRaiseR',
    'cheekRaiseL', 'puff', 'noseWrinkle', 'noseFlare', 'smileR', 'smileL',
    'frownR', 'frownL', 'pucker', 'funnel', 'press', 'upperLip', 'lowerLip',
    'chinRaise', 'jawOpen', 'jawLeft', 'jawRight', 'tongueOut', 'tongueUp',
    'tongueLeft', 'tongueRight', 'cheekL', 'cheekR',
)
LIP_FIELDS = ('stretchR','stretchL','dimpleR','dimpleL','upperLiftR','upperLiftL',
              'lowerDropR','lowerDropL','lipSeal','rollUpper','rollLower','lipPart')
PIGMENTS = dict(lips='#bd536b', blush='#de796f', shadow='#925797',
                liner='#392e38', brows='#775041', highlight='#ffe6ba')
PALETTES = {
    'none': {},
    'coral': {'lips': ('#d94439', .58), 'blush': ('#ef8974', .31),
              'shadow': ('#af735e', .19), 'highlight': ('#ffe6ba', .24)},
    'berry': {'lips': ('#9c1945', .66), 'blush': ('#cc6382', .25),
              'shadow': ('#82557d', .32), 'liner': ('#392e38', .44)},
}
EXPRESSION_FIELDS = ('expression', 'expressionStrength', 'faceChannels')
COSMETIC_FIELDS = ('makeup', 'makeupLayers', 'makeupStrokes')


def palette(name):
    layers = {key: dict(color=color, amount=0.) for key, color in PIGMENTS.items()}
    for key, (color, amount) in PALETTES[name].items():
        layers[key] = dict(color=color, amount=amount)
    return layers


def _weight(name, value):
    lo = -1 if name in SIGNED else 0
    if type(value) not in (int, float) or not lo <= value <= 1:
        raise ValueError(f'{name} must be a number between {lo} and 1')
    return value


def _strokes(value):
    """Validate and copy one whole face-canvas drawing in 1024px coordinates."""
    if not isinstance(value, list) or len(value) > 64:
        raise ValueError('Supply a list of up to 64 makeup strokes')
    result = []
    remaining = 900
    for stroke in value:
        if not isinstance(stroke, dict) or stroke.keys() != {'color', 'width', 'opacity', 'points'}:
            raise ValueError('A makeup stroke needs color, width, opacity and points')
        color = stroke['color']
        if not isinstance(color, str) or (color != 'erase' and not re.fullmatch(r'#[a-fA-F0-9]{6}', color)):
            raise ValueError('A brush color must be #RRGGBB or erase')
        width = stroke['width']
        if type(width) is not int or not 1 <= width <= 96:
            raise ValueError('Brush width must be an integer from 1 to 96')
        points = stroke['points']
        if not isinstance(points, list) or not points or len(points) > remaining:
            raise ValueError('Each stroke needs points, up to 900 points across the drawing')
        remaining -= len(points)
        for pair in points:
            if (not isinstance(pair, list) or len(pair) != 2 or
                    any(type(n) is not int or not 0 <= n <= 1023 for n in pair)):
                raise ValueError('Brush points need two integer coordinates from 0 to 1023')
        result.append(dict(color=color.lower(), width=width, opacity=_weight('opacity', stroke['opacity']),
                           points=[pair.copy() for pair in points]))
    return result


def appearance_patch(state, data):
    """Validate a complete look edit before mutating any live or staged state."""
    if not isinstance(data, dict) or not data or data.keys() - set(EXPRESSION_FIELDS + COSMETIC_FIELDS):
        raise ValueError('Supply expression or makeup settings only')
    patch = {}
    if data.keys() & set(EXPRESSION_FIELDS):
        mood = data.get('expression', state['expression'])
        if mood not in EXPRESSIONS:
            raise ValueError('Choose a listed Silk expression')
        new = 'expression' in data
        strength = data.get('expressionStrength', 1. if new else state['expressionStrength'])
        edits = data.get('faceChannels', {})
        allowed=CHANNELS + LIP_FIELDS if state.get('lipRig') else CHANNELS
        if not isinstance(edits, dict) or edits.keys() - set(allowed):
            raise ValueError('Use known Silk face channels')
        channels = {} if new or data.get('faceChannels') == {} else state['faceChannels'].copy()
        channels.update({k: _weight(k, v) for k, v in edits.items()})
        patch.update(expression=mood, expressionStrength=_weight('expressionStrength', strength),
                     faceChannels=channels)
    if 'makeupStrokes' in data:
        patch['makeupStrokes'] = _strokes(data['makeupStrokes'])
    if 'makeup' in data or 'makeupLayers' in data:
        name = data.get('makeup', 'custom')
        if not isinstance(name, str) or name not in (*PALETTES, 'custom'):
            raise ValueError('Choose coral, berry, custom or none')
        edits = data.get('makeupLayers', {})
        if not isinstance(edits, dict) or edits.keys() - PIGMENTS.keys():
            raise ValueError('Use named Silk makeup layers')
        if name == 'custom' and not edits:
            raise ValueError('Supply one or more makeup layers')
        if name == 'none' and edits:
            raise ValueError('Choose remove or supply makeup layers')
        layers = ({k: v.copy() for k, v in state['makeupLayers'].items()}
                  if name == 'custom' else palette(name))
        for k, edit in edits.items():
            if not isinstance(edit, dict) or not edit or edit.keys() - {'color', 'amount'}:
                raise ValueError('A makeup layer takes color or amount')
            previous = layers[k]
            color = edit.get('color', previous['color'])
            if not isinstance(color, str) or not re.fullmatch(r'#[a-fA-F0-9]{6}', color):
                raise ValueError('Makeup colors must use #RRGGBB')
            amount = _weight('amount', edit.get('amount', previous['amount'] or .35))
            layers[k] = dict(color=color.lower(), amount=amount)
        if edits:
            name = 'custom' if any(v['amount'] for v in layers.values()) else 'none'
        patch.update(makeup=name, makeupLayers=layers)
    return patch


APPEARANCE_SCHEMA = {
    'expressionStrength': {'type': 'number', 'minimum': 0, 'maximum': 1},
    'faceChannels': {'type': 'object', 'additionalProperties': False, 'properties': {
        k: {'type': 'number', 'minimum': -1 if k in SIGNED else 0, 'maximum': 1}
        for k in CHANNELS}},
    'makeupLayers': {'type': 'object', 'additionalProperties': False, 'properties': {
        k: {'type': 'object', 'additionalProperties': False, 'properties': {
            'color': {'type': 'string', 'pattern': '^#[A-Fa-f0-9]{6}$'},
            'amount': {'type': 'number', 'minimum': 0, 'maximum': 1}}}
        for k in PIGMENTS}},
}

def appearance_schema(lips=False):
    if not lips:
        return APPEARANCE_SCHEMA
    face=APPEARANCE_SCHEMA['faceChannels']
    bounds={k: dict(type='number', minimum=0, maximum=1) for k in LIP_FIELDS}
    return {**APPEARANCE_SCHEMA, 'faceChannels': {
        **face, 'properties': {**face['properties'], **bounds}}}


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
