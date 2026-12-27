"""Resident-directed, local attention over the real experience journal.

Signed feature hashing gives a sparse 128-dimensional first representation.
Exact terms, observed relationships and resident feedback refine retrieval.
Similarity and learned associations only change the view. They never bind people,
dispatch operations, classify success or choose an objective.

Call under the world lock and caller's SQLite transaction, like resident_experience.
"""
import hashlib
import json
import math
import re
import resident_experience as history

DIMENSIONS = 128
_EVENTS = 'resident_spatial_events'
_BINS = 'resident_spatial_bins'
_TERMS = 'resident_spatial_terms'
_LINKS = 'resident_spatial_links'
_TRACE = 'resident_spatial_trace'
_FAMILIES = 'resident_spatial_methods'
_IDENTITIES = ('goalId', 'intentionId', 'thoughtId')
_STATE = 'spatialAttention'


def schema_fields():
    event = {'type': 'integer', 'minimum': 1}
    rating = {'type': 'object', 'additionalProperties': False,
              'required': ['eventId', 'value'], 'properties': {
                  'eventId': event, 'value': {'type': 'number', 'minimum': -1, 'maximum': 1}}}
    return {'attention': {'type': 'object', 'additionalProperties': False,
        'description': ('Optional. Explore a topic or center on a visible region by eventId. '
                        'Feedback changes relevance under the viewed cue (-1 less, +1 more, '
                        '0 forget that association). Clear releases focus. No effect on action availability.'),
        'properties': {'topic': {'type': 'string'}, 'eventId': event,
                       'feedback': {'type': 'array', 'items': rating}, 'clear': {'type': 'boolean'}}}}


def reset(db, mind):
    """Drop derived data, even on databases predating this feature."""
    mind.pop(_STATE, None)
    for name in (_FAMILIES, _TRACE, _LINKS, _TERMS, _BINS, _EVENTS):
        if db.execute('SELECT 1 FROM sqlite_master WHERE type="table" AND name=?', (name,)).fetchone():
            db.execute('DELETE FROM ' + name)


def _unit(values):
    norm = math.sqrt(sum(v*v for v in values.values()))
    return {k: v/norm for k, v in values.items() if v} if norm else {}


def _words(text):
    return set(re.findall(r'[^\W_]+', text.casefold()))


def _vector(text):
    # Multiple signed axes per token reduce accidental one-coordinate matches.
    # Stable across Python processes and independent of insertion order.
    axes = {}
    for word in _words(text):
        bits = hashlib.blake2s(word.encode(), digest_size=4).digest()
        for b in bits:
            axis = b % DIMENSIONS
            axes[axis] = axes.get(axis, 0) + (1 if b < DIMENSIONS else -1)
    return _unit(axes)


def _record(seq, event):
    # Project only the local evidence. Don't duplicate raw messages, editor
    # contents, snapshots or nested lookup results in the attention view.
    row = history._continuity_row(seq, event)
    keys = ('id', 'kind', 'at', 'action', 'target', 'operation', 'activeOperation',
            'intentionId', 'thoughtId', 'intent', 'expectedEffect', 'outcome',
            'observation', 'observationSource', 'confidence', 'observedApp')
    item = {k: row[k] for k in keys if isinstance(row.get(k), (str, int, float))}
    if event.get('kind') == 'resident physical goal':
        for k in ('guidance', 'reason'):
            if isinstance(event.get(k), str) and event[k]:
                item[k] = event[k]
    for k in ('source', 'from', 'actor', 'actorId', 'messageId', 'channel', 'goalId', 'goalRevision',
              'attentionEventId', 'status', 'goalOutcome'):
        if isinstance(event.get(k), (str, int, float)):
            item[k] = event[k]
    if 'executed' in event and (type(event['executed']) is bool or event['executed'] is None):
        item['executed'] = event['executed']
    if 'screenChange' in row:
        item['screenChange'] = row['screenChange']
    # Retain how an operation was attempted even when adjacent operations
    # have the same name. Never project input text, URLs or nested notes.
    params = row.get('parameters', {})
    inputs = params.get('input')
    if isinstance(inputs, dict):
        params = inputs
    numeric = {k:params[k] for k in ('x','y','z','x2','y2','z2','yaw','pitch','roll','seconds')
               if type(params.get(k)) in (float, int)}
    if numeric:
        item['parameters'] = numeric
    if 'screenChange' not in row and event.get('kind') in ('device observation','foreground transition'):
        for name in ('before','after'):
            if name in row:
                item[name] = row[name]
    if 'physicalEffect' in row:
        effect = row['physicalEffect']
        item['physicalEffect'] = {'status': effect['status'], 'changes': effect['changes']}
    return item


