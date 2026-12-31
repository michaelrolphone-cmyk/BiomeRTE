"""Resident-owned interpretations, intentions and observed effects.

These records are advisory working memory, not a scheduler or authorization path.
Only a model interpretation can recognize a request; only world evidence records an outcome.
"""
from copy import deepcopy
import uuid

KINDS=('request','question','conversation','correction','other','uncertain')

def get(mind):
    return mind.setdefault('workingMemory',{'inputs':{},'intentions':{},'operations':{}})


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
    chosen={r[0]:r for r in unclassified+recent}
    return [dict(id=r[0],**{'from':r[1]},text=r[2],time=r[3]) for r in sorted(chosen.values(),key=lambda r:r[0])]


def source_events(observation):
    """Only attributable incoming Room turns can be sources of a request."""
    result={};authors={};ambiguous=set()
    for k in ('incomingMessages','inputEvents','ownerInputHistory','conversation','roomTurnMessages'):
        for e in observation.get(k,[]) or []:
            if not isinstance(e,dict) or type(e.get('id')) is not int or e.get('channel','room')!='room':
                continue
            mid=e['id']
            sender=e.get('from','owner' if k=='ownerInputHistory' else None)
            if sender is None and 'author' not in e:continue
            if e.get('author',sender)!=sender or authors.setdefault(mid,sender)!=sender:
                ambiguous.add(mid)
            if sender in ('owner','coach'):
                result.setdefault(mid,dict(id=mid,**{'from':sender},time=e.get('time')))
    return {mid:row for mid,row in result.items() if mid not in ambiguous}


def _requests(wm):
    """Interpretation of each source, independent of plans and results."""
    classifications=wm.get('inputs',{})
    requests={}
    for r in classifications.values():
        if r.get('kind')=='request' and r.get('from')=='owner':
            requests[r['messageId']]=dict(goal=r['meaning'],ids=[r['messageId']],
                source='resident interpretation',time=r.get('time'))
    reports=wm.get('requestReports',{})
    for r in reports.values():
        mid=r['messageId']
        classified=classifications.get(str(mid),{})
        # A fresh model interpretation can correct an earlier model report
        # without deleting it or cancelling any other source. Within one
        # thought preserve the explicit report, as before.
        if classified.get('interpretedAt',0)>r.get('reportedAt',0):
            if classified.get('kind')=='request':continue
            if classified.get('kind') in ('question','conversation','other','uncertain'):
                requests.pop(mid,None)
                continue
        if r.get('request'):
            requests[mid]=dict(goal=r['request'],ids=[mid],source='resident reported request',time=r.get('time'))
        else:
            # A non-request report is information, not an instruction to
            # cancel any other request or intention.
            requests.pop(mid,None)
    # A model may identify a clarification of an owner's request without
    # pretending the clarification itself was a new owner message. A direct
    # report already has verified owner provenance; it need not also have a
    # redundant categorical interpretation. Apply later source clarifications
    # after the original reports, not in completion order.
    for r in sorted(classifications.values(),key=lambda x:x['messageId']):
        # A coach may suggest something different. Preserve that suggestion
        # under its own author rather than rewriting the owner's words.
        if r.get('from')!='owner' or r.get('kind')!='correction' or not r.get('requestMeaning'):continue
        for mid in r.get('revisesMessageIds',[]):
            prior=classifications.get(str(mid),{})
            if mid>=r['messageId'] or not (prior.get('from')=='owner' or str(mid) in reports):continue
            requests[mid]=dict(goal=r['requestMeaning'],ids=[mid,r['messageId']],
                source='resident interpreted correction',time=r.get('time'))
    return requests


def _observed_before_assessment(goal, row, at):
    """A measured difference can inform a later assessment, never prove it."""
    if (row.get('goalId')!=goal['id'] or row.get('goalRevision')!=goal['revision']
            or not row.get('operation') or row.get('executed') is not True
            or row.get('at') is None or row['at']>at):
        return False
    if row.get('action')=='phone':
        device=row.get('deviceEvidence') or {}
        return (row.get('status') in ('input-accepted','operation-complete')
                and row.get('confidence') in (None,'input accepted')
                and device.get('status')=='post-input change observed' and bool(device.get('changed'))
                and device.get('observedAt') is not None and device['observedAt']<=at)
    return row.get('status')=='operation-complete' and row.get('effect')=='changed' and bool(row.get('changes'))


