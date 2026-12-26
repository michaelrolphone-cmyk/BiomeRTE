"""Resident-directed, local attention over the real experience journal.

Signed feature hashing gives a sparse 128-dimensional first representation,
not a pretrained language encoder. Selections learn cue -> episode associations.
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
    for name in (_LINKS, _TERMS, _BINS, _EVENTS):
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
            'observation', 'confidence', 'observedApp')
    item = {k: row[k] for k in keys if isinstance(row.get(k), (str, int, float))}
    for k in ('source', 'from', 'actor', 'actorId', 'messageId', 'channel', 'goalId', 'goalRevision', 'attentionEventId'):
        if isinstance(event.get(k), (str, int, float)):
            item[k] = event[k]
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
    db.execute(f'''CREATE TRIGGER IF NOT EXISTS resident_spatial_remove AFTER DELETE ON {history.TABLE}
        BEGIN
            DELETE FROM {_EVENTS} WHERE seq=old.seq;
            DELETE FROM {_TERMS} WHERE seq=old.seq;
            DELETE FROM {_BINS} WHERE seq=old.seq;
            DELETE FROM {_LINKS} WHERE seq=old.seq OR cue='e:' || old.seq;
        END''')
    # Journal sequence numbers are immutable. Derived state can be rebuilt
    # offline from the journal without copying the source text into the index.
    through = db.execute(f'SELECT coalesce(max(seq),0) FROM {_EVENTS}').fetchone()[0]
    # Bound initial migration work per observation instead of rebuilding the
    # entire journal while holding the world lock. New pages continue in order.
    for seq, body in db.execute(f'SELECT seq,body FROM {history.TABLE} WHERE seq>? ORDER BY seq LIMIT ?',
                                (through, page_size)):
        obj = json.loads(body)
        text = _features(_record(seq, obj))
        vector = _vector(text)
        through = seq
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


def _neighbors(db, center, cues, count):
    # Shortlist by postings (including exact token fingerprints to resolve
    # hash collisions) and learned links. Each indexed range contributes its
    # own candidates, so a frequent action cannot crowd out a rare subject.
    def ids(sql, *args):
        return {r[0] for r in db.execute(sql + ' LIMIT ?', (*args, count))}

    pool = ids(f'SELECT seq FROM {_EVENTS} ORDER BY seq DESC')
    for cue in cues:
        pool.update(ids(f'SELECT seq FROM {_TERMS} WHERE cue=? ORDER BY seq DESC', cue))
        pool.update(ids(f'SELECT seq FROM {_LINKS} WHERE cue=? AND value>0 ORDER BY value DESC,seq DESC', cue))
    for axis in center:
        pool.update(ids(f'SELECT seq FROM {_BINS} WHERE axis=? ORDER BY seq DESC', axis))

    # Resolve full operations only for shortlisted items. The first seq is
    # the persistent region ID even when later receipts add new observations.
    groups = {}
    for episode, first, last in db.execute(f"""
        SELECT DISTINCT e.episode,
               (SELECT min(seq) FROM {_EVENTS} WHERE episode=e.episode),
               (SELECT max(seq) FROM {_EVENTS} WHERE episode=e.episode)
        FROM json_each(?) c CROSS JOIN {_EVENTS} e ON e.seq=c.value""", (history.encode(sorted(pool)),)):
        groups[episode] = (first, last)
    ratings = dict(db.execute(f"""SELECT l.seq,avg(l.value)
        FROM json_each(?) q CROSS JOIN json_each(?) c CROSS JOIN {_LINKS} l
        ON l.cue=q.value AND l.seq=c.value WHERE l.value!=0 GROUP BY l.seq""",
        (history.encode(cues), history.encode([first for first, last in groups.values()]))))
    scores = []
    for episode, (first, last) in groups.items():
        vector = _episode_vector(db, episode) if center else {}
        similarity = sum(value * vector.get(k, 0) for k, value in center.items())
        scores.append((episode, first, last, similarity + ratings.get(first, 0)))
    scores.sort(key=lambda x: (x[3], x[2]), reverse=True)
    return scores[:count]


def _episode_vector(db, episode):
    return _unit(dict(db.execute(f'''SELECT axis,sum(weight) FROM {_EVENTS} e
         JOIN {_BINS} b ON b.seq=e.seq WHERE e.episode=? GROUP BY axis''', (episode,))))


def _region(db, episode, ident, center):
    rows = db.execute(f'''SELECT j.seq,j.body FROM {_EVENTS} e JOIN {history.TABLE} j
         ON j.seq=e.seq WHERE e.episode=? ORDER BY j.seq''', (episode,))
    records = [_record(seq, json.loads(body)) for seq, body in rows]
    return dict(eventId=ident, xy=_coordinates(_episode_vector(db, episode), center), records=records)


def _size(obj):
    return len(history.encode(obj).encode())


def view(db, mind, topic='', byte_budget=3072):
    """Independent snapshots share resident-authored focus across lanes."""
    pending = _index(db, max(128, byte_budget//16))
    state = mind.get(_STATE, {})
    topic = state.get('topic') or (topic if isinstance(topic, str) else '')
    anchor = state.get('eventId')
    match = db.execute(f'SELECT episode FROM {_EVENTS} WHERE seq=?', (anchor,)).fetchone() if anchor else None
    focus = {'topic': topic}
    if match:
        focus['eventId'] = anchor
    center = _episode_vector(db, match[0]) if match else _vector(topic)
    regions = []
    view = dict(revision=state.get('revision', 0), focus=focus, regions=regions,
                meaning='Local episode neighborhoods. Positions approximate. IDs bind records. '
                        'Use context_lookup experience:<id> for originals. Similarity implies no obligation.')
    if pending is not None:
        view['indexedThrough'] = pending
    # Each transmitted region takes at least this many bytes. Candidate count
    # scales with actual context allowance, not a limit on stored experience.
    candidates = _neighbors(db, center, _cues(topic, anchor) or ['unfocused'], max(1, byte_budget//40))
    if match:
        candidates.insert(0, (match[0], anchor, None, None))
    seen = set()
    used = _size(view)
    for episode, ident, _, _ in candidates:
        if episode in seen:
            continue
        seen.add(episode)
        region = _region(db, episode, ident, center)
        if not region['records']:
            continue
        if used + _size(region) + 1 > byte_budget:
            if regions:
                break
            # Oversized episodes remain accessible by immutable event ID.
            region['recordCount'] = len(region['records'])
            region['records'] = [{k: r[k] for k in ('id', 'kind', 'operation') if k in r}
                                 for r in region['records']]
            if used + _size(region) + 1 > byte_budget:
                region['records'] = []
        regions.append(region)
        used += _size(region) + 1
        if used >= byte_budget:
            break
    return view


def attach_knowledge(db, view, byte_budget):
    """Follow exact episode links back to current notes, never to a stale copy.

    Only the local thinking threads get these references. Revisions and
    archive edits take effect immediately without retraining the spatial index.
    """
    for region in view['regions']:
        ids = [row['id'] for row in region['records']] or [region['eventId']]
        rows = db.execute('''SELECT DISTINCT n.id,n.title,n.kind
            FROM json_each(?) src JOIN resident_experience_skill_links l ON l.event_id=src.value
            JOIN vault_notes n ON n.id=l.note_id WHERE n.archived=0 ORDER BY n.id''',
            (history.encode(ids),))
        for ident, title, kind in rows:
            entry = dict(reference='memory:'+str(ident), title=title, kind=kind)
            size = _size(entry)+1
            if size > byte_budget:
                continue
            region.setdefault('linkedKnowledge', []).append(entry)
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
    new = dict(state)
    changes = {}
    if stale:
        # An independent late rating can still teach its original cue. It
        # cannot move a newer focus or roll back a newer rating.
        pass
    elif update.get('clear') is True:
        new.pop('eventId', None)
        new.pop('topic', None)
    elif 'eventId' in update and not seen(update['eventId']):
        return False
    else:
        if isinstance(update.get('topic'), str):
            new['topic'] = update['topic'].strip()
            new.pop('eventId', None)
        if 'eventId' in update:
            seq = update['eventId']
            new['eventId'] = seq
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
