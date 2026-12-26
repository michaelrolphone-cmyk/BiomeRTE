import unittest
from priority_sweep import choose_followup, POLICY
class HandoffDecisionTests(unittest.TestCase):
    def test_actual_headroom_and_oom_drive_only_the_requested_branch(self):
        self.assertEqual(choose_followup({"status":"passed","nvidiaPeakMiB":43000},97887),32)
        self.assertIsNone(choose_followup({"status":"passed","nvidiaPeakMiB":60000},97887))
        self.assertEqual(choose_followup({"status":"oom"},97887),8)
        self.assertIsNone(choose_followup({"status":"failed"},97887))
    def test_high_point_retains_native_checkpointing(self):
        self.assertTrue(POLICY["gradient_checkpointing"])
        self.assertTrue(POLICY["release_frozen_components"])
if __name__=="__main__":unittest.main()
