"""One waking decision's wire view. No action policy or persistent state.

The model sees native Room messages once, then sources and an evidence summary.
Historical references only coalesce the same journal event, never similar text
from different operations. The original observations still drive dispatch,
review cursors, context_lookup, sleep and learned knowledge.
"""
from copy import deepcopy
import json
import hashlib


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
        from resident_working_memory import source_events
        room['optionalReplyIds'] = sorted(senders.keys() & source_events(context).keys())
        replies=turns.get('replyReceipts') or {}
        room['repliedInputIds']=[i for i in room['optionalReplyIds'] if replies.get(str(i),replies.get(i))]
        room['newIncomingIds']=sorted({r['id'] for key in ('incomingMessages',)
                                      for r in context.get(key) or [] if isinstance(r,dict) and type(r.get('id')) is int
                                      and r['id'] in room['optionalReplyIds']})
    receipt = context.get('lastRoomOutcome') or next((
        row['conversationReceipt'] for row in reversed(context.get('actionFeedback') or [])
        if isinstance(row, dict) and row.get('conversationReceipt')), None)
    if receipt:
        room['lastRoomReceipt'] = _pick(receipt, 'action', 'ok', 'messageId', 'replyToMessageIds', 'error')
    return room


def _report(row):
    # Keep explicit null (unknown execution) distinct from false (did not run).
    result = _pick(row, 'goalId', 'goalRevision', 'operation', 'at', 'action', 'target', 'status', 'executed',
                   'confidence', 'effect', 'observationSource', 'observation', 'goalOutcome', 'ordinal',
                   'fieldResult', 'receiptAt', 'observedAt', 'intentionId', 'milestoneId', 'planVersion', 'objective')
    if result.get('observationSource') == 'model selection report':
        result.pop('observation', None)
    physical = _pick(row.get('physical') or {}, 'movement', 'contact', 'gripState', 'evidence')
    if physical and row.get('action') != 'phone':
        result['physical'] = physical
    device = row.get('deviceEvidence') or {}
    if device:
        result['deviceEvidence'] = deepcopy(device)
    return result


def _delegation(goal):
    if not goal.get('id') and 'goal' not in goal and 'state' not in goal:
        return {}
    result = _pick(goal, 'id', 'revision', 'state', 'outcomes')

    def current(row):
        # Revisions can change the objective in place. Older receipts still
        # belong in the historical review, never in this revision's evidence.
        return (row and (not row.get('goalId') or row['goalId'] == goal.get('id'))
                and (row.get('goalRevision') is None or goal.get('revision') is None
                     or row['goalRevision'] == goal['revision']))
    if 'goal' in goal:
        # Retain one exact instruction. The native model copied a bare field
        # path as a replacement goal. A structured reference distinguishes the
        # location of the text from the literal text that a worker can execute.
        result['instructionReference'] = ['novaGoal', 'goal']
        result['goalMeaning'] = 'Last issued desired outcome, not a current observation.'
    if not result:
        return {}
    if goal.get('state') == 'yielded':
        result['executionState'] = 'Yielded. Resuming requires an active state edit.'
    pending = [goal.get('pendingOperation'), *(goal.get('concurrentOperations') or [])]
    if any(pending):
        result['pending'] = []
        for p in pending:
            if not p:
                continue
            report = _report(p)
            if not current(p):
                report['operationScope'] = 'different goal or revision'
            elif p.get('goalRevision') is None:
                report['operationScope'] = 'revision unknown'
            result['pending'].append(report)
    elif goal.get('inFlight'):
        result['pending'] = [{'operation': goal['inFlight']}]
    # A review moves latest into its last row. A subsequent yield or model
    # report cannot erase the preceding real operation. lastOperation can also
    # describe an entirely different goal after a switch.
    review = (goal.get('review') or {}).get('results') or []
    rows = [r for r in [*review, goal.get('latest')]
            if current(r)]
    latest = rows[-1] if rows else None
    if latest:
        result['latestReport'] = _report(latest)
        if not latest.get('operation'):
            result['reportOnly'] = 'Selection or yield. No operation attributed to this report.'
    operation = next((r for r in reversed(rows) if r.get('operation')), None)
    fallback = goal.get('lastOperation') or {}
    if not operation and current(fallback) and fallback.get('operation') and goal.get('id') and fallback.get('goalId') == goal['id']:
        operation = fallback
    if operation and operation is not latest:
        result['lastOperation'] = _report(operation)
    elif not operation:
        # Retain evidence for the larger undertaking, without using it as
        # the delivery state of the replacement objective. A legacy row with
        # no goal ID needs the exact operation in this goal's own batch.
        previous = next((r for r in reversed([fallback, *review, goal.get('latest')])
                         if r and r.get('operation') and type(r.get('goalRevision')) is int
                         and type(goal.get('revision')) is int and r['goalRevision'] < goal['revision']
                         and (r.get('goalId') == goal.get('id') if r is fallback
                              else r.get('goalId') in (None, goal.get('id')))), None)
        if previous and goal.get('id'):
            result['lastOperation'] = _report(previous)
            result['operationScope'] = 'earlier revision'
    if operation and goal.get('revision') is not None and operation.get('goalRevision') is None:
        result['operationScope'] = 'revision unknown'
    if not latest and not operation and (review or goal.get('latest') or fallback):
        result['evidence'] = 'No matching current revision result in this excerpt. Earlier receipts remain historical.'
    elif goal.get('outcomes') == 0 and not latest and not operation:
        result['evidence'] = 'No outcome reported for this delegation yet.'
    else:
        result['evidence'] = 'Outcomes count reports, including yields. Execution and desired effect are separate.'
    return result


