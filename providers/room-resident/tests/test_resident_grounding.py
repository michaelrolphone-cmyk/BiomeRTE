"""Waking projections, independent of inference and external action."""
from copy import deepcopy
import json
import unittest

import brain
import resident_context_data as messages
import resident_grounding as grounding
import resident_wire_compact as wire


def example():
    forecast = 'I will have saved four albums.'
    decision = dict(id=47, kind='decision and dispatch result', at=42., action='text',
                    expectedEffect=forecast, outcome='Room text delivered')
    return dict(
        conversation=[messages.room_message({'id': 8, 'from': 'owner', 'text': 'Find some albums.'}),
                      messages.room_message({'id': 9, 'from': 'resident', 'text': 'I will look.'})],
        roomTurns=dict(latestOwnerMessageId=8, latestResidentMessageId=9),
        lastRoomOutcome=dict(action='text', messageId=9, ok=True, replyToMessageIds=[8]),
        available=dict(think=[], room_message=['Room chat']),
        sensorimotorRouting=dict(mode='sensenova'),
        mediaCatalog=dict(syncedFiles=[{'file': 'old.jpg'}]),
        android=dict(package='org.sample.room', observedAt=41, observationAgeSeconds=1),
        physicalWork=dict(phase='native proposal', pending=True),
        novaGoal=dict(id='goal-1', goal='Find some albums.', state='active',
                      outcomes=0, expectedEffect=forecast),
        recentDecisions=dict(last=dict(expectedEffect=forecast)),
        spatialAttention=dict(focus=dict(messageId=8), regions=[
            dict(eventId=47, lookup='experience:47', records=[dict(decision, source='resident')])]),
        activityContinuity=dict(recent=[decision]),
        criticalEvidence=dict(events=[dict(decision)]))


