import json,sqlite3,tempfile,threading,unittest,tarfile,subprocess,shutil
from pathlib import Path
from unittest.mock import patch,Mock
from PIL import Image
import camera_roll as roll
import remote_photo,photo_transform
from mflux_jobs import atomic_json
from photo_transform import PhotoJobs,PhotoRentalHandoff
from test_photo_transform import capture

class RentedStill(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.data=Path(tmp.name);self.db=sqlite3.connect(self.data/"room.sqlite");self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row;self.db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)");roll.init(self.db)
        self.uid="a"*32;capture(self.db,self.data,self.uid);self.db.commit()
        self.jobs=PhotoJobs(self.data)
        worker=patch.object(PhotoJobs,"ensure_worker");worker.start();self.addCleanup(worker.stop)
        self.key="b"*32
        self.job=self.jobs.queue_photo(self.db,self.uid,dict(requestId=self.key,variant="rendered"))
        self.folder=self.jobs.folder(self.key)
    def test_direct_owner_rented_selection_is_atomic_for_original_and_result(self):
        from mflux_jobs import local_image_work_pending
        self.jobs.stop_job(self.key)
        spec=dict(requestId="d"*32,variant="rendered",stackMode="override",adapterStack=[],photoBackend="rented-cuda",promptText="Different test")
        j=self.jobs.manual_transform(self.db,self.uid,spec)
        self.assertEqual(j["executionBackend"],"rented");self.assertEqual(j["photoRentalRequestId"],j["id"])
        self.assertEqual(j["requestedPhotoBackend"],"rented-cuda");self.assertEqual(j["prompt"],"Different test")
        self.assertEqual(photo_transform.worker_mode(j),"remote-photo")
        self.assertFalse(local_image_work_pending(self.data));self.assertEqual(self.jobs.manual_transform(self.db,self.uid,spec)["id"],j["id"])
        with self.assertRaisesRegex(ValueError,"receipt conflict"):self.jobs.manual_transform(self.db,self.uid,dict(spec,photoBackend="local"))
        resultid="e"*32;capture(self.db,self.data,resultid)
        plan=json.loads(self.db.execute("SELECT recipe FROM renders WHERE id=?",(resultid,)).fetchone()[0])
        plan.update(variant="photorealistic",sourceCaptureId=self.uid,sourceVariant="rendered")
        self.db.execute("UPDATE renders SET recipe=? WHERE id=?",(json.dumps(plan),resultid));self.db.commit()
        result_path=roll.gallery(self.data)/(resultid+".jpg")
        Image.new("RGB",(16,16),"blue").save(result_path)
        rendered=self.jobs.manual_transform(self.db,resultid,dict(spec,requestId="f"*32,variant="result"))
        self.assertEqual(rendered["sourceCaptureId"],resultid);self.assertEqual(rendered["sourceVariant"],"result")
        self.assertEqual((self.jobs.folder(rendered["id"])/"input.jpg").read_bytes(),result_path.read_bytes())
        self.assertTrue(rendered["describeScene"]);self.assertEqual(rendered["executionBackend"],"rented")
        self.assertTrue((roll.gallery(self.data)/(self.uid+".jpg")).exists());self.assertTrue(result_path.exists())
    def test_queued_switch_is_idempotent_and_no_local_gate(self):
        request="c"*32
        layout={k:self.job.get(k) for k in ("prompt","adapterStack","seed","width","height","sourceCaptureId")}
        j=self.jobs.request_photo_rental(self.key,self.uid,request)
        self.assertEqual(j["executionBackend"],"rented")
        self.assertEqual(photo_transform.worker_mode(j),"remote-photo")
        self.assertEqual({k:j.get(k) for k in layout},layout)
        self.assertEqual(self.jobs.request_photo_rental(self.key,self.uid,request)["photoRentalRequests"],[request])
        self.assertEqual(self.jobs.request_photo_rental(self.key,self.uid,"d"*32)["photoRentalRequests"],[request])
        from mflux_jobs import local_image_work_pending
        self.assertFalse(local_image_work_pending(self.data,exclusive=True))
    def test_waiting_local_owner_receipt_is_only_acknowledged_after_release(self):
        self.jobs.change(self.key,status="waiting",localPhotoClaim="fixture",imageAdmission="ready",sceneDescription="Neutral panel")
        request="c"*32;j=self.jobs.request_photo_rental(self.key,self.uid,request)
        self.assertTrue(j["photoRentalRequested"]);self.assertNotEqual(j.get("executionBackend"),"rented")
        with self.assertRaises(PhotoRentalHandoff):self.jobs.local_photo_progress(self.key,{"stage":"queued"})
        self.assertTrue(self.jobs.acknowledge_photo_rental(self.key))
        j=self.jobs.read(self.key);self.assertEqual(j["executionBackend"],"rented");self.assertEqual(j["sceneDescription"],"Neutral panel")
    def test_real_runtime_waiter_drops_ticket_while_llm_keeps_running(self):
        from model_runtime import ModelRuntime
        from test_parallel_admission import FakeModels
        from test_resource_admission import Budget
        runtime=ModelRuntime(self.data/"independent-runtime",FakeModels(),alive=lambda pid:"alive",resources=Budget(available=10))
        self.jobs.change(self.key,status="waiting",localPhotoClaim="fixture",imageAdmission="ready",sceneDescription="Neutral panel")
        admitted=threading.Event();finished=threading.Event();error=[]
        def local_waiter():
            try:
                with runtime.slot("image",progress=lambda event:self.jobs.local_photo_progress(self.key,event)):
                    admitted.set()
            except PhotoRentalHandoff:
                # The runtime context actually removed its waiting ticket.
                self.assertEqual([r["kind"] for r in runtime.state()],["llm"])
                self.jobs.acknowledge_photo_rental(self.key)
            except BaseException as exc:error.append(exc)
            finally:finished.set()
        with runtime.slot("llm","resident",shared=True,resource_profile="llm-profile"):
            worker=threading.Thread(target=local_waiter);worker.start()
            try:
                import time
                deadline=time.monotonic()+3
                while time.monotonic()<deadline and not any(r["kind"]=="image" for r in runtime.state()):time.sleep(.02)
                self.assertTrue(any(r["kind"]=="image" and r["phase"]=="queued" for r in runtime.state()))
                self.jobs.request_photo_rental(self.key,self.uid,"c"*32)
                self.assertTrue(finished.wait(3));self.assertFalse(admitted.is_set());self.assertFalse(error)
                self.assertEqual(self.jobs.read(self.key)["executionBackend"],"rented")
                self.assertEqual(runtime.models.prepared,[("llm","resident")]);self.assertEqual(runtime.models.released,[])
                self.assertEqual([(r["kind"],r["phase"]) for r in runtime.state()],[("llm","running")])
            finally:worker.join(3)
    def test_remote_failure_requeues_same_photo_locally(self):
        self.jobs.request_photo_rental(self.key,self.uid,"c"*32)
        self.jobs.change(self.key,sceneDescription="Neutral panel",prompt="Frozen prompt")
        import vast_compute
        with patch.object(remote_photo,"execute",side_effect=vast_compute.CloudUnavailable("fixture native failure")):
            photo_transform.worker(self.data,"remote-photo")
        j=self.jobs.read(self.key)
        self.assertEqual(j["executionBackend"],"local");self.assertEqual(j["status"],"queued")
        self.assertEqual(j["prompt"],"Frozen prompt");self.assertEqual(j["sceneDescription"],"Neutral panel")
        self.assertEqual(j["sourceCaptureId"],self.uid);self.assertEqual(j["remoteFailure"],"fixture native failure")
        self.assertEqual(vast_compute.Settings(self.data).read()["target"],"local")
    def test_owner_deferred_choice_keeps_exact_job_without_local_admission(self):
        from mflux_jobs import local_image_work_pending
        hold=self.jobs.hold_photo_backend_choice(self.key,self.uid)
        self.assertEqual(hold["status"],"waiting");self.assertTrue(hold["ownerBackendChoicePending"])
        self.assertEqual(photo_transform.worker_mode(hold),"owner-choice");self.assertFalse(local_image_work_pending(self.data))
        self.assertEqual(hold["prompt"],self.job["prompt"]);self.assertEqual(hold["adapterStack"],self.job["adapterStack"])
        self.jobs.change(self.key,status="stopped",stopRequested=True)
        restored=self.jobs.hold_photo_backend_choice(self.key,self.uid);self.assertFalse(restored["stopRequested"])
        self.assertEqual(restored["prompt"],self.job["prompt"])
        j=self.jobs.resume_photo_local(self.key,self.uid);self.assertFalse(j["ownerBackendChoicePending"]);self.assertEqual(j["executionBackend"],"local")
        self.jobs.hold_photo_backend_choice(self.key,self.uid)
        j=self.jobs.request_photo_rental(self.key,self.uid,"c"*32);self.assertFalse(j["ownerBackendChoicePending"]);self.assertEqual(j["executionBackend"],"rented")
        self.assertEqual(j["id"],self.key)
    def test_running_photo_cannot_duplicate(self):
        self.jobs.change(self.key,status="running")
        with self.assertRaisesRegex(ValueError,"active denoising"):self.jobs.request_photo_rental(self.key,self.uid,"c"*32)
    def test_exact_bundle_receipt_and_transport(self):
        archive=self.folder/"fixture.tar"
        manifest,count,size,sha=remote_photo.build_bundle(self.folder,self.job,None,archive,lambda:None)
        self.assertGreater(count,2)
        with tarfile.open(archive) as tar:
            self.assertEqual(tar.extractfile("input.jpg").read(),(self.folder/"input.jpg").read_bytes())
        png=self.folder/"result.png";Image.new("RGB",(manifest["width"],manifest["height"]),"red").save(png)
        receipt=dict(manifestSHA256=remote_photo.digest(self.folder/"photo-manifest.json"),baseRevision=remote_photo.BASE_REVISION,controlRevision=None,layers=manifest["layers"],backend="rented-cuda",resolution=[manifest["width"],manifest["height"]],bytes=png.stat().st_size,resultSHA256=remote_photo.digest(png))
        remote_photo.verify_receipt(self.folder,manifest,receipt,png)
        with self.assertRaises(ValueError):remote_photo.verify_receipt(self.folder,manifest,dict(receipt,manifestSHA256="bad"),png)
        remote=self.data/"fake-remote";remote.mkdir()
        (remote/"bundle.tar.part").write_bytes(archive.read_bytes()[:100])
        if shutil.which("sha256sum"):
            lease=Mock(stop=threading.Event())
            remote_photo.upload_bundle(["bash","-c"],str(remote),archive,sha,lease,lambda:None,lambda *a:None)
            self.assertEqual((remote/"bundle.sha256").read_text().strip(),sha)
            self.assertEqual((remote/"input.jpg").read_bytes(),(self.folder/"input.jpg").read_bytes())
        (remote/"result.png").write_bytes(png.read_bytes())
        partial=self.folder/"remote-photo.partial.png";partial.write_bytes(png.read_bytes()[:100]);atomic_json(self.folder/"remote-photo.partial.json",receipt)
        out=remote_photo.fetch_result(["bash","-c"],str(remote),self.folder,receipt,Mock(stop=threading.Event()),lambda:None)
        self.assertEqual(out.read_bytes(),png.read_bytes())
    def test_ssh_transport_reconnect_vs_native_error(self):
        lease=Mock(stop=Mock())
        lost=subprocess.CompletedProcess([],255,b"",b"disconnect")
        done=subprocess.CompletedProcess([],0,b"receipt",b"")
        with patch.object(remote_photo.subprocess,"run",side_effect=[lost,done]) as run:
            self.assertEqual(remote_photo.ssh_request(["ssh"],"cmd",lambda:None,lease),b"receipt");self.assertEqual(run.call_count,2)
        with patch.object(remote_photo.subprocess,"run",return_value=subprocess.CompletedProcess([],1,b"",b"real failure")) as run:
            with self.assertRaisesRegex(ValueError,"real failure"):remote_photo.ssh_request(["ssh"],"cmd",lambda:None,lease)
            self.assertEqual(run.call_count,1)

    def test_native_progress_distinguishes_model_download_actual_denoise_and_oom(self):
        progress=remote_photo.native_progress(b'{"phase":"fetching-model"}',b"Fetching 21 files:  100% 21/21 [00:00]")
        self.assertIn("21/21 files",progress["stage"]);self.assertNotIn("stepsCompleted",progress)
        progress=remote_photo.native_progress(b'{"phase":"denoise","stepsCompleted":1,"totalSteps":5,"memory":{"peakBytes":123,"ignored":"private"},"textEncoderReleased":true}',b"")
        self.assertEqual(progress["stepsCompleted"],1);self.assertEqual(progress["memory"],{"peakBytes":123})
        self.assertTrue(progress["textEncoderReleased"])
        self.assertEqual(remote_photo.native_progress(b'{"phase":"unknown"}',b""),{})
        self.assertNotIn("stepsCompleted",remote_photo.native_progress(b'{"phase":"denoise","stepsCompleted":6,"totalSteps":5}',b""))
        self.assertIn("cudaMallocAsync out of memory",remote_photo.failure_reason(b"RuntimeError: cudaMallocAsync failed: out of memory",1))
        self.assertNotIn("private",remote_photo.failure_reason(b"private provider failure",1))

    def test_upload_reports_actual_remote_partial_before_final_verification(self):
        if not shutil.which("sha256sum"):self.skipTest("requires sha256sum")
        archive=self.folder/"fixture.tar"
        manifest,count,size,sha=remote_photo.build_bundle(self.folder,self.job,None,archive,lambda:None)
        remote=self.data/"slow-remote";remote.mkdir()
        script=self.data/"slow-ssh.py"
        script.write_text("import sys,subprocess,time,os\ncmd=sys.argv[-1]\nif 'cat >> bundle.tar.part' not in cmd:sys.exit(subprocess.call(['bash','-c',cmd]))\nroot=cmd.split(' && ')[0][3:];root=__import__('shlex').split(root)[0]\nwith open(os.path.join(root,'bundle.tar.part'),'ab',buffering=0) as out:\n while True:\n  chunk=sys.stdin.buffer.read(4096)\n  if not chunk:break\n  out.write(chunk);time.sleep(.15)\n")
        import sys
        samples=[]
        remote_photo.upload_bundle([sys.executable,str(script)],str(remote),archive,sha,Mock(stop=threading.Event()),lambda:None,lambda *args:samples.append(args))
        self.assertTrue(any(0<n<total and not verified for n,total,verified in samples),samples)
        self.assertEqual(samples[-1],(size,size,True))
        self.assertEqual((remote/"bundle.tar.part").read_bytes(),archive.read_bytes())

    def test_capacity_receipt_is_frozen_for_same_owner_request_and_recomputed_for_new_request(self):
        archive=self.folder/"capacity-fixture.tar"
        job=dict(self.job,photoRentalRequestId="c"*32)
        first=remote_photo.build_bundle(self.folder,job,None,archive,lambda:None)
        capacity=json.loads((self.folder/"photo-capacity.json").read_text())
        with tarfile.open(archive) as tar:
            self.assertEqual(json.loads(tar.extractfile("photo-capacity.json").read()),capacity)
            self.assertIn("photo_capacity.py",tar.getnames())
        # A new independent observation cannot alter bytes of an existing
        # in-flight upload. The next explicit request may recalibrate.
        prior=self.folder.parent/("d"*32)
        prior.mkdir()
        (prior/"photo-manifest.json").write_text(json.dumps(first[0]))
        (prior/"manifest.json").write_text(json.dumps({"remoteFailure":"out of memory","photoProgress":{"nativeFailed":True,"memory":{"gpuTotalMiB":65536}}}))
        second=remote_photo.build_bundle(self.folder,job,None,archive,lambda:None)
        self.assertEqual(first[3],second[3])
        remote_photo.build_bundle(self.folder,dict(job,photoRentalRequestId="e"*32),None,archive,lambda:None)
        self.assertEqual(json.loads((self.folder/"photo-capacity.json").read_text())["minimumGpuMiB"],65537)