def request_view(mind,observation):
    wm=mind.get('workingMemory',{})
    classifications=wm.get('inputs',{})
    reports=wm.get('requestReports',{})
    requests=_requests(wm)
    linked={}
    for ident,record in wm.get('intentions',{}).items():
        for mid in record.get('sources',[]):
            linked.setdefault(mid,{})[ident]=bool(record.get('retired'))
    for mid,item in requests.items():
        plan_ids={i:v for source in item['ids'] for i,v in linked.get(source,{}).items()}
        if plan_ids:
            item['intentionIds']=list(plan_ids)
        note=wm.get('requestNotes',{}).get(str(mid))
        # Notes describe an interpretation as of a particular clarification.
        # Keep a new clarification distinct from the prior disposition.
        if note and note['ids']==item['ids'] and note['goal']==item['goal']:
            item['perspective']=dict(source='resident assessment',**{
                k:note[k] for k in ('state','note','at','thoughtId') if k in note})
        # An approach tied only to the original wording says nothing about
        # the disposition of a subsequent clarification.
        elif linked.get(item['ids'][-1]) and all(plan_ids.values()):
            item['planStatus']='linked intentions retired, outcome unspecified'
    ordered=sorted(requests.values(),key=lambda r:r['ids'][-1],reverse=True)
    latest=ordered[0] if ordered else None
    # An interruption, resolution or abandoned approach never selects another
    # request on her behalf. Keep the original source available for reflection.
    current=latest
    assessment=(latest or {}).get('perspective') or {}
    if assessment.get('state') in ('resolved','set_aside'):
        current=None
        # A personal assessment can arrive alongside a delegation, or after
        # an advisory yield. Keep the linked request in sight when the
        # assessment preceded every observed effect in this revision.
        # Explicit set-aside, other requests and later corrections are
        # independent. This projection never starts or resumes any work.
        goal=mind.get('novaGoal') or {}
        if (assessment['state']=='resolved' and goal.get('state') in ('active','yielded','paused','ended')
                and goal.get('id') and goal.get('revision') is not None
                and latest['ids'][-1] in (goal.get('sourceMessageIds') or [])):
            if not any(_observed_before_assessment(goal,row,assessment.get('at',0)) for row in goal.get('recent',[])):
                current=latest
                current['resolutionEvidence']='No observed effect by the time of this assessment in recent records of the linked revision. Resolution is unverified.'
    return dict(current=current,other=ordered[1:],lastSetAside=latest if latest and not current else None,
                uninterpretedIds=[i for i in source_events(observation) if str(i) not in classifications],
                unreportedRequestIds=[i for i,e in source_events(observation).items()
                                      if e['from']=='owner' and str(i) not in reports and str(i) not in classifications],
                interpretations=[r for r in sorted(classifications.values(),key=lambda r:r['messageId'],reverse=True)],
                interpretationKinds={'request':'asks for an activity or change to the world','question':'asks for information or a conversational answer','conversation':'social exchange or remark','correction':'changes or clarifies an earlier meaning','other':'another event','uncertain':'not enough evidence'},
                meaning='Current is your latest understood open request. Requests and personal notes describe your understanding. You choose your focus.')