class Grounding(unittest.TestCase):
    def test_native_roles_predictions_and_domains_stay_separate(self):
        context = example()
        original = deepcopy(context)
        body, returned = brain.resident_wire({'response_format': {'type': 'json_schema'}},
                                              'An editable prompt', context, [])
        self.assertEqual(context, original)
        self.assertEqual(returned['novaGoal'], original['novaGoal'])
        self.assertEqual(body['response_format'], {'type': 'json_schema'})
        self.assertEqual(body['messages'][0]['content'], 'An editable prompt')
        self.assertEqual(body['messages'][1]['role'], 'user')
        self.assertTrue(all(m['role'] != 'assistant' for m in body['messages']))
        self.assertEqual(body['messages'][-1]['role'], 'user')
        text = messages.observation_content(body['messages'])
        view = wire.expand(json.loads(text))
        evidence = view['decisionEvidence']
        self.assertEqual(evidence['room']['optionalReplyIds'], [8])
        self.assertEqual(evidence['room']['lastRoomReceipt']['messageId'], 9)
        self.assertEqual(evidence['android']['package'], 'org.sample.room')
        self.assertEqual(evidence['bodySimulationOnly']['phase'], 'native proposal')
        self.assertEqual(evidence['attentionCue'], {'messageId': 8})
        self.assertEqual(evidence['delegation']['outcomes'], 0)
        self.assertNotIn('lastOperation', evidence['delegation'])
        self.assertNotIn('old.jpg', str(evidence))
        self.assertNotIn('four albums', str(evidence))
        self.assertEqual(text.count(original['novaGoal']['expectedEffect']), 0)
        self.assertNotIn('predictions', view)
        self.assertEqual(view['activityContinuity']['recent'][0]['hypothesisReference'], 'experience:47')
        self.assertEqual(view['activityContinuity']['recent'][0]['source'], 'resident')
        self.assertEqual(view['spatialAttention']['regions'][0]['records'], [{'sameEvent': 47}])
        self.assertEqual(view['criticalEvidence']['events'], [{'sameEvent': 47}])
        path = evidence['delegation']['instructionReference']
        self.assertEqual(path, ['novaGoal','goal'])
        self.assertEqual(view[path[0]][path[1]], original['novaGoal']['goal'])
        self.assertIn('novaGoal', evidence['channels'])
        self.assertNotIn('novaGoal.goal', text)
        self.assertNotIn('phone', evidence['channels']['operation.action'])

    def test_retained_or_private_screen_is_not_current_foreground(self):
        context = example()
        ui = context['android']
        ui.update(capturedAt=40, frameSequence=81, focusWindow='Editor', captureState='available')
        self.assertEqual(grounding.summary(context)['android']['focusWindow'], 'Editor')
        for flag in ('stale', 'sensitive', 'blocked'):
            with self.subTest(flag=flag):
                screen = grounding.summary(dict(context, android={**ui, flag:True}))['android']
                self.assertEqual(screen['lastReportedPackage'], ui['package'])
                self.assertNotIn('package', screen)
                self.assertNotIn('focusWindow', screen)
                self.assertEqual(screen['frameSequence'], 81)
                self.assertIn('unknown', screen['screenEvidence'])

    def test_review_yield_keeps_last_operation_and_its_device_result(self):
        context = example()
        op = dict(operation='op-a', action='phone', target='home', executed=True,
                  status='operation-complete', goalId='goal-1', goalOutcome='unverified',
                  deviceEvidence=dict(after=dict(package='org.sample.launcher')))
        report = dict(status='no-action-selected', executed=False, goalOutcome='unverified')
        goal = context['novaGoal']
        goal.update(state='yielded', outcomes=2, review=dict(results=[op, report], through=2))
        actual = grounding.summary(context)['delegation']
        self.assertEqual(actual['lastOperation']['deviceEvidence'], op['deviceEvidence'])
        self.assertEqual(actual['lastOperation']['goalOutcome'], 'unverified')
        self.assertFalse(actual['latestReport']['executed'])
        self.assertEqual(context['novaGoal']['review']['through'], 2)
        # The alternative post-review view uses latest + lastOperation.
        del goal['review']
        goal.update(latest=report, lastOperation=op)
        self.assertEqual(grounding.summary(context)['delegation'], actual)
        goal.update(id='goal-2', outcomes=0, latest=None)
        self.assertNotIn('lastOperation', grounding.summary(context)['delegation'])

    def test_missing_receipt_and_ambiguous_outcome_are_distinct(self):
        context = example()
        goal = context['novaGoal']
        goal.update(inFlight='op-b', pendingOperation=dict(operation='op-b', action='grasp'),
                    concurrentOperations=[dict(operation='op-c', action='phone')])
        actual = grounding.summary(context)['delegation']
        self.assertEqual([r['operation'] for r in actual['pending']], ['op-b', 'op-c'])
        self.assertNotIn('latestReport', actual)
        goal.update(outcomes=1, latest=dict(operation='op-d', status='outcome-unknown', executed=None))
        self.assertIsNone(grounding.summary(context)['delegation']['latestReport']['executed'])
        goal.update(outcomes=2, latest=dict(operation='op-e', action='grasp', executed=True,
                    physical=dict(contact='measured-grasp', gripState='held')))
        result = grounding.summary(context)['delegation']['latestReport']
        self.assertTrue(result['executed'])
        self.assertEqual(result['physical']['gripState'], 'held')

    def test_replay_positions_direct_mode_fresh_evidence_and_sleep(self):
        context = example()
        context.update(sensorimotorRouting={'mode': 'direct'}, available={'phone': ['tap']})
        first = grounding.project(context, position='first', summary_only=True)
        self.assertEqual(next(iter(first)), 'decisionEvidence')
        self.assertEqual(first['novaGoal'], context['novaGoal'])
        self.assertIn('phone', first['decisionEvidence']['channels']['operation.action'])
        self.assertNotIn('novaGoal', first['decisionEvidence']['channels'])
        context['freshEvidence'] = {'source': 'SenseNova'}
        last = grounding.project(context)
        self.assertEqual(list(last)[-2:], ['decisionEvidence', 'freshEvidence'])
        self.assertEqual(grounding.project(last), last)
        context['sleepWindow'] = True
        self.assertEqual(grounding.project(context), context)

    def test_journal_identifiers_are_not_operation_or_text_matches(self):
        context = example()
        event = context['activityContinuity']['recent'][0]
        context['criticalEvidence']['events'] = [event, dict(event, id=99),
            dict(event, expectedEffect='A conflicting prediction', outcome='not executed')]
        context['memories'] = [dict(id=47, kind='hypothesis', note='I suspect it is saved.')]
        candidate = grounding.project(context)
        rows = candidate['criticalEvidence']['events']
        self.assertEqual(rows[0]['id'], 47)
        self.assertEqual(rows[1]['id'], 99)
        self.assertEqual(rows[2]['outcome'], 'not executed')
        self.assertNotIn('predictions', candidate)
        self.assertNotIn('A conflicting prediction', str(candidate))
        self.assertEqual(candidate['memories'], context['memories'])
        self.assertEqual(candidate['spatialAttention']['regions'][0]['lookup'], 'experience:47')

    def test_same_untyped_value_in_separate_records_does_not_overwrite_source(self):
        context = example()
        context['activityContinuity']['recent'][0]['count'] = 1
        context['criticalEvidence']['events'][0]['count'] = True
        candidate = grounding.project(context)
        self.assertIs(type(candidate['activityContinuity']['recent'][0]['count']), int)
        self.assertIs(candidate['criticalEvidence']['events'][0]['count'], True)


