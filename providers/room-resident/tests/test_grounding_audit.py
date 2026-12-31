"""Exercise correlation and redaction on recorded-wire shaped fixtures."""
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from benchmarks import grounding_audit as audit
import model_log
import resident_experience


class GroundingAudit(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'room #1.sqlite'
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        model_log.init(self.db)
        self.db.execute("CREATE TABLE vault_notes(id INTEGER, title TEXT, body TEXT, kind TEXT, stamp REAL, archived INTEGER)")
        resident_experience.initialize(self.db, {})
        self.db.execute('CREATE TABLE messages(id INTEGER PRIMARY KEY, sender TEXT)')
        self.db.execute("INSERT INTO messages VALUES(12,'resident')")
        self.db.execute("INSERT INTO vault_notes(kind,stamp) VALUES('private', 1002)")

    def call(self, i, start, ms, ctx, reply=None, metrics=None):
        observation = json.dumps(ctx, ensure_ascii=False)
        req = dict(messages=[dict(role='system', content='private'),
                              dict(role='user', content=[dict(type='text', text=observation)]),
                              dict(role='user', content='Room message #11 — Room owner:\nprivate')],
                   temperature=.69, thinking_budget_tokens=500, reasoning_effort='low')
        request = gzip.compress(json.dumps(req).encode())
        self.db.execute("INSERT INTO model_calls(id,started,elapsed,kind,request,response) VALUES(?,?,?,'resident_decision',?,?)",
                        (i, start, ms, request, json.dumps(reply)))
        if metrics:
            self.db.execute('INSERT INTO resident_call_metrics VALUES(?,?)', (i, json.dumps(metrics)))
        return request, observation

    def event(self, at, kind, **data):
        resident_experience.put(self.db, dict(at=at, kind=kind, **data))

    def report(self):
        self.db.commit()
        original = self.path.read_bytes()
        result = audit.audit(self.path)
        self.assertEqual(original, self.path.read_bytes())
        self.assertNotIn('private', json.dumps(result))
        return result

    def test_no_creation_and_missing_log_window(self):
        missing = self.path.parent / 'missing'
        with self.assertRaises(sqlite3.OperationalError):
            audit.audit(missing)
        self.assertFalse(missing.exists())
        with self.assertRaises(ValueError):
            audit.audit(self.path, 12, 9)
        self.call(7200, 900, 3000, {})
        result = self.report()
        self.assertEqual(result['retained'], [7200, 7200])
        self.assertEqual(result['calls'], [])
        self.assertIsNone(result['timeline'])

    def test_minimal_effort_and_recorded_penalties(self):
        raw = self.call(6594, 1000, 5, {})[0]
        req = json.loads(gzip.decompress(raw))
        req.update(reasoning_effort='minimal', repeat_penalty=1.08, frequency_penalty=0)
        self.db.execute('UPDATE model_calls SET request=? WHERE id=6594', (json.dumps(req),))
        sampling = self.report()['calls'][0]['sampling']
        self.assertEqual(sampling['effort'], 'minimal')
        self.assertEqual(sampling['repeat_penalty'], 1.08)
        self.assertEqual(sampling['frequency_penalty'], 0)
        self.assertIsNone(sampling['repetition_penalty'])

    def test_receipts_are_separate_from_model_output_and_same_goal_concurrency(self):
        self.call(6592, 999, 2000, {})
        goal = dict(id='private goal', state='active', outcomes=0, expectedEffect='private prediction')
        ctx = dict(history=dict(android='private', novaGoal='private'), android=dict(package='org.biomerte.room'),
                   novaGoal=goal, physicalWork=dict(phase='native proposal'), available=dict(room_message=[]),
                   lastRoomOutcome=dict(transport='room-direct', ok=True, messageId=12, action='text'))
        proposal = dict(operation=dict(action='room_message', replyToMessageIds=[12], text='private claim'))
        reply = dict(choices=[dict(finish_reason='stop', message=dict(reasoning_content='private trace', content=json.dumps(proposal)))],
                     usage=dict(prompt_tokens=1200, completion_tokens=135, completion_tokens_details=dict(reasoning_tokens=100)))
        metrics = dict(thoughtId='private thought', laneId='private lane', depth='deep', requested=750, allocated=500, window=16384)
        request, observation = self.call(6594, 1000, 12000, ctx, reply, metrics)
        self.call(6595, 1012, 1800, dict(novaGoal=dict(goal, latest=dict(status='no-action-selected', executed=False))))
        self.event(1003.941, 'physical selection', goalId='private goal', executed=False, status='no-action-selected')
        self.event(1005, 'action result', goalId='private other', operation='op1', action='phone', target='home')
        self.event(1006, 'device observation', operation='op1', after=dict(package='private package'))
        self.event(1007, 'action result', goalId='private goal', action='phone', target='home', operation='op2',
                   confidence='input accepted', executed=True, goalOutcome='unverified')
        self.event(1009, 'device observation', operation='op2', after=dict(package='private package'))
        self.event(1014, 'decision and dispatch result', thoughtId='private thought', action='text', outcome='not executed',
                   feedback='Reply links must refer to observed incoming Room messages')
        result = self.report()
        first, second = result['calls']
        self.assertEqual(first['overlaps'], [6592])
        self.assertEqual(first['sameGoalDuringHttp'], [1, 4, 5])
        self.assertTrue(first['snapshot']['roomDelivered'])
        self.assertTrue(first['snapshot']['prediction'])
        self.assertEqual(first['snapshot']['outcomes'], 0)
        self.assertEqual(first['snapshot']['foreground'], result['roomPackageAlias'])
        self.assertEqual(first['requestSha256'], hashlib.sha256(request).hexdigest())
        self.assertEqual(first['positions']['startAndChars']['novaGoal'][0], len('private') + observation.rindex('"novaGoal"'))
        self.assertEqual(first['positions']['lastOwnerStart'], len('private') + len(observation))
        self.assertEqual(first['final']['linkedAuthors'], ['resident'])
        self.assertFalse(first['final']['proposal'])
        self.assertEqual(first['usage']['nonReasoningTokens'], 35)
        self.assertEqual(first['usage']['windowRemaining'], 16384-1335)
        self.assertEqual(result['lanes'][0]['knownMinMedianMax']['requested'], [1, 750, 750, 750])
        self.assertEqual(second['snapshot']['latest']['executed'], False)
        self.assertTrue(result['timeline'][-1]['invalidIncomingLink'])
        self.assertEqual(result['timeline'][-1]['thoughtCalls'], [6594])
        self.assertEqual(result['timeline'][3]['verb'], 'home')
        self.assertTrue(result['timeline'][3]['goalUnverified'])
        self.assertEqual(result['vaultNotesByStamp'], {'other': 1})

    def test_missing_token_or_event_evidence_is_unknown(self):
        self.db.execute('DROP TABLE resident_experience_events')
        self.db.execute('DROP TABLE resident_call_metrics')
        self.call(6594, 1000, None, {}, dict(choices=[dict(message=dict(content='<think>private</think>{"action":"think"}'))]))
        result = self.report()
        call, = result['calls']
        self.assertIsNone(call['overlaps'])
        self.assertIsNone(call['sameGoalDuringHttp'])
        self.assertIsNone(call['usage']['reasoningTokens'])
        self.assertIsNone(call['usage']['nonReasoningTokens'])
        self.assertEqual(call['final']['operation'], 'think')
        self.assertEqual(call['final']['traceChars'], 7)

    def test_fresh_proposal_shared_thought_and_real_delivery(self):
        self.db.execute('CREATE TABLE room_operation_receipts(operation TEXT PRIMARY KEY, outcome TEXT)')
        met = dict(thoughtId='private', depth='critical', lane=0, reasoningTokens=0,
                   reasoningSource='tokenized returned field')
        self.call(6594, 1111, 500, dict(novaGoal=dict(id='g')), metrics=met)
        self.call(6595, 1113, 500, dict(novaGoal=dict(id='g'), freshEvidence=dict(source='private')),
                  metrics=dict(met, reconsideration={'goalId': 'g'}))
        receipt = dict(id='private op', transport='room-direct', ok=True, messageId=14)
        self.db.execute('INSERT INTO room_operation_receipts VALUES(?,?)', ('private op', json.dumps(receipt)))
        self.event(1113.7, 'action result', operation='private op', thoughtId='private', action='text',
                   conversationReceipt=receipt)
        result = self.report()
        event, = result['timeline']
        self.assertTrue(event['delivered'])
        self.assertTrue(event['durableDelivery'])
        self.assertEqual(event['thoughtCalls'], [6594, 6595])
        self.assertEqual(result['calls'][1]['usage']['reasoningTokens'], 0)
        self.assertTrue(result['calls'][1]['reconsidered'])
        self.assertTrue(result['calls'][1]['freshEvidence'])
        self.assertEqual(result['lanes'][0]['calls'], 2)
