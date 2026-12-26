"""Physical possession is observed state, not a task or acquisition routine."""
import grasp
import ring_light

def held(state):
    return state.get('phoneHeld') is True and not ring_light.mounted(state)

def access(state):
    if held(state):
        return {'held':True,'location':'in hand','hand':'left','androidInputAvailableByPossession':True,
                'meaning':'The resident physically holds the phone. Connected native Android controls may be used.'}
    mounted=ring_light.mounted(state)
    position=grasp.pose(state,'phone')
    result={'held':False,'location':'mounted on ring light' if mounted else 'resting in the room',
            'position':position,'mounted':mounted,'androidInputAvailableByPossession':False,
            'meaning':'Android input needs physical possession. The phone and available bodily actions are ordinary observed world capabilities.'}
    if not mounted:
        result['support']=next((key for key in grasp.OBJECTS if key!='phone' and grasp._supports(state,key,'phone')),None)
    return result

def require(state):
    if not held(state):raise ValueError('The resident is not holding the Android phone; no native input was issued.')
