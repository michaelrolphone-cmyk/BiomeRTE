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
    msg={k:row[k] for k in ('id','from','text','time','photo','mediaId','kind','quality','channel','author','replyToMessageIds','linkedResidentReplyIds','addressedTo','perceived','perceivedAt','perceptionSource','contextLookupId','contentOmitted') if k in row}
    msg['from']=sender
    msg['channel']='room'
    msg['author']=sender
    msg['destination']='private Room conversation'
    msg['recipientRoles']=[p for p in ROOM_PARTICIPANTS if p!=sender] # audience roles, not read receipts
    return msg

def room_turns(db,read_through):
    latest={}
    for sender in ROOM_PARTICIPANTS:
        row=db.execute("SELECT id,sender,body,stamp,photo FROM messages WHERE sender=? ORDER BY id DESC LIMIT 1",(sender,)).fetchone()
        if row:
            latest[sender]=dict(id=row[0],**{'from':row[1]},text=row[2],time=row[3],photo=bool(row[4]))
    outgoing=latest.get('resident')
    # All incoming IDs since the last actual resident delivery, including
    # those already perceived. This is chronology, not inferred reply debt.
    import resident_room_receipts as receipts
    since=[dict(id=row[0],**{'from':row[1]},time=row[2],**receipts.perceived_state(db,row[0]))
           for row in db.execute("SELECT id,sender,stamp FROM messages WHERE sender IN ('owner','coach') AND id>? ORDER BY id",(outgoing['id'] if outgoing else 0,))]
    state=dict(latestOwnerMessageId=(latest.get('owner') or {}).get('id'),
               latestCoachMessageId=(latest.get('coach') or {}).get('id'),
               latestResidentMessageId=(outgoing or {}).get('id'),
               perceivedThroughId=read_through,incomingAfterLastResidentMessage=since,
               meaning='Actual Room conversation chronology. Perceived means input was received by a thought, not that you sent a reply. These incoming messages occurred after your latest actual Room message, if any. These are conversation records; a message can contain a request, question or remark. The chronology is not a list of required actions. The separately reported current request remains available. room_message sends directly to Room participants without Android.')
    for row in latest.values():row.update(receipts.message_metadata(db,row['id']))
    return state,list(latest.values())


def correspondence(o):
    """Each actual message appears once; references retain real IDs."""
    seen=set()
    # New incoming messages precede history, then older unclassified sources.
    for k in ('incomingMessages','conversation','inputEvents','ownerInputHistory','roomTurnMessages'):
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
        if not rows and k in ('inputEvents','ownerInputHistory','roomTurnMessages'):o.pop(k,None)
    o['roomCorrespondence']=ROOM_CHANNEL.copy()

def wire_correspondence(context):
    """Native chat roles carry real private Room turns once, while world facts stay data."""
    projection=dict(context)
    history={}
    labels={'resident':('assistant','Sophia (self)'),
            'owner':('user','Room owner'),
            'coach':('user','Routine Coach')}
    for key in ('incomingMessages','conversation','inputEvents','ownerInputHistory','roomTurnMessages'):
        source=context.get(key)
        if not isinstance(source,list):continue
        metadata=[]
        for row in source:
            if not isinstance(row,dict):
                metadata.append(row);continue
            ident=row.get('id');sender=row.get('from');body=row.get('text')
            if (row.get('channel')=='room' and type(ident) is int and sender in labels and isinstance(body,str)):
                if ident not in history:
                    role,label=labels[sender]
                    history[ident]={'role':role,'content':f'Room message #{ident} — {label}:\n{body}'}
                metadata.append({k:v for k,v in row.items() if k!='text'})
            else:
                # Unattributed or non-Room observations never become a human turn.
                metadata.append(row.copy())
        projection[key]=metadata
    if history:
        # Keep retrieved history adjacent to its provenance, distinct from
        # current appearance and device state. Do not duplicate raw messages.
        for key in ('spatialAttention','activityContinuity','novaGoal'):
            if key in projection:
                projection[key]=projection.pop(key)
        projection['observationSource']=(
            'Room turns are correspondence. This data mixes current observations with history. '
            'For past outcomes use the recorded result at the relevant event, including changes.after. '
            'A current view cannot establish what happened earlier. Say when the record is insufficient. '
            'Use room_message to answer a participant. Distinguish answering a question from starting or resuming work.')
        attention = projection.get('spatialAttention') or {}
        activity = projection.get('activityContinuity') or {}
        if (attention.get('regions') == [] and activity.get('recent') == []
                and not activity.get('relatedEarlier')):
            projection['observationSource'] += (
                ' No events are shown in spatial attention or recent activity. '
                'A missing record leaves the past uncertain. Distinguish what you know from a guess.')
    return [history[i] for i in sorted(history)],projection


