"""Exercise the native Site route using an actual private Unix socket."""
import asyncio
import json
from pathlib import Path
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock

SOURCE = Path(__file__).resolve().parents[1] / "source"
sys.path[:0] = [str(SOURCE), str(SOURCE.parents[2] / "providers/robot-vision")]
from local_robot_stream import LocalRobotStreams
from robot_sessions import RobotSessions


class LocalMotion(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.path = self.directory / "motion.sock"
        self.commands = []
        self.sessions = RobotSessions(self.directory)
        self.server = await asyncio.start_unix_server(self.serve, path=self.path)
        self.path.chmod(0o600)
        self.route = LocalRobotStreams(self.directory, "spider", "spider-resource", None)

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()

    async def serve(self, reader, writer):
        try:
            body = json.loads(await reader.readline())
            self.commands.append(body)
            if body["operation"] == "subscribe":
                reply = {"robot_id": "spider", "motion": {"last_acknowledged_sequence": 7},
                         "motion_sample_fresh": True, "command_route_ready": True,
                         "capture_age_upper_s": 0.1, "status_observed_monotonic_s": time.monotonic()}
            else:
                reply = {"result": {"robot_id": "spider", "delivery": "queued", "sequence": 8}}
                if body["operation"] == "robot.motion.command":
                    try:
                        self.sessions.allow_motion(body["inputs"])
                    except ValueError as exc:
                        reply = {"error": str(exc)}
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
            if body["operation"] == "subscribe":
                await reader.read()
        finally:
            writer.close()
            await writer.wait_closed()

    def intent(self):
        now = time.time() * 1000
        return {"type": "spider.command", "robot_id": "spider", "id": "test",
                "issued_at_ms": now - 10, "expires_at_ms": now + 900,
                "mode": "pose", "action": "stand"}

    async def test_queued_command_is_distinct_from_actuator_ack(self):
        async with self.route.subscribe(), self.route.motion_updates() as feedback:
            receipt, update = await asyncio.gather(self.route.motion_request(self.intent()), feedback.get())
        self.assertEqual(receipt["result"]["delivery"], "queued")
        self.assertEqual(receipt["result"]["sequence"], 8)
        self.assertEqual(update["spider_motion"]["last_acknowledged_sequence"], 7)
        self.assertGreaterEqual(update["capture_age_upper_s"], 0.1)
        forwarded = next(c for c in self.commands if c["operation"] == "robot.motion.command")
        self.assertEqual(forwarded["inputs"]["action"], "stand")
        self.assertIn("deadline", forwarded)

    async def test_invalid_intent_never_reaches_the_actuator(self):
        for change, error in (({"robot_id": "rover"}, "wrong_robot"),
                              ({"expires_at_ms": 0}, "expired_intent"),
                              ({"controller_fence": {}}, "stream_cannot_assert_session_custody"),
                              ({"session_id": "another"}, "stream_cannot_assert_session_custody"),
                              ({"generation": 7}, "stream_cannot_assert_session_custody")):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, error):
                await self.route.motion_request({**self.intent(), **change})
        self.assertEqual(self.commands, [])

    async def test_browser_placement_is_bound_per_socket_and_reconnects_after_handoff(self):
        from aiohttp import WSMsgType
        from aiohttp.test_utils import TestClient, TestServer
        from site_bridge import SiteBridge

        rover = Mock(control_ready=False, descriptors={}, clock=None, output_battery=None, vision_state=None,
                     start=AsyncMock(), close=AsyncMock())
        token = "fixture-token-" * 4
        headers = {"Authorization": "Bearer " + token}
        channels = dict(forward=1, reverse=2, left=3, right=4)
        bridge = SiteBridge(rover, token, channels, spider=self.route)

        async def send(socket, **fields):
            await socket.send_json({**self.intent(), **fields})
            while True:
                reply = await socket.receive_json(timeout=2)
                if reply["type"] != "spider.motion":
                    return reply

        async with TestClient(TestServer(bridge.app())) as client:
            for generation, lane in enumerate(("spider-control", "spider"), start=1):
                path = "/api/live/" + lane
                fence = dict(service_id="site-controller-runtime", boot_epoch="boot-38",
                             grant_generation=generation * 2)
                self.sessions.observe_placement(fence)
                async with client.ws_connect(path, headers=headers) as old:
                    for _ in range(2):
                        self.assertEqual((await send(old))["type"], "spider.result")
                        self.assertEqual(self.commands[-1]["inputs"]["controller_fence"], fence)
                    grant = dict(lease="autonomy", generation=generation, created_at=time.time(),
                                 controller_fence=fence)
                    self.sessions.apply({"action": "open"}, grant)
                    self.assertEqual((await send(old))["reason"], "robot_session_held")
                    self.assertEqual((await send(old, mode="stop", action="none"))["type"], "spider.result")
                    self.sessions.apply({"action": "close"}, grant)
                    newer = dict(fence, grant_generation=fence["grant_generation"] + 1)
                    self.sessions.observe_placement(newer)
                    self.assertEqual((await send(old))["reason"], "superseded_controller_fence")
                    self.assertEqual((await old.receive(timeout=2)).type, WSMsgType.CLOSE)
                async with client.ws_connect(path, headers=headers) as fresh:
                    self.assertEqual((await send(fresh))["type"], "spider.result")
                    self.assertEqual(self.commands[-1]["inputs"]["controller_fence"], newer)

    async def test_publicly_writable_socket_is_rejected(self):
        self.path.chmod(0o666)
        with self.assertRaisesRegex(ValueError, "actuator_reply_unavailable"):
            await self.route.motion_request(self.intent())
        self.assertEqual(self.commands, [])

    async def test_partial_native_record_does_not_disconnect_subscriber(self):
        from aiohttp import web
        from biomerte.stream_router import decode, frame

        requests = []
        async def media(request):
            requests.append(request.path)
            metadata = dict(robot_id="spider", type="sensor_manifest")
            record = frame(metadata, b"")
            body = struct.pack("!I", len(record)) + record
            return web.Response(body=body[:6] if len(requests) == 1 else body)

        app = web.Application()
        app.router.add_get("/v1/live", media)
        runner = web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        path = self.directory / "vision.sock"
        await web.UnixSite(runner, str(path)).start()
        path.chmod(0o600)
        self.route.envelope = lambda metadata, resource: metadata
        async with self.route.subscribe() as queues:
            value = await asyncio.wait_for(queues["vision"].get(), 2)
        self.assertEqual(decode(value)[0]["robot_id"], "spider")
        self.assertEqual(requests, ["/v1/live", "/v1/live"])
