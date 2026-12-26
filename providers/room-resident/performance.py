"""Outfits, performance timings and local angle offsets for the Portrait rig."""
from grasp import OBJECTS

WARDROBE = {
    'Pink': 'Pink top with patterned wide trousers',
    'Blush': 'Blush pullover with lime shorts',
    'Berry': 'Raspberry top with rose cargo trousers',
    'Stripe': 'Printed summer top with pinstriped trousers',
    'Ivory': 'Ivory tank with dark trousers',
    'Swim': 'Navy floral halter swimsuit',
    'Sport': 'Sport set',
    'Short': 'Pink top with shorts',
    'Studio': 'Studio kit',
}
# Each styled preset belongs to its own physical hanger. Pattern IDs describe
# contact geometry, not extra items in the mix-and-match controls.
LOOKS = {item['outfit']: item['look'] for item in OBJECTS.values() if 'look' in item}
WARDROBE.update({key: look['label'] for key, look in LOOKS.items()})
OUTFITS = list(WARDROBE)

# The private rig's separately authored garment slots. Full-body garments
# remain existing presets rather than pretending their mesh is separable.
TOP_ITEMS = {'none':'None','Pink':'Pink camisole','Blush':'Blush pullover','Berry':'Raspberry top',
             'Stripe':'Printed summer top','Ivory':'Ivory tank','Sport':'Sport jersey','Studio':'Studio jersey'}
BOTTOM_ITEMS = {'none':'None','Pink':'Patterned trousers','Blush':'Lime shorts','Berry':'Rose cargo trousers',
                'Stripe':'Pinstriped trousers','Ivory':'Dark trousers','Short':'Shorts','Sport':'Sport shorts','Studio':'Studio shorts'}

# Catalog component identity is distinct from its underlying native pattern.
# Sport and Studio have separately authored jersey and fitted-short mesh
# objects in the same native group; the renderer resolves their layer.
TOP_PATTERNS=frozenset(TOP_ITEMS)
BOTTOM_PATTERNS=frozenset(BOTTOM_ITEMS)
SEPARATE_LOOKS={key:look for key,look in LOOKS.items() if look.get('top') in TOP_PATTERNS and look.get('bottom') in BOTTOM_PATTERNS and look.get('top')!='none' and look.get('bottom')!='none' and look.get('leg')!='unitard'}
for key,look in SEPARATE_LOOKS.items():
    TOP_ITEMS[key]=look.get('topLabel') or f"{look['cut'].title()} · {look['label']}"
    BOTTOM_ITEMS[key]=look.get('bottomLabel') or f"{look['leg'].title()} · {look['label']}"

def item_pattern(key,slot):
    return SEPARATE_LOOKS.get(key,{}).get(slot,key)


def outfit_items(outfit):
    if isinstance(outfit,str) and outfit.startswith('Custom~'):
        pieces=outfit.split('~')
        if len(pieces)==3 and pieces[1] in TOP_ITEMS and pieces[2] in BOTTOM_ITEMS:
            return pieces[1],pieces[2]
    if outfit=='Short':return 'Pink','Short'
    if outfit in SEPARATE_LOOKS:return outfit,outfit
    if outfit in TOP_ITEMS and outfit in BOTTOM_ITEMS and outfit!='none':return outfit,outfit
    return None


def custom_outfit(top,bottom):
    if not isinstance(top,str) or not isinstance(bottom,str) or top not in TOP_ITEMS or bottom not in BOTTOM_ITEMS:
        raise ValueError('Choose an available top and bottom')
    if top==bottom and top!='none':return top
    if (top,bottom)==('Pink','Short'):return 'Short'
    return 'Custom~'+top+'~'+bottom


def wardrobe_description(outfit):
    if outfit in WARDROBE:return WARDROBE[outfit]
    selected=outfit_items(outfit)
    if selected:return TOP_ITEMS[selected[0]]+' / '+BOTTOM_ITEMS[selected[1]]
    return str(outfit)


def wardrobe_items(outfit):
    selected=outfit_items(outfit)
    return dict(tops=TOP_ITEMS,bottoms=BOTTOM_ITEMS,top=selected[0] if selected else 'none',
                bottom=selected[1] if selected else 'none',onePiece=not bool(selected),
                label=wardrobe_description(outfit))



