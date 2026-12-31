"""Verify the real resident dispatch, not just a sampler dictionary."""
import copy
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import brain
import quinn_config as q
import quinn_local as local
import thought_budget
from test_quinn_local import native
from test_resident_capacity import sample

PRESET = dict(temperature=1.0, top_p=.95, top_k=20, min_p=0.0,
              presence_penalty=1.5, repeat_penalty=1.0, reasoning_effort='high')

class GeneralReasoning(unittest.TestCase):
    def test_native_alias_and_awake_depths(self):
        for depth, budget in [('critical',4096),('deep',8192)]:
            with self.subTest(depth=depth):
                state=dict(sample(depth),requestedReasoningTokens=budget)
                body,guide,context,frames=brain.resident_payload(
                    {},state,None,None,None,q.MODEL_ALIAS,None)
                self.assertEqual({k:body[k] for k in PRESET},PRESET)
                self.assertEqual(body['thinking_budget_tokens'],budget)
                final,_=brain.resident_wire(body,guide,context,frames)
                self.assertIn('operation',final['response_format']['json_schema']['schema']['properties'])
                self.assertIn('explore the atlas',final['messages'][-1]['content'])
        for depth in ('quick','reflect'):
            body,*_=brain.resident_payload({},sample(depth),None,None,None,q.MODEL_ALIAS,None)
            self.assertEqual(body['temperature'],.69)
            self.assertNotIn('repeat_penalty',body)
        other,*_=brain.resident_payload({},sample('deep'),None,None,None,'other-model',None)
        self.assertEqual(other['temperature'],.69)
        self.assertNotIn('repeat_penalty',other)

    def test_native_explicit_lane_final_wire_preserves_token_budget_and_schema(self):
        for depth,budget in [('critical',4096),('deep',8192)]:
            with self.subTest(depth=depth),tempfile.TemporaryDirectory() as tmp:
                path=Path(tmp)
                ctl=local.Controller(path,q.MODEL_ALIAS,2,native=native())
                cfg=q.default()
                cfg['lanes']=[q.lane('qualified-'+depth,'owner-role',depth,budget,effort='low')]
                ctl.store.submit(cfg,0);ctl.refresh()
                exe=ctl.admit(*ctl.plan([])[0],'native-call','observe',0)
                svc=SimpleNamespace(data=path,brain={},world=SimpleNamespace(lock=threading.RLock()),quinn_controller=ctl)
                svc.thought_budget=thought_budget.SharedContext(lambda _:None,threading.Event())
                meta=dict(thoughtId='native-call',thoughtLane=1,thoughtLaneId=exe['id'],thinkingDepth=depth,
                          requestedReasoningTokens=budget,quinnLane=dict(exe['row'],explicit=True,generation=1),_quinnExecution=exe)
                def refresh():return dict(observation=dict(sample(depth),**meta),eyes=None,screen=None)
                enter=ctl.native_enter
                with patch.object(ctl,'native_enter',side_effect=lambda x,t,i,attest:enter(x,t,i,attest=False)),patch.object(thought_budget,'measure',return_value=(32768,4900)),patch.object(brain,'_complete',return_value={'operation':{'action':'think'}}) as wire:
                    brain.resident_choose(dict(model=q.MODEL_ALIAS,slot=False,vision=False),meta,service=svc,refresh=refresh)
                b=wire.call_args.args[0]
                self.assertEqual({k:b[k] for k in PRESET},PRESET)
                self.assertEqual(b['thinking_budget_tokens'],budget)
                self.assertEqual(b['max_tokens'],budget+thought_budget.FINAL_RESERVE)
                self.assertNotIn('repetition_penalty',b)
                self.assertEqual(svc.brain['laneUsage']['quinn:'+exe['id']]['allocated'],budget)
                self.assertEqual(svc.brain['laneUsage']['quinn:'+exe['id']]['window'],32768)
                self.assertIn('operation',b['response_format']['json_schema']['schema']['properties'])
                self.assertIn('explore the atlas',b['messages'][-1]['content'])

    def test_deliberately_disabled_reasoning_and_other_model_unchanged(self):
        for model,effort,budget,depth in [(q.MODEL_ALIAS,'none',8192,'deep'),
                (q.MODEL_ALIAS,'off',8192,'critical'),(q.MODEL_ALIAS,'low',0,'deep'),
                ('other-model','low',4096,'critical'),(q.MODEL_ALIAS,'low',256,'reflect')]:
            original=dict(model=model,temperature=.69,reasoning_effort=effort,thinking_budget_tokens=budget)
            self.assertEqual(brain.qwen_general_reasoning(original,depth),original)

    def test_deep_sleep_uses_same_sampling_without_added_actions(self):
        body=dict(model=q.MODEL_ALIAS,temperature=.69,thinking_budget_tokens=8192,reasoning_effort='low')
        guide='neutral review';context={'sleepWindow':True,'available':{'think':[]}};frames=[]
        with patch('resident_dream.payload',return_value=(body,guide,context,frames)):
            new,g,c,f=brain.resident_payload({},context,None,None,None,q.MODEL_ALIAS,None)
        self.assertEqual({k:new[k] for k in PRESET},PRESET)
        self.assertEqual(new['thinking_budget_tokens'],8192)
        self.assertEqual(c,context)
        self.assertEqual(g,guide)
        self.assertEqual(f,frames)
