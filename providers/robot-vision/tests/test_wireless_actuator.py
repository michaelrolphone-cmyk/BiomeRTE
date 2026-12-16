import asyncio
import copy
import hmac
import json
from pathlib import Path
import queue
import socket
import tempfile
import time
from types import SimpleNamespace
import unittest

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed, InvalidStatus
from actuator_control import ActuatorControl
from robot_motion import COMMAND, STATUS, command_ready, request, sign, validate_intent
from sensor_push import ClockAlignment, SensorPushReceiver
from spider_actuator import receive, validate_tick


SOURCE = "spider-actuator"
TOKEN = "actuator-0123456789abcdef0123456789abcdef"
CAMERA = "camtoken-0123456789abcdef0123456789abcdef"
SECRET = "ctrl-key-0123456789abcdef0123456789abcdef"
OFFSETS = [-7, -5, -1, -1, 4, 6, -11, -1]
SESSION = "1234567890abcdef"


def tick(seq):
    return {"type": "spider_actuator.v1", "receiver_id": SOURCE, "robot_id": "spider",
            "boot_id": "testboot", "capture_monotonic_us": time.monotonic_ns() // 1000,
            "stream_sequence": seq, "spider_motion": {"actuator_ready": True, "enabled": True,
                "session": SESSION, "last_accepted_sequence": 0, "last_acknowledged_sequence": 0,
                "calibration": {"offsets_deg": OFFSETS}, "joints": {"targets_deg": [90]*8}}}


