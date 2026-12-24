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
            self.assertEqual(jobs.read(key)['status'],'queued')
            self.assertNotIn('autoPipelineError',roll.items(self.db,src))
            with self.db:roll.delete_capture(self.db,src)
            pipeline.stop_source(self.db,self.data,src)
            self.assertEqual(jobs.read(key)['status'],'stopped')
