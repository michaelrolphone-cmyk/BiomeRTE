"""Resident-owned interpretations, intentions and observed effects.

These records are advisory working memory, not a scheduler or authorization path.
Only a model interpretation can recognize a request; only world evidence records an outcome.
"""
from copy import deepcopy
import uuid

KINDS=('request','question','conversation','correction','other','uncertain')

def get(mind):
    return mind.setdefault('workingMemory',{'inputs':{},'intentions':{},'lanes':{},'operations':{}})


def events(db,mind,incoming=()):
    """Keep unclassified acknowledged events visible without relabeling them."""
    wm=mind.get('workingMemory',{})
    seen=wm.get('inputs',{})
    excluded={x.get('id') for x in incoming}
    rows=db.execute("SELECT id,sender,body,stamp FROM messages WHERE sender IN ('owner','coach') ORDER BY id").fetchall()
    # The journal remains the source of all events. Include oldest unresolved
    # and newest recent context, without duplicating currently incoming text.
    unclassified=[r for r in rows if str(r[0]) not in seen and r[0] not in excluded]
    recent=[r for r in rows[-8:] if r[0] not in excluded]
    chosen={r[0]:r for r in unclassified[:8]+recent}
    return [dict(id=r[0],**{'from':r[1]},text=r[2],time=r[3]) for r in sorted(chosen.values(),key=lambda r:r[0])]


def source_events(observation):
    result={}
    for k in ('incomingMessages','inputEvents','ownerInputHistory'):
        for e in observation.get(k,[]) or []:
            if isinstance(e,dict) and type(e.get('id')) is int:
                sender=e.get('from','owner' if k=='ownerInputHistory' else None)
                if sender in ('owner','coach'):
                    result.setdefault(e['id'],dict(id=e['id'],**{'from':sender},time=e.get('time')))
    return result


def request_view(mind,observation):
    wm=mind.get('workingMemory',{})
    classifications=wm.get('inputs',{})
    requests=[dict(goal=r['meaning'],ids=[r['messageId']],source='resident interpretation',time=r.get('time'))
              for r in classifications.values() if r.get('kind')=='request' and r.get('from')=='owner']
    requests.sort(key=lambda r:r['ids'][0],reverse=True)
    return dict(current=requests[0] if requests else None,other=requests[1:8],
                uninterpretedIds=[i for i in source_events(observation) if str(i) not in classifications],
                interpretations=[r for r in sorted(classifications.values(),key=lambda r:r['messageId'],reverse=True)[:8]],
                interpretationKinds={'request':'asks for an activity or change to the world','question':'asks for information or a conversational answer','conversation':'social exchange or remark','correction':'changes or clarifies an earlier meaning','other':'another event','uncertain':'not enough evidence'},
                meaning='Current is the latest message you recognized as a request, not a prescribed assignment. Record understanding of source event IDs in inputInterpretations; an empty list means no new interpretation.')


def view(mind,lane):
    wm=mind.get('workingMemory',{});intentions=wm.get('intentions',{})
    own=wm.get('lanes',{}).get(str(lane))
    if own and intentions.get(own,{}).get('retired'):own=None
    active=[dict(id=i,description=r['description'],sources=r.get('sources',[]))
            for i,r in intentions.items() if not r.get('retired')]
    return dict(ownIntention=deepcopy(intentions.get(own)) if own else None,
                activeIntentions=active,
                meaning='An intention is the purpose motivating this thought, not just the action name. Select an existing id, describe a new or revised intention, or retire ones you decide to leave. An empty intention object leaves your own intention unchanged. Outcomes report actual effects; no intention is an execution gate.')


def schema_fields():
    source={'type':'integer','minimum':1}
    item={'type':'object','properties':{'messageId':source,'kind':{'type':'string','enum':list(KINDS)},
           'meaning':{'type':'string'}},'required':['messageId','kind','meaning'],'additionalProperties':False}
    intention={'type':'object','properties':{'id':{'type':'string'},'description':{'type':'string'},
           'new':{'type':'boolean'},'sourceMessageIds':{'type':'array','items':source},
           'relatedIntentions':{'type':'array','items':{'type':'string'}}},
           'additionalProperties':False}
    return dict(inputInterpretations={'type':'array','items':item,
                  'description':'Optional interpretations of visible input event IDs, not action instructions.'},
                intention=intention,retireIntentions={'type':'array','items':{'type':'string'}})


