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
class DeviceOccupancy(unittest.TestCase):
    def test_actual_sampled_occupancy_contact(self):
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
                result = subprocess.run(["node", "benchmarks/device-occupancy.mjs"], env=env,
                                        pass_fds=(reader, writer), capture_output=True, text=True,
                                        cwd=ROOT, timeout=60)
                worker.stdin.close()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(worker.wait(timeout=5), 0)
                report = json.loads(result.stdout)
                self.assertGreater(report["stats"]["attempts"], 0)
                self.assertEqual(report["stats"]["fallbacks"], 0)
                self.assertEqual(report["stats"]["faults"], 0)
                self.assertTrue(any(row["cpu"]["tally"]["acceptedTrial"] > 0 for row in report["results"]))
                for row in report["results"]:
                    self.assertTrue(row["cpu"]["r"]["checked"])
                    self.assertGreater(row["cpu"]["tally"]["trial"], 0)
                    self.assertGreater(row["cpu"]["tally"]["external"]+row["cpu"]["tally"]["acceptedTrial"], 0)
                    if row["scenario"].get("repeat"):
                        self.assertGreater(row["dispatch"]["reuse"], 0)
                    else:
                        self.assertGreater(row["cpu"]["force"], 0)
                        self.assertEqual(row["dispatch"]["outer"], 1)
                print(result.stdout.strip())


if __name__ == "__main__":
    unittest.main()
