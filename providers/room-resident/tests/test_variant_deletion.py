import json,sqlite3,tempfile,threading,unittest
from pathlib import Path
from types import SimpleNamespace
import camera_roll as roll
import video_transform

class VariantDeletion(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.data=Path(self.temp.name);self.root=roll.gallery(self.data);self.root.mkdir()
        self.db=sqlite3.connect(':memory:');self.db.row_factory=sqlite3.Row
        self.db.execute("CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)")
        self.db.execute("CREATE TABLE messages(photo TEXT)")
        roll.init(self.db)
        self.world=SimpleNamespace(db=self.db,lock=threading.RLock(),s={},persist=lambda:None,active_render_id=None)
    def add(self,key,kind='photo',status='ready',**extra):
        plan=dict(kind=kind,lens='rear',width=100,height=100,frames=2 if kind=='video' else 1,fps=24,**extra)
        self.db.execute("INSERT INTO photos VALUES(?,?,'fixture')",(key,b'original preview'))
        self.db.execute("INSERT INTO renders(id,created,recipe,status,completed) VALUES(?,0,?,?,?)",(key,json.dumps(plan),status,plan['frames'] if status=='ready' else 0))
        for suffix in ('.jpg' if kind=='photo' else '.mp4','.poster.jpg','.controls.zip','.raw.controls.zip'):
            (self.root/(key+suffix)).write_bytes(suffix.encode())
        (self.root/'.view-scenes').mkdir(exist_ok=True)
        (self.root/'.view-scenes'/(key+'.bin')).write_bytes(b'captured scene')
        return key
    def delete(self,key,variant):
        out=roll.delete_variant(self.db,key,variant);roll.cleanup_cancelled(self.world,self.data,key);return out
    def test_lighting_deletion_preserves_raw_and_independent_result(self):
        key=self.add('a'*32,autoPipelineJob='b'*32)
        derived=self.add('b'*32,variant='photorealistic',sourceCaptureId=key)
        self.assertEqual(self.delete(key,'rendered'),('rendered',True))
        item=roll.items(self.db,key)
        self.assertEqual(roll.variants(self.db,item),dict(raw=True,rendered=False,result=False))
        self.assertEqual(self.db.execute("SELECT image FROM photos WHERE id=?",(key,)).fetchone()[0],b'original preview')
        self.assertFalse((self.root/(key+'.jpg')).exists())
        self.assertTrue((self.root/(key+'.raw.controls.zip')).exists())
        self.assertTrue((self.root/'.view-scenes'/(key+'.bin')).exists())
        self.assertTrue((self.root/(derived+'.jpg')).exists())
        self.assertNotIn('autoPipelineJob',item)
        self.assertEqual(self.delete(key,None),('rendered',True))
        self.assertIsNotNone(roll.items(self.db,key))
        self.assertEqual(self.delete(key,'raw'),('raw',True))
        self.assertIsNone(roll.items(self.db,key))
        self.assertIsNotNone(roll.items(self.db,derived))
    def test_raw_deletion_preserves_lighting_and_its_controls(self):
        key=self.add('a'*32)
        self.assertEqual(self.delete(key,'raw'),('raw',True))
        self.assertEqual(roll.variants(self.db,roll.items(self.db,key)),dict(raw=False,rendered=True,result=False))
        self.assertIsNone(self.db.execute("SELECT image FROM photos WHERE id=?",(key,)).fetchone()[0])
        self.assertTrue((self.root/(key+'.jpg')).exists())
        self.assertTrue((self.root/(key+'.controls.zip')).exists())
        self.assertFalse((self.root/(key+'.raw.controls.zip')).exists())
    def test_active_lighting_deletion_does_not_erase_raw_dependencies(self):
        key=self.add('a'*32,status='rendering');self.world.active_render_id=key
        self.delete(key,'rendered')
        self.assertEqual(roll.items(self.db,key)['status'],'ready')
        self.assertTrue((self.root/(key+'.jpg')).exists())
        self.world.active_render_id=None
        roll.cleanup_cancelled(self.world,self.data,key)
        self.assertFalse((self.root/(key+'.jpg')).exists())
        self.assertTrue((self.root/'.view-scenes'/(key+'.bin')).exists())
    def test_video_variants_preserve_actual_recording_or_movie(self):
        kwargs=dict(kind='video',state={'clock':1},timeline=[{},{}])
        key=self.add('a'*32,**kwargs)
        self.delete(key,'rendered')
        item=roll.items(self.db,key)
        self.assertTrue(video_transform.options(self.data,item,self.db)['raw'])
        self.assertFalse(video_transform.options(self.data,item,self.db)['rendered'])
        self.assertFalse((self.root/(key+'.mp4')).exists())
        second=self.add('b'*32,**kwargs)
        self.delete(second,'raw')
        item=roll.items(self.db,second)
        self.assertFalse(video_transform.options(self.data,item,self.db)['raw'])
        self.assertTrue(video_transform.options(self.data,item,self.db)['rendered'])
        self.assertTrue((self.root/(second+'.mp4')).exists())
    def test_result_deletion_does_not_touch_its_source(self):
        key=self.add('a'*32)
        derived=self.add('b'*32,variant='photorealistic',sourceCaptureId=key)
        self.delete(derived,'result')
        self.assertIsNone(roll.items(self.db,derived))
        self.assertTrue((self.root/(key+'.jpg')).exists())
        self.assertTrue(roll.variants(self.db,roll.items(self.db,key))['raw'])