def _features(row):
    # Organize descriptions, measured effects and predictions in the same
    # space. The source record retains the distinction and exact identifiers.
    fields = ('action', 'target', 'intent', 'expectedEffect', 'outcome', 'observation',
              'observedApp', 'actor', 'from', 'channel', 'physicalEffect')
    return ' '.join(history.encode(row[k]) for k in fields if k in row)


def _episode(seq, obj):
    for key in ('operation', 'activeOperation', 'thoughtId'):
        value = obj.get(key)
        if isinstance(value, str) and value:
            return ('thought:' if key == 'thoughtId' else 'operation:') + value
    return 'event:' + str(seq)


def _family(record):
    """A diversity cue only. Different findings on the same method must be retrievable.

    Exclude predictions, subjective prose, timestamps and exact parameters.
    Store neither a reward nor an inferred classification of task success.
    """
    fields = {k:record[k] for k in ('kind','action','target','confidence','status',
                                    'executed','screenChange') if k in record}
    effect = record.get('physicalEffect')
    if effect:
        fields['endpoint'] = effect['status']
        fields['fields'] = sorted(effect['changes'])
    return hashlib.blake2s(history.encode(fields).encode(), digest_size=12).digest()


def _trace(db, seq, obj):
    """Journal-derived associations, separate from explicit relevance ratings.

    Only an actual lookup receipt can associate a choice with another episode.
    A request, prediction or guessed ID is insufficient. A common goal or
    intention indexes siblings without inferring success or merging episodes.
    """
    def identity(key):
        value = obj.get(key)
        return value if isinstance(value, str) and value else None

    recalled = None
    if obj.get('action') == 'context_lookup' and obj.get('outcome') == 'context recalled':
        receipt = obj.get('feedback')
        if isinstance(receipt, dict) and receipt.get('reference') == obj.get('target'):
            record = receipt.get('record')
            ref = record.get('id') if isinstance(record, dict) else None
            if type(ref) is int and 0 < ref < seq and receipt.get('reference') == f'experience:{ref}':
                if db.execute(f'SELECT 1 FROM {_EVENTS} WHERE seq=?', (ref,)).fetchone():
                    recalled = ref
    db.execute(f'INSERT INTO {_TRACE} VALUES(?,?,?,?,?)',
               (seq, *(identity(k) for k in _IDENTITIES), recalled))


