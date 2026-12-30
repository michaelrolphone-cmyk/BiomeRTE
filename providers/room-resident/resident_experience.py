"""Resident experience history: durable observed facts, not action restrictions."""
import gzip,hashlib,json
from copy import deepcopy

TABLE='resident_experience_events'
# Passive observations carrying only an activeOperation are contemporaneous.
# Keep their association in the review without upgrading them to receipts.
EPISODE_SQL = ("coalesce('operation:'||nullif(json_extract(body,'$.operation'),''),"
               "'operation:'||nullif(json_extract(body,'$.activeOperation'),''),"
               "'thought:'||nullif(json_extract(body,'$.thoughtId'),''),'event:'||seq)")
def encode(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)

def put(db,event):
    text=encode(event)
    key=hashlib.sha256(text.encode()).hexdigest()
    db.execute("INSERT OR IGNORE INTO "+TABLE+"(identity,body) VALUES(?,?)",(key,text))

def initialize(db,state,path=None):
    existed=db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(TABLE,)).fetchone()
    db.execute("CREATE TABLE IF NOT EXISTS "+TABLE+"(seq INTEGER PRIMARY KEY AUTOINCREMENT,identity TEXT UNIQUE NOT NULL,body TEXT NOT NULL)")
    # A deep page previously rescanned and decoded the entire journal once
    # per selected operation while holding the world lock.
    db.execute(f'CREATE INDEX IF NOT EXISTS resident_review_episode ON {TABLE}({EPISODE_SQL},seq)')
    db.execute(f"CREATE INDEX IF NOT EXISTS resident_review_goal ON {TABLE}(json_extract(body,'$.goalId'),seq)")
    db.execute('CREATE TABLE IF NOT EXISTS resident_experience_skill_links(note_id INTEGER,event_id INTEGER,PRIMARY KEY(note_id,event_id))')
    db.execute('CREATE INDEX IF NOT EXISTS resident_skill_by_event ON resident_experience_skill_links(event_id,note_id)')
    if existed:return
    mind=state.get('residentMind') or {}
    # Older observations were already trimmed before this migration. Preserve
    # what actually remains, never invent missing causal links.
    records=[dict(e,source='retained observation') for e in mind.get('observations',[])]
    records.extend(dict(d,kind='historical decision',source='retained decision',thoughtId=d.get('id')) for d in mind.get('decisions',[]))
    records.extend(dict(kind='retained episode',noteId=i,title=title,observation=body,at=stamp,confidence='historical note; see original wording')
                   for i,title,body,stamp in db.execute("SELECT id,title,body,stamp FROM vault_notes WHERE kind='episode' AND archived=0 ORDER BY id"))
    # Logs retained after the most recent verified full cognitive/log reset can
    # supply exact prior decisions. Do not relabel them as executed or import
    # logs deliberately retained across a selective cognitive reset.
    if path is not None:
        from pathlib import Path
        marker=Path(path).parent/'reset.json'
        if marker.is_file():
            reset=json.loads(marker.read_text())
            if {'notes','thoughts','logs'}.issubset(reset.get('selected',[])) and reset.get('status')=='complete' and db.execute("SELECT 1 FROM sqlite_master WHERE name='model_calls'").fetchone():
                def decode(v):
                    if isinstance(v,bytes):v=gzip.decompress(v) if v[:2]==b'\x1f\x8b' else v
                    return json.loads(v)
                for ident,started,elapsed,error,req,rsp in db.execute("SELECT id,started,elapsed,error,request,response FROM model_calls WHERE started>=? AND elapsed IS NOT NULL ORDER BY id",(marker.stat().st_mtime,)):
                    try:
                        from resident_context_data import observation_content
                        user=observation_content(decode(req)['messages'])
                        obs=decode(user if isinstance(user,str) else user[0]['text'])
                        from resident_wire_compact import expand
                        obs=expand(obs)
                        raw=decode(rsp)['choices'][0]['message']['content'];answer=decode(raw)
                        decision=answer.get('operation',answer)
                        receipt=(obs.get('androidOperation') or {}).get('lastReceipt')
                        if isinstance(receipt,dict) and receipt.get('operation'):
                            records.append(dict(receipt,kind='historical device receipt',source='actual retained observation',
                                                at=receipt.get('observedAt') or receipt.get('receiptAt') or started,
                                                confidence='receipt status as recorded; intended outcome separately observed or unknown'))
                        records.append(dict(kind='historical model selection',source='actual retained model call',modelCallId=ident,at=started,elapsed=elapsed,
                                            action=decision.get('action'),target=decision.get('target'),confidence='selected; execution not established by this record',
                                            **attempted_context(obs,decision)))
                    except (KeyError,ValueError,TypeError,IndexError,OSError):continue
    for e in sorted(records,key=lambda e:e.get('at') or 0):
        try:put(db,e)
        except (TypeError,ValueError):put(db,dict(kind='historical record unavailable',at=e.get('at'),source=e.get('source'),modelCallId=e.get('modelCallId'),confidence='unreadable historical record'))

