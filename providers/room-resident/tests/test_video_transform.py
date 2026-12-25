import io,json,sqlite3,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from PIL import Image
import numpy as np
import camera_roll as roll
import capture_control
import studio
import video_transform as video
from photo_transform import PhotoJobs

class ClipTests(unittest.TestCase):
    def test_raw_replay_exact_interval(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);folder=p/"source"
            plan=dict(kind="video",lens="front",frames=3,fps=24,width=64,height=96,controlData="union-v1",portraitDigest=None,models=[],
                state=dict(x=.24,z=.32,yaw=.1,phoneHeld=True,posture="standing",clock=23.4,outfit="rose",hour=14,lamp=True,room=dict(daylight=0,ceiling=35)),
                timeline=[dict(set={},remove=[]),dict(set=dict(clock=23.44),remove=[]),dict(set=dict(clock=23.48,yaw=.2),remove=[])])
            archive=video.raw_frames(p,plan,folder,1,2,64,96,lambda:False)
            self.assertEqual(sorted(x.name for x in folder.glob("*.png")),["000000.png","000001.png"])
            with zipfile.ZipFile(archive) as z:
                meta=json.loads(z.read("manifest.json"));self.assertEqual((meta["frames"],meta["fps"]),(2,24))
                for i in range(2):
                    pose=json.loads(z.read(f"pose/{i:06d}.json"))
                    self.assertEqual(pose["frame"],i);self.assertTrue(pose["joints"])
                    a=np.array(Image.open(io.BytesIO(z.read(f"depth-mm/{i:06d}.png"))));self.assertTrue(a.any())
                self.assertNotEqual(z.read("pose/000000.json"),z.read("pose/000001.json"))

    def test_legacy_shutter_recipe_replays_same_clock_interval(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);folder=p/"source"
            plan=dict(kind="video",lens="front",frames=3,fps=24,width=64,height=96,controlData="union-v1",portraitDigest=None,models=[],
                state=dict(x=.24,z=.32,yaw=.1,phoneHeld=True,posture="standing",clock=23.4,outfit="rose",hour=14,lamp=True,room=dict(daylight=0,ceiling=35)))
            db=sqlite3.connect(p/"room.sqlite");db.row_factory=sqlite3.Row
            db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)");roll.init(db)
            key="a"*32;db.execute("INSERT INTO photos VALUES(?,?,?)",(key,b"poster","renderer"));roll.enqueue(db,key,1,plan)
            self.assertTrue(video.options(p,roll.items(db,key),db)["raw"])
            archive=video.raw_frames(p,plan,folder,1,2,64,96,lambda:False)
            with zipfile.ZipFile(archive) as z:self.assertEqual(json.loads(z.read("manifest.json"))["frames"],2)

    def test_raw_rgb_transport_does_not_require_pose_or_depth(self):
        import base64,threading,urllib.request as u
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);plan=dict(rawStart=0,rawEnd=1,frames=1,width=32,height=48,controlData=None)
            f=io.BytesIO();Image.new("RGB",(32,48),"blue").save(f,format="JPEG")
            payload=json.dumps(dict(jpeg=base64.b64encode(f.getvalue()).decode())).encode()
            with studio.feed(p,plan,p,handler=video.RawFeed) as channel:
                req=u.Request(f"http://127.0.0.1:{channel.server_port}/frame/0",data=payload,headers={"Authorization":"Bearer "+channel.key},method="POST")
                self.assertEqual(u.urlopen(req,timeout=5).status,204)
            self.assertTrue((p/"000000.png").is_file());self.assertFalse((p/"controls").exists())

    def test_sample_and_full_rgb_jobs_preserve_source_and_avoid_controlnet(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);db=sqlite3.connect(p/"room.sqlite");db.row_factory=sqlite3.Row
            db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)");roll.init(db)
            source="f"*32;db.execute("INSERT INTO photos VALUES(?,?,?)",(source,b"poster","renderer"))
            roll.enqueue(db,source,1,dict(kind="video",lens="front",frames=96,fps=24,width=1080,height=1920))
            db.execute("UPDATE renders SET status='ready'");db.commit()
            roll.gallery(p).mkdir(exist_ok=True);(roll.gallery(p)/(source+".mp4")).write_bytes(b"fixture video")
            jobs=PhotoJobs(p);opts=jobs.video_options(db,roll.items(db,source));self.assertTrue(opts["rendered"]);self.assertFalse(opts["renderedControls"])
            jobs.save_prompt(dict(text="Initial neutral video default",includeTrigger=True))
            with patch.object(jobs,"ensure_worker"):
                sample=jobs.queue_video(db,source,dict(requestId="d"*32,variant="rendered",sampleOneSecond=True))
                jobs.save_prompt(dict(text="Updated neutral video default",includeTrigger=False))
                full=jobs.queue_video(db,source,dict(requestId="e"*32,variant="rendered"))
                repeat=jobs.queue_video(db,source,dict(requestId="d"*32,variant="rendered",sampleOneSecond=True))
            self.assertEqual(sample["promptText"],"Initial neutral video default")
            self.assertEqual(repeat["promptText"],sample["promptText"])
            self.assertEqual(full["promptText"],"Updated neutral video default")
            self.assertFalse(full["includeTrigger"])
            self.assertEqual((sample["frames"],full["frames"]),(24,96));self.assertFalse(sample["useControls"]);self.assertFalse(full["useControls"])
            self.assertTrue((jobs.folder(sample["id"])/"original.mp4").exists())
            self.assertFalse((jobs.folder(full["id"])/"original.controls.zip").exists());db.close()

    def test_rendered_interval_snapshot_and_publish(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);source="a"*32;key="b"*32;db=sqlite3.connect(p/"room.sqlite");db.row_factory=sqlite3.Row
            db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)");roll.init(db)
            plan=dict(kind="video",lens="front",frames=4,fps=24,width=64,height=96,controlData="union-v1")
            db.execute("INSERT INTO photos VALUES(?,?,?)",(source,b"poster","renderer"))
            roll.enqueue(db,source,1,plan);db.execute("UPDATE renders SET status='ready'");db.commit()
            frames=p/"frames";frames.mkdir();controls=frames/"controls"
            for i in range(4):
                Image.new("RGB",(64,96),(40+i*40,80,100)).save(frames/f"{i:06d}.png")
                pt=dict(world=[0,0,2],pixel=[32,i+30],inFrame=True,distanceMetres=2)
                capture_control.write_frame(controls,i,dict(index=i,camera=dict(far=40),pose={"Head":pt}),np.full((96,64),2.+i*.1),64,96)
            master,poster=studio.encode(frames,plan)
            roll.gallery(p).mkdir(exist_ok=True);master.replace(roll.gallery(p)/(source+".mp4"))
            item=roll.items(db,source);capture_control.bundle(controls,plan,roll.control_path(p,item))
            jobs=PhotoJobs(p)
            self.assertEqual(jobs.video_options(db,item)["rendered"],True)
            with patch.object(jobs,"ensure_worker"):
                j=jobs.queue_video(db,source,dict(requestId=key,variant="rendered",useControls=True))
            self.assertEqual(j["totalSteps"],4)
            with patch.object(jobs,"ensure_worker"):
                rgb=jobs.queue_video(db,source,dict(requestId="c"*32,variant="rendered",sampleOneSecond=True))
            self.assertFalse(rgb["useControls"]);self.assertTrue(rgb["sampleOneSecond"]);self.assertEqual(rgb["frames"],4)
            self.assertFalse((jobs.folder(rgb["id"])/"original.controls.zip").exists())
            video.prepare(jobs,rgb);self.assertFalse((jobs.folder(rgb["id"])/"source/000000.pose.png").exists())
            video.prepare(jobs,j);folder=jobs.folder(key)/"source"
            self.assertEqual(sorted(x.name for x in folder.glob("??????.png")),["000000.png","000001.png","000002.png","000003.png"])
            with zipfile.ZipFile(roll.control_path(p,item)) as z:
                self.assertEqual((folder/"000000.pose.png").read_bytes(),z.read("pose/000000.png"))
                self.assertEqual((folder/"000001.depth.png").read_bytes(),z.read("depth/000001.png"))
            generated=jobs.folder(key)/"generated";generated.mkdir()
            for i in range(4):Image.open(folder/f"{i:06d}.png").resize((j["width"],j["height"])).save(generated/f"{i:06d}.png")
            studio.encode(generated,dict(frames=4,fps=24,width=j["width"],height=j["height"]))
            video.publish(jobs,j)
            result=roll.items(db,key);self.assertEqual(result["sourceCaptureId"],source);self.assertEqual(result["controlsUsed"],["depth","pose"])
            self.assertTrue(roll.path(p,result).exists());self.assertTrue(roll.path(p,item).exists())
            db.close()

if __name__=="__main__":unittest.main()
