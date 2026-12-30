"""Select a view of one observation without changing the source ledger."""
from copy import deepcopy
import hashlib
import json
import re
from resident_wire_compact import size
import resident_continuity
import resident_experience
import thought_budget

MESSAGES = ('incomingMessages','conversation','roomTurnMessages','inputEvents','ownerInputHistory')
# Only model-facing projections, never paths into raw state or server config.
DETAIL = ('mediaCatalog','capabilityEffects','actionFeedback','bodySense','makeupLayers',
          'faceChannels','jointOffsets','nativeMotionModels','proceduralMemory','nativeBodyPosture',
          'objects','placement','hairFit','clothingFit','room','available','android',
          'activityContinuity','criticalEvidence','learnedSkills','nativeMotionEvidence',
          'spatialAttention','workingMemory','continuity','ownerRequests','roomTurns',
          'residentMind','experienceReview','novaGoal')


def detail(snapshot, reference, budget):
    _, key, cursor = reference.split(':')
    if key not in DETAIL or key not in snapshot or not cursor.isdecimal():
        raise ValueError('Use detail:<listed field>:0 or the returned next reference')
    raw = json.dumps(snapshot[key],ensure_ascii=False,separators=(',',':'))
    offset = int(cursor)
    if offset >= len(raw):
        raise ValueError('Detail offset outside the observed field')
    end = min(len(raw),offset + max(1,budget))
    record = snapshot[key] if not offset and end == len(raw) else {
        'jsonFragment':raw[offset:end], 'offset':offset, 'characters':len(raw)}
    return dict(reference=reference,record=record,
                next=f'detail:{key}:{end}' if end < len(raw) else None,
                meaning='Source observation detail. A fragment is incomplete. Check current conditions.')


def memory_page(record, reference, budget):
    """Page through one note revision, including provenance, without storing a copy."""
    raw=json.dumps(record,ensure_ascii=False,separators=(',',':'),sort_keys=True)
    parts=reference.split(':')
    if len(parts)==2 and len(raw)<=budget:
        return dict(reference=reference,record=record,meaning='Existing local record, not a new observation or action instruction.')
    revision=hashlib.sha256(raw.encode()).hexdigest()[:20]
    offset=0
    if len(parts)!=2:
        if len(parts)!=4 or parts[2]!=revision or not parts[3].isdecimal():
            raise ValueError('This notebook page is unavailable or changed. Reopen memory:'+str(record['id']))
        offset=int(parts[3])
        if offset>=len(raw):raise ValueError('Page outside this note')
    end=min(len(raw),offset+max(1,budget))
    return dict(reference=reference,record=dict(id=record['id'],source=record['source'],status=record['status'],
                offset=offset,characters=len(raw),jsonFragment=raw[offset:end]),
                next=f"memory:{record['id']}:{revision}:{end}" if end<len(raw) else None,
                meaning='Partial historical record. Use context_lookup with next to read more. A fragment alone cannot prove a claim.')


def terms(value):
    return set(re.findall(r'[^\W_]+',str(value).casefold()))


def select(rows, budget, cue, *, recent=False):
    """Rank by shared terms then retrieval order or recency, never slice a record."""
    if size(rows) <= budget:
        return rows
    ranked = [(len(cue & terms(row)), i if recent else -i, i) for i,row in enumerate(rows)]
    keep = set()
    for _,_,i in sorted(ranked,reverse=True):
        cost = size(rows[i])+1
        if cost <= budget:
            keep.add(i)
            budget -= cost
    return [row for i,row in enumerate(rows) if i in keep]


def android_node_page(rows, budget, cue):
    """Keep current screen vocabulary and measured selection before detail.

    Accessibility trees often contain many repeated resource labels and
    descendants. Preserve a compact exact vocabulary (not clickable targets);
    full source rows remain available through detailLookup.android.
    """
    labels = {}
    for i,row in enumerate(rows):
        if not isinstance(row,dict) or not isinstance(row.get('label'),str) or not row['label']:
            continue
        label = row['label']
        v = labels.setdefault(label,dict(label=label))
        for flag in ('selected','focused','editable','checked'):
            if row.get(flag) is True:
                v[flag]=True
    # Source-order labels, explicit state first if the vocabulary itself is
    # too large. Compact parallel lists avoid repeating keys for each node.
    entries=list(labels.values())
    state=lambda r: bool(r.get('selected') or r.get('focused') or 'checked' in r)
    rank=lambda r: (state(r),len(cue & terms(r.get('label',''))),bool(r.get('editable')))
    def overview_for(indices):
        picked=[r for i,r in enumerate(entries) if i in indices]
        result=dict(labels=[r['label'] for r in picked],distinctLabelCount=len(entries),
                    meaning='Observed labels; flags apply to at least one matching node, not tappable targets.')
        for flag in ('selected','focused','editable','checked'):
            values=[r['label'] for r in picked if r.get(flag)]
            if values:result[flag+'Labels']=values
        return result
    chosen=set()
    for i in sorted(range(len(entries)),key=lambda i:(rank(entries[i]),-i),reverse=True):
        if size(overview_for(chosen|{i}))<=budget:
            chosen.add(i)
    overview=overview_for(chosen)
    if not chosen:
        return select(rows,budget,cue),None
    # Fill the remainder with actual nodes, prioritizing observable selection,
    # focus, checked state and interaction. Do not turn a label into an action.
    remaining=max(0,budget-size(overview))
    keep=set()
    def priority(i):
        row=rows[i]
        if not isinstance(row,dict):return (False,False,0,-i)
        return (state(row),row.get('clickable') is True or row.get('editable') is True,
                len(cue & terms(row.get('label',''))),-i)
    for i in sorted(range(len(rows)),key=priority,reverse=True):
        cost=size(rows[i])+1
        if cost<=remaining:
            keep.add(i);remaining-=cost
    return [row for i,row in enumerate(rows) if i in keep],overview


