"""Shared, model-authored continuity and independently observed facts.

A compute lane is not a person, goal, or authority. Item revisions merge by
observed identity/version; alternative proposals remain visible, never gates.
"""
from copy import deepcopy
import uuid

def get(mind):
    return mind.setdefault('continuity',{'revision':0,'items':{},'history':[],'alternatives':{}})

def schema_fields():
    source={'type':'integer','minimum':1};ident={'type':'string'}
    item={'type':'object','properties':{
        'id':ident,'kind':{'type':'string','description':'Your own category, e.g. belief, desire, concern, possibility, promise, plan, feeling or question.'},
        'content':{'type':'string','description':'Your own evolving thought, not an observed physical fact.'},
        'state':{'type':'string','description':'Your own description of its status. No predetermined lifecycle.'},
        'archive':{'type':'boolean','description':'True hides from active thoughts, false restores it. History is retained.'},
        'sourceMessageIds':{'type':'array','items':source},
        'relatedIds':{'type':'array','items':ident},
        'evidenceOperationIds':{'type':'array','items':ident},
        'expectedEffect':{'type':'string','description':'What you anticipate could happen, not a verified result.'},
        'resolveAlternativeIds':{'type':'array','items':ident,'description':'Optional alternative interpretations you have considered; removes them from active view but retains history.'}},
        'additionalProperties':False}
    return dict(continuityUpdates={'type':'array','items':item,'description':'Optional changes to individual shared thoughts. Any thought can originate, revise, archive, restore or relate a record; omit untouched fields. Contradictory later ideas remain alternatives. Nothing here requires an action or priority.'})

def apply(mind,updates,observation,thought,lane,now,source_ids=()):
    """Record per-item interpretations; protect no action or goal priority."""
    if not isinstance(updates,list):return []
    current=get(mind)
    snapshot=(observation.get('residentMind') or {}).get('continuity') or {}
    seen=snapshot.get('items',{})
    items=current['items'];written=[]
    visible=set(source_ids)
    known_ops=set((observation.get('residentMind') or {}).get('workingMemory',{}).get('operations',{}))
    for key in ('lastOutcome','lastRoomOutcome'):
        value=observation.get(key) or {}
        if value.get('id'):known_ops.add(value['id'])
    for row in observation.get('activityContinuity',{}).get('recent',[]) or []:
        if isinstance(row,dict) and row.get('operation'):known_ops.add(row['operation'])
    for update in updates:
        if not isinstance(update,dict):continue
        ident=update.get('id')
        if ident and ident not in items:
            # An unrecognized reference is not an actual known record.
            continue
        if not ident:
            if not isinstance(update.get('content'),str) or not update['content'].strip():continue
            ident=uuid.uuid4().hex
        old=items.get(ident)
        entry=deepcopy(old) if old else dict(id=ident,version=0,kind='thought',createdAt=now)
        for name in ('kind','content','state','expectedEffect'):
            if isinstance(update.get(name),str):entry[name]=update[name]
        if type(update.get('archive')) is bool:entry['archived']=update['archive']
        if isinstance(update.get('sourceMessageIds'),list):
            # Authoritative sender/channel provenance is taken from actual
            # messages elsewhere; a model may only link IDs it observed.
            entry['sourceMessageIds']=list(dict.fromkeys(x for x in update['sourceMessageIds'] if type(x) is int and (x in visible or x in (old or {}).get('sourceMessageIds',[]))))
        if isinstance(update.get('relatedIds'),list):
            entry['relatedIds']=list(dict.fromkeys(x for x in update['relatedIds'] if isinstance(x,str) and x in items and x!=ident))
        if isinstance(update.get('evidenceOperationIds'),list):
            entry['evidenceOperationIds']=list(dict.fromkeys(x for x in update['evidenceOperationIds'] if isinstance(x,str) and (x in known_ops or x in (old or {}).get('evidenceOperationIds',[]))))
        resolved=[x for x in update.get('resolveAlternativeIds',[]) if isinstance(x,str)] if isinstance(update.get('resolveAlternativeIds'),list) else []
        if old and not resolved and all(entry.get(k)==old.get(k) for k in set(entry)|set(old)):
            continue
        provenance=dict(author='resident model',thoughtId=thought,lane=lane,at=now,
                        observedVersion=(seen.get(ident) or {}).get('version',0),
                        meaning='Model interpretation; not an authoritative observed fact.')
        entry['provenance']=provenance
        if old and provenance['observedVersion']!=old.get('version',0):
            record=dict(id=uuid.uuid4().hex,recordId=ident,proposal=deepcopy(update),observedVersion=provenance['observedVersion'],
                        actualVersion=old.get('version'),provenance=provenance)
            current['alternatives'].setdefault(ident,[]).append(record)
            current['history'].append(dict(event='alternative',**record))
            current['revision']+=1
            continue
        entry['version']=(old or {}).get('version',0)+1
        entry['updatedAt']=now
        if old:current['history'].append(dict(event='revision',record=deepcopy(old),replacedBy=thought,at=now))
        items[ident]=entry;current['revision']+=1;written.append(ident)
        if resolved:
            alternatives=current['alternatives'].get(ident,[])
            for alternative in alternatives:
                if alternative['id'] in resolved:current['history'].append(dict(event='alternative considered',record=deepcopy(alternative),thoughtId=thought,at=now))
            current['alternatives'][ident]=[x for x in alternatives if x['id'] not in resolved]
    return written

