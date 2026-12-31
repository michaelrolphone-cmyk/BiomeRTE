"""Private, text-only consolidation of the preceding waking interval."""
import json
from copy import deepcopy

import resident_experience as experience
import resident_interface
import resident_nova
import resident_spatial
import resident_working_memory
import vault


ACTIONS = {'think': [], 'review_experience': [], 'memory': ['save', 'revise', 'recall', 'archive']}
GUIDE = """You are Sophia, the same adult virtual resident as during the day. You are asleep.
This is private reflection. You have no current senses, messages, or way to act in the room.
Choose what is worth learning, questioning, connecting or leaving alone. You can reconsider
a belief, organize your notebook or simply reflect. No lesson, goal or action is required.
History records past events. Resident-authored goal instructions describe intended
activities, not observations. A delegation state (for example active) is not an
action outcome. Match operation and thought IDs to compare expectations, methods and
observed results. A notebook hypothesis remains a hypothesis even if repeated. earlierInOperation reconnects events split over pages
by exact operation ID. Several attempts under unchanged conditions can repeat one
mistake. Accepted input alone cannot establish its effect. Notes and reflections can
be mistaken.
The optional lastThingBeingWorkedOn is your last physical activity/instruction, its
recorded status and observed results, not an ongoing assignment. A yield or input is not proof of accomplishment. A priorGoalEffect belongs to
a different aim. If useful, consider what these observations suggest for tomorrow; you
may leave that topic alone, connect unrelated fragments from the day, revisit earlier
beliefs and synthesize supported, revisable knowledge. No goal, retry, lesson, or
practice is required. Sleeping changes neither your intentions nor your delegated aim.
Return one JSON object. For reflection use {"operation":{"action":"review_experience","reflection":"your assessment"}};
for private thought use {"operation":{"action":"think"}}. For notebook work use
{"operation":{"action":"memory","target":"save","note":{"body":"your note"}}},
or choose target revise, recall or archive and supply the corresponding note.
A continuityNote and review choice can be sibling fields of operation. Save with body and optional title, kind (fact, skill, person,
preference, goal, project, episode), links to notebook IDs and experienceRefs to history
event IDs. A link locates evidence. It does not validate a conclusion. Notes and skill
suggestions are interpretations. Only a single measured field in exact field=JSON
form with a matching event is classified as a historical measurement. Write naturally
when exploring a possibility. Look for exceptions and surprising changes across the
day. For a transferable idea consider when it may apply, what would change your mind
and which contrasting event IDs support that distinction. sourceFindings groups
matching citations by method and reported result. A candidate skill remains open to revision.
Revise by id with the corrected body and relevant sources. Recall by query or id.
Use memory recall with experienceRefs to revisit earlier daytime evidence. Never store
passwords, codes, account identifiers, raw messages or screen contents.
Pages are for coverage. You choose your subject. By default another page follows if
there is more evidence, and recall returns to this page. Set review to stay for another
thought on this material, next to move on, or rest to finish for the night."""


def progress(mind, night):
    saved = mind.get('sleepReview', {})
    if saved.get('id') == night['id'] and saved.get('start') == night['start']:
        return saved
    return dict(id=night['id'], start=night['start'], through=0, pages=0)


def _event(seq, event):
    row = resident_spatial._record(seq, event)
    if row.get('kind') == 'resident physical goal':
        # This journal event records a successful *edit*, before any worker
        # action. The old field name "outcome" made active resemble delivery.
        if 'outcome' in row:row['delegationState'] = row.pop('outcome')
        if 'intent' in row:row['authoredInstruction'] = row.pop('intent')
        row['provenance'] = 'Resident-authored goal edit; no operation or observation established by this event.'
    for key in ('status', 'ok', 'feedback', 'error', 'inputStarted'):
        if isinstance(event.get(key), (str, int, float)):
            row[key] = event[key]
    fields = experience.observed_fields(event)
    if fields:
        row['measured'] = fields
    if isinstance(event.get('reflection'),str):
        row['authoredReflection'] = event['reflection']
    return row


def _page(db, night, after, budget):
    # Sequence order is stable across restarts, including late-arriving receipts.
    # Filter on occurrence time so tonight's own conclusions never feed this scan.
    rows = db.execute("""
        SELECT seq,body FROM resident_experience_events
        WHERE seq>? AND json_extract(body,'$.at')>=? AND json_extract(body,'$.at')<?
        ORDER BY seq""", (after, night['previousEnd'], night['start']))
    events = []
    used = 0
    for seq, body in rows:
        event = json.loads(body)
        row = _event(seq, event)
        size = len(experience.encode(row).encode())
        if events and used + size > budget:
            break
        events.append(row)
        used += size
    else:
        return dict(after=after, events=events, more=False)
    return dict(after=after, events=events, more=True)


