import json,sqlite3,tempfile,threading,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
import auto_media_pipeline as pipeline,camera_roll as roll
from photo_transform import PhotoJobs,publish
from test_photo_transform import capture

class CapturePipeline(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.data=Path(self.tmp.name);self.db=sqlite3.connect(self.data/'room.sqlite');self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)');self.db.execute('CREATE TABLE messages(id INTEGER PRIMARY KEY,photo TEXT)');roll.init(self.db)
        self.world=SimpleNamespace(db=self.db,lock=threading.RLock())
    def test_photo_final_preserves_ray_source_and_exact_phone_reference(self):
        pipeline.set_settings(self.db,dict(enabled=True,raySamples=4,useControls=False))
        src='a'*32;raw,ray=capture(self.db,self.data,src);self.db.commit()
        item=roll.items(self.db,src);key=item['autoPipelineJob']
        self.assertEqual(item['renderSamples'],4)
        self.assertFalse(roll.items(self.db,src)['phone'])
        with patch.object(PhotoJobs,'ensure_worker'):
            self.assertTrue(pipeline.queue_ready(self.world,self.data))
            jobs=PhotoJobs(self.data);job=jobs.read(key)
            self.assertEqual(job['sourceVariant'],'rendered')
            self.assertTrue(job['autoPipeline']);self.assertFalse(job['useControls'])
            self.assertEqual((jobs.folder(key)/'input.jpg').read_bytes(),ray)
            self.assertFalse(pipeline.queue_ready(self.world,self.data))
            self.assertEqual(len(jobs._records()),1)
            self.assertEqual(roll.resident_pending(self.db)[0]['status'],'final inference pending')
            with self.assertRaises(ValueError):roll.synced_filename(self.db,src)
            Image.new('RGB',(job['width'],job['height']),'green').save(jobs.folder(key)/'result.png')
            publish(jobs,job)
            self.assertEqual((roll.gallery(self.data)/(src+'.jpg')).read_bytes(),ray)
            self.assertTrue(roll.items(self.db,key)['pipelineFinal'])
            self.db.execute('INSERT INTO messages VALUES(?,?)',(1,src))
            self.assertEqual(roll.thread(self.db,[dict(id=1,photo=src)])[0]['mediaId'],key)
            with self.db:self.db.execute("UPDATE renders SET phone=1 WHERE id=?",(key,))
            self.assertEqual(roll.synced_filename(self.db,src),key+'.jpg')
            self.assertFalse(roll.resident_pending(self.db))
    def test_full_video_not_sample_and_partial_migration_preserves_frames(self):
        src='b'*32;other='c'*32;partial='d'*32
        for key in (src,other,partial):
            self.db.execute("INSERT INTO photos VALUES(?,?,?)",(key,b'poster','renderer'))
            roll.enqueue(self.db,key,1,dict(kind='video',lens='front',frames=96,fps=24,width=1080,height=1920,samples=12))
        self.db.execute("UPDATE renders SET completed=70 WHERE id=?",(partial,))
        pipeline.set_settings(self.db,dict(enabled=True,raySamples=4,useControls=False));pipeline.apply_pending(self.db)
        self.assertEqual(roll.items(self.db,src)['renderSamples'],4)
        self.assertEqual(roll.items(self.db,partial)['renderSamples'],12)
        self.assertEqual(roll.items(self.db,partial)['completed'],70)
        self.db.execute("UPDATE renders SET status='ready',completed=96 WHERE id=?",(src,));self.db.commit()
        roll.gallery(self.data).mkdir(exist_ok=True);(roll.gallery(self.data)/(src+'.mp4')).write_bytes(b'fixture clip')
        key=roll.items(self.db,src)['autoPipelineJob']
        with patch.object(PhotoJobs,'ensure_worker'):
            self.assertTrue(pipeline.queue_ready(self.world,self.data))
            jobs=PhotoJobs(self.data);j=jobs.read(key)
            self.assertEqual(j['frames'],96);self.assertFalse(j['sampleOneSecond'])
            self.assertFalse(j['useControls']);self.assertTrue(j['autoPipeline'])
            self.assertEqual((jobs.folder(key)/'original.mp4').read_bytes(),b'fixture clip')
            jobs.change(key,status='failed',error='fixture failure')
            pipeline.record_failure(self.data,j,'fixture failure')
            self.assertEqual(roll.items(self.db,src)['autoPipelineError'],'fixture failure')
            with self.db:self.assertTrue(pipeline.retry(self.db,self.data,src))
            new_key=roll.items(self.db,src)['autoPipelineJob'];self.assertNotEqual(new_key,key)
            self.assertEqual(jobs.read(key)['status'],'failed')
            self.assertNotIn('autoPipelineError',roll.items(self.db,src))
            with self.db:self.assertTrue(pipeline.retry(self.db,self.data,src))
            self.assertEqual(roll.items(self.db,src)['autoPipelineJob'],new_key)
            self.assertTrue(pipeline.queue_ready(self.world,self.data))
            self.assertEqual(jobs.read(new_key)['status'],'queued')
            self.assertEqual(jobs.read(new_key)['frames'],96)
            self.assertEqual((jobs.folder(new_key)/'original.mp4').read_bytes(),b'fixture clip')
            with self.db:roll.delete_capture(self.db,src)
            pipeline.stop_source(self.db,self.data,src)
            self.assertEqual(jobs.read(new_key)['status'],'stopped')
            self.assertEqual(jobs.read(key)['status'],'failed')

    def test_retry_after_shared_lora_change_uses_current_settings_and_keeps_old_attempt(self):
        from mflux_jobs import atomic_json
        pipeline.set_settings(self.db,dict(enabled=True,raySamples=4,useControls=False))
        src='e'*32;raw,ray=capture(self.db,self.data,src);self.db.commit()
        jobs=PhotoJobs(self.data);adapter='f'*32
        folder=jobs.external_loras.folder(adapter);folder.mkdir()
        (folder/'adapter.safetensors').write_bytes(b'fixture weights')
        atomic_json(folder/'manifest.json',dict(id=adapter,repo='owner/test',revision='abc',filename='style.safetensors',sha256='fixture',status='ready'))
        jobs.external_loras.save_settings(dict(importedLoras=[dict(id=adapter,scale=.6)],trainedAdapterWeight=1.3))
        old=roll.items(self.db,src)['autoPipelineJob']
        with patch.object(PhotoJobs,'ensure_worker'):
            self.assertTrue(pipeline.queue_ready(self.world,self.data))
            previous=jobs.read(old);self.assertEqual(previous['importedLoras'][0]['scale'],.6);self.assertEqual(previous['trainedAdapterWeight'],1.3)
            jobs.change(old,status='failed',error='incompatible fixture adapter')
            pipeline.record_failure(self.data,previous,'incompatible fixture adapter')
            jobs.external_loras.save_settings(dict(importedLoras=[],trainedAdapterWeight=.8))
            jobs.save_prompt(dict(text='Current neutral prompt',includeTrigger=False))
            with self.db:self.assertTrue(pipeline.retry(self.db,self.data,src))
            current=roll.items(self.db,src)['autoPipelineJob']
            self.assertNotEqual(current,old)
            self.assertTrue(pipeline.queue_ready(self.world,self.data))
            new=jobs.read(current);self.assertEqual(new['importedLoras'],[]);self.assertEqual(new['trainedAdapterWeight'],.8);self.assertEqual(jobs.read(old)['trainedAdapterWeight'],1.3)
            self.assertEqual(new['prompt'],'Current neutral prompt')
            self.assertEqual((jobs.folder(current)/'input.jpg').read_bytes(),ray)
            self.assertEqual(jobs.read(old)['status'],'failed')
            self.assertEqual(jobs.read(old)['importedLoras'][0]['id'],adapter)
            self.assertEqual(roll.items(self.db,src)['status'],'ready')
            self.assertEqual(roll.items(self.db,src)['renderSamples'],4)
            self.assertFalse(pipeline.queue_ready(self.world,self.data))
            Image.new('RGB',(new['width'],new['height']),'green').save(jobs.folder(current)/'result.png')
            publish(jobs,new)
            self.db.execute('INSERT INTO messages VALUES(?,?)',(1,src))
            self.assertEqual(roll.thread(self.db,[dict(id=1,photo=src)])[0]['mediaId'],current)
            with self.db:self.db.execute("UPDATE renders SET phone=1 WHERE id=?",(current,))
            self.assertEqual(roll.synced_filename(self.db,src),current+'.jpg')
            self.assertTrue(roll.items(self.db,current)['pipelineFinal'])

    def test_global_model_choice_pins_photo_and_video_and_survives_new_training(self):
        from mflux_jobs import Jobs,atomic_json
        import zipfile
        trainer=Jobs(self.data)
        def make_run(key,name,created,status,step=None):
            folder=trainer.jobs/key;folder.mkdir()
            atomic_json(folder/"manifest.json",dict(id=key,kind="train",created=created,status=status,trigger=name,modelName=name))
            if status=="complete":(folder/"adapter.safetensors").write_bytes(b"fixture")
            if step is not None:
                out=folder/"output"/"checkpoints";out.mkdir(parents=True)
                with zipfile.ZipFile(out/(f"{step:07d}_checkpoint.zip"),"w") as z:
                    z.writestr("checkpoint.json",json.dumps(dict(files=dict(lora_adapter="adapter.safetensors"))))
                    z.writestr("adapter.safetensors",b"fixture")
            return folder
        old,new="1"*32,"2"*32
        make_run(old,"old_trigger",1,"complete",54)
        make_run(new,"new_trigger",2,"running",90)
        pipeline.set_settings(self.db,dict(enabled=True,raySamples=8,useControls=False))
        jobs=PhotoJobs(self.data)
        self.assertEqual(jobs.external_loras.settings()["defaultModel"],"auto")
        self.assertEqual(pipeline.adapter_spec(self.data)["checkpointStep"],90)
        options=pipeline.model_choices(self.data)
        self.assertIn(old+":54",[x["value"] for x in options])
        self.assertIn(old+":final",[x["value"] for x in options])
        self.assertIn(new+":latest",[x["value"] for x in options])
        self.assertEqual(pipeline.adapter_spec(self.data,new+":latest")["checkpointStep"],90)
        jobs.external_loras.save_settings(dict(defaultModel=old+":final",trainedAdapterWeight=.7))
        self.assertEqual(PhotoJobs(self.data).external_loras.settings()["defaultModel"],old+":final")
        src="a"*32;capture(self.db,self.data,src);self.db.commit()
        with patch.object(PhotoJobs,"ensure_worker"):
            self.assertTrue(pipeline.queue_ready(self.world,self.data,handoff=dict(train=new,step=90,captures={src:roll.items(self.db,src)["autoPipelineJob"]})))
            photo=jobs.read(roll.items(self.db,src)["autoPipelineJob"])
            self.assertEqual(photo["lora"],old);self.assertEqual(photo["trigger"],"old_trigger")
            self.assertEqual(photo["trainedAdapterWeight"],.7)
            jobs.external_loras.save_settings(dict(defaultModel=old+":54"))
            vid="b"*32;self.db.execute("INSERT INTO photos VALUES(?,?,?)",(vid,b"poster","renderer"))
            roll.enqueue(self.db,vid,1,dict(kind="video",lens="front",frames=24,fps=24,width=1080,height=1920,samples=8))
            self.db.execute("UPDATE renders SET status='ready' WHERE id=?",(vid,));self.db.commit()
            (roll.gallery(self.data)/(vid+".mp4")).write_bytes(b"fixture")
            self.assertTrue(pipeline.queue_ready(self.world,self.data))
            video=jobs.read(roll.items(self.db,vid)["autoPipelineJob"])
            self.assertEqual(video["checkpointTrain"],old);self.assertEqual(video["checkpointTarget"],54)
            self.assertEqual(video["trigger"],"old_trigger");self.assertEqual(video["frames"],24)
            self.assertEqual(jobs.read(photo["id"])["lora"],old)
        with self.assertRaises(ValueError):jobs.external_loras.save_settings(dict(defaultModel=new+":999"))
        self.assertEqual(jobs.external_loras.settings()["defaultModel"],old+":54")
        jobs.external_loras.save_settings(dict(defaultModel="base"))
        self.assertEqual(pipeline.adapter_spec(self.data,"base"),{})
        jobs.external_loras.save_settings(dict(defaultModel=new+":latest"))
        self.assertEqual(pipeline.adapter_spec(self.data,new+":latest")["checkpointTrain"],new)