def current_device(ui):
    return not (ui.get('stale') or ui.get('blocked') or ui.get('sensitive') or ui.get('online') is False
                or ui.get('captureState') in ('retained', 'stale', 'unavailable', 'protected', 'failed', 'transition', 'locked'))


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
    alternative=(context.get('recentDecisions') or {}).get('unappliedDelegation')
    if isinstance(alternative,dict) and alternative.get('executed') is False and goal:
        from resident_reconcile import goal_identity
        if alternative.get('currentGoal')==goal_identity(context.get('novaGoal')):
            result['unappliedDelegation']=deepcopy(alternative)
    ui = context.get('android') or {}
    device = context.get('androidOperation') or {}
    if ui or device:
        phone = _pick(ui, 'package', 'observedAt', 'observationAgeSeconds', 'online', 'sensitive', 'blocked',
                      'capturedAt', 'frameSequence', 'captureState', 'stale')
        if not current_device(ui):
            # A retained frame identity cannot establish the current foreground.
            if 'package' in phone:
                phone['lastReportedPackage'] = phone.pop('package')
            visual=context.get('androidImageEvidence') or {}
            from owner_android_display import explicitly_protected
            if (visual.get('attached') is True and visual.get('status')=='current-unpaired-visual'
                    and visual.get('paired') is False and visual.get('targetAuthority') is False
                    and visual.get('osProtectionChecked') is True and not explicitly_protected(ui)):
                phone['visualObservation'] = _pick(visual,'source','capturedAt','ageSeconds','foregroundHint',
                    'foregroundObservedAt','frameSequence','screenSize','paired','targetAuthority')
                phone['screenEvidence'] = 'Current independent actual display attached. Native control identity and action applicability remain unverified.'
                phone['imageAttached']=True
                phone['controlEvidence']='No paired native controls; visual pixels are not input coordinates or an action receipt.'
            else:
                phone['screenEvidence'] = 'Current screen contents unknown.'
        else:
            if ui.get('focusWindow'):
                phone['focusWindow'] = ui['focusWindow']
            for key in ('foregroundAppIdentity','resumedAppIdentity','appIdentitiesObservedAt'):
                if key in ui:phone[key]=deepcopy(ui[key])
            if 'nodes' in ui:
                phone['displayedNodeCount'] = len(ui['nodes'] or [])
                phone['knownInteractiveNodeIndices'] = [
                    i for i, node in enumerate(ui['nodes'] or []) if isinstance(node, dict)
                    and (node.get('clickable') is True or node.get('editable') is True)]
            if isinstance(ui.get('nodesTotal'),int):
                phone['totalObservedNodes']=ui['nodesTotal']
            elif isinstance(ui.get('nodes'),list):
                phone['totalObservedNodes']=len(ui['nodes'])
            selected=list(dict.fromkeys(n['label'] for n in ui.get('nodes') or []
                if isinstance(n,dict) and not n.get('editable') and n.get('selected') is True and isinstance(n.get('label'),str) and n['label']))
            overview=ui.get('nodeLabelOverview') or {}
            selected=list(dict.fromkeys([*selected,*[x for x in overview.get('selectedLabels',[]) if isinstance(x,str) and x]]))
            if selected:
                phone['observedSelectedLabels']=selected
            editor=context.get('androidEditor') or {}
            if editor.get('foregroundPackage')==ui.get('package') and ui.get('package') and 'focusedEditor' in editor:
                focused=editor['focusedEditor']
                if isinstance(focused,dict):
                    phone['observedFocusedEditor']=_pick(focused,'state','hint','showingHint','textUnits','focused')
                    phone['editorEvidence']='Measured editor state; a hint is not the entered value.'
                elif focused is None:
                    phone['observedFocusedEditor']=None
            phone['basis'] = ('Indices refer to android.nodes. Only explicit interactive flags are counted. A message about a control '
                              'is speech, not the control. Inventory lists installations only.')
            if ui.get('appIdentities') or ui.get('foregroundAppIdentity'):
                phone['basis']+=' PackageManager app labels identify packages, not screen branding or proof of a usable app.'
            if 'androidImageEvidence' in context:
                phone['imageAttached'] = (context.get('androidImageEvidence') or {}).get('attached') is True
            if (not phone.get('imageAttached') and not ui.get('nodes')
                    and not (context.get('fieldRequest') or {}).get('context')):
                if phone.get('observedSelectedLabels') or isinstance(phone.get('observedFocusedEditor'),dict):
                    phone['controlEvidence'] = 'Current measured selection/editor evidence is available; full appearance and target coordinates are unknown.'
                else:
                    phone['controlEvidence'] = 'No current control details supplied. Appearance and coordinates are unknown.'
            if context.get('displayedWording'):
                phone['textOverlapReference'] = 'displayedWording'
            if context.get('roomScreenEvidence'):
                phone['correspondenceReference']='roomScreenEvidence'
        if device.get('activeInput'):
            phone['activeInput'] = _pick(device['activeInput'], 'operation', 'target', 'status')
        if device.get('lastReceipt'):
            phone['lastInputReceipt'] = _pick(device['lastReceipt'], 'operation', 'target', 'status', 'changed',
                                              'receiptAt', 'observedAt')
            phone['lastInputReceipt']['reference'] = 'androidOperation.lastReceipt'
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
    if 'delegate' in available:
        actions['delegate'] = 'Issue or change the independent SenseNova goal with operation.delegation. Goal acceptance is not execution; inspect actual physical/Android effects later.'
    if actions:
        channels['operation.action'] = actions
    if (context.get('sensorimotorRouting') or {}).get('mode') == 'sensenova':
        channels['novaGoal'] = ('Optional edit alongside another action. To keep the existing goal, '
                                 'omit the goal field or explicitly revise using its current goalId. '
                                'For a new intermediate outcome, edit objective/guidance. Replace only for a distinct undertaking; '
                                'goal wording is a literal instruction to SenseNova.')
    if channels:
        result['channels'] = channels
    if result:
        result['basis'] = ('Use current measurements for present state. Repetition is one claim. '
                           'Compare observed effects to the purpose and revise unsupported premises.')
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