def _index(db, page_size):
    db.execute(f'CREATE TABLE IF NOT EXISTS {_EVENTS}(seq INTEGER PRIMARY KEY, episode TEXT NOT NULL)')
    db.execute(f'CREATE INDEX IF NOT EXISTS resident_spatial_episode ON {_EVENTS}(episode,seq)')
    db.execute(f'''CREATE TABLE IF NOT EXISTS {_BINS}(
        axis INTEGER, seq INTEGER, weight REAL, PRIMARY KEY(axis,seq)) WITHOUT ROWID''')
    db.execute(f'CREATE INDEX IF NOT EXISTS resident_spatial_seq ON {_BINS}(seq)')
    db.execute(f'''CREATE TABLE IF NOT EXISTS {_TERMS}(
        cue TEXT, seq INTEGER, PRIMARY KEY(cue,seq)) WITHOUT ROWID''')
    db.execute(f'CREATE INDEX IF NOT EXISTS resident_spatial_token_seq ON {_TERMS}(seq)')
    db.execute(f'''CREATE TABLE IF NOT EXISTS {_LINKS}(
        cue TEXT, seq INTEGER, value REAL, revision INTEGER, PRIMARY KEY(cue,seq)) WITHOUT ROWID''')
    db.execute(f'CREATE INDEX IF NOT EXISTS resident_spatial_ratings ON {_LINKS}(cue,value,seq)')
    db.execute(f'CREATE INDEX IF NOT EXISTS resident_spatial_link_seq ON {_LINKS}(seq)')
    db.execute(f'''CREATE TABLE IF NOT EXISTS {_TRACE}(
        seq INTEGER PRIMARY KEY, goalId TEXT, intentionId TEXT, thoughtId TEXT, recalled INTEGER)''')
    db.execute(f'CREATE TABLE IF NOT EXISTS {_FAMILIES}(seq INTEGER PRIMARY KEY, family BLOB NOT NULL)')
    for key in (*_IDENTITIES, 'recalled'):
        db.execute(f'CREATE INDEX IF NOT EXISTS spatial_{key} ON {_TRACE}({key},seq) WHERE {key} IS NOT NULL')
    db.execute(f'''CREATE TRIGGER IF NOT EXISTS resident_spatial_trace_remove AFTER DELETE ON {history.TABLE}
        BEGIN
            DELETE FROM {_TRACE} WHERE seq=old.seq;
            UPDATE {_TRACE} SET recalled=NULL WHERE recalled=old.seq;
        END''')
    db.execute(f'''CREATE TRIGGER IF NOT EXISTS resident_spatial_method_remove AFTER DELETE ON {history.TABLE}
        BEGIN DELETE FROM {_FAMILIES} WHERE seq=old.seq; END''')
    db.execute(f'''CREATE TRIGGER IF NOT EXISTS resident_spatial_remove AFTER DELETE ON {history.TABLE}
        BEGIN
            DELETE FROM {_EVENTS} WHERE seq=old.seq;
            DELETE FROM {_TERMS} WHERE seq=old.seq;
            DELETE FROM {_BINS} WHERE seq=old.seq;
            DELETE FROM {_LINKS} WHERE seq=old.seq OR cue='e:' || old.seq;
        END''')
    # Journal sequence numbers are immutable. Derived state can be rebuilt
    # offline from the journal without copying the source text into the index.
    indexed = db.execute(f'SELECT coalesce(max(seq),0) FROM {_EVENTS}').fetchone()[0]
    # Backfill existing indexes incrementally, preserving ratings and their
    # tombstones. Already-indexed episodes stay available during migration.
    through = db.execute(f'SELECT coalesce(max(seq),0) FROM {_TRACE}').fetchone()[0]
    classified = db.execute(f'SELECT coalesce(max(seq),0) FROM {_FAMILIES}').fetchone()[0]
    # Keep the independent migration cursor behind newly indexed receipts
    # when upgrading. A large existing journal must not delay live recall.
    if classified < indexed:
        for seq, body in db.execute(f'''SELECT seq,body FROM {history.TABLE}
                WHERE seq>? AND seq<=? ORDER BY seq LIMIT ?''', (classified, indexed, page_size)):
            db.execute(f'INSERT INTO {_FAMILIES} VALUES(?,?)',
                       (seq, _family(_record(seq, json.loads(body)))))
            classified = seq
    # Bound initial migration work per observation instead of rebuilding the
    # entire journal while holding the world lock. New pages continue in order.
    for seq, body in db.execute(f'SELECT seq,body FROM {history.TABLE} WHERE seq>? ORDER BY seq LIMIT ?',
                                (through, page_size)):
        obj = json.loads(body)
        _trace(db, seq, obj)
        through = seq
        if seq <= indexed:
            continue
        record = _record(seq, obj)
        if classified >= indexed:
            db.execute(f'INSERT INTO {_FAMILIES} VALUES(?,?)', (seq, _family(record)))
        text = _features(record)
        vector = _vector(text)
        db.executemany(f'INSERT INTO {_TERMS} VALUES(?,?)', ((cue, seq) for cue in _cues(text, None)))
        episode = _episode(seq, obj)
        db.execute(f'INSERT INTO {_EVENTS} VALUES(?,?)', (seq, episode))
        # Remember what actually followed a chosen region. This is temporal
        # association only: even failed or unconfirmed operations count once.
        anchor = obj.get('attentionEventId')
        if type(anchor) is int and anchor < seq and db.execute(
                f'SELECT 1 FROM {_EVENTS} WHERE seq=?', (anchor,)).fetchone():
            first = db.execute(f'SELECT min(seq) FROM {_EVENTS} WHERE episode=?', (episode,)).fetchone()[0]
            db.execute(f'INSERT OR IGNORE INTO {_LINKS} VALUES(?,?,1,0)', ('e:' + str(anchor), first))
        db.executemany(f'INSERT INTO {_BINS} VALUES(?,?,?)',
                       ((axis, seq, weight) for axis, weight in vector.items()))
    if db.execute(f'SELECT 1 FROM {history.TABLE} WHERE seq>? LIMIT 1', (through,)).fetchone():
        return through


