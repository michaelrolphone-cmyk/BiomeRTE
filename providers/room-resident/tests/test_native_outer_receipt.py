"""Run the compact outer receipt oracle without a CUDA dependency."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("c++"), "Requires C++17")
class OuterReceipt(unittest.TestCase):
    def test_mixed_contact_compaction_and_subinterval_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / "receipt"
            subprocess.run(["c++", "-std=c++17", "-ffp-contract=off",
                            "tests/native_outer_receipt.cpp", "-o", fixture],
                           cwd=ROOT, check=True, timeout=120)
            subprocess.run([fixture], check=True, timeout=30)
