"""Relate a waking observation to the issued purpose without choosing a policy.

The data here is rebuilt from one admitted snapshot. It is never saved as a
new observation, transferred as private speech, or used to allow/deny input.
"""
import re


def link_visible_speech(data, replies):
    """Use the visible source once, even on a handset with no Room nodes.

    Only an attached matching frame with exactly one authenticated local
    source can replace an implicit quote. Explicit replies, uncertain authors,
    missing images and deliberate context lookups retain the original words.
    """
    ui = data.get('android') or {}
    frame = data.get('roomScreenEvidence') or {}
    if ((data.get('androidImageEvidence') or {}).get('attached') is not True
            or any(frame.get(k) != ui.get(k) for k in ('package','capturedAt','frameSequence'))
            or (ui.get('capturedAt') is None and ui.get('frameSequence') is None)):
        return
    by_bounds = {}
    for region in frame.get('matches') or []:
        bounds = tuple(region.get('bounds') or ())
        if len(bounds) == 4:
            by_bounds.setdefault(bounds, []).extend(region.get('matchingRoomMessages') or [])
    visible = {rows[0].get('messageId'): list(bounds) for bounds, rows in by_bounds.items()
               if len(rows) == 1 and rows[0].get('author') == 'resident'}
    for quote in data['reportedRoomSpeech']:
        mid = quote['messageId']
        if mid in visible and mid not in replies and 'quotedPastSpeech' in quote:
            quote.pop('quotedPastSpeech')
            quote.update(contextLookupId='message:' + str(mid), displayedAt=visible[mid],
                         meaning='My earlier words are visible here. This is one source.')


def _resident_echoes(data):
    """Collapse only independently paired, unambiguous copies of self speech.

    Exact wording on its own is insufficient (a real control might have that
    name). Require the paired Room bubble bounds AND the same message ID.
    Keep the actual image, positions, message lookup and conversational turn.
    """
    ui = data.get('android') or {}
    screen = data.get('roomScreenEvidence') or {}
    if (not screen.get('matches') or not ui.get('package')
            or any(screen.get(k) != ui.get(k) for k in ('package', 'capturedAt', 'frameSequence'))
            or (ui.get('capturedAt') is None and ui.get('frameSequence') is None)):
        return
    regions = {}
    for region in screen['matches']:
        bounds = tuple(region.get('bounds') or ())
        if len(bounds) == 4:
            regions.setdefault(bounds, []).extend(region.get('matchingRoomMessages') or [])
    nodes = ui.get('nodes') or []
    for match in (data.get('displayedWording') or {}).get('matches', []):
        index = match.get('nodeIndex')
        if type(index) is not int or not 0 <= index < len(nodes):
            continue
        node = nodes[index]
        if (node.get('clickable') is not False or node.get('editable') or node.get('focused')
                or node.get('selected') or 'checked' in node or not node.get('label')):
            continue
        sources = regions.get(tuple(node.get('bounds') or ()), [])
        if not sources or any(src.get('author') != 'resident' for src in sources):
            continue
        ids = sorted({src['messageId'] for src in sources if type(src.get('messageId')) is int})
        if ids and ids == sorted(match.get('messageIds') or []):
            node.pop('label')
            node['displayedSelfSpeech'] = ['message:' + str(mid) for mid in ids]


def _mentioned_apps(ui, text):
    """Exact installed-name mentions, never an inferred goal or a launch."""
    from phone_control import APP_IDENTITY_SOURCE
    if not text:
        return []
    matches = []
    for row in ui.get('appIdentities') or []:
        if not isinstance(row, dict) or row.get('source') != APP_IDENTITY_SOURCE:
            continue
        label, package = row.get('label'), row.get('package')
        if not isinstance(label, str) or not label.strip() or not package or package not in (ui.get('apps') or []):
            continue
        if re.search(r'(?<!\w)' + re.escape(label) + r'(?!\w)', text, re.IGNORECASE):
            matches.append(dict(package=package, label=label))
    return matches


