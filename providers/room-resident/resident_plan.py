"""Optional versioned plan state in a resident-owned intention.

This is a read/write view of existing cognitive state, not a planner, scheduler,
priority mechanism or success detector. Actual execution receipts stay distinct
from proposed milestones, assumptions and assessments.
"""
from collections import deque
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


def _unique(plan):
    """Only unambiguous local names can carry evidence across plan edits."""
    items={}
    for item in plan.get('milestones') or []:
        ident=item['id']
        items[ident]=None if ident in items else item
    return {key:row for key,row in items.items() if row is not None}


def _lineage(memory,ident,plan):
    """Earliest continuous version of each present objective in this intention.

    Selection, assessment and phase edits preserve history. Replacing, removing
    or duplicating an ID breaks continuity, even if it is later restored.
    """
    version=plan.get('version')
    if type(version) is not int:return {}
    current=_unique(plan)
    first={key:version for key in current}
    tracking=set(first)
    for change in reversed(memory.get('intentionHistory',[])):
        if not tracking or version<=1:break
        if change.get('id')!=ident or not change.get('plan'):continue
        previous=change['plan']
        if previous.get('version')!=version-1:break
        version-=1
        prior=_unique(previous)
        tracking={key for key in tracking if key in prior and prior[key]['outcome']==current[key]['outcome']}
        for key in tracking:first[key]=version
    return first


def superseded(memory,ident,milestone,observation,ticket):
    """A late proposal must resolve the item its author actually saw."""
    record=memory.get('intentions',{}).get(ident) or {}
    plan=record.get('plan') or {}
    if plan.get('thoughtId')==ticket:return False  # authored and selected together
    observed=(observation.get('residentMind') or {}).get('workingMemory',{}).get('intentions',{}).get(ident)
    if observed is None:return False  # no plan snapshot in older callers
    version=(observed.get('plan') or {}).get('version')
    if version==plan.get('version'):return False
    first=_lineage(memory,ident,plan).get(milestone)
    return first is None or type(version) is not int or not first<=version<=plan['version']


def _receipt(row):
    """Source-bound outcome, not interpretation or automatic completion."""
    result={k:deepcopy(row[k]) for k in ('kind','goalId','goalRevision','ordinal','operation','at','action','target',
        'status','executed','confidence','goalOutcome','observationSource','milestoneId','planVersion','objective',
        'receiptAt','observedAt','changed') if k in row}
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


def _evidence(rows):
    if not rows:return {'status':'No linked outcome receipt; progress not established.'}
    actual=next((r for r in reversed(rows) if r.get('operation') and r.get('executed') is True),None)
    result={'status':'Historical receipts, not a determination that the milestone or larger goal is complete.',
            'latestReport':_receipt(rows[-1]),
            'distinctExecutedOperations':len({r['operation'] for r in rows if r.get('operation') and r.get('executed') is True})}
    if actual and actual is not rows[-1]:result['lastExecutedOperation']=_receipt(actual)
    # A later no-input selection or a late observation of an earlier operation
    # must not displace the post-state paired with the last executed operation.
    if actual and actual.get('action')=='phone':
        post=next((r for r in reversed(rows) if r.get('operation')==actual['operation']
                   and r.get('kind')=='device observation' and r.get('after')),None)
        if post and post is not rows[-1]:result['postInputObservation']=_receipt(post)
    return result


