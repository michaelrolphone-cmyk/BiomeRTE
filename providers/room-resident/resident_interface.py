"""Resident action interface: a single native decision with action-specific arguments."""
from copy import deepcopy
from pathlib import Path
import os,tempfile,re
import phone_control as android
import performance
from room_style import appearance_schema,ROOM_SCHEMA
import vault

STR={'type':'string'}
INT={'type':'integer'}
BOOL={'type':'boolean'}
def enum(values):return {'type':'string','enum':list(values)}
def obj(props,required=()):
    return {'type':'object','properties':props,'required':list(required),'additionalProperties':False}

def schema(available,observation):
    # Operations share a single response envelope; only the selected
    # operation exposes its arguments. Existing world/bridge checks remain
    # the actual execution contracts, not a separate review phase.
    variants=[];defs={};plain_target=[];plain_empty=[]
    def ref(name,value):
        defs[name]=value
        return {'$ref':'#/$defs/'+name}
    def add(action,targets=(),fields=None,required=(),dynamic_target=False):
        props={'action':enum([action] if isinstance(action,str) else action)};req=['action']
        if targets or dynamic_target:
            props['target']=STR if dynamic_target else enum(targets);req.append('target')
        props.update(fields or {});req.extend(required)
        variants.append(obj(props,req))
    look=appearance_schema(observation.get('lipRig'))
    for action,targets in available.items():
        if action=='phone_result':continue
        if action=='phone':
            def offered(*verbs):return [v for v in verbs if v in targets]
            def phone_group(verbs,fields=None,req=()):
                if verbs:add(action,verbs,fields,req)
            phone_group(offered('tap','hold'),{'input':obj({k:android.MODEL_INPUT_SCHEMA['properties'][k] for k in ('x','y')},['x','y'])},['input'])
            phone_group(offered('swipe'),{'input':obj({k:android.MODEL_INPUT_SCHEMA['properties'][k] for k in android.COORDS},android.COORDS)},['input'])
            phone_group(offered('type','replace'),{'text':{'type':'string','description':'Exact printable ASCII characters for the focused editor'}},['text'])
            phone_group(offered('open','install','store'),{'input':obj({'package':STR},['package'])},['input'])
            phone_group(offered('store'),{'text':STR},['text'])
            phone_group(offered('browse'),{'input':obj({'url':STR},['url'])},['input'])
            phone_group(offered('compose'),{'input':obj({'package':STR,'media':STR},['package','media'])},['input'])
            other=[v for v in targets if v not in ('tap','hold','swipe','type','replace','open','install','store','browse','compose')]
            phone_group(other)
        elif action=='room_message':
            add(action,(),{'text':STR,'attach':BOOL},['text'])
        elif action=='room_read':
            add(action)
        elif action=='memory':
            fields=deepcopy(vault.NOTE_SCHEMA['properties']);fields.pop('op',None)
            add(action,targets,{'note':obj(fields)})
        elif action=='express':
            channels=look['faceChannels']['properties']
            face=obj({'channel':enum(channels),'value':{'type':'number'}},['channel','value'])
            add(action,targets,{'expressionStrength':look['expressionStrength'],'faceChannels':{'type':'array','items':face}},dynamic_target=True)
        elif action in ('apply','remove'):
            areas=look['makeupLayers']['properties']
            layer=obj({'area':enum(areas),'color':STR,'amount':{'type':'number','minimum':0,'maximum':1}},['area','color','amount'])
            add(action,targets,{'makeupLayers':{'type':'array','items':layer}},dynamic_target=bool(targets))
        elif action=='pose':
            joints=obj({'joint':enum(performance.JOINT_SCHEMA['properties']),'angles':{'type':'array','items':{'type':'number'}}},['joint','angles'])
            add(action,targets,{'seconds':INT,'joints':ref('joints',{'type':'array','items':joints})},dynamic_target=True)
        elif action=='explore':
            for target in targets:
                args={'name':STR,'base':STR}
                if target=='pose':args['joints']=ref('joints',{'type':'array','items':obj({'joint':enum(performance.JOINT_SCHEMA['properties']),'angles':{'type':'array','items':{'type':'number'}}},['joint','angles'])})
                else:args['steps']={'type':'array','minItems':2,'maxItems':8,'items':STR}
                add(action,[target],args)
        elif action=='move_object':add(action,targets,{'destination':STR},dynamic_target=True)
        elif action=='walk':
            extras={'groom':STR} if available.get('groom') else {}
            add(action,targets,extras,dynamic_target=True)
        elif action=='ring_light':
            for target in targets:
                fields={}
                if target=='move':fields={'support':enum(['floor','vanity','bench']),'x':{'type':'number'},'z':{'type':'number'}}
                if target=='set':
                    fields={'on':BOOL}
                    for k,lo,hi in [('height',0,84),('pan',-180,180),('tilt',-90,90),('kelvin',2700,6500),('brightness',0,100)]:
                        fields[k]={'type':'number','minimum':lo,'maximum':hi}
                add(action,[target],fields)
        elif action=='style_room':
            for target in targets:
                add(action,[target],{'room':{'type':'array','items':ROOM_SCHEMA}} if target=='custom' else {})
        elif action=='prefer_fit':
            add(action,targets,{'fitSetting':enum(['current','neutral','higher','lower','inward','outward'])},dynamic_target=True)
        elif action in ('wait','sleep','video'):
            add(action,targets,{'seconds':INT})
        elif targets:plain_target.append(action)
        else:plain_empty.append(action)
    if plain_target:add(plain_target,dynamic_target=True)
    if plain_empty:add(plain_empty)
    common={'operation':{'oneOf':variants},'intent':STR,
        'goals':{'type':'array','items':STR},
        'reflection':STR,'remember':STR,
        'attentions':{'type':'array','items':STR},
        'thoughtSuggestions':{'type':'array','items':obj({'topic':STR,'depth':enum(['quick','reflect','critical','deep']),'budgetTokens':{'type':'integer','minimum':0}},['topic','depth'])}}
    result=obj(common,['operation'])
    if defs:result['$defs']=defs
    return result

