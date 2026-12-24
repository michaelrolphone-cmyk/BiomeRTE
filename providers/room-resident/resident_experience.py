"""Resident experience history: durable observed facts, not action restrictions."""
import gzip,hashlib,json
from copy import deepcopy

TABLE='resident_experience_events'
def encode(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)

def put(db,event):
    text=encode(event)
    key=hashlib.sha256(text.encode()).hexdigest()
    db.execute("INSERT OR IGNORE INTO "+TABLE+"(identity,body) VALUES(?,?)",(key,text))

def initialize(db,state,path=None):
    existed=db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(TABLE,)).fetchone()
    db.execute("CREATE TABLE IF NOT EXISTS "+TABLE+"(seq INTEGER PRIMARY KEY AUTOINCREMENT,identity TEXT UNIQUE NOT NULL,body TEXT NOT NULL)")
    db.execute('CREATE TABLE IF NOT EXISTS resident_experience_skill_links(note_id INTEGER,event_id INTEGER,PRIMARY KEY(note_id,event_id))')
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
                        user=decode(req)['messages'][-1]['content'];obs=decode(user if isinstance(user,str) else user[0]['text'])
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

def state_facts(s):
    return {k:deepcopy(s[k]) for k in ('posture','phoneHeld','lamp','closetOpen','x','z','yaw','phoneLocation','ringLight','placement','energy','outfit','hair','makeup') if k in s}

def link_note(db,result,note):
    import re
    if not isinstance(note,dict) or not isinstance(result,str):return
    match=re.search(r'^(?:Saved|Revised) note #(\d+)',result)
    if not match:return
    for seq in note.get('experienceRefs') or []:
        if type(seq) is int and db.execute('SELECT 1 FROM '+TABLE+' WHERE seq=?',(seq,)).fetchone():
            db.execute('INSERT OR IGNORE INTO resident_experience_skill_links VALUES(?,?)',(int(match[1]),seq))

def skill_sources(db,skill):
    return dict(skill,experienceRefs=[r[0] for r in db.execute('SELECT event_id FROM resident_experience_skill_links WHERE note_id=? ORDER BY event_id',(skill['id'],))])

def decision_record(db,thought,observation,decision):
    put(db,dict(kind='decision and dispatch result',source='actual resident decision',
                thoughtId=thought['id'],operation=thought.get('operation'),at=thought['at'],
                action=thought.get('action'),target=thought.get('target'),intent=thought.get('intent'),
                outcome=thought.get('result'),feedback=thought.get('feedback'),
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

def recent_for_assessment(db,byte_budget):
    # Chronological recent causal records, not a synthetic ranking or result.
    # Full records remain in the durable retrospective history. Keep this
    # projection compact so critical judgment can coexist with fast thought.
    rows=[];used=0
    for seq,body in db.execute("SELECT seq,body FROM "+TABLE+" ORDER BY seq DESC"):
        obj=json.loads(body)
        row={k:obj[k] for k in ('kind','source','operation','thoughtId','at','action','target','intent','outcome','feedback','confidence','observation','parameters','before','after') if k in obj}
        row['id']=seq
        if obj.get('android'):
            d=obj['android'];row['android']={k:d[k] for k in ('package','targetControls','visibleControls') if k in d}
        if obj.get('screenChanges'):
            d=obj['screenChanges'];row['screenChanges']={k:[v for v in d.get(k,[]) if v.get('editable') or v.get('checked') is not None or v.get('selected') is not None] for k in ('added','removed')}
            row['screenChanges'].update({k:d[k] for k in ('beforePackage','afterPackage') if k in d})
        old=obj.get('worldBefore') or {};new=obj.get('worldAfter') or {}
        if old and new:row['worldChanges']={k:{'before':old[k],'after':new[k]} for k in old.keys() & new.keys() if old[k]!=new[k]}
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