def request_projection(view,depth):
    """Keep current request and raw source IDs, distinguish older model interpretations."""
    r=dict(view)
    # Unreported owner input is not an unreported task. Give its actual IDs
    # as unclassified sources, not an instruction to report a request.
    r['unclassifiedOwnerMessageIds']=r.pop('unreportedRequestIds',[])
    # Raw owner messages are provided separately. Prior interpretations remain
    # retrievable in deep review but are not repeated as current facts.
    r['other']=[{k:v for k,v in item.items() if depth=='deep' or k!='goal'} for item in view.get('other',[])]
    r['olderInterpretations']=[{k:item[k] for k in ('messageId','kind','from','time','revisesMessageIds') if k in item}
         for item in view.get('interpretations',[]) ]
    current=set((view.get('current') or {}).get('ids',[]))
    r['interpretations']=[dict(item,provenance='resident interpretation; not a verbatim owner message')
        for item in view.get('interpretations',[]) if item.get('messageId') in current or depth=='deep']
    if not r.get('lastSetAside'):r.pop('lastSetAside',None)
    r['meaning']='Current describes the latest open interpretation, never an assigned focus. A retired approach or your own perspective cannot prove a result. Questions and conversation are separate.'
    return r

def action_evidence(mind):
    """Compact repeated factual observations without losing frequency or target."""
    grouped=OrderedDict()
    from resident_action_evidence import historical_event
    import json
    for row in mind.get('observations',[]):
        row=historical_event(row)
        effect=row.get('physicalEffect') or {}
        key=tuple(row.get(k) for k in ('kind','action','target','observation','confidence'))+(effect.get('status'),json.dumps(effect.get('changes',{}),sort_keys=True), (row.get('mediaReceipt') or {}).get('sourceCaptureId'),(row.get('conversationReceipt') or {}).get('id'),(row.get('contextReceipt') or {}).get('reference'))
        record=grouped.pop(key,None)
        if record is None:
            record={k:row[k] for k in ('kind','action','target','observation','confidence','operation','thoughtId','parameters') if k in row}
            record['count']=0
        record['count']+=1
        if 'at' in row:record['lastAt']=row['at']
        for k in ('operation','thoughtId','parameters','physicalEffect','mediaReceipt','conversationReceipt','contextReceipt'):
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


def decision_turns(turns, projection, observation):
    """Keep the newest incoming Room turn next to the decision.

    Only reorder against a fresh incoming message, never old correspondence.
    Keep images attached to the exact observation that supplied them.
    """
    if turns and turns[-1]['role'] == 'user':
        incoming = projection.get('incomingMessages') or []
        if any(isinstance(row, dict) and row.get('channel') == 'room' and type(row.get('id')) is int
               and turns[-1]['content'].startswith(f"Room message #{row['id']} — ")
               for row in incoming):
            return [*turns[:-1], observation, turns[-1]]
    return [*turns, observation]


def observation_content(messages):
    """Read the factual turn of current or legacy requests without parsing chat prose."""
    last = messages[-1]['content']
    if isinstance(last, str) and last.startswith('Room message #') and len(messages) >= 2:
        return messages[-2]['content']
    return last
