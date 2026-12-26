import contextlib,hashlib,io,json,sqlite3,subprocess,sys,tempfile,threading,types,unittest,zipfile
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
from photo_transform import PhotoJobs,worker

class ProductionVideo(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.data=Path(self.tmp.name)
        self.jobs=PhotoJobs(self.data);self.key="a"*32;self.uid="b"*32
        self.db=sqlite3.connect(self.data/"room.sqlite");self.db.row_factory=sqlite3.Row;self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)");roll.init(self.db)
        self.db.execute("INSERT INTO photos VALUES(?,?,?)",(self.uid,b"poster","renderer"))
        roll.enqueue(self.db,self.uid,1,dict(kind="video",lens="front",frames=24,fps=24,width=64,height=96,samples=8,state=dict(clock=23.4),controlData="union-v1"))
        self.db.execute("UPDATE renders SET status='ready'");self.db.commit()
        gallery=roll.gallery(self.data);gallery.mkdir(exist_ok=True)
        import studio
        subprocess.run([studio.command("ffmpeg"),"-nostdin","-v","error","-f","lavfi","-i","color=c=blue:s=64x96:r=24","-frames:v","24","-pix_fmt","yuv420p",str(gallery/(self.uid+".mp4"))],check=True,capture_output=True)
        with zipfile.ZipFile(roll.control_path(self.data,roll.items(self.db,self.uid)),"w") as z:
            z.writestr("manifest.json",json.dumps(dict(frames=24,width=64,height=96,fps=24)))
            for i in range(24):
                z.writestr(f"pose/{i:06d}.json",json.dumps(dict(frame=i,width=64,height=96)))
                b=io.BytesIO();Image.new("L",(64,96),30+i).save(b,format="PNG")
                z.writestr(f"depth/{i:06d}.png",b.getvalue())
    def queue(self):
        with patch.object(self.jobs,"ensure_worker"):
            return self.jobs.queue_video(self.db,self.uid,dict(requestId=self.key,variant="rendered",autoPipeline=True,videoBackend="rented-wan",productionVideo=True,referenceMotion="depth"))

    def test_capture_recipe_version_only_new_video(self):
        auto.set_settings(self.db,dict(enabled=True,raySamples=8,useControls=False))
        r=dict(kind="video",samples=12)
        self.assertEqual(auto.prepare(self.db,self.uid,r)["autoVideoPipeline"],"wan-depth-v1")
        self.assertNotIn("autoVideoPipeline",auto.prepare(self.db,self.uid,r,new_capture=False))
        self.assertNotIn("autoVideoPipeline",auto.prepare(self.db,self.uid,dict(kind="photo",samples=32)))
        self.assertEqual(auto.prepare(self.db,self.uid,r)["samples"],8)

    def test_automatic_admission_uses_full_depth_and_does_not_duplicate(self):
        # Existing ready source, deliberately pre-production metadata.
        row=self.db.execute("SELECT recipe FROM renders WHERE id=?",(self.uid,)).fetchone()
        plan=json.loads(row[0]);plan.update(autoPipelineJob=self.key,autoPipelineControls=False)
        self.db.execute("UPDATE renders SET recipe=? WHERE id=?",(json.dumps(plan),self.uid));self.db.commit()
        world=types.SimpleNamespace(db=self.db,lock=threading.RLock())
        with patch.object(PhotoJobs,"ensure_worker"):
            self.assertTrue(auto.queue_ready(world,self.data))
            self.assertFalse(auto.queue_ready(world,self.data))
        job=self.jobs.read(self.key)
        self.assertTrue(job["productionVideo"]);self.assertEqual(job["videoBackend"],"rented-wan")
        self.assertEqual(job["referenceMotion"],"depth");self.assertEqual(job["frames"],24)
        self.assertFalse(job["sampleOneSecond"])
        self.assertEqual(len(self.jobs._records()),1)

    def test_real_decode_seed_and_bundle_before_budget_failure_then_fallback(self):
        job=self.queue();self.assertEqual(job["frames"],24)
        path=self.jobs.folder(job["id"]);source=(path/"original.mp4").read_bytes()
        calls=[];rent=[]
        class Runtime:
            @contextlib.contextmanager
            def slot(self,kind,progress):self.kind=kind;yield
        class Lease:
            guardian=None
            stop=threading.Event()
            def __init__(self,*args):pass
            def read(self):return None
            def create(self,job,profile):
                rent.append(job)
                self_outer.assertTrue((path/"appearance-seed-receipt.json").exists())
                self_outer.assertTrue((path/"motion-source/prepared.json").exists())
                self_outer.assertEqual(len(list((path/"appearance-inputs").glob("[0-9]*.png"))),3)
                self_outer.assertFalse((path/"generated").exists())
                raise vast.CloudUnavailable("fixture budget")
        self_outer=self
        def caption(jobs,job,**kwargs):
            self.assertEqual(len(kwargs["scene_images"]),3)
            return jobs.change(job["id"],sceneDescription="neutral scene",prompt="identity token, neutral scene")
        def child(jobs,job,args,folder):
            calls.append(args)
            dest=Path(args[args.index("--output")+1])
            Image.new("RGB",(job["width"],job["height"]),"green").save(dest)
        # Frozen adapter order/strength and actual input seed CLI arguments.
        a=path/"fixture.safetensors";a.write_bytes(b"neutral adapter")
        with patch.dict(sys.modules,{"model_runtime":types.SimpleNamespace(ModelRuntime=Runtime)}),patch("production_video.caption_priority",return_value=False),patch("photo_transform.prepare_scene_description",side_effect=caption),patch("photo_transform.run_child",side_effect=child),patch("photo_transform.executable",return_value="mflux-generate-z-image-turbo"),patch("photo_transform.model_snapshot",return_value=Path("/model/verified")),patch("mflux_jobs.model_snapshot",return_value=Path("/model/verified")),patch("remote_video.adapter_path",return_value=a),patch("hf_loras.layers",return_value=[(str(a),.65)]),patch("remote_video.vast.Lease",Lease),patch("remote_video.vast.Settings",return_value=types.SimpleNamespace(root=self.data,read=lambda:{"target":"rented"})),patch.object(PhotoJobs,"ensure_worker"):
            worker(self.data,"remote")
        result=self.jobs.read(self.key)
        self.assertEqual(len(rent),1);self.assertEqual(len(calls),1)
        self.assertEqual(result["executionBackend"],"local");self.assertEqual(result["actualVideoBackend"],"local")
        self.assertIn("fixture budget",result["remoteFailure"])
        self.assertEqual((path/"original.mp4").read_bytes(),source)
        self.assertEqual(result["referenceReceipt"]["adapterLayers"],[dict(sha256=production.digest(a),scale=.65)])
        self.assertEqual(result["referenceReceipt"]["prompt"],"identity token, neutral scene")
        self.assertEqual(calls[0][calls[0].index("--lora")+1:], [str(a),"0.65"])
        self.assertEqual(calls[0][calls[0].index("--prompt")+1],"identity token, neutral scene")
        self.assertFalse((path/"generated").exists())
        with patch("photo_transform.render_rgb_image",side_effect=AssertionError("seed already durable")):
            self.assertEqual(production.prepare(self.jobs,result,lambda:None,a)["referenceReceipt"],result["referenceReceipt"])
        class Released(Lease):
            def read(self):return {"state":"released","id":123}
            def create(self,*a,**k):raise AssertionError("must not silently rent again")
        with patch("remote_video.vast.Lease",Released),patch("remote_video.vast.Settings",return_value=types.SimpleNamespace(root=self.data,read=lambda:{"target":"rented"})),patch("remote_video.adapter_path",return_value=a):
            with self.assertRaisesRegex(vast.CloudUnavailable,"without another rental"):remote.execute(self.jobs,result)
        # Existing seed can become the first Mac frame only if its exact RGB,
        # prompt, model and ordered adapter settings still match.
        import video_transform
        video_transform.prepare(self.jobs,result)
        with patch("mflux_jobs.model_snapshot",return_value=Path("/model/verified")),patch("hf_loras.layers",return_value=[(str(a),.65)]):
            self.assertTrue(production.reuse_seed_for_fallback(self.jobs,result,a))
        self.assertEqual(production.digest(path/"generated/000000.png"),result["referenceReceipt"]["sha256"])

    def test_caption_priority_prevents_lease(self):
        job=self.queue()
        with patch("production_video.caption_priority",return_value=True),patch("remote_video.vast.Settings",return_value=types.SimpleNamespace(root=self.data,read=lambda:{"target":"rented"})),patch("vast_compute.Lease.create",side_effect=AssertionError("lease must wait")):
            self.assertFalse(remote.execute(self.jobs,job))
        self.assertFalse((self.jobs.folder(self.key)/"reference.png").exists())

    def test_two_windows_keep_first_reference_and_use_generated_overlap(self):
        root=self.data/"native";root.mkdir();src=root/"source";src.mkdir()
        ref=root/"reference.png";Image.new("RGB",(64,96),"green").save(ref)
        motion=dict(kind="depth",sourceCaptureId=self.uid,startFrame=0,frames=[],resolution=[64,96],fps=24)
        for i in range(82):
            f=src/f"{i:06d}.png";Image.new("RGB",(64,96),(i,)*3).save(f)
            motion["frames"].append(dict(index=i,sourceFrame=i,sha256=production.digest(f)))
        motion["digest"]=native.motion_digest(motion)
        atomic_json(root/"manifest.json",dict(frames=82,width=64,height=96,fps=24,seed=42,promptText="neutral",productionVideo=True,sourceCaptureId=self.uid,startFrame=0,referenceMotion="depth",motionReceipt=motion,referenceReceipt=dict(sha256=production.digest(ref),resolution=[64,96],sourceFrame=0)))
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
                result=[Image.new("RGB",(64,96),(200,len(calls),i)) for i in range(kwargs["num_frames"])]
                return types.SimpleNamespace(frames=[result])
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
        self.assertEqual(len(calls),2)
        self.assertEqual(calls[0]["video"][0].getpixel((0,0)),(0,128,0))
        self.assertEqual(calls[1]["video"][0].getpixel((0,0)),(200,1,80))
        self.assertEqual(calls[1]["reference_images"][0].getpixel((0,0)),(0,128,0))
        for call in calls:
            self.assertEqual(call["mask"][0].getextrema(),(0,0));self.assertTrue(all(m.getextrema()==(255,255) for m in call["mask"][1:]))
        proof=json.loads((root/"reference-inference-receipt.json").read_text())
        self.assertEqual(proof["windows"][1]["anchorPixelsSha256"],proof["windows"][0]["lastPixelsSha256"])
        self.assertEqual(len(list((root/"generated").glob("*.png"))),82)
        self.assertEqual(Image.open(root/"generated/000080.png").getpixel((0,0)),(200,1,80))

if __name__=="__main__":unittest.main()
