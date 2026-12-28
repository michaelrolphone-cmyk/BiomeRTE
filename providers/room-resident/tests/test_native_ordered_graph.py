import pathlib
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which("c++"), "requires C++17")
class OrderedGraph(unittest.TestCase):
    def test_exact_contacts_across_workspace_windows(self):
        src = pathlib.Path(__file__).with_name("native_ordered_graph.cpp")
        with tempfile.TemporaryDirectory() as tmp:
            binary = pathlib.Path(tmp) / "ordered"
            subprocess.run(["c++", "-std=c++17", "-O2", "-ffp-contract=off",
                            src, "-o", binary], check=True, timeout=120)
            subprocess.run([binary], check=True, timeout=60)


if __name__ == "__main__":
    unittest.main()