def flush(db,state):
    mind=state.get('residentMind') or {}
    for event in mind.pop('experiencePending',[]):put(db,event)

def affordance_delta(receipt):
    """Compact, local, historical accessibility evidence from a correlated pair.

    These labels describe changed native descriptors, not a complete screen,
    a classifier, clickable coordinates, or proof that a desired task worked.
    Editable contents are never copied; a hint is not a value.
    """
    if not isinstance(receipt,dict) or not receipt.get('operation'):return None
    before=receipt.get('before') or {};after=receipt.get('after') or {}
    if not (before.get('package') and after.get('package') and before.get('bridgeInstance')
            and before['bridgeInstance']==after.get('bridgeInstance')
            and isinstance(before.get('frameSequence'),int) and isinstance(after.get('frameSequence'),int)
            and after['frameSequence']>before['frameSequence']
            and receipt.get('receiptAt') is not None and receipt.get('observedAt') is not None):
        return None
    source={'operation':receipt['operation'],'receiptAt':receipt['receiptAt'],'observedAt':receipt['observedAt'],
            'bridgeInstance':before['bridgeInstance'],
            'before':{k:before[k] for k in ('package','frameSequence','capturedAt','focusedEditors') if k in before},
            'after':{k:after[k] for k in ('package','frameSequence','capturedAt','focusedEditors') if k in after}}
    existing=receipt.get('affordanceChanges')
    if isinstance(existing,dict) and existing.get('source')==source:
        return deepcopy(existing)
    changes=receipt.get('screenChanges') or {}
    if (receipt.get('status')!='post-input change observed'
            or changes.get('beforePackage')!=before['package'] or changes.get('afterPackage')!=after['package']
            or not isinstance(changes.get('added'),list) or not isinstance(changes.get('removed'),list)):
        return None
    def labels(rows,flag=None):
        return list(dict.fromkeys(n['label'] for n in rows
            if isinstance(n,dict) and not n.get('editable') and isinstance(n.get('label'),str) and n['label']
            and (n.get(flag) is True if flag else n.get('clickable') is True)))
    def editors(rows):
        found=[]
        for n in rows:
            if not isinstance(n,dict) or not n.get('editable'):continue
            e={k:n[k] for k in ('focused','editorState','textUnits','showingHint','hint') if k in n}
            if e and e not in found:found.append(e)
        return found
    old,new=changes['removed'],changes['added']
    a,b=labels(new),labels(old)
    result={'source':source,
            'meaning':'Changed native accessibility descriptors at the recorded observation, not current target authority or proof of the intended outcome. Hints are placeholders, not entered text.'}
    for key,values in (('addedClickableDescriptors',[x for x in a if x not in b]),
                       ('removedClickableDescriptors',[x for x in b if x not in a]),
                       ('changedDescriptorsWithSameLabel',[x for x in a if x in b])):
        if values:result[key]=values
    for flag,name in (('selected','Selected'),('checked','Checked')):
        a,b=labels(new,flag),labels(old,flag)
        if a!=b:
            result['added'+name+'Descriptors']=[x for x in a if x not in b]
            result['removed'+name+'Descriptors']=[x for x in b if x not in a]
    a,b=editors(new),editors(old)
    if a or b:result['editorDescriptors']={'removed':b,'added':a}
    if len(result)==2:return None
    return result


