import io,json,tempfile,threading,time,unittest
from pathlib import Path
from PIL import Image
from training_media import TrainingLibrary
class CaptionSelection(unittest.TestCase):
    def test_selection_and_manual_edit(self):
        with tempfile.TemporaryDirectory() as root:
            started=threading.Event();finish=threading.Event();calls=[]
            def caption(image,context):
                calls.append((Image.open(io.BytesIO(image)).size,context))
                started.set();finish.wait(5);return 'machine caption'
            lib=TrainingLibrary(Path(root),caption)
            key='a'*32;path=lib.sources/key;path.mkdir();(path/'frames').mkdir()
            for i in range(4):
                im=Image.new('RGB',(50+i,30),'red');im.save(path/'frames'/f'{i}.jpg')
            lib._write(path,dict(id=key,status='ready',frames=[dict(index=i,selected=i!=3,caption='manual' if i==2 else '',rotation=0) for i in range(4)]))
            self.assertEqual(lib.context(key,{'context':'The red object is a reference target.'})['context'],'The red object is a reference target.')
            job=lib.describe(key)
            self.assertEqual(job['total'],2);self.assertTrue(started.wait(5))
            lib.edit(key,0,dict(rotation=90));lib.edit(key,1,dict(selected=False))
            finish.set()
            for _ in range(100):
                record=lib._read(path)
                if record['captionJob']['status']=='complete':break
                time.sleep(.02)
            self.assertEqual(record['captionJob']['skipped'],2);self.assertEqual(calls,[((50,30),'The red object is a reference target.')])
            self.assertEqual(record['frames'][2]['caption'],'manual')
            self.assertEqual(record['frames'][3]['caption'],'')
            lib.context(key,{'context':'Revised scene context.'})
            lib.describe(key)
            for _ in range(100):
                record=lib._read(path)
                if record['captionJob']['status']=='complete':break
                time.sleep(.02)
            self.assertEqual(record['captionJob']['completed'],1)
            self.assertEqual(record['frames'][0]['caption'],'machine caption')
            self.assertEqual(calls,[((50,30),'The red object is a reference target.'),((30,50),'Revised scene context.')])

    def test_pause_deselect_and_resume_cleared(self):
        with tempfile.TemporaryDirectory() as root:
            entered=threading.Event();released=threading.Event();calls=[]
            def caption(image,context):
                calls.append((Image.open(io.BytesIO(image)).size,context));entered.set();released.wait(5);return 'new description'
            lib=TrainingLibrary(Path(root),caption);key='b'*32;path=lib.sources/key;path.mkdir();(path/'frames').mkdir()
            for i in range(4):Image.new('RGB',(50+i,30),'red').save(path/'frames'/f'{i}.jpg')
            lib._write(path,dict(id=key,status='ready',frames=[dict(index=i,selected=True,caption='keep' if i==3 else '',rotation=0) for i in range(4)]))
            lib.describe(key);self.assertTrue(entered.wait(5))
            self.assertTrue(lib.caption_priority(key,{'enabled':True})['priority']);self.assertTrue(lib.priority.is_set())
            job=lib.caption_control(key,{'paused':True});self.assertEqual(job['status'],'paused');self.assertTrue(lib.priority.is_set())
            lib.edit(key,1,dict(selected=False));job=lib._read(path)['captionJob'];self.assertEqual([x['index'] for x in job['pending']],[0,2]);self.assertEqual(job['skipped'],1)
            # Deselect the current image: the active result must never be saved.
            lib.edit(key,0,dict(selected=False));released.set()
            for _ in range(100):
                record=lib._read(path)
                if 'current' not in record['captionJob']:break
                time.sleep(.02)
            self.assertEqual(record['captionJob']['status'],'paused');self.assertEqual(record['captionJob']['skipped'],2);self.assertFalse(lib.priority.is_set())
            self.assertEqual(record['frames'][0]['caption'],'');self.assertEqual(len(calls),1)
            lib.context(key,{'context':'Updated scene'});lib.edit(key,3,dict(caption=''))
            job=lib.caption_control(key,{'paused':False});self.assertEqual([x['index'] for x in job['pending']],[2,3])
            for _ in range(100):
                record=lib._read(path)
                if record['captionJob']['status']=='complete':break
                time.sleep(.02)
            self.assertFalse(lib.priority.is_set());self.assertEqual(record['captionJob']['completed'],2);self.assertEqual(record['frames'][2]['caption'],'new description');self.assertEqual(record['frames'][3]['caption'],'new description')
            self.assertEqual(calls,[((50,30),''),((52,30),'Updated scene'),((53,30),'Updated scene')])

    def test_context_is_background_in_model_wire(self):
        import brain,training_caption
        from types import SimpleNamespace
        from contextlib import nullcontext
        from unittest.mock import patch
        seen=[]
        class Local:
            def open(self,req,timeout=None):
                seen.append(json.loads(req.data))
                return nullcontext(io.StringIO(json.dumps({'choices':[{'message':{'content':'red object'},'finish_reason':'stop'}]})))
        im=Image.new('RGB',(20,20),'red');b=io.BytesIO();im.save(b,format='JPEG')
        with tempfile.TemporaryDirectory() as root,patch.object(brain,'model_access',return_value=(nullcontext('fixture'),{})),patch.object(brain,'LOCAL',Local()):
            self.assertEqual(training_caption.describe(SimpleNamespace(data=Path(root)),b.getvalue(),'A test context.'),'red object')
            self.assertEqual(training_caption.describe(SimpleNamespace(data=Path(root)),b.getvalue()),'red object')
        self.assertIn('omit context that is not visible',seen[0]['messages'][0]['content'].lower())
        self.assertNotIn('A test context.',seen[0]['messages'][0]['content'])
        self.assertIn('A test context.',seen[0]['messages'][1]['content'][0]['text'])
        self.assertNotIn('A test context.',seen[1]['messages'][1]['content'][0]['text'])

    def test_restart_prunes_old_deselected_entries(self):
        with tempfile.TemporaryDirectory() as root:
            lib=TrainingLibrary(Path(root));key='c'*32;path=lib.sources/key;path.mkdir()
            lib._write(path,dict(id=key,status='ready',frames=[dict(index=0,selected=False,caption='',rotation=0),dict(index=1,selected=True,caption='',rotation=0)],captionJob=dict(status='paused',id='prior',pending=[dict(index=0,rotation=0),dict(index=1,rotation=0)],current=0,total=2,completed=0,skipped=0,errors=[],priority=True)))
            restored=TrainingLibrary(Path(root));job=restored._read(path)['captionJob']
            self.assertEqual(job['pending'],[dict(index=1,rotation=0)]);self.assertEqual(job['skipped'],1);self.assertNotIn('current',job);self.assertFalse(restored.priority.is_set())

    def test_shutdown_preserves_pending_caption_not_failure(self):
        with tempfile.TemporaryDirectory() as root:
            entered=threading.Event();released=threading.Event()
            def interrupted(image,context):
                entered.set();released.wait(5);raise ValueError('Resident stopped')
            lib=TrainingLibrary(Path(root),interrupted);key='d'*32;path=lib.sources/key;path.mkdir();(path/'frames').mkdir()
            for i in range(2):Image.new('RGB',(50+i,30),'red').save(path/'frames'/f'{i}.jpg')
            lib._write(path,dict(id=key,status='ready',frames=[dict(index=i,selected=True,caption='',rotation=0) for i in range(2)]))
            lib.describe(key);self.assertTrue(entered.wait(5));lib.caption_stop.set();released.set()
            for _ in range(100):
                if lib.caption_worker is None:break
                time.sleep(.02)
            job=lib._read(path)['captionJob'];self.assertEqual(job['errors'],[]);self.assertEqual(len(job['pending']),2)
            restored=TrainingLibrary(Path(root),lambda image,context:'completed caption')
            for _ in range(100):
                job=restored._read(path)['captionJob']
                if job['status']=='complete':break
                time.sleep(.02)
            self.assertEqual(job['completed'],2);self.assertEqual(job['errors'],[])