def _hypothesis_fields(row):
    """Remove only authored conjecture from a historical event's wire copy.

    Receipts, parameters, confidence, measured geometry, actual correspondence,
    and references remain. The original event is unchanged in local history.
    """
    omitted = False
    for k in ('expectedEffect', 'predictionOnly', 'originalIntent', 'intent'):
        if k in row:
            omitted = True
            row.pop(k)
    if omitted and type(row.get('id')) is int:
        row['hypothesisReference'] = 'experience:' + str(row['id'])


def _separate_foreign_operations(context, goal):
    """Keep exact older-goal records out of the current delegation's receipt fields.

    resident_nova.view may fill lastOperation from resident_progress, even
    when the current delegation dispatched nothing. Explicitly different
    goal identity is a historical association, never current execution.
    Preserve all measured data, including device/geometry observations,
    parameters and review identity, without inventing an attribution.
    """
    history = context.get('crossDelegationHistory') or {}
    last = goal.get('lastOperation')
    if isinstance(last, dict) and last.get('operation'):
        own_id, origin_id = goal.get('id'), last.get('goalId')
        different = own_id is not None and origin_id is not None and own_id != origin_id
        # A matching revision number is not an operation identity. The global
        # lastMotorResult fallback may lack goalId. Only an actual matching
        # operation in this goal's own report batch independently identifies
        # such a legacy record; an explicit different ID cannot establish it.
        batches = [*((goal.get('review') or {}).get('results') or []), goal.get('latest')]
        matching = [r for r in batches if isinstance(r, dict) and r.get('operation') == last['operation']]
        identified_in_batch = bool(matching) and all(
            r.get('goalId') is None or (own_id is not None and r['goalId'] == own_id)
            for r in matching)
        unidentified = origin_id is None and not identified_in_batch
        if different or unidentified:
            history['lastOperation'] = goal.pop('lastOperation')
            history['operationRelation'] = 'different delegation identity' if different else 'operation identity not established for this delegation'
            goal['otherOperationReference'] = 'crossDelegationHistory.lastOperation'
    method = goal.get('method')
    if isinstance(method, dict) and (method.get('spansGoals') is True or 'lastOperation' in history):
        history['method'] = goal.pop('method')
        goal['otherMethodReference'] = 'crossDelegationHistory.method'
    rejected = goal.get('lastRejectedChoice')
    if isinstance(rejected, dict) and rejected.get('goalId') and goal.get('id') and rejected['goalId'] != goal['id']:
        history['lastRejectedChoice'] = goal.pop('lastRejectedChoice')
        goal['otherRejectedChoiceReference'] = 'crossDelegationHistory.lastRejectedChoice'
        selection = goal.get('selectionMethod')
        if isinstance(selection, dict):
            history['selectionMethod'] = goal.pop('selectionMethod')
    if history:
        history['meaning'] = ('Actual records associated with earlier or unconfirmed delegation identities. '
                              'These are historical facts at their recorded times, not current goal progress '
                              'or current device/room state. Method totals are not this goal’s execution count.')
        context['crossDelegationHistory'] = history


def _authored_report(row):
    """Keep selection status, with the original explanation in the journal."""
    if row.get('observationSource') == 'model selection report' and 'observation' in row:
        row.pop('observation')
        if row.get('goalId'):
            row['contextLookupId'] = 'goal:' + row['goalId'] + ':0'


def _historical_record(row):
    _hypothesis_fields(row)
    _authored_report(row)
    # The same thought can be copied into the action ring, critical review,
    # spatial neighbours and a deep page. None is an independent observer.
    if row.get('kind') == 'critical assessment' or row.get('confidence') == 'resident interpretation':
        row.pop('observation', None)
        row['confidence'] = 'resident interpretation'
        if type(row.get('id')) is int:
            row['contextLookupId'] = 'experience:' + str(row['id'])
    if row.get('kind') == 'resident physical goal':
        for field in ('reason', 'guidance'):
            row.pop(field, None)
    if row.get('kind') == 'retained episode' and type(row.get('noteId')) is int:
        row.pop('observation', None)  # legacy episode prose, not a sensor
        row['contextLookupId'] = 'memory:' + str(row['noteId'])
        row['confidence'] = 'historical note, not a new observation'


