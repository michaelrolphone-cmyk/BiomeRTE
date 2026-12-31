"""Exercise the Mac-facing service on its real SQLite and loopback boundaries."""
import contextlib
import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import execution_host as host
import execution_service as runtime
from execution_director import Channel, local
from execution_authority import Fenced


class Controller(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.w = host.World(root/'home.sqlite')
        self.stack.callback(self.w.db.close)
        self.app = SimpleNamespace(world=self.w, data=root, stop=threading.Event())
        self.service = self.w.execution = runtime.Service(self.app)
        self.a = self.service.authority
        self.stack.callback(self.a.close)
        self.a.seed(host.seed(self.w.s,source='test'))
        epoch = self.a.acquire('local',ttl=40)
        cfg = dict(key='a'*36,host_id='local',view_key='b'*36,sense_key='c'*36,source='test')
        self.stack.enter_context(patch.object(host.Room,'launch'))
        self.stack.enter_context(patch.object(host.server,'owner_page',return_value=b'page'))
        url,self.room = self.stack.enter_context(local(cfg,epoch))
        cfg['local_url'] = url
        self.ch = Channel(url,cfg,epoch,self.a)
        self.ch.pulse(35)
        self.ch.call('start',self.a.restore('local',epoch)['snapshot'])
        self.service.bind(self.ch)
        self.stack.callback(self.service.unbind,self.ch)

    def packet(self):
        r = self.room
        return dict(device='fixture',actionId=r.current.get('actionId'),frame=r.step_id,
                    revision=r.current['roomRevision'],clock=r.current['clock'],metrics={},
                    physical=dict(format='room-physical/1',payload={'onlyForControl':True},
                                  identity=dict(r.current)))

    def test_resident_submits_one_operation_and_waits_for_real_world_outcome(self):
        decision=dict(action='walk',target='vanity',intent='private')
        key=self.w.begin(decision,time.time(),resident=True)
        self.assertNotIn('intent',self.a.command(key)['payload']['decision'])
        self.assertIsNone(self.w.s['activity'])
        self.assertEqual(self.w.s['executionPending']['id'],key)
        with self.assertRaises(ValueError):
            self.w.begin(decision,time.time(),resident=True)
        self.ch.sync()
        self.room.sample(True)
        self.room.complete(self.packet())
        self.ch.sync()
        self.assertEqual(self.a.command(key)['state'],'settled')
        self.assertIsNone(self.a.effect(key))
        self.assertIn('executionPending',self.w.s)
        self.assertEqual(self.room.world.s['activity']['action'],'walk')
        clock=self.w.s['clock']
        self.w.tick(time.time()+120)
        self.assertEqual(self.w.s['clock'],clock)
        for _ in range(600):
            self.room.sample(True)
            self.room.complete(self.packet())
            if not self.room.world.s['activity']:
                break
        self.ch.sync()
        self.assertNotIn('executionPending',self.w.s)
        self.assertEqual(self.w.s['lastOutcome']['id'],key)
        self.assertEqual(self.w.s['lastOutcome']['nativeId'],self.a.effect(key)['outcome']['id'])
        self.assertEqual(self.w.s['x'],self.room.world.s['x'])
        self.assertEqual(self.w.s['distance'],self.room.world.s['distance'])

    def test_pause_during_walk_does_not_steal_effect_or_advance_paused_clock(self):
        key=self.w.begin(dict(action='walk',target='vanity'),time.time(),resident=True)
        def step():
            self.ch.sync()
            self.room.sample(True)
            self.room.complete(self.packet())
            self.ch.sync()
        step()
        pause=self.service.pause(True)
        step()
        self.assertTrue(self.w.s['paused'])
        clock=self.w.s['clock']
        self.assertIsNone(self.a.command(pause['id'])['receipt']['actionId'])
        self.assertEqual(self.room.active_input,key)
        step()
        self.assertEqual(self.room.world.s['clock'],clock)
        self.service.pause(False)
        step()
        self.assertFalse(self.w.s['paused'])
        self.assertEqual(self.room.active_input,key)
        self.assertEqual(self.w.s['clock'],clock)
        step()
        self.assertGreater(self.room.world.s['clock'],clock)

    def test_remote_wire_delta_is_a_self_contained_durable_boundary(self):
        import base64,os
        self.room.mode='remote'
        data=base64.b64encode(os.urandom(192000)).decode()
        for n in range(2):
            self.room.next_save=0
            self.room.sample(True)
            p=self.packet()
            p['physical']['payload']=dict(data=data,index=n)
            self.room.complete(p)
            self.ch.sync()
            restored=self.a.restore('local',self.ch.epoch)
            self.assertEqual(restored['snapshot'],self.room.latest)
            self.assertEqual(host.unpack(restored['snapshot'])['physical'],p['physical'])
        first,last=self.ch.transfers
        self.assertFalse(first['delta'])
        self.assertTrue(last['delta'])
        self.assertLess(last['bytes'],last['fullBytes']/2)

    def test_retired_uncertain_operation_reconciles_without_reexecution(self):
        key=self.w.begin(dict(action='walk',target='vanity'),time.time(),resident=True)
        self.ch.sync()
        # No admitted snapshot. The next epoch cannot guess what happened.
        self.a.release('local',self.ch.epoch)
        epoch=self.a.acquire('local',ttl=35)
        self.ch.epoch=epoch
        self.assertEqual(self.a.unresolved(),[key])
        with self.assertRaises(Fenced):
            self.service.request(dict(id=key,epoch=epoch-1,resolve='retire',evidence='old'))
        self.service.request(dict(id=key,epoch=epoch,resolve='retire',evidence='lost before receipt'))
        self.assertFalse(self.a.unresolved())
        self.assertFalse(self.a.dispatch('local',epoch))
        self.assertFalse(self.w.s['lastOutcome']['ok'])
        self.assertTrue(self.w.s['lastOutcome']['uncertain'])
        self.assertNotIn('executionPending',self.w.s)

    def test_drain_during_solve_requires_same_frame_capture(self):
        r=self.room
        r.sample(True)
        r.complete(self.packet())
        self.ch.sync()
        r.sample(True)
        self.assertFalse(r.saving)
        body=self.packet()
        self.ch.call('drain',{})
        def finish(data):
            c=http.client.HTTPConnection('127.0.0.1',r.port,timeout=3)
            try:
                c.request('POST','/host/complete',json.dumps(data),{'Authorization':'Bearer '+r.keys['renderer']})
                return json.loads(c.getresponse().read())
            finally:
                c.close()
        self.assertTrue(finish(dict(body,physical=None))['capture'])
        self.assertTrue(r.busy)
        self.assertTrue(finish(body)['ok'])
        self.assertEqual(self.ch.drain(3)['sequence'],2)
        self.assertEqual(r.step_id,2)
        self.assertEqual(self.a.status()['sequence'],2)

    def test_owner_epoch_fence_immutable_ids_and_durable_rejection(self):
        cmd=dict(id='owner1',epoch=self.ch.epoch,revision=1,
                 payload=dict(decision=dict(action='walk',target='vanity'),revision='stale'))
        with self.assertRaises(Fenced):
            self.service.request(dict(cmd,epoch=0))
        with self.assertRaises(ValueError):
            self.service.request(dict(cmd,payload=dict(cmd['payload'],actor='resident')))
        self.assertIsNone(self.a.command('owner1'))
        self.assertEqual(self.service.request(cmd),self.service.request(cmd))
        self.ch.sync()
        self.room.sample(True)
        self.room.complete(self.packet())
        self.ch.sync()
        record=self.service.request(dict(id='owner1'))
        self.assertEqual(record['command']['receipt']['status'],'rejected')
        self.assertIsNone(record['effect'])
        self.assertNotIn('physical',self.service.request())
        self.assertNotIn('key',self.service.request())

    def test_lease_retirement_mid_compression_cannot_publish(self):
        self.room.sample(True)
        original=host.gzip.GzipFile
        def retire(*args,**kwargs):
            self.room.deadline=0
            return original(*args,**kwargs)
        with patch.object(host.gzip,'GzipFile',retire):
            with self.assertRaisesRegex(ValueError,'retired'):
                self.room.complete(self.packet())
        self.assertFalse(self.room.packing)
        self.assertEqual(self.a.status()['sequence'],0)
        self.assertEqual(self.room.sequence,0)


class Adaptive(unittest.TestCase):
    def test_lost_remote_and_preempted_launch_both_rebind_cpu(self):
        for fail_at_launch in (False,True):
            with self.subTest(launch=fail_at_launch):
                stop=threading.Event()
                remote=SimpleNamespace(key='rental',host=SimpleNamespace(row=dict(deadline=time.time()+300)))
                bound,opened,closed=[],[],[]
                @contextlib.contextmanager
                def run(target,**kwargs):
                    opened.append((target,kwargs['physical_catalog']))
                    if target and fail_at_launch:
                        raise Fenced('lost spare resources')
                    ch=SimpleNamespace(done=threading.Event(),failure=None,current=lambda:True,
                                       host_id='rental' if target else 'local')
                    def drain(timeout):
                        ch.done.set()
                    ch.drain=drain
                    yield ch
                d=SimpleNamespace(run=run,authority=SimpleNamespace(status=lambda:dict(active=False)))
                s=runtime.Supervisor(d,'catalog',None,stop)
                def bind(ch):
                    bound.append(ch.host_id)
                    if ch.host_id=='rental':
                        ch.failure=ConnectionResetError()
                        ch.done.set()
                    if len(opened)==3:
                        stop.set()
                with patch.object(s,'choose',return_value=remote),patch.object(s,'retained',return_value=True):
                    s.run(bind,lambda ch:closed.append(ch.host_id))
                self.assertEqual(opened,[(None,None),(remote,'catalog'),(None,None)])
                self.assertEqual(bound,closed)
                self.assertEqual(bound,['local','local'] if fail_at_launch else ['local','rental','local'])
                self.assertEqual(s.last['host'],'rental')


class Delta(unittest.TestCase):
    def test_reconstruct_by_content_across_reordered_and_skipped_states(self):
        import base64,random
        import execution_checkpoint as codec
        rng = random.Random(42)
        def geometry():
            return {'data':base64.b64encode(rng.randbytes(100000)).decode()}
        a,b = geometry(),geometry()
        def encode(n,fields):
            raw = json.dumps(dict(format=host.FORMAT,sequence=n,physical=fields),separators=(',',':')).encode()
            return codec.encode([raw],host.LIMIT)
        first = encode(1,[a,b])
        last = encode(3,[b,geometry(),a])
        packet,index = codec.transfer(first,None,None)
        self.assertEqual(packet,first[0])
        full,_ = codec.transfer(last,index,'stale')
        self.assertEqual(full,last[0])
        delta,_ = codec.transfer(last,index,host.digest(packet))
        self.assertLess(len(delta),len(full)//2)
        self.assertEqual(codec.restore(delta,packet,host.LIMIT),full)
        self.assertEqual(host.unpack(full)['physical'][2],a)
        for bad,base in [(delta,full),(delta[:-1],packet),(delta[:-1]+bytes([delta[-1]^1]),packet)]:
            with self.assertRaises(ValueError):
                codec.restore(bad,base,host.LIMIT)

    def test_reject_oversize_before_transfer(self):
        import execution_checkpoint as codec
        with self.assertRaises(ValueError):
            codec.encode([b'aaaa',b'bbbb'],6)
