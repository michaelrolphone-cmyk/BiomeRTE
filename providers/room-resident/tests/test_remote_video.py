import json,os,sqlite3,tarfile,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
import camera_roll as roll
import remote_video as rv
import native_video_test as native
import vast_compute as vast
from mflux_jobs import Jobs,atomic_json,local_image_work_pending
from photo_transform import PhotoJobs,worker,worker_mode
from test_vast_compute import FakeClient

class RentedVideo(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.data=Path(self.temp.name)
        self.jobs=PhotoJobs(self.data);self.key="a"*32;self.source="b"*32
        self.db=sqlite3.connect(self.data/"room.sqlite");self.db.row_factory=sqlite3.Row;self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)");roll.init(self.db)
        self.db.execute("INSERT INTO photos VALUES(?,?,?)",(self.source,b"poster","renderer"))
        roll.enqueue(self.db,self.source,1,dict(kind="video",lens="front",frames=24,fps=24,width=64,height=96,samples=8,state=dict(clock=23.4)))
        self.db.execute("UPDATE renders SET status='ready'");self.db.commit()
        roll.gallery(self.data).mkdir(exist_ok=True);(roll.gallery(self.data)/(self.source+".mp4")).write_bytes(b"fixture source")
    def queue(self,backend):
        with patch.object(self.jobs,"ensure_worker"):
            return self.jobs.queue_video(self.db,self.source,dict(requestId=self.key,variant="rendered",videoBackend=backend))
    def test_queue_persists_backend_and_remote_does_not_reserve_mac_image_slot(self):
        job=self.queue("rented-cuda")
        self.assertEqual(worker_mode(job),"remote");self.assertFalse(local_image_work_pending(self.data))
        self.assertEqual(self.queue("rented-cuda")["id"],job["id"])
        with self.assertRaisesRegex(ValueError,"receipt conflict"):self.queue("rented-wan")
        with patch("photo_transform.prepare_scene_description",side_effect=lambda j,k,**kwargs:k),patch("remote_video.execute",side_effect=vast.CloudUnavailable("fixture budget")),patch.object(PhotoJobs,"ensure_worker"):
            worker(self.data,"remote")
        local=self.jobs.read(self.key)
        self.assertEqual(worker_mode(local),"normal");self.assertFalse(local_image_work_pending(self.data))
        self.jobs.change(self.key,sceneDescription="fixture prepared",imageAdmission="ready")
        self.assertTrue(local_image_work_pending(self.data))
        self.assertEqual(local["videoBackend"],"rented-cuda");self.assertEqual(local["actualVideoBackend"],"local")
        self.assertIn("fixture budget",local["remoteFailure"]);self.assertEqual(local["status"],"queued")
        self.assertEqual((self.jobs.folder(self.key)/"original.mp4").read_bytes(),b"fixture source")
    def test_completed_remote_frames_finalize_same_job_without_rental_or_model(self):
        import subprocess,studio,video_transform
        job=self.queue("rented-wan")
        job=self.jobs.change(self.key,status="failed",stage="Finalization failed",error="Missing ffmpeg",actualVideoBackend="rented-wan",remoteFramesCompleted=96,frames=96,totalSteps=96,width=64,height=96,fps=24,remoteLeaseReleased=True)
        path=self.jobs.folder(self.key);native=path/"native-remote-frames";native.mkdir()
        generated=path/"generated";generated.mkdir(exist_ok=True)
        for i in range(96):
            f=native/f"{i:06d}.png";Image.new("RGB",(64,96),(i*2%255,80,110)).save(f);os.link(f,generated/f.name)
        original=(path/"original.mp4").read_bytes()
        atomic_json(path/"vast-lease.json",dict(id=123,state="released",label="room-video-fixture",purpose="video"))
        with patch.object(PhotoJobs,"ensure_worker"),patch("remote_video.execute",side_effect=AssertionError("no remote compute")),patch("photo_transform.prepare_checkpoint",side_effect=AssertionError("no model work")),patch.dict(os.environ,{"PATH":"/usr/bin:/bin:/usr/sbin:/sbin"}):
            queued=self.jobs.resume_rented_video(self.key,self.source)
            self.assertTrue(queued["finalizeSavedRemote"])
            worker(self.data,"remote")
            receipt=self.jobs.read(self.key)
            self.assertEqual(receipt["status"],"complete")
            self.assertTrue(receipt["finalizedFromSavedRemote"])
            master=roll.gallery(self.data)/(self.key+".mp4")
            info=json.loads(subprocess.check_output([studio.command("ffprobe"),"-v","error","-count_frames","-select_streams","v:0","-show_entries","stream=width,height,nb_read_frames,duration","-of","json",str(master)]))["streams"][0]
            self.assertEqual((info["width"],info["height"],int(info["nb_read_frames"]),float(info["duration"])),(64,96,96,4.0))
            video_transform.publish(self.jobs,receipt)
        self.assertEqual((path/"original.mp4").read_bytes(),original)
        self.assertEqual(len(list(native.glob("*.png"))),96)
        self.assertEqual(json.loads((path/"vast-lease.json").read_text())["id"],123)
        self.assertFalse((path/"remote-attempts").exists())
        row=self.db.execute("SELECT status,completed,recipe FROM renders WHERE id=?",(self.key,)).fetchone()
        self.assertEqual((row["status"],row["completed"]),("ready",96))
        self.assertEqual(json.loads(row["recipe"])["actualVideoBackend"],"rented-wan")
    def test_complete_remote_output_with_missing_frame_does_not_rerent(self):
        job=self.queue("rented-wan")
        self.jobs.change(self.key,status="failed",actualVideoBackend="rented-wan",remoteFramesCompleted=job["frames"],remoteLeaseReleased=True)
        path=self.jobs.folder(self.key)
        atomic_json(path/"vast-lease.json",dict(id=123,state="released",label="room-video-fixture"))
        with patch.object(PhotoJobs,"ensure_worker") as launch:
            with self.assertRaisesRegex(ValueError,"Incomplete saved native output"):
                self.jobs.resume_rented_video(self.key,self.source)
        launch.assert_not_called()
        self.assertEqual(self.jobs.read(self.key)["status"],"failed")
    def test_legacy_video_concurrency_toggle_does_not_change_transform_identity(self):
        params=dict(requestId=self.key,variant="rendered",videoBackend="rented-cuda")
        with patch.object(self.jobs,"ensure_worker"):
            a=self.jobs.queue_video(self.db,self.source,dict(params,concurrentRental=False))
            b=self.jobs.queue_video(self.db,self.source,dict(params,concurrentRental=True))
        self.assertEqual(a["id"],b["id"])
        self.assertNotIn("concurrentRental",self.jobs.read(self.key))
    def test_actual_clip_windows_cover_entire_video_and_native_padding(self):
        for count in (1,2,24,81,82,144,242):
            indices=[]
            for start,end,skip,padded in native.clip_windows(count):
                self.assertEqual((padded-1)%4,0);self.assertGreaterEqual(padded,end-start)
                indices.extend(range(start+skip,end))
            self.assertEqual(indices,list(range(count)))
    def test_bundle_exact_frozen_sources_and_adapter_only_when_cuda(self):
        job=self.queue("rented-cuda");path=self.jobs.folder(self.key);src=path/"source";src.mkdir()
        primary=path/"fixture.safetensors";primary.write_bytes(b"test tensor")
        for i in range(job["frames"]):Image.new("RGB",(64,96),"blue").save(src/f"{i:06d}.png")
        (path/"private.txt").write_text("not transmitted")
        archive=path/"test.tar"
        for engine in ("rented-cuda","rented-wan"):
            rv.build_bundle(path,dict(job,videoBackend=engine),primary,archive,lambda:None)
            with tarfile.open(archive) as tar:
                names=tar.getnames();self.assertNotIn("private.txt",names)
                self.assertEqual(("primary.safetensors" in names),engine=="rented-cuda")
                self.assertEqual(len([n for n in names if n.startswith("source/")]),24)
                self.assertEqual(json.load(tar.extractfile("manifest.json"))["videoBackend"],engine)
    def test_real_batched_frame_receipt_and_native_fallback_preserves_work(self):
        job=dict(frames=3,width=64,height=96,videoBackend="rented-wan")
        path=self.data/"remote";out=path/"generated";out.mkdir(parents=True)
        for i in range(3):Image.new("RGB",(64,96),(i*50,10,10)).save(out/f"{i:06d}.png")
        local=self.data/"local";local.mkdir();durable=local/"native-remote-frames"
        lease=type("Lease",(),{"stop":threading.Event()})()
        rv.receive_batch(["/bin/bash","-c"],str(path),durable,0,3,job,lease,lambda:None)
        self.assertEqual(rv.valid_frames(durable,job),3)
        generated=local/"generated";generated.mkdir();os.link(durable/"000000.png",generated/"000000.png")
        rv.detach_native_output(local,job);self.assertFalse((generated/"000000.png").exists())
        self.assertEqual(rv.valid_frames(durable,job),3)
    def test_shared_lease_blocks_second_rental_and_budget_floor(self):
        settings=vast.Settings(self.data);settings.update(target="rented")
        train=Jobs(self.data).jobs/("d"*32);train.mkdir()
        atomic_json(train/"vast-lease.json",dict(state="active",label="training"))
        path=self.jobs.jobs/self.key;path.mkdir();fake=FakeClient()
        lease=vast.Lease(settings,path,fake);profile=dict(networkGB=8,diskGB=45,purpose="video")
        with self.assertRaises(vast.RentalBusy):lease.create({"id":self.key},profile)
        self.assertEqual(fake.calls,[])
        atomic_json(train/"vast-lease.json",dict(state="released",label="training"))
        fake.c=1
        with self.assertRaises(vast.CloudUnavailable):lease.create({"id":self.key},profile)
        self.assertEqual(fake.calls,[])
        fake.c=10
        # A replenished account must not silently clear the shared floor stop.
        with self.assertRaisesRegex(vast.CloudUnavailable,"latched"):lease.create({"id":self.key},profile)
        with patch("vast_compute.Client",return_value=fake):self.assertEqual(settings.select("rented")["target"],"rented")
        with patch.object(lease,"start_guard"):row=lease.create({"id":self.key},profile)
        self.assertEqual(row["state"],"active");self.assertTrue(row["label"].startswith("room-video-"))
        self.assertEqual(len(fake.calls),1)
        self.assertTrue(lease.finish());self.assertEqual(lease.read()["state"],"released")

    def test_ray_queue_exact_quality_and_scene_prompt(self):
        params=dict(requestId=self.key,variant="raw",videoBackend="rented-cuda",rayTraceFirst=True,rayQuality="photo",raySamples=32,rayScale=2)
        with patch.object(self.jobs,"ensure_worker"):
            job=self.jobs.queue_video(self.db,self.source,params)
            self.assertEqual(self.jobs.queue_video(self.db,self.source,params)["id"],self.key)
            with self.assertRaisesRegex(ValueError,"receipt conflict"):self.jobs.queue_video(self.db,self.source,dict(params,raySamples=48))
        self.assertEqual((job["rayWidth"],job["rayHeight"],job["raySamples"]),(128,192,32))
        self.assertTrue(job["describeScene"]);self.assertIsInstance(job["scenePrompt"],str)
        self.assertEqual(job["videoBackend"],"rented-cuda")
    def test_ray_default_uses_native_capture_resolution_and_photo_quality(self):
        params=dict(requestId=self.key,variant="raw",videoBackend="rented-wan",rayTraceFirst=True)
        with patch.object(self.jobs,"ensure_worker"):
            job=self.jobs.queue_video(self.db,self.source,params)
        self.assertEqual((job["rayScale"],job["rayWidth"],job["rayHeight"],job["raySamples"],job["rayQuality"]),(1,64,96,32,"photo"))

    def test_seed_conditioning_pins_exact_generated_frame_and_transfers_both_inputs(self):
        import hashlib
        from PIL import Image
        params=dict(variant="rendered",videoBackend="local",sampleOneSecond=True)
        with patch.object(self.jobs,"ensure_worker"):
            ref=self.jobs.queue_video(self.db,self.source,dict(params,requestId=self.key))
        seedjob=self.jobs.folder(ref["id"]);(seedjob/"generated").mkdir()
        reference=seedjob/"generated/000000.png"
        Image.new("RGB",(ref["width"],ref["height"]),"green").save(reference)
        self.jobs.change(ref["id"],status="running",checkpointTrain="d"*32,checkpointSteps=2912,sceneDescription="Neutral geometric test scene.")
        # The source's pipeline dispatch status changes during local processing.
        # This is not a new recording and must not invalidate its seed or rays.
        original_recipe=json.loads(self.db.execute("SELECT recipe FROM renders WHERE id=?",(self.source,)).fetchone()[0])
        revised=dict(original_recipe,autoPipelineQueued=True)
        self.db.execute("UPDATE renders SET recipe=? WHERE id=?",(json.dumps(revised),self.source));self.db.commit()
        spec=dict(requestId="c"*32,variant="raw",videoBackend="rented-wan",sampleOneSecond=True,rayTraceFirst=True,referenceJob=ref["id"],referenceFrame=0)
        with patch.object(self.jobs,"ensure_worker"):
            job=self.jobs.queue_video(self.db,self.source,spec)
            self.assertEqual(self.jobs.queue_video(self.db,self.source,spec)["id"],job["id"])
        path=self.jobs.folder(job["id"])
        self.assertEqual(job["referenceReceipt"]["checkpointSteps"],2912)
        self.assertEqual(job["referenceReceipt"]["sha256"],hashlib.sha256(reference.read_bytes()).hexdigest())
        self.assertEqual(job["sceneDescription"],"Neutral geometric test scene.")
        self.assertTrue(os.path.samefile(reference,path/"reference.png"))
        self.assertTrue(rv.same_frozen_recording(seedjob/"recording.json",path/"recording.json"))
        other=path/"different-recording.json";atomic_json(other,dict(revised,frames=99))
        self.assertFalse(rv.same_frozen_recording(seedjob/"recording.json",other))
        # Fixture ray pass already verified; production reuse follows the same
        # bundle construction. Both RGB video and reference must be delivered.
        source=path/"source";source.mkdir()
        for i in range(job["frames"]):Image.new("RGB",(64,96),"blue").save(source/f"{i:06d}.png")
        archive=path/"bundle.tar";job=dict(job,raySourceJob="e"*32)
        rv.build_bundle(path,job,None,archive,lambda:None)
        with tarfile.open(archive) as tar:
            names=tar.getnames()
            self.assertEqual(tar.extractfile("reference.png").read(),reference.read_bytes())
            self.assertEqual(len([n for n in names if n.startswith("source/")]),24)
            self.assertEqual(json.load(tar.extractfile("manifest.json"))["referenceReceipt"],job["referenceReceipt"])
        img=Image.new("RGB",(64,96),"blue")
        appearance=Image.new("RGB",(64,96),"green")
        kwargs=native.conditioning([img]*25,appearance,25,(64,96))
        self.assertEqual(kwargs["reference_images"],[appearance])
        self.assertEqual(kwargs["video"],[img]*25)
        self.assertEqual(kwargs["num_frames"],25)
        self.assertEqual(len(kwargs["mask"]),25)
        self.assertEqual(kwargs["mask"][0].getextrema(),(255,255))
        self.assertNotIn("strength",kwargs)
        (path/"reference.png").unlink()
        (path/"reference.png").write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError,"pinned appearance reference"):
            rv.build_bundle(path,job,None,archive,lambda:None)

    def test_native_execution_calls_vace_with_reference_and_video_then_writes_proof(self):
        import hashlib,types,sys
        import native_video_test as n
        from PIL import Image
        path=self.data/"native-fixture";path.mkdir();source=path/"source";source.mkdir()
        for i in range(2):Image.new("RGB",(64,96),"blue").save(source/f"{i:06d}.png")
        reference=path/"reference.png";Image.new("RGB",(64,96),"green").save(reference)
        digest=hashlib.sha256(reference.read_bytes()).hexdigest()
        atomic_json(path/"manifest.json",dict(frames=2,width=64,height=96,seed=42,promptText="neutral fixture",referenceReceipt=dict(sha256=digest,resolution=[64,96])))
        calls=[]
        class Vae:
            @classmethod
            def from_pretrained(cls,*args,**kwargs):return cls()
        class Pipe:
            scheduler=types.SimpleNamespace(config={})
            @classmethod
            def from_pretrained(cls,model,**kwargs):
                self.assertEqual(model,n.REFERENCE_MODEL);self.assertEqual(kwargs["revision"],n.REFERENCE_REVISION)
                return cls()
            def enable_model_cpu_offload(self):pass
            def __call__(self,**kwargs):
                calls.append(kwargs)
                self_outer=self
                return types.SimpleNamespace(frames=[kwargs["video"]])
        class Unseeded:
            @classmethod
            def from_pretrained(cls,*args,**kwargs):raise AssertionError("Wrong pipeline loaded")
        class Scheduler:
            @classmethod
            def from_config(cls,*args,**kwargs):return cls()
        class Generator:
            def __init__(self,**kwargs):pass
            def manual_seed(self,seed):return self
        torch=types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda:True),float32="fp32",bfloat16="bf16",Generator=Generator)
        diff=types.SimpleNamespace(AutoencoderKLWan=Vae,WanVideoToVideoPipeline=Unseeded,WanVACEPipeline=Pipe)
        scheduler=types.SimpleNamespace(UniPCMultistepScheduler=Scheduler)
        with patch.dict(sys.modules,{"torch":torch,"diffusers":diff,"diffusers.schedulers.scheduling_unipc_multistep":scheduler}):
            n.main(path)
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0]["reference_images"][0].getpixel((0,0)),(0,128,0))
        self.assertEqual(calls[0]["video"][0].getpixel((0,0)),(0,0,255))
        self.assertEqual(len(calls[0]["video"]),5)
        proof=json.loads((path/"reference-inference-receipt.json").read_text())
        self.assertEqual(proof["referenceSha256"],digest)
        self.assertEqual(proof["sourceFrames"],2)
        self.assertEqual(proof["windows"][0]["referenceImages"],1)
        self.assertEqual(len(list((path/"generated").glob("*.png"))),2)
        # Repeat with actual motion conditioning, distinctly gray input and
        # the generated appearance image locked at its original frame index.
        latest=json.loads((path/"manifest.json").read_text())
        latest.update(referenceMotion="depth",sourceCaptureId="fixture",startFrame=0,fps=24)
        latest["referenceReceipt"]["sourceFrame"]=0
        motion=dict(kind="depth",sourceCaptureId="fixture",startFrame=0,frames=[],resolution=[64,96],fps=24)
        for i in range(2):
            f=source/f"{i:06d}.png";Image.new("RGB",(64,96),(20+i,)*3).save(f)
            motion["frames"].append(dict(index=i,sourceFrame=i,sha256=hashlib.sha256(f.read_bytes()).hexdigest()))
        motion["digest"]=n.motion_digest(motion);latest["motionReceipt"]=motion
        atomic_json(path/"manifest.json",latest)
        with patch.dict(sys.modules,{"torch":torch,"diffusers":diff,"diffusers.schedulers.scheduling_unipc_multistep":scheduler}):
            n.main(path)
        kwargs=calls[-1]
        self.assertEqual(kwargs["video"][0].getpixel((0,0)),(0,128,0))
        self.assertEqual(kwargs["video"][1].getpixel((0,0)),(21,21,21))
        self.assertEqual(kwargs["mask"][0].getextrema(),(0,0))
        self.assertTrue(all(x.getextrema()==(255,255) for x in kwargs["mask"][1:]))
        proof=json.loads((path/"reference-inference-receipt.json").read_text())
        self.assertEqual(proof["motionMode"],"depth")
        self.assertEqual(proof["motionReceiptDigest"],motion["digest"])
        self.assertEqual(proof["windows"][0]["anchorIndex"],0)
        self.assertEqual(proof["windows"][0]["anchorMask"],[0,0])
        self.assertEqual(proof["windows"][0]["anchorPixelsSha256"],proof["windows"][0]["referencePixelsSha256"])
        self.assertTrue(proof["windows"][0]["otherMasksWhite"])


    def test_depth_control_bundle_uses_saved_aligned_archive_not_cgi_rgb(self):
        import hashlib,io,zipfile
        from PIL import Image
        recipe=json.loads(self.db.execute("SELECT recipe FROM renders WHERE id=?",(self.source,)).fetchone()[0])
        recipe["controlData"]="union-v1"
        self.db.execute("UPDATE renders SET recipe=? WHERE id=?",(json.dumps(recipe),self.source));self.db.commit()
        control=roll.gallery(self.data)/(self.source+".controls.zip")
        with zipfile.ZipFile(control,"w") as z:
            z.writestr("manifest.json",json.dumps(dict(frames=24,width=64,height=96,fps=24)))
            for i in range(24):
                image=Image.new("RGB",(64,96),(i+20,)*3);buf=io.BytesIO();image.save(buf,format="PNG")
                z.writestr(f"depth/{i:06d}.png",buf.getvalue())
                z.writestr(f"pose/{i:06d}.json",json.dumps(dict(frame=i,width=64,height=96)))
        with patch.object(self.jobs,"ensure_worker"):
            ref=self.jobs.queue_video(self.db,self.source,dict(requestId=self.key,variant="rendered",videoBackend="local",sampleOneSecond=True))
        prev=self.jobs.folder(ref["id"]);(prev/"generated").mkdir()
        Image.new("RGB",(ref["width"],ref["height"]),"green").save(prev/"generated/000000.png")
        self.jobs.change(ref["id"],status="running",sceneDescription="Neutral fixture")
        spec=dict(requestId="c"*32,variant="rendered",videoBackend="rented-wan",sampleOneSecond=True,
                  referenceJob=ref["id"],referenceFrame=0,referenceMotion="depth")
        with patch.object(self.jobs,"ensure_worker"):
            job=self.jobs.queue_video(self.db,self.source,spec)
            self.assertEqual(self.jobs.queue_video(self.db,self.source,spec)["id"],job["id"])
        path=self.jobs.folder(job["id"])
        self.assertTrue(os.path.samefile(path/"original.controls.zip",control))
        job=rv.prepare_reference_motion(self.jobs,job,lambda:None)
        self.assertEqual(job["motionReceipt"]["kind"],"depth")
        self.assertEqual(len(job["motionReceipt"]["frames"]),24)
        self.assertFalse((path/"source").exists(),"local fallback must not mistake condition images for RGB frames")
        archive=path/"bundle.tar";rv.build_bundle(path,job,None,archive,lambda:None)
        with tarfile.open(archive) as tar:
            meta=json.load(tar.extractfile("manifest.json"))
            self.assertEqual(meta["referenceMotion"],"depth")
            self.assertEqual(meta["motionReceipt"],job["motionReceipt"])
            for i in range(24):
                content=tar.extractfile(f"source/{i:06d}.png").read()
                self.assertEqual(hashlib.sha256(content).hexdigest(),job["motionReceipt"]["frames"][i]["sha256"])
                with Image.open(io.BytesIO(content)) as im:self.assertEqual(im.getpixel((0,0)),(i+20,)*3)
            self.assertIn("reference.png",tar.getnames())
        self.assertFalse(job.get("rayTraceFirst"))
        (path/"motion-source/000002.png").write_bytes(b"corrupted")
        with self.assertRaisesRegex(ValueError,"differs from its verified frame receipt"):
            rv.build_bundle(path,job,None,archive,lambda:None)

    def test_ray_receipt_transfer_is_checksum_bound_to_frozen_capture(self):
        import remote_cycles as rc
        from test_remote_cycles import packet,recording
        path=self.data/"test-ray";path.mkdir();frozen=path/"ray-packets";frozen.mkdir()
        source_record=recording();job=dict(frames=3,startFrame=0,rayWidth=64,rayHeight=48,raySamples=32,useControls=False,rayTraceFirst=True)
        replay,plan=rc.clip_plan(source_record,job);rc.save_json(frozen/"plan.json",plan)
        records=[]
        for i in range(3):
            file=frozen/f"{i}.bin";file.write_bytes(packet(i));records.append(rc.packet_record(file,i))
        identity=dict(recordingDigest=rc.object_digest(replay),planDigest=rc.object_digest(plan))
        rc.save_json(frozen/"frozen.json",dict(**identity,packets=records))
        remote=self.data/"remote-ray";src=remote/"source";src.mkdir(parents=True)
        frames=[]
        for i in range(3):
            file=src/f"{i:06d}.png";Image.new("RGB",(64,48),(i*60,90,80)).save(file)
            frames.append(dict(index=i,bytes=file.stat().st_size,sha256=rc.digest(file)))
        receipt=dict(**identity,render=dict(device="CUDA",samples=32,resolution=[64,48]),frames=frames)
        rc.save_json(remote/"ray-receipt.json",receipt)
        fake=type("Lease",(),{"stop":threading.Event()})()
        partial=path/"ray-partial";partial.mkdir()
        (partial/"000000.png").write_bytes((src/"000000.png").read_bytes())
        with patch("vast_compute.run_ssh",return_value=json.dumps(receipt).encode()):
            actual=rv.receive_ray_source(["/bin/bash","-c"],str(remote),path,job,fake,lambda:None)
        self.assertEqual(actual,receipt)
        self.assertTrue(os.path.samefile(partial/"000000.png",path/"source/000000.png"))
        self.assertTrue((path/"source/prepared.json").is_file())
        for i in range(3):self.assertEqual(rc.digest(path/"source"/f"{i:06d}.png"),frames[i]["sha256"])
        # A different recording identity is rejected without overwriting verified source.
        with patch("vast_compute.run_ssh",return_value=json.dumps(dict(receipt,recordingDigest="wrong")).encode()):
            with self.assertRaisesRegex(ValueError,"frozen capture"):rv.receive_ray_source(["/bin/bash","-c"],str(remote),path,job,fake,lambda:None)

    def test_same_ray_source_reused_across_cuda_and_native_without_new_rental(self):
        import remote_cycles as rc
        params=dict(variant="raw",rayTraceFirst=True,rayQuality="photo",raySamples=32,rayScale=2,sampleOneSecond=True)
        with patch.object(self.jobs,"ensure_worker"):
            first=self.jobs.queue_video(self.db,self.source,dict(params,requestId=self.key,videoBackend="rented-cuda"))
            recipe=json.loads(self.db.execute("SELECT recipe FROM renders WHERE id=?",(self.source,)).fetchone()[0])
            self.db.execute("UPDATE renders SET recipe=? WHERE id=?",(json.dumps(dict(recipe,autoPipelineQueued=True)),self.source));self.db.commit()
            second=self.jobs.queue_video(self.db,self.source,dict(params,requestId="c"*32,videoBackend="rented-wan"))
        path=self.jobs.folder(self.key);source=path/"source";source.mkdir()
        frames=[]
        for i in range(first["frames"]):
            f=source/f"{i:06d}.png";Image.new("RGB",(first["rayWidth"],first["rayHeight"]),"blue").save(f)
            frames.append(dict(index=i,sha256=rc.digest(f),bytes=f.stat().st_size))
        atomic_json(source/"prepared.json",dict(frames=first["frames"],startFrame=0,rayTraceFirst=True))
        profile=dict(device="CUDA",samples=32,resolution=[first["rayWidth"],first["rayHeight"]])
        atomic_json(path/"ray-receipt.json",dict(render=profile,frames=frames))
        self.jobs.change(self.key,status="complete",sceneDescription="A neutral blue textile plane.")
        reused=rv.reuse_ray_source(self.jobs,second)
        self.assertEqual(reused["raySourceJob"],first["id"])
        self.assertEqual(reused["rayBackend"],"reused-rented")
        self.assertEqual(reused["sceneDescription"],"A neutral blue textile plane.")
        dst=self.jobs.folder(second["id"])
        self.assertTrue(os.path.samefile(source/"000000.png",dst/"source/000000.png"))
        bundle=dst/"fixture.tar";rv.build_bundle(dst,reused,None,bundle,lambda:None)
        with tarfile.open(bundle) as tar:
            self.assertFalse(any(n.startswith("ray-packets/") for n in tar.getnames()))
            self.assertFalse(json.load(tar.extractfile("manifest.json"))["rayTraceFirst"])

    def test_remote_worker_publication_with_verified_neutral_transfer(self):
        import time,shutil,video_transform
        job=self.queue("rented-cuda");job=self.jobs.change(self.key,width=64,height=96,frames=3,totalSteps=3,describeScene=False)
        path=self.jobs.folder(self.key);source=path/"source";source.mkdir()
        for i in range(3):Image.new("RGB",(64,96),(80+i*30,50,10)).save(source/f"{i:06d}.png")
        atomic_json(source/"prepared.json",dict(frames=3,startFrame=0))
        vast.Settings(self.data).update(target="rented")
        released=[]
        class Lease:
            def __init__(self,*args):self.stop=threading.Event();self.guardian=None;self.row=None
            def read(self):return self.row
            def create(self,job,profile):
                self.row=dict(state="active",id=99,gpu="fixture",rate=.50,created=time.time());return self.row
            def start_guard(self):self.guardian=True
            def wait_ready(self,independent=False):
                assert independent
                return {"ssh_host":"fixture","ssh_port":22}
            def finish(self):self.row["state"]="released";released.append(True);return True
        def ssh(args,cmd,**kw):
            if "ROOM_EXIT" in cmd:return b"FRAME 1/3\nFRAME 2/3\nFRAME 3/3\nROOM_EXIT\n0"
            return b""
        def fetch(ssh,remote,folder,start,end,j,lease,check):
            for i in range(start,end):
                file=f"{i:06d}.png";shutil.copyfile(source/file,folder/file)
        with patch("vast_compute.Lease",Lease),patch("vast_compute.run_ssh",side_effect=ssh),patch("vast_compute.upload_training_bundle"),patch("remote_video.receive_batch",side_effect=fetch):
            rv.execute(self.jobs,job);video_transform.publish(self.jobs,self.jobs.read(self.key))
        self.assertEqual(released,[True]);receipt=self.jobs.read(self.key)
        self.assertEqual(receipt["status"],"complete");self.assertEqual(receipt["actualVideoBackend"],"rented-cuda")
        self.assertTrue(receipt["remoteLeaseReleased"]);self.assertTrue((roll.gallery(self.data)/(self.key+".mp4")).is_file())
        self.assertEqual((roll.gallery(self.data)/(self.source+".mp4")).read_bytes(),b"fixture source")

    def test_video_entry_waits_only_for_existing_video_not_training_or_decision(self):
        import shutil, time, video_transform
        from test_rental_admission import CohortClient
        job=self.queue("rented-cuda");job=self.jobs.change(self.key,width=64,height=96,frames=3,totalSteps=3,describeScene=False)
        path=self.jobs.folder(self.key);source=path/"source";source.mkdir()
        for i in range(3):Image.new("RGB",(64,96),(20+i*30,50,90)).save(source/f"{i:06d}.png")
        atomic_json(source/"prepared.json",dict(frames=3,startFrame=0))
        # The explicit rented video must run while training remains on Mac.
        settings=vast.Settings(self.data);settings.update(target="local")
        fake=CohortClient()
        peers=[]
        for root,key,kind,id in (("mflux-jobs/jobs","d","lora",71),("sensenova-decision/runs","e","decision",72),
                                 ("Gallery/.mflux-transforms/jobs","f","video",73)):
            p=self.data/root/(key*32);p.mkdir(parents=True);peer=vast.Lease(settings,p,fake)
            label="room-"+kind+"-legacy"
            peer.write(dict(state="active",label=label,id=id,rate=.47,deadline=time.time()+3600))
            fake.rows.append(dict(id=id,label=label,actual_status="running",ssh_host="fixture",ssh_port=22))
            peers.append(peer)
        active_video=peers[-1]
        original=vast.Lease.create;waits=[]
        def create(lease,j,profile=None):
            self.assertNotIn("allowConcurrent",profile)
            self.assertTrue(profile["independentTarget"])
            try:return original(lease,j,profile)
            except vast.RentalBusy as error:
                self.assertIn("Another video render",str(error))
                self.assertEqual(fake.calls,[])
                self.assertTrue(active_video.finish());waits.append(True);raise
        def ssh(args,cmd,**kw):
            if "ROOM_EXIT" in cmd:return b"FRAME 1/3\nFRAME 2/3\nFRAME 3/3\nROOM_EXIT\n0"
            if "curl" in cmd:return b"armed"
            return b""
        def fetch(ssh,remote,folder,start,end,j,lease,check):
            for i in range(start,end):
                file=f"{i:06d}.png";shutil.copyfile(source/file,folder/file)
        with patch("vast_compute.Client",return_value=fake),patch.object(vast.Lease,"create",create),patch.object(vast.Lease,"start_guard"),patch("vast_compute.run_ssh",side_effect=ssh),patch("vast_compute.upload_training_bundle"),patch("remote_video.receive_batch",side_effect=fetch),patch.object(self.jobs,"change",wraps=self.jobs.change) as changes:
            rv.execute(self.jobs,job);video_transform.publish(self.jobs,self.jobs.read(self.key))
        self.assertEqual(waits,[True])
        self.assertTrue(any("Another video render" in k.kwargs.get("stage","") for k in changes.call_args_list))
        self.assertEqual(self.jobs.read(self.key)["status"],"complete")
        self.assertEqual(set(x["id"] for x in fake.rows),{71,72})
        self.assertEqual([x.read()["state"] for x in peers[:2]],["active","active"])
        self.assertEqual(len(fake.calls),1)
        receipt=json.loads((path/"vast-lease.json").read_text())
        self.assertEqual(receipt["purpose"],"video")
        self.assertTrue(receipt["independentTarget"])
        self.assertEqual(settings.read()["target"],"local")

    def test_explicit_parallel_rental_accounts_for_peer_rate_and_protects_cutoff(self):
        import time
        setting=vast.Settings(self.data);setting.update(target="rented")
        train=Jobs(self.data).jobs/("d"*32);train.mkdir()
        active=dict(state="active",label="training",id=11,rate=.5,networkReserve=.05,deadline=time.time()+999999)
        atomic_json(train/"vast-lease.json",active)
        path=self.jobs.jobs/self.key;path.mkdir()
        fake=FakeClient();lease=vast.Lease(setting,path,fake)
        profile=dict(networkGB=8,diskGB=45,purpose="video",allowConcurrent=True)
        with patch.object(lease,"start_guard"),patch("vast_compute.protect_peers") as protect:
            row=lease.create({"id":self.key},profile)
        self.assertEqual(row["state"],"active");protect.assert_called_once()
        expected=vast.budget_seconds(fake.account(),0,fake.quote(45),8,other_rate=.5,other_network=.05)
        self.assertAlmostEqual(row["deadline"]-row["created"],expected,delta=.01)
        verified=dict(at=time.time()-3600,credit=10.,monthly=0)
        combined=vast.combined_budget(setting,row,verified)
        self.assertAlmostEqual(combined["rate"],.97)
        self.assertAlmostEqual(vast.estimated_budget(combined,verified,time.time())["estimatedCompute"],.97,delta=.01)
        # A peer release during a billing outage must not lower the rate
        # already used since the last verified balance.
        atomic_json(train/"vast-lease.json",dict(active,state="released"))
        self.assertAlmostEqual(vast.combined_budget(setting,row,verified)["rate"],.97)
        self.assertTrue(lease.finish())
    def test_peer_provider_cutoff_is_armed_before_local_deadline_changes(self):
        import time
        settings=vast.Settings(self.data);train=Jobs(self.data).jobs/("d"*32);train.mkdir()
        path=train/"vast-lease.json";deadline=time.time()+1000
        row=dict(state="active",label="peer",id=11,rate=.5,deadline=deadline+100)
        atomic_json(path,row);fake=FakeClient();fake.rows=[dict(id=11,ssh_host="fixture",ssh_port=22)]
        with patch("vast_compute.run_ssh",return_value=b"armed") as call:
            vast.protect_peers(settings,fake,[(path,row)],deadline)
        self.assertEqual(json.loads(path.read_text())["deadline"],deadline)
        self.assertIn("curl",call.call_args.args[1])
        self.assertNotIn("fixture-secret",call.call_args.args[1])
