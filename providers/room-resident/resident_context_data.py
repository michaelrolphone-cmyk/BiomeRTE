"""Facts and provenance for resident decisions, not a planner or policy layer."""
from collections import OrderedDict

ROOM_PARTICIPANTS={
    'resident':{'role':'self','identity':'Sophia'},
    'owner':{'role':'human owner','identity':'Room owner'},
    'coach':{'role':'routine coach','identity':'Routine Coach'},
}
ROOM_CHANNEL={'channel':'private Room chat','participants':ROOM_PARTICIPANTS,
              'meaning':'resident is your own previous message. Owner and coach are Room participants. External contacts are not participants in this conversation.'}

def room_message(row,default_sender='unknown'):
    sender=row.get('from',default_sender)
    msg={k:row[k] for k in ('id','from','text','time','photo','mediaId','kind','quality') if k in row}
    msg['from']=sender
    msg['channel']='room'
    msg['destination']='private Room conversation'
    msg['recipientRoles']=[p for p in ROOM_PARTICIPANTS if p!=sender] # audience roles, not read receipts
    return msg

def correspondence(o):
    """Each actual message appears once; references retain real IDs."""
    seen=set()
    # New incoming messages precede history, then older unclassified sources.
    for k in ('incomingMessages','conversation','inputEvents','ownerInputHistory'):
        source=o.get(k,[])
        if not isinstance(source,list):continue
        rows=[]
        for row in source:
            if not isinstance(row,dict):continue
            ident=row.get('id')
            if ident in seen:continue
            if ident is not None:seen.add(ident)
            rows.append(room_message(row,'owner' if k=='ownerInputHistory' else 'unknown'))
        o[k]=rows
        if not rows and k in ('inputEvents','ownerInputHistory'):o.pop(k,None)
    o['roomCorrespondence']=ROOM_CHANNEL.copy()

def request_projection(view,depth):
    """Keep current request and raw source IDs, distinguish older model interpretations."""
    r=dict(view)
    # Raw owner messages are provided separately. Prior interpretations remain
    # retrievable in deep review but are not repeated as current facts.
    r['other']=[{k:item[k] for k in (('ids','source','time','goal') if depth=='deep' else ('ids','source','time')) if k in item} for item in view.get('other',[])]
    r['olderInterpretations']=[{k:item[k] for k in ('messageId','kind','from','time','revisesMessageIds') if k in item}
         for item in view.get('interpretations',[]) ]
    current=set((view.get('current') or {}).get('ids',[]))
    r['interpretations']=[dict(item,provenance='resident interpretation; not a verbatim owner message')
        for item in view.get('interpretations',[]) if item.get('messageId') in current or depth=='deep']
    r['meaning']='Current is the resident-understood latest request; source IDs refer to actual messages. Older requests and interpretations are historical context, not commands to repeat. Any source may be reconsidered; none determines the action.'
    return r

def action_evidence(mind):
    """Compact repeated factual observations without losing frequency or target."""
    grouped=OrderedDict()
    from resident_action_evidence import historical_event
    for row in mind.get('observations',[]):
        row=historical_event(row)
        key=tuple(row.get(k) for k in ('kind','action','target','observation','confidence'))
        record=grouped.pop(key,None)
        if record is None:
            record={k:row[k] for k in ('kind','action','target','observation','confidence','operation','thoughtId','parameters') if k in row}
            record['count']=0
        record['count']+=1
        if 'at' in row:record['lastAt']=row['at']
        for k in ('operation','thoughtId','parameters'):
            if k in row:record[k]=row[k]
        grouped[key]=record
    return list(grouped.values())

def attempted_parameters(decision):
    # Preserve concrete operation arguments and provenance, without duplicating
    # entire conversational drafts already retained in the actual call log.
    data=decision.get('input') or {}
    if not isinstance(data,dict):return {}
    result={}
    for k in ('package','x','y','x2','y2','media'):
        if k not in data:continue
        v=data[k]
        if k=='media' and isinstance(v,str) and len(v)>120:
            result[k]={'kind':'text rather than file identifier','characters':len(v)}
        else:result[k]=v
    text=data.get('text',decision.get('text'))
    if isinstance(text,str):result['textCharacters']=len(text)
    return result

def android_editor(ui):
    fields=[{'label':n.get('label',''),'x':n.get('x'),'y':n.get('y'),
             'focused':n.get('focused') is True,'state':n.get('editorState','unknown'),
             **({'hint':n['hint']} if n.get('hint') else {})}
             for n in ui.get('nodes',[]) if n.get('editable')]
    return {'foregroundPackage':ui.get('package'),'focusedEditor':next((f for f in fields if f['focused']),None),
            'visibleEditors':fields,'meaning':'type and replace write only to the currently focused Android text editor. If focus is elsewhere, inspect visible controls or move focus. Text entry is not sending; observe the app result.'}
