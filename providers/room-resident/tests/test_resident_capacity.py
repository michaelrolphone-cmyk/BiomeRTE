"""Isolated admission replay. No contacts, model servers or live account calls."""
import copy
import io
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import brain
import model_log
import resident_prompt
import thought_budget
from resident_wire_compact import size
from world import World


def sample(depth):
    return dict(thinkingDepth=depth, availableInferenceSlots=4,
        requestedReasoningTokens=brain.reasoning_request(depth,None),
        thoughtLane=1+list(thought_budget.STARTING).index(depth),
        available={'text':[], 'walk':['door','desk'], 'phone':['tap','open','install']},
        android=dict(package='org.example.launcher',apps=['org.example.reader'],
                     catalog=['org.example.atlas'],nodes=[dict(label='Library',x=200,y=400)]),
        memories=[dict(id=1,note='I guessed the atlas was ready.',kind='fact')],
        incomingMessages=[dict(id=42,text='Can we explore the atlas?',**{'from':'owner'})],
        roomTurns={'latestOwnerMessageId':42},
        residentMind=dict(decisions=[dict(action='think',depth='quick') for _ in range(9)],
            observations=[dict(action='walk',target='place'+str(i),at=i,observation='past '+str(i)) for i in range(160)]
            +[dict(action='phone',target='open',at=180,operation='a',confidence='not executed',observation='Package unavailable')]),
        mediaCatalog=dict(syncedFiles=[{'file':f'{i:032x}.mp4','capturedAt':i} for i in range(800)]),
        faceChannels={str(i):i/1000 for i in range(1000)})


def replay(depth, measure, slots=4):
    observation = sample(depth)
    observation['availableInferenceSlots']=slots
    bundle = dict(observation=observation)
    body,guide,c,frames=brain.resident_payload({},observation,None,None,None,'isolated',None)
    before,_ = brain.resident_wire(copy.deepcopy(body),guide,copy.deepcopy(c),frames)
    with patch.object(thought_budget,'measure',side_effect=measure):
        final,_,sent,_,_,prompt = resident_prompt.prepare(bundle,body,guide,c,frames,brain.resident_wire,32768)
    return before,final,sent,bundle['observation'],prompt


