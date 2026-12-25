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

    def test_queued_caption_priority_changes_exact_ticket_before_admission(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime=ModelRuntime(pathlib.Path(tmp),models=Models(),alive=lambda pid:'fixture')
            release=[threading.Event() for _ in range(3)]
            admitted=[threading.Event() for _ in range(3)]
            priority=threading.Event();threads=[];errors=[]
            def start(i,kind,model,priority=False):
                def work():
                    try:
                        with runtime.slot(kind,model,shared=False,priority=priority):
                            admitted[i].set();release[i].wait(8)
                    except Exception as exc:errors.append(exc)
                t=threading.Thread(target=work,daemon=True);threads.append(t);t.start()
            def wait_row(kind,model,value):
                deadline=time.monotonic()+4
                while time.monotonic()<deadline:
                    row=next((r for r in runtime.state() if r['kind']==kind and r['model']==model and r['phase']=='queued'),None)
                    if row and row['priority']==value:return row
                    time.sleep(.02)
                self.fail(f'Queued request {model} never attained priority {value}: {runtime.state()}')
            try:
                start(0,'image',None);self.assertTrue(admitted[0].wait(3))
                start(1,'llm','resident');resident=wait_row('llm','resident',0)
                start(2,'llm','caption',priority.is_set);caption=wait_row('llm','caption',0)
                priority.set();self.assertEqual(wait_row('llm','caption',1)['id'],caption['id'])
                self.assertEqual(wait_row('llm','resident',0)['id'],resident['id'])
                priority.clear();self.assertEqual(wait_row('llm','caption',0)['id'],caption['id'])
                priority.set();wait_row('llm','caption',1)
                release[0].set();self.assertTrue(admitted[2].wait(3));self.assertFalse(admitted[1].is_set())
                release[2].set();self.assertTrue(admitted[1].wait(3))
            finally:
                for e in release:e.set()
                for t in threads:t.join(3)
            self.assertFalse(errors)

if __name__=="__main__":unittest.main()
