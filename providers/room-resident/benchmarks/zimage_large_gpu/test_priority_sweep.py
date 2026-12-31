import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import Mock
from priority_sweep import choose_followup, POLICY, capture_environment, run_with_recovery, summarize, direct, ws_next, ws_power_ok
class HandoffDecisionTests(unittest.TestCase):
    def test_actual_headroom_and_oom_drive_only_the_requested_branch(self):
        self.assertEqual(choose_followup({"status":"passed","nvidiaPeakMiB":43000},97887),32)
        self.assertIsNone(choose_followup({"status":"passed","nvidiaPeakMiB":60000},97887))
        self.assertEqual(choose_followup({"status":"oom"},97887),8)
        self.assertIsNone(choose_followup({"status":"failed"},97887))
    def test_high_point_retains_native_checkpointing(self):
        self.assertTrue(POLICY["gradient_checkpointing"])
        self.assertTrue(POLICY["release_frozen_components"])
    def test_exact_graph_failure_classified_and_other_failures_distinct(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);log=p/"run.log"
            for text,status in (
                ("RuntimeError: Cache thrashing is happening, please set MLX_CUDA_GRAPH_CACHE_SIZE to 800", "graph-cache"),
                ("CUDA Error: out of memory", "oom"),
                ("Some unrelated cache exception", "failed")):
                log.write_text(text)
                self.assertEqual(summarize(p,"optimized",16,1)["status"],status)
    def test_only_exact_graph_failure_retries_once_same_point_same_fixture(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            fn=Mock(side_effect=[{"status":"graph-cache"},{"status":"passed"}])
            self.assertEqual(run_with_recovery(p,16,2.6,run_trial=fn)["status"],"passed")
            self.assertEqual(len(fn.call_args_list),2)
            self.assertEqual(fn.call_args_list[0].args,fn.call_args_list[1].args)
            self.assertEqual([c.kwargs["graph_capture"] for c in fn.call_args_list],[True,False])
            self.assertEqual(json.loads((p/"summary.jsonl").read_text())["batch"],16)
    def test_no_retry_after_pre_disabled_graph_capture_or_unrelated_error(self):
        for policy,reason in ((False,"graph-cache"),(True,"oom"),(True,"failed")):
            runner=Mock(return_value={"status":reason})
            out=run_with_recovery(Path("/not-used"),16,graph_capture=policy,run_trial=runner)
            self.assertEqual(out["status"],reason)
            runner.assert_called_once()
    def test_capture_switch_reaches_clean_subprocess_environment(self):
        for value in (False,True):
            out=subprocess.check_output([sys.executable,"-B","-c","import os; print(os.environ['MLX_USE_CUDA_GRAPHS'])"],text=True,env=capture_environment(value))
            self.assertEqual(out.strip(),str(int(value)))
    def test_ws_actual_power_and_model(self):
        def hw(name,cap):return (name,"97887",str(cap),"600","600","2400","14000")
        self.assertTrue(ws_power_ok(hw("NVIDIA RTX PRO 6000 Blackwell Workstation Edition",600)))
        self.assertTrue(ws_power_ok(hw("NVIDIA RTX PRO 6000 Blackwell Workstation Edition",450)))
        self.assertFalse(ws_power_ok(hw("NVIDIA RTX PRO 6000 Blackwell Workstation Edition",250)))
        self.assertFalse(ws_power_ok(hw("NVIDIA RTX PRO 6000 Blackwell Max-Q Workstation Edition",450)))
    def test_direct_high_batch_requires_measured_headroom(self):
        self.assertEqual(ws_next({"status":"passed","nvidiaPeakMiB":22000},97887),64)
        self.assertEqual(ws_next({"status":"passed","nvidiaPeakMiB":39532},97887),32)
        self.assertIsNone(ws_next({"status":"passed","nvidiaPeakMiB":55000},97887))
        self.assertIsNone(ws_next({"status":"failed","nvidiaPeakMiB":22000},97887))
if __name__=="__main__":unittest.main()