def apply(mind,decision,observation,lane,thought,now):
    """Apply only explicit model-owned cognitive metadata, never gate action."""
    wm=get(mind);sources=source_events(observation);inputs=wm['inputs']
    items=decision.pop('inputInterpretations',None)
    if isinstance(items,list):
        for item in items:
            if not isinstance(item,dict) or type(item.get('messageId')) is not int:continue
            mid=item['messageId'];kind=item.get('kind');meaning=item.get('meaning')
            if mid not in sources or kind not in KINDS or not isinstance(meaning,str) or not meaning.strip():continue
            inputs[str(mid)]=dict(messageId=mid,kind=kind,meaning=meaning.strip(),**{'from':sources[mid]['from']},
                                  time=sources[mid].get('time'),thoughtId=thought,interpretedAt=now)
    intentions=wm['intentions'];lanes=wm['lanes'];key=str(lane)
    existing=lanes.get(key);choice=decision.pop('intention',None)
    current=existing if existing in intentions and not intentions[existing].get('retired') else None
    if isinstance(choice,dict):
        proposed=choice.get('id');desc=choice.get('description')
        if isinstance(proposed,str) and proposed in intentions and not intentions[proposed].get('retired') and not choice.get('new'):
            current=proposed
        elif choice.get('new') is True or not current:
            if isinstance(desc,str) and desc.strip():
                current=uuid.uuid4().hex;intentions[current]=dict(id=current,description=desc.strip(),created=now,outcomes=[])
        if current and isinstance(desc,str) and desc.strip():
            intentions[current]['description']=desc.strip()
        if current:
            record=intentions[current]
            links=choice.get('sourceMessageIds')
            if isinstance(links,list):
                record['sources']=list(dict.fromkeys(i for i in links if type(i) is int and (i in sources or str(i) in inputs)))
            related=choice.get('relatedIntentions')
            if isinstance(related,list):
                record['related']=list(dict.fromkeys(i for i in related if isinstance(i,str) and i in intentions and i!=current))
            record['updated']=now
    retired=decision.pop('retireIntentions',None)
    if isinstance(retired,list):
        for ident in retired:
            if isinstance(ident,str) and ident in intentions:intentions[ident]['retired']=now
    if current and not intentions[current].get('retired'):lanes[key]=current
    else:lanes.pop(key,None);current=None
    return current


def link_operation(mind,intention,operation,thought,action):
    if intention and intention in get(mind)['intentions'] and operation:
        get(mind)['operations'][operation]=dict(intentionId=intention,thoughtId=thought,action=action)


def record_outcome(mind,event,intention=None):
    wm=get(mind);link=wm['operations'].get(event.get('operation'),{})
    ident=intention or event.get('intentionId') or link.get('intentionId')
    if not ident and event.get('operation'):
        for key,r in wm['intentions'].items():
            old=next((x for x in reversed(r.get('outcomes',[])) if x.get('operation')==event['operation']),None)
            if old:ident=key;link={'thoughtId':old.get('thoughtId')};break
    if not ident or ident not in wm['intentions']:return
    record=wm['intentions'][ident]
    event['intentionId']=ident
    data={k:event[k] for k in ('operation','thoughtId','action','kind','observation','confidence','at') if k in event}
    if link.get('thoughtId') and 'thoughtId' not in data:data['thoughtId']=link['thoughtId']
    outcomes=record.setdefault('outcomes',[])
    if any(x.get('operation') and x.get('operation')==data.get('operation') and x.get('kind')==data.get('kind') for x in outcomes):return
    outcomes.append(data)
    # Working memory holds recent actual evidence, not a duplicate of the
    # journal/model logs. Earlier thought/operation evidence remains in those.
    del outcomes[:-8]
    record['outcomeCount']=record.get('outcomeCount',0)+1
    record['updated']=event.get('at',record.get('updated'))
    if event.get('kind')=='action result' and event.get('operation'):
        wm['operations'].pop(event['operation'],None)
