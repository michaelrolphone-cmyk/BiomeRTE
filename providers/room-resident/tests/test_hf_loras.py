import json,sqlite3,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import hf_loras
import camera_roll as roll
from mflux_jobs import atomic_json
from photo_transform import PhotoJobs,render_result
from test_photo_transform import capture

class ImportedLoras(unittest.TestCase):
    def test_links_and_exact_file_selection(self):
        self.assertEqual(hf_loras.parse_link("https://huggingface.co/owner/repo/tree/main/folder"),("owner/repo","main",None,"folder/"))
        self.assertEqual(hf_loras.parse_link("https://huggingface.co/owner/repo/blob/main/a%20b.safetensors"),("owner/repo","main","a b.safetensors",""))
        for invalid in ("https://example.invalid/a/b","https://huggingface.co/a/b/blob/main/code.py","https://huggingface.co/a/b/resolve/main/../x.safetensors"):
            with self.assertRaises(ValueError):hf_loras.parse_link(invalid)
    def test_multiple_import_snapshots_and_engine_args(self):
        with tempfile.TemporaryDirectory() as tmp:
            data=Path(tmp);db=sqlite3.connect(data/"room.sqlite");db.row_factory=sqlite3.Row
            db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)");roll.init(db)
            source="a"*32;capture(db,data,source);db.commit()
            jobs=PhotoJobs(data);keys=["d"*32,"e"*32]
            for i,key in enumerate(keys):
                f=jobs.external_loras.folder(key);f.mkdir()
                (f/"adapter.safetensors").write_bytes(bytes([i]))
                atomic_json(f/"manifest.json",dict(id=key,repo="owner/test",revision="abc",filename=str(i)+".safetensors",sha256=str(i),status="ready"))
            chosen=[dict(id=keys[0],scale=.4),dict(id=keys[1],scale=1.2)]
            with patch.object(jobs,"ensure_worker"):
                jobs.external_loras.save_settings(dict(importedLoras=chosen,trainedAdapterWeight=1.25))
                self.assertEqual(PhotoJobs(data).external_loras.settings()["importedLoras"],chosen)
                spec=dict(requestId="b"*32,variant="rendered")
                job=jobs.queue_photo(db,source,spec);path=jobs.folder(job["id"])
                self.assertEqual([v["scale"] for v in job["importedLoras"]],[.4,1.2])
                self.assertEqual(jobs.queue_photo(db,source,spec)["id"],job["id"])
                with self.assertRaises(ValueError):jobs.queue_photo(db,source,dict(spec,importedLoras=[dict(id=keys[0],scale=.5)]))
                with patch("photo_transform.run_child") as child:
                    render_result(jobs,job)
                    argv=child.call_args.args[2]
                    self.assertEqual(argv[-6:],["--lora",str(path/"imported-loras"/(keys[0]+".safetensors")),"0.4","--lora",str(path/"imported-loras"/(keys[1]+".safetensors")),"1.2"])
                self.assertEqual(hf_loras.layers(path,job,"one.safetensors")[0],("one.safetensors",1.25))
                self.assertEqual(hf_loras.layers(path,{},"one.safetensors"),[("one.safetensors",1.)])
                self.assertEqual(hf_loras.layers(path,dict(trainedAdapterWeight=0),"one.safetensors"),[("one.safetensors",0)])
                self.assertEqual(job["trainedAdapterWeight"],1.25)
                checkpoint=dict(job,checkpointTrain="1"*32)
                for guided in (False,True):
                    with patch("photo_transform.run_child") as child, patch("photo_transform.control_weights_ready",return_value=True):
                        render_result(jobs,dict(checkpoint,useControls=guided))
                        argv=child.call_args.args[2]
                        self.assertIn(["--lora",str(path/"checkpoint-adapter.safetensors"),"1.25"],[argv[i:i+3] for i in range(len(argv)-2)])
                self.assertEqual((path/"imported-loras"/(keys[0]+".safetensors")).read_bytes(),b"\x00")
                vid="f"*32;db.execute("INSERT INTO photos VALUES(?,?,?)",(vid,b"poster","renderer"))
                roll.enqueue(db,vid,1,dict(kind="video",lens="front",frames=2,fps=24,width=1080,height=1920))
                db.execute("UPDATE renders SET status='ready' WHERE id=?",(vid,));db.commit()
                (roll.gallery(data)/(vid+".mp4")).write_bytes(b"fixture")
                video=PhotoJobs(data)
                with patch.object(video,"ensure_worker"):
                    video=video.queue_video(db,vid,dict(requestId="c"*32,variant="rendered",autoPipeline=True))
                self.assertEqual([v["scale"] for v in video["importedLoras"]],[.4,1.2])
                self.assertEqual(len(hf_loras.layers(jobs.folder(video["id"]),video)),2)
                self.assertEqual(hf_loras.layers(jobs.folder(video["id"]),video,"video.safetensors")[0],("video.safetensors",1.25))
                jobs.external_loras.save_settings(dict(trainedAdapterWeight=.75))
                self.assertEqual(jobs.external_loras.settings()["importedLoras"],chosen)
                self.assertEqual(jobs.queue_photo(db,source,spec)["trainedAdapterWeight"],1.25)
                self.assertEqual(jobs.queue_video(db,vid,dict(requestId="c"*32,variant="rendered",autoPipeline=True))["trainedAdapterWeight"],1.25)
                jobs.external_loras.save_settings(dict(importedLoras=[]))
                self.assertEqual(jobs.queue_photo(db,source,spec)["importedLoras"],job["importedLoras"])
                newer=jobs.queue_photo(db,source,dict(requestId="3"*32,variant="rendered"))
                self.assertEqual(newer["importedLoras"],[])
                self.assertEqual(newer["trainedAdapterWeight"],.75)
                for invalid in (None,True,"1",float("inf"),float("nan")):
                    with self.assertRaises(ValueError):jobs.external_loras.save_settings(dict(trainedAdapterWeight=invalid))
                override=jobs.queue_photo(db,source,dict(requestId="4"*32,variant="rendered",importedLoras=chosen))
                self.assertEqual(override["importedLoras"],job["importedLoras"])
            db.close()