def _recollections(context, goal):
    # Operate on typed fields only. Never scan prose for tasks, beliefs or
    # forbidden words. A deliberate lookup returns the original, including
    # the exact wording needed to understand or correct an earlier mistake.
    for row in context.get('actionFeedback') or []:
        if isinstance(row, dict):
            _historical_record(row)
    review = context.get('experienceReview') or {}
    for collection in (context.get('memories'), review.get('episodes')):
        for note in collection or []:
            if not isinstance(note, dict):
                continue
            if note.get('source') == 'resident reflection' and type(note.get('id')) is int:
                note.pop('note', None)
                note.update(contextLookupId='memory:' + str(note['id']), contentOmitted=True)
    for row in [goal.get('latest'), goal.get('lastOperation'), goal.get('lastRejectedChoice'),
                (goal.get('priorWork') or {}).get('latest'), *((goal.get('review') or {}).get('results') or [])]:
        if isinstance(row, dict):
            _authored_report(row)
    # Older readings of a message stay available by reference. Keep current
    # understanding, source links, open questions and dispositions visible.
    requests = context.get('ownerRequests') or {}
    messages = set((requests.get('current') or {}).get('ids') or [])
    interpretations = requests.get('interpretations') or []
    if not interpretations and not messages and not requests.get('other'):
        requests.pop('interpretationKinds', None)
    if interpretations:
        requests['interpretations'] = [r for r in interpretations if r.get('messageId') in messages]
        if len(requests['interpretations']) != len(interpretations):
            context.setdefault('detailLookup', {})['ownerRequests'] = 'detail:ownerRequests:0'


def _history(context):
    # Predictions are intentionally not an ordinary waking input. Previously
    # moving them into a top-level dictionary made them more salient than the
    # real results; retaining that dictionary is not evidence separation.
    context.pop('predictions', None)
    # A text-field authoring request intentionally embeds the exact goal
    # snapshot also shown as novaGoal. deepcopy of the full context preserves
    # that alias. Isolate this mutable projection so the immutable field
    # request (its bound input and receipt identity) stays byte-for-byte true.
    goal = deepcopy(context.get('novaGoal') or {})
    if 'novaGoal' in context:
        context['novaGoal'] = goal
    _recollections(context, goal)
    _hypothesis_fields(goal)
    if 'reason' in goal:
        goal.pop('reason')
        context.setdefault('detailLookup', {})['novaGoal'] = 'detail:novaGoal:0'
    prior = goal.get('priorWork') or {}
    _hypothesis_fields(prior)
    prior.pop('goal', None)  # IDs, state and genuine latest result remain.
    # Current goal/guidance still express the resident's desired outcome.
    if goal:
        goal['meaning'] = ('Last issued instruction and optional guidance are intended outcomes, not observations. '
                           'Earlier reports do not establish present world facts or goal success.')
        if goal.get('state') == 'yielded':
            goal['instructionStatus'] = 'Previous intended instruction; currently yielded, not executing as an active delegation.'
        elif goal.get('state') in ('paused', 'ended'):
            goal['instructionStatus'] = 'Previous intended instruction; current state is ' + goal['state'] + '.'
        elif goal.get('state') == 'active':
            goal['instructionStatus'] = 'Active desired outcome; selection, execution and observations are separate.'
        _separate_foreign_operations(context, goal)
    _hypothesis_fields((context.get('recentDecisions') or {}).get('last') or {})
    seen = {}
    for row in _events(context):
        if not isinstance(row, dict):
            continue
        _historical_record(row)
        if type(row.get('id')) is not int or not row.get('kind'):
            continue
        key = (row['id'], row['kind'])
        previous = seen.get(key)
        if previous is None:
            seen[key] = row
            continue
        if previous is row:
            continue
        # Deduplicate only identical facts from the same source event.
        common = set(previous).intersection(row)
        if all(json.dumps(row[k], sort_keys=True) == json.dumps(previous[k], sort_keys=True) for k in common):
            previous.update(row)
            row.clear()
            row['sameEvent'] = key[0]
    # Attention is a semantic embedding map. Its coordinates are not from
    # any physical or Android camera. Region selection uses topic/eventId,
    # not a coordinate; retain neighbors and semantic relevance.
    attention = context.get('spatialAttention') or {}
    if attention:
        attention['meaning'] = ('Semantic memory neighborhoods, not device or room locations. '
                                'Select a region by eventId or a topic. Internal embedding coordinates are not action coordinates.')
        for region in attention.get('regions') or []:
            region.pop('xy', None)
            region.pop('semanticEmbeddingXY', None)
    mind = context.get('residentMind') or {}
    if 'continuityNote' in mind:
        mind.pop('continuityNote')
        mind['continuityNoteReference'] = 'continuity:note'
        mind['noteMeaning'] = 'Earlier self-authored context, available on request; not current world evidence.'
    # These are the resident's own historically authored beliefs, thoughts,
    # and plans, not measurements. A reference preserves every record and
    # makes optional recall/revision possible without replaying assertions.
    continuity = context.get('continuity') or {}
    for key in ('thoughts', 'archived'):
        for row in continuity.get(key) or []:
            if isinstance(row, dict) and row.get('id') and 'content' in row:
                row.pop('content')
                row['contextLookupId'] = 'continuity:' + row['id']
                row['meaning'] = 'Self-authored context; not observed evidence.'
    for ident, rows in (continuity.get('alternativeInterpretations') or {}).items():
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and 'proposal' in row:
                row.pop('proposal')
                row['contextLookupId'] = 'continuity:' + ident
    if continuity:
        continuity['meaning'] = 'Your saved thoughts, beliefs and plans remain revisable and retrievable; they are not observations.'
    review = context.get('criticalAssessment') or {}
    if 'assessment' in review:
        review.pop('assessment')
        review['contextLookupId'] = 'continuity:assessment'
        review['meaning'] = 'Historical assessment, not a measurement. Refer to actual evidence IDs.'
    wm = context.get('workingMemory') or {}
    for row in wm.get('historicalIntentions') or []:
        if isinstance(row, dict) and row.get('id') and 'description' in row:
            row.pop('description')
            row['contextLookupId'] = 'intention:' + row['id']
    # Keep resident-selected current intentions, personal reminders, and
    # actual owner input. They remain purposes distinct from observations.
    if wm:
        wm['meaning'] = ('Selected intentions and reminders describe what you may wish to do, not facts. '
                         'Historical intention descriptions are available by exact reference.')
    ui = context.get('android') or {}
    if ui and not current_device(ui):
        if 'package' in ui:
            ui['lastReportedPackage'] = ui.pop('package')
        if ui.get('nodes'):
            ui['lastReportedControls'] = len(ui['nodes'])
        ui.pop('nodes', None)
        ui.pop('focusWindow', None)
        ui.pop('foregroundAppIdentity',None);ui.pop('resumedAppIdentity',None)
        ui['screenEvidence'] = 'Current screen contents unknown.'
        editor = context.get('androidEditor') or {}
        if editor:
            context['androidEditor'] = {'status':'Current focused editor unknown.'}