def _annotate_requests(wm,notes,snapshot,sources,thought,now):
    """Merge optional, per-source self-assessments without inventing receipts."""
    if not isinstance(notes,list) or not notes:return
    requests=_requests(wm)
    previous=_requests(snapshot or {})
    saved=wm.setdefault('requestNotes',{})
    for note in notes:
        if not isinstance(note,dict):continue
        mid=note.get('messageId')
        if type(mid) is not int or mid not in requests:continue
        if mid not in sources and mid not in previous:continue
        state=note.get('state')
        if state not in ('open','set_aside','resolved'):continue
        key=str(mid)
        if snapshot is not None and saved.get(key)!=snapshot.get('requestNotes',{}).get(key):continue
        current=requests[mid]
        # A slow thought cannot settle a request its author has since changed.
        if previous.get(mid)!=current and not set(current['ids']).issubset(sources):continue
        if snapshot is not None and previous.get(mid)!=current:
            changes=[wm.get(field,{}).get(str(i),{}) for i in current['ids']
                     for field in ('inputs','requestReports')
                     if wm.get(field,{}).get(str(i))!=snapshot.get(field,{}).get(str(i))]
            if any(r.get('thoughtId')!=thought for r in changes):continue
        entry=dict(ids=current['ids'],goal=current['goal'],state=state,at=now,thoughtId=thought)
        if isinstance(note.get('note'),str):entry['note']=note['note'].strip()
        if key in saved:wm.setdefault('requestHistory',[]).append(saved[key])
        saved[key]=entry

def view(mind,lane=None):
    # The lane is a compute resource, not a cognitive identity. All thoughts
    # see the same shared intentions, without inheriting an intention.
    intentions=mind.get('workingMemory',{}).get('intentions',{})
    shared=[dict(id=i,description=r['description'],sources=r.get('sources',[]),
                 outcomes=deepcopy(r.get('outcomes',[])),outcomeCount=r.get('outcomeCount',0),
                 retired=r.get('retired'),updated=r.get('updated',r.get('created')))
            for i,r in intentions.items()]
    return dict(sharedIntentions=shared,
                meaning='These are your previous and ongoing intentions, shared among all thoughts. You may continue, revise, abandon, or create any intention, or simply act. Omitted intention metadata selects none; no previous intention determines this thought.')

def _interpretation(row):
    return row.get('kind')=='critical assessment' or row.get('confidence')=='resident interpretation'


def _recent_outcomes(record):
    """Show recent evidence by event kind and action, identically across lanes.

    A delayed observation may arrive after other work. Keep it with the
    dispatch result for that operation, even when the rows are nonadjacent.
    A speech or notebook receipt cannot displace a device result.
    """
    from resident_action_evidence import historical_event
    rows=[historical_event(row) if row.get('kind')=='action attempt' else row
          for row in record.get('outcomes',[]) if not _interpretation(row)]
    latest={(row.get('kind'),row.get('action')):i for i,row in enumerate(rows)}
    indices=set(latest.values())
    operations={rows[i]['operation'] for i in indices if rows[i].get('operation')}
    selected=deepcopy([row for i,row in enumerate(rows) if i in indices or row.get('operation') in operations])
    for row in selected:
        if row.get('observationSource')=='model selection report':
            # Keep the original words in the journal, outside measured outcomes.
            row.pop('observation',None)
    return selected


def inference_view(mind,depth):
    # Recent actual selections, not stored intentions or a lane, establish
    # current attention. History is retained intact and remains accessible.
    recent={d.get('intentionId') for d in mind.get('decisions',[]) if d.get('intentionId')}
    intentions=mind.get('workingMemory',{}).get('intentions',{})
    active=[];history=[];reminders=[]
    for ident,r in intentions.items():
        base=dict(id=ident,sources=list(r.get('sources',[])),created=r.get('created'),
                  updated=r.get('updated',r.get('created')),outcomeCount=r.get('outcomeCount',0),retired=r.get('retired'))
        base['description']=r['description']
        if r.get('plan'):
            base['planReference']='intention:'+ident
            base['planVersion']=r['plan'].get('version')
        base['outcomes']=_recent_outcomes(r)
        if len(r.get('outcomes',[]))>len(base['outcomes']):
            base['contextLookupId']='intention:'+ident
        if (ident in recent or r.get('continuation')) and not r.get('retired'):
            if r.get('continuation'):base['continuation']=r['continuation']
            section=active if ident in recent else reminders
            # Some old unselected records contain only the literal boolean
            # text "true" as a continuation, with no source, plan or outcome.
            # Keep the intention itself accessible; repeatedly injecting its
            # unverified premises is not evidence or a substantive reminder.
            if (section is reminders and not base['sources'] and not r.get('plan')
                    and not r.get('outcomes') and r.get('continuation') in (True,'true')):
                base.pop('description',None)
                base.pop('continuation',None)
                base['contextLookupId']='intention:'+ident
                base['provenance']='Unselected personal intention with no linked source or outcome; full authored wording available by explicit recall.'
            section.append(base)
        else:
            history.append(base)
    return dict(currentlySelectedIntentions=active,historicalIntentions=history,personalReminders=reminders,
                meaning='Descriptions and reminders are your own intentions. Outcomes show historical reports. Counts include receipt updates and failures. Earlier reports remain in intention history.')


