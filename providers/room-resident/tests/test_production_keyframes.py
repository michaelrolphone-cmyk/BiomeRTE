import contextlib,hashlib,io,json,sqlite3,subprocess,sys,tempfile,threading,types,unittest,zipfile,tarfile
from pathlib import Path
from unittest.mock import patch
from PIL import Image
import auto_media_pipeline as auto
import camera_roll as roll
import native_video_test as native
import production_video as production
import remote_video as remote
import vast_compute as vast
from mflux_jobs import atomic_json
from photo_transform import PhotoJobs

class Keyframes(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.data=Path(self.tmp.name)
    def test_boundary_indices_and_padding(self):
        for count,expected in [(1,[0]),(2,[0,1]),(24,[0,23]),(80,[0,79]),(81,[0,80]),(82,[0,80,81]),(160,[0,80,159]),(161,[0,80,160]),(162,[0,80,160,161]),(242,[0,80,160,240,241])]:
            self.assertEqual(native.keyframe_indices(count),expected)
            actual=[]
            for start,end,skip,padded in native.clip_windows(count):
                actual.extend(range(start+skip,end))
                offsets=native.keyframe_window_offsets(start,end,padded)
                self.assertEqual(offsets[0],start)
                self.assertEqual(offsets[end-start-1],end-1)
                self.assertEqual(offsets[padded-1],end-1)
                self.assertTrue(all(i==0 or end-start-1<=i<padded for i in offsets))
            self.assertEqual(actual,list(range(count)))

    def make_job(self,count=162):
        jobs=PhotoJobs(self.data);uid="b"*32;key="a"*32
        db=sqlite3.connect(self.data/"room.sqlite");db.row_factory=sqlite3.Row;self.addCleanup(db.close)
        db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)");roll.init(db)
        db.execute("INSERT INTO photos VALUES(?,?,?)",(uid,b"poster","renderer"))
        roll.enqueue(db,uid,1,dict(kind="video",lens="front",frames=count,fps=24,width=64,height=96,samples=8,state=dict(clock=23.4),controlData="union-v1"))
        # This fixture represents a legacy, already rendered full-Cycles movie.
        auto.set_settings(db,dict(enabled=True,raySamples=8,useControls=False))
        auto.apply_pending(db)
        db.execute("UPDATE renders SET status='ready'");db.commit()
        gallery=roll.gallery(self.data);gallery.mkdir(exist_ok=True)
        import studio
        subprocess.run([studio.command("ffmpeg"),"-nostdin","-v","error","-f","lavfi","-i","color=c=blue:s=64x96:r=24","-frames:v",str(count),"-pix_fmt","yuv420p",str(gallery/(uid+".mp4"))],check=True,capture_output=True)
        with zipfile.ZipFile(roll.control_path(self.data,roll.items(db,uid)),"w") as z:
            z.writestr("manifest.json",json.dumps(dict(frames=count,width=64,height=96,fps=24)))
            for i in range(count):
                z.writestr(f"pose/{i:06d}.json",json.dumps(dict(frame=i,width=64,height=96)))
                b=io.BytesIO();Image.new("L",(64,96),i%200).save(b,format="PNG");z.writestr(f"depth/{i:06d}.png",b.getvalue())
        world=types.SimpleNamespace(db=db,lock=threading.RLock())
        with patch.object(PhotoJobs,"ensure_worker"),patch("photo_transform.executable"),patch("photo_transform.model_snapshot"):
            self.assertTrue(auto.queue_ready(world,self.data))
        key=roll.items(db,uid)["autoPipelineJob"];job=jobs.read(key)
        self.assertTrue(job["appearanceKeyframes"]);self.assertTrue(job["productionVideo"]);self.assertEqual(job["frames"],count)
        return jobs,job

    def test_resume_exact_keyframes_and_bundle_before_rent(self):
        jobs,job=self.make_job();path=jobs.folder(job["id"]);calls=[];leases=[];pause=[True]
        class Runtime:
            @contextlib.contextmanager
            def slot(self,kind,progress):yield
        class Lease:
            guardian=None
            stop=threading.Event()
            def __init__(self,*args):pass
            def read(self):return None
            def create(self,job,profile):
                leases.append(job)
                self_outer.assertEqual(job["keyframesPrepared"],4)
                self_outer.assertEqual(len(native.verified_keyframes(path,job)),4)
                raise vast.CloudUnavailable("fixture budget")
        self_outer=self
        def caption(jobs,job,**kwargs):
            self.assertEqual(len(kwargs["scene_images"]),3)
            if job.get("sceneDescription"):return job
            return jobs.change(job["id"],sceneDescription="neutral scene",prompt="identity token, neutral scene")
        def child(jobs,job,args,folder,*,resource_profile=None):
            calls.append(args)
            dest=Path(args[args.index("--output")+1]);i=int(dest.name.split(".")[0])
            Image.new("RGB",(job["width"],job["height"]),(i%200,30,60)).save(dest)
        adapter=path/"fixture.safetensors";adapter.write_bytes(b"neutral adapter")
        with patch.dict(sys.modules,{"model_runtime":types.SimpleNamespace(ModelRuntime=Runtime)}),patch("production_video.caption_priority",side_effect=lambda *a:pause[0] and len(calls)>0),patch("photo_transform.prepare_scene_description",side_effect=caption),patch("photo_transform.run_child",side_effect=child),patch("photo_transform.executable",return_value="mflux-generate-z-image-turbo"),patch("photo_transform.model_snapshot",return_value=Path("/model/verified")),patch("mflux_jobs.model_snapshot",return_value=Path("/model/verified")),patch("remote_video.adapter_path",return_value=adapter),patch("hf_loras.layers",return_value=[(str(adapter),.65)]),patch("remote_video.vast.Lease",Lease),patch("remote_video.vast.Settings",return_value=types.SimpleNamespace(root=self.data,read=lambda:{"target":"rented"})):
            self.assertFalse(remote.execute(jobs,job))
            self.assertEqual(len(calls),1);self.assertFalse(leases)
            self.assertFalse(jobs.read(job["id"]).get("keyframeReceipt"))
            first=(path/"keyframes/000000.json").read_bytes()
            pause[0]=False
            with self.assertRaisesRegex(vast.CloudUnavailable,"fixture budget"):remote.execute(jobs,jobs.read(job["id"]))
        self.assertEqual(len(calls),4);self.assertEqual(len(leases),1)
        self.assertEqual((path/"keyframes/000000.json").read_bytes(),first)
        result=jobs.read(job["id"]);receipt=result["keyframeReceipt"]
        self.assertEqual([r["index"] for r in receipt["keyframes"]],[0,80,160,161])
        self.assertEqual(receipt["configuration"]["adapterLayers"],[dict(sha256=production.digest(adapter),scale=.65)])
        self.assertEqual(receipt["configuration"]["prompt"],"identity token, neutral scene")
        self.assertEqual([Path(a[a.index("--image")+1]).name for a in calls],["000000.initial.png","000080.initial.png","000160.initial.png","000161.initial.png"])
        for call in calls:self.assertEqual(call[call.index("--lora")+1:],[str(adapter),"0.65"])
        archive=path/"fixture.tar";remote.build_bundle(path,result,adapter,archive,lambda:None)
        root=self.data/"transferred";root.mkdir()
        with tarfile.open(archive) as tar:
            names=tar.getnames()
            self.assertEqual(sorted(n for n in names if n.startswith("keyframes/")),["keyframes/000080.png","keyframes/000160.png","keyframes/000161.png"])
            self.assertNotIn("original.mp4",names);self.assertNotIn("primary.safetensors",names)
            for member in tar.getmembers():
                f=root/member.name;f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes(tar.extractfile(member).read())
        manifest=json.loads((root/"manifest.json").read_text())
        self.assertEqual(native.verified_motion(root,manifest)["digest"],result["motionReceipt"]["digest"])
        self.assertEqual(len(native.verified_keyframes(root,manifest)),4)
        (root/"keyframes/000080.png").write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError,"differs"):native.verified_keyframes(root,manifest)

    def test_native_calls_and_receipts_anchor_shared_boundary_and_padded_endpoint(self):
        root=self.data/"native";root.mkdir();src=root/"source";src.mkdir();kf=root/"keyframes";kf.mkdir()
        count=160;uid="fixture"
        config=dict(sourceCaptureId=uid,resolution=[64,96],prompt="neutral identity",seed=42)
        rows=[];first=None
        for i in native.keyframe_indices(count):
            file=root/"reference.png" if i==0 else kf/f"{i:06d}.png"
            Image.new("RGB",(64,96),(10,i,30)).save(file)
            row=dict(index=i,sourceFrame=i,sourceImageSha256=str(i)*32 or "fixture",sha256=production.digest(file))
            rows.append(row)
            if i==0:first=dict(config,**row)
        receipt=dict(sourceCaptureId=uid,startFrame=0,frameCount=count,fps=24,configuration=config,keyframes=rows)
        receipt["digest"]=native.motion_digest(receipt)
        motion=dict(kind="depth",sourceCaptureId=uid,startFrame=0,frames=[],resolution=[64,96],fps=24)
        for i in range(count):
            f=src/f"{i:06d}.png";Image.new("RGB",(64,96),(i,)*3).save(f)
            motion["frames"].append(dict(index=i,sourceFrame=i,sha256=production.digest(f)))
        motion["digest"]=native.motion_digest(motion)
        job=dict(frames=count,width=64,height=96,fps=24,seed=42,promptText="neutral",productionVideo=True,appearanceKeyframes=True,sourceCaptureId=uid,startFrame=0,referenceMotion="depth",motionReceipt=motion,referenceReceipt=first,keyframeReceipt=receipt)
        atomic_json(root/"manifest.json",job)
        calls=[]
        class Vae:
            @classmethod
            def from_pretrained(cls,*a,**k):return cls()
        class Pipe:
            scheduler=types.SimpleNamespace(config={})
            @classmethod
            def from_pretrained(cls,*a,**k):return cls()
            def enable_model_cpu_offload(self):pass
            def __call__(self,**kwargs):
                calls.append(kwargs)
                return types.SimpleNamespace(frames=[[Image.new("RGB",(64,96),(200,len(calls),i)) for i in range(kwargs["num_frames"])]])
        class Scheduler:
            @classmethod
            def from_config(cls,*a,**k):return cls()
        class Generator:
            def __init__(self,**kw):pass
            def manual_seed(self,seed):return self
        torch=types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda:True),float32="fp32",bfloat16="bf16",Generator=Generator)
        diff=types.SimpleNamespace(AutoencoderKLWan=Vae,WanVideoToVideoPipeline=Pipe,WanVACEPipeline=Pipe)
        scheduler=types.SimpleNamespace(UniPCMultistepScheduler=Scheduler)
        with patch.dict(sys.modules,{"torch":torch,"diffusers":diff,"diffusers.schedulers.scheduling_unipc_multistep":scheduler}),patch.object(native,"native_shape",return_value=(64,96)):
            native.main(root)
            self.assertTrue(native.verified_keyframe_proof(root,job,json.loads((root/"reference-inference-receipt.json").read_text())))
            tampered=json.loads((root/"reference-inference-receipt.json").read_text())
            tampered["windows"][1]["keyframeAnchors"][0]["pixelsSha256"]="tampered"
            with self.assertRaisesRegex(ValueError,"endpoint"):native.verified_keyframe_proof(root,job,tampered)
        self.assertEqual(len(calls),2)
        self.assertEqual(calls[0]["video"][-1].tobytes(),calls[1]["video"][0].tobytes())
        self.assertEqual(calls[0]["video"][-1].getpixel((0,0)),(10,80,30))
        self.assertEqual(calls[1]["reference_images"][0].getpixel((0,0)),(10,0,30))
        self.assertEqual(calls[1]["video"][79].getpixel((0,0)),(10,159,30))
        self.assertEqual(calls[1]["video"][80].getpixel((0,0)),(10,159,30))
        self.assertEqual(calls[1]["video"][1].getpixel((0,0)),(81,81,81))
        self.assertEqual(calls[0]["mask"][0].getextrema(),(0,0));self.assertEqual(calls[0]["mask"][80].getextrema(),(0,0))
        self.assertEqual(calls[1]["mask"][0].getextrema(),(0,0));self.assertEqual(calls[1]["mask"][79].getextrema(),(0,0));self.assertEqual(calls[1]["mask"][80].getextrema(),(0,0))
        files=sorted((root/"generated").glob("*.png"));self.assertEqual(len(files),count)
        self.assertEqual([int(f.stem) for f in files],list(range(count)))
        self.assertEqual(Image.open(root/"generated/000080.png").getpixel((0,0)),(200,1,80))
        self.assertEqual(Image.open(root/"generated/000081.png").getpixel((0,0)),(200,2,1))
        self.assertEqual(Image.open(root/"generated/000159.png").getpixel((0,0)),(200,2,79))

if __name__=="__main__":unittest.main()
