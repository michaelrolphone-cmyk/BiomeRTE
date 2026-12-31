import asyncio
import json
from pathlib import Path
import time
from types import SimpleNamespace
import unittest

from actuator_control import ActuatorControl
from robot_motion import COMMAND, sign
from spider_factory_routines import ROUTINES
from test_wireless_actuator import SECRET, tick


class FactoryRoutinesTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sent = []
        self.control = ActuatorControl(
            SimpleNamespace(actuator_socket=SimpleNamespace(send=self.send), config={"motion_secret": SECRET}),
            {"robot_id": "spider"},
            json.loads((Path(__file__).parents[1]/"spider-body-model.json").read_text())["control"], True)
        self.packet = tick(1)
        self.packet["spider_motion"].update(joint_pose_available=True, factory_frame_v1=True)
        self.control.clock = SimpleNamespace(boot=self.packet["boot_id"], bounds=(0, 0),
                                             observed=time.monotonic(), offset_bounds=lambda _: (0, 0))
        self.report(0, 0)

    def report(self, sequence, state, source="socket"):
        now = time.monotonic()
        self.packet["host_received_monotonic_s"] = now
        self.packet["spider_motion"].update(state=state, action="custom", control_source=source,
                                           last_accepted_sequence=sequence, last_acknowledged_sequence=sequence)
        self.control.observe(self.packet, (now, now))

    async def send(self, body):
        self.sent.append(json.loads(body))

    async def play(self, name):
        return await self.control.request(COMMAND, {"robot_id": "spider", "mode":"routine","action":name}, None)

    async def test_installed_board_preflights_every_frame_before_sending(self):
        self.packet["spider_motion"].pop("factory_frame_v1")
        motion = self.control.status(time.monotonic())["motion"]
        self.assertEqual(set(motion["available_routines"]), {"fighting", "dance1", "dance3"})
        for name in ("hello", "pushup", "dance2"):
            with self.assertRaisesRegex(ValueError, "factory_frames_require_actuator_update"):
                await self.play(name)
        self.assertEqual(self.sent, [])

    async def test_all_factory_programs_wait_for_complete_acknowledged_frames(self):
        for name, rows in ROUTINES.items():
            self.sent.clear()
            await self.play(name)
            playing = self.control.routine_task
            for i, row in enumerate(rows):
                await asyncio.sleep(0)
                self.assertEqual(len(self.sent), i+1)
                cmd = self.sent[-1]
                self.assertEqual(cmd["angles_deg"]+[cmd["duration_ms"]], list(row))
                desired = {k:cmd[k] for k in ("mode","action","angles_deg","duration_ms","stance_mask")}
                expected = sign(self.packet, desired, cmd["sequence"], SECRET,
                                issued=cmd["issued_monotonic_us"], expires=cmd["expires_monotonic_us"])
                self.assertEqual(cmd, expected)
                self.report(cmd["sequence"], 2)
                await asyncio.sleep(0)
                self.assertEqual(len(self.sent), i+1)
                self.report(cmd["sequence"], 0)
                for _ in range(4):
                    await asyncio.sleep(0)
            await asyncio.wait_for(playing, 1)
            self.assertIsNone(self.control.routine_progress)

    async def test_stop_and_infrared_takeover_cancel_remaining_frames(self):
        await self.play("dance1")
        previous = self.control.routine_task
        await self.control.request(COMMAND, {"robot_id":"spider","mode":"stop","action":"none"}, None)
        await asyncio.gather(previous, return_exceptions=True)
        self.assertEqual([c["mode"] for c in self.sent], ["joint_pose","stop"])
        await self.play("dance1")
        playing = self.control.routine_task
        self.report(self.sent[-1]["sequence"], 0, "infrared")
        await asyncio.wait_for(playing, 1)
        self.assertEqual(len(self.sent), 3)
