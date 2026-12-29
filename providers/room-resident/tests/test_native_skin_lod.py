"""Compare exact native portable contact outputs at both spatial policies."""
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("c++"), "Native C++ required")
class SkinResolution(unittest.TestCase):
    def test_swept_contact_order_and_refinement(self):
        with tempfile.TemporaryDirectory() as d:
            exe = pathlib.Path(d) / "skin"
            subprocess.run(["c++", "-O3", "-ffp-contract=off", "-std=c++17",
                            "benchmarks/native_skin_lod_fixture.cpp", "-o", str(exe)],
                           cwd=ROOT, check=True)

            def run(setting):
                rows = subprocess.check_output(
                    [str(exe)], env=dict(os.environ, ROOM_PHYSICAL_SKIN_LOD=setting),
                    cwd=ROOT, text=True, timeout=120).splitlines()
                return rows[:-1], json.loads(rows[-1])

            reference, full = run("0")
            adaptive, lod = run("1")
            self.assertEqual(reference, adaptive)
            self.assertEqual((full["enabled"], lod["enabled"]), (0, 1))
            self.assertEqual(full["sweeps"], lod["sweeps"])
            self.assertEqual(full["inputs"], lod["inputs"])
            self.assertEqual(full["inputs"], full["leaves"])
            self.assertGreater(lod["leaves"], 0)
            self.assertLess(lod["leaves"], full["leaves"])
            self.assertLess(lod["partitions"], full["partitions"])
