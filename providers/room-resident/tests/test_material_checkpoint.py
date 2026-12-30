import json,subprocess,tempfile,unittest,time,http.client,threading,contextlib
from pathlib import Path
from copy import deepcopy
from types import SimpleNamespace
import material_checkpoint,room_fabric,textiles,world
from server import Server
ROOT=Path(__file__).resolve().parents[1]
class MaterialCheckpointTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'room.db'
        self.w=world.World(self.path,now=100,silk=True);self.addCleanup(self.w.db.close)
        self.w.s['paused']=False
    def fixture(self,shop=False):
        w=self.w
        state=dict(x=2.,z=2.,yaw=0.,posture='standing',outfit='Pink',clock=0,roomRevision=w.s['roomRevision'],physicalEpoch=w.s.get('physicalEpoch'),action='wait',actionId='',progress=0,silk=True,objects={})
        if shop:
            textiles.supply(w.s,dict(kind='kit',material='satin',pattern='dots'))
            state['textiles']=w.s['textiles'];state['roomRevision']=w.s['roomRevision'];state['physicalEpoch']=w.s.get('physicalEpoch')
        r=subprocess.run(['node','tests/material-checkpoint-native.mjs'],input=json.dumps(state),text=True,cwd=ROOT,capture_output=True,timeout=180)
        self.assertEqual(r.returncode,0,r.stderr)
        v=json.loads(r.stdout);p=v['checkpoints'][0]
        return dict(revision=state['roomRevision'],physicalEpoch=state['physicalEpoch'],actionId='',**p),v['end']
    def test_actual_intermediate_endpoint_durable_idempotent_restart(self):
        p,final=self.fixture()
        svc=SimpleNamespace(data=Path(self.temp.name),world=self.w,keys={'renderer':'renderer-neutral','owner':'owner-neutral','coach':'coach-neutral'},renderer_progress=SimpleNamespace(request=contextlib.nullcontext))
        with Server(svc,0) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                def send(packet,key='renderer-neutral'):
                    c=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=10)
                    try:
                        c.request('PUT','/api/room-material-checkpoint',json.dumps(packet),{'Authorization':'Bearer '+key})
                        r=c.getresponse();return r.status,json.loads(r.read())
                    finally:c.close()
                self.assertEqual(send(p,'owner-neutral')[0],403)
                self.assertTrue(send(p)[1]['accepted']);self.assertTrue(send(p)[1]['accepted'])
                q=self.w.s['quiltSurface'];self.assertEqual(q['dynamics'],p['quilt']['dynamics']);self.assertEqual(q['materialClock'],p['quilt']['materialClock'])
                self.assertFalse(self.w.s.get('fabricHold'));self.assertIsNone(self.w.s.get('activity'))
                other=world.World(self.path,now=101,silk=True)
                try:self.assertEqual(other.s['quiltSurface'],q)
                finally:other.db.close()
                bad=deepcopy(p);bad['quilt']['positions'][0]+=100
                self.assertFalse(send(bad)[1]['accepted']);self.assertEqual(self.w.s['quiltSurface'],q)
                # Original final packet still advances the same accepted journal.
                self.assertTrue(room_fabric.receive(self.w,final))
            finally:server.shutdown();thread.join()
    def test_passive_final_packet_preserves_all_real_accepted_intervals(self):
        first,final=self.fixture()
        self.assertGreater(final['materialClock']['acceptedSteps'],first['quilt']['materialClock']['acceptedSteps'])
        packet=dict(revision=first['revision'],physicalEpoch=first['physicalEpoch'],actionId='',quilt=final)
        with self.w.db:
            self.assertTrue(material_checkpoint.receive(self.w,packet))
            self.w.persist()
        q=self.w.s['quiltSurface'];self.assertEqual(q['materialClock'],final['materialClock'])
        self.assertEqual(q['dynamics'],final['dynamics']);self.assertEqual(q['previous'],final['previous'])
        self.assertIsNone(self.w.s.get('activity'))
        self.assertFalse(material_checkpoint.receive(self.w,first))
        other=world.World(self.path,now=101,silk=True)
        try:self.assertEqual(other.s['quiltSurface'],q)
        finally:other.db.close()
    def test_lost_ack_then_superseded_owner_retains_exact_float64_boundary(self):
        packet,_=self.fixture(shop=True)
        svc=SimpleNamespace(data=Path(self.temp.name),world=self.w,keys={'renderer':'renderer-neutral','owner':'owner-neutral','coach':'coach-neutral'},renderer_progress=SimpleNamespace(request=contextlib.nullcontext))
        with Server(svc,0) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                def send(read=True):
                    c=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=10)
                    c.request('PUT','/api/room-material-checkpoint',json.dumps(packet),{'Authorization':'Bearer renderer-neutral'})
                    try:
                        if read:return json.loads(c.getresponse().read())
                    finally:c.close()
                send(False) # actual acknowledgement deliberately lost
                deadline=time.monotonic()+10
                while not self.w.s.get('_materialCheckpoint') and time.monotonic()<deadline:time.sleep(.01)
                mark=deepcopy(self.w.s['_materialCheckpoint']);quilt=deepcopy(self.w.s['quiltSurface']);shop=deepcopy(self.w.s['textiles'])
                self.assertEqual(quilt['dynamics'],packet['quilt']['dynamics'])
                self.assertEqual(shop['pieces'],packet['workshop']['state']['pieces'])
                self.assertTrue(send()['accepted'])
                with self.w.lock,self.w.db:
                    self.w.s['activity']=dict(id='different-owner')
                    self.w.persist()
                self.assertFalse(send()['accepted'])
                self.assertEqual(self.w.s['_materialCheckpoint'],mark)
                self.assertEqual(self.w.s['quiltSurface'],quilt)
                self.assertEqual(self.w.s['textiles'],shop)
                self.assertEqual(self.w.s['activity'],{'id':'different-owner'})
                # Verify raw SQL durable custody without starting a new
                # action recovery routine for the intentionally minimal fixture.
                row=json.loads(self.w.db.execute('select data from state').fetchone()[0])
                self.assertEqual(row['_materialCheckpoint'],mark)
                self.assertEqual(row['quiltSurface']['dynamics'],quilt['dynamics'])
                self.assertEqual(row['textiles'],shop)
            finally:server.shutdown();thread.join()

    def test_joint_atomic_rollback_and_acceptance(self):
        quilt,_=self.fixture()
        textiles.supply(self.w.s,dict(kind='kit',material='satin',pattern='dots'))
        script="""import fs from 'node:fs';import {Workshop} from './web/textile_shop.js';const w=new Workshop(JSON.parse(fs.readFileSync(0,'utf8')));w.step({},[],null,0,'');console.log(JSON.stringify(w.snapshot()));"""
        out=subprocess.run(['node','--input-type=module','-e',script],input=json.dumps(self.w.s['textiles']),text=True,cwd=ROOT,capture_output=True,check=True)
        shop=dict(revision=self.w.s['roomRevision'],physicalEpoch=self.w.s.get('physicalEpoch'),state=json.loads(out.stdout))
        quilt.update(revision=self.w.s['roomRevision'],physicalEpoch=self.w.s.get('physicalEpoch'));quilt['quilt'].update(revision=quilt['revision'],physicalEpoch=quilt['physicalEpoch'])
        packet=dict(quilt,workshop=shop);before=deepcopy(self.w.s)
        bad=deepcopy(packet);bad['workshop']['state']['epoch']=-1
        self.assertFalse(material_checkpoint.receive(self.w,bad));self.assertEqual(self.w.s,before)
        self.assertTrue(material_checkpoint.receive(self.w,packet))
        self.assertEqual(self.w.s['quiltSurface']['dynamics'],packet['quilt']['dynamics'])
        self.assertEqual(self.w.s['textiles']['seq'],shop['state']['seq'])
        self.assertTrue(material_checkpoint.receive(self.w,packet))
        self.assertTrue(textiles.receive(self.w,shop),'exact final semantic promotion of already durable workshop snapshot')
        self.assertFalse(textiles.receive(self.w,shop),'cannot promote repeatedly')
    def test_actual_coupled_room_workshop_intermediate_checkpoint(self):
        p,_=self.fixture(shop=True)
        self.assertIn('quilt',p);self.assertIn('workshop',p)
        before=deepcopy(self.w.s)
        bad=deepcopy(p);bad['workshop']['state']['epoch']=-1
        self.assertFalse(material_checkpoint.receive(self.w,bad));self.assertEqual(self.w.s,before)
        with self.w.db:
            self.assertTrue(material_checkpoint.receive(self.w,p));self.w.persist()
        other=world.World(self.path,now=101,silk=True)
        try:
            self.assertEqual(other.s['quiltSurface']['dynamics'],p['quilt']['dynamics'])
            self.assertEqual(other.s['textiles']['seq'],p['workshop']['state']['seq'])
            self.assertEqual(other.s['textiles']['pieces'],p['workshop']['state']['pieces'])
        finally:other.db.close()
    def test_material_checkpoint_does_not_claim_action_completion(self):
        p,_=self.fixture()
        self.w.s['activity']=dict(id='neutral-action',fabricOperation=dict(action='grasp_fabric',hand='left',uv=[.5,.5]))
        p['actionId']='neutral-action';p['quilt']['operationId']='neutral-action';p['quilt']['outcome']='missed'
        self.assertTrue(material_checkpoint.receive(self.w,p))
        self.assertNotIn('fabricReceipt',self.w.s['activity'])
        self.assertEqual(self.w.s['quiltSurface']['operationId'],'neutral-action')
        geometry=deepcopy(self.w.s['quiltSurface'])
        self.assertTrue(room_fabric.receive(self.w,p['quilt']))
        self.assertEqual(self.w.s['activity']['fabricReceipt']['outcome'],'missed')
        self.assertEqual(self.w.s['quiltSurface'],geometry)
        self.assertFalse(room_fabric.receive(self.w,p['quilt']))
    def test_checkpoint_accepts_actual_deeper_substep_metadata(self):
        p,_=self.fixture()
        p['quilt']['dynamics']['stepSeconds']=1/(45*2048)
        self.assertTrue(material_checkpoint.receive(self.w,p))
        self.assertEqual(self.w.s['quiltSurface']['dynamics']['stepSeconds'],1/(45*2048))
    def test_reconstructed_wardrobe_marker_preserves_exact_accepted_room_and_body(self):
        s=self.w.s
        pose=[0.,0.,0.,1.]*17+[0.,.83,0.]
        s['activity']=dict(id='a',physicalFrame=dict(elapsed=.125,clock=100.125,pose=pose))
        s['outfitPatternVersion']='actual-version'
        before=deepcopy(s)
        packet=dict(revision=s['roomRevision'],physicalEpoch=s['physicalEpoch'],actionId='a',
            wardrobeRecovery=dict(frameElapsed=.125,frameClock=100.125,pose=pose,patternVersion='actual-version',
              material=dict(checked=True,unresolvedJ=0,reconstructionIntervalS=1/240)))
        self.assertTrue(material_checkpoint.receive(self.w,packet))
        marker=deepcopy(s['_wardrobeRecovery'])
        self.assertEqual(marker['mode'],'reconstructed-no-wardrobe-checkpoint');self.assertFalse(marker['advancesResidentTime'])
        self.assertEqual(s['activity'],before['activity']);self.assertEqual(s.get('quiltSurface'),before.get('quiltSurface'))
        with self.w.db:self.w.persist()
        self.assertEqual(json.loads(self.w.db.execute('select data from state').fetchone()[0])['_wardrobeRecovery'],marker)
        self.assertTrue(material_checkpoint.receive(self.w,packet))
        bad=deepcopy(packet);bad['wardrobeRecovery']['pose'][-2]+=.01
        self.assertFalse(material_checkpoint.receive(self.w,bad));self.assertEqual(s['_wardrobeRecovery'],marker)
        bad=deepcopy(packet);bad['actionId']='stale';self.assertFalse(material_checkpoint.receive(self.w,bad))
        self.assertEqual(s['activity'],before['activity'])
if __name__=='__main__':unittest.main()
