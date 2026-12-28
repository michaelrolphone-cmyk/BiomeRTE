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
class DeviceRollback(unittest.TestCase):
    def test_failed_grip_release_and_restore(self):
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
                result = subprocess.run(["node", "benchmarks/device-rollback.mjs"], env=env,
                                        pass_fds=(reader, writer), capture_output=True, text=True,
                                        cwd=ROOT, timeout=60)
                worker.stdin.close()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(worker.wait(timeout=5), 0)
                report = json.loads(result.stdout)
                self.assertEqual(len(report["unresolvedJ"]), 4)
                self.assertTrue(all(e > 0 for e in report["unresolvedJ"]))
                self.assertEqual(report["stats"]["portableIntervals"], 4)
                self.assertGreater(report["stats"]["provisionalSubsteps"], 0)
                self.assertGreater(report["stats"]["rollbacks"], 2)
                self.assertEqual(report["stats"]["fallbacks"], 0)
                self.assertGreater(report["stats"]["deviceOuterRestores"], 0)
                print(result.stdout.strip())


if __name__ == "__main__":
    unittest.main()