def one_piece(outfit):
    """The Swim pattern has a single transfer from the feet to the shoulders."""
    return outfit == 'Swim' or LOOKS.get(outfit, {}).get('top') == 'Swim'


def adjustments(outfit):
    """Only list grips supported by the garment currently being worn."""
    look = LOOKS.get(outfit)
    if look and one_piece(outfit):
        return ['left_strap', 'right_strap', 'smooth']
    selected = None
    if look:
        selected = look['top'], look['bottom']
    elif isinstance(outfit, str) and outfit.startswith('Custom~'):
        selected = outfit_items(outfit)
    if selected:
        top,bottom=(item_pattern(selected[0],'top'),item_pattern(selected[1],'bottom'))
        choices=[]
        if top!='none':
            choices.extend(['hem'])
            if top in ('Pink','Berry','Stripe','Ivory'):choices.extend(('left_strap','right_strap'))
            if top=='Blush':choices.extend(('left_cuff','right_cuff'))
        if bottom!='none':
            choices.append('waist')
            if bottom in ('Pink','Berry','Stripe','Ivory'):
                choices.extend(('left_trouser_cuff','right_trouser_cuff','both_trouser_cuffs'))
        if choices:choices.append('smooth')
        return choices
    choices = ['hem', 'smooth']
    if outfit in ('Pink', 'Berry', 'Stripe', 'Ivory', 'Short', 'Swim'):
        choices.extend(('left_strap', 'right_strap'))
    if outfit != 'Swim':
        choices.append('waist')
    if outfit == 'Blush':
        choices.extend(('left_cuff', 'right_cuff'))
    if outfit in ('Pink', 'Berry', 'Stripe', 'Ivory'):
        choices.extend(('left_trouser_cuff', 'right_trouser_cuff', 'both_trouser_cuffs'))
    return choices


# The two recorded tracks occupy frames 0–299 and 300–539 at 30 fps.
DANCES = {'Dance': 300 / 30, 'Steps': 240 / 30}

# Keep axis order and signed degree ranges aligned with the supplied editor.
# Values are local offsets, applied before the rig's contact corrections.
_SPINE = (('bend', -38, 38), ('turn', -46, 46), ('tilt', -30, 30))
_CENTER = {
    'Pelvis': (_SPINE[0], ('turn', -180, 180), _SPINE[2]),
    'Spine': _SPINE,
    'Chest': _SPINE,
    'Neck': (('nod', -26, 26), _SPINE[1], _SPINE[2]),
    'Head': (('nod', -34, 34), ('turn', -65, 65), _SPINE[2]),
}
_DIGITS = ('Index', 'Middle', 'Ring', 'Little')
_FINGER = (('knuckle', -45, 68), ('middle', -54, 78), ('tip', -46, 58), ('spread', -14, 14))
_SIDE = {
    'UpperArm': (('lift', -75, 155), ('forward', -95, 130), ('twist', -80, 80)),
    'Forearm': (('bend', -130, 130), ('roll', -75, 75)),
    'Hand': (('flex', -74, 74), ('tilt', -32, 32), ('roll', -60, 60)),
    'Thigh': (('forward', -69, 100), ('side', -46, 65), ('turn', -48, 48)),
    'Shin': (('bend', -92, 92),),
    'Foot': (('point', -40, 53), ('tilt', -26, 26), ('turn', -38, 38)),
    'Thumb': (('curl', -40, 42), ('tip', -26, 42)),
    **dict.fromkeys(_DIGITS, _FINGER),
}
AXES = {**_CENTER, **{key + side: axes for side in 'LR' for key, axes in _SIDE.items()}}

# A local constrained decoder can constrain array lengths. Check each signed
# range in plan_pose as well, including when structured decoding is disabled.
JOINT_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'properties': {
        key: {'type': 'array', 'items': {'type': 'number'},
              'minItems': len(axes), 'maxItems': len(axes)}
        for key, axes in AXES.items()
    },
}


def _describe(name, axes):
    return name + '[' + ','.join(f'{label} {lo}..{hi}' for label, lo, hi in axes) + ']'