def schema_fields():
    import resident_continuity, resident_plan
    source={'type':'integer','minimum':1}
    item={'type':'object','properties':{'messageId':source,'kind':{'type':'string','enum':list(KINDS)},
           'meaning':{'type':'string'},'revisesMessageIds':{'type':'array','items':source},'requestMeaning':{'type':'string'}},'required':['messageId','kind','meaning'],'additionalProperties':False}
    intention={'type':'object','properties':{'id':{'type':'string'},'description':{'type':'string'},
           'continuation':{'type':'string','description':'Optional reminder to yourself across interruptions. Empty clears the reminder.'},
           'new':{'type':'boolean'},'reactivate':{'type':'boolean'},'sourceMessageIds':{'type':'array','items':source},
           'relatedIntentions':{'type':'array','items':{'type':'string'}},'plan':resident_plan.schema()},
           'additionalProperties':False}
    return dict(**resident_continuity.schema_fields(),inputInterpretations={'type':'array','items':item,
                  'description':'Optionally interpret actual visible messages. A greeting or remark is conversation; a question seeks an answer; a request asks for an activity or change. For a correction, optionally name the source message and corrected meaning. These are observations, not assignments or action requirements.'},
                requestNotes={'type':'array','description':'Your view of a request by original owner message ID. No action or proof implied.',
                    'items':{'type':'object','additionalProperties':False,'required':['messageId','state'],
                        'properties':{'messageId':source,'state':{'type':'string','enum':['open','set_aside','resolved']},'note':{'type':'string'}}}},
                continuityNote={'type':'string','description':'Optional shared note to yourself about interests, uncertainty or context worth carrying forward. Empty clears it.'},
                expectedEffect={'type':'string','description':'Optional prediction for this attempt, distinct from what actually happens.'},
                intention=intention,retireIntentions={'type':'array','items':{'type':'string'}})


