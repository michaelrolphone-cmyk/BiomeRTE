"""Project accepted host physical facts without transferring local Android/cognition ownership."""
from copy import deepcopy
from types import SimpleNamespace
import execution_custody

# Native action identity is not the coordinator command identity. It must not
# replace the local independently running Android/media action or be sampled
# again using the Mac wall clock.
SAMPLE_FIELDS=set("""x z yaw distance posture phoneHeld phoneLocation phoneAccess
outfit makeup makeupStrokes makeupLayers hair hairSet expression faceChannels
expressionStrength lamp closetOpen closetSlide ringLight bodyRotation
pose joints jointAngles jointOffsets nativeBodyPose nativeBodyPosture
directArticulation directExpression toolContact grip physicalElapsed
action actionId target moving progress clock roomRevision physicalEpoch
physicalWork platform fabricOperation textileOperation walkSegment motor fitMotion""".split())
LOCAL_CONTROL={'paused','pauseTime','time'}


def adopt(world, packet, portrait):
    """Caller has verified epoch/sequence and holds the local DB transaction.

    Import native wardrobe custody against the remote authoritative activity
    and exact accepted marker. Project only actual accepted sample fields;
    never overwrite the local Android activity, owner pause or resident mind.
    """
    from execution_sources import PHYSICAL
    if packet.get('productionOrigin') is not True or packet.get('retainedFixture'):
        raise ValueError('Not a production physical checkpoint')
    if packet.get('portrait')!=portrait or not packet.get('wardrobeCustody'):
        raise ValueError('Missing exact hosted physical custody')
    state=deepcopy(packet['state']);sample=packet['sample'];phys=packet['physical']
    if (phys.get('format')!='room-physical/1' or not isinstance(sample,dict)
            or state['clock']!=sample.get('clock') or state['clock']!=phys['identity'].get('clock')
            or any(state.get(k)!=sample.get(k) for k in ('roomRevision','physicalEpoch'))
            or sample.get('portraitDigest')!=portrait):
        raise ValueError('Mixed accepted host checkpoint')
    activity=state.get('activity') or {};native=activity.get('id','')
    if native!=sample.get('actionId') or native!=phys['identity'].get('actionId'):
        raise ValueError('Host native operation identity mismatch')
    # wardrobe_checkpoint needs the actual native action/trajectory in its
    # validation view. Do not put it in world.s.activity: this could replace
    # a local phone operation or cause local tick() to execute it a second time.
    target=SimpleNamespace(s=state,db=world.db)
    marker=execution_custody.adopt_current(target,portrait,packet['wardrobeCustody'])
    actual={k:deepcopy(sample[k]) for k in SAMPLE_FIELDS if k in sample}
    for key in PHYSICAL-LOCAL_CONTROL:
        if key in ('quiltSurface','textiles'):
            # Keep authoritative full physical history rather than a screen
            # raster or lightweight room material presentation projection.
            if key in state:world.s[key]=deepcopy(state[key])
            else:world.s.pop(key,None)
        elif key in actual:world.s[key]=deepcopy(actual[key])
        elif key in state:world.s[key]=deepcopy(state[key])
        else:world.s.pop(key,None)
    world.s['_wardrobeCheckpoint']=deepcopy(target.s['_wardrobeCheckpoint'])
    world.s['_executionPhysical']=dict(sequence=packet['sequence'],clock=state['clock'],
        nativeActionId=native,command=packet.get('activeInput'),action=activity.get('action'),
        sample=actual,wardrobe=marker['sha256'])
    return world.s['_executionPhysical']