def _room_screen_evidence(ui,by_hash,fingerprints):
    matches=[]
    for row in fingerprints:
        sources=by_hash.get(row.get('sha256'))
        if sources:matches.append(dict(bounds=row['bounds'],matchingRoomMessages=sources))
    return dict(package=ui['package'],kind='local Room correspondence display',
        source='authenticated current foreground; matched regions from paired native accessibility when available',
        **{k:ui[k] for k in ('capturedAt','frameSequence') if k in ui},
        matches=matches,coordinates='Measured display bounds, 0–1000, not action targets',
        meaning='Visible message bubbles are statements by the listed authors, not observations of an external app. Matching wording may correspond to more than one message. Unmatched visual text is unclassified display content, not evidence of an external action.')


def room_screen_evidence(db,ui):
    """Bind all actually visible text regions to exact local author records
    before optional conversation text is budgeted. No speech text is copied.
    """
    if not ui or not current_device(ui) or ui.get('package')!='org.biomerte.room':
        return None
    fingerprints=ui.get('roomVisibleTextFingerprints') or []
    wanted={row['sha256'] for row in fingerprints if isinstance(row,dict) and 'sha256' in row}
    by_hash={}
    if wanted:
        for mid,sender,body in db.execute("SELECT id,sender,body FROM messages WHERE sender IN ('owner','coach','resident')"):
            if not isinstance(body,str):continue
            digest=hashlib.sha256(' '.join(body.split()).encode('utf-8')).hexdigest()
            if digest in wanted:
                by_hash.setdefault(digest,[]).append(dict(messageId=mid,author=sender,contextLookupId='message:'+str(mid)))
    return _room_screen_evidence(ui,by_hash,fingerprints)