def view(mind):
    """All lanes see the same model-owned records and alternate interpretations."""
    state=mind.get('continuity') or {}
    items=state.get('items',{})
    active=[deepcopy(v) for v in items.values() if not v.get('archived')]
    archived=[{k:v[k] for k in ('id','kind','content','state','version','updatedAt','provenance') if k in v} for v in items.values() if v.get('archived')]
    return dict(revision=state.get('revision',0),thoughts=active,archived=archived,
                alternativeInterpretations=deepcopy(state.get('alternatives',{})),
                meaning='Shared evolving beliefs, desires and concerns authored by you. All lanes receive this same state; new ideas can coexist and old ideas can be revised or restored. Actual observations and receipts are separate.')

def lookup(mind,ident):
    # The two shared narrative fields remain locally retrievable when a
    # thought deliberately requests them; never assert them as observations.
    field={'note':'continuityNote','assessment':'criticalAssessment'}.get(ident)
    if field and field in mind:
        return dict(record=deepcopy(mind[field]),author='resident model',
                    status='self-authored report; not observed evidence',
                    history=[deepcopy(r) for r in mind.get('sharedStateHistory',[]) if r.get('field')==field])
    state=mind.get('continuity') or {}
    record=(state.get('items') or {}).get(ident)
    if not record:return None
    history=[deepcopy(x) for x in state.get('history',[]) if x.get('recordId')==ident or
             (isinstance(x.get('record'),dict) and (x['record'].get('id')==ident or x['record'].get('recordId')==ident))]
    return dict(record=deepcopy(record),history=history,alternatives=deepcopy(state.get('alternatives',{}).get(ident,[])))

def visible_message_bodies(context):
    ids=set()
    for name in ('incomingMessages','conversation','inputEvents','ownerInputHistory','roomTurnMessages'):
        for item in context.get(name,[]) or []:
            if isinstance(item,dict) and type(item.get('id')) is int and isinstance(item.get('text'),str):ids.add(item['id'])
    for event in context.get('actionFeedback',[]) or []:
        receipt=event.get('contextReceipt') or {}
        record=receipt.get('record')
        if receipt.get('reference','').startswith('message:') and isinstance(record,dict) and isinstance(record.get('text'),str):
            ids.add(record['id'])
    return sorted(ids)

