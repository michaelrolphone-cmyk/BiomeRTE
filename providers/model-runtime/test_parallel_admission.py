import threading
import tempfile
import time
import unittest
from pathlib import Path
from model_runtime import ModelRuntime

class FakeModels:
    def __init__(self):
        self.prepared=[]
        self.released=[]
        self.lock=threading.Lock()
    def prepare(self,kind,model,progress=None):
        with self.lock:self.prepared.append((kind,model))
        return model
    def inference_capacity(self,instance):return 4
    def release(self,kind):
        with self.lock:self.released.append(kind)

class SharedAdmission(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name);self.models=FakeModels()
        self.runtime=ModelRuntime(self.root,self.models,alive=lambda pid:'alive')
        self.workers=[]
        self.errors=[]
        self.addCleanup(self.join)
    def join(self):
        for t,release,_ in self.workers:release.set()
        for t,_,_ in self.workers:t.join(8)
        self.assertFalse(self.errors)
        self.assertTrue(all(not t.is_alive() for t,_,_ in self.workers))
    def start(self,kind='llm',model='resident',shared=True):
        entered=threading.Event();release=threading.Event()
        def f():
            try:
                with self.runtime.slot(kind,model,shared=shared) as selected:
                    entered.set()
                    if not release.wait(12):raise AssertionError('fixture release missing')
            except Exception as exc:self.errors.append(exc)
        t=threading.Thread(target=f);t.start()
        self.workers.append((t,release,entered));return entered,release
    def queued(self):
        for _ in range(40):
            if any(x['phase']=='queued' for x in self.runtime.state()):return
            time.sleep(.05)
        raise AssertionError('expected queued request')
    def test_four_live_slots_share_one_load_and_fifth_waits(self):
        first=[self.start() for _ in range(4)]
        for entered,_ in first:self.assertTrue(entered.wait(6))
        self.assertEqual(len([r for r in self.runtime.state() if r['phase']=='running']),4)
        self.assertEqual(self.models.prepared,[('llm','resident')])
        fifth=self.start();self.queued();self.assertFalse(fifth[0].is_set())
        first[0][1].set();self.assertTrue(fifth[0].wait(6))
        self.assertEqual(self.models.prepared,[('llm','resident')])
    def test_switch_drains_readers_and_is_not_starved(self):
        current=[self.start() for _ in range(2)]
        for entered,_ in current:self.assertTrue(entered.wait(6))
        switch=self.start('image',None,False);self.queued()
        later=self.start();time.sleep(.3);self.assertFalse(later[0].is_set())
        current[0][1].set();time.sleep(.3);self.assertFalse(switch[0].is_set())
        current[1][1].set();self.assertTrue(switch[0].wait(6));self.assertFalse(later[0].is_set())
        switch[1].set();self.assertTrue(later[0].wait(6))
        self.assertEqual(self.models.prepared,[('llm','resident'),('image',None),('llm','resident')])
    def test_exclusive_legacy_client_keeps_isolation(self):
        first=self.start(shared=False);self.assertTrue(first[0].wait(6))
        later=self.start();self.queued();self.assertFalse(later[0].is_set())
        first[1].set();self.assertTrue(later[0].wait(6))