def _historical_instruction_refs(db, page):
    """Retain authored goal identity, not repeated unexecuted instructions.
    Exact event IDs remain explicitly recallable.
    """
    goals = [r for r in page['events'] if r.get('kind') == 'resident physical goal' and r.get('goalId')]
    if not goals:return
    ids = sorted({r['goalId'] for r in goals})
    dispatched = {(g,rev) for g,rev in db.execute(
        "SELECT DISTINCT json_extract(body,'$.goalId'),json_extract(body,'$.goalRevision') FROM resident_experience_events "
        "WHERE json_extract(body,'$.goalId') IN (SELECT value FROM json_each(?)) "
        "AND json_extract(body,'$.operation') IS NOT NULL AND json_extract(body,'$.executed')=1",
        (json.dumps(ids),))}
    for row in goals:
        if (row['goalId'],row.get('goalRevision')) in dispatched:continue
        original = db.execute('SELECT body FROM resident_experience_events WHERE seq=?',(row['id'],)).fetchone()
        if original and json.loads(original[0]).get('sourceMessageIds'):continue
        for key in ('authoredInstruction','expectedEffect','guidance','reason'):row.pop(key,None)
        row['authoredInstructionReference']='experience:'+str(row['id'])
        row['executionEvidence']='No linked executed operation found for this historical goal revision. Authored method available by explicit recall.'


def _earlier_in_operation(db, night, page, budget):
    """Recall only earlier pages in this waking period. Never move the coverage cursor."""
    if not page['after']:
        return []
    keys = {'operation:' + row['operation'] for row in page['events']
            if isinstance(row.get('operation'), str) and row['operation']}
    if not keys:
        return []
    linked = []
    for seq, body in db.execute(f'''SELECT seq,body FROM {experience.TABLE}
            WHERE {experience.EPISODE_SQL} IN (SELECT value FROM json_each(?))
            AND seq<=? AND json_extract(body,'$.at')>=? AND json_extract(body,'$.at')<?
            ORDER BY seq DESC''', (experience.encode(sorted(keys)), page['after'], night['previousEnd'], night['start'])):
        event = json.loads(body)
        if not event.get('operation'):
            continue
        row = _event(seq, event)
        cost = len(experience.encode(row).encode()) + 1
        if cost <= budget:
            linked.append(row)
            budget -= cost
    return list(reversed(linked))


def _outcome(event):
    row = {k: deepcopy(event[k]) for k in ('operation','goalId','goalRevision','at','action',
           'target','confidence','observation','effect','changes','ordinal','physicalEffect',
           'status','executed','goalOutcome','deviceEvidence','observationSource') if k in event}
    if 'effect' not in row:
        measured = experience.physical_effect(event)
        if measured:
            row.update(effect=measured.get('status'), changes=deepcopy(measured.get('changes', {})))
    return row


def _most_recent_result(db, goal_id, *, same=True, since=None):
    # A previous result can never be silently reassigned to the current aim.
    op = '=' if same else '<>'
    row = db.execute("SELECT seq,body FROM resident_experience_events WHERE "
        "json_extract(body,'$.kind')='action result' AND "
        "json_extract(body,'$.goalId')" + op + "? AND "
        "json_extract(body,'$.operation') IS NOT NULL AND (? IS NULL OR json_extract(body,'$.at')>=?) "
        "ORDER BY seq DESC LIMIT 1", (goal_id,since,since)).fetchone()
    if row:
        return dict(_outcome(json.loads(row[1])), eventId=row[0])


