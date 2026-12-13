import hashlib
import hmac
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[3]
SPIDER = ROOT / "firmware/spider"
sys.path[:0] = [str(SPIDER / "tools"), str(ROOT / "providers/robot-vision")]
import motion_bank as mb
import robot_motion as rm

FRAME = [62,90,90,120,120,90,90,60,20]
BANK = {"forward": {"frames": [FRAME, FRAME], "loop": 1},
        "jump": {"frames": [FRAME, FRAME]}, "stand": {"frames": [FRAME]}}
FENCE = dict(service_id="owner", boot_epoch="epoch-1", grant_generation=4)


class TestMotionBank(unittest.TestCase):
    def test_native(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "test"
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-I"+str(SPIDER/"src"), str(SPIDER/"tests/motion_bank.cpp"),
                            "-o", str(exe)], check=True)
            paths = []
            for i, spec in enumerate([BANK, {"hello": {"frames": [FRAME]}}]):
                path = Path(tmp) / str(i)
                path.write_text("".join(x["action"]+"\n" for x in mb.commands(mb.pack(spec))))
                paths.append(path)
            subprocess.run([exe, *paths], check=True)

    def test_validation(self):
        for name in ["stop", "wave", "x\ny", "a"*16, "1bad"]:
            with self.assertRaises(ValueError):
                mb.pack({name: BANK["jump"]})
        for frame in [[0]+FRAME[1:], FRAME[:-1]+[19], FRAME[:-1]+[False]]:
            with self.assertRaises(ValueError):
                mb.pack({"hello": {"frames": [frame]}})
        with self.assertRaises(ValueError):
            mb.pack({"jump": BANK["forward"]})

    def test_wire(self):
        motion = dict(enabled=True, session="a"*16, motion_bank_v1=0, state=0,
                      controller_placement_v1=True, actuator_ready=True)
        packet = dict(type="spider_actuator.v1", receiver_id="spider-actuator",
                      boot_id="test", spider_motion=motion, capture_monotonic_us=100)
        for msg in mb.commands(mb.pack(BANK)):
            desired = rm.validate_intent(dict(msg, controller_fence=FENCE), {"robot_id":"spider"}, {})
            self.assertTrue(rm.command_ready(packet, "motion_bank", FENCE))
            self.assertFalse(rm.command_ready(packet, "motion_bank"))
            signed = rm.sign(packet, desired, 1, "secret")
            self.assertLess(len(json.dumps(signed)), 1400)
            body = "\n".join(["spider_command.v2", "a"*16, "spider-actuator", "1",
                              "motion_bank", msg["action"], "100", "400100", "owner", "epoch-1", "4"])
            self.assertEqual(signed["signature"], hmac.new(b"secret", body.encode(), hashlib.sha256).hexdigest())
        self.assertFalse(rm.command_ready(packet,"named",FENCE,"jump"))
        motion["motion_names"] = ["jump"]
        self.assertTrue(rm.command_ready(packet,"named",FENCE,"jump"))
        motion["state"] = 1
        self.assertFalse(rm.command_ready(packet,"motion_bank",FENCE))

    def test_ack(self):
        state = dict(session="test", state=0, motion_bank_v1=0, last_acknowledged_sequence=0)
        def send(msg):
            state["last_acknowledged_sequence"] += 1
            if msg["action"].startswith("c."):
                state.update(motion_bank_v1=zlib.crc32(mb.pack(BANK)), motion_names=list(BANK))
            return dict(session="test", delivery="queued", sequence=state["last_acknowledged_sequence"])
        self.assertEqual(mb.install(BANK,send,state.copy), zlib.crc32(mb.pack(BANK)))
        with self.assertRaises(RuntimeError):
            mb.install(BANK,lambda _: dict(session="different", delivery="queued"),state.copy)


if __name__ == "__main__":
    unittest.main()
