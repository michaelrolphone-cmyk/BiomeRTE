"""Resident action interface: a single native decision with action-specific arguments."""
from copy import deepcopy
from pathlib import Path
import os,tempfile,re,json
import phone_control as android
import performance
import ring_light
from room_style import appearance_schema,ROOM_SCHEMA
import vault

STR={'type':'string'}
INT={'type':'integer'}
BOOL={'type':'boolean'}
def enum(values):return {'type':'string','enum':list(values)}
def obj(props,required=()):
    return {'type':'object','properties':props,'required':list(required),'additionalProperties':False}

# Capability metadata reflects the executor's actual physical or device effect.
# It is descriptive data, not a plan, a restriction, or a claim that an action succeeded.
ROOM_EFFECTS={
    'take_textile':('Reach for a tool handle or pinch a cloth point in original material metres with a free hand.','Measured thumb and index contact, grip or miss.'),
    'move_textile':('Translate a held tool or material point to XYZ metres. Specify hand for a two-handed fold. Tool yaw in radians turns +X toward -Z.','Measured position and tension, including loss of contact.'),
    'release_textile':('Open fingers holding this item.','The released piece or tool settles under gravity.'),
    'operate_tool':('Squeeze a held tool, pressure 0 to 1. Scissors close along local +X from 30 to 138 mm. Needle and clip contact at +32 mm. Ripper tip at +47 mm. Machine feeds toward local -Z under the needle at its origin. Thread transfers on contact. Tape measures between clicks.','Measured tool travel and contacts. Inspect cut IDs, stitches, clips, thread remaining or measured length. No effect on a miss.'),
    'wear_textile':('Fasten the held material point near an actual body joint as a wardrobe article.','A local attachment or a miss. All other fabric remains free.'),
    'remove_textile':('Detach the fitting of a held article.','The physical piece and its seams remain intact.'),
    'wait':('Allow time to pass without a new movement.','Clock/activity changes.'),
    'think':('Consider or reflect without a physical operation.','No physical action or delivery claimed.'),
    'delegate':('Choose and issue an independent SenseNova goal or meaningful intermediate objective. Supply delegation; active is the default when explicitly chosen. This is not Room speech.','Local delegation change/receipt only; later native outcomes establish physical or Android progress.'),
    'context_lookup':('Search movements with the prefix "motion:" followed by a description. For other local history, use an exact reference. Copy detailLookup or next. Start with catalog:message:0 or catalog:memory:0. For an existing ID, join its kind (message, memory, continuity, intention, request, experience or operation), a colon and the exact ID.','Returns the actual original local record; no external action.'),
    'review_experience':('Review the supplied historical evidence; no body action is needed.','An observation or insight can be retained; no invented outcome is recorded.'),
    'review_progress':('Compare intended outcomes with actual effects and consider alternatives.','An advisory critical assessment is shared with other thoughts; no physical action or approval is needed.'),
    'sleep':('Rest while lying down.','Energy and clock change.'),
    'look':('Turn toward the named room location.','View and heading change.'),
    'walk':('Walk to the named location.','Position and heading change.'),
    'sit':('Approach the bed if needed and sit, or sit up from lying. No target.','Posture is sitting.'),
    'stand':('Stand up from sitting. No target.','Posture is standing.'),
    'lie':('Lie down on the bed. No target.','Posture is lying.'),
    'pick_up':('Approach and retain the phone in a hand. No target.','On a successful grasp phoneHeld becomes true. Native Android input also needs a live connection.'),
    'put_down':('Place and release the held phone. No target.','phoneHeld becomes false; phone placement changes and resident Android input is no longer physically available.'),
    'grasp_fabric':('Pinch a material point [u,v] on the quilt with an articulated hand.','A renderer-measured cloth grip or a missed reach.'),
    'move_fabric':('Move a held patch of cloth continuously towards [x,y,z] metres.','Measured hand and fabric position.'),
    'release_fabric':('Open the holding hand and let the free cloth settle.','The measured fabric grip ends, gravity and collisions remain.'),
    'move_object':('Carry the named object to a named support or an exact physical [x,y,z,yaw] center and release it.','Object placement/support changes.'),
    'switch_lamp':('Toggle the vanity lamp. No target.','Lamp on/off state changes.'),
    'open_closet':('Open the closet.','Closet open state.'),
    'close_closet':('Close the closet.','Closet open state.'),
    'change':('Change to the named wardrobe item or outfit.','Outfit changes after the dressing motion.'),
    'adjust':('Physically adjust the named garment region.','Measured placement and action result.'),
    'prefer_fit':('Store a desired fit for the named region.','Fit preference changes; physical placement may differ.'),
    'groom':('Perform the named hair adjustment with fingers.','Hair motion/placement changes.'),
    'tool_contact':('Approach and grip the named physical tool, make one contact stroke on a selected observed body surface in a chosen direction, then release it at its original support.','Native grip trajectory and actual renderer-measured contact; no presumed grooming completion.'),
    'hair':('Change to the named hairstyle.','Hair style changes.'),
    'express':('Change facial expression or specified face channels only.','Expression/face channels change; no other action occurs.'),
    'apply':('Apply the selected makeup or custom layer.','Makeup layer/appearance changes.'),
    'remove':('Remove makeup.','Makeup appearance changes.'),
    'learned_motion':('Try an observed or personally fitted movement in the present body pose. Its weights use measured sensory state. A visual estimate can be partial. Check actual effects.','Measured applied controls, current sensory domain, physical constraints and resulting effect.'),
    'pose':('Named performance or custom direct articulation of any native joint axis in the current posture. Custom preserves untouched axes and respects physical contact; no forced stand or phone release.','Measured actual body geometry, admitted joint controls and contact constraints.'),
    'dance':('Perform the selected learned or built-in dance.','Motion plays and completion is reported.'),
    'practice':('Perform and practice the selected pose.','Pose and practice result.'),
    'routine':('Perform the selected sequence of movements.','Motion sequence and completion result.'),
    'explore':('Explore a new pose or movement sequence and retain successful named explorations.','Repertoire entry and motion result.'),
    'photo':('Request a photograph with the selected camera. Native Room camera switches Android to the Room app.','Shutter capture ID and processing receipt; usable final media follows ray render, any configured conversion and phone sync.'),
    'video':('Start a timed recording of the actual room scene with the selected camera. Continue moving or perform another action while recording. Android apps are not switched.','Recording completion creates a processing receipt; usable final media follows ray render, any configured conversion and phone sync.'),
    'media_status':('Inspect current readiness of an exact existing source or final capture ID. No recording, rerender, app launch or physical action.','Actual ray render, final inference, and phone delivery status and progress for that ID.'),
    'room_read':('Read private Room correspondence.','Read position and incoming messages.'),
    'room_message':('Send a conversational reply or new message directly to the private Room participants. No Android action needed.','Actual Room message receipt; not an external app action.'),
}
ROOM_VARIANT_EFFECTS={
    'pose':{**{k:('Existing named performance demonstration; may reposition body.', 'Actual rendered movement and observed effect.') for k in performance.POSES if k!='custom'},
            'custom':('Direct continuous native joint controls in the current supported posture. No forced stand or phone release.','Measured positions, local rotations, admitted controls, range and constraints.')},
    'style_room':{'custom':('Apply room appearance settings.','Room revision/settings change.'),
                  'original':('Restore original room appearance.','Room settings change.'),
                  'previous':('Restore previous room appearance.','Room settings change.')},
    'ring_light':{'set':(ring_light.SET_DESCRIPTION,'Ring light settings change; unspecified settings remain as they were.'),
                  'move':(ring_light.MOVE_DESCRIPTION,'Placement changes; existing settings persist after the carrying motion.'),
                  'mount':('Place the phone in the ring light cradle.','Phone mount state changes.'),
                  'unmount':('Remove the phone from its cradle.','Phone mount state changes.')},
    'memory':{'save':('Create a private memory note.','New note is stored.'),
              'revise':('Edit an existing memory note.','Note contents/revision change.'),
              'archive':('Archive a private memory note.','Note removed from active retrieval.'),
              'recall':('Search stored notes for the query.','Matching notes are returned.')},
}
DEVICE_EFFECTS={
    'tap':('Activate the visible control at normalized x,y. Its label and current app determine the effect.','Changed screen/control state or app receipt.'),
    'hold':('Hold touch at normalized x,y.','Control may show a menu, selection or alternate action.'),
    'swipe':('Drag from x,y to x2,y2 in the active interface.','Scroll position, page or dragged control changes.'),
    'type':('Insert exact text into the focused editor. Text entry is not submission.','Editor contains the inserted text.'),
    'replace':('Replace text in the focused editor.','Editor displays the new text.'),
    'delete':('Send the keyboard delete/backspace key.','Focused text or selection changes.'),
    'enter':('Send the keyboard enter key; its effect depends on the focused control.','Actual editor or app state change.'),
    'back':('Navigate back in the current Android interface.','Previous screen or app appears.'),
    'home':('Return to the Android launcher.','Launcher appears.'),
    'recent':('Open Android recent-apps view.','Recent applications appear.'),
    'open':('Launch the installed package.','Foreground package changes.'),
    'browse':('Open the supplied public HTTPS page.','Browser displays the requested page or navigation result.'),
    'store':('Open a store listing or search.','Store result/listing appears.'),
    'install':('Request installation of the selected package.','Installed package list changes if successful.'),
    'compose':('Open an existing synced Room photo/video in a supported app media editor. Not a message composer.','Editor displays the chosen media; nothing is published.'),
    'open_media_editor':('Open an existing synced Room photo/video in a supported app media editor. Not a message composer.','Editor displays the chosen media; nothing is published.'),
}
def capability_effects(available):
    # Match the actual offered operations dynamically; no extra actions, no
    # removed targets, and no app-specific control heuristics.
    effects={}
    for action,targets in available.items():
        if action=='phone':
            effects[action]={v:list(DEVICE_EFFECTS[v]) for v in targets if v in DEVICE_EFFECTS}
        elif action in ROOM_VARIANT_EFFECTS:
            effects[action]={v:list(ROOM_VARIANT_EFFECTS[action][v]) for v in targets if v in ROOM_VARIANT_EFFECTS[action]}
        elif action in ROOM_EFFECTS:
            effects[action]=list(ROOM_EFFECTS[action])
    return effects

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
            phone_group(offered('type','replace'),{'text':{'type':'string','description':'Literal text for the focused editor, including Unicode punctuation and emoji'}},['text'])
            phone_group(offered('open','install','store'),{'input':obj({'package':{'type':'string','description':'Actual Android package identifier: installed apps for open, catalog for install/store.'}},['package'])},['input'])
            phone_group(offered('store'),{'text':STR},['text'])
            phone_group(offered('browse'),{'input':obj({'url':STR},['url'])},['input'])
            phone_group(offered('compose','open_media_editor'),{'input':obj({'package':{'type':'string','description':'One actual package from mediaCatalog.supportedEditorPackages.'},'media':{'type':'string','description':'Exact existing capture ID (32 hex characters) or its listed file in mediaCatalog.syncedFiles (table rows follow columns if compacted). Either identifies the same synced photo or video; not a message, caption or object name.'}},['package','media'])},['input'])
            other=[v for v in targets if v not in ('tap','hold','swipe','type','replace','open','install','store','browse','compose','open_media_editor')]
            phone_group(other)
        elif action=='delegate':
            import resident_nova
            add(action,fields={'delegation':resident_nova.schema()},required=['delegation'])
        elif action=='context_lookup':
            add(action, fields={'target':dict(type='string', pattern='^[a-z]+:[^<>]+$',
                description='Exact local record reference, catalog:message:0 or catalog:memory:0, or a supplied goal history reference. Use real IDs only.')},
                required=['target'])
        elif action=='media_status':
            add(action,(),dynamic_target=True)
        elif action=='room_message':
            fields={'text':{'type':'string','description':'Your conversational reply or new message to actual private Room participants (owner and coach). This is a real direct action and needs no phone interaction.'}}
            fields['addressedTo']={'type':'array','items':enum(['owner','coach']),'description':'Optional intended participant(s); actual audience remains the Room.'}
            from resident_turns import eligible_reply_ids
            reply_ids=eligible_reply_ids(observation)
            # A reply links actual distinct incoming messages from this
            # observation. Bound the grammar by their measured cardinality,
            # not by a fixed limit; the existing native validator deduplicates
            # links and verifies identity again at execution.
            if reply_ids:
                fields['replyToMessageIds']={'type':'array','items':{'type':'integer','enum':reply_ids},
                    'maxItems':len(reply_ids),
                    'description':'Optional exact incoming owner/coach Room IDs this answer addresses. Omit to initiate conversation. The audience remains the Room.'}
            if (observation.get('roomAttachment') or {}).get('id'):
                fields['attach']={'type':'boolean','description':'Optionally attach the specific existing capture in roomAttachment. Text delivery is independent of attachment availability.'}
            add(action,(),fields,['text'])
        elif action=='room_read':
            add(action)
        elif action=='review_experience':
            add(action,(),{'reflection':{'type':'string','description':'Evidence-based conclusion, or why the current evidence does not support a reusable lesson yet.'},
                           'combineMotion':obj({'label':STR,'bodySkill':STR,'detailSkill':STR},
                                               ['label','bodySkill','detailSkill']),
                           'nameMotion':obj({'skill':STR,'label':STR},['skill','label']),
                           'learnMotion':obj({'label':STR,'operationIds':{'type':'array','minItems':1,'items':STR}},['label','operationIds'])},['reflection'])
        elif action=='review_progress':
            add(action,(),{'reflection':{'type':'string','description':'Candid assessment of intended outcome versus observed effects, whether the approach is useful, and any alternative worth considering. It is advice, not an instruction.'}},['reflection'])
        elif action=='memory':
            fields=deepcopy(vault.NOTE_SCHEMA['properties']);fields.pop('op',None)
            # A saved note needs its body. A missing title is derived by
            # the notebook; explicit and incidental notes share that contract.
            for target in targets:
                required={'save':('body',),'revise':('id','body'),'archive':('id',)}.get(target,())
                add(action,[target],{'note':obj(fields,required)},('note',))
        elif action=='express':
            channels=look['faceChannels']['properties']
            face=obj({'channel':enum(channels),'value':{'type':'number'}},['channel','value'])
            add(action,targets,{'expressionStrength':look['expressionStrength'],'faceChannels':{'type':'array','items':face,'minItems':1}},())
        elif action in ('apply','remove'):
            areas=look['makeupLayers']['properties']
            layer=obj({'area':enum(areas),'color':STR,'amount':{'type':'number','minimum':0,'maximum':1}},['area','color','amount'])
            add(action,targets,{'makeupLayers':{'type':'array','items':layer}},dynamic_target=bool(targets))
        elif action=='pose':
            joints=obj({'joint':enum(performance.JOINT_SCHEMA['properties']),'angles':{'type':'array','items':{'type':'number'}}},['joint','angles'])
            for target in targets:
                add(action,[target],{'seconds':INT,'joints':ref('joints',{'type':'array','items':joints,'minItems':1})},('joints',) if target=='custom' else ())
        elif action=='explore':
            for target in targets:
                args={'name':STR,'base':STR}
                if target=='pose':args['joints']=ref('joints',{'type':'array','items':obj({'joint':enum(performance.JOINT_SCHEMA['properties']),'angles':{'type':'array','items':{'type':'number'}}},['joint','angles'])})
                else:args['steps']={'type':'array','minItems':2,'maxItems':8,'items':STR}
                add(action,[target],args)
        elif action=='tool_contact':
            import tool_contact
            for target in targets:
                surfaces=(observation.get('toolContactSurfaces') or {}).get(target,[])
                if surfaces:add(action,[target],{'surface':enum(surfaces),'direction':enum(list(tool_contact.DIRECTIONS))},('surface','direction'))
        elif action=='take_textile':
            for target in targets:
                fields={'hand':enum(['left','right'])}
                if target.startswith('cloth-'):fields['point']={'type':'array','items':{'type':'number'},'minItems':2,'maxItems':2}
                add(action,[target],fields,list(fields))
        elif action=='move_textile':
            add(action,targets,{'hand':enum(['left','right']),'destination':{'type':'array','items':{'type':'number'},'minItems':3,'maxItems':3},'yaw':{'type':'number'}},['destination'])
        elif action=='operate_tool':
            add(action,targets,{'pressure':{'type':'number','minimum':0,'maximum':1}},['pressure'])
        elif action=='wear_textile':
            import textiles
            add(action,targets,{'hand':enum(['left','right']),'joint':enum(textiles.JOINTS)},['joint'])
        elif action in ('release_textile','remove_textile'):
            add(action,targets,{'hand':enum(['left','right'])})
        elif action=='grasp_fabric':
            point={'type':'array','items':{'type':'number','minimum':0,'maximum':1},'minItems':2,'maxItems':2}
            add(action,targets,{'point':point,'hand':enum(['left','right'])},['point'])
        elif action=='move_fabric':
            add(action,targets,{'destination':{'type':'array','items':{'type':'number'},'minItems':3,'maxItems':3}},['destination'])
        elif action=='move_object':
            dest={'oneOf':[STR,{'type':'array','minItems':4,'maxItems':4,'items':{'type':'number'}}],
                  'description':'Named support for automatic placement, or exact native [x,y,z,yaw]: object center in room metres and yaw radians; must have physical support and clearance.'}
            add(action,targets,{'destination':dest},dynamic_target=True)
        elif action=='walk':
            extras={'groom':STR} if available.get('groom') else {}
            add(action,targets,extras,dynamic_target=True)
        elif action=='ring_light':
            for target in targets:
                fields={}
                if target=='move':
                    fields={'support':enum(['floor','vanity','bench'])}
                    for k in ('x','z'):
                        fields[k]={'type':'number','description':ring_light.PARAMETER_UNITS[k]}
                if target=='set':
                    fields={'on':BOOL}
                    for k,(lo,hi) in ring_light.LIMITS.items():
                        fields[k]={'type':'number','minimum':lo,'maximum':hi,'description':ring_light.PARAMETER_UNITS[k]}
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
        'reflection':STR,'remember':STR,'note':deepcopy(vault.NOTE_SCHEMA),
        'attentions':{'type':'array','items':STR},
        'thoughtSuggestions':{'type':'array','items':obj({'topic':STR,'depth':enum(['quick','reflect','critical','deep']),'budgetTokens':{'type':'integer','minimum':0}},['topic','depth'])}}
    import resident_working_memory
    import resident_turns
    cognitive=resident_working_memory.schema_fields()
    # The same model-authored plan is valid in both mutually exclusive
    # response envelopes. Define it once, without eliminating any field.
    plan=cognitive["intention"]["properties"]["plan"]
    cognitive["intention"]["properties"]["plan"]=ref("intentionPlan",plan)
    import resident_nova, resident_spatial
    cognitive.update(resident_spatial.schema_fields())
    cognitive['turnUpdates']=resident_turns.schema()
    # Current request is a separate informational report, not a task
    # assignment, classification gate, or required focus for the action.
    required=[]
    cognitive['currentRequest']={'type':'object','additionalProperties':False,
        'description':'Optional interpretation of an actual owner activity request, or a correction/null for a source previously mistaken as a request. A greeting, question seeking a conversational answer, or remark is a conversation turn, not an activity assignment. Omit this field if unchanged or irrelevant. Information only; it does not constrain your chosen operation.',
        'properties':{'messageId':{'type':['integer','null']},'request':{'type':['string','null']}},
        'required':['messageId','request']}
    # A direct delegate already expresses its complete edit. Separate the
    # response alternatives before decoding so another, incompatible goal
    # cannot be offered as a sibling. Other operations retain the existing
    # optional companion edit and every shared cognitive field.
    common.pop('operation')
    shared={**common,**cognitive}
    primary=[v for v in variants if v['properties']['action']['enum']==['delegate']]
    ordinary=[v for v in variants if v not in primary]
    def envelope(operations,companion):
        properties={'operation':{'oneOf':operations}}
        if companion:properties['novaGoal']=resident_nova.schema()
        return obj({**properties,**shared},[*required,'operation'])
    branches=[]
    if primary:branches.append(envelope(primary,False))
    if ordinary or not primary:branches.append(envelope(ordinary,True))
    result=branches[0] if len(branches)==1 else {'type':'object','oneOf':branches}
    if defs:result['$defs']=defs
    def refs(value):
        if isinstance(value,dict):
            props=value.get('properties')
            if isinstance(props,dict) and 'body' in props and 'kind' in props and 'links' in props:
                props['experienceRefs']={'type':'array','items':{'type':'integer','minimum':1},'description':'Exact experience event IDs supporting this lesson.'}
            for v in value.values():refs(v)
        elif isinstance(value,list):
            for v in value:refs(v)
    refs(result)
    return _factor_shared_envelopes(result)