def nova_context(world, worker=None, compute=None, *, since=None):
    """Local evidence only; no goal edits, review acknowledgements or GPU calls."""
    g = (world.s.get('residentMind') or {}).get('novaGoal') or {}
    if not g.get('id') or not g.get('goal'):
        return None
    summary = {k: deepcopy(g[k]) for k in ('id','revision','state','expectedEffect','guidance','reason',
               'updated','inFlight','outcomes','measurements','sourceMessageIds') if k in g}
    import resident_progress
    progress = resident_progress.view(world.s.get('residentMind') or {})
    if 'method' in progress:
        summary['method'] = progress['method']
    if 'selectionMethod' in progress:
        summary['selectionMethod'] = progress['selectionMethod']
        summary['lastRejectedChoice'] = {k:deepcopy(progress['lastRejectedChoice'][k]) for k in
            ('action','target','status','executed','observation','observationSource','at','placementFeedback','physical')
            if k in progress['lastRejectedChoice']}
    if g.get('originalIntent') and g['originalIntent']!=g['goal']:
        summary.update(originalIntent=g['originalIntent'],intentSource=g.get('intentSource'))
    summary.update(instruction=g['goal'], worker=worker or 'No current worker status observed',
                   physicalAvailable=False, meaning='Last activity: retrospective, not an ongoing assignment. A yield or changed state is not verified accomplishment.')
    if isinstance(compute, dict):
        summary['compute'] = {k:compute[k] for k in ('status','summary') if isinstance(compute.get(k),str)}
    recent = resident_nova._results(world.s.get('residentMind') or {})
    # Never reassign a delayed receipt to this aim. A nonexecuted report
    # still matters as a blocked prerequisite, not an observed scene effect.
    matching = [r for r in recent if r.get('goalId') == g['id']
                and r.get('goalRevision') == g.get('revision')]
    if matching:
        summary['latest'] = _outcome(matching[-1])
    if g.get('statusCounts'):
        summary['statusCounts'] = deepcopy(g['statusCounts'])
    if recent and hasattr(resident_nova, '_delivery_counts'):
        summary['recentDelivery'] = resident_nova._delivery_counts(g, recent)
    summary['review'] = resident_nova.review_coverage(g)
    if 'lastReportAt' in g:summary['review']['lastReportAt']=g['lastReportAt']
    visible = next((r for r in reversed(matching) if r.get('operation') and
                    r.get('executed') is True and r.get('confidence') != 'not executed'), None)
    if visible:
        summary['lastObservedEffect'] = _outcome(visible)
        summary['lastObservedEffect']['meaning'] = 'Operation receipt; only linked measured changes establish an observed effect.'
    else:
        found = _most_recent_result(world.db,g['id'])
        if found:
            # The journal may contain an earlier revision of the same goal.
            # Keep the actual identity and don't make it a current result.
            summary['historicalOperationReceipt'] = found
            summary['historicalOperationReceipt']['meaning'] = 'Earlier recorded operation; not current effect or goal completion.'
        else:
            previous = _most_recent_result(world.db,g['id'],same=False,since=since)
            if previous:
                summary['priorGoalEffect'] = previous
    return summary


def _owner_context(world, mind, night):
    """Referenced authenticated owner words, distinct from resident plans.

    A historic owner turn can clarify the purpose of review, but absence of
    verified linkage to the delegated goal is not authorization or completion.
    """
    goal = mind.get('novaGoal') or {}
    linked = {i for i in (goal.get('sourceMessageIds') or []) if type(i) is int}
    known = linked | {i for i in (mind.get('ownerInputs') or []) if type(i) is int}
    if not known:
        return []
    rows = world.db.execute(
        "SELECT id,body,stamp FROM messages WHERE sender='owner' AND id IN (SELECT value FROM json_each(?)) AND stamp<? ORDER BY id",
        (json.dumps(sorted(known)), night['start']))
    return [dict(messageId=i, quotedOwnerRequest=body, at=stamp,
                 meaning='Historical authenticated owner request; ' +
                    ('linked to delegation' if i in linked else 'retained owner input, no explicit link to current delegated method'),
                 beforeReviewInterval=stamp<night['previousEnd'])
            for i,body,stamp in rows]


