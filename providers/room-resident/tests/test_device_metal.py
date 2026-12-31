"""Explicit actual hardware qualification, no production backend selection."""
import json
import os
from pathlib import Path
import platform
import subprocess
import unittest

ROOT=Path(__file__).resolve().parents[1]

@unittest.skipUnless(platform.system()=="Darwin" and os.environ.get("TEXTILE_TEST_METAL")=="1","Explicit actual Metal hardware run")
class DeviceMetal(unittest.TestCase):
    def test_common_worker_partial_device(self):
        result=subprocess.run(["python3","benchmarks/device-metal-runtime.py","--fixture","coupled"],cwd=ROOT,capture_output=True,text=True,timeout=360,check=True)
        r=json.loads(result.stdout);stats=r["report"]["device"]
        self.assertIn("Apple",r["metalDevice"])
        self.assertGreater(stats["metalDescents"],0)
        self.assertEqual(stats["deviceIntervals"],0)
        self.assertEqual(stats["faults"],0)
        self.assertEqual(stats["fallbacks"],0)
        print(result.stdout)