JOINT_GUIDE = (
    'For pose pick a named target or custom. Use joints to set offsets in degrees for any '
    'combination of joints or to adjust a preset. Include all angles for each chosen joint. '
    'Zero means neutral. Match every requested joint including the correct side. Leave unrelated joints at rest. '
    'Tilting your head toward one shoulder uses Head [0,0,15]. Lifting the left arm sideways uses '
    'UpperArmL [60,0,0]. A curled right index finger is IndexR [35,54,28,0]. Tilting the left wrist '
    'uses HandL [0,20,0]. Example {"action":"pose","target":"custom","joints":{"Head":[-6,15,4],'
    '"UpperArmR":[55,10,0],"ForearmR":[48,0]}}. '
    + ' '.join(_describe(name, axes) for name, axes in _CENTER.items())
    + '. Add L or R to each of these names for your left or right side. '
    + ' '.join(_describe(name, axes) for name, axes in _SIDE.items() if name not in _DIGITS)
    + ' ' + _describe('/'.join(_DIGITS), _FINGER) + '.'
)

_PRESETS = {
    'wave': {
        'Head': [-4, -8, 6], 'UpperArmR': [74, 32, 76], 'ForearmR': [60, -41],
        'HandR': [-9, 28, 0], 'ThumbR': [-12, 0], 'IndexR': [-6, -9, -4, 7],
        'MiddleR': [-6, -9, -4, 2], 'RingR': [-6, -9, -4, -2], 'LittleR': [-6, -9, -4, -7],
    },
    'open_arms': {
        'Chest': [-4, 0, 0], 'Head': [-5, 0, 0],
        'UpperArmL': [61, 9, -8], 'UpperArmR': [61, 9, -8],
        'ForearmL': [-14, 24], 'ForearmR': [-14, 24],
    },
    'reach': {
        'Chest': [5, -10, 0], 'Head': [0, -11, 0],
        'UpperArmL': [6, 95, 3], 'ForearmL': [-18, 10], 'HandL': [-5, 0, 0],
        'IndexL': [-6, -12, -6, 0], 'MiddleL': [26, 48, 24, 0],
        'RingL': [35, 60, 30, 0], 'LittleL': [39, 55, 30, 0],
    },
    'stretch': {
        'Spine': [-5, 0, -6], 'Chest': [-3, 0, -7], 'Head': [-9, 6, 3],
        'UpperArmL': [140, 10, 6], 'UpperArmR': [136, 10, 6],
        'ForearmL': [-20, 0], 'ForearmR': [-20, 0],
    },
    'frame_face': {
        'Head': [1, -9, 9], 'UpperArmL': [29, 63, 54], 'UpperArmR': [29, 63, 54],
        'ForearmL': [102, 8], 'ForearmR': [102, 8],
        'HandL': [-4, -2, 2], 'HandR': [-4, -2, 2],
    },
    'look_back': {
        'Spine': [0, 16, 0], 'Chest': [0, 21, -4], 'Neck': [0, 16, 0],
        'Head': [1, 38, 5], 'UpperArmR': [3, -12, 0],
    },
    'balance': {
        'Spine': [0, 0, -8], 'UpperArmL': [72, 0, 0], 'UpperArmR': [63, 0, 0],
        'ForearmL': [-19, 0], 'ForearmR': [-20, 0],
        'ThighR': [18, 7, 0], 'ShinR': [46], 'FootR': [18, 0, 0],
    },
}
POSES = [*_PRESETS, 'custom']


def plan_pose(decision):
    """Validate before starting motion and return independent, JSON-safe joint arrays."""
    if not isinstance(decision, dict):
        raise ValueError('Expected a pose decision')
    name = decision.get('target', 'custom')
    if name not in POSES:
        raise ValueError('Choose a listed pose target')
    edits = decision.get('joints', {})
    if not isinstance(edits, dict) or (name == 'custom' and not edits):
        raise ValueError('Supply a joints object with one or more controls for a custom pose')
    result = {}
    for key, values in {**_PRESETS.get(name, {}), **edits}.items():
        axes = AXES.get(key)
        if axes is None:
            raise ValueError('Unknown pose joint. Use the exact joint name and side.')
        if not isinstance(values, list) or len(values) != len(axes):
            raise ValueError('Use ' + _describe(key, axes))
        for value, (label, lo, hi) in zip(values, axes):
            if type(value) not in (int, float) or not lo <= value <= hi:
                raise ValueError(f'{key} {label} must be {lo} to {hi} degrees')
        result[key] = values.copy()
    return result