def control_snapshot(ui):
    if not ui or ui.get('sensitive') or ui.get('blocked'):return None
    # Preserve actual visible control descriptors, not screenshots or typed
    # message bodies. Editable values remain represented by state/length.
    out=[]
    for n in ui.get('nodes',[]):
        if not (n.get('clickable') or n.get('editable') or n.get('bounds')):continue
        v={k:n[k] for k in ('bounds','x','y','editable','focused','clickable','selected','checked','editorState','textUnits','showingHint') if k in n}
        if n.get('editable'):
            if 'hint' in n:v['hint']=n['hint']
        elif n.get('label'):v['label']=n['label']
        if v:out.append(v)
    return dict(package=ui.get('package'),controls=out)

def attempted_context(observation,decision):
    params={k:deepcopy(v) for k,v in decision.items() if k not in ('action','target','intent','text','note','remember','view','_residentThought')}
    if 'input' in params and isinstance(params['input'],dict):
        val=params['input'].pop('text',None)
        if isinstance(val,str):params['input']['textCharacters']=len(val)
    if isinstance(decision.get('text'),str) and decision['text']:params['textCharacters']=len(decision['text'])
    result=dict(world=state_facts(observation),parameters=params,
                observedLocalTime=observation.get('localTime'))
    if decision.get('action')=='phone':
        ui=control_snapshot(observation.get('android'))
        if ui:
            inp=decision.get('input') or {};x,y=inp.get('x'),inp.get('y')
            controls=ui['controls']
            if isinstance(x,(int,float)) and isinstance(y,(int,float)):
                relevant=[n for n in controls if ((b:=n.get('bounds')) and b[0]<=x<=b[2] and b[1]<=y<=b[3]) or (n.get('x')==x and n.get('y')==y)]
            else:relevant=[n for n in controls if n.get('focused') or n.get('editable')]
            result['android']=dict(package=ui['package'],targetControls=relevant,visibleControls=len(controls))
    return result

WORLD_FIELDS=('posture','phoneHeld','lamp','closetOpen','x','z','yaw','jointOffsets','nativeBodyPose','nativeBodyPosture',
              'phoneLocation','ringLight','placement','objects','energy','outfit','hair','hairSet','makeup')


def state_facts(s):
    # World.begin/finish supply raw state. Its object map contains only pose
    # overrides. "placement" is supplied separately by some observations.
    return {k:deepcopy(s[k]) for k in WORLD_FIELDS if k in s}


def _object_endpoint(state,key):
    """Resolve a sparse scene pose, including the first move from its authored position."""
    import grasp
    import math
    pose=state['objects'].get(key)
    if key not in grasp.OBJECTS:return pose
    if key=='phone':
        if state.get('phoneHeld'):return {'on':'hand'}
        if (state.get('ringLight') or {}).get('mounted'):return {'on':'ringLight'}
    if key not in state['objects']:pose=grasp.pose(state,key)
    def valid(p):
        return isinstance(p,(tuple,list)) and len(p)>=4 and all(type(v) in (int,float) for v in p[:4])
    if not valid(pose):return pose
    # A brush sample includes pitch. Authored poses omit a neutral pitch.
    if len(pose)==5 and pose[4]==0:pose=pose[:4]
    # Match the support test in World.observe. A move command's destination
    # says nothing about where the item landed after a failed grip.
    support=next((base for base in grasp.OBJECTS if base!=key
                  and (base not in state['objects'] or valid(state['objects'][base]))
                  and grasp._supports(state,base,key)),None)
    if not support and math.isclose(pose[1],grasp.OBJECTS[key]['size'][1]/2):support='floor'
    return dict(pose=list(pose),on=support or 'unresolved')


def _endpoint_changes(before,after,measured):
    changes={}
    for key in measured:
        old,new=before[key],after[key]
        if old==new:continue
        if key in ('objects','placement','hairSet') and isinstance(old,dict) and isinstance(new,dict):
            # Only changed IDs go into the prompt, including additions and
            # releases. Keep section choices separate from sensed hair drape.
            left,right={},{}
            for item in sorted(old.keys() | new.keys()):
                a,b=old.get(item),new.get(item)
                if a==b:continue
                if key=='objects':
                    a,b=_object_endpoint(before,item),_object_endpoint(after,item)
                    if a==b:continue
                left[item],right[item]=a,b
            if not left:continue
            old,new=left,right
        changes[key]=dict(before=old,after=new)
    return changes

