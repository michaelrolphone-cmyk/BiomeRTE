import io,json,sqlite3,tempfile,unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
import camera_roll as roll,training_caption,studio,video_transform,brain
from mflux_jobs import Stopped
from photo_transform import PhotoJobs,prepare_scene_description,publish
from test_photo_transform import capture

class SceneDescription(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.data=Path(self.tmp.name);self.db=sqlite3.connect(self.data/"room.sqlite");self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)");roll.init(self.db)
        self.jobs=PhotoJobs(self.data)
        self.source="a"*32;self.raw,self.ray=capture(self.db,self.data,self.source);self.db.commit()
        p=patch.object(PhotoJobs,"ensure_worker");p.start();self.addCleanup(p.stop)
        self.jobs.save_prompt(dict(text="Original base prompt",includeTrigger=True))

    def photo(self,key="b"*32,variant="rendered"):
        return self.jobs.queue_photo(self.db,self.source,dict(requestId=key,variant=variant))

    def test_caption_exact_ray_source_and_frozen_prompt_recovery(self):
        j=self.photo();self.assertTrue(j["describeScene"])
        j=self.jobs.change(j["id"],trigger="fixture")
        self.jobs.save_prompt(dict(text="Changed default while queued",includeTrigger=False))
        def describe(service,images,on_admitted):
            self.assertEqual(images,[self.ray]);on_admitted()
            self.assertEqual(self.jobs.read(j["id"])["stage"],"Qwen describing ray-traced source")
            return "A blue rectangular panel against a plain background."
        with patch.object(training_caption,"describe_scene",side_effect=describe) as call:
            result=prepare_scene_description(self.jobs,j)
            self.assertEqual(result["prompt"],"fixture, Original base prompt\n\nA blue rectangular panel against a plain background.")
            self.assertEqual(result["sceneDescription"],"A blue rectangular panel against a plain background.")
            self.assertEqual(call.call_count,1)
            # Simulate restart after description, before MFLUX.
            new=PhotoJobs(self.data)
            again=prepare_scene_description(new,new.read(j["id"]))
            self.assertEqual(again["prompt"],result["prompt"]);self.assertEqual(call.call_count,1)
        self.assertEqual(self.jobs.prompt_settings()["text"],"Changed default while queued")
        Image.new("RGB",(result["width"],result["height"]),"blue").save(self.jobs.folder(j["id"])/"result.png")
        publish(self.jobs,result)
        item=roll.items(self.db,j["id"])
        self.assertEqual(item["sceneDescription"],result["sceneDescription"]);self.assertEqual(item["generationPrompt"],result["prompt"])

    def test_raw_comparison_and_existing_receipts_unmodified(self):
        j=self.photo(variant="raw")
        with patch.object(training_caption,"describe_scene") as call:
            self.assertFalse(j["describeScene"]);self.assertEqual(prepare_scene_description(self.jobs,j),j)
            j=dict(self.photo("c"*32));j.pop("describeScene")
            self.assertEqual(prepare_scene_description(self.jobs,j),j)
            call.assert_not_called()

    def test_cancel_and_empty_caption_do_not_start_conversion(self):
        j=self.photo()
        def cancel(service,images,on_admitted):
            on_admitted();self.jobs.stop_job(j["id"]);return "A blue panel"
        with patch.object(training_caption,"describe_scene",side_effect=cancel),self.assertRaises(Stopped):
            prepare_scene_description(self.jobs,j)
        self.assertNotIn("sceneDescription",self.jobs.read(j["id"]))
        self.jobs.change(j["id"],status="stopped")
        j=self.photo("c"*32)
        with patch.object(training_caption,"describe_scene",return_value=" "),self.assertRaisesRegex(ValueError,"Scene description failed"):
            prepare_scene_description(self.jobs,j)
        self.assertNotIn("sceneDescription",self.jobs.read(j["id"]))

    def test_video_uses_one_caption_for_entire_exact_clip(self):
        source="e"*32;key="f"*32;frames=self.data/"frames";frames.mkdir()
        for i in range(5):Image.new("RGB",(64,96),(20+i*40,40,60)).save(frames/f"{i:06d}.png")
        plan=dict(kind="video",lens="front",frames=5,fps=24,width=64,height=96)
        self.db.execute("INSERT INTO photos VALUES(?,?,?)",(source,b"poster","renderer"))
        roll.enqueue(self.db,source,2,plan);self.db.execute("UPDATE renders SET status='ready',completed=5 WHERE id=?",(source,));self.db.commit()
        master,poster=studio.encode(frames,plan);master.replace(roll.gallery(self.data)/(source+".mp4"))
        j=self.jobs.queue_video(self.db,source,dict(requestId=key,variant="rendered"))
        def describe(service,images,on_admitted):
            path=self.jobs.folder(key)/"source"
            self.assertEqual(images,[(path/f"{i:06d}.png").read_bytes() for i in (0,2,4)])
            self.assertEqual(len(list(path.glob("??????.png"))),5)
            on_admitted();return "A colored panel changes brightness."
        with patch.object(training_caption,"describe_scene",side_effect=describe) as call:
            result=prepare_scene_description(self.jobs,j)
            self.assertEqual(call.call_count,1)
            self.assertEqual(result["frames"],5);self.assertEqual(result["startFrame"],0)
            self.assertEqual(result["prompt"],"Original base prompt\n\nA colored panel changes brightness.")
            prepare_scene_description(self.jobs,self.jobs.read(key));self.assertEqual(call.call_count,1)

    def test_scene_model_wire_one_request_multiple_images(self):
        seen=[]
        class Local:
            def open(self,req,timeout=None):
                seen.append(json.loads(req.data))
                return nullcontext(io.StringIO(json.dumps({"choices":[{"message":{"content":"A blue panel"},"finish_reason":"stop"}]})))
        with patch.object(brain,"model_access",return_value=(nullcontext("fixture"),{})),patch.object(brain,"LOCAL",Local()):
            text=training_caption.describe_scene(SimpleNamespace(data=self.data),[self.ray,self.raw])
        self.assertEqual(text,"A blue panel");self.assertEqual(len(seen),1)
        self.assertEqual(len(seen[0]["messages"][1]["content"]),3)
        self.assertEqual(seen[0]["messages"][1]["content"][1]["type"],"image_url")
        self.assertIn("real photograph",seen[0]["messages"][0]["content"])
        self.assertIn("common appearance",seen[0]["messages"][0]["content"])
        self.assertEqual(seen[0]["thinking_budget_tokens"],0)

if __name__=="__main__":unittest.main()
