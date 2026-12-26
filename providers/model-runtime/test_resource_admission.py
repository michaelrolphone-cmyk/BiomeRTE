import tempfile,threading,time,unittest
from pathlib import Path
from model_runtime import ModelRuntime,HostMemoryPolicy
from test_parallel_admission import FakeModels

class Budget(HostMemoryPolicy):
    def __init__(self,available=100,normal=True,stable=True):
        self.available=available;self.normal=normal;self.stable=stable
    def profile(self,key):
        return {"llm-profile":30,"photo-profile":40}.get(key)
    def snapshot(self):return dict(available=self.available,normal=self.normal,stable=self.stable)

class ResourceAdmission(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.models=FakeModels();self.budget=Budget()
        self.runtime=ModelRuntime(Path(self.tmp.name),self.models,alive=lambda pid:"alive",resources=self.budget)
        self.workers=[];self.errors=[];self.addCleanup(self.finish)
    def finish(self):
        for _,release,_ in self.workers:release.set()
        for t,_,_ in self.workers:t.join(5)
        self.assertFalse(self.errors)
        self.assertTrue(all(not t.is_alive() for t,_,_ in self.workers))
    def start(self,kind,profile,model=None):
        entered=threading.Event();release=threading.Event()
        def run():
            try:
                with self.runtime.slot(kind,model,shared=kind=="llm",resource_profile=profile):
                    entered.set();release.wait(8)
            except BaseException as e:self.errors.append(e)
        t=threading.Thread(target=run);t.start();self.workers.append((t,release,entered));return entered,release
    def test_calibrated_photo_shares_active_llm_without_unload(self):
        a=self.start("llm","llm-profile","resident");self.assertTrue(a[0].wait(4))
        b=self.start("image","photo-profile");self.assertTrue(b[0].wait(4))
        self.assertEqual(self.models.prepared,[("llm","resident")])
        c=self.start("llm","llm-profile","resident");self.assertTrue(c[0].wait(4))
        self.assertEqual(len([r for r in self.runtime.state() if r["phase"]=="running"]),3)
        b[1].set();time.sleep(.2);self.assertEqual(self.models.released,[])
    def test_insufficient_headroom_uses_existing_unload_queue(self):
        self.budget.available=69
        a=self.start("llm","llm-profile","resident");self.assertTrue(a[0].wait(4))
        b=self.start("image","photo-profile");time.sleep(.4);self.assertFalse(b[0].is_set())
        a[1].set();self.assertTrue(b[0].wait(4));self.assertEqual(self.models.prepared,[("llm","resident"),("image",None)])
    def test_unknown_profile_stays_exclusive(self):
        a=self.start("llm","llm-profile","resident");self.assertTrue(a[0].wait(4))
        b=self.start("image","unknown");time.sleep(.4);self.assertFalse(b[0].is_set())
        a[1].set();self.assertTrue(b[0].wait(4))
    def test_pressure_or_swap_churn_refuses_overlap(self):
        for normal,stable in [(False,True),(True,False)]:
            self.budget.normal,self.budget.stable=normal,stable
            self.assertFalse(self.budget.allows([30,40]))
        self.budget.normal=self.budget.stable=True
        self.assertTrue(self.budget.allows([30,40]))

class Calibration(unittest.TestCase):
    def test_independent_complete_measurements_graduate_and_raise_bound(self):
        with tempfile.TemporaryDirectory() as d:
            policy=HostMemoryPolicy(Path(d))
            policy.record("photo",30,True,exact=True,sample="one")
            policy.record("photo",35,True,exact=True,sample="one")
            policy.record("photo",40,False,exact=False,sample="interrupted")
            policy.record("photo",38,True,exact=True,sample="two")
            self.assertIsNone(policy.profile("photo"))
            policy.record("photo",39,True,exact=True,sample="three")
            self.assertEqual(policy.profile("photo"),45)
            policy.record("photo",50,False,exact=False,sample="later")
            self.assertEqual(policy.profile("photo"),65)
            self.assertIsNone(policy.profile("unknown"))
