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
