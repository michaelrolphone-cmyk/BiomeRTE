"""Run the real variational adapter on a portable worker through inherited pipes."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "posix" and shutil.which("c++") and shutil.which("node")
                     and (ROOT / "node_modules/three").is_dir(), "Requires Node, Three.js and C++17")
class DeviceSkin(unittest.TestCase):
    def test_ordered_skin_layers_and_overflow(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "fixture"
            subprocess.run(["c++", "-std=c++17", "-O3", "-ffp-contract=off",
                            "benchmarks/native_skin_layers_fixture.cpp", "-o", binary],
                           cwd=ROOT, check=True, timeout=120)
            report = json.loads(subprocess.check_output([binary], text=True, timeout=30))
            self.assertTrue(report["serialLayerOverflowExact"])
            self.assertGreater(report["actualTouchRanks"], 0)
            self.assertGreater(report["forceN"], 0)
            self.assertGreater(report["workJ"], 0)

    def test_bidirectional_moving_signed_skin(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "solver"
            subprocess.run(["c++", "-std=c++17", "-O3", "-ffp-contract=off",
                            "native/textile_gpu/solver.cpp", "-o", binary],
                           cwd=ROOT, check=True, timeout=120)
            with subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as worker:
                reader, writer = worker.stdout.fileno(), worker.stdin.fileno()
                env = dict(os.environ, TEXTILE_GPU_DEVICE="portable", TEXTILE_GPU_POLICY="benchmark",
                           TEXTILE_GPU_PROTOCOL="variational-v2", TEXTILE_GPU_READ_FD=str(reader),
                           TEXTILE_GPU_WRITE_FD=str(writer))
                result = subprocess.run(["node", "benchmarks/device-skin.mjs"], env=env,
                                        pass_fds=(reader, writer), capture_output=True, text=True,
                                        cwd=ROOT, timeout=60)
                worker.stdin.close()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(worker.wait(timeout=5), 0)
                report = json.loads(result.stdout)
                self.assertGreater(report["device"]["attempts"], 0)
                self.assertGreater(report["device"]["skinNumericUpdates"], 0)
                self.assertGreater(report["device"]["skinResidentReuses"], 0)
                self.assertEqual(report["device"]["fallbacks"], 0)
                print(result.stdout.strip())


if __name__ == "__main__":
    unittest.main()