def context(world, metadata, capacity, *, nova_status=None, nova_compute=None):
    night = metadata['sleepWindow']
    mind = world.s.setdefault('residentMind', {})
    saved = progress(mind, night)
    experience.flush(world.db, world.s)
    page = _page(world.db, night, saved['through'], capacity)
    _historical_instruction_refs(world.db, page)
    # The page, not the final waking goal, should cue retrieval. Include both
    # earlier interpretations and observed outcomes when reconsidering a topic.
    owner = _owner_context(world, mind, night)
    # Search real events and authenticated intent together. Reissuing yesterday's
    # speculative reflection as a search query on every page retrieves its own
    # copies; the reflection remains readable below, not an observation.
    cues = [str(row[k]) for row in page['events'] for k in ('target','action','observedApp','measured','observation')
            if row.get(k)]
    query = ' '.join([*[r['quotedOwnerRequest'] for r in owner],*cues]).strip()
    if not query:query = mind.get('focus','')
    earlier = _earlier_in_operation(world.db, night, page, capacity//8)
    recalled = world.vault.relevant(query, capacity//8,
            evidence=[row['id'] for row in page['events'] + earlier])
    notes = [dict(vault.model_note(n), links=[edge['id'] for edge in n['links']]) for n in recalled]
    seen = {n['id'] for n in notes}
    skills = [n for n in world.vault.learning_skills(query) if n['id'] not in seen]
    result = dict(metadata, available=ACTIONS, history=page, notebook=notes, learnedSkills=skills,
                  residentMind={k:mind[k] for k in ('continuityNote', 'sharedStateVersions') if k in mind},
                  priorReview=deepcopy(saved), wakingThoughts={k:mind[k] for k in
                      ('focus', 'attentions', 'goals', 'reflection') if k in mind})
    # The previous waking focus and dream summaries are authored thoughts.
    # They are useful retrieval cues, not observations of an external screen.
    result['thoughtProvenance'] = {'residentMind':'resident-authored continuity, not measured state',
        'priorReview':'resident-authored retrospective review, not an operation receipt',
        'wakingThoughts':'resident-authored focus, intentions and reflection, not observed results'}
    # The same stored reflection was printed twice as if independently recalled.
    waking = result['wakingThoughts']
    if waking.get('reflection') and waking['reflection'] == result['priorReview'].get('reflection'):
        waking.pop('reflection')
        waking['reflectionReference'] = 'priorReview.reflection'
    # Prior sleep reflection is archived by decision_record. Replaying its
    # full prose as today's evidence made the same account drive every stay.
    prior = result['priorReview']
    if prior.get('reflection'):
        archived = world.db.execute(
            "SELECT seq FROM resident_experience_events WHERE json_extract(body,'$.reflection')=? "
            "AND json_extract(body,'$.at')>=? ORDER BY seq DESC LIMIT 1",
            (prior['reflection'],night['start'])).fetchone()
        if archived:
            prior.pop('reflection')
            prior['reflectionEventId'] = archived[0]
            prior['reflectionReference'] = 'experience:'+str(archived[0])
            if waking.get('reflectionReference') == 'priorReview.reflection':
                waking['reflectionReference'] = prior['reflectionReference']
    if owner:
        result['priorOwnerRequests'] = owner
    import procedural_memory
    movements=procedural_memory.context(world.s,query,capacity//16)
    if movements:result['proceduralMemory']=movements
    if earlier:
        result['earlierInOperation'] = earlier
    delegated = nova_context(world, nova_status, nova_compute, since=night['previousEnd'])
    if delegated:
        result['lastThingBeingWorkedOn'] = delegated
    if saved.get('recallEvents'):
        # A lookup does not advance the coverage cursor or consult live senses.
        rows=world.db.execute("SELECT seq,body FROM resident_experience_events WHERE seq IN "
                              "(SELECT value FROM json_each(?)) AND json_extract(body,'$.at')<? ORDER BY seq",
                              (experience.encode(saved['recallEvents']),night['start']))
        result['recalledEvents']=[_event(seq,json.loads(body)) for seq,body in rows]
    return result


def payload(config, observation, instance, data, effort):
    custom = resident_interface.read_personality_instructions(data) if data is not None else ''
    guide = '\n'.join(p for p in (GUIDE, config.get('personality'), custom) if p)
    body = dict(model=instance, temperature=.69, stream=False, reasoning_effort=effort,
                thinking_budget_tokens=observation['requestedReasoningTokens'])
    if config.get('structured', True):
        schema = resident_interface.schema(ACTIONS, observation)
        schema['properties'] = {k:v for k,v in schema['properties'].items()
                                if k in ('operation', 'intent', 'reflection', 'continuityNote', 'note', 'remember')}
        schema['properties']['review'] = resident_interface.enum(['stay', 'next', 'rest'])
        # The waking review variant advertises motion operations that the sleep
        # apply() path does not execute. Match the actual sleep interface.
        for variant in schema['properties']['operation']['oneOf']:
            props = variant['properties']
            if props['action'].get('enum') == ['review_experience']:
                for key in ('combineMotion','nameMotion','learnMotion'):props.pop(key,None)
        schema.pop('$defs',None)  # waking intention-plan definition is unreferenced here
        body['response_format'] = {'type':'json_schema', 'json_schema':{'name':'decision', 'schema':schema}}
    return body, guide, observation, []


def trim(context):
    """Reduce only the transported snapshot. Advance only over evidence actually sent."""
    # The last delegated aim is one optional retrospective cue. Reduce its
    # duplicated detail first, rather than displacing the day's observations.
    delegated = context.get('lastThingBeingWorkedOn') or {}
    if 'priorGoalEffect' in delegated:
        delegated.pop('priorGoalEffect')
        delegated['detailOmitted'] = True
        return True
    for key in ('lastObservedEffect','latest'):
        row = delegated.get(key) or {}
        for field in ('changes','physicalEffect','deviceEvidence'):
            if field in row:
                row.pop(field)
                delegated['detailOmitted'] = True
                return True
    for obj, fields in ((delegated,('instruction','expectedEffect','originalIntent')),
                        (delegated.get('latest') or {},('observation',)),
                        (delegated.get('lastObservedEffect') or {},('observation',))):
        for field in fields:
            value = obj.get(field)
            if isinstance(value,str) and len(value)>256:
                obj[field] = value[:len(value)//2] + '…'
                delegated['detailOmitted'] = True
                return True
    history = context['history']
    rows = history['events']
    if delegated:
        context.pop('lastThingBeingWorkedOn')
        return True
    if context.pop('earlierInOperation', None):
        return True
    if len(rows) > 1:
        del rows[len(rows)//2:]
        history['more'] = True
        return True
    for key in ('notebook', 'learnedSkills', 'wakingThoughts', 'recalledEvents', 'proceduralMemory'):
        if context.get(key):
            if isinstance(context[key], list):
                del context[key][len(context[key])//2:]
            else:
                del context[key]
            return True
    # Preserve the identity and mark omissions for an unusually large single event.
    for obj in rows + [context['priorReview']]:
        for key, value in obj.items():
            if isinstance(value, str) and len(value) > 256:
                obj[key] = value[:len(value)//2] + '…'
                obj['abridged'] = True
                return True
            if isinstance(value, (dict, list)):
                del obj[key]
                obj['abridged'] = True
                return True
    return False


def apply(world, decision, observation, ticket, now):
    """No route to daytime operations, correspondence or a physical worker here."""
    mind = world.s['residentMind']
    saved = progress(mind, observation['sleepWindow'])
    page = observation['history']
    if saved['through'] != page['after'] or saved.get('finished'):
        raise ValueError('Sleep review changed during inference')
    action = decision.get('action')
    target = decision.get('target')
    if not isinstance(action, str) or action not in ACTIONS or action == 'memory' and target not in ACTIONS['memory']:
        raise ValueError('Only reflection and notebook work are available while asleep')
    thought = dict(id=ticket, depth='deep', attention='Sleep review', at=now, action=action,
                   intent=str(decision.get('intent', ''))[:220], result='reflection')
    note = decision.get('note') or {}
    event_ids = note.get('experienceRefs') if isinstance(note,dict) else None
    requested = [x for x in event_ids if type(x) is int and 0<x<2**63] if isinstance(event_ids,list) else []
    recall = action == 'memory' and target == 'recall'
    if recall and requested and not (note.get('query') or note.get('id') or note.get('title')):
        thought.update(result='experience lookup')
    elif action == 'memory' or note or decision.get('remember'):
        result = world.vault.apply(decision, now, writer='sleep review')
        experience.link_note(world.db, result, decision.get('note'))
        thought.update(result='memory operation', feedback=result)
    reflection = decision.get('reflection')
    if isinstance(reflection, str) and reflection.strip():
        mind['reflection'] = reflection
        # Keep subjective reflection in the thought record. Only intentional
        # notebook operations should create entries during consolidation.
        thought['reflection'] = reflection
    note = decision.get('continuityNote')
    if isinstance(note, str):
        resident_working_memory.merge_shared(mind, {'continuityNote':note.strip()}, observation, ticket, now)
    choice = decision.get('review')
    stay = choice == 'stay' or (not choice and action == 'memory' and target == 'recall')
    state = dict(saved, updated=now, feedback=thought.get('feedback', thought['result']),
                 finished=choice == 'rest' or (not stay and not page['more']))
    state.pop('recallEvents',None)
    if recall and requested:
        state['recallEvents']=requested
    if not stay:
        if page['events']:
            state['through'] = page['events'][-1]['id']
        state['pages'] += 1
    if isinstance(reflection, str) and reflection.strip():
        state['reflection'] = reflection
    mind['sleepReview'] = state
    mind['updated'] = now
    # Night pages must not evict the waking decisions used for active intentions.
    experience.decision_record(world.db, thought, observation, decision)
    return thought
