import copy,hashlib,json,sqlite3,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import wardrobe_checkpoint as wc,material_checkpoint as mc
class DurableWardrobe(unittest.TestCase):
    def fixture(self,path):
        db=sqlite3.connect(path)
        pose=[0.,0.,0.,1.]*17+[0.,.83,0.]
        s=dict(roomRevision='r',physicalEpoch='e',outfit='actual',outfitPatternVersion='pattern',
            wardrobeFitScales={},x=0,z=0,yaw=0,posture='standing',quiltSurface={'seq':7},
            activity=dict(id='a',start=100.,duration=2.,physicalOrigin={'x':0}))
        w=SimpleNamespace(db=db,s=s)
        return w,pose
    def row(self,w,pose):
        b=json.dumps(dict(format='wardrobe-native/1',pattern={'format':'wardrobe-physical/1'},native={}))
        frame=dict(id='a',epoch='e',clock=10.,elapsed=.125,pose=pose)
        return dict(identity=wc._room_identity(w.s,'model',frame),frame=frame,blob=b,sha256=hashlib.sha256(b.encode()).hexdigest())
    def test_exact_boundary_reopen_reference_owner_and_recovery(self):
        with tempfile.TemporaryDirectory() as t, patch('world.sample',side_effect=lambda s,at:s):
            path=Path(t)/'state.sqlite';w,pose=self.fixture(path)
            row=self.row(w,pose);packet=dict(revision='r',physicalEpoch='e',actionId='a',wardrobeState=row)
            self.assertTrue(mc.receive(w,packet,portrait_digest='model'))
            self.assertTrue(mc.receive(w,packet,portrait_digest='model'))
            self.assertEqual(wc.read(w,'model')['blob'],row['blob'])
            old=w.db.execute('select payload from wardrobe_physical_checkpoint').fetchone()[0]
            ref=copy.deepcopy(packet);ref['wardrobeState']['blob']=None
            w.s['quiltSurface']['seq']=8;ref['wardrobeState']['identity']['quiltSeq']=8
            self.assertTrue(mc.receive(w,ref,portrait_digest='model'))
            self.assertEqual(w.db.execute('select payload from wardrobe_physical_checkpoint').fetchone()[0],old)
            w.db.commit();s=copy.deepcopy(w.s);w.db.close()
            with sqlite3.connect(path) as reopened:
                w=SimpleNamespace(db=reopened,s=s);w.s['physicalEpoch']='new'
                saved=wc.read(w,'model');self.assertEqual(saved['blob'],row['blob']);self.assertEqual(saved['sha256'],row['sha256'])
                recovery=dict(frameElapsed=.125,frameClock=10.,pose=pose,patternVersion='pattern',checkpointDigest=saved['sha256'],
                              material=dict(checked=True,unresolvedJ=0,reconstructionIntervalS=0))
                self.assertTrue(mc.receive(w,dict(revision='r',physicalEpoch='new',actionId='a',wardrobeRecovery=recovery),portrait_digest='model'))
                self.assertEqual(w.s['_wardrobeRecovery']['mode'],'restored-exact-wardrobe')
                self.assertFalse(w.s['_wardrobeRecovery']['advancesResidentTime'])
                w.s['wardrobeFitScales']={'different':1.2};self.assertIsNone(wc.read(w,'model'))
                self.assertFalse(mc.receive(w,ref,portrait_digest='model'))
                w.s['wardrobeFitScales']={};self.assertIsNotNone(wc.read(w,'model'));self.assertIsNone(wc.read(w,'other'))
    def test_compact_anchor_and_second_patch_reopen(self):
        import gzip,base64
        def pack(value):
            raw=json.dumps(value).encode()
            return hashlib.sha256(raw).hexdigest(),base64.b64encode(gzip.compress(raw)).decode(),raw.decode()
        ad,ap,ab=pack(dict(format='wardrobe-interactive-anchor/1',signature='s',entries=[]))
        with tempfile.TemporaryDirectory() as t,patch('world.sample',side_effect=lambda s,at:s):
            path=Path(t)/'compact.db';w,pose=self.fixture(path)
            for i in range(2):
                row=self.row(w,pose);row['blob']=None;row['frame']['clock']+=i
                pd,pp,pb=pack(dict(format='wardrobe-native/1',pattern={'format':'wardrobe-interactive-pattern/1','signature':'s','sequence':i},native={}))
                root=hashlib.sha256((ad+':'+pd).encode()).hexdigest()
                row['sha256']=root;row['interactive']=dict(anchorDigest=ad,patchDigest=pd,patchPacked=pp)
                if not i:
                    self.assertFalse(wc.store(w,row,'model'))
                    self.assertIsNone(wc.current_marker(w,'model'))
                    row['interactive']['anchorPacked']=ap
                self.assertTrue(wc.store(w,row,'model'));self.assertEqual(wc.read(w,'model')['interactive']['patchBlob'],pb)
                self.assertEqual(w.db.execute('select count(*) from wardrobe_interactive_anchor').fetchone()[0],1)
            ref=copy.deepcopy(row);del ref['interactive'];self.assertTrue(wc.store(w,ref,'model'))
            w.db.commit();state=copy.deepcopy(w.s);w.db.close()
            with sqlite3.connect(path) as db:
                w=SimpleNamespace(db=db,s=state);saved=wc.read(w,'model')
                self.assertEqual(saved['sha256'],root);self.assertEqual(saved['interactive']['anchorBlob'],ab);self.assertEqual(saved['interactive']['patchBlob'],pb)
                bad=copy.deepcopy(row);bad['interactive']['patchPacked']=ap
                self.assertFalse(wc.prepare(bad));self.assertFalse(wc.store(w,bad,'model'))
                self.assertEqual(wc.read(w,'model')['sha256'],root)
    def test_corrupt_blob_stale_frame_and_bad_reference_no_mutation(self):
        with tempfile.TemporaryDirectory() as t,patch('world.sample',side_effect=lambda s,at:s):
            w,pose=self.fixture(Path(t)/'s.db');before=copy.deepcopy(w.s);row=self.row(w,pose)
            bad=copy.deepcopy(row);bad['blob']+='changed'
            self.assertFalse(wc.store(w,bad,'model'));self.assertEqual(w.s,before)
            bad=copy.deepcopy(row);bad['blob']=None
            self.assertFalse(wc.store(w,bad,'model'));self.assertEqual(w.s,before)
            self.assertTrue(wc.store(w,row,'model'));old=copy.deepcopy(w.s)
            bad=copy.deepcopy(row);bad['frame']['elapsed']=.01
            self.assertFalse(wc.store(w,bad,'model'));self.assertEqual(w.s,old)
            w.db.close()
    def test_offlock_prepare_and_decode_do_not_grant_stale_authority(self):
        with tempfile.TemporaryDirectory() as t,patch('world.sample',side_effect=lambda s,at:s):
            w,pose=self.fixture(Path(t)/'s.db');row=self.row(w,pose)
            prepared=wc.prepare(row);self.assertTrue(prepared)
            self.assertFalse(wc.prepare({'blob':'wrong','sha256':'missing'}))
            self.assertFalse(wc.store(w,copy.deepcopy(row),'model',prepared=prepared))
            w.s['physicalEpoch']='new';self.assertFalse(wc.store(w,row,'model',prepared=prepared))
            w.s['physicalEpoch']='e';self.assertTrue(wc.store(w,row,'model',prepared=prepared))
            held=wc.load_current(w,'model');decoded=wc.decode_current(held)
            self.assertEqual(decoded['sha256'],row['sha256'])
            self.assertEqual(wc.current_marker(w,'model'),held[0])
            w.s['wardrobeFitScales']={'other':1.1}
            self.assertIsNone(wc.current_marker(w,'model'))
            self.assertEqual(wc.decode_current(held)['sha256'],row['sha256'])
            w.s['wardrobeFitScales']={};w.s['physicalEpoch']='new'
            recovery=dict(frameElapsed=.125,frameClock=10.,pose=pose,patternVersion='pattern',checkpointDigest=decoded['sha256'],
                          material=dict(checked=True,unresolvedJ=0,reconstructionIntervalS=0))
            packet=dict(revision='r',physicalEpoch='new',actionId='a',wardrobeRecovery=recovery)
            self.assertTrue(mc.receive(w,packet,portrait_digest='model',verified_restore=(held[0],decoded)))
            w.s['wardrobeFitScales']={'other':1.1};self.assertFalse(mc.receive(w,packet,portrait_digest='model',verified_restore=(held[0],decoded)))
            w.db.close()