def omit_details(context,bytes_needed):
    """Transport-only paging from a measured resource shortage.

    Retain exact references and describe omissions; nothing in the database
    or model-owned state is removed. The model can explicitly look up records.
    """
    import json
    candidates=[];visible=set(x.get('id') for x in context.get('incomingMessages',[]) if isinstance(x,dict))
    for region in (context.get('spatialAttention') or {}).get('regions',[]):
        if region.get('records'):
            candidates.append((0,region['eventId'],region,'records','experience:'+str(region['eventId'])))
    goal=context.get('novaGoal') or {}
    for result in (goal.get('review') or {}).get('results',[]) + [goal.get('latest') or {}]:
        if result.get('changes') and result.get('operation'):
            candidates.append((1,result.get('at',0),result,'changes','operation:'+result['operation']))
    # Ancient unlinked/historical text first, current incoming content last.
    for key in ('roomTurnMessages','ownerInputHistory','inputEvents','conversation','incomingMessages'):
        for item in context.get(key,[]) or []:
            if isinstance(item,dict) and type(item.get('id')) is int and isinstance(item.get('text'),str):
                candidates.append((2 if item['id'] in visible else 0,item['id'],item,'text','message:'+str(item['id'])))
    for item in context.get('memories',[]) or []:
        if isinstance(item,dict) and 'id' in item and isinstance(item.get('note'),str):
            candidates.append((1,item.get('id',0),item,'note','memory:'+str(item['id'])))
    wm=context.get('workingMemory') or {}
    for key in ('historicalIntentions','personalReminders','currentlySelectedIntentions'):
        for item in wm.get(key,[]) or []:
            for field in ('description','outcomes','continuation'):
                if field in item:candidates.append((1 if key=='historicalIntentions' else 3,item.get('updated') or 0,item,field,'intention:'+item['id']))
    req=context.get('ownerRequests') or {}
    for item in req.get('other',[]) or []:
        if item.get('ids') and 'goal' in item:candidates.append((1,item.get('time') or 0,item,'goal','request:'+str(item['ids'][0])))
    for item in req.get('interpretations',[]) or []:
        if item.get('messageId') and 'meaning' in item:candidates.append((1,item.get('time') or 0,item,'meaning','request:'+str(item['messageId'])))
    stream=context.get('continuity') or {}
    for key in ('archived','thoughts'):
        for item in stream.get(key,[]) or []:
            if isinstance(item,dict) and isinstance(item.get('content'),str):
                candidates.append((1 if key=='archived' else 3,item.get('updatedAt') or 0,item,'content','continuity:'+item['id']))
    for ident,alternatives in (stream.get('alternativeInterpretations') or {}).items():
        for item in alternatives:
            if 'proposal' in item:candidates.append((1,(item.get('provenance') or {}).get('at',0),item,'proposal','continuity:'+ident))
    for event in context.get('actionFeedback',[]) or []:
        receipt=event.get('contextReceipt') or {}
        if 'record' in receipt and receipt.get('reference') and not receipt['reference'].startswith('catalog:'):
            candidates.append((1,event.get('lastAt',0),receipt,'record',receipt['reference']))
    candidates.sort(key=lambda row:(row[0],row[1]))
    removed=0;refs=[]
    for _,_,item,key,reference in candidates:
        if key not in item:continue
        removed+=len(json.dumps(item.pop(key),ensure_ascii=False,separators=(',',':')).encode())
        item['contentOmitted']=True;item['contextLookupId']=reference;refs.append(reference)
        if removed>=max(1,bytes_needed):break
    if refs:
        projection=context.setdefault('contextProjection',{'omittedReferences':[],
            'meaning':'Only detail omitted to fit the measured finite context budget. Every referenced original remains available via context_lookup; these are not losses or ignored inputs.'})
        projection['omittedReferences']=list(dict.fromkeys(projection['omittedReferences']+refs))
    if removed:return removed
    # With very large histories even the identifiers can exhaust the context.
    # Page only metadata already without detail. A range is a catalog cursor,
    # not a deletion or a declaration that the contained turns were perceived.
    pages=context.setdefault('contextProjection',{'omittedReferences':[],
        'meaning':'Actual finite context budget; omitted records remain locally recoverable.'})
    for event in context.get('actionFeedback',[]) or []:
        receipt=event.get('contextReceipt') or {}
        record=receipt.get('record')
        if receipt.get('reference','').startswith('catalog:') and isinstance(record,dict) and isinstance(record.get('items'),list):
            entries=record['items']
            while len(entries)>1 and removed<max(1,bytes_needed):
                removed+=len(json.dumps(entries.pop(),ensure_ascii=False).encode())
            if removed:
                record['nextAfter']=entries[-1]['id']
                record['remainingCount']=max(0,record.get('totalCount',0)-len(entries))
                return removed
    # Drop older individual metadata rows only when no larger detail can be
    # removed. Exact cursor and source record remain accessible by ID.
    for key in ('roomTurnMessages','ownerInputHistory','inputEvents','conversation','memories','incomingMessages'):
        rows=context.get(key)
        if not isinstance(rows,list) or len(rows)<=1:continue
        for item in list(rows):
            if len(rows)<=1 or removed>=max(1,bytes_needed):break
            if not isinstance(item,dict) or type(item.get('id')) is not int:continue
            if ('text' in item or 'note' in item) and not item.get('contentOmitted'):continue
            rows.remove(item);removed+=len(json.dumps(item,ensure_ascii=False).encode())
            kind='memory' if key=='memories' else 'message'
            summary=pages.setdefault('catalogs',{}).setdefault(kind,dict(reference='catalog:'+kind+':0',omittedCount=0))
            summary['omittedCount']+=1
            ref=kind+':'+str(item['id'])
            if ref in pages['omittedReferences']:pages['omittedReferences'].remove(ref);removed+=len(ref)
        if removed:return removed
    # Context metadata mirrors turn identities; after body paging, retain the
    # true chronological catalog, not separate copies of every old row.
    turns=context.get('roomTurns') or {}
    for key in ('threads','incomingAfterLastResidentMessage','unlinkedIncomingIds','replyReceipts'):
        rows=turns.get(key)
        if isinstance(rows,list) and len(rows)>1:
            while len(rows)>1 and removed<max(1,bytes_needed):
                removed+=len(json.dumps(rows.pop(0),ensure_ascii=False).encode())
        elif isinstance(rows,dict) and len(rows)>1:
            while len(rows)>1 and removed<max(1,bytes_needed):
                removed+=len(json.dumps(rows.pop(next(iter(rows))),ensure_ascii=False).encode())
        if removed:
            pages.setdefault('catalogs',{})['message']=dict(reference='catalog:message:0',meaning='Full actual message and reply metadata remains local.')
            return removed
    return removed
