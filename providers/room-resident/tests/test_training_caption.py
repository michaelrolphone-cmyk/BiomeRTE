import io,json,tempfile,threading,time,unittest
from pathlib import Path
from PIL import Image
from training_media import TrainingLibrary
class CaptionSelection(unittest.TestCase):
    def test_selection_and_manual_edit(self):
        with tempfile.TemporaryDirectory() as root:
            started=threading.Event();finish=threading.Event();calls=[]
            def caption(image,context,prompt):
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
            def caption(image,context,prompt):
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
            job=lib.describe(key);self.assertEqual([x['index'] for x in job['pending']],[2,3])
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
            def interrupted(image,context,prompt):
                entered.set();released.wait(5);raise ValueError('Resident stopped')
            lib=TrainingLibrary(Path(root),interrupted);key='d'*32;path=lib.sources/key;path.mkdir();(path/'frames').mkdir()
            for i in range(2):Image.new('RGB',(50+i,30),'red').save(path/'frames'/f'{i}.jpg')
            lib._write(path,dict(id=key,status='ready',frames=[dict(index=i,selected=True,caption='',rotation=0) for i in range(2)]))
            lib.describe(key);self.assertTrue(entered.wait(5));lib.caption_stop.set();released.set()
            for _ in range(100):
                if lib.caption_worker is None:break
                time.sleep(.02)
            job=lib._read(path)['captionJob'];self.assertEqual(job['errors'],[]);self.assertEqual(len(job['pending']),2)
            restored=TrainingLibrary(Path(root),lambda image,context,prompt:'completed caption')
            for _ in range(100):
                job=restored._read(path)['captionJob']
                if job['status']=='complete':break
                time.sleep(.02)
            self.assertEqual(job['completed'],2);self.assertEqual(job['errors'],[])

class GlobalCaptionQueue(unittest.TestCase):
    def test_recaption_all_replaces_only_successful_selected_unchanged_frames(self):
        with tempfile.TemporaryDirectory() as root:
            entered=threading.Event();release=threading.Event();calls=[]
            def caption(image,context,prompt):
                width=Image.open(io.BytesIO(image)).size[0];calls.append((width,context,prompt))
                if width==51:entered.set();release.wait(5)
                if width==61:raise ValueError('fixture inference failure')
                return 'replacement '+str(width)
            lib=TrainingLibrary(Path(root),caption)
            for key,base,context in [('a'*32,51,'first context'),('b'*32,61,'second context')]:
                path=lib.sources/key;path.mkdir();(path/'frames').mkdir()
                for i in range(3):Image.new('RGB',(base+i,30),'red').save(path/'frames'/f'{i}.jpg')
                lib._write(path,dict(id=key,status='ready',captionContext=context,frames=[dict(index=i,selected=i!=2,caption='old '+str(base+i),rotation=0) for i in range(3)]))
            lib.save_caption_prompt({'prompt':'Use this exact caption instruction.'})
            receipt=lib.recaption_all({'requestId':'c'*32});self.assertEqual((receipt['videoCount'],receipt['frameCount']),(2,4));self.assertTrue(entered.wait(5))
            self.assertEqual(lib._read(lib.sources/('a'*32))['frames'][0]['caption'],'old 51')
            lib.save_caption_prompt({'prompt':'Next batch prompt'})
            lib.edit('a'*32,0,{'caption':'owner edit'});lib.edit('b'*32,1,{'selected':False})
            release.set()
            for _ in range(200):
                a=lib._read(lib.sources/('a'*32));b=lib._read(lib.sources/('b'*32))
                if a['captionJob']['status']==b['captionJob']['status']=='complete':break
                time.sleep(.02)
            self.assertEqual([f['caption'] for f in a['frames']],['owner edit','replacement 52','old 53'])
            self.assertEqual([f['caption'] for f in b['frames']],['old 61','old 62','old 63'])
            self.assertEqual(a['captionJob']['completed'],1);self.assertEqual(a['captionJob']['skipped'],1);self.assertEqual(len(b['captionJob']['errors']),1);self.assertEqual(b['captionJob']['skipped'],1)
            self.assertEqual(calls,[(51,'first context','Use this exact caption instruction.'),(52,'first context','Use this exact caption instruction.'),(61,'second context','Use this exact caption instruction.')])
            self.assertEqual(lib.recaption_all({'requestId':'c'*32}),receipt);self.assertEqual(len(calls),3)
            reopened=TrainingLibrary(Path(root));self.assertEqual(reopened.caption_settings()['prompt'],'Next batch prompt')
    def test_recaption_pause_resume_preserves_already_replaced_frames(self):
        with tempfile.TemporaryDirectory() as root:
            entered=threading.Event();release=threading.Event();calls=[]
            def caption(image,context,prompt):
                width=Image.open(io.BytesIO(image)).size[0];calls.append(width)
                if len(calls)==1:entered.set();release.wait(5)
                return 'new '+str(width)
            lib=TrainingLibrary(Path(root),caption);key='a'*32;path=lib.sources/key;path.mkdir();(path/'frames').mkdir()
            for i in range(3):Image.new('RGB',(51+i,30),'red').save(path/'frames'/f'{i}.jpg')
            lib._write(path,dict(id=key,status='ready',frames=[dict(index=i,selected=True,caption='old',rotation=0) for i in range(3)]))
            lib.recaption_all({'requestId':'b'*32});self.assertTrue(entered.wait(5))
            lib.caption_control(key,{'paused':True});release.set()
            for _ in range(100):
                r=lib._read(path)
                if 'current' not in r['captionJob']:break
                time.sleep(.02)
            self.assertEqual(r['frames'][0]['caption'],'new 51');self.assertEqual(r['frames'][1]['caption'],'old')
            self.assertEqual(lib.caption_control(key,{'paused':False})['status'],'queued')
            for _ in range(100):
                r=lib._read(path)
                if r['captionJob']['status']=='complete':break
                time.sleep(.02)
            self.assertEqual(calls,[51,52,53]);self.assertEqual(r['captionJob']['completed'],3)
    def test_owner_routes_and_exact_prompt_wire(self):
        import brain,training_caption,lan,importlib.util
        from unittest.mock import patch
        from types import SimpleNamespace
        from contextlib import nullcontext
        for path,method in [('/api/training/caption-prompt','GET'),('/api/training/caption-prompt','POST'),('/api/training/recaption-all','POST')]:self.assertEqual(lan.owner_route(method,path),'owner')
        self.assertIsNone(lan.owner_route('GET','/api/training/recaption-all'))
        spec=importlib.util.spec_from_file_location("away_caption_route",Path(lan.__file__).parent/"mac-away-support/lan.py");module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        self.assertEqual(module.owner_route('POST','/api/training/recaption-all'),'owner')
        seen=[]
        class Local:
            def open(self,req,timeout=None):seen.append(json.loads(req.data));return nullcontext(io.StringIO(json.dumps({'choices':[{'message':{'content':'fixture'},'finish_reason':'stop'}]})))
        b=io.BytesIO();Image.new('RGB',(20,20),'red').save(b,format='JPEG')
        with tempfile.TemporaryDirectory() as root,patch.object(brain,'model_access',return_value=(nullcontext('fixture'),{})),patch.object(brain,'LOCAL',Local()):
            training_caption.describe(SimpleNamespace(data=Path(root)),b.getvalue(),'separate context','Exact custom prompt')
        self.assertEqual(seen[0]['messages'][0]['content'],'Exact custom prompt');self.assertIn('separate context',seen[0]['messages'][1]['content'][0]['text'])
