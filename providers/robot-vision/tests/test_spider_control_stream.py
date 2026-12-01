import asyncio
import json
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from spider_control_stream import CONTRACT, dispatch, serve
from biome_provider import stream_offers
from stream_sequences import StreamSequences


class SpiderControlStreamTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.grant = dict(authority='mac', epoch='epoch', generation=1, id='session',
                          lane='control', expires_at=time.time()+60)
        now = time.time()
        self.intent = {**self.grant, 'type':'desired','sequence':7,'issued_at':now-.1,'expires_at':now+.6,
                       'outputs':{'type':'spider.command','id':'sample','robot_id':'spider',
                                  'mode':'calibration','action':'save','offsets_deg':[-7,-5,-1,-1,4,6,-11,-1]}}

    def test_offers_are_isolated(self):
        cfg = dict(resource='robotvision.mac.test.spider',provider='test',slots=2,robot_id='spider',model='lafvin-spider')
        status = dict(state='running',streaming=dict(available=True,lanes=['vision','map']),
                      capabilities=['robot.motion.command'])
        vision, motion = stream_offers(cfg,status)
        self.assertEqual(vision["resource"], cfg["resource"])
        self.assertEqual(vision['configuration']['stream']['direction'],'provider_to_server')
        self.assertEqual((motion['contract'],motion['resource'],motion['state']),
                         (CONTRACT,cfg['resource']+'.motion','ready'))
        self.assertEqual(len(stream_offers({**cfg,'model':'rover','robot_id':'rover'},status)),2)

    async def test_native_desired_correlates_receipt_and_forwards_offsets(self):
        sent, calls = [], []
        class Wire:
            async def __aiter__(wire):
                yield json.dumps(self.intent)
            async def send(wire,message):
                sent.append(json.loads(message))
        def query(operation,inputs, *, deadline):
            self.assertLessEqual(deadline - time.monotonic(), .61)
            calls.append((operation,inputs))
            return dict(robot_id='spider',sequence=42,delivery='queued')
        await serve(Wire(),self.grant,StreamSequences(),query,'spider',time.time)
        self.assertEqual(calls[0],('robot.motion.command',{k:v for k,v in self.intent['outputs'].items()
                                                        if k not in ('id','type')}))
        self.assertEqual(sent[0]['type'],'ack')
        self.assertEqual(sent[0]['response']['id'],'sample')
        self.assertEqual(sent[0]['response']['result']['sequence'],42)

    def test_only_verified_attachment_can_supply_manual_placement(self):
        token = {"service_id":"site", "boot_epoch":"boot-21", "grant_generation":2}
        grant = dict(self.grant, controller_fence=token)
        query = lambda _, inputs, **kw: {"robot_id":"spider", "placement":inputs["controller_fence"]}
        result = dispatch(query,self.intent,grant,"spider",time.time)
        self.assertEqual(result["result"]["placement"],token)
        self.intent["outputs"]["controller_fence"] = dict(token, grant_generation=99)
        deny = dispatch(lambda *args,**kw:self.fail("untrusted placement"),self.intent,grant,"spider",time.time)
        self.assertEqual(deny["reason"],"stream_cannot_assert_session_custody")

    def test_reject_expiry_wrong_robot_and_stale_epoch(self):
        for mutate in ({'expires_at':time.time()-1},{'epoch':'old'},
                       {'outputs':{**self.intent['outputs'],'robot_id':'rover'}}):
            v=dispatch(lambda *_:self.fail('unexpected dispatch'),{**self.intent,**mutate},self.grant,'spider',time.time)
            self.assertEqual(v['type'],'spider.error')

    def test_uses_bounded_utc_when_available_and_rejects_out_of_window_inputs(self):
        now = time.time() + .18  # Bounded control UTC is ahead of the host's wall clock.
        self.intent.update(issued_at=now-.01, expires_at=now+.65)
        query = lambda *_, **kw: {'robot_id':'spider'}
        def unavailable():
            raise RuntimeError('Control UTC is not synchronized')
        for outputs in (self.intent['outputs'], {'type':'spider.status','id':'read','robot_id':'spider'}):
            record = {**self.intent,'outputs':outputs}
            self.assertEqual(dispatch(query,record,self.grant,'spider',lambda:now)['type'],'spider.result')
            for clock, grant, reason in ((lambda:now+.66,self.grant,'expired_intent'),
                                         (lambda:now,{**self.grant,'expires_at':now},'expired_intent'),
                                         (unavailable,self.grant,'expired_intent')):
                result = dispatch(lambda *_:self.fail('invalid deadline reached actuator'),
                                  record,grant,'spider',clock)
                self.assertEqual(result['reason'],reason)
