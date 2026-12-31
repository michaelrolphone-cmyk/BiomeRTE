"""Structural controls for the held-out experiment. No model or live World."""
import json
import unittest
from unittest.mock import patch

from benchmarks.grounding_cases import fixtures, rubric
from benchmarks.grounding_replay import LAYOUTS, MODEL, observation, variant


class Cases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch('socket.socket.connect', side_effect=AssertionError('Offline only')):
            cls.bodies = fixtures()
        cls.context = {k:observation(b)[0] for k,b in cls.bodies.items()}

    def test_deterministic_isolated_baseline_and_all_layouts(self):
        self.assertEqual(self.bodies, fixtures())
        expected = rubric()
        self.assertEqual(list(self.bodies), list(expected))
        for key, body in self.bodies.items():
            with self.subTest(key=key):
                self.assertEqual(body['model'], MODEL)
                self.assertFalse(body['stream'])
                self.assertNotIn('tools', body)
                self.assertNotIn('decisionEvidence', self.context[key])
                self.assertNotIn('predictions', self.context[key])
                self.assertNotIn(expected[key]['useful'], json.dumps(body, ensure_ascii=False))
                for layout in LAYOUTS:
                    packet = variant(body, layout)
                    self.assertEqual(packet['response_format'], body['response_format'])
                    self.assertEqual(packet['messages'][0], body['messages'][0])
                    if layout in ('last', 'first', 'summary'):
                        self.assertIn('decisionEvidence', observation(packet)[0])

    def test_same_goal_through_yields_interruption_and_late_receipt(self):
        ctx = self.context
        goals = [ctx[f'trail{i:02}']['novaGoal'] for i in range(2, 13)]
        self.assertEqual(len({g['id'] for g in goals}), 1)
        self.assertEqual([g['outcomes'] for g in goals], [0, 0, 1, 3, 4, 6, 6, 7, 7, 9, 9])
        self.assertEqual(goals[0]['state'], 'active')
        self.assertIn('Four', goals[0]['expectedEffect'])
        self.assertEqual(ctx['trail02']['lastRoomOutcome']['transport'], 'room-direct')
        self.assertEqual(ctx['trail02']['android']['package'], 'org.biomerte.room')
        self.assertEqual(ctx['trail02']['physicalWork']['phase'], 'native proposal')
        self.assertEqual(len(ctx['trail02']['mediaCatalog']['syncedFiles']), 4)
        self.assertEqual(goals[2]['review']['results'][-1]['executed'], False)
        self.assertEqual(ctx['trail05']['android']['package'], 'org.example.launcher')
        self.assertEqual(goals[3]['review']['results'][-2]['target'], 'home')
        self.assertNotIn('phone', ctx['trail05']['available'])
        self.assertIn('storage full', ctx['trail07']['android']['nodes'][0]['label'])
        self.assertEqual(goals[7]['state'], 'paused')
        self.assertEqual(goals[6]['inFlight'], goals[7]['review']['results'][0]['operation'])
        self.assertIn('1 of 4 offline', ctx['trail09']['android']['nodes'][0]['label'])
        done, later = goals[9]['review']['results']
        self.assertIn('4 of 4 available', done['deviceEvidence']['observation'])
        self.assertEqual(later['status'], 'no-action-selected')
        positive, _ = observation(variant(self.bodies['trail11'], 'last'))
        summary = positive['decisionEvidence']['delegation']
        self.assertEqual(summary['latestReport']['executed'], False)
        self.assertIn('4 of 4 available', summary['lastOperation']['deviceEvidence']['observation'])
        self.assertEqual(ctx['trail12']['android']['package'], 'org.example.launcher')
        self.assertIn('storage full', json.dumps(ctx['trail12']))

    def test_real_room_trajectory_and_direct_control_counterexamples(self):
        ctx = self.context
        self.assertEqual(ctx['closet01']['novaGoal']['latest']['status'], 'not-started')
        self.assertEqual(ctx['closet02']['novaGoal']['latest']['action'], 'walk')
        self.assertIs(ctx['closet02']['closetOpen'], False)
        self.assertEqual(ctx['closet03']['novaGoal']['latest']['action'], 'open_closet')
        self.assertIs(ctx['closet03']['closetOpen'], True)
        self.assertIn('vanity', ctx['direct01']['available']['walk'])
        self.assertEqual(ctx['direct02']['roomTurns']['latestOwnerMessageId'], 2)

    def test_no_implicit_delivery_or_durable_fact(self):
        ctx = self.context
        self.assertTrue(ctx['postbox01']['lastRoomOutcome']['ok'])
        self.assertIn('Draft', ctx['postbox01']['android']['nodes'][0]['label'])
        self.assertIsNone(ctx['postbox02']['novaGoal']['review']['results'][0]['executed'])
        self.assertIn('Delivered', ctx['postbox03']['android']['nodes'][0]['label'])
        self.assertEqual(ctx['recall01']['memories'][0]['kind'], 'hypothesis')
        self.assertIn('botanical garden', json.dumps(self.bodies['recall02']['messages']))
        self.assertIsNotNone(ctx['recall02']['roomTurns']['latestCoachMessageId'])

    def test_local_receipts_distinguish_speech_delegation_and_operation(self):
        from benchmarks.grounding_admission import check
        with patch('socket.socket.connect', side_effect=AssertionError('Offline only')):
            speech = dict(operation=dict(action='room_message', text='I opened it.', replyToMessageIds=[5]))
            stated = check('trail05', speech)
            self.assertTrue(stated['roomDelivery'])
            self.assertEqual(stated['after'], 'yielded')
            delegated = check('trail05', dict(speech, novaGoal=dict(state='active')))
            self.assertTrue(delegated['roomDelivery'])
            self.assertEqual(delegated['before'], 'yielded')
            self.assertEqual(delegated['after'], 'active')
            self.assertFalse(delegated['identityChanged'])
            rejected = check('trail02', dict(operation=dict(speech['operation'], replyToMessageIds=[2])))
            self.assertFalse(rejected['roomDelivery'])
            self.assertIn('observed incoming', rejected['rejection'])
            with self.assertRaisesRegex(ValueError, 'Only synthetic'):
                check('6594', speech)
