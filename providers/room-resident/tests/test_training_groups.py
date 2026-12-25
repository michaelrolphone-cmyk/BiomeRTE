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
            self.lib._write(root,dict(id=key,name=color,status='ready',frames=records))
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