def correspondence(turns, projection):
    """Native human turns remain input; past resident speech is not a new model answer.

    Retain old message identities and delivery records. When a human has sent
    a later message, provide the preceding resident speech as explicitly
    quoted conversation context, not as an assistant completion to imitate.
    """
    projection = deepcopy(projection)
    message_ids = {}
    for key in ('incomingMessages','conversation','inputEvents','ownerInputHistory','roomTurnMessages'):
        for row in projection.get(key) or []:
            if isinstance(row, dict) and row.get('channel') == 'room' and type(row.get('id')) is int:
                message_ids[row['id']] = row
    humans = [t for t in turns if t['role'] == 'user']
    latest_human = max((i for i,r in message_ids.items() if r.get('from') in ('owner','coach')),default=0)
    speech = []
    for turn in turns:
        if turn['role'] != 'assistant':
            continue
        import re
        match = re.match(r'Room message #(\d+) — Sophia \(self\):\n(.*)', turn['content'], flags=re.S)
        if not match:
            continue
        ident = int(match[1])
        item = message_ids.get(ident)
        if item is not None:
            item['contextLookupId'] = 'message:' + str(ident)
            item['meaning'] = 'Actual past speech; claims in it are not device or world observations.'
        # Include the previous wording if someone has actually followed up,
        # preserving normal conversational context without treating it as fact.
        if ident < latest_human:
            speech.append({'messageId': ident, 'author': 'resident', 'quotedPastSpeech': match[2],
                           'meaning':'What was said, not proof it happened.'})
    ui = projection.get('android') or {}
    fingerprints=ui.pop('roomVisibleTextFingerprints',[])
    early=projection.pop('roomScreenEvidence',None)
    if current_device(ui) and ui.get('package')=='org.biomerte.room':
        if (isinstance(early,dict) and early.get('package')==ui.get('package')
                and all(early.get(k)==ui.get(k) for k in ('capturedAt','frameSequence'))):
            projection['roomScreenEvidence']=early
        else:
            # Exact source matching from the provided native turns remains a
            # fallback for standalone/offline callers. It cannot invent source.
            by_hash={}
            for turn in turns:
                header,_,body=turn['content'].partition('\n')
                mid=header.split('#',1)[-1].split(' ',1)[0]
                if not mid.isdecimal() or int(mid) not in message_ids:continue
                source=message_ids[int(mid)]
                text=' '.join(body.split())
                if text:
                    digest=hashlib.sha256(text.encode('utf-8')).hexdigest()
                    by_hash.setdefault(digest,[]).append(dict(messageId=int(mid),author=source.get('from'),
                                                              contextLookupId='message:'+mid))
            projection['roomScreenEvidence']=_room_screen_evidence(ui,by_hash,fingerprints)
    if current_device(ui) and ui.get('nodes'):
        # Link exact textual overlaps without inferring the application,
        # source, authorship or clickability of a node from its wording.
        by_text = {}
        for turn in turns:
            header, _, body = turn['content'].partition('\n')
            if header.startswith('Room message #') and body.strip():
                mid = header.split('#', 1)[1].split(' ', 1)[0]
                if mid.isdecimal() and int(mid) in message_ids:
                    by_text.setdefault(body.strip(), []).append(int(mid))
        overlaps = []
        for index, node in enumerate(ui['nodes']):
            label = node.get('label') if isinstance(node, dict) else None
            if isinstance(label, str) and label.strip() in by_text:
                overlaps.append(dict(nodeIndex=index, messageIds=by_text[label.strip()]))
        if overlaps:
            projection['displayedWording'] = dict(matches=overlaps, meaning=(
                'Exact text overlaps with Room speech. Indices start at zero in android.nodes. '
                'A match does not confirm the claim, the speaker on this screen or a control function.'))
    if speech:
        # Give a follow-up its conversational antecedent once. Older self
        # messages already carry exact message lookup IDs and delivery links.
        # Include explicitly referenced messages as well as the nearest reply.
        linked = {mid for msg in message_ids.values() if msg.get('from') in ('owner', 'coach')
                  for mid in msg.get('replyToMessageIds') or []}
        projection['reportedRoomSpeech'] = [r for r in speech if r is speech[-1] or r['messageId'] in linked]
        from resident_decision_state import link_visible_speech
        link_visible_speech(projection, linked)
    # An actually answered older turn is source context, not a new
    # conversational demand. Preserve its exact text and author/ID, rather
    # than presenting the same task as a fresh user turn on every inference.
    # New/unanswered or explicitly open/deferred conversation stays native.
    turns_meta=projection.get("roomTurns") or {}
    replies=turns_meta.get("replyReceipts") or {}
    fresh={r.get("id") for r in projection.get("incomingMessages",[]) or [] if isinstance(r,dict)}
    fresh.update(r.get("id") for r in turns_meta.get("incomingAfterLastResidentMessage",[]) or [] if isinstance(r,dict))
    open_threads={r.get("messageId") for r in turns_meta.get("threads",[]) or []
                  if isinstance(r,dict) and r.get("state") in ("open","deferred")}
    active_humans=[];retained=[]
    for turn in humans:
        header,_,body=turn["content"].partition("\n")
        mid=header.split("#",1)[-1].split(" ",1)[0]
        if not mid.isdecimal():
            active_humans.append(turn);continue
        ident=int(mid);linked=replies.get(str(ident),replies.get(ident))
        source=message_ids.get(ident)
        if not linked or not source or ident in fresh or ident in open_threads:
            active_humans.append(turn);continue
        source["contextLookupId"]="message:"+str(ident)
        retained.append(dict(messageId=ident,author=source.get("from"),quotedInput=body,
                             replyMessageIds=list(linked),
                             meaning="Earlier actual input already answered in Room. The reply is not evidence of any requested activity being completed."))
    if retained:projection["retainedRoomInput"]=retained
    # Only verbatim incoming/linked human words can supply app mentions
    # absent an issued target. Never mine self speech or screenshot prose.
    from resident_decision_state import source_mentions
    source_mentions(projection, humans)
    return active_humans, projection


def decision_turns(turns, projection, observation):
    """An answered historical message must not become the template's latest query."""
    from resident_context_data import decision_turns as order
    return order(turns, projection, observation)


