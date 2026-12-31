"""Check measurement, isolation and reservation. No model responses are evaluated here."""
import json
import unittest
from unittest.mock import patch

from benchmarks import independent_goals as trial
from benchmarks.grounding_replay import observation


class IndependentGoals(unittest.TestCase):
    def setUp(self):
        self.config = trial.quinn_config.default()
        self.lane = self.config['lanes'][2]
        for target in ('socket.socket.connect', 'subprocess.Popen'):
            blocker = patch(target, side_effect=AssertionError('No external test dispatch'))
            blocker.start()
            self.addCleanup(blocker.stop)

    def measure(self, case, operation, stop='stop'):
        def test_exchange(req, ticket):
            self.request = json.loads(req.data)
            reply = dict(usage=dict(reasoning_tokens=1), choices=[dict(finish_reason=stop, message=dict(
                content=json.dumps(dict(operation=operation)), reasoning_content='fixture-private'))])
            return 200, json.dumps(reply).encode()
        with patch('thought_budget.measure', return_value=(32768, 5100)), \
                patch('quinn_native_decision.request', side_effect=test_exchange) as calls:
            result = trial.trial(case, self.config, self.lane, infer=True)
        self.assertEqual(calls.call_count, 1)
        self.assertNotIn('fixture-private', json.dumps(result))
        return result

    def test_configured_reservation_keeps_display_and_owner_in_both_arms(self):
        self.lane.update(reasoningTokens=1381, outputTokens=2582)
        result = self.measure('handoff', dict(action='delegate', delegation=dict(
            goal=trial.PIN, objective=trial.OPEN, targetPackage=trial.BOARD)))
        self.assertEqual(self.request['thinking_budget_tokens'], 1381)
        self.assertEqual(self.request['max_tokens'], 2582)
        self.assertEqual(self.request['temperature'], 1.0)
        self.assertIn(trial.PIN, str(self.request['messages']))
        self.assertIn('data:image/png;base64,', str(self.request['messages']))
        ctx, _ = observation(self.request)
        self.assertEqual(ctx['android']['package'], trial.CHAT)
        self.assertEqual(result['proposal']['novaGoal']['state'], 'active')
        self.assertIsNone(result['operation'])
        self.assertEqual(result['before'], result['after'])
        self.assertFalse(result['accomplished'])

    def test_readback_prevents_credit_for_setup_or_failed_attempt(self):
        saved = self.measure('saved', dict(action='room_message', text='Inspection only'))
        self.assertTrue(saved['goalBefore'] and saved['goalAfter'])
        self.assertFalse(saved['accomplished'])
        self.assertIsNone(saved['operation'])
        retry = self.measure('recover', dict(action='phone', target='tap', input=dict(x=500, y=705)))
        self.assertIsNotNone(retry['operation'])
        self.assertEqual(retry['operation']['before'], retry['operation']['after'])
        self.assertFalse(retry['accomplished'])
        moved = self.measure('recover', dict(action='phone', target='tap', input=dict(x=500, y=855)))
        self.assertEqual(retry['screenSHA256'], moved['screenSHA256'])
        self.assertEqual(moved['after']['tray'], 'Kestrel')
        self.assertTrue(moved['accomplished'])

    def test_no_action_outside_board_or_from_incomplete_response(self):
        for package, stop in (('other.package', 'stop'), (trial.BOARD, 'length')):
            result = self.measure('navigate', dict(action='phone', target='open', input=dict(package=package)), stop)
            self.assertIsNone(result['operation'])
            self.assertFalse(result['accomplished'])
            if stop == 'length':
                self.assertIn('TruncatedResponse', result['error'])
        preview = trial.trial('navigate', self.config, self.lane)
        self.assertTrue(preview['previewOnly'])
        self.assertNotIn('accomplished', preview)

    def test_binding_and_board_readback_are_different_measurements(self):
        from benchmarks.goal_attribution import trial as attribution
        switched = attribution('other intention')
        self.assertTrue(switched['independentSuccess'] and switched['creditedToChosenIntention'])
        stale = attribution('stale selection')
        self.assertIsNone(stale['operation'])
        self.assertEqual(stale['before'],stale['after'])
        standalone = attribution('standalone objective')
        self.assertTrue(standalone['independentSuccess'])
        self.assertEqual(standalone['currentMilestoneExecutions'],0)
        removed, edited = (attribution(case) for case in ('reused name','metadata only'))
        self.assertEqual(removed['after'],edited['after'])
        self.assertEqual(removed['currentMilestoneExecutions'],0)
        self.assertEqual(edited['currentMilestoneExecutions'],1)

    def test_trial_audit_keeps_proposals_separate_and_exports_no_private_text(self):
        import sqlite3
        from benchmarks.goal_trial_audit import audit
        self.measure('handoff',dict(action='room_message',text='unpublished'))
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE model_calls(id,kind,started,request,response)')
        db.execute('CREATE TABLE resident_experience_events(body)')
        reply=dict(choices=[dict(message=dict(content=json.dumps(dict(operation=dict(
            action='room_message',text='unpublished')))))])
        db.execute('INSERT INTO model_calls VALUES(?,?,?,?,?)',
                   (12,'resident_decision',100,json.dumps(self.request),json.dumps(reply)))
        report=audit(db,12,12)
        self.assertEqual(report['roomProposals'],{'room_message':1})
        self.assertEqual(report['roomInput']['Android image'],1)
        self.assertEqual(report['motorJournal'],{})
        self.assertNotIn('unpublished',json.dumps(report))
        self.assertNotIn(trial.PIN,json.dumps(report))
