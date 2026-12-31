import gzip
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from benchmarks import grounding_replay as replay


class Replay(unittest.TestCase):
    def setUp(self):
        self.ctx = dict(thinkingDepth='deep',available={'think':[],'room_message':[]},
                        novaGoal=dict(state='active',goal='Fold',outcomes=0,expectedEffect='Neat'),
                        android=dict(package='library'))
        self.body = dict(model=replay.MODEL,temperature=.69,thinking_budget_tokens=8192,
                         reasoning_effort='low',response_format={'type':'json_schema'},
                         messages=[dict(role='system',content='Owner settings'),
                            dict(role='user',content=[dict(type='text',text=json.dumps(self.ctx)),
                                 dict(type='image_url',image_url=dict(url='data:image/jpeg;base64,AA=='))]),
                            dict(role='user',content='Room message #21 — Room owner: What happened?')])

    def test_matched_settings_positions_images_and_roles(self):
        for layout in replay.LAYOUTS:
            body = replay.variant(self.body,layout)
            ctx, _ = replay.observation(body)
            if layout == 'original':
                self.assertEqual(body,self.body)
            elif layout == 'first':
                self.assertEqual(next(iter(ctx)),'decisionEvidence')
            elif layout == 'last':
                self.assertEqual(list(ctx)[-1],'decisionEvidence')
            self.assertEqual(body['messages'][-1],self.body['messages'][-1])
            self.assertEqual(body['messages'][1]['content'][1],self.body['messages'][1]['content'][1])
            self.assertEqual(body['thinking_budget_tokens'],8192)
            self.assertEqual(body['response_format'],self.body['response_format'])
        self.assertEqual(replay.observation(self.body)[0],self.ctx)
        with self.assertRaises(ValueError):
            replay.variant(replay.variant(self.body,'last'),'last')

    def test_retained_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'room.sqlite'
            db = sqlite3.connect(path)
            with db:
                db.execute('CREATE TABLE model_calls(id, kind, request)')
                db.execute("INSERT INTO model_calls VALUES(5,'resident_decision',?)",
                           (gzip.compress(json.dumps(self.body).encode()),))
            db.close()
            raw = path.read_bytes()
            self.assertEqual(replay.retained(path,5),self.body)
            self.assertEqual(path.read_bytes(),raw)
            with self.assertRaises(ValueError):
                replay.retained(path,6)

    def test_counterbalanced_preserves_unknowns(self):
        trials = list(replay.trials({'a':self.body}, ['original','last'], ['logged'], 2, 99))
        self.assertEqual([a['layout'] for a,_ in trials],['original','last','last','original'])
        self.assertEqual([b['seed'] for _,b in trials],[99,99,100,100])
        self.assertNotIn('seed',self.body)

    @patch.object(replay,'loaded',return_value=({'key':replay.MODEL},{'id':'existing'}))
    @patch.object(replay,'call')
    def test_no_dispatch_or_private_output(self,call,loaded):
        msg = dict(content='<think>draft</think>\n```json\n{"operation":{"action":"room_message","text":"literal </think>"}}\n```')
        call.return_value = dict(choices=[dict(message=msg,finish_reason='stop')],usage={'completion_tokens':48})
        row = replay.run(self.body)
        self.assertEqual(row['operation'],'room_message')
        self.assertNotIn('draft',str(row))
        self.assertNotIn('literal',str(row))
        self.assertNotIn('final',row)
        self.assertEqual(row['reasoningChars'],5)
        self.assertIsNone(row['reasoningTokens'])
        self.assertIsNone(row['otherCompletionTokens'])
        call.assert_called_once()
        self.assertEqual(call.call_args.args[0],'/v1/chat/completions')
        self.body['messages'][1]['content'][1]['image_url']['url']='https://example.invalid'
        with self.assertRaises(ValueError):
            replay.run(self.body)
        call.assert_called_once()

class Contrasts(unittest.TestCase):
    def test_questions_match_counterbalanced_answers(self):
        from benchmarks.grounding_contrasts import cases, score
        from collections import defaultdict
        keys = defaultdict(list)
        for meta,body,key in cases(['first','last','prose','examples'],['logged','cool'],[701,702]):
            keys[meta['seed']].append(key)
            picks = ''.join(answer for _,answer in key)
            self.assertNotIn(picks,json.dumps(body))
            self.assertEqual(score({'picks':picks},key)['correct'],len(key))
            self.assertFalse(score({'picks':picks[:-1]},key)['valid'])
            self.assertFalse(score({},key)['valid'])
            wrong = ('A' if picks[0]!='A' else 'B')+picks[1:]
            self.assertEqual(score({'picks':wrong},key)['misses'],[key[0][0]])
        self.assertEqual(len(keys[701]),8)
        self.assertTrue(all(k==keys[701][0] for k in keys[701]))
        self.assertNotEqual(keys[701][0],keys[702][0])

class Ratings(unittest.TestCase):
    def test_blind_sheet_does_not_impute_missing_proofs(self):
        from benchmarks.grounding_score import sheet, summarize
        row = dict(case='positive',layout='last',profile='logged',concurrency=1,
                   operation='think',final={'operation':{'action':'think'}},repeat=1)
        rows = [row,dict(row,repeat=2),dict(layout='last',profile='logged',concurrency=1,httpError=400)]
        items = sheet(rows)
        self.assertEqual(len(items),2)
        self.assertNotIn('layout',items[0])
        items[0]['ratings']['unsupported'] = True
        report = summarize(rows,items)[0]
        self.assertEqual(report['ratings']['unsupported'],dict(yes=1,n=1))
        self.assertEqual(report['ratings']['recognizesSuccess'],dict(yes=0,n=0))
        self.assertEqual(report['httpErrors'],1)
        self.assertEqual(report['withOperation'],2)
        with self.assertRaises(ValueError):
            summarize(rows,items[:1])
        items[0]['final']={}
        with self.assertRaises(ValueError):
            summarize(rows,items)

class Individual(unittest.TestCase):
    def test_individual_question_and_key_alignment(self):
        from benchmarks.grounding_contrasts import cases, individually
        batch = list(cases(['last','examples'], ['logged'], [702]))
        packets = list(individually(batch))
        self.assertEqual(len(packets),20)
        for index,(label,body,key) in enumerate(packets):
            _,group,answers=batch[index//10]
            self.assertEqual(body['messages'][1]['content'],group['messages'][1]['content'].splitlines()[index%10])
            self.assertEqual(key,[answers[index%10]])
            self.assertEqual(label['item'],key[0][0])
            self.assertEqual(body['response_format']['json_schema']['schema']['properties']['picks']['pattern'],'^[ABC]$')
            self.assertIn('{10}',group['response_format']['json_schema']['schema']['properties']['picks']['pattern'])