def labelled_parts(content, context=None):
    """The native template concatenates adjacent text and image parts directly."""
    result = []
    context=context or {}
    ui=context.get('android') or {}
    for part in content:
        if part.get('type') == 'text' and part.get('text') == 'Android screen':
            label='Android screen, current display.'
            if current_device(ui) and ui.get('package'):
                identity=ui.get('foregroundAppIdentity') or {}
                if identity.get('package')==ui['package'] and identity.get('label'):
                    label+=f" Measured foreground: {identity['label']} ({ui['package']})."
                else:label+=f" Measured foreground package: {ui['package']}."
                evidence=context.get('roomScreenEvidence') or {}
                if (evidence.get('package')==ui.get('package')
                        and evidence.get('capturedAt')==ui.get('capturedAt')
                        and evidence.get('frameSequence')==ui.get('frameSequence')):
                    label+=' This is the local Room correspondence display.'
                    authors=sorted({row['author'] for match in evidence.get('matches',[])
                                    for row in match.get('matchingRoomMessages',[]) if row.get('author')})
                    if authors:
                        label+=' Matched visible messages are speech by '+', '.join(authors)+', not observations of another app.'
            label+=' Distinguish visible controls from messages, quoted descriptions and draft text.'
            if current_device(ui):
                from resident_decision_state import display_context
                relation=display_context(context)
                if relation:
                    label+='\n'+json.dumps(relation,ensure_ascii=False,separators=(',',':'))
            result.append(dict(part,text='\n'+label+'\n'))
        else:
            result.append(part)
    return result


def index_receipts(data):
    """Keep one exact copy of repeated device evidence in the final summary.

    The same dispatch can have several different observations over time.
    Both identity and the complete, typed value must agree. In particular
    a second observation on the same operation is never discarded.
    """
    data = dict(data)
    if 'novaGoal' in data:
        data['novaGoal'] = deepcopy(data['novaGoal'])
    goal = data.get('novaGoal') or {}
    reports = (data.get('decisionEvidence') or {}).get('delegation') or {}
    rows = [goal.get('latest'), goal.get('lastOperation'),
            *((goal.get('review') or {}).get('results') or [])]
    for name in ('latestReport', 'lastOperation'):
        report = reports.get(name) or {}
        device = report.get('deviceEvidence')
        if not device or not report.get('operation'):
            continue
        for row in rows:
            if not row or not row.get('deviceEvidence'):
                continue
            fields = ('goalId', 'goalRevision', 'operation', 'at', 'ordinal', 'deviceEvidence')
            if json.dumps(_pick(row, *fields), sort_keys=True) == json.dumps(_pick(report, *fields), sort_keys=True):
                del row['deviceEvidence']
                row['deviceEvidenceReference'] = 'decisionEvidence.delegation.' + name + '.deviceEvidence'
    return _index_exact_receipt_copies(data)


def _index_exact_receipt_copies(data):
    """Reuse evidence only when exact operation identity and typed values match."""
    for key in ('actionFeedback','activityContinuity','experienceReview'):
        if key in data:data[key]=deepcopy(data[key])
    receipt=(data.get('androidOperation') or {}).get('lastReceipt') or {}
    room=data.get('lastRoomOutcome') or {}
    feedback=data.get('actionFeedback') or []
    for row in feedback:
        if not isinstance(row,dict):continue
        if (receipt.get('operation') and row.get('operation')==receipt['operation']
                and row.get('receiptAt')==receipt.get('receiptAt')
                and row.get('observedAt')==receipt.get('observedAt')):
            fields=[k for k in ('before','after','visualComparison','affordanceChanges') if k in row and row[k]==receipt.get(k)]
            if fields:
                for k in fields:row.pop(k)
                row['deviceReceiptReference']=dict(source='androidOperation.lastReceipt',fields=fields)
    continuity=data.get('activityContinuity') or {}
    review=(data.get('experienceReview') or {}).get('history') or {}
    rows=[*feedback, *(continuity.get('recent') or []), *(continuity.get('relatedEarlier') or [])]
    for group in review.get('events') or []:
        if isinstance(group,dict):rows.extend(group.get('records') or [])
    if room.get('id'):
        for row in rows:
            if not isinstance(row,dict) or row.get('operation')!=room['id']:continue
            fields=[k for k in ('conversationReceipt','feedback') if k in row and row[k]==room]
            if fields:
                for k in fields:row.pop(k)
                row['conversationReceiptReference']=dict(source='lastRoomOutcome',fields=fields)
    # The same compact cue can appear in a delegated receipt and the local
    # history. Retain one full value, retaining exact historical identity.
    known=[]
    delegation=(data.get('decisionEvidence') or {}).get('delegation') or {}
    for name in ('latestReport','lastOperation'):
        device=(delegation.get(name) or {}).get('deviceEvidence') or {}
        if device.get('affordanceChanges'):
            known.append((device['affordanceChanges'],'decisionEvidence.delegation.'+name+'.deviceEvidence.affordanceChanges'))
    cross=(data.get('crossDelegationHistory') or {}).get('lastOperation') or {}
    device=cross.get('observedDeviceChange') or cross.get('deviceEvidence') or {}
    if device.get('affordanceChanges'):
        field='observedDeviceChange' if cross.get('observedDeviceChange') else 'deviceEvidence'
        known.append((device['affordanceChanges'],'crossDelegationHistory.lastOperation.'+field+'.affordanceChanges'))
    if receipt.get('affordanceChanges'):
        known.append((receipt['affordanceChanges'],'androidOperation.lastReceipt.affordanceChanges'))
    for row in rows:
        if not isinstance(row,dict) or not row.get('affordanceChanges'):continue
        cue=row['affordanceChanges']
        for value,path in known:
            if cue==value and row.get('operation')==(cue.get('source') or {}).get('operation'):
                row.pop('affordanceChanges')
                row['affordanceEvidenceReference']=path
                break
    # Historical control additions already shown by the measured current
    # package need not be copied again. Keep distinct additions/removals and
    # the exact event/operation identity; missing controls are not inferred.
    ui=data.get('android') or {}
    nodes=ui.get('nodes')
    if isinstance(nodes,list) and current_device(ui):
        from resident_experience import control_snapshot
        current={}
        for index,node in enumerate(nodes):
            if not isinstance(node,dict):continue
            state=control_snapshot(dict(ui,nodes=[node])) or {}
            controls=state.get('controls') or []
            if controls:
                current.setdefault(json.dumps(controls[0],sort_keys=True,ensure_ascii=False),[]).append(index)
        for row in rows:
            if not isinstance(row,dict):continue
            change=row.get('screenChanges') or {}
            if change.get('afterPackage')!=ui.get('package') or not isinstance(change.get('added'),list):continue
            kept=[];matched=[]
            for control in change['added']:
                ids=current.get(json.dumps(control,sort_keys=True,ensure_ascii=False),[]) if isinstance(control,dict) else []
                if len(ids)==1:matched.append(ids[0])
                else:kept.append(control)
            if matched:
                change['added']=kept
                change['addedReferences']=dict(source='android.nodes',indices=matched,
                    meaning='Exact historical additions also measured in the current display; other historical additions/removals remain here.')
    return data


