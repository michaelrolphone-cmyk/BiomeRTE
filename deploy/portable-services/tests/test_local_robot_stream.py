"""Exercise the native Site route using an actual private Unix socket."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "source"
sys.path.insert(0, str(SOURCE))
from local_robot_stream import LocalRobotStreams


class LocalMotion(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.path = self.directory / "motion.sock"
        self.commands = []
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
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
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
                              ({"expires_at_ms": 0}, "expired_intent")):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, error):
                await self.route.motion_request({**self.intent(), **change})
        self.assertEqual(self.commands, [])

    async def test_publicly_writable_socket_is_rejected(self):
        self.path.chmod(0o666)
        with self.assertRaisesRegex(ValueError, "actuator_reply_unavailable"):
            await self.route.motion_request(self.intent())
        self.assertEqual(self.commands, [])
