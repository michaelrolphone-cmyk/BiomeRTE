"""A slow camera IPC consumer must not delay a fenced actuator command."""
import asyncio
import json
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from actuator_control import ActuatorControl
from robot_motion import COMMAND, STATUS, sign
from sensor_push import ClockAlignment, SensorPushReceiver
from test_wireless_actuator import CAMERA, SECRET, SOURCE, TOKEN, tick


class IsolatedActuatorTests(unittest.IsolatedAsyncioTestCase):
    async def send_local_request(self, control, operation, inputs, deadline=None):
        # Exercise both sides of the real newline protocol using a private Unix
        # socket pair. The native deployment test separately binds its pathname.
        left, right = socket.socketpair()
        left.setblocking(False)
        right.setblocking(False)
        client, writer = await asyncio.open_connection(sock=left)
        server, reply = await asyncio.open_connection(sock=right)
        handler = asyncio.create_task(control.handle(server, reply))
        try:
            writer.write(json.dumps(dict(operation=operation, inputs=inputs, deadline=deadline)).encode() + b"\n")
            await writer.drain()
            return json.loads(await client.readline())
        finally:
            writer.close()
            await writer.wait_closed()
            await handler

    async def test_clock_uncertainty_cannot_outlast_the_original_intent(self):
        # With no later exchange the bound grows by measured oscillator drift.
        now = time.monotonic()
        control = ActuatorControl(SimpleNamespace(actuator_socket=object()), {"robot_id":"spider"},
                                  {"modes":{"walk":["forward"]}}, True)
        control.clock = ClockAlignment()
        control.clock.boot, control.clock.bounds, control.clock.observed = "testboot", (-.015, .015), now-10
        packet = tick(1)
        packet["host_received_monotonic_s"] = now-10
        control.observe(packet, (now-10, now-10))
        self.assertTrue(control.current(now))
        intent = {"robot_id":"spider","mode":"walk","action":"forward"}
        reply = await control.request(COMMAND, intent, now+.01)
        self.assertEqual(reply["reason"], "actuator_clock_uncertain")
        control.clock.observed = now-3000
        self.assertFalse(control.current(now))

    async def test_feedback_is_pushed_on_the_actuator_channel(self):
        receiver = SimpleNamespace(actuator_socket=None)
        control = ActuatorControl(receiver, {"robot_id":"spider"}, {}, True)
        left, right = socket.socketpair()
        left.setblocking(False)
        right.setblocking(False)
        client, writer = await asyncio.open_connection(sock=left)
        server, reply = await asyncio.open_connection(sock=right)
        worker = asyncio.create_task(control.handle(server, reply))
        try:
            writer.write(b'{"operation":"subscribe","inputs":{}}\n')
            await writer.drain()
            self.assertIsNone(json.loads(await client.readline())["motion"])
            packet = tick(1)
            now = time.monotonic()
            packet["host_received_monotonic_s"] = now
            control.observe(packet, (now, now))
            sample = json.loads(await asyncio.wait_for(client.readline(), .2))
            self.assertEqual(sample["motion"]["session"], packet["spider_motion"]["session"])
        finally:
            writer.close()
            await writer.wait_closed()
            await asyncio.wait_for(worker, 1)
        self.assertFalse(control.subscribers)

    async def test_camera_delivery_blocked_while_actuator_honors_original_deadline(self):
        camera_blocked, release_camera = threading.Event(), threading.Event()
        def blocked_delivery(*args):
            camera_blocked.set()
            release_camera.wait(4)

        @asynccontextmanager
        async def paired_endpoint(receiver):
            yield

        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            with socket.socket() as reservation:
                reservation.bind(("127.0.0.1", 0))
                port = reservation.getsockname()[1]
            (state / "sensor-push.json").write_text(json.dumps({
                "listen": "127.0.0.1", "port": port, "token": CAMERA, "camera_role": "rear",
                "receiver_id": "camera", "actuator_receiver_id": SOURCE, "actuator_token": TOKEN,
                "motion_secret": SECRET}))
            service = SimpleNamespace(state_dir=state, config={"robot":{"id":"spider"}})
            sink = SimpleNamespace(service=service, push_jpeg=blocked_delivery, publish_actuator=lambda *_: None)
            receiver = SensorPushReceiver(sink)
            identity, model = {"robot_id": "spider"}, {"modes": {"walk": ["forward"]}}
            receiver.control = ActuatorControl(receiver, identity, model, True)
            address = f"ws://127.0.0.1:{port}"
            with patch("actuator_control.endpoint", paired_endpoint):
                server = asyncio.create_task(receiver.serve())
                try:
                    async with asyncio.timeout(6):
                        while not (state / "sensor-push-status.json").exists():
                            await asyncio.sleep(.01)
                        async with (connect(address+"/actuator", additional_headers={"Authorization":"Sensor "+TOKEN}) as actuator,
                                    connect(address+"/camera", additional_headers={"Authorization":"Sensor "+CAMERA}) as camera):
                            for ws, boot in ((actuator, "testboot"), (camera, "camera-boot")):
                                clock = json.loads(await ws.recv())
                                device_us = time.monotonic_ns() // 1000
                                await ws.send(json.dumps(dict(type="clock", id=clock["id"], boot_id=boot,
                                      received_monotonic_us=device_us, served_monotonic_us=device_us)))
                            self.assertEqual(json.loads(await camera.recv())["type"], "camera_ready")
                            initial = tick(1)
                            await actuator.send(json.dumps(initial))
                            self.assertEqual(json.loads(await actuator.recv())["type"], "actuator_ack")
                            metadata = dict(schema="biome.capture.v1", receiver_id="camera", boot_id="camera-boot",
                                camera_id="rear", frame_id=f"camera-boot:{device_us}", capture_clock="esp_timer",
                                capture_monotonic_us=device_us, served_monotonic_us=device_us, width=2, height=2)
                            encoded = json.dumps(metadata).encode()
                            await camera.send(struct.pack("!I",len(encoded))+encoded+bytes.fromhex("ffd8ffe0ffd9"))
                            self.assertTrue(await asyncio.to_thread(camera_blocked.wait, 1))
                            await asyncio.sleep(.22)
                            status = (await self.send_local_request(receiver.control, STATUS, {}))["result"]
                            self.assertFalse(status["motion_sample_fresh"])
                            self.assertTrue(status["command_route_ready"])
                            intent = {**identity, "mode":"walk", "action":"forward"}
                            end = time.monotonic()+.12
                            result = (await self.send_local_request(receiver.control, COMMAND, intent, end))["result"]
                            command = json.loads(await asyncio.wait_for(actuator.recv(), .15))
                            self.assertEqual(command["sequence"], result["sequence"])
                            self.assertEqual(command, sign(initial, {"mode":"walk","action":"forward"},
                                result["sequence"], SECRET, issued=command["issued_monotonic_us"],
                                expires=command["expires_monotonic_us"]))
                            self.assertGreater(command["issued_monotonic_us"], initial["capture_monotonic_us"])
                            self.assertLessEqual(command["expires_monotonic_us"]-command["issued_monotonic_us"], 121000)
                            expired = await self.send_local_request(receiver.control, COMMAND, intent, time.monotonic()-.01)
                            self.assertEqual(expired, {"error":"expired_intent"})
                            self.assertFalse(release_camera.is_set())
                            release_camera.set()
                            self.assertEqual(json.loads(await camera.recv())["type"], "camera_ack")
                            # A quiet device retains its bounded clock on the same TCP session.
                            await asyncio.sleep(2.10)
                            stale = (await self.send_local_request(receiver.control, STATUS, {}))["result"]
                            self.assertTrue(stale["command_route_ready"])
                            self.assertFalse(stale["motion_sample_fresh"])
                            reply = (await self.send_local_request(receiver.control, COMMAND, intent,
                                                                   time.monotonic()+.12))["result"]
                            # Clock probes are on the wire too. Leave them unanswered
                            # until the independently signed command has actually arrived.
                            clocks = []
                            while (wire := json.loads(await actuator.recv()))["type"] == "clock":
                                clocks.append(wire)
                            self.assertEqual(wire["type"], "spider_command.v1")
                            self.assertEqual(wire["sequence"], reply["sequence"])
                            self.assertGreater(wire["sequence"], command["sequence"])
                            self.assertLessEqual(wire["expires_monotonic_us"] - wire["issued_monotonic_us"], 120000)
                            self.assertTrue(clocks)
                            clock = clocks[0]
                            device_us = time.monotonic_ns() // 1000
                            await actuator.send(json.dumps(dict(type="clock", id=clock["id"], boot_id="testboot",
                                    received_monotonic_us=device_us, served_monotonic_us=device_us)))
                            await actuator.send(json.dumps(tick(2)))
                            while (ack := json.loads(await actuator.recv()))["type"] == "clock":
                                pass
                            self.assertEqual(ack["sequence"], 2)
                            self.assertEqual(ack["session"], initial["spider_motion"]["session"])
                            recovered = (await self.send_local_request(receiver.control, STATUS, {}))["result"]
                            self.assertTrue(recovered["command_route_ready"])
                            rewound = tick(3)
                            rewound["capture_monotonic_us"] = 2
                            await actuator.send(json.dumps(rewound))
                            with self.assertRaises(ConnectionClosed) as closed:
                                await actuator.recv()
                            self.assertEqual(closed.exception.rcvd.code, 1008)
                        disconnected = (await self.send_local_request(receiver.control, STATUS, {}))["result"]
                        self.assertFalse(disconnected["command_route_ready"])
                finally:
                    release_camera.set()
                    receiver.stop.set()
                    await server