def apply(mind,decision,observation,lane,thought,now):
    """Merge model-owned observations/intentions; never gate a real action."""
    wm=get(mind);sources=source_events(observation);inputs=wm['inputs']
    import resident_continuity
    resident_continuity.apply(mind,decision.pop('continuityUpdates',None),observation,thought,lane,now,sources)
    # Old persisted slot bindings are obsolete, not a reason to erase history.
    wm.pop('lanes',None)
    snapshot=(observation.get('residentMind') or {}).get('workingMemory',{}) if 'residentMind' in observation else None
    snapshot_inputs=snapshot.get('inputs',{}) if isinstance(snapshot,dict) else None
    snapshot_intents=snapshot.get('intentions',{}) if isinstance(snapshot,dict) else None
    reports=wm.setdefault('requestReports',{})
    seen_reports=snapshot.get('requestReports',{}) if isinstance(snapshot,dict) else None
    reports_before=deepcopy(reports)
    claim=decision.pop('currentRequest',None)
    if isinstance(claim,dict):
        mid=claim.get('messageId');request=claim.get('request')
        if type(mid) is int and mid in sources and sources[mid]['from']=='owner' and (request is None or isinstance(request,str)):
            record=dict(messageId=mid,request=request.strip() or None if isinstance(request,str) else None,
                        time=sources[mid].get('time'),thoughtId=thought,reportedAt=now)
            previous=reports.get(str(mid))
            if (seen_reports is not None and previous is not None and previous!=seen_reports.get(str(mid))) or (snapshot_inputs is not None and inputs.get(str(mid)) is not None and inputs.get(str(mid))!=snapshot_inputs.get(str(mid))):
                wm.setdefault('requestHistory',[]).append(record)
            else:
                if previous is not None:wm.setdefault('requestHistory',[]).append(previous)
                reports[str(mid)]=record
    items=decision.pop('inputInterpretations',None)
    if isinstance(items,list):
        for item in items:
            if not isinstance(item,dict) or type(item.get('messageId')) is not int:continue
            mid=item['messageId'];kind=item.get('kind');meaning=item.get('meaning')
            if mid not in sources or kind not in KINDS or not isinstance(meaning,str) or not meaning.strip():continue
            record=dict(messageId=mid,kind=kind,meaning=meaning.strip(),**{'from':sources[mid]['from']},
                        time=sources[mid].get('time'),thoughtId=thought,interpretedAt=now)
            revises=item.get('revisesMessageIds')
            if isinstance(revises,list):
                record['revisesMessageIds']=list(dict.fromkeys(i for i in revises if type(i) is int and i!=mid and (i in sources or str(i) in inputs)))
            if isinstance(item.get('requestMeaning'),str) and item['requestMeaning'].strip():
                record['requestMeaning']=item['requestMeaning'].strip()
            previous=inputs.get(str(mid))
            # Keep alternate experience, but an older snapshot cannot overwrite
            # a newer interpretation it never observed. This affects metadata
            # only; the model still acts and receives real feedback.
            if (snapshot_inputs is not None and previous!=snapshot_inputs.get(str(mid)) and previous is not None) or (seen_reports is not None and reports_before.get(str(mid)) is not None and reports_before.get(str(mid))!=seen_reports.get(str(mid))):
                wm.setdefault('interpretationHistory',[]).append(record)
                continue
            if previous is not None:wm.setdefault('interpretationHistory',[]).append(previous)
            inputs[str(mid)]=record
    _annotate_requests(wm,decision.pop('requestNotes',None),snapshot,sources,thought,now)
    note=decision.pop('continuityNote',None)
    if isinstance(note,str):
        merge_shared(mind,{'continuityNote':note.strip()},observation,thought,now)
    intentions=wm['intentions'];choice=decision.pop('intention',None);current=None
    if isinstance(choice,dict):
        proposed=choice.get('id');desc=choice.get('description')
        if isinstance(proposed,str) and proposed in intentions and not choice.get('new'):
            record=intentions[proposed]
            if not record.get('retired') or choice.get('reactivate') is True:
                current=proposed
        elif isinstance(desc,str) and desc.strip():
            current=uuid.uuid4().hex
            intentions[current]=dict(id=current,description=desc.strip(),created=now,outcomes=[])
        if current:
            record=intentions[current]
            old=snapshot_intents.get(current) if snapshot_intents is not None else None
            # Action/outcome bookkeeping is independent of intellectual
            # revision: only reconcile another thought's changed description/
            # links, not its physical outcome timestamps.
            fields=('description','sources','related','retired','continuation','plan')
            conflict=(old is not None and any(record.get(k)!=old.get(k) for k in fields))
            if not conflict:
                if choice.get('reactivate') is True:record.pop('retired',None)
                if isinstance(desc,str) and desc.strip():record['description']=desc.strip()
                if isinstance(choice.get('continuation'),str):record['continuation']=choice['continuation'].strip()
                import resident_plan
                changed_plan=resident_plan.revise(record.get('plan'),choice.get('plan'),thought,now)
                if changed_plan is not None:
                    if record.get('plan'):
                        wm.setdefault('intentionHistory',[]).append(dict(id=current,plan=deepcopy(record['plan']),
                                                                        replacedBy=thought,at=now))
                    record['plan']=changed_plan
                links=choice.get('sourceMessageIds')
                if isinstance(links,list):
                    record['sources']=list(dict.fromkeys(i for i in links if type(i) is int and (i in sources or str(i) in inputs)))
                related=choice.get('relatedIntentions')
                if isinstance(related,list):
                    record['related']=list(dict.fromkeys(i for i in related if isinstance(i,str) and i in intentions and i!=current))
                record['updated']=now
            else:wm.setdefault('intentionHistory',[]).append(dict(id=current,choice=deepcopy(choice),thoughtId=thought,at=now))
    retired=decision.pop('retireIntentions',None)
    if isinstance(retired,list):
        for ident in retired:
            if not isinstance(ident,str) or ident not in intentions:continue
            record=intentions[ident];old=snapshot_intents.get(ident) if snapshot_intents is not None else None
            if old is not None and any(record.get(k)!=old.get(k) for k in ('description','sources','related','retired','continuation','plan')):
                wm.setdefault('intentionHistory',[]).append(dict(id=ident,retire=True,thoughtId=thought,at=now))
                continue
            record['retired']=now
    return current if current and not intentions[current].get('retired') else None


