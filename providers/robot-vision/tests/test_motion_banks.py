import asyncio
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
import zlib

from actuator_control import ActuatorControl
from robot_motion import COMMAND, sign

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parents[1]/"firmware/spider/tools"))
from motion_bank import pack


class MotionBanks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sent = []
        self.fence = dict(service_id="owner", boot_epoch="e-1", grant_generation=2)
        self.control = ActuatorControl(
            SimpleNamespace(actuator_socket=SimpleNamespace(send=self.send), config={"motion_secret":"secret"}),
            {"robot_id":"spider"}, json.loads((ROOT/"spider-body-model.json").read_text())["control"], True)
        self.control.clock = SimpleNamespace(boot="test", bounds=(0,0), observed=time.monotonic(),
                                             offset_bounds=lambda _: (0,0))
        self.motion = dict(enabled=True, session="a"*16, state=0, controller_placement_v1=True,
                           joint_pose_available=True, factory_frame_v1=True, actuator_ready=True,
                           last_acknowledged_sequence=0, last_accepted_sequence=0, motion_bank_v1=0)
        self.packet = dict(type="spider_actuator.v1", receiver_id="spider-actuator", boot_id="test",
                           spider_motion=self.motion, capture_monotonic_us=100)
        self.observe(0)
        self.data = pack({"hello": {"frames":[[60,90,90,120,120,90,90,60,20]]*50}})
        self.auto = True

    def observe(self, seq):
        now = time.monotonic()
        self.packet["host_received_monotonic_s"] = now
        self.motion.update(last_acknowledged_sequence=seq, last_accepted_sequence=seq)
        self.control.observe(self.packet, (now, now))

    async def send(self, body):
        msg = json.loads(body)
        self.sent.append(msg)
        if self.auto:
            if msg["action"].startswith("c."):
                self.motion.update(motion_bank_v1=zlib.crc32(self.data), motion_names=["hello"])
            self.observe(msg["sequence"])

    async def command(self, mode, action):
        return await self.control.request(COMMAND, dict(robot_id="spider", mode=mode, action=action,
                                                       controller_fence=self.fence), None)

    async def test_signed_bank_and_wave(self):
        await self.command("motion_bank", "install."+self.data.hex())
        await self.control.bank_task
        self.assertEqual(self.control.transfer["state"], "active")
        self.assertEqual(b"".join(bytes.fromhex(m["action"][20:]) for m in self.sent[1:-1]),self.data)
        for m in self.sent:
            self.assertLess(len(json.dumps(m)),1400)
            self.assertEqual(m, sign(self.packet, dict(mode=m["mode"], action=m["action"],
                                                      controller_fence=self.fence), m["sequence"], "secret",
                                     issued=m["issued_monotonic_us"],expires=m["expires_monotonic_us"]))
        await self.command("routine","wave")
        self.assertEqual((self.sent[-1]["mode"], self.sent[-1]["action"]), ("named","hello"))
        self.motion["motion_names"] = []
        await self.command("routine","hello")
        self.assertEqual(self.sent[-1]["mode"], "factory_frame")
        self.control.routine_task.cancel()

    async def test_stop_interrupts_bank(self):
        self.auto = False
        await self.command("motion_bank", "install."+self.data.hex())
        task = self.control.bank_task
        await self.command("stop","none")
        await asyncio.gather(task, return_exceptions=True)
        self.assertEqual([m["mode"] for m in self.sent], ["motion_bank","stop"])
        self.assertEqual(self.control.transfer["state"],"interrupted")

    async def test_disconnect_and_busy(self):
        self.motion["state"] = 1
        self.assertEqual((await self.command("motion_bank","factory"))["availability"], "unavailable")
        self.motion["state"] = 0
        self.auto = False
        await self.command("motion_bank", "install."+self.data.hex())
        self.control.receiver.actuator_socket = None
        await self.control.bank_task
        self.assertEqual(self.control.transfer["state"], "unconfirmed")
        self.assertEqual(len(self.sent),1)

    async def test_explicit_factory_preserves_bank_and_returns_to_stand(self):
        import re
        from spider_factory_routines import STOCK_GAITS
        source = (ROOT.parents[1]/"firmware/spider/src/factory_keyframes.h").read_text()

        def rows(name):
            body = source.split("constexpr Keyframe "+name+"[] = {")[1].split("};")[0]
            return [tuple(map(int, re.findall("[0-9]+", line))) for line in body.splitlines() if "{{" in line]

        self.assertEqual(len(STOCK_GAITS), 6)
        for name, targets in STOCK_GAITS.items():
            action = name.removeprefix("factory_gait_")
            key = re.sub("_[a-z]", lambda m: m[0][1].upper(), action)
            self.assertEqual(list(targets), rows(key) + rows("stand"))
            self.assertNotIn(name, self.control.available_routines(self.motion))
            self.motion.update(motion_names=[action, "jump"], motion_bank_v1=123)
            self.assertIn(name, self.control.available_routines(self.motion))
            self.sent.clear()
            self.motion.update(control_source="socket", action="custom")
            await self.command("routine", name)
            await asyncio.wait_for(self.control.routine_task, 2)
            self.assertEqual([tuple(m["angles_deg"]+[m["duration_ms"]]) for m in self.sent],list(targets))
            self.assertTrue(all(m["mode"] in ("factory_frame","joint_pose") for m in self.sent))
            self.assertEqual(self.motion["motion_bank_v1"],123)
            self.motion["motion_names"] = []
