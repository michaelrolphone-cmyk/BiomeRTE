"""Actual common native fresh contact metadata, with original V8 comparator."""
import json,os
from pathlib import Path
import shutil,subprocess,tempfile,unittest

ROOT=Path(__file__).resolve().parents[1]

@unittest.skipUnless(shutil.which("c++") and shutil.which("node"),"Native C++ and Node required")
class FreshOrder(unittest.TestCase):
    def test_single_coupled_and_partial_actual_order(self):
        with tempfile.TemporaryDirectory() as d:
            solver=Path(d)/"solver"
            subprocess.run(["c++","-O3","-ffp-contract=off","-std=c++17","native/textile_gpu/solver.cpp","-o",str(solver)],cwd=ROOT,check=True)
            with subprocess.Popen([solver],stdin=subprocess.PIPE,stdout=subprocess.PIPE) as worker:
                fd=(worker.stdout.fileno(),worker.stdin.fileno())
                env=dict(os.environ,TEXTILE_GPU_DEVICE="portable",TEXTILE_GPU_POLICY="benchmark",TEXTILE_GPU_PROTOCOL="variational-v2",
                         TEXTILE_GPU_READ_FD=str(fd[0]),TEXTILE_GPU_WRITE_FD=str(fd[1]))
                try:
                    raw=subprocess.check_output(["node","benchmarks/device-fresh-order.mjs"],cwd=ROOT,env=env,pass_fds=fd,timeout=120)
                except BaseException:
                    worker.terminate();raise
                worker.stdin.close();worker.wait(timeout=5)
                self.assertEqual(worker.returncode,0)
            report=json.loads(raw)
            self.assertEqual(report["device"]["nativeContactOrderInitializations"],4)
            self.assertEqual(report["device"]["fallbacks"],0)
            self.assertEqual(report["device"]["faults"],0)
            self.assertEqual(report["device"]["portableIntervals"],6)
            self.assertTrue(all(x["maxError"]==0 for x in report["results"]))
            print(raw.decode())