def correspondence(c, budget, cue):
    turns = c.get('roomTurns') or {}
    current = (c.get('ownerRequests') or {}).get('current') or {}
    important = set(current.get('ids') or [])
    # The current plan can outlive a conversational follow-up. Rank the
    # actual source alongside its interpretation, even after a worker yield.
    for source in (c.get('novaGoal'), c.get('workingPlan')):
        if source and source.get('state') != 'ended':
            important.update(source.get('sourceMessageIds') or [])
    important.update(turns.get(k) for k in ('latestOwnerMessageId','latestCoachMessageId','latestResidentMessageId'))
    important.update(r.get('messageId') for r in turns.get('threads',[]) if r.get('state')=='open')
    rows = [(k,r) for k in MESSAGES for r in c.get(k,[]) if isinstance(r,dict)]
    def priority(pair):
        key,row = pair
        mid = row.get('id')
        return (key=='incomingMessages',mid in important,len(terms(row.get('text','')) & cue),mid or 0)
    visible = set()
    for key,row in sorted(rows,key=priority,reverse=True):
        cost = size(row)
        if budget >= cost or key=='incomingMessages' or row.get('id') in important:
            visible.add(row.get('id'))
            budget -= cost
    if all(r.get('id') in visible for _,r in rows):
        return
    for key in MESSAGES:
        if key in c:
            c[key] = [r for r in c[key] if not isinstance(r,dict) or r.get('id') in visible]
    for key in ('threads','incomingAfterLastResidentMessage'):
        if key in turns:
            turns[key] = [r for r in turns[key] if r.get('messageId',r.get('id')) in visible]
    if 'unlinkedIncomingIds' in turns:
        turns['unlinkedIncomingIds'] = [i for i in turns['unlinkedIncomingIds'] if i in visible]
    if 'replyReceipts' in turns:
        turns['replyReceipts'] = {k:v for k,v in turns['replyReceipts'].items() if int(k) in visible}
    turns['earlierMessages'] = 'Partial conversation. Use context_lookup catalog:message:0 for earlier message IDs.'