def _cues(topic, anchor):
    words = sorted(_words(topic))
    result = ['t:' + hashlib.blake2s(w.encode(), digest_size=12).hexdigest() for w in words]
    if anchor:
        result.append('e:' + str(anchor))
    return result


def _coordinates(vector, center):
    # Display only: radial distance is the actual normalized vector distance.
    # Stable axes keep the angle independent of paging and unrelated insertions.
    diff = {k: vector.get(k, 0) - center.get(k, 0) for k in vector.keys() | center.keys()}
    radius = math.sqrt(sum(x*x for x in diff.values())) / 4
    angle = math.atan2(sum(x * math.sin(k) for k, x in diff.items()),
                       sum(x * math.cos(k) for k, x in diff.items()))
    return [round(.5 + radius * f(angle), 5) for f in (math.cos, math.sin)]


def _contrasts(db, matching, args, count):
    """Supplement a full recency page with the latest example of distinct evidence.

    The cue may live on the decision and the evidence on a separate receipt.
    Use the indexed operation bridge, never co-occurrence in a time window.
    """
    rows = db.execute(f'''SELECT max(m.seq) AS latest FROM ({matching}) m
        JOIN {_EVENTS} src ON src.seq=m.seq
        JOIN {_EVENTS} sibling ON sibling.episode=src.episode
        JOIN {_FAMILIES} f ON f.seq=sibling.seq
        GROUP BY f.family ORDER BY latest DESC LIMIT ?''', (*args, count))
    return {seq for seq, in rows}


def _associations(db, seeds, count):
    """One hop from matched episodes. No propagation from hash collisions.

    Store membership rather than a quadratic set of pairwise edges. Join the
    original records even if a delayed receipt was the one that carried an ID.
    """
    shared = {}
    related = {}
    for episode, first, relevance in seeds:
        for *identities, recalled in db.execute(f"""
            SELECT t.goalId,t.intentionId,t.thoughtId,t.recalled FROM {_EVENTS} e
            JOIN {_TRACE} t USING(seq) WHERE e.episode=?""", (episode,)):
            if recalled:
                related[recalled] = max(related.get(recalled, ()), (relevance, first, 'lookup'))
            for field, value in zip(_IDENTITIES, identities):
                if value:
                    key = (field, value)
                    shared[key] = max(shared.get(key, ()), (relevance, first, field))
    for (field, value), origin in shared.items():
        matching = f'SELECT seq FROM {_TRACE} WHERE {field}=?'
        sequences = {seq for seq, in db.execute(matching+' ORDER BY seq DESC LIMIT ?', (value, count))}
        if len(sequences) == count:
            sequences.update(_contrasts(db, matching, (value,), count))
        for seq in sequences:
            related[seq] = max(related.get(seq, ()), origin)
    return related


