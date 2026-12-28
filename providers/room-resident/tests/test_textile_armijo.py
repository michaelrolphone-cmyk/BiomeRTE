"""Check the certified CUDA predicate math with a portable binary64 oracle."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which("c++"), "Requires a C++17 compiler")
class ArmijoBounds(unittest.TestCase):
    def test_ordered_attachment_layers(self):
        source = Path(__file__).with_name("native_textile_links.cpp")
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "links"
            subprocess.run(["c++", "-std=c++17", "-ffp-contract=off",
                            str(source), "-o", str(binary)], check=True, timeout=120)
            subprocess.run([str(binary)], check=True, timeout=60)

    def test_ordered_decisions(self):
        source = Path(__file__).with_name("native_textile_armijo.cpp")
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "armijo"
            subprocess.run(["c++", "-std=c++17", "-O2", "-ffp-contract=off",
                            str(source), "-o", str(binary)], check=True, timeout=60)
            subprocess.run([str(binary)], check=True, timeout=60)


if __name__ == "__main__":
    unittest.main()