def decode(decision):
    # Adapt the typed transport back to the room's existing action contract.
    # Backward compatibility for unstructured/local test adapters that
    # already return the flat action shape; no extra model turn.
    result=dict(decision)
    operation=result.pop('operation',None)
    if isinstance(operation,dict):result.update(operation)
    for key,name,value in (('faceChannels','channel','value'),('joints','joint','angles')):
        if isinstance(result.get(key),list):result[key]={item[name]:item[value] for item in result[key]}
    if isinstance(result.get('makeupLayers'),list):
        result['makeupLayers']={item['area']:{'color':item['color'],'amount':item['amount']} for item in result['makeupLayers']}
    result.setdefault('target','')
    result.setdefault('text','')
    result.setdefault('intent',str(result.get('action','')))
    return result


def read_personality_instructions(data):
    path=Path(data)/'personality-instructions.txt'
    return path.read_text(encoding='utf-8') if path.is_file() else ''

def save_personality_instructions(data,instructions):
    if not isinstance(instructions,str):raise ValueError('Personality instructions must be text')
    raw=instructions.encode('utf-8')
    root=Path(data);name=None
    try:
        with tempfile.NamedTemporaryFile(dir=root,prefix='.personality-',delete=False) as f:
            name=f.name;os.fchmod(f.fileno(),0o600);f.write(raw);f.flush();os.fsync(f.fileno())
        os.replace(name,root/'personality-instructions.txt');name=None
    finally:
        if name:Path(name).unlink(missing_ok=True)
    return read_personality_instructions(root)


def read_system_prompt(data,default):
    if data is None:return default
    path=Path(data)/'system-prompt.txt'
    return path.read_text(encoding='utf-8') if path.is_file() else default


def save_system_prompt(data,template):
    if not isinstance(template,str):raise ValueError('System prompt must be text')
    root=Path(data);name=None
    try:
        with tempfile.NamedTemporaryFile(dir=root,prefix='.system-prompt-',delete=False) as f:
            name=f.name;os.fchmod(f.fileno(),0o600);f.write(template.encode('utf-8'));f.flush();os.fsync(f.fileno())
        os.replace(name,root/'system-prompt.txt');name=None
    finally:
        if name:Path(name).unlink(missing_ok=True)
    return read_system_prompt(root,'')


def render_system_prompt(template,depth,phone,custom):
    # Only documented optional template blocks and the explicit custom field
    # are expanded. Everything else is literal owner-controlled text.
    active={'phone':phone,'quick':depth=='quick','reflect':depth=='reflect',
            'critical':depth=='critical','deep':depth=='deep','custom':bool(custom)}
    pattern=r'\{\{#(phone|quick|reflect|critical|deep|custom)\}\}(.*?)\{\{/\1\}\}'
    expanded=re.sub(pattern,lambda m:m.group(2) if active[m.group(1)] else '',template,flags=re.S)
    return expanded.replace('{{custom_personality}}',custom)
