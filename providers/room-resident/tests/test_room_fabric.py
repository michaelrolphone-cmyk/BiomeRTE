import json,math,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
import room_fabric as cloth,world,grasp,camera_roll, resident_interface as ri,sensenova_manual as nova
def packet(w,a='',n=1):
    pts=[int(c) for j in range(cloth.ROWS) for i in range(cloth.COLS) for c in [-2600+i*100,570,-1600+j*100]]
    return dict(cols=cloth.COLS,rows=cloth.ROWS,positions=pts,previous=list(pts),contacts={'mattress':170},revision=w.s['roomRevision'],operationId=a,seq=n,grip=None,hand=None,outcome='')
class NativeFabric(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory(); self.addCleanup(self.t.cleanup)
        self.w=world.World(str(Path(self.t.name)/'test.sqlite'),now=100,silk=True)
        self.addCleanup(self.w.db.close);self.s=self.w.s;self.s.update(x=-1,z=-1,paused=False)
        self.assertTrue(cloth.receive(self.w,packet(self.w)))
    def test_registered_room_contact_not_fixed_to_bedding(self):
        q=packet(self.w,n=7);q['contacts']={'study_desk':17,'desk_chair':3,'bedside_table':2}
        self.assertTrue(cloth.receive(self.w,q));self.assertEqual(cloth.observe(self.s)['contactNodes']['study_desk'],17)
        q['seq']=8;q['contacts']={'unregistered fictitious furniture':2}
        self.assertFalse(cloth.receive(self.w,q))
    def test_receipt_and_restart_and_camera(self):
        w,s=self.w,self.s;original=dict(s['room'])
        d=ri.decode({'operation':{'action':'grasp_fabric','target':'quilt','point':[.88,.42],'hand':'left'}})
        uid=w.begin(d,100,resident=True);end=100+s['activity']['duration']+.01
        w.tick(end);self.assertEqual(s['activity']['id'],uid,'no elapsed-only completion')
        snap=w.snapshot(end,room_only=True);self.assertEqual(snap['grip']['hands'][0]['side'],1)
        pose=cloth.surface_point(s,d['point']);q=packet(w,uid,2);q.update(grip={'uv':d['point'],'hand':'left'},hand=pose,outcome='held')
        self.assertTrue(cloth.receive(w,q));w.tick(end+.1)
        self.assertTrue(s['lastOutcome']['ok']);self.assertEqual(s['fabricHold']['uv'],d['point'])
        self.assertIn('move_fabric',w.choices(end+.2,room_only=True))
        chosen=ri.decode({'operation':{'action':'move_fabric','target':'quilt','destination':[pose[0],pose[1]+.2,pose[2]]}})
        moving=w.begin(chosen,end+.2,resident=True);finish=end+.2+s['activity']['duration']+.1
        q=packet(w,moving,3);q.update(grip={'uv':d['point'],'hand':'left'},hand=chosen['destination'],outcome='moved')
        for idx in range(1,len(q['positions']),3):q['positions'][idx]+=200
        self.assertTrue(cloth.receive(w,q));w.tick(finish);self.assertTrue(s['lastOutcome']['ok'])
        uid=w.begin(dict(action='release_fabric',target='quilt'),finish+.1,resident=True)
        q=packet(w,uid,4);q.update(outcome='released');self.assertTrue(cloth.receive(w,q));w.tick(finish+3)
        self.assertNotIn('fabricHold',s);self.assertEqual(s['room'],original)
        snap=world.sample(s,finish+4)
        self.assertEqual(camera_roll.recording_frame(snap)['quiltSurface']['positions'],q['positions'])
        self.assertEqual(camera_roll.exposure(snap,dict(action='photo',target='rear'),'',{})['state']['quiltSurface']['positions'],q['positions'])
        self.assertEqual(nova.facts(w,finish+4)['objects']['quilt']['fabric']['status'],'measured')
        w.persist();w.db.commit();other=world.World(str(Path(self.t.name)/'test.sqlite'),now=finish+4,silk=True)
        try:self.assertEqual(other.s['quiltSurface'],w.s['quiltSurface'])
        finally:other.db.close()
    def test_old_revision_malformed_or_missed_grasp(self):
        before=self.s['quiltSurface'];bad=packet(self.w);bad['revision']='other';self.assertFalse(cloth.receive(self.w,bad))
        bad=packet(self.w);bad['positions'][2]=float('nan');self.assertFalse(cloth.receive(self.w,bad));self.assertIs(self.s['quiltSurface'],before)
        uid=self.w.begin(dict(action='grasp_fabric',target='quilt',point=[.125,.76]),100,resident=True)
        q=packet(self.w,uid,2);q['outcome']='missed';self.assertTrue(cloth.receive(self.w,q));self.w.tick(100+self.s['activity']['duration']+.2)
        self.assertFalse(self.s['lastOutcome']['ok']);self.assertNotIn('fabricHold',self.s)
    def test_held_cloth_not_a_solid_platform(self):
        base=grasp.platform(self.s,-1.88,-1.27);q=packet(self.w,n=2)
        for i in range(1,len(q['positions']),3):q['positions'][i]+=600
        self.assertTrue(cloth.receive(self.w,q));self.assertEqual(grasp.platform(self.s,-1.88,-1.27),base)
    def test_existing_rigid_api_uses_cloth_when_measured(self):
        a=world.motion(self.s,dict(action='move_object',target='quilt',destination='floor'),100)
        self.assertEqual(a['fabricOperation']['action'],'carry_fabric');self.assertNotIn('grasp',a)
    def test_material_and_room_targets_follow_registered_boxes(self):
        from PIL import Image
        from io import BytesIO
        import fabric_grounding
        f=BytesIO();Image.new('RGB',(128,96),'grey').save(f,'PNG')
        observed=dict(eye=f.getvalue(),geometryState=self.s)
        def answer(fracs):
            def ground(goal,image,reg):
                self.assertEqual(Image.open(BytesIO(image)).size,tuple(reg['imagePixels']))
                u,v=next(fracs);l,t,r,b=reg['plotPixels'];w,h=reg['imagePixels']
                x=(l+u*(r-l))/w;y=(t+v*(b-t))/h
                return {'x1':x,'x2':x,'y1':y,'y2':y}
            return ground
        uv=fabric_grounding.select(observed,'pick the patch','grasp_fabric',answer(iter([(.213,.619)])))
        self.assertAlmostEqual(uv[0],.213);self.assertAlmostEqual(uv[1],.619)
        xyz=fabric_grounding.select(observed,'lift this patch','move_fabric',answer(iter([(.65,.3),(.5,.6)])))
        self.assertAlmostEqual(xyz[0],.9);self.assertAlmostEqual(xyz[1],grasp.ROOM_TOP*.4);self.assertAlmostEqual(xyz[2],-1.)
    def test_cold_first_carry_plans_but_does_not_claim_a_physical_success(self):
        self.s.pop('quiltSurface');self.assertEqual(cloth.observe(self.s)['status'],'awaiting rendered fabric')
        q=world.motion(self.s,dict(action='move_object',target='quilt',destination='floor'),100)
        self.assertEqual(q['fabricOperation']['action'],'carry_fabric');self.assertNotIn('grasp',q)
        self.assertNotIn('fabricReceipt',q);self.assertNotIn('fabricHold',self.s)

class FabricRoutes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_lan import ProxyTests
        cls.call=ProxyTests.call;cls.local_request=ProxyTests.local_request
        ProxyTests.setUpClass.__func__(cls)
    def test_entry_assets_and_authenticated_source_only_physics_receipt(self):
        for name in ('room_fabric.js','room_fabric_rest.json'):
            expected=(Path(__file__).resolve().parents[1]/'web'/name).read_bytes()
            self.assertEqual(self.call('/'+name,role=None),(200,expected))
            self.assertEqual(self.local_request('GET','/'+name,'owner'),(200,expected))
        w=world.World(self.data/'neutral-quilt.db',now=100,portrait=True,silk=True)
        self.addCleanup(w.db.close)
        prev=self.resident.world;self.resident.world=w;self.addCleanup(setattr,self.resident,'world',prev)
        payload=json.dumps(packet(w))
        self.assertEqual(self.local_request('PUT','/api/room-fabric','owner',payload)[0],403)
        status,data=self.local_request('PUT','/api/room-fabric','renderer',payload)
        self.assertEqual(status,200);self.assertTrue(json.loads(data)['accepted'])
        self.assertEqual(cloth.observe(w.s)['status'],'measured')
        stale=json.loads(payload);stale['revision']='stale'
        status,data=self.local_request('PUT','/api/room-fabric','renderer',json.dumps(stale))
        self.assertEqual(status,200);self.assertFalse(json.loads(data)['accepted'])
        # Owner pointer assistance changes measured bedding, not the
        # resident's grasp. Persist the release even inside the periodic
        # snapshot cadence and recover it from a fresh native World.
        hold=packet(w,n=2);hold['viewerHolding']=True
        hold['positions'][1]+=180
        self.assertTrue(json.loads(self.local_request('PUT','/api/room-fabric','renderer',json.dumps(hold))[1])['accepted'])
        self.assertFalse(w.s.get('fabricHold'))
        release=packet(w,n=3);release['viewerHolding']=False;release['positions'][1]+=95
        self.assertTrue(json.loads(self.local_request('PUT','/api/room-fabric','renderer',json.dumps(release))[1])['accepted'])
        restarted=world.World(self.data/'neutral-quilt.db',now=101,portrait=True,silk=True)
        self.addCleanup(restarted.db.close)
        self.assertEqual(restarted.s['quiltSurface']['positions'][1],release['positions'][1])
        self.assertFalse(restarted.s.get('fabricHold'))
    @classmethod
    def tearDownClass(cls):
        from test_lan import ProxyTests
        ProxyTests.tearDownClass.__func__(cls)
