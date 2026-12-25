"""Live-equivalent old image lease, queued caption, owner toggle and frame yield."""
import io,json,pathlib,sys,tempfile,threading,time,unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
import brain,training_caption
from mflux_jobs import run_child,ModelSlotYield
from resident_priority import Priority
from training_media import TrainingLibrary

# Load the exact candidate runtime, never the installed production module.
import importlib.util
spec=importlib.util.spec_from_file_location('candidate_runtime',pathlib.Path(__file__).resolve().parents[2]/'model-runtime/model_runtime.py')
candidate=importlib.util.module_from_spec(spec);spec.loader.exec_module(candidate)

class Models:
    def prepare(self,kind,model,progress=None):return model
    def inference_capacity(self,model):return 1
    def release(self,kind):pass

class DynamicCaptionPriority(unittest.TestCase):
    def test_owner_toggle_promotes_exact_waiting_caption_and_yields_saved_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp);runtime=candidate.ModelRuntime(root/'runtime',models=Models(),alive=lambda pid:'fixture')
            folder=root/'video';folder.mkdir()
            owner=Priority();active=threading.Event();yielded=threading.Event();resident_entered=threading.Event();release_resident=threading.Event()
            caption_entered=threading.Event();release_caption=threading.Event();errors=[];admission=[]
            (root/'data').mkdir()
            lib=TrainingLibrary(root/'data')
            lib.owner_caption_priority=lambda:owner.snapshot()['enabled']
            for key in ('a'*32,'b'*32):
                path=lib.sources/key;path.mkdir();(path/'frames').mkdir()
                Image.new('RGB',(24,24),'blue').save(path/'frames/0.jpg')
                lib._write(path,dict(id=key,status='ready',frames=[dict(index=0,selected=True,caption='',rotation=0)]))
            def wait_row(model,value):
                deadline=time.monotonic()+4
                while time.monotonic()<deadline:
                    row=next((r for r in runtime.state() if r['model']==model and r['phase']=='queued'),None)
                    if row and row['priority']==value:return row
                    time.sleep(.02)
                self.fail(f'{model} did not queue with priority {value}: {runtime.state()}')
            def fake_access(cfg):
                priority=cfg['inference_priority'];self.assertTrue(callable(priority))
                return runtime.slot('llm','caption',shared=True,priority=priority),{}
            class Local:
                def open(self,request,timeout=None):
                    admission.append('caption');caption_entered.set();release_caption.wait(5)
                    return nullcontext(io.StringIO(json.dumps({'choices':[{'message':{'content':'Blue panel'},'finish_reason':'stop'}]})))
            def video():
                try:
                    with runtime.slot('image'):
                        active.set()
                        command=[sys.executable,'-c',"import pathlib,time; p=pathlib.Path('.'); (p/'frame.png').write_bytes(b'preserved');\nwhile not (p/'yield-model-slot').exists(): time.sleep(.05)\nraise SystemExit(75)"]
                        jobs=SimpleNamespace(read=lambda _: {'stopRequested':False})
                        with self.assertRaises(ModelSlotYield):run_child(jobs,{'id':'a'*32},command,folder,yield_for_vision=True)
                    yielded.set()
                except Exception as e:errors.append(e)
            def resident():
                try:
                    with runtime.slot('llm','resident',shared=True):
                        admission.append('resident');resident_entered.set();release_resident.wait(5)
                except Exception as e:errors.append(e)
            service=SimpleNamespace(data=root/'data')
            lib.captioner=lambda image,context,prompt:training_caption.describe(service,image,context,prompt,priority=lib.active_caption_priority)
            fake=SimpleNamespace(ModelRuntime=lambda:runtime)
            a='a'*32;b='b'*32
            t=threading.Thread(target=video,daemon=True);u=threading.Thread(target=resident,daemon=True)
            with patch.dict(sys.modules,{'model_runtime':fake}),patch.object(brain,'model_access',side_effect=fake_access),patch.object(brain,'LOCAL',Local()):
                try:
                    t.start();self.assertTrue(active.wait(3))
                    u.start();resident_row=wait_row('resident',0)
                    lib.describe(a);caption_row=wait_row('caption',0)
                    # Priority for another source is not permission to relabel
                    # the currently waiting caption ticket.
                    lib.describe(b);lib.caption_priority(b,{'enabled':True})
                    self.assertFalse(lib.active_caption_priority());self.assertEqual(wait_row('caption',0)['id'],caption_row['id'])
                    owner.set(True,images=True,captions=True)
                    self.assertEqual(wait_row('caption',1)['id'],caption_row['id'])
                    self.assertEqual(wait_row('resident',0)['id'],resident_row['id'])
                    self.assertTrue(yielded.wait(4));self.assertTrue(caption_entered.wait(4))
                    self.assertFalse(resident_entered.is_set())
                    self.assertEqual((folder/'frame.png').read_bytes(),b'preserved');self.assertFalse((folder/'yield-model-slot').exists())
                    owner.set(False);lib.caption_priority(b,{'enabled':False})
                    release_caption.set();self.assertTrue(resident_entered.wait(4));release_resident.set()
                    deadline=time.monotonic()+5
                    while time.monotonic()<deadline and lib.caption_worker is not None:time.sleep(.02)
                    self.assertEqual(lib._read(lib.sources/a)['captionJob']['completed'],1)
                    self.assertEqual(lib._read(lib.sources/b)['captionJob']['completed'],1)
                finally:
                    release_caption.set();release_resident.set();owner.set(True,images=True,captions=True)
                    t.join(5);u.join(5)
                    if lib.caption_worker:lib.caption_worker.join(5)
            self.assertFalse(errors)

    def test_brain_passes_callable_priority_through_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            home=pathlib.Path(tmp);runtime_dir=home/'biome-model-runtime';runtime_dir.mkdir();(runtime_dir/'model_runtime.py').touch()
            desired=lambda:True
            received=[]
            class Runtime:
                def slot(self,*args,**kw):
                    received.append(kw);return nullcontext('fixture')
            with patch.object(brain,'SHARE',home),patch.dict(sys.modules,{'model_runtime':SimpleNamespace(ModelRuntime=Runtime)}):
                slot,_=brain.model_access(dict(model='fixture',slot=True,inference_priority=desired))
                with slot:pass
            self.assertIs(received[0]['priority'],desired)
