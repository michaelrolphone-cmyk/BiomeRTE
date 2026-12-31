"""CPU stable sort must exactly preserve the original native merge-rank order."""
import subprocess, shutil, tempfile, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
@unittest.skipUnless(shutil.which("c++"),"Native C++ required")
class SkinTreeOrder(unittest.TestCase):
    def test_exact_moving_skin_tree_order(self):
        with tempfile.TemporaryDirectory() as d:
            exe=Path(d)/"tree"
            subprocess.run(["c++","-O3","-ffp-contract=off","-std=c++17","benchmarks/native_skin_tree_order_fixture.cpp","-o",str(exe)],cwd=ROOT,check=True)
            out=subprocess.check_output([str(exe)],cwd=ROOT,text=True,timeout=120)
            self.assertIn("Exact rank-equivalent skin trees: 200; explicit inherited tie passed",out)