def source_mentions(data, humans):
    """Bind ambiguous names to their speaker before correspondence is folded."""
    ui = data.get('android') or {}
    if not ui.get('appIdentities'):
        return
    from resident_grounding import current_device
    if not current_device(ui):
        return
    wanted = {row.get('id') for row in data.get('incomingMessages') or [] if isinstance(row, dict)}
    wanted.update(((data.get('ownerRequests') or {}).get('current') or {}).get('ids') or [])
    wanted.update((data.get('workingPlan') or {}).get('sourceMessageIds') or [])
    wanted.update((data.get('novaGoal') or {}).get('sourceMessageIds') or [])
    for turn in humans:
        header, _, body = turn['content'].partition(chr(10))
        mid = header.split('#', 1)[-1].split(' ', 1)[0]
        if mid.isdecimal() and int(mid) in wanted:
            matches = _mentioned_apps(ui, body)
            if matches:
                data.setdefault('appMentionsByMessage', {})[mid] = matches


def _goal_evidence(data, ui, goal):
    """State only comparisons supported by the current package and window."""
    package = ui.get('package')
    if not package:
        return
    if goal.get('state') in ('paused', 'ended'):
        goal = {}
    text = ' '.join(v for v in (goal.get('objective'), goal.get('goal')) if isinstance(v, str))
    explicit = goal.get('targetPackage')
    mentions = [] if explicit else _mentioned_apps(ui, text)
    sources = data.pop('appMentionsByMessage', {})
    if not explicit and not mentions and not sources:
        return
    window = ui.get('focusWindow') if isinstance(ui.get('focusWindow'), dict) else {}
    focused = window.get('package') or package
    result = {'focusedPackage': focused}
    if explicit:
        result['destinationFromInstruction'] = explicit
    if mentions:
        result['installedNamesInInstruction'] = mentions
    if sources:
        result['installedNamesByMessage'] = sources
    if mentions or sources:
        result['interpretation'] = 'Names can be ambiguous. A mention does not select a destination.'
    choices = [explicit] if explicit else [m['package'] for m in mentions]
    choices.extend(m['package'] for rows in sources.values() for m in rows)
    result['focusComparison'] = {
        app: ('focused' if app == focused else
              'resumed behind focused window' if app == window.get('resumedPackage') else
              'not focused') for app in choices}
    if (explicit and focused != explicit) or focused not in choices:
        result['controlScope'] = ('This display supplies controls for the focused window. '
                                  'If another app is needed, reaching a usable view of it can be a separate objective.')
        routing = data.get('sensorimotorRouting') or {}
        delegated = routing.get('mode') == 'sensenova'
        actions = ((routing.get('delegatedAffordances') or {}).get('androidActions') if delegated
                   else (data.get('available') or {}).get('phone'))
        if isinstance(actions, list):
            result['availableToSenseNova' if delegated else 'availableDirectly'] = [
                action for action in actions if action in ('open', 'back', 'home', 'recent')]
    else:
        result['controlScope'] = 'Focus establishes location only. Inspect the actual screen for the desired result.'
    return result


def _reference_repeated_attention(data):
    """Refer to identical intent rather than repeat it as separate evidence.

    Operates only on a projected waking observation. Keep distinct attention
    topics and every other focus field. Durable attention and goal are unchanged.
    """
    goal = data.get('novaGoal') or {}
    if goal.get('state') not in ('active', 'yielded'):
        return
    evidence = data.get('decisionEvidence') or {}
    spatial = data.get('spatialAttention') or {}
    for parent, key in ((evidence, 'attentionCue'), (spatial, 'focus')):
        focus = parent.get(key)
        if not isinstance(focus, dict) or not focus.get('topic'):
            continue
        for field in ('objective', 'goal'):
            if focus['topic'] == goal.get(field):
                # Both projection paths can retain the same object; replace its
                # copy rather than mutating the actual focus or deleting metadata.
                parent[key] = dict(focus)
                parent[key].pop('topic')
                parent[key]['topicReference'] = 'novaGoal.' + field
                break


