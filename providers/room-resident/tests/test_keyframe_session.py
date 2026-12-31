"""Exercise the real supervisor/child protocol with a CPU-only ZImage double."""
from contextlib import contextmanager,ExitStack
import json
import os
import sqlite3
from pathlib import Path
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image
from mflux_jobs import ModelSlotYield,Stopped
from native_video_test import BALANCED_WINDOW_POLICY
from production_video import _render_keyframes
import production_video as production
import remote_video


MODEL = """
import json,os,time
from pathlib import Path
from types import SimpleNamespace
from PIL import Image
def record(**row):
    with open("calls", "a") as log:
        print(json.dumps(dict(row,pid=os.getpid()),default=str),file=log)
class ZImage:
    def __init__(self,**kwargs):
        record(load=kwargs)
    def generate_image(self,**kwargs):
        record(call=kwargs)
        if Path("block").exists():time.sleep(15)
        if Path("fail").exists():raise RuntimeError("fixture")
        with Image.open(kwargs["image_path"]) as im:
            return SimpleNamespace(image=im.copy())
"""


class Session(unittest.TestCase):
    def setUp(self):
        stack=ExitStack();self.addCleanup(stack.close)
        self.root=root=Path(stack.enter_context(tempfile.TemporaryDirectory()))
        (root/"python").symlink_to(sys.executable)
        for module,code in {
            "mlx/core.py":"gpu=0\ndef set_default_device(x):pass\ndef set_cache_limit(x):pass",
            "mflux/models/common/config/model_config.py":"class ModelConfig:\n    def z_image_turbo():return 'turbo'",
            "mflux/models/z_image.py":MODEL,
        }.items():
            path=root/module;path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(code)
            for folder in path.parents:
                if folder==root:break
                (folder/"__init__.py").touch()
        self.events=[];self.queue=[]
        @contextmanager
        def slot(kind,progress):
            self.events.append(kind)
            try:yield
            finally:self.events.append("released")
        runtime=SimpleNamespace(slot=slot,state=lambda:self.queue)
        stack.enter_context(patch.dict(sys.modules,model_runtime=SimpleNamespace(ModelRuntime=lambda:runtime)))
        stack.enter_context(patch.dict(os.environ,PYTHONPATH=str(root)))
        stack.enter_context(patch("photo_transform.executable",return_value=str(root/"cli")))
        stack.enter_context(patch("photo_transform.model_snapshot",return_value=Path("/cached/turbo")))
        stack.enter_context(patch("hf_loras.layers",return_value=[("first",.8),("second",.4)]))
        self.jobs=SimpleNamespace(folder=lambda _:root,change=lambda *a,**kw:None,data=root)
        self.job=dict(id="job",width=32,height=48,prompt="fixture — café",steps=9,seed=12,strength=.45,
                      wanWindowPolicy=BALANCED_WINDOW_POLICY,startFrame=10)
        self.indices=[0,48,95]
        self.inputs={i+10:root/f"{i}.png" for i in self.indices}
        for i in self.indices:Image.new("RGB",(32,48),(i,1,2)).save(self.inputs[i+10])

    def render(self,check=lambda:None):
        return _render_keyframes(self.jobs,self.job,check,None,dict(resolution=[32,48]),self.inputs,self.indices)

    def log(self):
        return [json.loads(line) for line in (self.root/"calls").read_text().splitlines()]

    def test_single_process_and_model_per_job(self):
        rows,first=self.render()
        self.assertEqual([r["sourceFrame"] for r in rows],[10,58,105])
        self.assertEqual(first["sha256"],rows[0]["sha256"])
        self.assertEqual(self.events,["image","released"])
        log=self.log()
        self.assertEqual(len(log),4)
        self.assertEqual(len({r["pid"] for r in log}),1)
        self.assertEqual(log[0]["load"],dict(lora_paths=["first","second"],lora_scales=[.8,.4],
                                            model_path="/cached/turbo",model_config="turbo",quantize=4))
        for i,entry in zip(self.indices,log[1:]):
            args=entry["call"].copy()
            self.assertEqual(Path(args.pop("image_path")).name,f"{i:06d}.initial.png")
            self.assertEqual(args,dict(seed=12,prompt=self.job["prompt"],width=32,height=48,
                                       image_strength=.45,num_inference_steps=9))
            with Image.open(self.root/f"keyframes/{i:06d}.png") as im:self.assertEqual(im.getpixel((0,0)),(i,1,2))
        self.render()
        self.assertEqual(self.events,["image","released"])
        self.assertEqual(self.log(),log)

    def test_yield_then_resume_only_missing_frames(self):
        self.queue.append(dict(kind="llm",phase="queued",priority=True))
        with self.assertRaises(ModelSlotYield):self.render()
        marker=self.root/"keyframes/000000.json"
        saved=marker.read_bytes()
        self.assertEqual(self.events,["image","released"])
        self.queue.clear()
        self.render()
        self.assertEqual(marker.read_bytes(),saved)
        self.assertEqual(self.events,["image","released"]*2)
        self.assertEqual([Path(row["call"]["image_path"]).name for row in self.log() if "call" in row],
                         [f"{i:06d}.initial.png" for i in self.indices])

    def test_sparse_archive_through_local_worker_and_wan_upload(self):
        root=self.root
        preview=root/"original.mp4";preview.write_bytes(b"preview must never be decoded for keyframes")
        adapter=root/"local.safetensors";adapter.write_bytes(b"fixture adapter")
        plan=dict(width=32,height=48,frames=96,fps=24,wanWindowPolicy=BALANCED_WINDOW_POLICY,
                  sourceCaptureId="recording",sourceSha256=production.digest(preview),rayKeyframes=[])
        with zipfile.ZipFile(root/"original.controls.zip","w") as z:
            for i in self.indices:
                source=self.inputs[i+10]
                plan["rayKeyframes"].append(dict(index=i,sha256=production.digest(source)))
                z.write(source,f"appearance/{i:06d}.png")
            z.writestr("manifest.json",json.dumps(plan))
            for i in range(96):
                z.writestr(f"pose/{i:06d}.json",json.dumps(dict(frame=i,width=32,height=48)))
                with z.open(f"depth/{i:06d}.png","w") as fh:Image.new("L",(32,48),i).save(fh,format="PNG")
        job=dict(self.job,sourceCaptureId="recording",sourceWidth=32,sourceHeight=48,startFrame=0,frames=96,fps=24,
                 appearanceKeyframes=True,rayKeyframes=self.indices,describeScene=True,referenceMotion="depth",
                 videoBackend="rented-wan",productionVideo=True,promptText="fixture")
        def change(key,**update):
            job.update(update)
            return job
        self.jobs.change=change
        self.jobs.read=lambda key:job
        remote_video.prepare_reference_motion(self.jobs,job,lambda:None)
        with patch("mflux_jobs.model_snapshot",return_value=Path("/cached/turbo")), \
             patch("hf_loras.layers",return_value=[(str(adapter),.85)]), \
             patch("training_caption.describe_scene",return_value="neutral scene") as caption:
            result=production.prepare(self.jobs,job,lambda:None,adapter)
        self.assertEqual(caption.call_args.args[1],[self.inputs[i+10].read_bytes() for i in self.indices])
        self.assertEqual([r["index"] for r in result["keyframeReceipt"]["keyframes"]],self.indices)
        self.assertEqual(result["keyframeReceipt"]["wanWindowPolicy"],BALANCED_WINDOW_POLICY)
        self.assertEqual(len(self.log()),4)
        self.assertEqual(self.events,["image","released"])
        self.assertEqual(production.prepare(self.jobs,job,lambda:None,adapter),result)
        self.assertEqual(len(self.log()),4)
        remote_video.build_bundle(root,result,adapter,root/"upload.tar",lambda:None)
        with tarfile.open(root/"upload.tar") as archive:
            names=archive.getnames()
            self.assertEqual(sum(name.startswith("source/") for name in names),96)
            self.assertEqual([n for n in names if n.startswith("keyframes/")],["keyframes/000048.png","keyframes/000095.png"])
            self.assertIn("reference.png",names)
            self.assertFalse(any(name.endswith((".safetensors",".mp4",".zip")) for name in names))

    def test_stop_reaps_child_without_publishing(self):
        (self.root/"block").touch()
        def stop():
            if (self.root/"calls").is_file() and "call" in (self.root/"calls").read_text():raise Stopped()
        with self.assertRaises(Stopped):self.render(stop)
        self.assertEqual(self.events,["image","released"])
        self.assertFalse((self.root/"keyframes/000000.json").exists())
        with self.assertRaises(ProcessLookupError):os.kill(self.log()[0]["pid"],0)

    def continuity_job(self,model=MODEL):
        import auto_media_pipeline as auto
        from test_adaptive_keyframes import recording
        from test_appearance_continuity import pose,texture
        db=sqlite3.connect(":memory:");self.addCleanup(db.close)
        auto.init(db)
        auto.set_settings(db,dict(enabled=True,raySamples=8))
        shutter=auto.prepare(db,"a"*32,recording(lambda i:dict(grip=dict(id="brush",contact=20<=i<64))))
        indices=shutter["rayKeyframes"]
        self.assertEqual(indices,[0,20,48,64,95])
        root=self.root
        (root/"mflux/models/z_image.py").write_text(model)
        preview=root/"original.mp4";preview.write_bytes(b"preview")
        adapter=root/"checkpoint-adapter.safetensors";adapter.write_bytes(b"fixture adapter")
        meta=dict(width=400,height=320,frames=96,fps=24,wanWindowPolicy=shutter["wanWindowPolicy"],
                  sourceCaptureId="recording",sourceSha256=production.digest(preview),rayKeyframes=[])
        with zipfile.ZipFile(root/"original.controls.zip","w") as z:
            for i in indices:
                source=root/f"{i}.png"
                texture(i%4).resize((400,320)).save(source)
                meta["rayKeyframes"].append(dict(index=i,sha256=production.digest(source)))
                z.write(source,f"appearance/{i:06d}.png")
            z.writestr("manifest.json",json.dumps(meta))
            for i in range(96):
                joints=pose(span=60 if i==48 else 38)
                z.writestr(f"pose/{i:06d}.json",json.dumps(dict(frame=i,width=400,height=320,joints=joints)))
                with z.open(f"depth/{i:06d}.png","w") as fh:Image.new("L",(400,320),i).save(fh,format="PNG")
                if i in indices:
                    with z.open(f"depth-mm/{i:06d}.png","w") as fh:Image.new("I;16",(400,320),1000).save(fh,format="PNG")
        job=dict(self.job,sourceCaptureId="recording",sourceWidth=400,sourceHeight=320,width=200,height=160,
                 startFrame=0,frames=96,fps=24,appearanceKeyframes=True,rayKeyframes=indices,describeScene=False,
                 referenceMotion="depth",videoBackend="rented-wan",productionVideo=True,promptText="fixture",
                 wanWindowPolicy=meta["wanWindowPolicy"],checkpointTrain="run",checkpointSteps=54,
                 checkpointTarget=54,requestedCheckpointStep=54)
        def change(key,**update):
            job.update(update)
            return job
        self.jobs.change=change
        self.jobs.read=lambda key:job
        remote_video.prepare_reference_motion(self.jobs,job,lambda:None)
        def prepare(scale=.8):
            with patch("mflux_jobs.model_snapshot",return_value=Path("/cached/turbo")), \
                 patch("hf_loras.layers",return_value=[(str(adapter),scale)]):
                return production.prepare(self.jobs,job,lambda:None,adapter)
        return job,prepare

    def test_adaptive_reference_retry_resume_and_upload(self):
        model=MODEL.replace("return SimpleNamespace(image=im.copy())", """
            name=Path(kwargs['image_path']).name
            if name.startswith('000020') and kwargs['seed']==12:
                return SimpleNamespace(image=im.point(lambda p:min(p+100,255)))
            if name.startswith('000048'):
                return SimpleNamespace(image=im.point(lambda p:min(255,max(0,p*2-115))))
            return SimpleNamespace(image=im.copy())""")
        job,prepare=self.continuity_job(model)
        result=prepare()
        receipt=result["keyframeReceipt"]
        self.assertEqual(receipt["identityIndex"],48)
        self.assertEqual(job["referenceReceipt"]["sourceFrame"],48)
        self.assertEqual([row["index"] for row in receipt["keyframes"]],job["rayKeyframes"])
        self.assertEqual([row["index"] for row in receipt["keyframes"] if row["retried"]],[20])
        self.assertFalse(any(row["appearanceWarning"] for row in receipt["keyframes"]))
        self.assertNotEqual(receipt["keyframes"][0]["sourceImageSha256"],receipt["keyframes"][0]["generationInputSha256"])
        calls=self.log()
        self.assertEqual(sum("load" in row for row in calls),1)
        self.assertEqual([int(Path(r["call"]["image_path"]).name[:6]) for r in calls[1:]],[48,0,20,20,64,95])
        self.assertEqual(receipt["keyframes"][1]["seedUsed"],33)
        self.assertEqual(prepare(),result)
        self.assertEqual(calls,self.log())
        remote_video.build_bundle(self.root,result,None,self.root/"upload.tar",lambda:None)
        with tarfile.open(self.root/"upload.tar") as archive:
            self.assertIn("keyframes/000000.png",archive.getnames())
            self.assertNotIn("keyframes/000048.png",archive.getnames())
            self.assertEqual(archive.extractfile("reference.png").read(),(self.root/"keyframes/000048.png").read_bytes())

    def test_continuity_pins_checkpoint_and_weight_across_yield(self):
        job,prepare=self.continuity_job()
        job["checkpointSteps"]=90
        with self.assertRaisesRegex(RuntimeError,"checkpoint"):prepare()
        job["checkpointSteps"]=54
        self.queue.append(dict(kind="llm",phase="queued",priority=True))
        with self.assertRaises(ModelSlotYield):prepare()
        self.queue.clear()
        with self.assertRaisesRegex(RuntimeError,"Appearance plan"):prepare(.7)
        self.assertEqual(len(self.log()),2)
        prepare()
        self.assertEqual(sum("call" in row for row in self.log()),5)

    def test_blank_reference_rejected_before_rental(self):
        job,prepare=self.continuity_job(MODEL.replace("image=im.copy()","image=im.point(lambda p:0)"))
        with self.assertRaisesRegex(RuntimeError,"failed both"):prepare()
        self.assertNotIn("keyframeReceipt",job)
        self.assertEqual(sum("call" in row for row in self.log()),2)
        self.assertFalse((self.root/"keyframes/000048.json").exists())

    def test_caption_priority_releases_slot_at_saved_boundary(self):
        first=self.root/"keyframes/000000.json"
        with patch("auto_media_pipeline.prioritized_caption_batches",side_effect=lambda data:first.exists()):
            self.assertIsNone(self.render())
        self.assertTrue(first.is_file())
        self.assertEqual(self.events,["image","released"])
        self.assertEqual(len(self.log()),2)

    def test_worker_failure_rejects_stale_output(self):
        (self.root/"fail").touch()
        folder=self.root/"keyframes";folder.mkdir()
        Image.new("RGB",(32,48),"red").save(folder/"000000.partial.png")
        with self.assertRaisesRegex(ValueError,"exited"):self.render()
        self.assertFalse((folder/"000000.json").exists())
        self.assertEqual(self.events,["image","released"])


if __name__=="__main__":unittest.main()
