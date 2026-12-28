"""Wire compatibility of optional CUDA diagnostics, with no device timing claims."""
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("node") and (ROOT / "node_modules/three").is_dir(),
                     "Node with provider dependencies required")
class ContactProfile(unittest.TestCase):
    def decode(self, phases, counters):
        with tempfile.TemporaryFile() as read, tempfile.TemporaryFile() as write:
            read.write(struct.pack("<4I", 0x31505243, phases, 0, counters))
            read.write(bytes(phases * 28))
            read.write(struct.pack("<" + str(counters) + "Q", *range(counters)))
            read.seek(0)
            fds = read.fileno(), write.fileno()
            env = dict(PATH=os.environ["PATH"], TEXTILE_GPU_DEVICE="cuda", TEXTILE_GPU_PROFILE="1",
                       TEXTILE_GPU_PROTOCOL="variational-v2", TEXTILE_GPU_READ_FD=str(fds[0]),
                       TEXTILE_GPU_WRITE_FD=str(fds[1]))
            script = """import {variationalDevice} from './textile_gpu.mjs';
                        const device=await variationalDevice();
                        console.log(JSON.stringify(device.profile()));"""
            run = subprocess.run(["node", "--input-type=module", "-e", script], env=env,
                                 cwd=ROOT, pass_fds=fds, capture_output=True, timeout=20)
            if run.returncode:
                self.assertIn(b"Invalid CUDA profiling receipt", run.stderr)
                return None
            self.assertEqual(read.read(), b"")
            return json.loads(run.stdout)

    def test_compatible_profiles(self):
        for n in (24, 32):
            report = self.decode(n, 10)
            self.assertEqual(len(report["kernels"]), n)
            self.assertNotIn("contactSchedule", report)
        report = self.decode(32, 24)
        self.assertEqual(report["capsuleSchedule"]["serialSweeps"], 9)
        schedule = report["contactSchedule"]
        self.assertEqual(schedule["self"]["candidateRows"], 11)
        self.assertEqual(schedule["cross"]["windows"], 16)
        self.assertEqual(schedule["skin"]["serialSweeps"], 21)
        self.assertEqual(schedule["orderedDecisions"], dict(start=22, trial=23))

    def test_unknown_version(self):
        self.assertIsNone(self.decode(24, 24))
        self.assertIsNone(self.decode(32, 25))
