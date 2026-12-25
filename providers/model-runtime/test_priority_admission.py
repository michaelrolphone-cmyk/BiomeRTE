import pathlib
import tempfile
import threading
import time
import unittest
from model_runtime import ModelRuntime

class Models:
    def prepare(self,kind,model,progress=None):return model
    def inference_capacity(self,model):return 2
    def release(self,kind):pass

class PriorityAdmission(unittest.TestCase):
    def test_paid_caption_gets_first_free_shared_slot(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=ModelRuntime(pathlib.Path(tmp),models=Models())
            release=[threading.Event() for _ in range(4)]
            admitted=[threading.Event() for _ in range(4)]
            def work(i,priority=False):
                with state.slot("llm","model",shared=True,priority=priority):
                    admitted[i].set();release[i].wait(8)
            threads=[]
            def start(i,priority=False):
                t=threading.Thread(target=work,args=(i,priority),daemon=True);threads.append(t);t.start()
            try:
                start(0);self.assertTrue(admitted[0].wait(3))
                start(1);self.assertTrue(admitted[1].wait(3))
                start(2)
                for _ in range(50):
                    if any(r["phase"]=="queued" for r in state.state()):break
                    time.sleep(.02)
                start(3,True)
                for _ in range(50):
                    if any(r["phase"]=="queued" and r["priority"] for r in state.state()):break
                    time.sleep(.02)
                release[0].set()
                self.assertTrue(admitted[3].wait(3))
                self.assertFalse(admitted[2].is_set())
                release[1].set()
                self.assertTrue(admitted[2].wait(3))
            finally:
                for e in release:e.set()
                for t in threads:t.join(3)

if __name__=="__main__":unittest.main()
