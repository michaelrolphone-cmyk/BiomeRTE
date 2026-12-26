"""Resident-selected conversational context, independent of action goals.

The message table owns authorship, content and delivery IDs. The read watermark
records perception. Only Sophia can mark a turn for attention or link a reply.
Callers hold the world lock and persist the mind with the matching SQLite write.
"""
from resident_working_memory import source_events


_STATES = ('open', 'deferred', 'resolved')


def schema():
    return {
        'type': 'array',
        'description': ('Optional personal conversation notes about visible Room messages. '
                        'Keep open, defer, resolve without replying, or reopen. '
                        'This neither sends a reply nor changes a goal.'),
        'items': {
            'type': 'object', 'additionalProperties': False,
            'properties': {
                'messageId': {'type': 'integer', 'minimum': 1},
                'state': {'type': 'string', 'enum': list(_STATES)},
            },
            'required': ['messageId', 'state'],
        },
    }


def _visible(observation):
    # Match the conversation window passed to resident_context. Other sources,
    # including new messages and recalled turns, carry their own actual IDs.
    return source_events(dict(observation, conversation=(observation.get('conversation') or [])[-6:]))


def project(db, mind, observation):
    """Enrich the existing chronology without making old messages new again."""
    turns = observation['roomTurns']
    records = mind.get('roomThreads', {})
    visible = _visible(observation)
    interpretations = mind.get('workingMemory', {}).get('inputs', {})

    # Only consult interpretations for turns indexed since this feature was
    # installed. The normal working-memory merge owns competing interpretations.
    # No old questions are bulk imported and a later reinterpretation can stand.
    def question(key):
        return (records.get(key, {}).get('question') and
                interpretations.get(key, {}).get('kind', 'question') == 'question')

    # Rotate a small page through the existing message serializer. Never copy
    # transcripts into the resident's state.
    older = sorted(int(key) for key, entry in records.items()
                   if (entry['state'] in ('open', 'deferred') or question(key))
                   and int(key) not in visible)
    if older:
        after = mind.get('roomRecallAfter', 0)
        page = ([i for i in older if i > after] + [i for i in older if i <= after])[:2]
        if len(older) > len(page):
            # Private snapshot metadata. Advance only after a successful thought.
            observation['_roomRecall'] = (after, page[-1])
            turns['otherRetainedCount'] = len(older) - len(page)
        for mid in page:
            row = db.execute("SELECT sender,body,stamp,photo FROM messages "
                             "WHERE id=? AND sender IN ('owner','coach')", (mid,)).fetchone()
            if row:
                observation['roomTurnMessages'].append({
                    'id': mid, 'from': row[0], 'text': row[1], 'time': row[2], 'photo': bool(row[3])})
                visible[mid] = {'from': row[0]}

    threads = []
    for mid, message in sorted(visible.items()):
        entry = records.get(str(mid), {})
        item = {'messageId': mid, 'from': message['from'],
                'perceived': mid <= turns.get('perceivedThroughId', 0),
                'state': entry.get('state', 'unmarked'), 'revision': entry.get('revision', 0)}
        if question(str(mid)):
            item['interpretedAs'] = 'question'
        replies = entry.get('replyIds', [])
        if replies:
            item.update(lastReplyId=replies[-1], replyCount=len(replies))
        threads.append(item)
    if threads:
        turns['threads'] = threads
        turns['threadMeaning'] = ('Unmarked implies no obligation. Reply IDs are actual Room '
                                  'messages you linked to a turn. Follow-ups are possible.')


def _versions(observation):
    return {item['messageId']: item['revision']
            for item in observation.get('roomTurns', {}).get('threads', [])}


def _change(mind, mid, state):
    entry = mind.setdefault('roomThreads', {}).setdefault(str(mid), {})
    entry.pop('question', None)
    entry.update(state=state, revision=entry.get('revision', 0) + 1)
    return entry


def apply(mind, decision, observation):
    """Apply optional notes to the versions this thought actually observed."""
    recall = observation.get('_roomRecall')
    if recall and mind.get('roomRecallAfter', 0) == recall[0]:
        mind['roomRecallAfter'] = recall[1]

    updates = decision.pop('turnUpdates', None)
    interpretations = decision.get('inputInterpretations')
    if not updates and not interpretations:
        return
    visible = _visible(observation)
    # Copy only the ID of a question Sophia noticed in the actual snapshot.
    # Seeing the question does not close, reopen or change the revision of a
    # turn. A simultaneous reply can still commit against its own observation.
    if isinstance(interpretations, list):
        for item in interpretations:
            if not isinstance(item, dict) or item.get('kind') != 'question':
                continue
            mid, meaning = item.get('messageId'), item.get('meaning')
            if type(mid) is int and mid in visible and isinstance(meaning, str) and meaning.strip():
                mind.setdefault('roomThreads', {}).setdefault(str(mid), {'state': 'unmarked', 'question': True})
    if not isinstance(updates, list) or not updates:
        return
    versions = _versions(observation)
    linked = decision.get('replyToMessageIds') if decision.get('action') in ('room_message', 'text') else None
    for update in updates:
        if not isinstance(update, dict):
            continue
        mid, state = update.get('messageId'), update.get('state')
        if type(mid) is not int or mid not in visible or state not in _STATES:
            continue
        if isinstance(linked, list) and mid in linked:
            # Delivery will record this turn only if the message is committed.
            continue
        entry = mind.get('roomThreads', {}).get(str(mid), {})
        if entry.get('revision', 0) == versions.get(mid, 0) and entry.get('state') != state:
            _change(mind, mid, state)


def reply_ids(observation, requested):
    """Unlinked speech is valid. Never silently retarget an explicit reply."""
    if requested is None:
        return []
    visible = _visible(observation)
    if not isinstance(requested, list) or any(
            type(mid) is not int or mid not in visible for mid in requested):
        raise ValueError('Reply links must refer to observed incoming Room messages')
    return sorted(set(requested))


def conflict(db, mind, observation, ids):
    """Check only the turns referenced by this reply, under the writer lock."""
    versions = _versions(observation)
    visible = _visible(observation)
    for mid in ids:
        row = db.execute('SELECT sender FROM messages WHERE id=?', (mid,)).fetchone()
        if not row or mid not in visible or row[0] != visible[mid]['from']:
            return 'The referenced Room message or its sender has changed'
        entry = mind.get('roomThreads', {}).get(str(mid), {})
        if entry.get('revision', 0) != versions.get(mid, 0):
            return 'This Room turn has changed since you observed it. Its latest state is available.'
    return None


def delivered(mind, ids, message_id):
    """Link a committed resident row once. A later observation may add follow-ups."""
    for mid in ids:
        replies = mind.get('roomThreads', {}).get(str(mid), {}).get('replyIds', [])
        if message_id not in replies:
            _change(mind, mid, 'replied').setdefault('replyIds', []).append(message_id)
