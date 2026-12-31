"""Named group membership is separate from immutable prepared datasets."""
import pathlib,tempfile,unittest,hashlib
from PIL import Image
from training_media import TrainingLibrary

class TrainingGroups(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.lib=TrainingLibrary(pathlib.Path(self.tmp.name))
        self.a='a'*32;self.b='b'*32
        for key,color in ((self.a,'red'),(self.b,'blue')):
            root=self.lib.sources/key;frames=root/'frames';frames.mkdir(parents=True)
            records=[]
            for i in range(3):
                Image.new('RGB',(32,24),color).save(frames/(str(i)+'.jpg'))
                records.append(dict(index=i,seconds=float(i),selected=i!=2,caption=color+' panel '+str(i),rotation=0))
            self.lib._write(root,dict(id=key,name=color,status='ready',frames=records,fingerprint=hashlib.sha256(key.encode()).hexdigest(),size=1,kind='video'))
    def test_seed_exact_manifest_snapshot_not_current_selection(self):
        original=self.lib.prepare(dict(trigger='fixture'))
        path=pathlib.Path(original['path'])
        hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in path.iterdir()}
        self.lib.edit(self.a,0,dict(selected=False,caption='changed later'))
        self.lib.edit(self.a,2,dict(selected=True))
        group=self.lib.create_group(dict(name='Faces',dataset=original['id'],requestId='c'*32))
        self.assertEqual(group['availableCount'],4)
        self.assertEqual({(x['source'],x['index']) for x in group['members']},{(self.a,0),(self.a,1),(self.b,0),(self.b,1)})
        self.assertEqual(group['datasets'],[original['id']])
        self.assertEqual(self.lib.create_group(dict(name='Faces',dataset=original['id'],requestId='c'*32))['id'],group['id'])
        self.assertEqual(self.lib.rename_group(group['id'],dict(name='Portraits'))['name'],'Portraits')
        self.lib.require_group_dataset(group['id'],original['id'])
        result=self.lib.prepare(dict(trigger='fixture',group=group['id']))
        self.assertNotEqual(result['id'],original['id'])
        self.assertEqual(result['count'],4)
        self.assertEqual({p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in path.iterdir()},hashes)
        new=TrainingLibrary(pathlib.Path(self.tmp.name));persisted=new.listing()['groups'][0]
        self.assertEqual(persisted['name'],'Portraits');self.assertEqual(persisted['datasets'],[original['id'],result['id']])
    def test_independent_memberships_group_only_prepare_and_missing_samples(self):
        faces=self.lib.create_group(dict(name='Faces'));dance=self.lib.create_group(dict(name='Dance'))
        self.lib.edit_group(faces['id'],dict(source=self.a,mode='selected'))
        self.lib.edit_group(dance['id'],dict(source=self.b,mode='all'))
        self.lib.edit_group(dance['id'],dict(source=self.a,index=2,seconds=2.,included=True))
        self.assertEqual(self.lib.prepare(dict(trigger='fixture',group=faces['id']))['count'],2)
        dataset=self.lib.prepare(dict(trigger='fixture',group=dance['id']))
        self.assertEqual(dataset['count'],4)
        self.assertEqual({(x['source'],x['index']) for x in dataset['frames']},{(self.b,0),(self.b,1),(self.b,2),(self.a,2)})
        self.assertFalse(self.lib._read(self.lib.sources/self.a)['frames'][2]['selected'])
        with self.assertRaisesRegex(ValueError,'belonging'):self.lib.require_group_dataset(faces['id'],dataset['id'])
        # Re-extraction replaced sample index 2 with a distinct timestamp.
        record=self.lib._read(self.lib.sources/self.a);record['frames'][2]['seconds']=2.5;self.lib._write(self.lib.sources/self.a,record)
        self.assertEqual(next(g for g in self.lib.listing()['groups'] if g['id']==dance['id'])['missingCount'],1)
        with self.assertRaisesRegex(ValueError,'unavailable'):self.lib.prepare(dict(group=dance['id']))
        clean=self.lib.edit_group(dance['id'],dict(removeUnavailable=True));self.assertEqual(clean['availableCount'],3)
        self.assertEqual(self.lib.prepare(dict(group=dance['id']))['count'],3)
        self.assertEqual(self.lib.edit_group(faces['id'],dict(source=self.a,mode='clear'))['members'],[])
        with self.assertRaisesRegex(ValueError,'Select at least one frame'):self.lib.prepare(dict(group=faces['id']))
    def test_identical_existing_dataset_is_not_rewritten(self):
        original=self.lib.prepare(dict(trigger='fixture'))
        path=pathlib.Path(original['path'])/'manifest.json';before=path.stat().st_mtime_ns
        g=self.lib.create_group(dict(name='Any label',dataset=original['id']))
        self.assertEqual(self.lib.prepare(dict(group=g['id'],trigger='fixture'))['id'],original['id'])
        self.assertEqual(path.stat().st_mtime_ns,before)

    def test_source_association_is_independent_of_frame_selection(self):
        pending='e'*32;p=self.lib.sources/pending;p.mkdir()
        self.lib._write(p,dict(id=pending,name='Incomplete source',status='uploading',frames=[]))
        old=self.lib.prepare(dict(trigger='fixture'))
        faces=self.lib.create_group(dict(name='Faces',dataset=old['id']))
        legs=self.lib.create_group(dict(name='Legs'))
        before=faces['members']
        attached=self.lib.edit_group(faces['id'],dict(sources=[self.a,self.b,pending],associate=True))
        self.assertEqual(set(attached['sources']),{self.a,self.b,pending})
        self.assertEqual(attached['members'],before)
        self.assertEqual(legs['sources'],[]);self.assertEqual(legs['members'],[])
        # Associate first, then choose any subset of frames.
        legs=self.lib.edit_group(legs['id'],dict(source=self.a,associate=True))
        self.assertEqual(legs['sources'],[self.a]);self.assertEqual(legs['members'],[])
        self.lib.edit_group(legs['id'],dict(source=self.a,index=2,seconds=2.0,included=True))
        legs=self.lib.edit_group(legs['id'],dict(source=self.a,mode='clear'))
        self.assertEqual(legs['sources'],[self.a]);self.assertEqual(legs['members'],[])
        legs=self.lib.edit_group(legs['id'],dict(source=self.a,associate=False))
        self.assertEqual(legs['sources'],[])
        state=self.lib.listing();face=next(g for g in state['groups'] if g['id']==faces['id'])
        self.assertEqual(face['members'],before);self.assertEqual(set(face['sources']),{self.a,self.b,pending})
        self.assertEqual(len(state['sources']),3)

    def test_group_upload_admission_is_durable_and_idempotent(self):
        import base64,io,time
        faces=self.lib.create_group(dict(name='Faces'))
        legs=self.lib.create_group(dict(name='Legs'))
        picture=io.BytesIO();Image.new('RGB',(24,32),'green').save(picture,format='JPEG');raw=picture.getvalue()
        spec=dict(name='new synthetic photo',kind='photos',files=[dict(name='one.jpg',size=len(raw))],
                  fingerprint=hashlib.sha256(raw).hexdigest(),size=len(raw),group=legs['id'])
        source=self.lib.start(spec);sid=source['id']
        current=next(g for g in self.lib.listing()['groups'] if g['id']==legs['id'])
        self.assertEqual(current['sources'],[sid]);self.assertEqual(current['members'],[])
        self.assertEqual(current['pendingUploads'],[sid])
        # Simulate a process restart before sending the rest of the upload.
        self.lib=TrainingLibrary(pathlib.Path(self.tmp.name))
        self.lib.chunk(sid,0,base64.b64encode(raw).decode())
        until=time.monotonic()+20
        while time.monotonic()<until:
            state=self.lib.listing();current=next(g for g in state['groups'] if g['id']==legs['id'])
            if current['availableCount']==1:break
            time.sleep(.05)
        self.assertEqual(current['availableCount'],1);self.assertEqual(current['pendingUploads'],[])
        self.assertEqual(current['sources'],[sid]);self.assertEqual(current['uploadReceipts'],[sid])
        self.assertEqual(next(g for g in state['groups'] if g['id']==faces['id'])['sources'],[])
        self.lib.edit(sid,0,dict(caption='retain me',selected=False))
        self.lib.edit_group(legs['id'],dict(source=sid,index=0,seconds=0.0,included=False))
        self.lib.start(spec)
        current=next(g for g in self.lib.listing()['groups'] if g['id']==legs['id'])
        self.assertEqual(current['members'],[])
        original=self.lib._read(self.lib.sources/sid)['frames'][0]
        self.assertFalse(original['selected']);self.assertEqual(original['caption'],'retain me')
