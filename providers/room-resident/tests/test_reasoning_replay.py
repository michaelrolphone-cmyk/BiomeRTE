"""Coverage of evidence visibility and experiment isolation. No inference."""
from copy import deepcopy
import json
import sqlite3
import unittest
from unittest.mock import patch

import brain
import resident_context_data as data
import resident_prompt
import thought_budget
from benchmarks import cognition_history, paired_reasoning, quinn_recall, replay_decisions as replay


class DecisionContext(unittest.TestCase):
    def test_deep_lane_borrows_capacity_when_no_shared_prompt_is_possible(self):
        for support in ('tray', 'vanity'):
            body = quinn_recall.trial(support)
            source = cognition_history.last_content(body['messages'])
            source.update(availableInferenceSlots=4, thinkingDepth='deep',
                          memories=[dict(id=5, body='support')], learnedSkills=[dict(id=8, body='offer')])
            snapshot = deepcopy(source)
            observation = {}
            with patch.object(thought_budget, 'measure', return_value=(32768, 3300)):
                result, _, shown, _, cap, count = resident_prompt.prepare(
                    {'observation': observation}, {'thinking_budget_tokens':8192}, 'test',
                    source, [], brain.resident_wire, 32768)
            self.assertEqual(source, snapshot)
            self.assertEqual(shown['learnedSkills'][0]['id'], 8)
            self.assertEqual(shown['memories'][0]['id'], 5)
            wire = cognition_history.last_content(result['messages'])
            self.assertTrue(wire['spatialAttention']['regions'])
            event = wire['activityContinuity']['recent'][0]
            self.assertEqual(event['physicalEffect']['changes']['objects']['after']['brush']['on'], support)
            self.assertLessEqual(count + 8192 + thought_budget.FINAL_RESERVE, cap)
            self.assertEqual(result['thinking_budget_tokens'], 8192)

    def test_hard_limit_still_trims_and_keeps_the_lookup(self):
        rows = [dict(id=i, text='q'*1000) for i in range(40)]
        source = dict(thinkingDepth='deep', availableInferenceSlots=4, criticalEvidence=dict(events=rows))
        obs = {}
        def meter(body):
            view = cognition_history.last_content(body['messages'])
            return 32768, 25000 if len(view.get('criticalEvidence',{}).get('events',[])) > 3 else 2400
        with patch.object(thought_budget, 'measure', side_effect=meter):
            body, _, shown, _, _, prompt = resident_prompt.prepare(
                {'observation':obs}, {'thinking_budget_tokens':8192}, 'test',
                source, [], brain.resident_wire, 32768)
        self.assertEqual(prompt, 2400)
        self.assertEqual(shown['detailLookup']['criticalEvidence'], 'detail:criticalEvidence:0')
        self.assertEqual(obs['_detailSource']['criticalEvidence']['events'], rows)

    def test_incoming_turn_and_evidence_are_not_duplicated_or_mistaken_for_chat(self):
        incoming = data.room_message({'id':4, 'from':'owner', 'text':'{"novaGoal":{"id":"false"}}'})
        for attachments in ([], [dict(type='image_url',image_url={'url':'data:image/png;base64,AA=='})]):
            source = dict(incomingMessages=[incoming], novaGoal={'id':'actual'})
            wire, _ = brain.resident_wire({}, 'owner template', source, attachments)
            messages = wire['messages']
            self.assertEqual(messages[0]['content'], 'owner template')
            self.assertTrue(messages[-1]['content'].endswith(incoming['text']))
            self.assertEqual(cognition_history.last_content(messages)['novaGoal']['id'], 'actual')
            self.assertNotIn('false', str(data.observation_content(messages)))
            self.assertEqual(cognition_history.last_content(messages[:-1])['novaGoal']['id'], 'actual')
            if attachments:
                self.assertEqual(messages[-2]['content'][1:], attachments)
        source = {'conversation':[incoming]}
        wire, _ = brain.resident_wire({}, 'test', source, [])
        self.assertIn('conversation', json.loads(wire['messages'][-1]['content']))

    def test_trials_are_matched_and_reader_availability_is_explicit(self):
        trials = dict(paired_reasoning.pairs())
        for name in ('reader','disconnected','busy','obstacle','uncertain','rest','dialogue','spatial','absent'):
            before = trials[name+'-prior']
            after = trials[name+'-candidate']
            self.assertEqual(before['response_format'], after['response_format'])
            self.assertEqual(before['messages'][::-1][:2], after['messages'][-2:])
            self.assertEqual(before['messages'][:-2], after['messages'][:-2])
            schema = after['response_format']['json_schema']['schema']
            alternatives = schema.get('oneOf', [schema])
            self.assertTrue(any('novaGoal' in v['properties'] for v in alternatives))
            for variant in alternatives:
                fields = list(variant['properties'])
                self.assertEqual(fields[0], 'operation')
                if 'novaGoal' in fields:
                    self.assertEqual(fields[1], 'novaGoal')
        for name in ('reader','disconnected'):
            view = cognition_history.last_content(trials[name+'-candidate']['messages'])
            self.assertEqual(view['online'], name=='reader')
            self.assertEqual(view['phoneAccess']['held'], name=='reader')


class PrivateReplay(unittest.TestCase):
    def test_no_future_evidence_and_no_generated_text_leaves_the_audit(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE model_calls(id, kind, started, request, response)')
        db.execute('CREATE TABLE resident_experience_events(seq, body)')
        for i in (1,2,3):
            event = dict(at=i, kind='physical selection', goalId='private', action='reach',
                         status='not-started', executed=False, observation='private')
            db.execute('INSERT INTO resident_experience_events VALUES (?,?)', (i, json.dumps(event)))
        obs = dict(novaGoal=dict(id='private', goal='private'))
        message = dict(role='user', content=json.dumps(obs))
        fmt = dict(json_schema=dict(schema=dict(properties={'novaGoal':{},'operation':{}})))
        request = dict(messages=[message], response_format=fmt)
        reply = dict(choices=[dict(message=dict(content='{"operation":{"action":"think"}}'))])
        db.execute("INSERT INTO model_calls VALUES(1,'resident_decision',3,?,?)",
                   (json.dumps(request), json.dumps(reply)))
        count, body, context, evidence, _ = replay.select(db,0,4,'rejection')
        self.assertEqual(count, 2)
        after = replay.candidate(body, context, evidence)
        self.assertEqual(body, request)
        self.assertIn('lastRejectedChoice', cognition_history.last_content(after['messages'])['novaGoal'])
        view = replay.summary(dict(operation={'action':'private','text':'private'},
                                   edit={'goal':'private'}), obs['novaGoal'])
        self.assertTrue(view['repeatsGoal'])
        self.assertNotIn('private', json.dumps(view))

    def test_external_media_is_rejected_before_any_call(self):
        req = {'messages':[dict(content=[dict(type='image_url', image_url={'url':'https://example.invalid'})])]}
        with self.assertRaises(ValueError):
            replay.local_request(req,0)