def physical_effect(obj):
    if obj.get('kind')!='action result' or obj.get('action') in ('phone','text','read','memory','phone_result'):
        return None
    before=obj.get('worldBefore') or obj.get('before') or {}
    after=obj.get('worldAfter') or obj.get('after') or {}
    if not isinstance(before,dict) or not isinstance(after,dict):return None
    common=before.keys() & after.keys()
    measured=sorted(common-{'energy'})
    changed=_endpoint_changes(before,after,measured)
    physical=obj.get('physical') or {}
    for key in ('materialDisplacementM','objectDisplacementM','travelM'):
        if physical.get(key):
            changed[key]=dict(before=0.,after=physical[key])
            measured.append(key)
    result=dict(status='changed' if changed else 'unknown' if physical.get('contact')=='unknown' else 'unchanged' if measured else 'unknown',
                measured=measured,changes=changed,
                meaning='Endpoint differences and reported travel. Energy is separate. No cause or success inferred.')
    if 'energy' in common and before['energy']!=after['energy']:
        result['energy']=dict(before=before['energy'],after=after['energy'])
    if 'objects' in changed:result['poseUnits']='x,y,z metres, yaw and optional pitch radians'
    if 'hairSet' in changed:result['hairSetMeaning']='Section settings only. See hairFit for sensed drape.'
    return result


def observed_fields(event):
    """Only typed measurements. Never infer an intended result from a decision or text."""
    kind = event.get('kind')
    if kind == 'action result':
        receipt = event.get('conversationReceipt') or {}
        if (event.get('action') == 'text' and receipt.get('transport') == 'room-direct'
                and receipt.get('ok') is True and receipt.get('id') == event.get('operation')
                and receipt.get('id') and type(receipt.get('messageId')) is int):
            return {'room.deliveredMessageId': receipt['messageId']}
        # Compare actual endpoints even when the goal failed. An endpoint is
        # a historical measurement, not attribution of cause or task success.
        if event.get('confidence') not in ('observed','observed failure','observed change'):
            return {}
        if event.get('action') in ('phone','text','read','memory','phone_result'):
            return {}
        before = event.get('worldBefore') or event.get('before') or {}
        after = event.get('worldAfter') or event.get('after') or {}
        if isinstance(before,dict) and isinstance(after,dict):
            return {key: after[key] for key in WORLD_FIELDS if key in before and key in after
                    and type(after[key]) in (bool,str,int,float) and before[key]!=after[key]}
    if kind in ('device observation', 'foreground transition'):
        after = event.get('after') or {}
        if (event.get('confidence') in ('observed', 'observed change')
                and (kind=='foreground transition' or event.get('operation') and event.get('receiptAt') is not None)
                and isinstance(after, dict) and isinstance(after.get('package'), str)):
            return {'android.package': after['package']}
    return {}


def source_summaries(db, ids):
    """Project actual source records, including failed or unrelated citations."""
    if not ids:
        return []
    rows = db.execute('SELECT seq,body FROM resident_experience_events WHERE seq IN '
                      '(SELECT value FROM json_each(?)) ORDER BY seq', (encode(ids),))
    sources = []
    for seq, text in rows:
        event = json.loads(text)
        item = {k: event[k] for k in ('kind', 'at', 'action', 'target', 'confidence', 'status', 'goalOutcome', 'observationSource')
                if isinstance(event.get(k), (str, int, float))}
        item['id'] = seq
        effect = physical_effect(event)
        if effect:
            item['endpoint'] = effect['status']
        fields = observed_fields(event)
        if fields:
            item['measured'] = fields
        sources.append(item)
    return sources


def link_note(db,result,note):
    import re
    if not isinstance(note,dict) or not isinstance(result,str):return
    match=re.search(r'^(?:Saved|Revised) note #(\d+)',result)
    if not match:return
    refs=note.get('experienceRefs')
    for seq in refs if isinstance(refs,list) else ():
        if type(seq) is int and 0<seq<2**63 and db.execute('SELECT 1 FROM '+TABLE+' WHERE seq=?',(seq,)).fetchone():
            db.execute('INSERT OR IGNORE INTO resident_experience_skill_links VALUES(?,?)',(int(match[1]),seq))

def skill_sources(db,skill):
    if 'experienceRefs' in skill:
        return skill  # Already scoped to the current revision by the vault.
    return dict(skill,experienceRefs=[r[0] for r in db.execute('SELECT event_id FROM resident_experience_skill_links WHERE note_id=? ORDER BY event_id',(skill['id'],))])

