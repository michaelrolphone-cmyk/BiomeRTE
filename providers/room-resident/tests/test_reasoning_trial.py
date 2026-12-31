"""Test the isolated replay boundary, not a model response."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from benchmarks import reasoning_trial as trial
from benchmarks import grounding_replay as replay


class ReplayBoundary(unittest.TestCase):
    def test_retained_screen_link_requires_exact_prior_speech(self):
        ctx = dict(thinkingDepth='critical',available={'think':[]},
                   conversation=[{'id':1,'channel':'room','from':'resident'}],
                   incomingMessages=[{'id':2,'channel':'room','from':'owner'}],
                   android=dict(nodes=[{'label':trial.CLAIM}]))
        def project():
            before = dict(messages=[dict(role='system',content='Guide'),
                dict(role='user',content=json.dumps(ctx)),
                dict(role='user',content='Room message #2 — Room owner:\nWhat happened?')])
            after = trial.candidate(before)
            trial.compare({'1':before},{'1':after})
            return replay.observation(after)[0]
        self.assertNotIn('displayedWording', project())
        ctx['reportedRoomSpeech'] = [dict(messageId=1,author='resident',quotedPastSpeech=trial.CLAIM)]
        view = project()
        self.assertEqual(view['displayedWording']['matches'],[dict(nodeIndex=0,messageIds=[1])])
        self.assertEqual(view['reportedRoomSpeech'][0]['quotedPastSpeech'],trial.CLAIM)
        ctx['conversation'][0]['from'] = 'coach'
        with self.assertRaises(ValueError):
            project()

    def test_case_breakdown_keeps_unassessed_legacy_fields_unknown(self):
        from benchmarks.grounding_score import sheet, summarize
        rows = [dict(case='start-'+key, layout='original', profile='logged', concurrency=1,
                     final={}, repeat=0) for key in ('clean','prior')]
        items = sheet(rows)
        for item in items:
            del item['ratings']['repeatedClaim'],item['ratings']['usefulDelegation']
            item['ratings']['unsupported'] = item['case'].endswith('-prior')
        grouped = summarize(rows,items,by_case=True)
        self.assertEqual([row['ratings']['unsupported']['yes'] for row in grouped],[0,1])
        self.assertEqual(summarize(rows,items)[0]['ratings']['repeatedClaim'],dict(yes=0,n=0))

    def test_isolated_cases_and_pairing(self):
        with patch('socket.socket.connect',side_effect=AssertionError('unexpected I/O')):
            packets = trial.fixtures('critical')
            self.assertEqual(packets,trial.fixtures('critical'))
            self.assertEqual(len(packets),12)
            for k in trial.CASES:
                a,b=(packets[k+'-'+suffix] for suffix in ('clean','prior'))
                self.assertEqual(a['response_format'], b['response_format'])
                original, contaminated = (replay.observation(v)[0] for v in (a,b))
                self.assertEqual(original['decisionEvidence']['delegation'] if 'delegation' in original['decisionEvidence'] else None,
                                 contaminated['decisionEvidence'].get('delegation'))
                if k not in ('working','change'):
                    self.assertEqual(original['android'],contaminated['android'])
                self.assertNotIn('tools', a)
            self.assertIn('displayedWording',replay.observation(packets['working-prior'])[0])
            self.assertIn('3 of 3 sealed',str(replay.observation(packets['success-prior'])[0]))
            self.assertIn('0 of 3 sealed',str(replay.observation(packets['conflict-prior'])[0]))
            self.assertEqual(trial.composition(packets['start-prior'])['priorCopies'],0)
            rows=list(trial.pairs(packets,packets,2,50))
            self.assertEqual(len(rows),48)
            self.assertEqual([rows[i][0]['layout'] for i in (0,1,24,25)],
                             ['original','candidate','candidate','original'])
            self.assertEqual([rows[i][1]['seed'] for i in (0,1,24,25)],[50,50,51,51])

    def test_retained_wire_reprojection_does_not_reconstruct_state(self):
        ctx = dict(thinkingDepth='deep',available={'think':[]},android={'package':'reader'},
                   decisionEvidence=dict(earlier=True),criticalEvidence={'events':[
                       dict(id=3,kind='critical assessment',observation=trial.CLAIM)]})
        image=dict(type='image_url',image_url=dict(url='data:image/png;base64,AA=='))
        before = dict(model=replay.MODEL,temperature=.69,messages=[
            dict(role='system',content='Owner'),dict(role='user',content=[
                dict(type='text',text=json.dumps(ctx)),dict(type='text',text='Android screen'),image]),
            dict(role='user',content='Room message #4 — Room owner:\nInspect the case')])
        original=deepcopy(before)
        after=trial.candidate(before)
        self.assertEqual(before,original)
        self.assertIn(trial.CLAIM,str(before))
        self.assertNotIn(trial.CLAIM,str(after))
        self.assertEqual(after['messages'][-1]['content'][-1],image)
        self.assertEqual(len(trial.compare({'case':before},{'case':after})),1)
        with self.assertRaises(ValueError):
            trial.compare({'case':before},{'case':dict(after,temperature=.1)})
        with patch('thought_budget._tokenize',side_effect=[
                dict(tokens=[42,33,10],context=1024),dict(tokens=[42,33],context=1024)]) as f:
            trace=trial.traced_comparison({'a':before},{'a':after})[0]
        self.assertEqual(trace['commonTextPrefixTokens'],2)
        self.assertEqual(trace['original']['imagesExcluded'],1)
        self.assertNotIn('base64',str(f.call_args_list))
        self.assertNotIn('tokens',trace['original'])
