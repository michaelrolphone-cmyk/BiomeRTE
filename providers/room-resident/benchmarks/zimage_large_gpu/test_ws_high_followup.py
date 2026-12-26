import unittest
from ws_high_followup import project_batch64
class IncrementalMemoryTest(unittest.TestCase):
    def test_real_two_points_can_admit_64_when_whole_peak_scaling_rejects(self):
        a={"status":"passed","nvidiaPeakMiB":44284};b={"status":"passed","nvidiaPeakMiB":57000}
        p=project_batch64(a,b,97887)
        self.assertEqual(p["projected64MiB"],82432)
        self.assertTrue(p["try64"])
    def test_reject_only_measured_projection_or_no_valid_point(self):
        a={"status":"passed","nvidiaPeakMiB":44284};b={"status":"passed","nvidiaPeakMiB":65000}
        self.assertFalse(project_batch64(a,b,97887)["try64"])
        self.assertIsNone(project_batch64(a,{"status":"oom"},97887))
if __name__=="__main__":unittest.main()
