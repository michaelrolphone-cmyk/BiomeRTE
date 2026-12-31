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
    return source_events(observation)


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

    # Preserve all actual unlinked incoming records, even if perceived,
    # and all resident-selected turn references. Only transport budgeting may
    # omit detail; explicit exact lookup can recover it.
    import resident_room_receipts as receipts
    retained={};perceptions={}
    links=receipts.reply_index(db)
    for row,perception in receipts.incoming(db):
        mid=row[0];entry=records.get(str(mid),{});replies=links.get(mid,[])
        if not replies or entry.get('state') in ('open','deferred') or question(str(mid)):
            if mid not in visible:
                observation['roomTurnMessages'].append(dict(id=mid,**{'from':row[1]},text=row[2],time=row[3],photo=bool(row[4]),**receipts.incoming_metadata(row[1],replies,perception)))
                visible[mid]={'from':row[1]}
        if mid in visible:perceptions[mid]=perception
        retained[str(mid)]=replies
    turns['replyReceipts']={i:r for i,r in retained.items() if r}
    turns['unlinkedIncomingIds']=[int(i) for i,r in retained.items() if not r]
    threads = []
    for mid, message in sorted(visible.items()):
        entry = records.get(str(mid), {})
        item = {'messageId': mid, 'from': message['from'],
                **(perceptions.get(mid) or receipts.perceived_state(db,mid)),
                'state': entry.get('state', 'unmarked'), 'revision': entry.get('revision', 0)}
        if question(str(mid)):
            item['interpretedAs'] = 'question'
        replies = retained.get(str(mid),[])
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


def eligible_reply_ids(observation):
    """Exact observed incoming owner/coach identities accepted by reply_ids."""
    return sorted(_visible(observation))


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
    import resident_room_receipts as receipts
    visible = _visible(observation)
    observed=(observation.get('roomTurns') or {}).get('replyReceipts',{})
    for mid in ids:
        row=db.execute('SELECT sender FROM messages WHERE id=?',(mid,)).fetchone()
        if not row or mid not in visible or row[0] not in ('owner','coach') or row[0]!=visible[mid]['from']:
            return 'The referenced Room message or its sender has changed'
        if set(receipts.outbound_ids(db,mid))-set(observed.get(str(mid),[])):
            return 'Another thought actually delivered a reply to this same observed turn'
    return None


def delivered(mind, ids, message_id):
    """Link a committed resident row once. A later observation may add follow-ups."""
    for mid in ids:
        replies = mind.get('roomThreads', {}).get(str(mid), {}).get('replyIds', [])
        if message_id not in replies:
            _change(mind, mid, 'replied').setdefault('replyIds', []).append(message_id)
