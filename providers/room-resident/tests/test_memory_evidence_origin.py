"""Exercise persisted receipt identity separately from model-written memory."""
from copy import deepcopy
import json
import unittest

import resident_working_memory as wm


class MemoryEvidence(unittest.TestCase):
    def setUp(self):
        self.mind = {}
        self.ident = wm.apply(self.mind, {'intention': {'description': 'Try a different approach'}},
                              {}, 1, 'initial', 1)
        self.mind['decisions'] = [{'intentionId': self.ident}]

    def add(self, op, action, **fields):
        wm.link_operation(self.mind, self.ident, op, 'choice-' + op, action)
        wm.record_outcome(self.mind, dict(kind='action result', operation=op, action=action, **fields))

    def page(self, depth='critical'):
        return wm.inference_view(self.mind, depth)['currentlySelectedIntentions'][0]

    def test_recalled_speech_is_not_an_incoming_room_source(self):
        observation = {
            'inputEvents': [{'id': 1, 'from': 'owner'}, {'id': 2, 'from': 'owner', 'channel': 'external'}],
            'conversation': [{'id': 3, 'from': 'resident'}, {'id': 4, 'from': 'owner', 'author': 'resident'}],
            'ownerInputHistory': [{'id': 3}, {'id': 5}],
        }
        self.assertEqual(set(wm.source_events(observation)), {1, 5})
        for mid in (2, 3, 4):
            wm.apply(self.mind, {'currentRequest': {'messageId': mid, 'request': 'self-report'}},
                     observation, 2, 'recalled', 2)
        self.assertIsNone(wm.request_view(self.mind, observation)['current'])
        wm.apply(self.mind, {'currentRequest': {'messageId': 1, 'request': 'inspect'},
                             'requestNotes': [{'messageId': 1, 'state': 'resolved'}]},
                 observation, 2, 'own-judgment', 3)
        note = wm.request_view(self.mind, observation)['lastSetAside']['perspective']
        self.assertEqual((note['source'], note['thoughtId']), ('resident assessment', 'own-judgment'))
        self.assertEqual(self.page()['outcomes'], [])

    def test_late_device_receipt_and_private_speech_keep_original_scope_after_restart(self):
        self.add('old', 'phone', target='tap', goalId='g', goalRevision=1, at=1)
        self.add('A', 'phone', target='tap', goalId='g', goalRevision=2, executed=True,
                 status='operation-complete', goalOutcome='unverified', confidence='input accepted', at=2)
        self.add('B', 'phone', target='tap', goalId='other', goalRevision=1, executed=None,
                 status='outcome-unknown', confidence='unknown', at=3)
        self.add('C', 'text', at=4, confidence='observed',
                 conversationReceipt=dict(id='C', transport='room-direct', ok=True, messageId=17,
                                          author='resident', text='unsupported achievement'))
        self.mind = json.loads(json.dumps(self.mind))
        event = dict(kind='device observation', action='phone', operation='A',
                     receiptAt=2, observedAt=5, confidence='observed change', at=5,
                     before={'package': 'native.start'}, after={'package': 'native.end', 'frameSequence': 12},
                     changed=['package'], screenChanges={'added': [{'label': 'unsupported achievement'}]})
        wm.record_outcome(self.mind, event)
        wm.record_outcome(self.mind, deepcopy(event))
        event['after']['package'] = 'newer'
        page = self.page()
        self.assertEqual(page, self.page('quick'))
        self.assertEqual(page, self.page('deep'))
        self.assertEqual(page['contextLookupId'], 'intention:' + self.ident)
        self.assertEqual(page['outcomeCount'], 5)
        self.assertEqual([e['operation'] for e in page['outcomes']], ['A', 'B', 'C', 'A'])
        accepted, unknown, speech, observed = page['outcomes']
        self.assertEqual((accepted['goalId'], accepted['goalRevision'], accepted['goalOutcome']),
                         ('g', 2, 'unverified'))
        self.assertIsNone(unknown['executed'])
        self.assertEqual(speech['conversationReceipt']['messageId'], 17)
        self.assertEqual(observed['after'], {'package': 'native.end', 'frameSequence': 12})
        self.assertEqual((observed['thoughtId'], observed['receiptAt'], observed['observedAt']),
                         ('choice-A', 2, 5))
        self.assertNotIn('goalRevision', observed)
        self.assertNotIn('unsupported achievement', str(page))
        observed['after'].clear()
        self.assertEqual(self.page()['outcomes'][-1]['after']['package'], 'native.end')
        self.assertEqual(len(wm.view(self.mind)['sharedIntentions'][0]['outcomes']), 5)

    def test_measured_endpoint_is_not_replaced_by_intent_or_unknown_on_recall(self):
        self.add('physical', 'sit', confidence='observed', expectedEffect='invented',
                 before={'posture': 'standing'}, after={'posture': 'sitting'})
        self.add('field', 'phone', target='replace', goalOutcome='unverified',
                 fieldResult={'status': 'inserted', 'operation': 'field', 'editorId': 'focused',
                              'text': 'invented'})
        physical, field = self.page()['outcomes']
        self.assertEqual(physical['physicalEffect']['changes']['posture']['after'], 'sitting')
        self.assertEqual(field['fieldResult']['status'], 'inserted')
        self.assertEqual(field['goalOutcome'], 'unverified')
        self.assertNotIn('invented', str(self.page()))

    def test_false_reflection_never_becomes_a_second_observation(self):
        from resident_context_data import action_evidence
        assessment = dict(kind='critical assessment', thoughtId='same', confidence='resident interpretation',
                          observation='imagined result', intentionId=self.ident)
        wm.record_outcome(self.mind, assessment)
        self.assertEqual(self.page()['outcomes'], [])
        events = [assessment, dict(kind='action result', operation='same', action='phone',
                                   confidence='input accepted', goalRevision=2),
                  dict(kind='memory result', thoughtId='same', action='memory', confidence='observed')]
        self.mind['observations'] = deepcopy(events)
        review = wm.experience_review(self.mind)
        self.assertNotIn('imagined result', str(review))
        self.assertNotIn('imagined result', str(action_evidence(self.mind)))
        self.assertEqual([r['referenceKind'] for r in review], ['operation', 'thought'])
        self.assertEqual(review[0]['evidence'][0]['goalRevision'], 2)
        self.assertEqual(self.mind['observations'], events)

    def test_lane_feedback_and_memory_retain_the_same_native_receipts(self):
        from resident_context_data import action_evidence
        events = [
            dict(kind='action result', operation=op, action='phone', target='tap', goalId='one',
                 goalRevision=rev, at=rev, observation='dispatched', confidence='input accepted',
                 goalOutcome='unverified', executed=True)
            for op, rev in [('A', 1), ('B', 2)]
        ]
        for event in events:
            wm.record_outcome(self.mind, event, self.ident)
        self.mind['observations'] = events
        feedback = action_evidence(self.mind)
        self.assertEqual(len(feedback), 2)
        for row in feedback:
            row['at'] = row.pop('lastAt')
            self.assertEqual(row.pop('count'), 1)
        self.assertEqual(feedback, wm.view(self.mind)['sharedIntentions'][0]['outcomes'])
        self.assertEqual(self.page()['outcomes'], feedback[-1:])

    def test_conflicting_link_never_transfers_a_receipt_to_another_intention(self):
        other = wm.apply(self.mind, {'intention': {'description': 'Another plan'}}, {}, 2, 'second', 2)
        wm.link_operation(self.mind, self.ident, 'one', 'origin', 'phone')
        wm.link_operation(self.mind, other, 'one', 'different', 'phone')
        event = dict(operation='one', intentionId=other, kind='device observation', confidence='unknown')
        wm.record_outcome(self.mind, event)
        self.assertFalse(any(i['outcomes'] for i in wm.view(self.mind)['sharedIntentions']))
        self.assertNotIn('thoughtId', event)
        wm.record_outcome(self.mind, dict(kind='device observation', operation='one', confidence='unknown'))
        self.assertEqual(self.page()['outcomes'][0]['thoughtId'], 'origin')
