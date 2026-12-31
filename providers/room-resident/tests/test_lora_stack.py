import json,sqlite3,tempfile,unittest,tarfile
from pathlib import Path
from unittest.mock import patch
import camera_roll as roll
import hf_loras,remote_video
from mflux_jobs import Jobs,atomic_json
from photo_transform import PhotoJobs,render_result,worker
from test_photo_transform import capture

class OrderedAdapterStack(unittest.TestCase):
    def test_trained_and_imported_order_strength_sealed_receipt_and_cuda_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            data=Path(tmp);db=sqlite3.connect(data/"room.sqlite");db.row_factory=sqlite3.Row
            db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)");roll.init(db)
            photo="a"*32;capture(db,data,photo);db.commit()
            trainer=Jobs(data);runids=["b"*32,"c"*32,"d"*32]
            for i,k in enumerate(runids):
                f=trainer.jobs/k;f.mkdir(parents=True)
                atomic_json(f/"manifest.json",dict(id=k,kind="train",status="complete",trigger=("face","hands","disabled")[i]))
                (f/"adapter.safetensors").write_bytes(bytes([i+1]))
            jobs=PhotoJobs(data);imported="e"*32;f=jobs.external_loras.folder(imported);f.mkdir()
            atomic_json(f/"manifest.json",dict(id=imported,repo="owner/test",revision="abc",filename="style.safetensors",sha256="fixture",status="ready"));(f/"adapter.safetensors").write_bytes(b"style")
            stack=[dict(kind="imported",id=imported,scale=.3),dict(kind="trained",model=runids[1]+":final",scale=.65),dict(kind="primary",scale=1.2),dict(kind="trained",model=runids[2]+":final",scale=1,enabled=False)]
            settings=jobs.external_loras.save_settings(dict(defaultModel=runids[0]+":final",adapterStack=stack))
            self.assertEqual([x["kind"] for x in settings["adapterStack"]],["imported","trained","primary","trained"])
            self.assertEqual(settings["importedLoras"],[dict(id=imported,scale=.3)])
            self.assertEqual(settings["trainedAdapterWeight"],1.2)
            with patch.object(jobs,"ensure_worker"):
                spec=dict(requestId="1"*32,lora=runids[0],variant="rendered")
                job=jobs.queue_photo(db,photo,spec);folder=jobs.folder(job["id"])
                self.assertEqual(job["trigger"],"hands, face")
                self.assertEqual(job["status"],"queued")
                self.assertEqual(json.loads((folder/"manifest.json").read_text())["status"],"awaiting-worker")
                legacy=Jobs(data);legacy.jobs=jobs.jobs
                self.assertEqual(legacy.read(job["id"])["status"],"awaiting-worker")
                self.assertEqual([x["kind"] for x in job["adapterStack"]],["imported","trained","primary"])
                layers=hf_loras.layers(folder,job,folder/"production-primary.safetensors")
                self.assertEqual([x[1] for x in layers],[.3,.65,1.2]);self.assertEqual([Path(x[0]).read_bytes() for x in layers],[b"style",bytes([2]),bytes([1])])
                with patch("photo_transform.run_child") as child:
                    render_result(jobs,job);argv=child.call_args.args[2];self.assertEqual(argv[-9:],sum((["--lora",str(f),str(s)] for f,s in layers),[]))
                vid="f"*32;db.execute("INSERT INTO photos VALUES(?,?,?)",(vid,b"poster","renderer"))
                roll.enqueue(db,vid,1,dict(kind="video",lens="front",frames=2,fps=24,width=1080,height=1920))
                db.execute("UPDATE renders SET status='ready' WHERE id=?",(vid,));db.commit();(roll.gallery(data)/(vid+".mp4")).write_bytes(b"fixture")
                v=jobs.queue_video(db,vid,dict(requestId="2"*32,lora=runids[0],variant="rendered",videoBackend="rented-cuda"))
                vf=jobs.folder(v["id"]);source=vf/"source";source.mkdir()
                for i in range(v["frames"]):(source/f"{i:06d}.png").write_bytes(b"fixture")
                for engine in ("rented-cuda","rented-wan"):
                    archive=vf/(engine+".tar");remote_video.build_bundle(vf,dict(v,videoBackend=engine),trainer.adapter(runids[0]),archive,lambda:None)
                    with tarfile.open(archive) as tar:
                        doc=json.load(tar.extractfile("manifest.json"));names=tar.getnames()
                        if engine=="rented-cuda":
                            self.assertEqual([x["kind"] for x in doc["adapterStack"]],["imported","trained","primary"])
                            self.assertIn("trained-loras/"+v["adapterStack"][1]["file"],names)
                        else:
                            self.assertNotIn("adapterStack",doc);self.assertFalse(any(x.startswith("trained-loras/") for x in names))
                jobs.external_loras.save_settings(dict(adapterStack=[dict(kind="primary",scale=.9),dict(kind="trained",model=runids[1]+":final",scale=.2)]))
                self.assertEqual(jobs.queue_photo(db,photo,spec)["adapterStack"],job["adapterStack"])
                self.assertEqual(jobs.queue_video(db,vid,dict(requestId="2"*32,lora=runids[0],variant="rendered",videoBackend="rented-cuda"))["adapterStack"],v["adapterStack"])
                fresh=jobs.queue_photo(db,photo,dict(spec,requestId="3"*32))
                self.assertEqual([x["scale"] for x in fresh["adapterStack"]],[.9,.2])
                self.assertEqual(hf_loras.layers(folder,job,folder/"production-primary.safetensors"),layers)
                self.assertEqual(jobs.stop_job(fresh["id"])["status"],"stopped")
                # Only the compatible worker claims internally staged work.
                pending=jobs.queue_photo(db,photo,dict(requestId="4"*32,variant="rendered"))
                jobs.stop_job(job["id"]);jobs.stop_job(v["id"])
                def inspect_claim(jobs_arg,job_arg,**kwargs):
                    self.assertEqual(job_arg["id"],pending["id"])
                    self.assertEqual(json.loads((jobs_arg.folder(job_arg["id"])/"manifest.json").read_text())["status"],"queued")
                    raise ValueError("fixture completed worker admission")
                with patch("photo_transform.prepare_scene_description",side_effect=inspect_claim):
                    worker(data)
                self.assertEqual(jobs.read(pending["id"])["error"],"ValueError: fixture completed worker admission")
            db.close()

    def test_exact_unified_config_preserves_independent_rows_and_disabled_primary(self):
        from types import SimpleNamespace
        import threading,auto_media_pipeline as pipeline
        with tempfile.TemporaryDirectory() as tmp:
            data=Path(tmp);db=sqlite3.connect(data/"room.sqlite");db.row_factory=sqlite3.Row
            db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)");roll.init(db)
            pipeline.set_settings(db,dict(enabled=True,raySamples=4,useControls=False))
            trainer=Jobs(data);models=["b"*32,"c"*32]
            for i,key in enumerate(models):
                f=trainer.jobs/key;f.mkdir(parents=True)
                atomic_json(f/"manifest.json",dict(id=key,kind="train",status="complete",trigger=["form","face"][i],created=i))
                (f/"adapter.safetensors").write_bytes(bytes([i+1]))
            jobs=PhotoJobs(data);imported="e"*32;f=jobs.external_loras.folder(imported);f.mkdir()
            atomic_json(f/"manifest.json",dict(id=imported,repo="owner/test",revision="abc",filename="style.safetensors",sha256="fixture",status="ready"))
            (f/"adapter.safetensors").write_bytes(b"style")
            stack=[dict(kind="trained",model=models[0]+":final",scale=.5),
                   dict(kind="imported",id=imported,scale=.2,trigger="style_word"),
                   dict(kind="primary",scale=.8,enabled=False),
                   dict(kind="imported",id=imported,scale=.3,enabled=False,trigger="never_in_prompt"),
                   dict(kind="trained",model=models[1]+":final",scale=1),
                   dict(kind="imported",id=imported,scale=.4,trigger="form")]
            config=jobs.external_loras.save_settings(dict(defaultModel=models[1]+":final",adapterStack=stack))
            self.assertFalse(hf_loras.primary_enabled(config))
            src="a"*32;capture(db,data,src);db.commit()
            world=SimpleNamespace(db=db,lock=threading.RLock())
            with patch.object(PhotoJobs,"ensure_worker"):
                self.assertTrue(pipeline.queue_ready(world,data))
                j=jobs.read(roll.items(db,src)["autoPipelineJob"]);folder=jobs.folder(j["id"])
                self.assertIsNone(j["lora"])
                self.assertEqual(j["trigger"],"form, style_word, face")
                self.assertEqual(j["triggerPrefix"],"form, style_word, face")
                self.assertEqual(j["prompt"],j["triggerPrefix"]+", "+j["promptText"])
                self.assertEqual([r["kind"] for r in j["adapterStack"]],["trained","imported","trained","imported"])
                layers=hf_loras.layers(folder,j)
                self.assertEqual([scale for _,scale in layers],[.5,.2,1,.4])
                self.assertEqual([Path(file).read_bytes() for file,_ in layers],[b"\x01",b"style",b"\x02",b"style"])
                self.assertEqual(jobs.queue_photo(db,src,dict(requestId=j["id"],variant="rendered",autoPipeline=True))["adapterStack"],j["adapterStack"])
                vid="d"*32;db.execute("INSERT INTO photos VALUES(?,?,?)",(vid,b"poster","renderer"))
                roll.enqueue(db,vid,1,dict(kind="video",lens="front",frames=2,fps=24,width=1080,height=1920))
                db.execute("UPDATE renders SET status='ready' WHERE id=?",(vid,));db.commit()
                (roll.gallery(data)/(vid+".mp4")).write_bytes(b"fixture")
                v=jobs.queue_video(db,vid,dict(requestId="7"*32,variant="rendered",videoBackend="rented-cuda"),owner_settings=config)
                self.assertEqual(v["triggerPrefix"],j["triggerPrefix"])
                vf=jobs.folder(v["id"]);source=vf/"source";source.mkdir()
                for i in range(v["frames"]):(source/f"{i:06d}.png").write_bytes(b"fixture")
                archive=vf/"cuda.tar";remote_video.build_bundle(vf,v,None,archive,lambda:None)
                with tarfile.open(archive) as tar:
                    manifest=json.load(tar.extractfile("manifest.json"))
                    self.assertEqual(manifest["triggerPrefix"],j["triggerPrefix"])
                    self.assertTrue(manifest["prompt"].startswith(j["triggerPrefix"]+", "))
                from production_video import appearance_settings
                settings=appearance_settings(vf,v,None,"fixture-sha","fixture-frame-sha")
                self.assertTrue(settings["prompt"].startswith(j["triggerPrefix"]+", "))
                self.assertEqual([row["scale"] for row in settings["adapterLayers"]],[.5,.2,1,.4])
                # One atomic owner snapshot survives a simultaneous configuration save.
                jobs.external_loras.save_settings(dict(adapterStack=[]))
                latest=jobs.queue_photo(db,src,dict(requestId="5"*32,variant="rendered"),owner_settings=config)
                self.assertEqual(latest["adapterStack"],j["adapterStack"])
                self.assertEqual(latest["triggerPrefix"],j["triggerPrefix"])
                empty=jobs.queue_photo(db,src,dict(requestId="6"*32,variant="rendered"))
                self.assertEqual(empty["adapterStack"],[])
                self.assertEqual(empty["triggerPrefix"],"")
                self.assertEqual(jobs.read(j["id"])["adapterStack"],j["adapterStack"])
            db.close()


    def test_manual_job_stack_is_independent_and_retries_original_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            data=Path(tmp);db=sqlite3.connect(data/"room.sqlite");db.row_factory=sqlite3.Row
            db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)");roll.init(db)
            uid="a"*32;capture(db,data,uid);db.commit()
            trainer=Jobs(data);models=["b"*32,"c"*32]
            for i,key in enumerate(models):
                f=trainer.jobs/key;f.mkdir(parents=True)
                atomic_json(f/"manifest.json",dict(id=key,kind="train",status="complete",trigger=["form","face"][i],created=i))
                (f/"adapter.safetensors").write_bytes(bytes([i+1]))
            jobs=PhotoJobs(data);imported="e"*32;f=jobs.external_loras.folder(imported);f.mkdir()
            atomic_json(f/"manifest.json",dict(id=imported,repo="owner/test",revision="abc",filename="style.safetensors",sha256="fixture",status="ready"))
            (f/"adapter.safetensors").write_bytes(b"style")
            settings=jobs.external_loras.save_settings(dict(defaultModel=models[1]+":final",adapterStack=[dict(kind="primary",scale=.8)]))
            with patch.object(jobs,"ensure_worker"):
                default=jobs.manual_transform(db,uid,dict(requestId="1"*32,variant="rendered",stackMode="global"))
                self.assertEqual(default["lora"],models[1]);self.assertEqual(default["triggerPrefix"],"face")
                rows=[dict(kind="trained",model=models[0]+":final",scale=.5,enabled=True),dict(kind="imported",id=imported,scale=0,trigger="style",enabled=True),dict(kind="primary",scale=1,enabled=False)]
                spec=dict(requestId="2"*32,variant="rendered",stackMode="override",adapterStack=rows)
                j=jobs.manual_transform(db,uid,spec);folder=jobs.folder(j["id"])
                self.assertEqual(j["triggerPrefix"],"form, style");self.assertIsNone(j["lora"])
                self.assertEqual([(Path(f).read_bytes(),w) for f,w in hf_loras.layers(folder,j)],[(b"\x01",.5),(b"style",0)])
                self.assertEqual(jobs.external_loras.settings(),settings)
                jobs.external_loras.save_settings(dict(defaultModel=models[0]+":final"))
                self.assertEqual(jobs.manual_transform(db,uid,spec)["adapterStack"],j["adapterStack"])
                with self.assertRaisesRegex(ValueError,"receipt conflict"):jobs.manual_transform(db,uid,dict(spec,adapterStack=[]))
                self.assertEqual(jobs.manual_transform(db,uid,dict(requestId="1"*32,variant="rendered",stackMode="global"))["lora"],models[1])
                fresh=jobs.manual_transform(db,uid,dict(requestId="3"*32,variant="raw",stackMode="override",adapterStack=[]))
                self.assertEqual(fresh["adapterStack"],[]);self.assertEqual(fresh["triggerPrefix"],"")
            db.close()

    def test_ordered_trigger_prefix_is_exact_deduplicated_and_opt_out_unchanged(self):
        from photo_transform import effective_prompt
        stack=[dict(kind="trained",scale=.5,trigger="form"),
               dict(kind="primary",scale=1),
               dict(kind="imported",scale=1,trigger="style"),
               dict(kind="trained",scale=.4,trigger="form"),
               dict(kind="trained",scale=0,trigger="zero")]
        prefix=hf_loras.combined_trigger("face",stack)
        self.assertEqual(prefix,"form, face, style, zero")
        body="Original wording.\n\nObserved neutral scene."
        self.assertEqual(effective_prompt(body,prefix,True),"form, face, style, zero, "+body)
        self.assertEqual(effective_prompt(body,prefix,False),body)
        self.assertEqual(hf_loras.combined_trigger("unused",[]),"")
        self.assertTrue(hf_loras.primary_enabled(dict(adapterStack=[dict(kind="primary",enabled=True,scale=0)])))