def link_operation(mind,intention,operation,thought,action,*,origin=None):
    if operation:
        # Late/replayed dispatch announcements cannot transfer prior receipts.
        facts={k:deepcopy(origin[k]) for k in ('goalId','goalRevision','milestoneId','planVersion','objective')
               if origin and k in origin}
        get(mind)['operations'].setdefault(operation,dict(intentionId=intention,thoughtId=thought,action=action,**facts))


def outcome_evidence(event):
    """Preserve receipt scope without copying drafts, screen labels or whole scenes.

    A world event supplies these fields. Never fill them from the linked
    intention, the current delegation, a prediction or a later observation.
    """
    from resident_experience import physical_effect
    data={k:event[k] for k in ('operation','thoughtId','action','target','kind','observation','confidence',
          'at','source','observationSource','goalId','goalRevision','status','executed','goalOutcome',
          'receiptAt','observedAt','changed','displaySize','touchPixels','eventId','milestoneId','planVersion','objective','intentionId','ordinal') if k in event}
    if _interpretation(event):
        # Its original words remain in the journal and assessment memory.
        data.pop('observation',None)
        return deepcopy(data)
    for name,fields in (
        ('conversationReceipt',('id','action','transport','author','channel','ok','messageId','replyToMessageIds','attachment')),
        ('fieldResult',('operation','package','editorId','windowId','mode','frameSequence','status')),
        ('mediaReceipt',('sourceCaptureId','finalCaptureId','capturedAt','receiptStatus','processingStage','syncedToPhone')),
    ):
        receipt=event.get(name)
        if isinstance(receipt,dict):
            data[name]={k:receipt[k] for k in fields if k in receipt}
    if event.get('kind') in ('device observation','foreground transition'):
        from resident_action_evidence import visible_summary
        for side in ('before','after'):
            if side in event:
                data[side]=visible_summary(event[side])
        if event.get('visualComparison'):
            data['visualComparison']=deepcopy(event['visualComparison'])
    # historical_event has already computed endpoint changes on the action
    # feedback path. Original world events still have their full endpoints.
    effect=event.get('physicalEffect') or physical_effect(event)
    if effect:
        data['physicalEffect']=effect
    return deepcopy(data)