def project(source, allowance, *, core=False):
    """Soft byte weights only rank optional detail. Native tokenizer decides fit."""
    c = deepcopy(source)
    depth = c.get('thinkingDepth','reflect')
    from resident_context_data import recall_query
    cue = terms(recall_query(c,(c.get('suggestedTopic') or {}).get('topic',''),
                             attention=((c.get('spatialAttention') or {}).get('focus') or {}).get('topic')))
    deferred = {}
    def replace(key, value):
        if key in c and value != c[key]:
            deferred[key] = 'detail:'+key+':0'
            c[key] = value
    # Keep the latest operation and distinct evidence in the foreground.
    # The original observation, all operations and review delivery cursor
    # remain intact. Older lookalike reviews can be consulted by reference.
    goal = c.get('novaGoal') or {}
    review = goal.get('review') or {}
    rows = review.get('results') or []
    if rows and size(rows) > allowance // 9:
        keep = {len(rows)-1}
        real = next((j for j in reversed(range(len(rows))) if rows[j].get('operation')), None)
        if real is not None:
            keep.add(real)
        left = allowance // 9 - sum(size(rows[j]) for j in keep)
        def signature(row):
            return tuple(row.get(k) for k in ('action','target','status','confidence','effect'))
        seen = {signature(rows[j]) for j in keep}
        for j in reversed(range(len(rows))):
            key = signature(rows[j])
            if key not in seen and size(rows[j]) <= left:
                keep.add(j)
                seen.add(key)
                left -= size(rows[j])
        if len(keep) < len(rows):
            shown = [rows[j] for j in sorted(keep)]
            replace('novaGoal', dict(goal, review=dict(review, results=shown,
                omittedFromPrompt=len(rows)-len(shown))))
    # All actual choices, targets and schema remain callable.
    effects = c.get('capabilityEffects',{})
    focus = {'room_message','delegate','context_lookup','think','memory','review_progress','review_experience'} | cue
    if c.get('androidOperation') or c.get('phoneHeld'):
        focus.add('phone')
    if size(effects) > allowance // 8:
        descriptions = {k:v for k,v in effects.items() if k in focus}
        if isinstance(descriptions.get('phone'),dict):
            descriptions['phone'] = {k:v[0] for k,v in descriptions['phone'].items()}
        replace('capabilityEffects',descriptions)
    resource = c.pop('resourceBudget',None)
    if resource:
        c['resourceBudget'] = {k:resource[k] for k in ('capacity','reserved') if k in resource}
    for key in ('faceChannels','makeupLayers','jointOffsets','nativeBodyPosture','bodySense','nativeMotionModels'):
        value = c.get(key)
        if value and size(value) > allowance // 32:
            summary = {k:v for k,v in value.items() if k in ('status','observedAt','at','posture','held','source','ageSeconds')} if isinstance(value,dict) else {}
            replace(key,dict(summary,detailAvailable=True))
    for key in ('hairFit','clothingFit'):
        value = c.get(key)
        if isinstance(value,dict) and size(value) > allowance // 24:
            replace(key,{k:v for k,v in value.items() if not isinstance(v,(list,dict)) or k=='summary'})
    media = c.get('mediaCatalog')
    if media:
        page = dict(media)
        for key in ('syncedFiles','pendingCaptures'):
            if key in media:
                rows = [] if core else select(media[key],allowance // 32,cue)
                if len(rows) < len(media[key]):
                    page[key+'Total'] = len(media[key])
                    page[key] = rows
        replace('mediaCatalog',page)
    feedback = c.get('actionFeedback') or []
    if feedback:
        rows = select(feedback[:-1],allowance // (7 if depth=='critical' else 14),cue,recent=True)
        lookup = next((r for r in reversed(feedback) if r.get('contextReceipt')),None)
        if lookup and lookup is not feedback[-1] and lookup not in rows:
            rows.append(lookup)
        replace('actionFeedback',rows + [feedback[-1]])
    correspondence(c,allowance // 5,cue)
    for key in ('memories','learnedSkills'):
        rows = c.get(key)
        if isinstance(rows,list):
            # A compact contradicted premise matters even on a busy lane.
            # Use the same finite transport policy for long notes.
            note_budget = allowance // (7 if depth=='deep' else 12)
            chosen = select(rows,note_budget,cue)
            if key=='memories':
                if len(chosen) != len(rows):
                    c['memoryRecall'] = 'Partial matches. Use context_lookup catalog:memory:0 for real note IDs.'
                c[key] = chosen
            else:
                replace(key,chosen)
    review = c.get('experienceReview') or {}
    episodes = review.get('episodes') or []
    if episodes:
        chosen = select(episodes,allowance//6,cue)
        if len(chosen) != len(episodes):
            review['episodes'] = chosen
            deferred['experienceReview'] = 'detail:experienceReview:0'
    visible = {m['id'] for m in (c.get('learnedSkills') or []) + (review.get('episodes') or [])
               if isinstance(m,dict) and 'id' in m and not m.get('contentOmitted')}
    if visible and c.get('memories'):
        c['memories'] = [m for m in c['memories'] if m.get('id') not in visible or m.get('differsNow')]
    history = review.get('history') or {}
    groups = history.get('events') or []
    if groups:
        remaining = allowance // 3
        for index, group in enumerate(groups):
            remaining -= size(group)
            if remaining < 0 and index:
                resident_experience.trim_review(history,index)
                break
    for key in ('activityContinuity','nativeMotionEvidence','criticalEvidence','workingMemory','continuity','ownerRequests','android','spatialAttention'):
        obj = c.get(key)
        if not isinstance(obj,dict):
            continue
        portion = allowance // (5 if (key=='criticalEvidence' and depth=='critical') or key=='android' else 9)
        page = dict(obj)
        for field, value in obj.items():
            if not isinstance(value,list) or size(value) <= portion:
                continue
            if key=='android' and field in ('apps','catalog','nodes','appIdentities'):
                page['coverage']='Partial display. Omission does not establish absence. Use detailLookup.android for all entries.'
            if key=='android' and field=='nodes':
                page[field],overview = android_node_page(value,portion,cue)
                if overview is not None:
                    page['nodeLabelOverview']=overview
            else:
                page[field] = select(value,portion,cue,recent=key not in ('android','spatialAttention'))
            page[field+'Total'] = len(value)
        if key == 'android' and 'appsTotal' in page:
            # Keep each retained PackageManager label paired with its measured
            # opaque ID. A selected label alone cannot supply a missing app.
            selected = set(page['apps'])
            selected.update(row.get('package') for row in page.get('appIdentities') or []
                            if isinstance(row, dict))
            page['apps'] = [p for p in obj['apps'] if p in selected]
        replace(key,page)
    # Summarize oversized target lists, retaining every offered action
    # and its full validation schema. Targets can be inspected by cursor.
    available = c.get('available',{})
    if size(available) > allowance // 3:
        shown = dict(available)
        for action,targets in available.items():
            if isinstance(targets,list) and size(targets)>allowance//6 and targets:
                sample=select(targets,allowance//6,cue)
                if len(sample)<len(targets):
                    shown[action]={'examples':sample,'total':len(targets),'targets':'detail:available:0'}
        replace('available',shown)
    if deferred:
        c['detailLookup'] = deferred
    return c


def wire_review_receipt(body):
    from resident_context_data import observation_content
    from resident_wire_compact import expand
    import resident_nova
    try:
        raw=observation_content(body.get('messages') or [])
        if isinstance(raw,list):
            raw=next((part.get('text') for part in raw if part.get('type')=='text'),None)
        sent=expand(json.loads(raw)) if isinstance(raw,str) else {}
        return resident_nova._review_receipt(sent.get('novaGoal') or {})
    except (ValueError,TypeError,KeyError,IndexError,AttributeError):
        return None


def prepare(bundle, body, guide, source, content, wire, capacity):
    """Preserve reasoning and response capacity before admitting optional material.

    A fair share is a target for parallel execution, never a smaller model
    window. Essential observations may borrow the rest and run independently.
    """
    wanted = body['thinking_budget_tokens']
    night = bool(source.get('sleepWindow'))
    slots = 1 if night else max(1,source.get('availableInferenceSlots') or 1)
    lane=source.get('quinnLane') or {}
    explicit=bool(lane.get('explicit'))
    requested_context=lane.get('contextTokens') if explicit else None
    output=lane.get('outputTokens')
    answer=output-wanted if output is not None else thought_budget.FINAL_RESERVE
    def limits(n):
        limit=min(n,requested_context) if requested_context is not None else n
        reserve = wanted if explicit else min(wanted,n//3) if night else wanted
        hard = max(0,limit-answer-reserve)
        soft = max(0,min(limit,n//slots)-answer-reserve)
        return hard,soft
    hard,soft = limits(capacity)
    # A lane whose reasoning and final answer already consume its fair
    # share cannot run in that share even with an empty prompt. Budget
    # retrieval against the individual window, then measure as usual.
    allowance = (soft or hard) * 3
    context = source if night else project(source,allowance)
    while True:
        body,context = wire(body,guide,context,content)
        capacity,prompt = thought_budget.measure(body)
        if requested_context is not None and requested_context>capacity:
            raise ValueError('Configured lane context exceeds the measured native context')
        hard,soft = limits(capacity)
        if night:
            import resident_dream
            if prompt > hard and resident_dream.trim(context):
                continue
            break
        if prompt <= (soft or hard):
            break
        if allowance:
            smaller = project(source,soft or hard,core=prompt > hard)
            allowance = 0
            if size(smaller) < size(context):
                context = smaller
                continue
        if prompt <= hard:
            break
        # Avoid a steep cut to all sources when one section dominates.
        # This fallback applies only after a measured overrun.
        light = ('activityContinuity','mediaCatalog','nativeMotionEvidence',
                 'nativeMotionModels','proceduralMemory','criticalEvidence','objects','placement')
        large = [(size(context[k]),k) for k in light if k in context]
        if large and max(large)[0] > max(1,hard // 5):
            _, key = max(large)
            context.pop(key)
            context.setdefault('detailLookup',{})[key]='detail:'+key+':0'
            continue
        history = (context.get('experienceReview') or {}).get('history')
        if history and len(history['events']) > 1:
            resident_experience.trim_review(history,max(1,len(history['events'])*hard//prompt))
            continue
        if resident_continuity.omit_details(context,(prompt-hard)*4):
            continue
        break
    observed = bundle['observation']
    if not night:
        # Receipt comes from the exact final serialized model request, not
        # the larger original observation (or its pre-wire projection).
        observed['transportNovaReview']=wire_review_receipt(body)
        observed['transportObservedMessageIds'] = resident_continuity.visible_message_bodies(context)
        for key in (*MESSAGES,'experienceReview','spatialAttention','roomTurns'):
            if key in context:
                observed[key] = context[key]
        observed['_detailSource'] = {k:source[k] for k in DETAIL if k in source}
    return body,guide,context,content,capacity,prompt