def decision_record(db,thought,observation,decision):
    put(db,dict(kind='decision and dispatch result',source='actual resident decision',
                thoughtId=thought['id'],operation=thought.get('operation'),at=thought['at'],
                action=thought.get('action'),target=thought.get('target'),intent=thought.get('intent'),
                expectedEffect=thought.get('expectedEffect'),intentionId=thought.get('intentionId'),
                attentionEventId=thought.get('attentionEventId'),physicalGoalUpdate=thought.get('physicalGoalUpdate'),
                outcome=thought.get('result'),feedback=thought.get('feedback'),
                **({'reflection':thought['reflection']} if thought.get('reflection') else {}),
                **attempted_context(observation,decision)))

def review(db,cursor,byte_budget):
    # Every record is retained; transport a chronological page sized to finite
    # model capacity. No record is skipped or treated as a failure by age.
    latest=db.execute("SELECT coalesce(max(seq),0) FROM "+TABLE).fetchone()[0]
    if cursor>=latest:cursor=0
    rows=[];used=0
    for seq,text in db.execute("SELECT seq,body FROM "+TABLE+" WHERE seq>? ORDER BY seq",(cursor,)):
        # Always carry at least one full event; actual provider token counting
        # checks the final envelope before dispatch.
        size=len(text.encode('utf-8'))
        if rows and used+size>byte_budget:break
        rows.append(dict(json.loads(text),id=seq));used+=size
    return dict(after=cursor,through=rows[-1]['id'] if rows else cursor,latest=latest,events=rows)

def goal_page(db, goal_id, after, byte_budget):
    """Page actual goal history by journal sequence; never invent old ordinals."""
    rows=[];used=0;more=False
    for seq,raw in db.execute("SELECT seq,body FROM "+TABLE+" WHERE json_extract(body,'$.goalId')=? AND seq>? ORDER BY seq",(goal_id,after)):
        event=json.loads(raw)
        item={k:event[k] for k in ("kind","goalRevision","ordinal","status","action","target","executed","confidence","goalOutcome","observationSource","at","operation") if k in event}
        item.update(eventId=seq,reference="experience:"+str(seq))
        size=len(encode(item).encode("utf-8"))
        if rows and used+size>byte_budget:
            more=True;break
        rows.append(item);used+=size
    if not rows and not db.execute("SELECT 1 FROM "+TABLE+" WHERE json_extract(body,'$.goalId')=? LIMIT 1",(goal_id,)).fetchone():
        return None
    return dict(goalId=goal_id,after=after,events=rows,
                next="goal:"+goal_id+":"+str(rows[-1]["eventId"]) if more else None,
                meaning="Actual retained historical records, not current world state. Each experience reference retrieves its original evidence. Old records without ordinals remain unnumbered.")


def paired_review(db,cursor,byte_budget):
    """Page chronological evidence without separating a decision from its receipts."""
    latest=db.execute("SELECT coalesce(max(seq),0) FROM "+TABLE).fetchone()[0]
    original=cursor
    if cursor>=latest:cursor=0
    key_sql=EPISODE_SQL
    groups=[];selected=set();used=0;through=cursor
    for seq,key in db.execute("SELECT seq,"+key_sql+" FROM "+TABLE+" WHERE seq>? ORDER BY seq",(cursor,)):
        if key not in selected:
            records=[]
            for ident,body in db.execute("SELECT seq,body FROM "+TABLE+" WHERE "+key_sql+"=? ORDER BY seq",(key,)):
                obj=json.loads(body);row=_continuity_row(ident,obj)
                # Keep actual screen control additions/removals and receipt facts.
                if obj.get('screenChanges'):row['screenChanges']=obj['screenChanges']
                for name in ('receiptAt','observedAt','inputStarted','error','ok'):
                    if name in obj:row[name]=obj[name]
                row.update(_feedback(obj))
                records.append(row)
            group=dict(id=seq,reference=key,eventRefs=[r['id'] for r in records],records=records,pageThrough=seq)
            size=len(encode(group).encode())
            if groups and used+size>byte_budget:break
            groups.append(group);selected.add(key);used+=size
        through=seq
        groups[-1]['pageThrough']=through
    return dict(after=cursor,through=through,latest=latest,cursorAtSnapshot=original,events=groups)


def trim_review(history,count):
    history['events']=history['events'][:count]
    last=history['events'][-1] if history['events'] else {}
    history['through']=last.get('pageThrough',last.get('id',history['after']))
    return history['events']


