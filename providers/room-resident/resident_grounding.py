"""One waking decision's wire view. No action policy or persistent state.

The model sees native Room messages once, then sources and an evidence summary.
Historical references only coalesce the same journal event, never similar text
from different operations. The original observations still drive dispatch,
review cursors, context_lookup, sleep and learned knowledge.
"""
from copy import deepcopy
import json


def _pick(record, *fields):
    return {key: record[key] for key in fields if key in record}


def _room(context):
    turns = context.get('roomTurns') or {}
    room = _pick(turns, 'latestOwnerMessageId', 'latestCoachMessageId', 'latestResidentMessageId')
    # Only visible incoming Room turns can be linked. A delivered resident
    # message is evidence of private correspondence, never an incoming turn.
    senders = {}
    for key in ('incomingMessages', 'inputEvents', 'ownerInputHistory', 'conversation', 'roomTurnMessages'):
        for row in context.get(key) or []:
            if isinstance(row, dict) and row.get('channel') == 'room' and type(row.get('id')) is int:
                senders[row['id']] = row.get('from')
    for participant in ('owner', 'coach', 'resident'):
        suffix = participant.title() + 'MessageId'
        ids = [i for i, sender in senders.items() if sender == participant]
        if ids and 'latest' + suffix not in room:
            room['latestVisible' + suffix] = max(ids)
    if senders:
        room['optionalReplyIds'] = sorted(i for i, sender in senders.items() if sender in ('owner', 'coach'))
    receipt = context.get('lastRoomOutcome') or next((
        row['conversationReceipt'] for row in reversed(context.get('actionFeedback') or [])
        if isinstance(row, dict) and row.get('conversationReceipt')), None)
    if receipt:
        room['lastRoomReceipt'] = _pick(receipt, 'action', 'ok', 'messageId', 'replyToMessageIds', 'error')
    return room


def _report(row):
    # Keep explicit null (unknown execution) distinct from false (did not run).
    result = _pick(row, 'goalRevision', 'operation', 'at', 'action', 'target', 'status', 'executed',
                   'confidence', 'effect', 'observationSource', 'observation', 'goalOutcome')
    physical = _pick(row.get('physical') or {}, 'movement', 'contact', 'gripState', 'evidence')
    if physical and row.get('action') != 'phone':
        result['physical'] = physical
    device = row.get('deviceEvidence') or {}
    if device:
        result['deviceEvidence'] = _pick(device, 'status', 'after', 'changed', 'observation', 'observedAt', 'confidence')
    return result


def _delegation(goal):
    result = _pick(goal, 'goal', 'guidance', 'state', 'outcomes')
    if not result:
        return {}
    pending = [goal.get('pendingOperation'), *(goal.get('concurrentOperations') or [])]
    if any(pending):
        result['pending'] = [_report(p) for p in pending if p]
    elif goal.get('inFlight'):
        result['pending'] = [{'operation': goal['inFlight']}]
    # A review moves latest into its last row. A subsequent yield or model
    # report cannot erase the preceding real operation. lastOperation can also
    # describe an entirely different goal after a switch.
    review = (goal.get('review') or {}).get('results') or []
    rows = [r for r in [*review, goal.get('latest')]
            if r and (not r.get('goalId') or r['goalId'] == goal.get('id'))]
    latest = rows[-1] if rows else None
    if latest:
        result['latestReport'] = _report(latest)
    operation = next((r for r in reversed(rows) if r.get('operation')), None)
    fallback = goal.get('lastOperation') or {}
    if not operation and fallback.get('operation') and goal.get('id') and fallback.get('goalId') == goal['id']:
        operation = fallback
    if operation and operation is not latest:
        result['lastOperation'] = _report(operation)
    if goal.get('outcomes') == 0 and not latest and not operation:
        result['evidence'] = 'No outcome reported for this delegation yet.'
    else:
        result['evidence'] = 'Outcomes count reports, including yields. Execution and desired effect are separate.'
    return result