def relate(data):
    """Attach comparisons to their source, never to a narrative history."""
    evidence = data.get('decisionEvidence') or {}
    phone = evidence.get('android') or {}
    goal = data.get('novaGoal') or {}
    ui = data.get('android') or {}
    if phone.get('package') and phone['package'] == ui.get('package'):
        _resident_echoes(data)
        route = _goal_evidence(data, ui, goal)
        if route:
            phone['goalComparison'] = route
    delegation = evidence.get('delegation')
    if delegation:
        if goal.get('recentDelivery'):
            delegation['recentDelivery'] = goal.pop('recentDelivery')
        latest = delegation.get('latestReport') or {}
        op = delegation.get('lastOperation') or latest
        if op.get('operation') and not delegation.get('operationScope'):
            measured = op.get('deviceEvidence') or {}
            if op.get('executed') is False:
                delegation['delivery'] = 'Did not execute'
            elif op.get('status') == 'operation-failed':
                delegation['delivery'] = 'Android reported failure. Delivery is unconfirmed.' if op.get('action') == 'phone' else 'Native operation reported failure.'
            elif op.get('executed') is not True:
                delegation['delivery'] = 'Unknown. The operation may have taken effect.'
            elif op.get('status') in ('no-change-observed','effect-unverified'):
                delegation['delivery'] = 'No physical effect established. Goal unverified.'
            elif op.get('action') == 'phone':
                if measured.get('observedAt') is None or not measured.get('after'):
                    delegation['delivery'] = 'Input accepted. No linked later display in this excerpt.'
                elif not measured.get('before'):
                    delegation['delivery'] = 'Input accepted. The linked display lacks a comparable earlier view.'
                elif any(measured[side].get('controlsAvailable') is False for side in ('before','after')):
                    delegation['delivery'] = 'Input accepted. Compare the measured foreground packages. Controls cannot be compared.'
                elif measured.get('changed') in (False, []) or (
                        'changed' not in measured and measured.get('status') == 'input accepted; effect pending'):
                    if (measured.get('visualComparison') or {}).get('pixelsDiffer') is True:
                        delegation['delivery'] = ('Input accepted. Accessibility controls matched; correlated display pixels differed. '
                                                  'The difference may be incidental; intended effect remains unverified.')
                    else:
                        delegation['delivery'] = 'Input accepted. No change measured in the accessibility controls at the linked observation; pixel change not established.'
                else:
                    delegation['delivery'] = 'Input accepted. Compare the linked observation with the intended result.'
    # Room correspondence and a simultaneous delegation edit can both succeed
    # without any motor input. Scope the result to the exact operation chosen.
    last = (data.get('recentDecisions') or {}).get('last') or {}
    if last.get('action') in ('text','room_message') and last.get('result') == 'delivered':
        last['effectScope'] = 'Private Room message only. This operation issued no body or Android input.'
    _reference_repeated_attention(data)
    if data.get('intent'):
        data['previousProposedIntent'] = data.pop('intent')
    if data.get('recent'):
        data['historicalJournal'] = data.pop('recent')
    return data


