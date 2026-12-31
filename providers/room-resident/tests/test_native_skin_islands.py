import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which("c++"), "requires C++17")
class SkinIslands(unittest.TestCase):
    def test_projection_order_cache_and_reactions(self):
        src = pathlib.Path(__file__).with_name("native_skin_islands.cpp")
        with tempfile.TemporaryDirectory() as tmp:
            binary = pathlib.Path(tmp) / "islands"
            subprocess.run(["c++", "-std=c++17", "-O2", "-ffp-contract=off", "-pthread",
                            src, "-o", binary], check=True, timeout=180)
            for workers in ("1", "2", "4"):
                with self.subTest(workers=workers):
                    subprocess.run([binary], check=True, timeout=60,
                                   env=dict(os.environ, ROOM_SKIN_THREADS=workers))


if __name__ == "__main__":
    unittest.main()