def record_outcome(mind,event,intention=None):
    if _interpretation(event):return
    wm=get(mind);link=wm['operations'].get(event.get('operation'),{})
    # An ambiguous association remains in the world journal. Do not attach
    # another plan's result or thought to an intention merely by arrival order.
    claims={i for i in (intention,event.get('intentionId'),link.get('intentionId')) if i}
    if len(claims)>1:return
    if link.get('thoughtId') and not event.get('thoughtId'):event['thoughtId']=link['thoughtId']
    ident=intention or event.get('intentionId') or link.get('intentionId')
    if not ident and event.get('operation'):
        for key,r in wm['intentions'].items():
            old=next((x for x in reversed(r.get('outcomes',[])) if x.get('operation')==event['operation']),None)
            if old:ident=key;link={'thoughtId':old.get('thoughtId')};break
    if not ident or ident not in wm['intentions']:return
    record=wm['intentions'][ident]
    event['intentionId']=ident
    outcomes=record.setdefault('outcomes',[])
    if event.get('eventId'):
        if any(x.get('eventId')==event['eventId'] for x in outcomes):return
    data=outcome_evidence(event)
    # Asynchronous outcomes may omit goal/milestone metadata. Join only the
    # immutable operation origin; conflicting identities remain in the raw journal.
    keys=('goalId','goalRevision','milestoneId','planVersion')
    conflict=any(k in link and k in event and link[k]!=event[k] for k in keys)
    if conflict:
        data.pop('milestoneId',None);data.pop('planVersion',None)
    else:
        for k in (*keys,'objective'):
            if k in link:data.setdefault(k,deepcopy(link[k]))
    if link.get('thoughtId') and 'thoughtId' not in data:data['thoughtId']=link['thoughtId']
    # An older observation of the same kind need not be the final effect.
    # Suppress only a replay of this exact typed receipt.
    if data.get('operation') and not data.get('eventId'):
        from resident_experience import encode
        key=encode(data)
        if any(x.get('operation')==data['operation'] and x.get('kind')==data.get('kind')
               and encode(x)==key for x in reversed(outcomes)):
            return
    outcomes.append(data)
    # Working memory holds recent actual evidence, not a duplicate of the
    # journal/model logs. Earlier thought/operation evidence remains in those.
    record['outcomeCount']=record.get('outcomeCount',0)+1
    record['updated']=event.get('at',record.get('updated'))
    # Keep the actual operation link for later asynchronous observations,
    # including media readiness; result receipt and final effect differ.


def merge_shared(mind, updates, observation, thought, now):
    """Reconcile each observed field separately; late ideas stay in history.

    A completion can never overwrite a value changed after its observation.
    This only merges model-owned metadata; actions, notes and feedback proceed.
    """
    snapshot=observation.get('residentMind') or {}
    observed=snapshot.get('sharedStateVersions',{})
    versions=mind.setdefault('sharedStateVersions',{})
    for key,value in updates.items():
        current=mind.get(key)
        if current==value:continue
        conflict=(versions.get(key,0)!=observed.get(key,0) or current!=snapshot.get(key))
        if conflict:
            record=dict(field=key,value=deepcopy(value),thoughtId=thought,at=now,
                        observedVersion=observed.get(key,0),currentVersion=versions.get(key,0))
            mind.setdefault('sharedStateHistory',[]).append(record)
            continue
        if key in mind:
            mind.setdefault('sharedStateHistory',[]).append(dict(field=key,value=deepcopy(current),
                replacedBy=thought,at=now,version=versions.get(key,0)))
        mind[key]=deepcopy(value)
        versions[key]=versions.get(key,0)+1


def share_critical_assessment(mind,observation,thought,now,reflection):
    # The author's own assessment is advisory historical context. Preserve
    # the observation it was based on, not a task override or approval.
    record=dict(thoughtId=thought,at=now,observedLocalTime=observation.get('localTime'),
                assessment=reflection,source='resident critical thought',
                evidenceIds=[r['id'] for r in (observation.get('criticalEvidence') or {}).get('events',[])])
    merge_shared(mind,{'criticalAssessment':record},observation,thought,now)
    return record

def experience_review(mind):
    """Group actual recent evidence by operation, not by claimed intention."""
    from resident_action_evidence import historical_event
    groups={}
    for index,event in enumerate(mind.get('observations',[])):
        if _interpretation(event):continue
        if event.get('kind')=='action attempt':
            event=historical_event(event)
        facts=outcome_evidence(event)
        facts.update({k:deepcopy(event[k]) for k in ('before','after','parameters','screenChanges') if k in event})
        if event.get('operation'):group=('operation',event['operation'])
        elif event.get('thoughtId'):group=('thought',event['thoughtId'])
        else:group=('event','event-'+str(index))
        # A late receipt makes its operation recent again.
        rows=groups.pop(group,[])
        rows.append(facts)
        groups[group]=rows
    # Bounded prompt view only; the underlying experience records are unchanged.
    return [dict(reference=k,referenceKind=kind,evidence=v) for (kind,k),v in list(groups.items())[-8:]]

def physical_facts(state):
    """Small factual state sample, never a list of action prerequisites."""
    return {k:deepcopy(state[k]) for k in ('posture','phoneHeld','lamp','closetOpen','jointOffsets','nativeBodyPose','nativeBodyPosture') if k in state}