def recent_for_assessment(db,byte_budget):
    # Chronological recent causal records, not a synthetic ranking or result.
    # Full records remain in the durable retrospective history. Keep this
    # projection compact so critical judgment can coexist with fast thought.
    rows=[];used=0
    for seq,body in db.execute("SELECT seq,body FROM "+TABLE+" ORDER BY seq DESC"):
        obj=json.loads(body)
        row={k:obj[k] for k in ('kind','source','noteId','operation','thoughtId','intentionId','at','receiptAt','observedAt','action','target','intent','expectedEffect','outcome','confidence','observation','observationSource','parameters','before','after','fabricContact','physical','goalId','goalRevision','status','executed','goalOutcome') if obj.get(k) is not None}
        row.update(_feedback(obj))
        row['id']=seq
        if obj.get('android'):
            d=obj['android'];row['android']={k:d[k] for k in ('package','targetControls','visibleControls') if k in d}
        if obj.get('screenChanges'):
            d=obj['screenChanges'];row['screenChanges']={k:[v for v in d.get(k,[]) if v.get('editable') or v.get('checked') is not None or v.get('selected') is not None] for k in ('added','removed')}
            row['screenChanges'].update({k:d[k] for k in ('beforePackage','afterPackage') if k in d})
        old=obj.get('worldBefore') or {};new=obj.get('worldAfter') or {}
        if old and new:row['worldChanges']={k:{'before':old[k],'after':new[k]} for k in old.keys() & new.keys()
                                            if k not in ('placement','objects','hairSet','energy') and old[k]!=new[k]}
        effect=physical_effect(obj)
        if effect:row['physicalEffect']=effect
        size=len(encode(row).encode())
        if rows and used+size>byte_budget:break
        rows.append(row);used+=size
    return dict(events=list(reversed(rows)),meaning='Chronological actual recent selections, execution results and observed changes. Accepted input is not achievement. Compare with your goals and current world; earlier full evidence remains in experience history.')

def advance(mind,review):
    if not review or not review.get('events'):return
    old=mind.get('experienceCursor',0)
    after=review['after'];latest=review['latest']
    if old==after or (after==0 and old>=latest):
        mind['experienceCursor']=review['through']


def foreground_transition(previous,current,activity,now):
    """Actual foreground change; never infer the cause from timing alone."""
    if not previous or not current or previous.get('sensitive') or current.get('sensitive') or previous.get('blocked') or current.get('blocked'):
        return None
    before,after=previous.get('package'),current.get('package')
    if not before or not after or before==after:return None
    result=dict(kind='foreground transition',source='observed Android foreground',at=now,
                before={'package':before,'controls':len(previous.get('nodes') or [])},
                after={'package':after,'controls':len(current.get('nodes') or [])},
                confidence='observed',observation='Android foreground changed; earlier screen controls are no longer current.')
    if activity:
        result['activeAction']=activity.get('action')
        result['activeOperation']=activity.get('id')
    return result


def _feedback(obj):
    """Keep the lookup receipt without replaying an earlier document revision."""
    data = obj.get('feedback')
    if isinstance(data, str) and data:
        return {'feedback': data}
    if isinstance(data, dict):
        if obj.get('action')=='context_lookup':
            return {'contextReceipt': {'reference':data['reference']}} if data.get('reference') else {}
        return {'feedback':data}
    return {}