def _neighbors(db, center, cues, count, anchor=None):
    def ids(sql, *args):
        return {r[0] for r in db.execute(sql + ' LIMIT ?', (*args, count))}

    pool = ids(f'SELECT seq FROM {_EVENTS} ORDER BY seq DESC')
    if anchor:
        pool.add(anchor)
    weights = {}
    total = db.execute(f'SELECT count(*) FROM {_EVENTS}').fetchone()[0]
    for cue in cues:
        if cue.startswith('t:'):
            freq = db.execute(f'SELECT count(*) FROM {_TERMS} WHERE cue=?', (cue,)).fetchone()[0]
            if freq:
                weights[cue] = math.log1p(total / freq)
                matching = f'SELECT seq FROM {_TERMS} WHERE cue=?'
                pool.update(ids(matching+' ORDER BY seq DESC', cue))
                if freq > count:
                    pool.update(_contrasts(db, matching, (cue,), count))
        pool.update(ids(f'SELECT seq FROM {_LINKS} WHERE cue=? AND value>0 ORDER BY value DESC,seq DESC', cue))
    # A selected episode supports neighborhood exploration. For unseen words
    # only, a matching axis is a hash collision. Prefer recent history then.
    if anchor:
        for axis in center:
            pool.update(ids(f'SELECT seq FROM {_BINS} WHERE axis=? ORDER BY seq DESC', axis))

    def groups(sequences):
        return db.execute(f"""
            SELECT e.seq,e.episode,
                   (SELECT min(seq) FROM {_EVENTS} WHERE episode=e.episode),
                   (SELECT max(seq) FROM {_EVENTS} WHERE episode=e.episode)
            FROM json_each(?) c CROSS JOIN {_EVENTS} e ON e.seq=c.value""",
                          (history.encode(sorted(sequences)),))

    episodes = {ep: (first, last) for _, ep, first, last in groups(pool)}
    norm = sum(weights.values()) or 1
    overlap = {}
    if weights:
        for episode, cue in db.execute(f"""
            SELECT DISTINCT e.episode,t.cue FROM json_each(?) c
            CROSS JOIN {_EVENTS} e ON e.episode=c.value
            CROSS JOIN {_TERMS} t ON t.seq=e.seq
            WHERE t.cue IN (SELECT value FROM json_each(?))""",
            (history.encode(sorted(episodes)), history.encode(sorted(weights)))):
            overlap[episode] = overlap.get(episode, 0.) + weights[cue] / norm

    def ratings():
        return dict(db.execute(f"""SELECT l.seq,coalesce(avg(nullif(l.value,0)),0)
            FROM {_LINKS} l WHERE l.cue IN (SELECT value FROM json_each(?))
            AND l.seq IN (SELECT value FROM json_each(?)) GROUP BY l.seq""",
            (history.encode(cues), history.encode([first for first, _ in episodes.values()]))))

    feedback = ratings()
    seeds = []
    for ep, (first, _) in episodes.items():
        relevance = (1. if first == anchor else overlap.get(ep, 0.)) + feedback.get(first, 0.)
        if relevance > 0:
            seeds.append((ep, first, relevance))
    related = _associations(db, seeds, count)
    via = {}
    if related:
        for seq, ep, first, last in groups(related):
            episodes[ep] = (first, last)
            if first != related[seq][1]:
                via[ep] = max(via.get(ep, ()), related[seq])
        feedback = ratings()

    scores = []
    for episode, (first, last) in episodes.items():
        # Leave unused space for new observations instead of filling up a
        # known-topic search with unrelated history. Feedback remains visible
        # for reconsideration. Unfocused and event exploration are still open.
        if weights and not anchor and episode not in overlap and episode not in via and first not in feedback:
            continue
        vector = _episode_vector(db, episode) if center and (weights or anchor) else {}
        similarity = sum(value * vector.get(k, 0) for k, value in center.items())
        direct = overlap.get(episode, 0.)
        reason = None
        # One intervening edge discounts relevance. An explicit rating (even
        # a tombstone) takes precedence over an inferred association.
        if episode in via and first not in feedback:
            relevance, origin, field = via[episode]
            if relevance / 2 > direct:
                direct = relevance / 2
                reason = dict(eventId=origin, via=field)
        scores.append((episode, first, last, direct + feedback.get(first, 0.), similarity, reason))
    scores.sort(key=lambda x: (x[3], x[4], x[2]), reverse=True)
    if not weights and not anchor:
        return scores[:count]
    # Preserve the best embedding match and explicit ratings. Within a
    # topic present contrasting outcomes before repeated examples, without
    # coalescing operations or counting similarity as independent support.
    signatures = {}
    for episode, family in db.execute(f'''SELECT e.episode,f.family
            FROM json_each(?) c CROSS JOIN {_EVENTS} e ON e.episode=c.value
            JOIN {_FAMILIES} f ON e.seq=f.seq''', (history.encode(sorted(episodes)),)):
        signatures.setdefault(episode, set()).add(family)
    seen = {}
    reranked = []
    for score in scores:
        episode, first, _, relevance, *_ = score
        signature = frozenset(signatures.get(episode, ()))
        # A weak overlap on a common word should not outrank all remaining
        # strong matches simply because that method has appeared before.
        if signature and relevance > 0:
            seen[signature] = seen.get(signature, 0) + 1
            if first != anchor and feedback.get(first, 0.) <= 0:
                relevance /= seen[signature]
        reranked.append((relevance, score))
    reranked.sort(key=lambda pair: pair[0], reverse=True)
    return [score for _, score in reranked[:count]]


def _episode_vector(db, episode):
    return _unit(dict(db.execute(f'''SELECT axis,sum(weight) FROM {_EVENTS} e
         JOIN {_BINS} b ON b.seq=e.seq WHERE e.episode=? GROUP BY axis''', (episode,))))