def summary(context):
    """Source-specific evidence near the decision, independent of goal choice."""
    result = {}
    room = _room(context)
    if room:
        result['room'] = room
    focus = (context.get('spatialAttention') or {}).get('focus')
    if focus:
        result['attentionCue'] = focus
    goal = _delegation(context.get('novaGoal') or {})
    if goal:
        result['delegation'] = goal
    ui = context.get('android') or {}
    device = context.get('androidOperation') or {}
    if ui or device:
        phone = _pick(ui, 'package', 'observedAt', 'observationAgeSeconds', 'online', 'sensitive', 'blocked',
                      'capturedAt', 'frameSequence', 'captureState', 'stale')
        if ui.get('stale') or ui.get('blocked') or ui.get('sensitive'):
            # A retained frame identity cannot establish the current foreground.
            if 'package' in phone:
                phone['lastReportedPackage'] = phone.pop('package')
            phone['screenEvidence'] = 'Current screen contents unknown.'
        elif ui.get('focusWindow'):
            phone['focusWindow'] = ui['focusWindow']
        if device.get('activeInput'):
            phone['activeInput'] = _pick(device['activeInput'], 'operation', 'target', 'status')
        if device.get('lastReceipt'):
            phone['lastInputReceipt'] = _pick(device['lastReceipt'], 'operation', 'target', 'status', 'changed')
        result['android'] = phone
    physical = context.get('physicalWork') or {}
    if physical.get('pending') or physical.get('phase') or physical.get('actionInProgress'):
        result['bodySimulationOnly'] = _pick(physical, 'pending', 'phase', 'actionInProgress')
    available = context.get('available') or {}
    channels = {}
    actions = {}
    if 'room_message' in available:
        actions['room_message'] = 'Private Room speech only. Describing an action does not perform it.'
    if 'phone' in available:
        actions['phone'] = 'Android input using an available target.'
    if actions:
        channels['operation.action'] = actions
    if (context.get('sensorimotorRouting') or {}).get('mode') == 'sensenova':
        channels['novaGoal.goal'] = ('Separate field beside operation. Assign a physical or Android outcome '
                                     'to SenseNova. Omit novaGoal to leave its work unchanged.')
    if channels:
        result['channels'] = channels
    if result:
        result['basis'] = ('Use observations and relevant receipts for claims. Plans, predictions and memories '
                           'can be mistaken. Unknown effects can remain uncertain.')
    return result


def _events(context):
    activity = context.get('activityContinuity') or {}
    yield from activity.get('recent') or []
    yield from activity.get('relatedEarlier') or []
    yield from (context.get('criticalEvidence') or {}).get('events') or []
    history = (context.get('experienceReview') or {}).get('history') or {}
    for group in history.get('events') or []:
        if isinstance(group, dict):
            yield from group.get('records') or []
    for region in (context.get('spatialAttention') or {}).get('regions') or []:
        if isinstance(region, dict):
            yield from region.get('records') or []


def _history(context):
    """Expose each prediction once, outside the current observation/result."""
    predictions = context.get('predictions') or {}
    def move(row, key):
        value = row.pop('expectedEffect', None)
        if value:
            ref = next((name for name, text in predictions.items() if value == text), key)
            if ref in predictions and predictions[ref] != value:
                ref = key + '_' + str(len(predictions))
            predictions[ref] = value
            row['predictionOnly'] = 'predictions.' + ref

    move(context.get('novaGoal') or {}, 'novaGoal')
    move((context.get('recentDecisions') or {}).get('last') or {}, 'lastDecision')
    seen = {}
    for row in _events(context):
        if not isinstance(row, dict) or type(row.get('id')) is not int or not row.get('kind'):
            continue
        move(row, 'event' + str(row['id']))
        key = (row['id'], row['kind'])
        previous = seen.get(key)
        if previous is None:
            seen[key] = row
            continue
        if previous is row:
            continue
        # Different projections can contain different facts. Retain every
        # additional field (including provenance) and all conflicting data.
        common = set(previous).intersection(row)
        if all(json.dumps(row[k], sort_keys=True) == json.dumps(previous[k], sort_keys=True) for k in common):
            previous.update(row)
            row.clear()
            row['sameEvent'] = key[0]
    if predictions:
        context['predictions'] = predictions


def project(context, *, summary_only=False, position='last'):
    """Project expanded wire metadata. The optional variants support paired replay."""
    if position not in ('first', 'last'):
        raise ValueError('Evidence position must be first or last')
    if context.get('sleepWindow'):
        return context
    evidence = summary(context)
    if not evidence:
        return context
    data = deepcopy(context)
    data.pop('decisionEvidence', None)
    if not summary_only:
        _history(data)
        # Remove boilerplate from empty optional sections. Preserve actual
        # knowledge, continuity revisions, unresolved questions and receipts.
        for key in ('workingMemory', 'continuity', 'mediaCatalog'):
            page = data.get(key)
            if isinstance(page, dict) and not any(v for k, v in page.items() if k != 'meaning'):
                page.pop('meaning', None)
        if data.get('roomTurns'):
            data['roomTurns']['meaning'] = ('Private Room chronology. Perception is distinct from replying. '
                                            'Messages can be questions, requests or remarks.')
        # Owner turns retain exact native roles and text. Foreground their
        # references ahead of the larger environment and history payload.
        front = {key: data.pop(key) for key in ('incomingMessages', 'roomTurns', 'roomCorrespondence',
                                               'ownerRequests', 'predictions') if key in data}
        data = {**front, **data}
    result = {'decisionEvidence': evidence}
    wire = {**result, **data} if position == 'first' else {**data, **result}
    if 'freshEvidence' in wire:
        wire['freshEvidence'] = wire.pop('freshEvidence')
    return wire
