import io,json,tempfile,threading,time,unittest
from pathlib import Path
from PIL import Image
from training_media import TrainingLibrary
class CaptionSelection(unittest.TestCase):
    def test_selection_and_manual_edit(self):
        with tempfile.TemporaryDirectory() as root:
            started=threading.Event();finish=threading.Event();calls=[]
            def caption(image):
                calls.append(Image.open(io.BytesIO(image)).size)
                started.set();finish.wait(5);return 'machine caption'
            lib=TrainingLibrary(Path(root),caption)
            key='a'*32;path=lib.sources/key;path.mkdir();(path/'frames').mkdir()
            for i in range(4):
                im=Image.new('RGB',(50+i,30),'red');im.save(path/'frames'/f'{i}.jpg')
            lib._write(path,dict(id=key,status='ready',frames=[dict(index=i,selected=i!=3,caption='manual' if i==2 else '',rotation=0) for i in range(4)]))
            job=lib.describe(key)
            self.assertEqual(job['total'],2);self.assertTrue(started.wait(5))
            lib.edit(key,0,dict(rotation=90));lib.edit(key,1,dict(selected=False))
            finish.set()
            for _ in range(100):
                record=lib._read(path)
                if record['captionJob']['status']=='complete':break
                time.sleep(.02)
            self.assertEqual(record['captionJob']['skipped'],2);self.assertEqual(calls,[(50,30)])
            self.assertEqual(record['frames'][2]['caption'],'manual')
            self.assertEqual(record['frames'][3]['caption'],'')
            lib.describe(key)
            for _ in range(100):
                record=lib._read(path)
                if record['captionJob']['status']=='complete':break
                time.sleep(.02)
            self.assertEqual(record['captionJob']['completed'],1)
            self.assertEqual(record['frames'][0]['caption'],'machine caption')
            self.assertEqual(calls,[(50,30),(30,50)])