def _region(db, episode, ident, center):
    rows = db.execute(f'''SELECT j.seq,j.body FROM {_EVENTS} e JOIN {history.TABLE} j
         ON j.seq=e.seq WHERE e.episode=? ORDER BY j.seq''', (episode,))
    records = [_record(seq, json.loads(body)) for seq, body in rows]
    return dict(eventId=ident, lookup=f'experience:{ident}', xy=_coordinates(_episode_vector(db, episode), center), records=records)


def _size(obj):
    return len(history.encode(obj).encode())


def _fit_region(region, available):
    """Keep the latest receipt and its exact identity if a long episode spills."""
    if _size(region) <= available:
        return True
    records = region['records']
    region.update(recordCount=len(records), records=[])
    space = available - _size(region)
    if space < 0:
        return False
    for record in reversed(records):
        # Preserve the actual classification, even when verbose endpoint
        # changes and earlier predictions have to stay in the journal.
        if _size(record) + 1 > space:
            record = {k:record[k] for k in ('id', 'kind', 'at', 'operation', 'action', 'status',
                      'executed', 'confidence', 'goalOutcome') if k in record}
        size = _size(record) + 1
        if size > space:
            break
        region['records'].append(record)
        space -= size
    region['records'].reverse()
    return True


def current_cue(context, topic='', goal=None):
    """Use a fresh turn as a local search cue without assigning a new focus.

    Only an ID is projected back into the prompt. A message can prompt recall
    without copying its text into notes, the spatial map or a remote request.
    """
    messages = [m for m in context.get('incomingMessages', []) if isinstance(m, dict)
                and type(m.get('id')) is int and isinstance(m.get('text'), str)]
    if messages:
        latest = max(messages, key=lambda m: m['id'])
        return {'messageId': latest['id'], 'query': latest['text']}
    if topic:
        return topic
    if goal and goal.get('state') == 'active':
        return goal.get('goal') or ''
    return ''