class AdmissionReplay(unittest.TestCase):
    def test_audit_loss_and_advisory_request_have_independent_causes(self):
        # Reconstruct the reported arithmetic, not the user's private prompt.
        full=32768-thought_budget.FINAL_RESERVE-173
        pool=thought_budget.SharedContext(lambda _:None,threading.Event())
        with pool.reserve(4,32768,full,2048) as grant:
            self.assertEqual(grant,173)
        self.assertEqual(brain.reasoning_request('deep',30),2048)
        self.assertEqual(brain.reasoning_request('critical',900),900)
        self.assertEqual(brain.reasoning_request('quick',500),0)
        # Deliberately force the measured projection over the window until
        # optional telemetry is omitted. No estimate can overrule this meter.
        def meter(body):
            return 32768,full if '00000000000000000000000000000000.mp4' in str(body['messages']) else 5100
        before,final,sent,obs,prompt=replay('deep',meter)
        self.assertEqual(meter(before)[1],full)
        self.assertEqual(prompt,5100)
        with pool.reserve(4,32768,prompt,2048,protect_reasoning=True) as grant:
            self.assertEqual(grant,2048)
        self.assertEqual(sent['memories'][0]['kind'],'hypothesis')
        self.assertEqual(sent['actionFeedback'][-1]['confidence'],'not executed')
        self.assertEqual(sent['recentDecisions']['consecutiveThinkOnlyInHistory'],9)
        self.assertEqual(obs['transportObservedMessageIds'],[42])
        self.assertIn('room_message',sent['available'])
        self.assertIn('explore the atlas',final['messages'][-1]['content'])
        self.assertEqual(sent['android']['apps'],['org.example.reader'])
        self.assertEqual(before['response_format'],final['response_format'])

    def test_catalogue_page_and_original_are_preserved(self):
        before,final,c,obs,_=replay('reflect',lambda body:(32768,4900))
        self.assertLess(size(final['messages']),size(before['messages'])//2)
        self.assertEqual(len(obs['mediaCatalog']['syncedFiles']),800)
        ref=c['detailLookup']['mediaCatalog']
        fragments=[]
        while ref:
            receipt=resident_prompt.detail(obs['_detailSource'],ref,2200)
            fragments.append(receipt['record']['jsonFragment'])
            ref=receipt['next']
        self.assertEqual(json.loads(''.join(fragments)),obs['mediaCatalog'])
        with self.assertRaises(ValueError):
            resident_prompt.detail({'config':{'key':'private'}},'detail:config:0',100)

    def test_all_four_admissions_overlap_with_no_cache_overcommit(self):
        service=SimpleNamespace(data=None,brain={},world=SimpleNamespace(lock=threading.RLock()))
        pool=service.thought_budget=thought_budget.SharedContext(lambda _:None,threading.Event())
        gate=threading.Barrier(4,timeout=8)
        def infer(body,headers,kind):
            gate.wait()
            active=pool.snapshot()
            self.assertEqual(len(active['active']),4)
            self.assertLessEqual(active['reserved'],32768)
            gate.wait()
            return {'operation':{'action':'think'}}
        def run(depth):
            def refresh():
                return dict(observation=sample(depth),eyes=None,screen=None)
            return brain.resident_choose(dict(model='fixture',slot=False),{},service=service,refresh=refresh)
        from concurrent.futures import ThreadPoolExecutor
        with patch.object(thought_budget,'measure',return_value=(32768,5900)), \
             patch.object(brain,'complete_deliberation',side_effect=infer), ThreadPoolExecutor(4) as workers:
            results=list(workers.map(run,thought_budget.STARTING))
        self.assertEqual(len(results),4)
        self.assertEqual(pool.snapshot()['reserved'],0)
        self.assertEqual({m['depth']:m['allocated'] for m in service.brain['laneUsage'].values()},thought_budget.STARTING)

    def test_provider_metrics_omit_unreported_counts_and_retain_actual_consumption(self):
        from urllib.request import Request
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            ctx=model_log.context.set((root,'resident_decision'))
            marker=model_log.accounting.set(dict(lane=4,depth='deep',suggested=30,requested=2048,allocated=2048))
            try:
                result={'usage':{'prompt_tokens':4321,'completion_tokens':245,
                                 'completion_tokens_details':{'reasoning_tokens':202}}}
                response=io.BytesIO(json.dumps(result).encode())
                client=SimpleNamespace(open=lambda *a,**k:response)
                req=Request('http://127.0.0.1:1234',data=b'{}')
                model_log.complete(client,req,'isolated',json.loads)
                metrics=model_log.review(root,{'operation':'model-log'})['calls'][0]['metrics']
                self.assertEqual([metrics[k] for k in ('suggested','requested','allocated','reasoningTokens','completionTokens','inputTokens')],
                                 [30,2048,2048,202,245,4321])
                self.assertGreaterEqual(metrics['executionMs'],0)
                self.assertIsNone(model_log.usage(b'{}','isolated')['reasoningTokens'])
                self.assertIsNone(model_log.usage(b'{}','isolated')['inputTokens'])
            finally:
                model_log.context.reset(ctx)
                model_log.accounting.reset(marker)

    def test_busy_cache_waits_for_reasoning_instead_of_donating_it(self):
        pool=thought_budget.SharedContext(lambda _:None,threading.Event())
        done=threading.Event()
        grants=[]
        def competing():
            with pool.reserve(4,32768,17350,2048,protect_reasoning=True) as grant:
                grants.append(grant)
            done.set()
        with pool.reserve(1,32768,13000,0):
            t=threading.Thread(target=competing,daemon=True)
            t.start()
            with pool.cv:
                self.assertTrue(pool.cv.wait_for(lambda:4 in pool.waiting or done.is_set(),2))
            self.assertFalse(done.is_set())
        self.assertTrue(done.wait(3))
        self.assertEqual(grants,[2048])

    def test_delivered_chat_and_body_effect_are_separate_from_perception(self):
        with tempfile.TemporaryDirectory() as folder:
            w=World(Path(folder)/'room.sqlite',1,portrait=True)
            self.addCleanup(w.db.close)
            w.autonomous_resident=True
            mid=w.inbox('How is your sketch going?', 'neutral-42',2)
            o=w.observe(3)
            w.acknowledge_room_observation(o['incomingMessages'])
            o=w.observe(4)
            self.assertIsNone(o['roomTurns']['latestResidentMessageId'])
            o.update(thinkingDepth='quick',thoughtLane=1)
            _,_,context,_=brain.resident_payload({},o,None,None,None,'isolated',None)
            visible=resident_prompt.project(context,4096)
            self.assertIn(mid,sorted(
                r['id'] for k in resident_prompt.MESSAGES for r in visible.get(k,[])))
            self.assertIn('room_message',visible['available'])
            decision={'action':'text','text':'I am still choosing a color.','replyToMessageIds':[mid]}
            receipt=w.resident_correspondence(decision,o,5,operation='isolated-chat')
            self.assertTrue(receipt['ok'])
            self.assertEqual(w.resident_correspondence(decision,o,6,operation='isolated-chat'),receipt)
            self.assertEqual(w.db.execute("SELECT count(*) FROM messages WHERE sender='resident'").fetchone()[0],1)
            self.assertIsNone(w.s.get('activity'))

