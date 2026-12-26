import json,tempfile,unittest
from pathlib import Path
import photo_capacity as cap
import vast_compute

def manifest(width=624,height=1024,guided=True):
    return dict(width=width,height=height,controls={"depth":{},"pose":{}} if guided else {})

class Capacity(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
    def test_measured_guided_failure_prefers_capacity_not_card_name(self):
        rgb=cap.profile(manifest(guided=False),self.root)
        guided=cap.profile(manifest(),self.root)
        self.assertEqual(rgb["minimumGpuMiB"],32357)
        self.assertGreater(guided["minimumGpuMiB"],40000)
        self.assertLess(guided["minimumGpuMiB"],49140)
        policy=cap.quote_policy(guided)
        self.assertEqual(policy["minComputeCap"],800)
        self.assertNotIn("gpuNames",policy)
        self.assertNotIn("maxRate",policy)
        self.assertEqual(policy["selection"],"lowest-rate")
        quote=dict(id=1,dph_total=.5,duration=100000,gpu_ram=32607,cuda_max_good=13.,cpu_ram=32000,compute_cap=1200,disk_space=100,num_gpus=1,direct_port_count=1,rentable=True,rented=False)
        self.assertFalse(vast_compute.compatible_quote(quote,policy,56))
        self.assertTrue(vast_compute.compatible_quote(dict(quote,gpu_ram=49140,compute_cap=860),policy,56))
        self.assertFalse(vast_compute.compatible_quote(dict(quote,gpu_ram=49152,compute_cap=750),policy,56))
    def test_actual_gpu_capacity_and_bf16_not_reported_quote(self):
        profile=cap.profile(manifest(),self.root)
        dev=cap.parse_device("49140, 48500, 8.6\n")
        cap.validate_device(profile,dev)
        for text in ("32607, 32000, 12.0","49140, 20000, 8.9","49152, 49000, 7.5"):
            with self.assertRaises(RuntimeError):cap.validate_device(profile,cap.parse_device(text))
    def test_observed_future_failure_raises_equivalent_workload_floor(self):
        p=self.root/"prior";p.mkdir()
        (p/"photo-manifest.json").write_text(json.dumps(manifest()))
        (p/"manifest.json").write_text(json.dumps({"remoteFailure":"out of memory","photoProgress":{"nativeFailed":True,"memory":{"gpuTotalMiB":49140}}}))
        self.assertEqual(cap.profile(manifest(),self.root)["minimumGpuMiB"],49141)
        self.assertLess(cap.profile(manifest(guided=False),self.root)["minimumGpuMiB"],49141)
    def test_size_aware_not_fixed_card_or_limit(self):
        small=cap.profile(manifest(width=320,height=512),self.root)
        normal=cap.profile(manifest(),self.root)
        large=cap.profile(manifest(width=1024,height=1024),self.root)
        self.assertLess(small["minimumGpuMiB"],normal["minimumGpuMiB"])
        self.assertGreater(large["minimumGpuMiB"],normal["minimumGpuMiB"])
