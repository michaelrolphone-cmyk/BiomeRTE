"""Optional versioned plan state in a resident-owned intention.

This is a read/write view of existing cognitive state, not a planner, scheduler,
priority mechanism or success detector. Actual execution receipts stay distinct
from proposed milestones, assumptions and assessments.
"""
from copy import deepcopy


def schema():
    text={'type':'string'}
    strings={'type':'array','items':text}
    milestone={'type':'object','additionalProperties':False,'required':['id','outcome'],
               'properties':{
                   'id':{'type':'string','description':'Your stable local name for this milestone.'},
                   'outcome':{'type':'string','description':'Meaningful observable intermediate outcome, not a list of taps or movements.'},
                   'prerequisites':{'type':'array','items':text,'description':'Optional other milestone IDs you believe may need to precede this. Not enforced.'},
                   'assessment':{'type':'string','description':'Your provisional assessment, not an execution receipt.'}}}
    return {'type':'object','additionalProperties':False,
            'description':'Optional revisable plan for this intention; description is the larger desired outcome. Omit unchanged fields; milestones supplies your revised list. None is required to act, and nothing advances automatically.',
            'properties':{
                'phase':{'type':'string','description':'Your current understanding of the phase; not observed completion.'},
                'milestones':{'type':'array','items':milestone},
                'selectedMilestone':{'type':['string','null'],'description':'The next meaningful milestone you choose, or null to clear. This does not dispatch it.'},
                'assumptions':{'type':'array','items':text,'description':'Things you believe may be true, not measured facts.'},
                'openQuestions':{'type':'array','items':text,'description':'Unknowns you may want to investigate.'}}}


def _text(value):
    return value.strip() if isinstance(value,str) else ''


def _strings(rows):
    return list(dict.fromkeys(v.strip() for v in rows if isinstance(v,str) and v.strip()))


def revise(existing,edit,thought,now):
    """Merge authored fields only, preserving old plan in intention history."""
    if not isinstance(edit,dict):return None
    base=deepcopy(existing or {})
    fields=dict(base)
    if isinstance(edit.get('phase'),str):
        fields['phase']=edit['phase'].strip()
    if 'selectedMilestone' in edit and (edit['selectedMilestone'] is None or isinstance(edit['selectedMilestone'],str)):
        fields['selectedMilestone']=_text(edit['selectedMilestone']) or None
    for k in ('assumptions','openQuestions'):
        if isinstance(edit.get(k),list):fields[k]=_strings(edit[k])
    if isinstance(edit.get('milestones'),list):
        rows=[]
        for row in edit['milestones']:
            if not isinstance(row,dict) or not _text(row.get('id')) or not _text(row.get('outcome')):continue
            milestone={'id':row['id'].strip(),'outcome':row['outcome'].strip()}
            if isinstance(row.get('prerequisites'),list):milestone['prerequisites']=_strings(row['prerequisites'])
            if isinstance(row.get('assessment'),str):milestone['assessment']=row['assessment'].strip()
            rows.append(milestone)
        fields['milestones']=rows
    if fields==base:return None
    fields.update(version=base.get('version',0)+1,updatedAt=now,thoughtId=thought)
    return fields


def resolve(record,ident):
    if (record or {}).get('retired'):return None
    plan=(record or {}).get('plan') or {}
    rows=[m for m in plan.get('milestones') or [] if m.get('id')==ident]
    if len(rows)==1:return rows[0],plan.get('version')


def _receipt(row):
    """Source-bound outcome, not interpretation or automatic completion."""
    result={k:deepcopy(row[k]) for k in ('kind','goalId','goalRevision','ordinal','operation','at','action','target',
        'status','executed','confidence','goalOutcome','observationSource','milestoneId','planVersion','objective','changed') if k in row}
    if row.get('goalId'):result['goalHistory']='goal:'+str(row['goalId'])+':0'
    if row.get('operation'):result['operationLookup']='operation:'+str(row['operation'])
    if row.get('physicalEffect'):
        effect=row['physicalEffect']
        result['physicalEffect']={k:deepcopy(effect[k]) for k in ('status','changes','energy') if k in effect}
    for k in ('before','after'):
        value=row.get(k) or {}
        if 'package' in value:result[k]={'package':value['package']}
    for k in ('fieldResult','mediaReceipt','conversationReceipt'):
        if row.get(k):result[k]=deepcopy(row[k])
    return result


def _evidence(record,ident):
    # Only explicit dispatch linkage binds an outcome to a milestone; never
    # infer from current plan selection, shared words or arrival order.
    rows=[r for r in record.get('outcomes',[]) if r.get('milestoneId')==ident]
    if not rows:return {'status':'No linked outcome receipt; progress not established.'}
    actual=next((r for r in reversed(rows) if r.get('operation') and r.get('executed') is True),None)
    result={'status':'Historical receipts, not a determination that the milestone or larger goal is complete.',
            'latestReport':_receipt(rows[-1]),
            'distinctExecutedOperations':len({r['operation'] for r in rows if r.get('operation') and r.get('executed') is True})}
    if actual and actual is not rows[-1]:result['lastExecutedOperation']=_receipt(actual)
    return result


def view(mind,goal=None):
    """One explicitly linked/selected plan and its historical native evidence."""
    goal=goal or {}
    choices=(mind.get('workingMemory') or {}).get('intentions') or {}
    plans={ident:r for ident,r in choices.items() if r.get('plan') and not r.get('retired')}
    selected=goal.get('intentionId')
    relation='Linked to the last issued SenseNova delegation, not an assigned focus.'
    if selected not in plans:
        selected=next((r.get('intentionId') for r in reversed(mind.get('decisions') or [])
                       if r.get('intentionId') in plans),None)
        relation='Last explicitly selected plan; you may revise, use, leave or choose another.'
    common={'availablePlanCount':len(plans),
            'meaning':'Plan is your revisable intended outcome and questions. Actual receipts are separate. Select a milestone and delegate its objective when useful; a yield without effect invites reconsideration of an unmet prerequisite or another approach. No mandatory plan or advance.',
            'lastSenseNovaReference':'novaGoal and decisionEvidence.delegation'}
    if selected not in plans:
        return dict(common,status='No resident-authored plan linked/selected. Existing intentions and plan references remain in workingMemory.')
    record=plans[selected];plan=record['plan'];rows=deepcopy(plan.get('milestones') or [])
    ids=[r['id'] for r in rows]
    unresolved=set()
    for row in rows:
        for ident in row.get('prerequisites') or []:
            if ids.count(ident)!=1:unresolved.add(ident)
        row['observedEvidence']=(_evidence(record,row['id']) if ids.count(row['id'])==1 else
                                 {'status':'Ambiguous local milestone identity; no receipt attributed.'})
    if plan.get('selectedMilestone') and ids.count(plan['selectedMilestone'])!=1:unresolved.add(plan['selectedMilestone'])
    out=dict(common,status=relation,intentionId=selected,contextLookupId='intention:'+selected,
             desiredOutcome=record.get('description'),sourceMessageIds=deepcopy(record.get('sources',[])),
             version=plan.get('version'),phase=plan.get('phase'),milestones=rows,
             selectedMilestone=plan.get('selectedMilestone'),assumptions=deepcopy(plan.get('assumptions',[])),
             openQuestions=deepcopy(plan.get('openQuestions',[])))
    if unresolved:out['unresolvedMilestoneReferences']=sorted(unresolved)
    if goal.get('intentionId')==selected:
        out['lastDelegationBinding']={k:deepcopy(goal[k]) for k in
             ('id','revision','state','milestoneId','planVersion','objective') if k in goal}
    return out