def view(db, mind, topic='', byte_budget=3072):
    """Independent snapshots share resident-authored focus across lanes."""
    pending = _index(db, max(128, byte_budget//16))
    state = mind.get(_STATE, {})
    message = topic if (isinstance(topic, dict) and type(topic.get('messageId')) is int
                        and isinstance(topic.get('query'), str)) else None
    saved = state.get('eventTopic', state.get('topic', ''))
    topic = message['query'] if message else (topic if isinstance(topic, str) and topic else saved)
    # A different cue can temporarily shift attention. It never erases a
    # deliberate focus, nor does an older event pin the new result set.
    anchor = state.get('eventId') if not message and topic == saved else None
    match = db.execute(f'SELECT episode FROM {_EVENTS} WHERE seq=?', (anchor,)).fetchone() if anchor else None
    focus = {'messageId': message['messageId']} if message else {'topic': topic}
    if match:
        focus['eventId'] = anchor
    center = _episode_vector(db, match[0]) if match else _vector(topic)
    regions = []
    view = dict(revision=state.get('revision', 0), focus=focus, regions=regions,
                meaning='Historical associations and linked notes suggest relevance only. '
                        'Predictions and selections are not effects. Use a region lookup for its original record.')
    if pending is not None:
        view['indexedThrough'] = pending
    # Each transmitted region takes at least this many bytes. Candidate count
    # scales with actual context allowance, not a limit on stored experience.
    candidates = _neighbors(db, center, _cues(topic, anchor) or ['unfocused'], max(1, byte_budget//40), anchor)
    if match:
        candidates.insert(0, (match[0], anchor, None, None, None, None))
    seen = set()
    used = _size(view)
    for episode, ident, _, _, _, reason in candidates:
        if episode in seen:
            continue
        seen.add(episode)
        region = _region(db, episode, ident, center)
        if reason:
            region['association'] = reason
        if not region['records']:
            continue
        if not _fit_region(region, byte_budget - used - 1):
            break
        regions.append(region)
        used += _size(region) + 1
        if used >= byte_budget:
            break
    return view


def attach_knowledge(db, view, byte_budget, *, exclude=()):
    """Follow exact episode links back to current notes, never to a stale copy.

    Only the local thinking threads get these references. Revisions and
    archive edits take effect immediately without retraining the spatial index.
    """
    import vault
    seen = set(exclude)
    related = []
    for region in view['regions']:
        ids = [region['eventId'], *(row['id'] for row in region['records'])]
        related.extend((region, row) for row in vault.related_notes(db, ids))
    for region, (ident, title, kind, source, cited) in sorted(related, key=lambda item: not item[1][-1]):
        if ident in seen:
            continue
        # Historical links still permit exploration, but a correction
        # without this citation must not become apparent support.
        note = vault.model_note(dict(kind=kind, source=source))
        entry = dict(reference='memory:'+str(ident), title=title, kind=note['kind'],
                     relation='current citation' if cited else 'related only')
        overhead = 1 if 'linkedKnowledge' in region else _size({'linkedKnowledge':[]}) - 1
        if cited and kind == 'skill':
            body, = db.execute('SELECT body FROM vault_notes WHERE id=?', (ident,)).fetchone()
            if _size(dict(entry, note=body)) + overhead <= byte_budget:
                entry['note'] = body
        size = _size(entry) + overhead
        if size > byte_budget:
            continue
        region.setdefault('linkedKnowledge', []).append(entry)
        seen.add(ident)
        byte_budget -= size


def apply(db, mind, update, observation, thought, now):
    """Merge choices from this exact snapshot. Never interpret action success.

    A chosen transition associates the old cue with its destination. Explicit
    relevance judgments replace those links. A zero judgment forgets a link.
    """
    if not isinstance(update, dict) or not update:
        return False
    snapshot = observation.get('spatialAttention') or {}
    state = mind.get(_STATE, {})
    observed = snapshot.get('revision')
    if type(observed) is not int or observed > state.get('revision', 0):
        return False
    stale = observed != state.get('revision', 0)
    visible = {r['eventId'] for r in snapshot.get('regions', [])}
    def seen(seq):
        return type(seq) is int and seq in visible and db.execute(
            f'SELECT 1 FROM {history.TABLE} WHERE seq=?', (seq,)).fetchone() is not None
    focus = snapshot.get('focus') or {}
    cues = _cues(focus.get('topic', ''), focus.get('eventId')) or ['unfocused']
    if 'messageId' in focus:
        # Omitted correspondence must not teach an association to words the
        # thinking lane never received, or spill over into unfocused recall.
        visible_ids = observation.get('transportObservedMessageIds')
        cues = []
        if visible_ids is None or focus['messageId'] in visible_ids:
            for m in observation.get('incomingMessages', []):
                if m.get('id') == focus['messageId'] and isinstance(m.get('text'), str):
                    cues = _cues(m['text'], None)
                    break
    new = dict(state)
    changes = {}
    if stale:
        # An independent late rating can still teach its original cue. It
        # cannot move a newer focus or roll back a newer rating.
        pass
    elif update.get('clear') is True:
        new.pop('eventId', None)
        new.pop('eventTopic', None)
        new.pop('topic', None)
    elif 'eventId' in update and not seen(update['eventId']):
        return False
    else:
        if isinstance(update.get('topic'), str):
            new['topic'] = update['topic'].strip()
            new.pop('eventId', None)
            new.pop('eventTopic', None)
        if 'eventId' in update:
            seq = update['eventId']
            new['eventId'] = seq
            new['eventTopic'] = new.get('topic', '') if 'topic' in update else focus.get('topic', '')
            if seq != focus.get('eventId'):
                changes[seq] = 1.
    ratings = update.get('feedback')
    if isinstance(ratings, list):
        for rating in ratings:
            if not isinstance(rating, dict) or not seen(rating.get('eventId')):
                continue
            value = rating.get('value')
            if type(value) in (float, int) and -1 <= value <= 1:
                changes[rating['eventId']] = value
    if new == state and not changes:
        return False
    revision = state.get('revision', 0) + 1
    learned = False
    for seq, value in changes.items():
        for cue in cues:
            # Zero is a tombstone preventing older snapshots resurrecting a
            # forgotten association. Never score it as a positive or negative.
            changed = db.execute(f'''INSERT INTO {_LINKS} VALUES(?,?,?,?)
                     ON CONFLICT(cue,seq) DO UPDATE SET value=excluded.value,revision=excluded.revision
                     WHERE revision<=?''', (cue, seq, value, revision, observed))
            learned = learned or changed.rowcount > 0
    if new == state and not learned:
        return False
    new.update(revision=revision, thoughtId=thought, at=now)
    mind[_STATE] = new
    return True