def _factor_shared_envelopes(spec):
    """Name exact repeated definitions; keep the same two exclusive envelopes.

    The provider already resolves local #/$defs references (intentionPlan).
    No action alternative, required field or meaning is removed. Sleep and
    direct-only schemas remain untouched.
    """
    branches=spec.get('oneOf') or []
    if len(branches)!=2:return spec
    primary,companion=branches
    direct=primary.get('properties',{});other=companion.get('properties',{})
    variants=(direct.get('operation') or {}).get('oneOf') or []
    if len(variants)!=1 or variants[0].get('properties',{}).get('action',{}).get('enum')!=['delegate']:
        return spec
    nested=variants[0]['properties']
    if 'novaGoal' not in other or nested.get('delegation')!=other['novaGoal']:return spec
    defs=spec.setdefault('$defs',{})
    def same(name,a,b,key1,key2):
        value=a.get(key1)
        if value is None or value!=b.get(key2):return
        replacement={'$ref':'#/$defs/'+name}
        # Factor only when it actually reduces the serialized schema.
        old=len(json.dumps(value,separators=(',',':'),ensure_ascii=False).encode())*2
        new=len(json.dumps({name:value},separators=(',',':'),ensure_ascii=False).encode())+2*len(json.dumps(replacement,separators=(',',':')).encode())
        if new>=old:return
        defs[name]=value
        a[key1]=replacement;b[key2]=dict(replacement)
    same('goalDelegation',nested,other,'delegation','novaGoal')
    for key in direct:
        if key!='operation' and key in other:
            same('shared_'+key,direct,other,key,key)
    return spec