def _display_roles(data, direct_tap):
    """Distinguish what can be read from where a control can receive input.

    A node's position locates the rendered label. It need not be the location
    or state of the thing named by the label. Preserve every original row.
    Only the actual phone route can expose direct input arguments here.
    """
    from phone_control import ROOM
    from resident_grounding import current_device
    ui = data.get('android') or {}
    nodes = ui.get('nodes') or []
    if not nodes or ui.get('package') == ROOM or not current_device(ui):
        return {}
    result = dict(meaning='The coordinates locate interface elements. Read their text for state. '
                          'A label position alone says nothing about where its subject is.')
    if ui.get('nodesTotal', len(nodes)) != len(nodes) or ui.get('nodeLabelOverview'):
        # The paged vocabulary already contains the readings. Do not expand it
        # again outside the projection allowance or imply a complete choice set.
        result['source'] = 'Partial android.nodes and any android.nodeLabelOverview'
        return result
    echoes = {m.get('nodeIndex') for m in (data.get('displayedWording') or {}).get('matches', [])}
    readings, controls = {}, []
    for index, node in enumerate(nodes):
        if not isinstance(node, dict) or index in echoes or node.get('displayedSelfSpeech'):
            continue
        label = node.get('label')
        if not isinstance(label, str) or not label.strip() or node.get('editable'):
            continue
        if node.get('clickable') is False:
            readings[label] = None
        elif node.get('clickable') is True:
            item = dict(node=index, label=label)
            if direct_tap and all(type(node.get(k)) is int and 0 <= node[k] <= 1000 for k in ('x', 'y')):
                item['possibleOperation'] = dict(action='phone', target='tap', input=dict(x=node['x'], y=node['y']))
            controls.append(item)
    if readings:
        result['displayedText'] = list(readings)
    if controls:
        result['labelledControls'] = controls
    return result


