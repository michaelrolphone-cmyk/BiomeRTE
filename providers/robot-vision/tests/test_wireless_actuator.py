import asyncio
import copy
import json
from pathlib import Path
import queue
import socket
import tempfile
import time
from types import SimpleNamespace
import unittest

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus
from robot_motion import COMMAND, STATUS, request, sign
from sensor_push import SensorPushReceiver
from spider_actuator import validate_tick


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
