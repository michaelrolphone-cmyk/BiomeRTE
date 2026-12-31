"""The physical actuator's control lane operates without a vision or mapping lane."""
import asyncio
import base64
import hashlib
import hmac
import json
from pathlib import Path
import sys
import time
import unittest

from aiohttp.test_utils import TestClient, TestServer
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve as listen

PORTABLE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PORTABLE), str(PORTABLE/'source'), str(PORTABLE.parents[1]/'providers/robot-vision')]
from biomerte.stream_router import MotionMailbox, Router, Session
from biomerte.store import Fault
from rover_service import SpiderRover
from site_bridge import SiteBridge
from spider_control_stream import serve
from stream_sequences import StreamSequences


class ActuatorFeedbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.secret = 'private-test-' * 4
        self.grant = dict(id='b'*32, epoch='c'*32, authority='a'*64, provider='p', server='s',
            generation=1, realm='site', site='test', lease='l', resource='spider.motion',
            state='open', contract='robot.motion.stream:1', direction='server_to_provider',
            delivery='supersedable', lanes=['control'], expires_at=time.time()+60,
            credential_expires_at=time.time()+60, lane='control',
            limits=dict(messages_per_second=100, buffer_depth=1, max_message_bytes=16384))

    def descriptor(self, role, base):
        g = dict(self.grant, role=role)
        raw = json.dumps(g).encode()
        token = base64.urlsafe_b64encode(raw).decode().rstrip('=') + '.' + hmac.new(
            self.secret.encode(),raw,hashlib.sha256).hexdigest()
        return dict(g, url=base+'/'+g['id'], attachment_credential=token)

    async def test_feedback_never_replaces_a_command_receipt(self):
        q = MotionMailbox()
        for seq,kind in enumerate(('actuator_state','ack','actuator_state','actuator_state')):
            q.put_nowait(json.dumps(dict(type=kind,sequence=seq)))
        self.assertEqual([json.loads(await q.get())['sequence'] for _ in range(2)], [1,3])
        self.assertTrue(q.empty())

    async def test_only_motion_provider_can_send_state(self):
        data = dict(type='actuator_state', robot_id='spider', state=dict(robot_id='spider'),
                    **{k:self.grant[k] for k in ('authority','epoch','generation')}, sequence=4)
        session = Session(self.grant)
        with self.assertRaises(Fault):
            session.check('server','control',json.dumps(data))
        with self.assertRaises(Fault):
            Session(dict(self.grant,contract='device.outputs.stream:1')).check(
                'provider','control',json.dumps(data))
        session.check('provider','control',json.dumps(data))

    async def test_late_intent_and_burst_do_not_disconnect_fresh_stop(self):
        self.grant["limits"]["messages_per_second"] = 1
        class OfflineRouterClock:
            def upper(self):
                raise AssertionError("Spider commands must use the endpoint clock")
        router = Router({self.grant["authority"]:self.secret},
                        {self.grant["authority"]:lambda _: self.grant},control_clock=OfflineRouterClock())
        async def handle(ws):
            await router.attach(ws, ws.request.path, ws.request.headers["Authorization"])
        applied = []
        def dispatch(operation, inputs, deadline):
            applied.append((inputs["mode"], inputs["action"]))
            return {"robot_id":"spider", "delivery":"queued"}
        async with listen(handle, "127.0.0.1", 0) as server:
            base = "ws://127.0.0.1:" + str(server.sockets[0].getsockname()[1])
            provider = self.descriptor("provider", base)
            controller = self.descriptor("server", base)
            url = provider["url"] + "/control"
            async with connect(url, additional_headers={"Authorization":"Stream "+provider["attachment_credential"]}) as wire:
                task = asyncio.create_task(serve(wire, self.grant, StreamSequences(), dispatch, "spider", time.time))
                try:
                    async with connect(url, additional_headers={"Authorization":"Stream "+controller["attachment_credential"]}) as client:
                        async def command(sequence, mode, action, issued):
                            request = {"type":"spider.command", "robot_id":"spider", "id":str(sequence),
                                       "mode":mode, "action":action}
                            body = dict(authority=self.grant["authority"], generation=self.grant["generation"],
                                        epoch=self.grant["epoch"], type="desired", issued_at=issued,
                                        expires_at=issued+.7, sequence=sequence, outputs=request)
                            await client.send(json.dumps(body))
                            ack = json.loads(await asyncio.wait_for(client.recv(), 1))
                            self.assertEqual(ack["command_sequence"], sequence)
                            return ack["response"]
                        late = await command(1, "walk", "forward", time.time()-2)
                        self.assertEqual(late["reason"], "expired_intent")
                        # Three packets and their receipts inside the same 1/s
                        # window. The late walk never reaches the physical queue.
                        for sequence in (2, 3):
                            fresh = await command(sequence, "stop", "none", time.time()-.01)
                            self.assertEqual(fresh["type"], "spider.result")
                        self.assertEqual(applied, [("stop", "none")] * 2)
                        self.assertIsNone(client.close_code)
                        self.assertIsNone(wire.close_code)
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                    for watcher in router.tasks.values():
                        watcher.cancel()
                    await asyncio.gather(*router.tasks.values(), return_exceptions=True)

    async def test_device_readback_and_command_share_only_the_native_motion_lease(self):
        router = Router({self.grant['authority']:self.secret},
                        {self.grant['authority']:lambda _: self.grant},peer_status=True)
        async def handle(ws):
            await router.attach(ws,ws.request.path,ws.request.headers['Authorization'])
        states = asyncio.Queue()
        sample = dict(robot_id='spider', availability='available', motion_sample_fresh=True,
                      command_route_ready=True, capture_age_upper_s=.001, status_observed_monotonic_s=time.monotonic(),
                      motion=dict(session='boot',actuator_ready=True,last_acknowledged_sequence=0))
        async def feedback():
            while True:
                yield await states.get()
        calls = []
        def dispatch(operation, inputs, **kw):
            calls.append(operation)
            return dict(robot_id='spider',delivery='queued',sequence=1,session='boot')
        class Owner(SpiderRover):
            async def start(self): pass
            async def close(self): pass
        class UnavailableClock:
            ready = False
            def lower(self):
                raise RuntimeError("No NTP samples")
            upper = lower

        owner = Owner(None,{},require_provider_ready=True, clock=UnavailableClock())
        async with listen(handle,'127.0.0.1',0) as server:
            base = 'ws://127.0.0.1:'+str(server.sockets[0].getsockname()[1])
            provider = self.descriptor('provider',base)
            async with connect(provider['url']+'/control',additional_headers={
                    'Authorization':'Stream '+provider['attachment_credential']}) as wire:
                tasks = [asyncio.create_task(serve(wire,self.grant,StreamSequences(),dispatch,'spider',
                                                    UnavailableClock().upper,feedback=feedback,utc_lower=time.time)),
                         asyncio.create_task(owner.lane(self.descriptor('server',base),'control'))]
                try:
                    async with asyncio.timeout(2):
                        while not owner.control_ready:
                            await asyncio.sleep(.01)
                    token = 'test-credential-'*3
                    bridge = SiteBridge(Owner(None,{}),token,dict(forward=1,reverse=2,left=3,right=4),spider=owner)
                    async with TestClient(TestServer(bridge.app())) as http:
                        async with http.ws_connect('/api/live/spider-control',headers={'Authorization':'Bearer '+token}) as browser:
                            await states.put(sample)
                            before = await browser.receive_json(timeout=1)
                            self.assertTrue(before['command_route_ready'] and before['motion_sample_fresh'])
                            issued_ms = int(time.time()*1000)
                            await browser.send_json(dict(type='spider.command',robot_id='spider',id='request',
                                mode='stop',action='none',issued_at_ms=issued_ms, expires_at_ms=issued_ms+700))
                            receipt = await browser.receive_json(timeout=1)
                            self.assertEqual((receipt['id'], receipt['result']['delivery']),('request','queued'))
                            await states.put(dict(sample,motion=dict(sample['motion'],last_acknowledged_sequence=1)))
                            ack = await browser.receive_json(timeout=1)
                            self.assertEqual(ack['spider_motion']['last_acknowledged_sequence'],1)
                            self.assertEqual(calls,['robot.motion.command'])
                            await wire.close()
                            stopped = await browser.receive_json(timeout=1)
                            self.assertFalse(stopped['command_route_ready'])
                            self.assertIsNone(stopped['spider_motion'])
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks,return_exceptions=True)
        watchers = list(router.tasks.values())
        for task in watchers: task.cancel()
        await asyncio.gather(*watchers,return_exceptions=True)

    async def test_fresh_stop_reaches_native_control_outbox_while_previous_reply_is_held(self):
        class Owner(SpiderRover):
            async def start(self): pass
            async def close(self): pass
        owner = Owner(None, {})
        owner.control_ready = True
        token = 'test-credential-'*3
        bridge = SiteBridge(Owner(None,{}),token,dict(forward=1,reverse=2,left=3,right=4),spider=owner)
        async with TestClient(TestServer(bridge.app())) as http:
            async with http.ws_connect('/api/live/spider-control',headers={'Authorization':'Bearer '+token}) as browser:
                async def submit(mode):
                    await browser.send_json(dict(type='spider.command', robot_id='spider', id=mode,
                        mode=mode,action='none',expires_at_ms=int((time.time()+.8)*1000)))
                    return await asyncio.wait_for(owner.intent.get(),.4)

                first = await submit('walk')
                stop = await submit('stop')
                self.assertLess(first['sequence'],stop['sequence'])
                self.assertEqual(len(owner.motion_replies), 2)
                for sent in (stop,first):
                    output = sent['outputs']
                    owner.broadcast('control',json.dumps(dict(type='ack',response=dict(
                        type='spider.result',robot_id='spider',id=output['id'],result={'delivery':'queued'}))))
                    reply = await browser.receive_json(timeout=.4)
                    self.assertEqual(reply['id'], output['mode'])
        self.assertFalse(owner.motion_replies)

    async def test_unsent_status_yields_to_each_servo_command(self):
        owner = SpiderRover(None,{})
        owner.control_ready = True
        for mode in ('walk','pose','joint_pose','calibration','origin','stop'):
            with self.subTest(mode=mode):
                read = asyncio.create_task(owner.motion_request(
                    dict(type='spider.status',robot_id='spider',id='reader')))
                await asyncio.sleep(0)
                issued = int(time.time()*1000)-45
                command = dict(type='spider.command',robot_id='spider',id='operator',
                               mode=mode,action='none',issued_at_ms=issued,expires_at_ms=issued+500)
                write = asyncio.create_task(owner.motion_request(command))
                self.assertEqual(await asyncio.wait_for(read,.5),dict(
                    type='spider.error',robot_id='spider',id='reader',reason='superseded_intent'))
                wire = owner.intent.get_nowait()
                self.assertEqual(wire['outputs']['mode'],mode)
                self.assertNotEqual(wire['outputs']['id'],'operator')
                self.assertEqual((wire['issued_at'],wire['expires_at']),(issued/1000,(issued+500)/1000))
                owner.broadcast('control',json.dumps(dict(type='ack',response=dict(
                    type='spider.result',robot_id='spider',id=wire['outputs']['id']))))
                self.assertEqual((await write)['id'],'operator')
                self.assertFalse(owner.motion_replies)

    async def test_status_and_subsequent_writes_preserve_unsent_stop(self):
        owner = SpiderRover(None,{})
        owner.control_ready = True
        stop = dict(type='spider.command',robot_id='spider',id='stop',mode='stop',action='none',
                    expires_at_ms=int((time.time()+.7)*1000))
        stopping = asyncio.create_task(owner.motion_request(stop))
        await asyncio.sleep(0)
        for attempt in (dict(type='spider.status',robot_id='spider',id='reader'),
                        dict(stop,id='later-stop'),dict(stop,id='walk',mode='walk')):
            with self.assertRaisesRegex(ValueError,'motion_command_pending'):
                await owner.motion_request(attempt)
        wire = owner.intent.get_nowait()
        self.assertEqual(wire['outputs']['mode'],'stop')
        owner.broadcast('control',json.dumps(dict(type='ack',response=dict(
            type='spider.result',robot_id='spider',id=wire['outputs']['id']))))
        self.assertEqual((await stopping)['id'],'stop')

    async def test_unsent_walk_is_superseded_by_stop_and_cancelled_input_is_never_sent(self):
        owner = SpiderRover(None,{})
        owner.control_ready = True
        def request(mode):
            issued = int(time.time()*1000)
            return dict(type='spider.command', robot_id='spider', id=mode,
                        mode=mode,action='none',issued_at_ms=issued,expires_at_ms=issued+800)
        original = request('walk')
        # Simulate time already spent on the WAN. The owner must not reissue it at receipt.
        original['issued_at_ms'] -= 50
        original['expires_at_ms'] -= 50
        pending = asyncio.create_task(owner.motion_request(original))
        observed = await owner.intent.get()
        self.assertEqual(observed['issued_at'],original['issued_at_ms']/1000)
        self.assertEqual(observed['expires_at'],original['expires_at_ms']/1000)
        self.assertNotIn('issued_at_ms',observed['outputs'])
        pending.cancel()
        await asyncio.gather(pending,return_exceptions=True)
        walking = asyncio.create_task(owner.motion_request(request('walk')))
        await asyncio.sleep(0)
        stopping = asyncio.create_task(owner.motion_request(request('stop')))
        superseded = await asyncio.wait_for(walking,.4)
        self.assertEqual(superseded['reason'],'superseded_intent')
        self.assertEqual(owner.intent.qsize(),1)
        stopping.cancel()
        await asyncio.gather(stopping,return_exceptions=True)
        self.assertTrue(owner.intent.empty())
