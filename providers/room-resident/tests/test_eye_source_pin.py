import gzip,json,tempfile,sqlite3,threading,unittest
from pathlib import Path
from types import SimpleNamespace
import capture_refinement as cr
class EyeSourcePins(unittest.TestCase):
    def test_actual_session_delivery_pins_until_ack_and_new_session(self):
        with tempfile.TemporaryDirectory() as t,sqlite3.connect(Path(t)/'room.sqlite') as db:
            root=Path(t);world=SimpleNamespace(db=db,lock=threading.RLock(),s={'roomRevision':'r','physicalEpoch':'e'})
            camera=dict(lens='phone',matrix=[float(i%5==0) for i in range(16)],fov=70,near=.05,far=30,focus=1)
            def save(i,session,pins=None):
                state={'clock':i,'roomRevision':'r','physicalEpoch':'e','portraitDigest':'p'}
                doc=dict(version=1,requestId=f'{i:032x}',frame=0,capturedAt=100+i,state=state,camera=camera,
                  physical=dict(format='room-physical/1',identity=state,payload=dict(body={'pose':[1]},quilt={},textiles={})),
                  cameraBases=dict(eyes=camera,phone=camera,follow={},room={},eyePosition=[0,1,0]))
                return cr.save_retained(world,root,gzip.compress(json.dumps(doc).encode()),eye_viewer='resident-eye:'+session,eye_pins=pins)
            first=save(1,'a');second=save(2,'a')
            cr.prune_retained(world,root,{second['id']})
            self.assertIsNotNone(cr.retained(db,first['id']))
            with db:cr.acknowledge_delivery(db,'resident-eye:a',second['id'],())
            cr.prune_retained(world,root,{second['id']})
            self.assertIsNone(cr.retained(db,first['id']))
            third=save(3,'b');cr.prune_retained(world,root,{third['id']})
            self.assertIsNone(cr.retained(db,second['id']))
            self.assertIsNotNone(cr.retained(db,third['id']))
            fourth=save(4,'b',[third['id']]);fifth=save(5,'b',[third['id']])
            cr.prune_retained(world,root,{fifth['id']})
            self.assertIsNotNone(cr.retained(db,third['id']))
            self.assertIsNone(cr.retained(db,fourth['id']))
            self.assertIsNotNone(cr.retained(db,fifth['id']))
            self.assertEqual(db.execute("select count(*) from owner_capture_source_deliveries where viewer='resident-eye:b'").fetchone()[0],2)