def paired_handset(depth):
    """Byte counts of JSON observations only. Provider token counts require real inference."""
    from unittest.mock import patch
    import resident_prompt
    import test_resident_nova_feedback as handset

    fixture = handset.Delegation()
    # The handset is an in-memory bridge attached to a temporary Room DB.
    fixture.setUp()
    try:
        fixture.w.inbox('Compare two albums', 'id-test-1', fixture.now)
        fixture.delegate('Compare two albums')
        forecast = 'I found 3 artists'
        fixture.mind['novaGoal']['expectedEffect'] = forecast
        fixture.assertEqual(fixture.choose('tap #'), 'started')
        command = fixture.pair(fixture.ui)
        fixture.w.ack(dict(id=command['id'], ok=True), fixture.now)
        fixture.pair(dict(fixture.ui, view='d'*64, afterReceipt=command['id'],
                          nodes=[dict(label='Library', x=420, y=520, clickable=True)]))
        fixture.assertEqual(fixture.choose('No physical input'), 'yielded')
        obs = fixture.w.observe(fixture.now)
        obs.update(thinkingDepth=depth, sensorimotorRouting={'mode': 'sensenova'},
                   resourceBudget={'capacity': 32768})
        brain.resident_learning_context(fixture.w, obs, '', depth)
        body, guide, context, content = brain.resident_payload(
            {}, obs, None, None, None, 'local', fixture.s)
        project = grounding.project
        admitted = resident_prompt.project(context, 32768)
        results = {}
        for name, transform in (('legacy', lambda p: p),
                                ('summary', lambda p: project(p, summary_only=True)),
                                ('full', project)):
            with patch.object(grounding, 'project', side_effect=transform):
                out, _ = brain.resident_wire(deepcopy(body), guide, admitted, content)
            raw = messages.observation_content(out['messages'])
            results[name] = dict(bytes=len(raw.encode()), forecasts=raw.count(forecast))
        return results
    finally:
        fixture.doCleanups()


class HandsetProjection(unittest.TestCase):
    def test_same_handset_receipts_across_waking_lanes(self):
        for depth in ('quick', 'reflect', 'critical', 'deep'):
            with self.subTest(depth=depth):
                trials = paired_handset(depth)
                self.assertLess(trials['full']['bytes'], trials['legacy']['bytes'])
                self.assertGreater(trials['legacy']['forecasts'], 1)
                self.assertEqual(trials['full']['forecasts'], 0)


if __name__ == '__main__':
    print(json.dumps({lane: paired_handset(lane)
                      for lane in ('quick', 'reflect', 'critical', 'deep')}, indent=2))