def display_context(data):
    """Ground the image itself in its motor context and the latest actual result.

    The template places the screen after the entire observation, which can end
    with a conversational antecedent. Bring the task, result and available
    actuator together there. Never infer a target from prose or select a verb.
    """
    phone = (data.get('decisionEvidence') or {}).get('android') or {}
    route = phone.get('goalComparison') or {}
    ui = data.get('android') or {}
    goal = data.get('novaGoal') or {}
    if not ui.get('package') or ui.get('package') != phone.get('package'):
        return {}
    delegated = (data.get('sensorimotorRouting') or {}).get('mode') == 'sensenova'
    controls = (data.get('available') or {}).get('phone')
    # Direct Quinn input has no SenseNova goal. Never borrow a paused or
    # retired worker's last receipt to describe that independent interaction.
    if goal.get('state') not in ('active', 'yielded'):
        if delegated or not controls:
            return {}
        goal = {}
    result = {}
    summary = ((data.get('decisionEvidence') or {}).get('delegation') or {}) if goal else {}
    op = summary.get('lastOperation') or summary.get('latestReport') or {}
    attributed = (op.get('operation') and op.get('action') == 'phone'
                  and not summary.get('operationScope')
                  and op.get('observationSource') != 'model selection report')
    report = summary.get('latestReport') or {}
    # A reported yield is not an operation. Keep its status near the display
    # even when package focus already matches the intended application.
    same_report = (bool(report) and report.get('goalId') == goal.get('id')
                   and report.get('goalRevision') == goal.get('revision')
                   and not report.get('operation') and report.get('executed') is False)
    if delegated:
        candidates = {app: relation for app,relation in (route.get('focusComparison') or {}).items()
                      if relation != 'focused'}
        if candidates:
            result['possiblePrerequisites'] = [
                dict(ifDestination=app, focus=relation,
                     objective='Reach a usable view of the intended application' if relation=='not focused'
                     else 'Resolve the covering window to access the intended view')
                for app,relation in candidates.items()]
        if candidates or attributed or same_report or summary.get('pending'):
            result['delegation'] = ('If relevant, specify an observable objective and targetPackage. '
                                    'Changing review timing does not change the objective. SenseNova chooses the method.')
    elif controls:
        result['directInput'] = dict(action='phone',targets=controls)
        result['effect'] = 'A Room reply delivers speech only. Phone input acts on this display.'
        for key in ('activeInput','lastInputReceipt'):
            if phone.get(key):
                result[key] = phone[key]
        if phone.get('lastInputReceipt') and phone['lastInputReceipt'].get('operation') != op.get('operation'):
            attributed = False
    if not result and not attributed and not same_report:
        return {}
    # Do not repeat a model-authored method as the outcome paired with the
    # current image when the requested environment is not the measured one.
    # The durable goal and its full history are not changed; the decision can
    # still inspect them, choose a different method, or choose not to act.
    if delegated and len(route.get('focusComparison') or {}) == 1 and candidates:
        destination, relation = next(iter(candidates.items()))
        result['currentWindow'] = {
            'measuredForeground': route.get('focusedPackage') or ui.get('package'),
            'intendedDestination': destination,
            'relationship': relation,
            'availableNavigation': route.get('availableToSenseNova') or [],
        }
        result['priorMethodScope'] = (
            'Earlier delegated wording is a proposed method, not a reading of this display. '
            'Use the measured window to decide whether a fresh intermediate outcome is useful. '
            'Preserve the larger owner goal; do not infer a control in the intended destination.')
    elif goal.get('objective') or goal.get('goal'):
        result['intendedOutcome'] = goal.get('objective') or goal.get('goal')
        result['intendedOutcomeMeaning'] = 'Last issued desired result, not an observation.'
    owner = (data.get('ownerRequests') or {}).get('current') or {}
    # Compact projection can replace an identical model interpretation with
    # a reference to the authenticated quotation. Do not drop that source
    # beside the screen merely because the paraphrase was deduplicated.
    if owner.get('ids'):
        result['ownerRequest'] = {k:owner[k] for k in ('goal','goalReference','ids','source') if k in owner}
        quotes = [dict(messageId=r['messageId'], author=r['author'], quotedInput=r['quotedInput'])
                  for r in data.get('retainedRoomInput') or []
                  if r.get('author') == 'owner' and r.get('messageId') in owner['ids']
                  and isinstance(r.get('quotedInput'), str)]
        if quotes:
            result['ownerRequest']['authoredSources'] = quotes
        if goal:
            result['ownerRequest']['delegationSourceRelationship'] = (
                'explicit source link' if set(owner['ids']) & set(goal.get('sourceMessageIds') or [])
                else 'No explicit link; compare your undertaking to the owner words without assuming a relationship.')
    if goal.get('id'):
        result['currentGoalIdentity'] = {k:goal[k] for k in ('id','revision','intentionId','sourceMessageIds','intentSource') if k in goal}
        result['goalEditMeaning'] = ('For the same larger undertaking, edit objective/guidance or explicitly revise '
                                     'using its current goalId. Replace only for a distinct undertaking.')
    if same_report:
        result['lastSelectionReport'] = {k:report[k] for k in
            ('action','target','status','executed','goalOutcome','observationSource') if k in report}
        if report.get('observationSource') != 'model selection report' and report.get('observation'):
            result['lastSelectionReport']['observation'] = report['observation']
    if summary.get('recentDelivery'):
        result['recentDelivery'] = summary['recentDelivery']
    if attributed:
        result['lastPhoneReceipt'] = {k:op[k] for k in (
            'operation','target','executed','status','effect','observation','goalOutcome') if k in op}
        device = op.get('deviceEvidence') or {}
        if device:
            linked={k:device[k] for k in ('observedAt','status','observation','changed') if k in device}
            for side in ('before','after'):
                view = device.get(side) or {}
                if view.get('package'):
                    linked[side] = {k:view[k] for k in ('package','controlsAvailable') if k in view}
            visual=device.get('visualComparison') or {}
            if 'pixelsDiffer' in visual:
                linked['visualComparison']={k:visual[k] for k in ('pixelsDiffer','meaning') if k in visual}
                for side in ('before','after'):
                    if visual.get(side):
                        linked['visualComparison'][side]={k:visual[side][k] for k in
                            ('package','frameSequence','capturedAt') if k in visual[side]}
            result['lastPhoneReceipt']['linkedObservation']=linked
        if summary.get('delivery'):
            result['delivery'] = summary['delivery']
        result['comparison'] = ('Compare the result with the current display. If that method did not '
                                'advance the goal, consider a different available way to achieve it.')
    roles = _display_roles(data, not delegated and isinstance(controls, list) and 'tap' in controls)
    if roles:
        result['screenReading'] = roles
    return result
