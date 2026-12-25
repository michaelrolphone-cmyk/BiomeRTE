import json,sqlite3,tempfile,threading,unittest,zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
import auto_media_pipeline as pipeline,camera_roll as roll,studio
from mflux_jobs import Jobs,atomic_json
from photo_transform import PhotoJobs,publish
from test_photo_transform import capture

class MediaCheckpointHandoff(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.data=Path(self.tmp.name);self.db=sqlite3.connect(self.data/"room.sqlite");self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)");self.db.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY,photo TEXT)");roll.init(self.db)
        self.world=SimpleNamespace(db=self.db,lock=threading.RLock())
        pipeline.set_settings(self.db,dict(enabled=True,raySamples=8,useControls=False))
        self.trainer=Jobs(self.data);self.train="d"*32
        folder=self.trainer.jobs/self.train;folder.mkdir()
        atomic_json(folder/"manifest.json",dict(id=self.train,kind="train",status="running",created=1,trigger="fixture",totalSteps=6,stepsCompleted=1,settings=dict(checkpointEvery=2),stopRequested=False))
        self.jobs=PhotoJobs(self.data)
        self.a,self.b="a"*32,"b"*32
        for key in (self.a,self.b):
            capture(self.db,self.data,key)
            self.db.execute("UPDATE renders SET status='queued',completed=0 WHERE id=?",(key,))
        self.db.commit()
        self.patches=[patch("mflux_jobs.resume_checkpoint_valid",return_value=True),patch.object(Jobs,"ensure_worker"),patch.object(PhotoJobs,"ensure_worker")]
        for p in self.patches:p.start();self.addCleanup(p.stop)

    def save(self,step):
        folder=self.trainer.folder(self.train);out=folder/"output"/"checkpoints";out.mkdir(parents=True,exist_ok=True)
        with zipfile.ZipFile(out/(f"{step:07d}_checkpoint.zip"),"w") as z:
            z.writestr("checkpoint.json",json.dumps(dict(files=dict(lora_adapter="adapter.safetensors"))))
            z.writestr("adapter.safetensors",b"neutral fixture only")
        self.trainer.change(self.train,stepsCompleted=step)

    def admit(self):
        self.assertIsNone(pipeline.coordinate(self.world,self.data))
        self.assertEqual(self.trainer.read(self.train)["mediaHandoff"]["target"],2)
        self.assertFalse(self.trainer.read(self.train)["stopRequested"])
        self.save(2)
        self.assertIsNone(pipeline.coordinate(self.world,self.data))
        self.assertTrue(self.trainer.read(self.train)["stopRequested"])
        self.trainer.change(self.train,status="stopped")
        h=pipeline.coordinate(self.world,self.data)
        self.assertEqual(h["step"],2)
        self.assertEqual(set(h["captures"]),{self.a,self.b})
        return h

    def finish_capture(self,h,uid):
        with self.world.lock,self.db:
            row=studio.claim(self.world,h["captures"]);self.assertEqual(row["id"],uid)
            self.db.execute("UPDATE renders SET status='ready',completed=1 WHERE id=?",(uid,))
        self.assertTrue(pipeline.queue_ready(self.world,self.data,handoff=h))
        job=self.jobs.read(h["captures"][uid]);self.assertEqual(job["checkpointTrain"],self.train)
        self.assertEqual(job["checkpointTarget"],2)
        self.assertTrue(studio.owner_render_paused(self.data,h))
        Image.new("RGB",(job["width"],job["height"]),"green").save(self.jobs.folder(job["id"])/"result.png")
        publish(self.jobs,job)
        self.assertEqual(self.jobs.read(job["id"])["status"],"complete")

    def test_two_upstream_captures_survive_restart_and_resume_same_run(self):
        h=self.admit()
        self.assertEqual(self.jobs._records(),[])
        # Reopen scheduler objects after stop, before either manifest exists.
        self.trainer=Jobs(self.data);self.jobs=PhotoJobs(self.data)
        self.assertEqual(pipeline.coordinate(self.world,self.data),h)
        self.assertFalse(studio.owner_render_paused(self.data,h))
        self.assertFalse(studio.owner_render_paused(self.data))
        new="c"*32;capture(self.db,self.data,new)
        self.db.execute("UPDATE renders SET status='queued',completed=0 WHERE id=?",(new,));self.db.commit()
        self.finish_capture(h,self.a)
        self.assertEqual(pipeline.coordinate(self.world,self.data),h)
        self.finish_capture(h,self.b)
        self.assertIsNone(pipeline.coordinate(self.world,self.data))
        j=self.trainer.read(self.train);self.assertEqual(j["status"],"queued");self.assertFalse(j["stopRequested"]);self.assertNotIn("mediaHandoff",j)
        self.assertEqual(self.db.execute("SELECT status FROM renders WHERE id=?",(new,)).fetchone()[0],"queued")
        self.assertEqual(len(self.jobs._records()),2)
        # Model-free receipt fixture verifies same job is eligible for another update.
        self.trainer.change(self.train,status="running",stepsCompleted=3)
        self.assertEqual(self.trainer.read(self.train)["stepsCompleted"],3)

    def test_cancel_and_failure_release_handoff(self):
        h=self.admit()
        self.db.execute("UPDATE renders SET status='cancelled' WHERE id=?",(self.a,))
        self.db.execute("UPDATE renders SET status='failed' WHERE id=?",(self.b,));self.db.commit()
        self.assertIsNone(pipeline.coordinate(self.world,self.data))
        self.assertEqual(self.trainer.read(self.train)["status"],"queued")
        self.assertFalse(self.jobs._records())

    def test_missed_boundary_waits_for_next_checkpoint(self):
        pipeline.coordinate(self.world,self.data)
        self.save(2)
        self.trainer.change(self.train,stepsCompleted=3)
        self.assertIsNone(pipeline.coordinate(self.world,self.data))
        j=self.trainer.read(self.train);self.assertEqual(j["mediaHandoff"]["target"],4);self.assertFalse(j["stopRequested"])
        self.save(4)
        pipeline.coordinate(self.world,self.data)
        self.assertEqual(self.trainer.read(self.train)["mediaHandoff"]["step"],4)

    def test_failed_transform_after_lighting_releases_handoff(self):
        h=self.admit()
        with self.world.lock,self.db:
            self.db.execute("UPDATE renders SET status='ready',completed=1 WHERE id=?",(self.a,))
            self.db.execute("UPDATE renders SET status='cancelled' WHERE id=?",(self.b,))
        self.assertTrue(pipeline.queue_ready(self.world,self.data,handoff=h))
        job=self.jobs.read(h["captures"][self.a])
        self.jobs.change(job["id"],status="failed",error="fixture failure")
        pipeline.record_failure(self.data,job,"fixture failure")
        self.assertIsNone(pipeline.coordinate(self.world,self.data))
        self.assertEqual(self.trainer.read(self.train)["status"],"queued")
        self.assertEqual(self.jobs.read(job["id"])["status"],"failed")

    def test_prioritized_caption_queue_yields_at_boundary_and_resumes(self):
        # No capture is necessary to request a checkpoint handoff.
        self.db.execute("UPDATE renders SET status='cancelled'");self.db.commit()
        root=self.data/"mflux-training"/"sources";root.mkdir(parents=True)
        def batch(uid,key,status,priority=False,current=None):
            p=root/uid;p.mkdir(exist_ok=True)
            atomic_json(p/"manifest.json",dict(id=uid,captionJob=dict(id=key,status=status,priority=priority,current=current)))
        first,second,paused="1"*32,"2"*32,"3"*32
        batch(first,"4"*32,"running",True,0)
        batch(second,"5"*32,"queued")
        batch(paused,"6"*32,"paused",True)
        # A deliberate renderer pause must not prevent caption priority.
        pipeline.coordinate(self.world,self.data,manual_pause=True)
        h=self.trainer.read(self.train)["mediaHandoff"]
        self.assertEqual(h["target"],2);self.assertEqual(h["captures"],{})
        self.assertEqual(h["captionBatches"],{first:"4"*32,second:"5"*32})
        self.assertFalse(self.trainer.read(self.train)["stopRequested"])
        self.save(2)
        pipeline.coordinate(self.world,self.data,manual_pause=True)
        self.assertTrue(self.trainer.read(self.train)["stopRequested"])
        self.trainer.change(self.train,status="stopped")
        h=pipeline.coordinate(self.world,self.data)
        self.assertTrue(studio.owner_render_paused(self.data,h))
        # First batch finishes; its priority flag is no longer active, but
        # all admitted work remains durable across a process restart.
        batch(first,"4"*32,"complete",True)
        self.trainer=Jobs(self.data)
        self.assertEqual(pipeline.coordinate(self.world,self.data,manual_pause=True),h)
        self.assertEqual(self.trainer.read(self.train)["status"],"stopped")
        batch(second,"5"*32,"complete")
        self.assertIsNone(pipeline.coordinate(self.world,self.data,manual_pause=True))
        self.assertEqual(self.trainer.read(self.train)["status"],"queued")
        self.assertNotIn("mediaHandoff",self.trainer.read(self.train))

    def test_disable_caption_priority_before_boundary_releases_reservation(self):
        self.db.execute("UPDATE renders SET status='cancelled'");self.db.commit()
        p=self.data/"mflux-training"/"sources"/("1"*32);p.mkdir(parents=True)
        j=dict(id="2"*32,status="queued",priority=True)
        atomic_json(p/"manifest.json",dict(captionJob=j))
        pipeline.coordinate(self.world,self.data)
        self.assertIn("mediaHandoff",self.trainer.read(self.train))
        j["priority"]=False;atomic_json(p/"manifest.json",dict(captionJob=j))
        pipeline.coordinate(self.world,self.data)
        self.assertNotIn("mediaHandoff",self.trainer.read(self.train))
        self.assertFalse(self.trainer.read(self.train)["stopRequested"])

    def test_manual_stop_does_not_resume(self):
        h=self.admit()
        self.trainer.stop_job(self.train)
        self.assertIsNone(pipeline.coordinate(self.world,self.data))
        j=self.trainer.read(self.train);self.assertNotIn("mediaHandoff",j);self.assertEqual(j["status"],"stopped");self.assertTrue(j["stopRequested"])

    def test_completed_training_clears_unadmitted_request(self):
        pipeline.coordinate(self.world,self.data)
        self.trainer.change(self.train,status="complete",stepsCompleted=6)
        self.assertIsNone(pipeline.coordinate(self.world,self.data))
        self.assertNotIn("mediaHandoff",self.trainer.read(self.train))

if __name__=="__main__":unittest.main()