def _prerequisites(items,focus):
    """Summarize the author's dependency graph, without scheduling any action."""
    if focus not in items or not items[focus].get('prerequisites'):return None
    pending=deque(items[focus]['prerequisites'])
    evidence={}
    while pending:
        key=pending.popleft()
        if key in evidence:continue
        if key==focus or key not in items:
            evidence[key]='self dependency' if key==focus else 'unresolved milestone'
            continue
        row=items[key]
        pending.extend(row.get('prerequisites',[]))
        facts=row['observedEvidence']
        last=facts.get('latestReport') or {}
        if not last:evidence[key]='no linked report'
        elif facts.get('distinctExecutedOperations'):
            executed=facts.get('lastExecutedOperation',last)
            post=facts.get('postInputObservation',last)
            if (post.get('kind')=='device observation' and post.get('after')
                    and post.get('operation')==executed.get('operation') and executed.get('action')=='phone'):
                evidence[key]='operation with post-input observation'
            else:evidence[key]='execution recorded'
        elif last.get('operation'):evidence[key]='execution unconfirmed'
        else:evidence[key]='selection only'
    return dict(forMilestone=focus,evidenceById=evidence,
                meaning='Proposed prerequisites. Check the linked historical effects against current observations. If a condition is missing, you can delegate that outcome or revise your approach.')


def view(mind,goal=None):
    """One explicitly linked/selected plan and its historical native evidence."""
    goal=goal or {}
    memory=mind.get('workingMemory') or {}
    choices=memory.get('intentions') or {}
    plans={ident:r for ident,r in choices.items() if r.get('plan') and not r.get('retired')}
    selected=goal.get('intentionId')
    relation='Linked to the last issued SenseNova delegation, not an assigned focus.'
    if selected not in plans:
        selected=next((r.get('intentionId') for r in reversed(mind.get('decisions') or [])
                       if r.get('intentionId') in plans),None)
        relation='Last explicitly selected plan; you may revise, use, leave or choose another.'
    common={'availablePlanCount':len(plans),
            'meaning':'Phase and assumptions are your interpretations. Milestones are intentions. Prior assessments are available via contextLookupId. Historical reports and execution alone do not prove accomplishment. A delegation with milestoneId uses its outcome unless you supply an objective. Selecting alone does not dispatch.',
            'lastSenseNovaReference':'novaGoal and decisionEvidence.delegation'}
    if selected not in plans:
        return dict(common,status='No resident-authored plan linked/selected. Existing intentions and plan references remain in workingMemory.')
    record=plans[selected];plan=record['plan'];rows=deepcopy(plan.get('milestones') or [])
    items=_unique({'milestones':rows})
    first=_lineage(memory,selected,plan)
    def belongs(row):
        key=row.get('milestoneId')
        version=row.get('planVersion')
        return key in first and type(version) is int and first[key]<=version<=plan['version']
    reports={}
    for report in record.get('outcomes',[]):
        if belongs(report):reports.setdefault(report['milestoneId'],[]).append(report)
    unresolved=set()
    for row in rows:
        # Keep self-authored verdicts available for deliberate recall without
        # repeating their wording next to independent receipts on every call.
        if row.pop('assessment',None):row['assessmentAvailable']=True
        for ident in row.get('prerequisites') or []:
            if ident not in items:unresolved.add(ident)
        row['observedEvidence']=(_evidence(reports.get(row['id'],[])) if row['id'] in items else
                                 {'status':'Ambiguous local milestone identity; no receipt attributed.'})
    focus=plan.get('selectedMilestone')
    if focus and focus not in items:unresolved.add(focus)
    out=dict(common,status=relation,intentionId=selected,contextLookupId='intention:'+selected,
             desiredOutcome=record.get('description'),sourceMessageIds=deepcopy(record.get('sources',[])),
             version=plan.get('version'),phase=plan.get('phase'),milestones=rows,
             selectedMilestone=plan.get('selectedMilestone'),assumptions=deepcopy(plan.get('assumptions',[])),
             openQuestions=deepcopy(plan.get('openQuestions',[])))
    if unresolved:out['unresolvedMilestoneReferences']=sorted(unresolved)
    if goal.get('intentionId')==selected:
        out['lastDelegationBinding']={k:deepcopy(goal[k]) for k in
             ('id','revision','state','milestoneId','planVersion','objective') if k in goal}
        if goal.get('milestoneId'):
            if belongs(goal):focus=focus or goal['milestoneId']
            else:out['lastDelegationBinding']['supersededMilestone']=True
    review=_prerequisites(items,focus)
    if review:out['prerequisiteReview']=review
    return out
