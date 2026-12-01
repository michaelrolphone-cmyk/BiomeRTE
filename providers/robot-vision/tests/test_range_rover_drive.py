"""The paired owner's native fenced output queue with simulated range and relay feedback."""
import asyncio
import contextlib
import json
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
from biomerte.bounded_drive import CONTRACT
from biomerte.rover import Rover
from biomerte.stream_router import Session
from range_navigation import Navigation
from range_pose_graph import planar
from range_world import RangeWorld
from robot_odometry import RobotOdometry
from robot_sessions import RobotSessions


class DriveTests(unittest.IsolatedAsyncioTestCase):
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
