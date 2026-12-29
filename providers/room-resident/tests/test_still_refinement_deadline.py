"""Bounded still refinement uses exact pre-refinement geometry, never a late scene."""
import hashlib,http.client,json,sqlite3,tempfile,threading,time,types,unittest
from pathlib import Path
from unittest.mock import patch
import capture_proof as proof
import studio
from test_capture_proof import scene,source
from test_remote_cycles import recording

def retained_scene(**kw):
    return scene(0,0,status='incomplete',material={'status':'retained-source'},contact={'status':'retained-source'},**kw)

class StillBudget(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.work=Path(tmp.name)
        self.plan=dict(recording(),kind='photo',frames=1,capturePhysical=source(1,[0]),stillRefinementDeadline=time.time()+60)
        self.plan.pop('rayKeyframes',None)
    def post(self,server,path,payload):
        with __import__('contextlib').closing(http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=4)) as conn:
            conn.request('POST',path,payload,{'Authorization':'Bearer '+server.key})
            r=conn.getresponse();r.read();return r.status
    def test_deadline_is_persisted_and_never_refilled(self):
        db=sqlite3.connect(':memory:');self.addCleanup(db.close);db.row_factory=sqlite3.Row
        db.execute('create table renders(id,attempt,status,recipe)')
        plan=dict(self.plan);plan.pop('stillRefinementDeadline')
        db.execute('insert into renders values(?,?,?,?)',('a',1,'rendering',json.dumps(plan)))
        world=types.SimpleNamespace(db=db,lock=threading.RLock())
        row=db.execute('select * from renders').fetchone()
        with patch.dict('os.environ',{'ROOM_CAPTURE_SOLVER_SECONDS':'120'}):
            first=studio.start_still_refinement(world,row,plan,now=100.)
        self.assertEqual(first['stillRefinementDeadline'],160.)
        self.assertEqual(first['stillRefinementPreferRayAt'],130.)
        db.execute('update renders set attempt=2')
        again=db.execute('select * from renders').fetchone()
        self.assertEqual(studio.start_still_refinement(world,again,json.loads(again['recipe']),now=200.),first)
        self.assertEqual(studio.physical_budget_seconds({'ROOM_CAPTURE_SOLVER_SECONDS':'12'}),12)
    def test_private_retained_packet_promoted_after_deadline(self):
        with studio.feed(self.work,self.plan,self.work) as server:
            self.assertEqual(self.post(server,'/fallback/0',retained_scene()),204)
            self.assertFalse(server.ready.is_set());self.assertFalse((self.work/'0.bin').exists())
            server.refinement_until=time.monotonic()-1
            self.assertEqual(self.post(server,'/frame/0',scene(0,0)),409)
            self.assertTrue(studio.select_retained_still(server,'deadline'))
            self.assertTrue(server.ready.is_set());self.assertEqual((self.work/'0.bin').read_bytes(),retained_scene())
        stamp=json.loads((self.work/'0.physical.json').read_bytes())
        image=b'test exact rendered bytes';(self.work/'000000.jpg').write_bytes(image)
        (self.work/'0.render.json').write_text(json.dumps(dict(geometrySha256=stamp['geometrySha256'],sha256=hashlib.sha256(image).hexdigest(),renderMs=1)))
        receipt=proof.receipt(self.work,self.plan);self.assertEqual(receipt['status'],'incomplete')
        self.assertEqual(receipt['reason'],'deadline');self.assertEqual(receipt['frames'][0]['clock'],2.5)
        self.plan['physicalReceipt']=receipt
        with self.assertRaises(ValueError):proof.validate_result(self.plan)
        self.assertEqual(proof.validate_result(self.plan,allow_retained_still=True),receipt)
        self.plan['physicalReceipt']['frames'][0]['digest']='b'*64
        with self.assertRaises(ValueError):proof.validate_result(self.plan,allow_retained_still=True)
    def test_reserve_waits_for_verified_retained_packet(self):
        self.plan['stillRefinementPreferRayAt']=time.time()-1
        with studio.feed(self.work,self.plan,self.work) as server:
            self.assertFalse(studio.reserve_due(server))
            self.assertEqual(self.post(server,'/fallback/0',retained_scene()),204)
            self.assertTrue(studio.reserve_due(server))
            self.assertTrue(studio.select_retained_still(server,'ray-reserve'))
            self.assertEqual(json.loads((self.work/'retained-selection.json').read_bytes())['reason'],'ray-reserve')
    def test_missing_or_wrong_source_never_promoted(self):
        with studio.feed(self.work,self.plan,self.work) as server:
            self.assertEqual(self.post(server,'/fallback/0',retained_scene(clock=999)),409)
            self.assertFalse(studio.select_retained_still(server,'deadline'))
            self.assertFalse(server.ready.is_set())
    def test_resolved_before_deadline_wins_and_remains_strict(self):
        with studio.feed(self.work,self.plan,self.work) as server:
            self.assertEqual(self.post(server,'/fallback/0',retained_scene()),204)
            self.assertEqual(self.post(server,'/frame/0',scene(0,0)),204)
            self.assertTrue(studio.select_retained_still(server,'deadline'))
            self.assertEqual(json.loads((self.work/'0.physical.json').read_bytes())['status'],'resolved')
            self.assertFalse((self.work/'retained-selection.json').exists())
    def test_preexisting_retained_packet_survives_feed_restart(self):
        with studio.feed(self.work,self.plan,self.work) as server:
            self.assertEqual(self.post(server,'/fallback/0',retained_scene()),204)
        with studio.feed(self.work,self.plan,self.work) as server:
            self.assertTrue(studio.select_retained_still(server,'refinement-rejected'))
            self.assertEqual(json.loads((self.work/'retained-selection.json').read_bytes())['reason'],'refinement-rejected')
            self.assertEqual((self.work/'0.bin').read_bytes(),retained_scene())

if __name__=='__main__':unittest.main()
