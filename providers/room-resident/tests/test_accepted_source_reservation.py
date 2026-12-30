import gzip,hashlib,json,sqlite3,tempfile,threading,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import capture_refinement as scenes
import wardrobe_checkpoint as wardrobe

class AcceptedSourceReservation(unittest.TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory();self.addCleanup(root.cleanup);self.data=Path(root.name)
        db=sqlite3.connect(self.data/'room.sqlite');self.addCleanup(db.close)
        db.execute('CREATE TABLE wardrobe_physical_checkpoint(id INTEGER PRIMARY KEY, marker TEXT, payload BLOB)')
        db.execute('CREATE TABLE wardrobe_interactive_anchor(digest TEXT PRIMARY KEY, bytes INTEGER, payload BLOB)')
        db.execute('INSERT INTO wardrobe_physical_checkpoint VALUES(1,?,?)',('{}',b''))
        scenes.init_retained(db)
        self.world=SimpleNamespace(db=db,lock=threading.RLock(),s={'roomRevision':'scene','physicalEpoch':'epoch'})
        ad,pd='a'*64,'b'*64
        self.ref={'sha256':hashlib.sha256((ad+':'+pd).encode()).hexdigest(),'anchorDigest':ad,'patchDigest':pd,'patternSignature':'material'}
        self.marker={'frameClock':12.,'sha256':self.ref['sha256'],'bytes':1,'interactive':{'anchorDigest':ad,'patchDigest':pd},'identity':{'quiltSeq':7,'shopSeq':None}}
        db.execute('INSERT INTO wardrobe_interactive_patch VALUES(?,?,?)',(pd,1,b'x'))
        db.execute('INSERT INTO wardrobe_interactive_anchor VALUES(?,?,?)',(ad,1,b'y'))
        db.commit()
        self.id='c'*32;self.session='render-A'
        self.proof=dict(id=self.id,clock=12.,capturedAt=100.,portraitDigest='f'*64,roomRevision='scene',physicalEpoch='epoch',quiltSeq=7,shopSeq=None,wardrobeReference=self.ref,cameraBases=dict(eyes={},phone={},follow={},room={},eyePosition=[0,1,0]))
    def doc(self,proof=None):
        p=proof or self.proof
        state=dict(clock=p['clock'],roomRevision=p['roomRevision'],portraitDigest=p['portraitDigest'],physicalEpoch=p['physicalEpoch'],quiltSurface={'seq':p['quiltSeq']})
        cam=dict(matrix=[float(i%5==0) for i in range(16)],fov=43,near=.03,far=65,focus=1,lens='phone')
        return dict(version=1,requestId=p['id'],frame=0,capturedAt=p['capturedAt'],camera=cam,state=state,physical=dict(format='room-physical-reference/1',identity=state,payload=dict(body=dict(pose=[1]),quilt={},textiles={}),wardrobeReference=p['wardrobeReference']),cameraBases=p['cameraBases'])
    def upload(self,proof=None,session=None):
        blob=gzip.compress(json.dumps(self.doc(proof),separators=(',',':')).encode())
        return scenes.save_retained(self.world,self.data,blob,reservation_session=session or self.session)
    def test_reservation_pins_exact_old_source_until_delayed_upload_after_new_durable_marker(self):
        with patch.object(wardrobe,'current_marker',return_value=self.marker):
            r=scenes.reserve_retained(self.world,self.proof,self.session,current=lambda:True)
            self.assertEqual(r['status'],'reserved');self.assertIsNone(scenes.retained(self.world.db,self.id))
            self.assertEqual(scenes.reserve_retained(self.world,self.proof,self.session),r)
        with patch.object(wardrobe,'current_marker',return_value={'frameClock':13.,'sha256':'d'*64}):
            result=self.upload()
            self.assertEqual(result['clock'],12.);self.assertEqual(result['wardrobeReference'],self.ref)
        self.assertEqual(scenes.retained(self.world.db,self.id),result)
        self.assertEqual(self.world.db.execute('SELECT count(*) FROM owner_capture_source_reservations').fetchone()[0],0)
        self.assertEqual(self.world.db.execute('SELECT anchor,patch FROM owner_capture_source_wardrobe WHERE source=?',(self.id,)).fetchone(),(self.ref['anchorDigest'],self.ref['patchDigest']))
        self.assertEqual(scenes.cancel_retained_reservation(self.world,self.id,self.session)['status'],'ready')
    def test_changed_or_unreserved_old_reference_rejected_without_consuming_reservation(self):
        with patch.object(wardrobe,'current_marker',return_value=self.marker):
            scenes.reserve_retained(self.world,self.proof,self.session)
        changed={**self.proof,'capturedAt':101.}
        with patch.object(wardrobe,'current_marker',return_value={'frameClock':13.,'sha256':'d'*64}):
            with self.assertRaisesRegex(ValueError,'Changed accepted source reservation'):self.upload(changed)
            with self.assertRaisesRegex(ValueError,'Changed accepted source reservation'):self.upload(session='other')
            other={**self.proof,'id':'d'*32}
            with self.assertRaisesRegex(ValueError,'Retained reference'):self.upload(other)
        self.assertIsNone(scenes.retained(self.world.db,self.id))
        self.assertEqual(scenes.cancel_retained_reservation(self.world,self.id,self.session)['status'],'cancelled')
        self.assertIsNone(self.world.db.execute('SELECT 1 FROM owner_capture_source_wardrobe WHERE source=?',(self.id,)).fetchone())
    def test_actual_new_session_retires_only_unpublished_reservations(self):
        with patch.object(wardrobe,'current_marker',return_value=self.marker):
            scenes.reserve_retained(self.world,self.proof,self.session)
            other={**self.proof,'id':'d'*32}
            scenes.reserve_retained(self.world,other,'render-B')
        self.assertIsNone(self.world.db.execute('SELECT 1 FROM owner_capture_source_wardrobe WHERE source=?',(self.id,)).fetchone())
        self.assertEqual(self.world.db.execute('SELECT source FROM owner_capture_source_reservations').fetchone()[0],other['id'])
if __name__=='__main__':unittest.main()
