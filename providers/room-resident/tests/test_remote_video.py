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
        roll.enqueue(self.db,self.source,1,dict(kind="video",lens="front",frames=24,fps=24,width=64,height=96))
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
        with patch("photo_transform.prepare_scene_description",side_effect=lambda j,k:k),patch("remote_video.execute",side_effect=vast.CloudUnavailable("fixture budget")),patch.object(PhotoJobs,"ensure_worker"):
            worker(self.data,"remote")
        local=self.jobs.read(self.key)
        self.assertEqual(worker_mode(local),"normal");self.assertTrue(local_image_work_pending(self.data))
        self.assertEqual(local["videoBackend"],"rented-cuda");self.assertEqual(local["actualVideoBackend"],"local")
        self.assertIn("fixture budget",local["remoteFailure"]);self.assertEqual(local["status"],"queued")
        self.assertEqual((self.jobs.folder(self.key)/"original.mp4").read_bytes(),b"fixture source")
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
        with patch.object(lease,"start_guard"):row=lease.create({"id":self.key},profile)
        self.assertEqual(row["state"],"active");self.assertTrue(row["label"].startswith("room-video-"))
        self.assertEqual(len(fake.calls),1)
        self.assertTrue(lease.finish());self.assertEqual(lease.read()["state"],"released")