class WirelessActuatorTest(unittest.IsolatedAsyncioTestCase):
    def test_carpet_gait_is_capability_gated_and_signed(self):
        identity = {"robot_id": "spider"}
        control = json.loads((Path(__file__).parents[1] / "spider-body-model.json").read_text())["control"]
        packet = tick(1)
        packet["spider_motion"]["timed_gaits"] = True
        self.assertFalse(command_ready(packet, "carpet_gait"))
        packet["spider_motion"]["carpet_gait_v1"] = True
        self.assertTrue(command_ready(packet, "carpet_gait"))
        directions = ("forward", "backward", "shift_left", "shift_right", "turn_left", "turn_right")
        for direction in directions:
            self.assertEqual(command_ready(packet, "carpet_gait", action=direction), direction in directions[:2])
        packet["spider_motion"]["carpet_gait_v2"] = True
        for direction in directions:
            self.assertTrue(command_ready(packet, "carpet_gait", action=direction))
            desired = validate_intent({**identity, "mode": "carpet_gait", "action": direction}, identity, control)
            signed = sign(packet, desired, 1, SECRET, issued=100, expires=200)
            canonical = f"spider_command.v1\n{SESSION}\n{SOURCE}\n1\ncarpet_gait\n{direction}\n100\n200"
            self.assertEqual(signed["signature"], hmac.digest(SECRET.encode(), canonical.encode(), "sha256").hex())
        with self.assertRaises(ValueError):
            validate_intent({**identity, "mode": "carpet_gait", "action": "stand"}, identity, control)

    def test_installed_spider_profile_inherits_only_permitted_carpet_directions(self):
        from robot_profiles import model_definition
        model = json.loads((Path(__file__).parents[1] / "spider-body-model.json").read_text())
        modes = model["control"]["modes"]
        del modes["carpet_gait"]
        modes["gait"] = ["backward", "finish"]
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "robot-model.json").write_text(json.dumps(model))
            installed = model_definition(directory, {"robot_id":"spider", "model":"lafvin-spider"})
        self.assertEqual(installed["control"]["modes"]["carpet_gait"], ["backward"])

    def test_legacy_carpet_default_and_custom_restrictions(self):
        from robot_profiles import model_definition
        model = json.loads((Path(__file__).parents[1] / "spider-body-model.json").read_text())
        modes = model["control"]["modes"]
        with tempfile.TemporaryDirectory() as directory:
            for revision, override, expected in (
                (3, ["forward", "backward"], modes["walk"]),
                (3, ["turn_left"], ["turn_left"]),
                (4, ["forward", "backward"], ["forward", "backward"]),
            ):
                model["revision"] = revision
                modes["carpet_gait"] = override
                (Path(directory) / "robot-model.json").write_text(json.dumps(model))
                installed = model_definition(directory, {"robot_id": "spider", "model": "lafvin-spider"})
                self.assertEqual(installed["control"]["modes"]["carpet_gait"], expected)

    def test_signed_counted_walk_target_requires_capable_actuator(self):
        packet = tick(1)
        identity = {"robot_id": "spider"}
        control = {"modes": {"walk": ["forward"]}}
        source = {**identity, "mode": "walk", "action": "forward"}
        self.assertTrue(command_ready(packet, "walk"))
        for start, mode in ((True, "walk_counted_start"), (False, "walk_counted_renew")):
            intent = validate_intent(dict(source, cycle_target=7, cycle_start=start), identity, control)
            self.assertEqual(intent, {"mode": mode, "action": "forward", "cycle_target": 7})
            self.assertFalse(command_ready(packet, mode))
            capable = copy.deepcopy(packet)
            capable["spider_motion"]["bounded_walk_cycles_v1"] = True
            self.assertTrue(command_ready(capable, mode))
            signed = sign(capable, intent, 1, SECRET, issued=100, expires=200)
            data = f"spider_command.v1\n{SESSION}\n{SOURCE}\n1\n{mode}\nforward\n100\n200\n7".encode()
            self.assertEqual(signed["signature"], hmac.digest(SECRET.encode(), data, "sha256").hex())
        for target in (-1, True, 2**32):
            with self.assertRaises(ValueError):
                validate_intent(dict(source, cycle_target=target, cycle_start=True), identity, control)

    def test_controller_placement_is_signed_and_requires_firmware_support(self):
        packet = tick(1)
        fence = dict(service_id="site", boot_epoch="boot-12", grant_generation=9)
        action = dict(robot_id="spider", mode="walk", action="forward", controller_fence=fence)
        desired = validate_intent(action, {"robot_id":"spider"}, {"modes":{"walk":["forward"]}})
        self.assertFalse(command_ready(packet, "walk", fence))
        packet["spider_motion"]["controller_placement_v1"] = True
        self.assertTrue(command_ready(packet, "walk", fence))
        signed = sign(packet, desired, 42, SECRET, issued=100, expires=200)
        self.assertEqual(signed["type"], "spider_command.v2")
        canonical = f"spider_command.v2\n{SESSION}\n{SOURCE}\n42\nwalk\nforward\n100\n200\nsite\nboot-12\n9"
        self.assertEqual(signed["signature"], hmac.digest(SECRET.encode(),canonical.encode(),"sha256").hex())
        changed = sign(packet,dict(desired,controller_fence=dict(fence,grant_generation=10)),42,SECRET,issued=100,expires=200)
        self.assertNotEqual(signed["signature"],changed["signature"])
        for invalid in (dict(fence,service_id="injected\nvalue"),dict(fence,grant_generation=True)):
            with self.assertRaises(ValueError):
                validate_intent(dict(action,controller_fence=invalid), {"robot_id":"spider"}, {"modes":{"walk":["forward"]}})

    async def test_reconnect_while_previous_tcp_connection_is_half_open(self):
        samples = []
        stream = SimpleNamespace(service=SimpleNamespace(config={"robot": {"id": "spider"}}),
                                 publish_actuator=lambda packet, interval: samples.append(packet))
        receiver = SimpleNamespace(actuator_socket=None, config={"actuator_receiver_id": SOURCE},
                                   stream=stream, diagnostic=lambda **metrics: None)
        receiver.control = ActuatorControl(receiver, {"robot_id": "spider"}, {}, True)

        async def publish_boot(ws, boot, session):
            probe = json.loads(await ws.recv())
            now = time.monotonic_ns() // 1000
            await ws.send(json.dumps(dict(type="clock", id=probe["id"], boot_id=boot,
                                          received_monotonic_us=now, served_monotonic_us=now)))
            packet = tick(1)
            packet["boot_id"] = boot
            packet["spider_motion"]["session"] = session
            await ws.send(json.dumps(packet))
            self.assertEqual(json.loads(await ws.recv())["sequence"], 1)

        async with serve(lambda ws: receive(receiver, ws, ClockAlignment()), "127.0.0.1", 0) as server:
            uri = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/actuator"
            async with connect(uri) as old:
                await publish_boot(old, "old-boot", SESSION)
                async with connect(uri) as duplicate:
                    with self.assertRaises(ConnectionClosed) as closed:
                        await duplicate.recv()
                    self.assertEqual(closed.exception.rcvd.code, 1013)
                # A power loss sends no TCP FIN or WebSocket close. The old
                # connection still exists on the server but cannot answer a ping.
                old.transport.pause_reading()
                try:
                    async with asyncio.timeout(5), connect(uri) as new:
                        await publish_boot(new, "new-boot", "fedcba9876543210")
                        self.assertTrue(receiver.control.current(time.monotonic()))
                        self.assertEqual([p["boot_id"] for p in samples], ["old-boot", "new-boot"])
                finally:
                    old.transport.resume_reading()

    def test_invalid_identity_and_calibration(self):
        for patch in ({"receiver_id": "camera"}, {"robot_id": "rover"},
                      {"stream_sequence": -1}, {"capture_monotonic_us": False}):
            with self.assertRaises(ValueError):
                validate_tick({**tick(1), **patch}, SOURCE, "spider")
        value = tick(1)
        value["spider_motion"]["calibration"]["offsets_deg"] = [True]*8
        with self.assertRaises(ValueError):
            validate_tick(value, SOURCE, "spider")

    async def test_wireless_control_without_a_camera(self):
        with tempfile.TemporaryDirectory() as work:
            state = Path(work)
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            (state / "sensor-push.json").write_text(json.dumps({
                "token": CAMERA, "receiver_id": "spider-camera", "port": port, "listen": "127.0.0.1",
                "actuator_token": TOKEN, "actuator_receiver_id": SOURCE, "motion_enabled": True,
                "motion_secret": SECRET}))
            seen = queue.Queue()
            service = SimpleNamespace(state_dir=state, config={"robot": {"id": "spider"}},
                capabilities=[COMMAND], robot_identity={"robot_id": "spider"},
                robot_definition={"control": {"modes": {"calibration": ["save"]}}})
            service.sensor_ticks = stream = SimpleNamespace(service=service, error=None,
                publish_actuator=lambda p,i: seen.put(p))
            stream.push = receiver = SensorPushReceiver(stream)
            receiver.start()
            uri = f"ws://127.0.0.1:{port}/actuator"
            try:
                async with asyncio.timeout(8):
                    while not (state / "sensor-push-status.json").exists():
                        await asyncio.sleep(.02)
                    with self.assertRaises(InvalidStatus):
                        async with connect(uri, additional_headers={"Authorization": "Sensor "+CAMERA}):
                            self.fail("camera authenticated to actuator lane")
                    async with connect(uri, additional_headers={"Authorization": "Sensor "+TOKEN}) as ws:
                        clock = json.loads(await ws.recv())
                        now = time.monotonic_ns()//1000
                        await ws.send(json.dumps({"type": "clock", "id": clock["id"], "boot_id": "testboot",
                            "received_monotonic_us": now, "served_monotonic_us": now}))
                        initial = tick(1)
                        await ws.send(json.dumps(initial))
                        self.assertEqual(json.loads(await ws.recv())["sequence"], 1)
                        await asyncio.to_thread(seen.get, True, 2)
                        status = request(service, STATUS, {})
                        self.assertTrue(status["command_route_ready"])
                        self.assertEqual(status["motion"]["calibration"]["offsets_deg"], OFFSETS)
                        desired = {"robot_id": "spider", "mode": "calibration", "action": "save", "offsets_deg": OFFSETS}
                        with self.assertRaises(ValueError):
                            request(service, COMMAND, {**desired, "robot_id": "rover"})
                        with self.assertRaises(ValueError):
                            request(service, COMMAND, {**desired, "offsets_deg": [46]*8})
                        receipt = request(service, COMMAND, copy.deepcopy(desired))
                        self.assertEqual(receipt["session"], SESSION)
                        # A paused uplink cannot defer or extend this downlink.
                        command = json.loads(await asyncio.wait_for(ws.recv(), .3))
                        unsigned = {k:v for k,v in desired.items() if k != "robot_id"}
                        self.assertEqual(command, sign(initial, unsigned, receipt["sequence"], SECRET,
                                                       issued=command["issued_monotonic_us"],
                                                       expires=command["expires_monotonic_us"]))
                        self.assertGreater(command["issued_monotonic_us"], initial["capture_monotonic_us"])
                    await asyncio.sleep(.2)
                    stale = request(service, STATUS, {})
                    self.assertFalse(stale["command_route_ready"])
                    self.assertFalse(stale["motion_sample_fresh"])
                    self.assertEqual(stale["motion"]["calibration"]["offsets_deg"], OFFSETS)
                    self.assertGreater(stale["capture_age_upper_s"], .15)
                    self.assertLessEqual(stale["capture_age_lower_s"], stale["capture_age_upper_s"])
            finally:
                await asyncio.to_thread(receiver.close)

if __name__ == "__main__":
    unittest.main()