def decision_branches(spec):
    # Both variants use the same ordered object contract. This also supports
    # physical-only and legacy schemas without an outer alternatives array.
    return spec.get('oneOf') or [spec]


def operation_variants(spec):
    return [variant for branch in decision_branches(spec)
            for variant in branch['properties']['operation']['oneOf']]


def decode(decision):
    # Adapt the typed transport back to the room's existing action contract.
    # Backward compatibility for unstructured/local test adapters that
    # already return the flat action shape; no extra model turn.
    result=dict(decision)
    operation=result.pop('operation',None)
    if isinstance(operation,dict):result.update(operation)
    if result.get('action')=='delegate':
        # The mandatory operation can now express the motor delegation
        # itself. Retain the compatible optional top-level edit on other
        # operations; do not apply two ambiguous edits from one decision.
        nested=result.pop('delegation',None)
        other=result.get('novaGoal')
        if nested is None:nested=other
        elif other is not None and nested!=other:
            raise ValueError('Choose one SenseNova delegation edit')
        if not isinstance(nested,dict) or not nested:
            raise ValueError('Supply the delegation you choose to issue')
        edit=dict(nested)
        edit.setdefault('state','active')
        result['novaGoal']=edit
    for key,name,value in (('faceChannels','channel','value'),('joints','joint','angles')):
        if isinstance(result.get(key),list):
            rows=result[key];mapped={item[name]:item[value] for item in rows}
            if len(mapped)!=len(rows):raise ValueError('Duplicate native control edit')
            result[key]=mapped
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


def read_owner_app_instructions(data):
    if data is None:return {}
    path=Path(data)/'owner-app-instructions.json'
    if not path.is_file():return {}
    result=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(result,dict) or not all(isinstance(k,str) and isinstance(v,str) for k,v in result.items()):
        raise ValueError('Invalid owner app configuration')
    return result


def save_owner_app_instructions(data,package,instructions):
    if not isinstance(package,str) or not package.strip() or package!=package.strip() or not isinstance(instructions,str):
        raise ValueError('Supply an app package and instruction text')
    root=Path(data);settings=read_owner_app_instructions(root)
    if instructions:settings[package]=instructions
    else:settings.pop(package,None)
    name=None
    try:
        with tempfile.NamedTemporaryFile(dir=root,prefix='.owner-app-',delete=False) as f:
            name=f.name;os.fchmod(f.fileno(),0o600)
            f.write(json.dumps(settings,ensure_ascii=False).encode('utf-8'));f.flush();os.fsync(f.fileno())
        os.replace(name,root/'owner-app-instructions.json');name=None
    finally:
        if name:Path(name).unlink(missing_ok=True)
    return read_owner_app_instructions(root)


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