def _continuity_row(seq,obj):
    # Only causal facts, avoiding full screenshots, body state, duplicated
    # editor text, or treating old intentions as present assignments.
    row={'id':seq}
    for k in ('goalId','goalRevision','attentionEventId','through','placementFeedback','physicalGoalUpdate',
              'noteId','receiptAt','observedAt',
              'status','executed','goalOutcome'):
        if obj.get(k) is not None:row[k]=obj[k]
    for k in ('kind','at','operation','thoughtId','intentionId','action','target','intent','expectedEffect','outcome','confidence','observation','observationSource','activeAction','activeOperation'):
        if obj.get(k) is not None:row[k]=obj[k]
    if isinstance(obj.get('feedback'),str) or obj.get('action')=='context_lookup':
        row.update(_feedback(obj))
    for receipt in ('mediaReceipt','conversationReceipt','fabricContact','physical'):
        if obj.get(receipt):row[receipt]=obj[receipt]
    # The immediate lookup result already arrives in actionFeedback. Historical
    # projections must not reassert an obsolete answer after a note revision,
    # or replay an entire nested catalogue each time this event is retrieved.
    lookup=obj.get('contextReceipt')
    if isinstance(lookup,dict) and lookup.get('reference'):
        row['contextReceipt']={'reference':lookup['reference']}
    params=obj.get('parameters') or {}
    if isinstance(params,dict):
        safe={k:v for k,v in params.items() if k not in ('note','text','remember','reflection','intent','joints','faceChannels','makeupLayers','room','steps')}
        if safe:row['parameters']=safe
    ui=obj.get('android') or {}
    if ui.get('package'):
        row['observedApp']=ui['package']
        targets=ui.get('targetControls') or []
        if targets:row['targetControls']=[{k:n[k] for k in ('label','x','y','editable','focused','bounds') if k in n} for n in targets]
    for k in ('before','after'):
        value=obj.get(k)
        if isinstance(value,dict) and value.get('package'):
            row[k]={n:value[n] for n in ('package','controls','editors','focusedEditors') if n in value}
    changes=obj.get('screenChanges') or {}
    if changes.get('beforePackage') or changes.get('afterPackage'):
        row['screenChange']={k:changes[k] for k in ('beforePackage','afterPackage') if k in changes}
    affordances=affordance_delta(obj)
    if affordances:row['affordanceChanges']=affordances
    before=obj.get('worldBefore') or {};after=obj.get('worldAfter') or {}
    changed={}
    for key in before.keys() & after.keys():
        if key in ('placement','objects','hairSet','energy'):continue  # sparse comparisons are in physicalEffect
        old,new=before[key],after[key]
        if old==new:continue
        if isinstance(old,dict) and isinstance(new,dict):
            changed[key]={k:[old[k],new[k]] for k in sorted(old.keys() & new.keys()) if old[k]!=new[k]}
        else:changed[key]=[old,new]
    if changed:row['worldChanges']=changed
    effect=physical_effect(obj)
    if effect:row['physicalEffect']=effect
    return row


def activity_continuity(db,package,topic,action,byte_budget):
    """Recent shared causal sequence, plus older context relevant to this thought."""
    # Transport budget, not a memory-retention or task-expiration rule.
    recent=[];related=[];used=0
    for seq,text in db.execute("SELECT seq,body FROM "+TABLE+" ORDER BY seq DESC"):
        row=_continuity_row(seq,json.loads(text));size=len(encode(row).encode('utf-8'))
        if recent and used+size>byte_budget*2//3:break
        recent.append(row);used+=size
    oldest=recent[-1]['id'] if recent else 0
    # Select exact app/action matches and topic terms from descriptive fields.
    # These are retrieval hints, not instructions or priorities.
    import re
    terms={t.casefold() for t in re.findall(r"[\w-]+",str(topic or '')) if len(t)>3}
    if oldest and (package or terms or action):
        predicates=[];args=[oldest]
        if package:
            predicates.append("(json_extract(body,'$.android.package')=? OR json_extract(body,'$.before.package')=? OR json_extract(body,'$.after.package')=?)")
            args.extend([package]*3)
        if action:
            predicates.append("json_extract(body,'$.action')=?");args.append(action)
        for term in sorted(terms):
            predicates.append("instr(lower(coalesce(json_extract(body,'$.intent'),'')||' '||coalesce(json_extract(body,'$.target'),'')||' '||coalesce(json_extract(body,'$.observation'),'')),?)>0")
            args.append(term)
        # SQL filters by matching source fields rather than decoding the full
        # history on every inference. Newer matching evidence comes first.
        sql="SELECT seq,body FROM "+TABLE+" WHERE seq<? AND ("+" OR ".join(predicates)+") ORDER BY seq DESC"
        for seq,text in db.execute(sql,args):
            row=_continuity_row(seq,json.loads(text));size=len(encode(row).encode('utf-8'))
            if used+size>byte_budget:break
            related.append(row);used+=size
    return dict(recent=list(reversed(recent)),relatedEarlier=list(reversed(related)),
                currentApp=package,meaning='Actual chronological decisions and observed effects, including interruptions and actions not executed. Earlier activity is history, not a task or retry instruction. Choose what to resume, change or leave unfinished.')
