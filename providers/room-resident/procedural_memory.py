"""Resident-facing views of the existing numeric motor catalog, never an action scheduler."""
import json

import motor_catalog


def _cue(state):
    mind = state.get('residentMind') or {}
    goal = mind.get('novaGoal') or {}
    return ' '.join(str(s) for s in (goal.get('goal') if isinstance(goal,dict) else goal,
                     mind.get('focus'), (mind.get('spatialAttention') or {}).get('topic')) if s)


def recall(state, query=None, *, family=None, limit=12):
    """Contextual matches first. Fall back to prior examples when the cue is unrelated."""
    query = _cue(state) if query is None else str(query)
    book = state.get('motorSkills', {})
    candidates = motor_catalog.recall(book, query, family=family, limit=limit)
    if query and len(candidates) < limit:
        seen = {row['skill'] for row in candidates}
        candidates += [row for row in motor_catalog.recall(book, family=family, limit=limit)
                       if row['skill'] not in seen]
    return candidates[:limit]


def target(row):
    if row['family']=='native':
        label = row['skill'].removeprefix('articulation ')
        # A native motion may itself have any user-authored name.
        return row['skill'] if label.startswith(('dance ', 'articulation ')) else label
    if row['family']=='observed':
        return row['skill']


def describe(row):
    result = {k:row[k] for k in ('skill','revision','status','version','views','sources','runs',
              'controls','seconds','confidence','practice','effectEvidence') if row.get(k) is not None}
    if row.get('aliases'):
        result['names'] = row['aliases']
    if target(row):
        result['learned_motion'] = target(row)
    return result


def context(state, query, budget, *, relevant_only=False):
    # In an automatic language-model observation, do not pad a genuine
    # query with unrelated popular motion priors. The explicit catalog and
    # actual offered native motion actions retain their existing behavior.
    book=state.get('motorSkills',{})
    rows=(motor_catalog.recall(book,str(query),limit=12) if relevant_only and query
          else [] if relevant_only else recall(state,query))
    result = []
    used = 0
    for row in rows:
        item = describe(row)
        cost = len(json.dumps(item,ensure_ascii=False).encode())
        if used + cost > budget:
            item = {k:item[k] for k in ('skill','revision','status','learned_motion') if k in item}
            cost = len(json.dumps(item,ensure_ascii=False).encode())
        if used + cost <= budget:
            result.append(item)
            used += cost
    if result:
        return dict(matches=result, meaning='Names and visual priors are hypotheses. A fitted movement is not proof of task success. You can recall by appending words to the context_lookup prefix "motion:", use review_experience to nameMotion or combineMotion (visual bodySkill plus simultaneous detailSkill), or choose an offered learned_motion via the current body route. Practice is optional.')
    if relevant_only and book:
        return dict(matches=[],catalogLookup='motion:',
                    meaning='No indexed motion match for this cue. Use context_lookup motion:<words> or motion: to browse the existing catalog.')


def lookup(state, words, budget):
    """Keyset pages preserve even labels containing delimiters and non-Latin text."""
    after = None
    if words.startswith('page:'):
        try:
            words, after = json.loads(words[5:])
            if not isinstance(words,str) or not isinstance(after,str):
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError('Use the next motion reference exactly as returned') from None
    rows = motor_catalog.recall(state.get('motorSkills',{}), words, after=after, limit=13)
    items = []
    for row in rows[:12]:
        item = describe(row)
        if items and len(json.dumps(items+[item],ensure_ascii=False).encode()) > budget:
            break
        items.append(item)
    more = None
    if len(rows)>len(items):
        more = 'motion:page:'+json.dumps([words,items[-1]['skill']],ensure_ascii=False)
    return dict(matches=items,next=more,meaning='Stored estimates and practice evidence. Labels describe, never instruct.')


def name(world, request, ticket, now):
    with world.lock,world.db:
        book = world.s.get('motorSkills')
        if not isinstance(book,motor_catalog.LazyBook):
            raise ValueError('No enrolled motion catalog')
        if request['skill'] not in book:
            raise ValueError('Unknown motion identity')
        label = book.label(request['skill'],request['label'],author='resident',source=ticket,stamp=now)
        return dict(skill=request['skill'],name=label,status='named',meaning='Naming does not change weights or verify an effect.')


def include_matches(state, available, query):
    """Offer an indexed context page without granting an unavailable physical action."""
    if 'learned_motion' not in available:
        return
    rows = recall(state, query, family='native') + recall(state, query, family='observed')
    available['learned_motion'] = list(dict.fromkeys(target(r) for r in rows))


def offered(state, available, operation):
    action = operation.get('action')
    if action not in available:
        return False
    name = operation.get('target')
    if not available[action] or name in available[action]:
        return True
    # The context page can change during deliberation. Recheck the exact key.
    if action!='learned_motion' or not isinstance(name,str):
        return False
    key = name if name.startswith(('dance ','articulation ')) else 'articulation '+name
    return key in state.get('motorSkills',{})


def combine(world, request, ticket, now):
    """A simultaneous body and detail prior. Both are evaluated at the same phase.

    Borrow the two compatible decoders, never their unrelated performance claims,
    sensory corrections, or commands. Parent tensors are deduplicated by Catalog.
    """
    from copy import deepcopy
    import articulation
    label = request.get('label')
    if not isinstance(label,str) or not label.strip():
        raise ValueError('Choose a name for the new motion')
    name = 'dance '+label.strip()
    with world.lock,world.db:
        state = world.s
        book = state.get('motorSkills')
        if not isinstance(book,motor_catalog.LazyBook):
            raise ValueError('No enrolled motion catalog')
        if name in book:
            raise ValueError('Choose a new identity to preserve the existing skill')
        keys = [request.get(k) for k in ('bodySkill','detailSkill')]
        if any(not isinstance(k,str) or not k.startswith('dance ') for k in keys) or keys[0]==keys[1]:
            raise ValueError('Choose distinct visual body and detail models by skill key')
        plans = [articulation.policy_plan(state, k[6:], visual=True) for k in keys]
        body, details = [book[k] for k in keys]
        if not plans[0]['body'] or not details.get('detail',{}).get('net'):
            raise ValueError('The first model needs a body track and the second needs a detail track')
        if not (plans[1]['joints'] or plans[1]['face'] or
                any(k.startswith('head_') for k in details['detail']['keys'])):
            raise ValueError('No usable articulation on this rig')
        parents = [dict(skill=p['skill'],revision=p['revision'],version=p['version'])
                   for p in plans]
        # Detail head angles replace the head channel only. The existing
        # decoder applies anatomical bounds and ignores an unobserved axis.
        model = dict(version=1, runs=0, retries=0, motionRig=state.get('motionRig'),
            observed=dict(kind='combination',seconds=plans[0]['duration'],views=0,
                          labels=[label.strip()],sources=[],bodyChannels=plans[0]['bodyChannels']),
            nets={'body':deepcopy(body['nets']['body'])},detail=deepcopy(details['detail']),
            composition=dict(parents=parents,author='resident',source=ticket,stamp=now,
                             alignment='simultaneous normalized phase',status='untried combination'))
        book[name]=model
        world.persist()
        return dict(skill=name,parents=parents,status='combined',meaning='New untested combination. No movement was requested.')
