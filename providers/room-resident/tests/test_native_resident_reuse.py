"""Exact native contact reuse with real narrow phases and changing sweep inputs."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which("c++"), "C++17 required")
class ResidentReuse(unittest.TestCase):
    def test_ordered_self_capsule_and_frozen_masks(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "reuse"
            source = Path(__file__).with_name("native_resident_reuse.cpp")
            subprocess.run(["c++", "-std=c++17", "-ffp-contract=off", source, "-o", binary], check=True)
            subprocess.run([binary], check=True, timeout=60)


if __name__ == "__main__":
    unittest.main()