def project(context, *, summary_only=False, position='last'):
    """Project expanded wire metadata. The optional variants support paired replay."""
    if position not in ('first', 'last'):
        raise ValueError('Evidence position must be first or last')
    if context.get('sleepWindow'):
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
                                               'ownerRequests', 'retainedRoomInput') if key in data}
        data = {**front, **data}
    evidence = summary(context)  # original source metadata; projection never mutates it
    if evidence.get('unappliedDelegation') and isinstance(data.get('recentDecisions'),dict):
        data['recentDecisions'].pop('unappliedDelegation',None)
        data['recentDecisions']['unappliedDelegationReference']='decisionEvidence.unappliedDelegation'
    if data.get('crossDelegationHistory') and evidence.get('delegation'):
        evidence['delegation']['historicalEvidenceReference'] = 'crossDelegationHistory'
    result = {'decisionEvidence': evidence}
    wire = {**result, **data} if position == 'first' else {**data, **result}
    if 'freshEvidence' in wire:
        wire['freshEvidence'] = wire.pop('freshEvidence')
    return wire

def compact_active(data):
    """Evidence-first ordinary waking wire, preserving local exact recall.

    No action, state, observed controls, current-operation receipt or image
    is changed. An older unrelated operation remains a historical fact, not
    a fresh coordinate/foreground. Full record and parameters remain local.
    """
    if data.get('sleepWindow'):return data
    data=deepcopy(data)
    requests=data.get('ownerRequests') or {}
    current=requests.get('current') or {}
    # Keep the actual authored quote once; when a model interpretation is
    # byte-identical, reference the source rather than repeat its words.
    for row in data.get('retainedRoomInput') or []:
        if (row.get('author')=='owner' and row.get('messageId') in (current.get('ids') or [])
                and isinstance(row.get('quotedInput'),str) and current.get('goal')==row['quotedInput']):
            current.pop('goal')
            current['goalReference']='message:'+str(row['messageId'])
            current['meaning']='Interpretation repeats the exact owner quotation in retainedRoomInput.'
            break
    history=data.get('crossDelegationHistory') or {}
    if history:
        last=history.get('lastOperation') or {}
        if last.get('operation'):
            report=_pick(last,'operation','goalId','goalRevision','at','action','target','status','executed',
                         'confidence','effect','goalOutcome','observationSource')
            device=last.get('deviceEvidence') or last.get('observedDeviceChange') or {}
            if device:
                effect=_pick(device,'status','changed','receiptAt','observedAt','affordanceChanges')
                for key in ('before','after'):
                    view=device.get(key) or {}
                    if 'package' in view:effect[key]={'package':view['package']}
                report['observedDeviceChange']=effect
            physical=_pick(last.get('physical') or {},'movement','contact','gripState','evidence')
            if physical:report['physical']=physical
            report['contextLookupId']='operation:'+str(last['operation'])
            history['lastOperation']=report
        method=history.get('method')
        if isinstance(method,dict):
            history['method']=_pick(method,'action','target','operations','effects','accepted','differentForeground','spansGoals')
            history['method']['meaning']='Counts from older work; not this goal’s results.'
        data.setdefault('detailLookup',{})['novaGoal']='detail:novaGoal:0'
    # Recent explicit lookup receipts and deep experience review are intact.
    # Current measured facts and sources precede the previous intended goal,
    # not the other way around. The current goal/review identity is unchanged.
    order=('decisionEvidence','retainedRoomInput','reportedRoomSpeech','incomingMessages','ownerRequests','roomTurns',
           'roomCorrespondence','android','roomScreenEvidence','androidImageEvidence',
           'ongoingAction','physicalWork','workingPlan','novaGoal','available','sensorimotorRouting','capabilityEffects',
           'actionFeedback','activityContinuity','workingMemory','learnedSkills','proceduralMemory')
    front={key:data.pop(key) for key in order if key in data}
    return {**front,**data}


def active_projection(context):
    if context.get('sleepWindow'):
        return context
    from resident_decision_state import relate
    return relate(compact_active(project(context)))
