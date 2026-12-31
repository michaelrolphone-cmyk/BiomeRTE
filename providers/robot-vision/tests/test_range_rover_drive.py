"""The paired owner's native fenced output queue with simulated range and relay feedback."""
import asyncio
import contextlib
import json
import sqlite3
import sys
import tempfile
import time
import unittest
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

sys.path.append(str(Path(__file__).resolve().parents[3]/"deploy/portable-services/source"))
from bounded_drive_owner import DriveOwner
from site_bridge import SiteBridge
from biomerte.bounded_drive import CONTRACT
from biomerte.rover import Rover
from biomerte.stream_router import Session
from range_navigation import Navigation
from range_pose_graph import planar
from range_world import RangeWorld
from robot_odometry import RobotOdometry
from robot_sessions import RobotSessions


class DriveTests(unittest.IsolatedAsyncioTestCase):
    async def test_rover_session_offer_tracks_paired_native_owner_and_current_placement(self):
        from biome_provider import supported_contracts
        from vision_service import VisionService
        token = dict(service_id="controller", boot_epoch="boot-5", grant_generation=3)
        masks = dict(forward=1, turn_left=5, turn_right=9)
        with tempfile.TemporaryDirectory(dir="/tmp") as td:
            directory = Path(td)
            config = {"robot":{"id":"rover", "model":"rover"},
                      "camera":{"source_id":"fixture", "url":"http://camera"},
                      "mapping":{"backends":["lidar"], "navigation":{"drive":{
                         "contract":CONTRACT, "resource":"relay-board", "masks":masks}}}}
            service = VisionService(config, directory, defer_backend_start=True)

            async def advertised():
                status = await asyncio.to_thread(service.query, "robot.vision.status", {"provider_only":True})
                contracts = supported_contracts(status)
                self.assertNotIn("robot.motion.command:1", contracts)
                return "robot.session.control:1" in contracts

            self.assertFalse(await advertised())
            relay = Rover(None, {CONTRACT:"relay-board"}, require_provider_ready=True)
            owner = DriveOwner(relay, directory, "rover", "relay-board", masks)
            await owner.start()
            try:
                self.assertFalse(await advertised())
                relay.control_ready = True
                self.assertFalse(await advertised())
                service.robot_sessions.observe_placement(token)
                self.assertTrue(await advertised())
                fence = dict(lease="fixture", generation=1, created_at=time.time(), controller_fence=token)
                async def session(action, placement):
                    return await asyncio.to_thread(service.query, "robot.session.control",
                        {"request":{"action":action}, "fence":dict(fence, controller_fence=placement)})
                with self.assertRaisesRegex(ValueError, "bounded_drive_session_unavailable"):
                    await session("open", dict(token, grant_generation=2))
                self.assertEqual((await session("open", token))["state"], "active")
                service.motion_events.control(dict(stage="applied", commanded_mask=0, sequence=1))
                self.assertTrue((await asyncio.to_thread(service.query, "robot.descriptor"))["motion"]["ready"])
                relay.control_ready = False
                self.assertFalse(await advertised())
                self.assertEqual((await asyncio.to_thread(service.query, "robot.descriptor"))["motion"],
                                 {"ready":False, "reason":"bounded_drive_session_unavailable"})
                self.assertEqual((await session("close", token))["state"], "released")
            finally:
                await owner.close()
                service.close()

    async def test_spider_session_uses_its_existing_ingress_while_unfitted_rover_abstains(self):
        from biome_provider import supported_contracts
        from vision_service import VisionService
        for robot, model, enabled in (("spider", "lafvin-spider", True),
                                      ("spider", "lafvin-spider", False), ("rover", "rover", False)):
            with self.subTest(robot=robot, motion_ingress=enabled), tempfile.TemporaryDirectory() as td:
                state = Path(td)
                (state/"sensor-push.json").write_text(json.dumps({"motion_enabled":enabled}))
                config = {"robot":{"id":robot, "model":model},
                          "camera":{"source_id":"fixture", "url":"http://camera"}}
                service = VisionService(config, state, defer_backend_start=True)
                try:
                    status = service.query("robot.vision.status", {"provider_only":True})
                    contracts = supported_contracts(status)
                    self.assertEqual("robot.session.control:1" in contracts, enabled)
                    self.assertEqual("robot.motion.command:1" in contracts, enabled)
                finally:
                    service.close()

    async def test_retiring_lane_exits_when_completed_send_consumes_cancellation(self):
        control = Rover(None, {})
        sending, consumed = asyncio.Event(), asyncio.Event()
        descriptor = dict(authority='controller', epoch='stream', generation=2,
                          attachment_credential='fixture', url='wss://fixture.invalid')
        class Socket:
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            async def __aiter__(self):
                await asyncio.Future()
                yield ''
            async def send(self, wire):
                sending.set()
                await asyncio.Future()
        async def completing_wait_for(operation, timeout):
            try:
                await operation
            except asyncio.CancelledError:
                # Reproduce the successful-send/cancel race of older wait_for.
                consumed.set()
        lane_asyncio = SimpleNamespace(**vars(asyncio))
        lane_asyncio.wait_for = completing_wait_for
        with patch('websockets.asyncio.client.connect', return_value=Socket()), patch('biomerte.rover.asyncio', lane_asyncio):
            lane = asyncio.create_task(control.lane(descriptor, 'control'))
            try:
                await asyncio.sleep(0)
                control.desired(0)
                await asyncio.wait_for(sending.wait(), 1.)
                lane.cancel()
                done, _ = await asyncio.wait({lane}, timeout=1.)
                self.assertTrue(consumed.is_set())
                self.assertIn(lane, done, 'retired sender waited on the next owner queue')
                self.assertTrue(lane.cancelled())
                self.assertFalse(control.control_ready)
            finally:
                lane.cancel()
                await asyncio.gather(lane, return_exceptions=True)

    async def test_c3_prepares_before_press_and_never_replays_waiting_input(self):
        with tempfile.TemporaryDirectory() as td:
            resource = 'stepper.c3.test'
            rover = Rover(None, {CONTRACT:resource}, require_provider_ready=True)
            owner = DriveOwner(rover, Path(td), 'rover', resource, {'forward':1,'turn_left':4,'turn_right':8})
            rover.drive_guard = owner.authorize
            stamp = dict(service_id='controller', boot_epoch='boot-12', grant_generation=2)
            with contextlib.closing(sqlite3.connect(owner.custody)) as db:
                db.execute('CREATE TABLE custody(slot,lease,generation,opened,until,closed,controller_fence)')
                db.execute('CREATE TABLE placement(slot,fence)')
                db.execute('INSERT INTO placement VALUES(1,?)', (json.dumps(stamp),))
                db.commit()
                binding = owner.manual_binding()
                descriptor = dict(authority='authority', epoch='epoch', generation=1)
                rover.descriptors[CONTRACT] = descriptor
                rover.control_ready = True
                bridge = SiteBridge(rover, 'x'*32, dict(forward=1,reverse=2,left=3,right=4))
                bridge.synchronize()
                def press(age=0):
                    return dict(type='intent', sequence=1, epoch=bridge.epoch,
                                stop_generation=bridge.stop_generation, issued_at=time.time()-age,
                                directions=dict(forward=True,reverse=False,left=False,right=True))
                states = asyncio.Queue()
                outbox = SimpleNamespace(offer=lambda kind, state: states.put_nowait(state))
                self.assertFalse(bridge.manual_state(bridge.state(),binding)['ready'])
                task = asyncio.create_task(bridge.prepare_manual(binding,outbox))
                try:
                    neutral = await asyncio.wait_for(rover.intent.get(), .4)
                    self.assertEqual(neutral['outputs'], {'mask':0})
                    with self.assertRaisesRegex(ValueError, 'confirmation pending'):
                        await bridge.accept(press(),0,binding)
                    ack = dict(descriptor,type='ack',stage='applied',commanded_mask=0,
                               placement_fence_v1=True,controller_fence=stamp,fence_challenge='wrong')
                    owner.observe(ack)
                    self.assertIsNone(owner.prepared)
                    # Delayed proof is slower than an entire browser command lifetime.
                    await asyncio.sleep(.55)
                    owner.observe(dict(ack, fence_challenge=neutral['fence_challenge']))
                    self.assertTrue((await asyncio.wait_for(states.get(), .2))['ready'])
                    self.assertTrue(rover.intent.empty())
                    with self.assertRaisesRegex(ValueError, 'Expired browser intent'):
                        await bridge.accept(press(.6),0,binding)
                    await bridge.accept(press(.1),0,binding)
                    cmd = rover.intent.get_nowait()
                    self.assertEqual(cmd['outputs'], {'mask':9})
                    self.assertGreater(cmd['expires_at']-cmd['issued_at'], .30)
                    self.assertLessEqual(cmd['expires_at']-cmd['issued_at'], .401)
                    await asyncio.sleep(.12)
                    self.assertTrue(rover.intent.empty())
                    rover.control_ready = False
                    self.assertFalse(bridge.manual_state(bridge.state(),binding)['ready'])
                    rover.control_ready = True
                    self.assertEqual((await asyncio.wait_for(rover.intent.get(),.3))['outputs'],{'mask':0})
                finally:
                    task.cancel()
                    await asyncio.gather(task,return_exceptions=True)

    async def test_managed_owner_requires_receiver_ack_and_rechecks_queued_placement(self):
        with tempfile.TemporaryDirectory() as td:
            directory = Path(td)
            control = Rover(None, {CONTRACT: 'board'}, require_provider_ready=True)
            owner = DriveOwner(control, directory, 'rover', 'board', {'forward':1, 'turn_left':5, 'turn_right':9})
            control.drive_guard = owner.authorize
            old = dict(service_id='controller', boot_epoch='boot-12', grant_generation=2)
            new = dict(old, grant_generation=3)
            with contextlib.closing(sqlite3.connect(owner.custody)) as db:
                db.execute('CREATE TABLE custody(slot,lease,generation,opened,until,closed,controller_fence)')
                db.execute('INSERT INTO custody VALUES(1,?,?,?,?,0,?)',
                           ('same-lease', 3, time.time()-1, time.time()+60, json.dumps(old)))
                db.execute('CREATE TABLE placement(slot,fence)')
                db.execute('INSERT INTO placement VALUES(1,?)',(json.dumps(old),))
                db.commit()
                operator = SiteBridge(control, 'x'*32, dict(forward=1,reverse=2,left=3,right=4))
                old_browser = owner.manual_binding()
                def press():
                    operator.synchronize()
                    return dict(type='intent',sequence=7,epoch=operator.epoch,stop_generation=operator.stop_generation,
                                issued_at=time.time(),directions=dict(forward=True,reverse=False,left=False,right=False))
                def pulse(fence, ttl=.19, mask=1):
                    return dict(robot_id='rover', resource='board', operation='pulse', session_id='same-lease',
                                generation=3, mask=mask, deadline=time.monotonic()+ttl, controller_fence=fence)
                binding = dict(authority='relay-authority',epoch='relay-boot',generation=6)
                descriptor = dict(binding,contract=CONTRACT,lanes=['control'],direction='bidirectional',
                    limits={'max_message_bytes':4096},url='wss://fixture.invalid',attachment_credential='fixture')
                control.descriptors[CONTRACT] = descriptor
                router = Session(descriptor)
                incoming, outgoing = asyncio.Queue(), asyncio.Queue()
                connected = asyncio.Event()
                class DeviceSocket:
                    async def __aenter__(self): return self
                    async def __aexit__(self,*args): pass
                    async def __aiter__(self):
                        yield json.dumps(dict(binding,type='stream_status',provider_connected=True,server_connected=True))
                        connected.set()
                        while True: yield await incoming.get()
                    async def send(self,wire):
                        meta,_ = router.check('server','control',wire)
                        await outgoing.put(meta)
                async def read_frame():
                    # If custody or freshness drops a frame, fail at the missing
                    # exchange instead of waiting for the remainder of the suite.
                    return await asyncio.wait_for(outgoing.get(), 1.)
                def ack(neutral):
                    return dict(binding, type='ack', stage='applied', commanded_mask=0, placement_fence_v1=True,
                        controller_fence=neutral['controller_fence'],fence_challenge=neutral['fence_challenge'])
                with patch('websockets.asyncio.client.connect',return_value=DeviceSocket()):
                    lane = asyncio.create_task(control.lane(descriptor,'control'))
                    try:
                        await asyncio.wait_for(connected.wait(),.5)
                        first = asyncio.create_task(owner.prepare(pulse(old,.07)))
                        neutral = await read_frame()
                        self.assertEqual(neutral['outputs'], {'mask':0})
                        # Legacy ACK, wrong placement, and replayed challenge all fail quiet.
                        for invalid in ({'placement_fence_v1':False}, {'controller_fence':new}, {'fence_challenge':'old'}):
                            await incoming.put(json.dumps(dict(ack(neutral), **invalid)))
                        with self.assertRaisesRegex(ValueError,'receiver_placement_fence_unconfirmed'): await first
                        self.assertTrue(outgoing.empty())
                        prepared = asyncio.create_task(owner.prepare(pulse(old)))
                        neutral = await read_frame()
                        await incoming.put(json.dumps(ack(neutral)))
                        await prepared
                        owner.request(pulse(old))
                        wire = await read_frame()
                        self.assertEqual(wire['outputs'], {'fenced_mask':1})
                        self.assertEqual(wire['controller_fence'],old)
                        # The same lease ID and resource generation survive checkpoint transfer.
                        # Swap the controller placement after enqueue but before dispatch.
                        owner.request(pulse(old))
                        db.execute('UPDATE custody SET controller_fence=?', (json.dumps(new),))
                        db.execute('UPDATE placement SET fence=?',(json.dumps(new),));db.commit()
                        await asyncio.sleep(.01)
                        self.assertTrue(outgoing.empty())
                        with self.assertRaisesRegex(ValueError,'superseded'): owner.request(pulse(old))
                        with self.assertRaisesRegex(ValueError,'unconfirmed'): owner.request(pulse(new))
                        prepared = asyncio.create_task(owner.prepare(pulse(new)))
                        neutral = await read_frame()
                        await incoming.put(json.dumps(ack(neutral)))
                        await prepared
                        owner.request(pulse(new))
                        self.assertEqual((await read_frame())['controller_fence'],new)
                        # An operator socket captures the placement once. Neither an
                        # active session nor a later placement can be borrowed.
                        with self.assertRaisesRegex(ValueError,'Browser controller placement changed'):
                            await operator.accept(press(), 0, old_browser)
                        browser = owner.manual_binding()
                        with self.assertRaisesRegex(ValueError,'robot_session_held'):
                            await operator.accept(press(), 0, browser)
                        db.execute('UPDATE custody SET closed=1');db.commit()
                        with self.assertRaisesRegex(ValueError,'Browser controller placement changed'):
                            await operator.accept(press(), 0, old_browser)
                        await operator.accept(press(), 0, browser)
                        manual = await read_frame()
                        self.assertEqual((manual['outputs'],manual['controller_fence']),({'fenced_mask':1},new))
                        await operator.accept({'type':'stop','sequence':8},7,old_browser)
                        self.assertEqual((await read_frame())['outputs'],{'mask':0})
                    finally:
                        lane.cancel()
                        with contextlib.suppress(asyncio.CancelledError): await lane

    async def test_return_home_from_fenced_drive_queue_to_applied_neutral(self):
        with tempfile.TemporaryDirectory() as td:
            directory = Path(td)
            world = RangeWorld(directory/"world.db","house")
            self.addCleanup(world.close)
            custody = RobotSessions(directory)
            fence = dict(lease="lease",generation=4,created_at=time.time())
            custody.apply({"action":"open"},fence)
            args = {"session_id":"lease","generation":4}
            control = Rover(None,{CONTRACT:"measured-board"},require_provider_ready=True)
            owner = DriveOwner(control,directory,"rover","measured-board",{"forward":1,"turn_left":5,"turn_right":9})
            control.drive_guard = owner.authorize
            descriptor = dict(authority="control-authority",epoch="relay-boot",generation=9,
                url="wss://fixture.invalid/lease",attachment_credential="fixture",lanes=["control"],
                direction="server_to_provider",limits={"max_message_bytes":4096},contract=CONTRACT)
            binding = {k:descriptor[k] for k in ("epoch","authority","generation")}
            router = Session(descriptor)
            model = dict(kind="wheeled_diff",output_pulses={"1":[dict(qualification="measured",
                         min_ms=30,max_ms=160,delta_body_pose=[.10,0,0],covariance=np.eye(3).tolist())]})
            odom = RobotOdometry(model)
            measured_pose = [.05,.05,0.]
            class Graph:
                robot = "rover"
                def location(self):
                    return dict(valid=True,T_world_body=planar(*measured_pose).tolist(),world_id="house",
                                observed_monotonic_s=time.monotonic(),range_revision=world.revision)
                @property
                def live_scan(self):
                    return (time.monotonic(),np.array([[.70,0,.04]]))
                def reanchor_home(self,home):
                    np.testing.assert_allclose(planar(*measured_pose),home,atol=1e-6)
            graph = Graph()
            graph.world = world
            directions = np.array([[(x+.5)*.1,(y+.5)*.1,0.] for x in range(-5,9) for y in range(-5,6)])
            for i in range(3):
                world.put_frames("rover","map",[dict(key=i,pose=np.eye(4).tolist(),origins=directions.tolist(),
                                  ends=(directions+[0.,0.,.8]).tolist())])
            service = SimpleNamespace(robot_identity={"robot_id":"rover","model":"wheel-base"},state_dir=directory,
                                      robot_sessions=custody,odometry=odom,capabilities=[])
            cfg = dict(qualification="measured",height_m=.08,body_bottom_m=0.,body_radius_m=.02,
                       stopping_distance_m=.02,speed_upper_m_s=.75,
                       drive=dict(resource="measured-board",contract=CONTRACT,
                                  masks={"forward":1,"turn_left":5,"turn_right":9}))
            nav = Navigation(service,graph,cfg)
            self.addCleanup(nav.close)
            nav.query("robot.world.places.set",dict(args,place=dict(id="home.rover",kind="home",label="Home",
                      T_world_pose=planar(.25,.05).tolist(),tolerance={"distance_m":.035,"yaw_rad":.1})))
            feedback_sequence = 0
            def apply(mask):
                nonlocal feedback_sequence
                feedback_sequence += 1
                odom.applied(dict(binding,stage="applied",sequence=feedback_sequence,commanded_mask=mask,
                                  provider_received_utc_ms=time.time()*1000),time.monotonic())
            apply(0)
            loop = asyncio.get_running_loop()
            applied = []
            connected = asyncio.Event()
            class DeviceSocket:
                async def __aenter__(self):
                    return self
                async def __aexit__(self,*args):
                    pass
                async def __aiter__(self):
                    yield json.dumps(dict(binding,type="stream_status",provider_connected=True,server_connected=True))
                    connected.set()
                    await asyncio.Future()
                async def send(self,wire):
                    meta,_ = router.check("server","control",wire)
                    assert "_robot_custody" not in meta
                    mask = meta["outputs"]["mask"]
                    applied.append((mask,meta["expires_at"]-meta["issued_at"]))
                    apply(mask)
                    if mask:
                        measured_pose[0] += .1
                        loop.call_later(.075,apply,0)
            def transport(unused, payload, deadline=None):
                reply = Future()
                def invoke():
                    try:
                        reply.set_result(owner.request(payload))
                    except Exception as exc:
                        reply.set_exception(exc)
                loop.call_soon_threadsafe(invoke)
                return reply.result(.25)
            with patch("websockets.asyncio.client.connect",return_value=DeviceSocket()), \
                 patch("biomerte.bounded_drive.call_owner",transport):
                lane = asyncio.create_task(control.lane(descriptor,"control"))
                try:
                    await asyncio.wait_for(connected.wait(),.5)
                    with self.assertRaisesRegex(ValueError,"robot_session_held"):
                        control.desired(1,100)
                    run = await asyncio.to_thread(nav.query,"robot.navigate.return_home",dict(args,stop_on=["lost_localization"]))
                    for _ in range(80):
                        await asyncio.sleep(.025)
                        status = await asyncio.to_thread(nav.query,"robot.run.status",dict(args,run_id=run["run_id"]))
                        if status["state"] != "running":
                            break
                    self.assertEqual(status["state"],"finished",status)
                    self.assertEqual(status["odometry_reset"],"observed_applied_neutral_and_model_zero")
                    self.assertEqual([m for m,ttl in applied if m], [1,1])
                    self.assertEqual(applied[-1][0],0)
                    self.assertTrue(all(0 < ttl <= .201 for _,ttl in applied))
                    self.assertEqual(odom.snapshot()["body_pose"],[0.,0.,0.])
                    custody.apply({"action":"close"},dict(fence,created_at=time.time()))
                    with self.assertRaisesRegex(ValueError,"expired_or_superseded"):
                        owner.request(dict(args,operation="pulse",robot_id="rover",resource="measured-board",
                                           mask=1,deadline=time.monotonic()+.1))
                finally:
                    lane.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await lane
