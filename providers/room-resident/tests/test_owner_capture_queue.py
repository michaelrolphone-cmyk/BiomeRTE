import gzip,json,sqlite3,threading,tempfile,unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import capture_refinement as scenes
import view_capture as views
import camera_roll as roll

class DurableOwnerQueue(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.data=Path(tmp.name)
        db=sqlite3.connect(self.data/'room.sqlite');self.addCleanup(db.close);db.row_factory=sqlite3.Row
        db.execute('CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)')
        roll.init(db);views.init(db);scenes.init(db)
        self.w=SimpleNamespace(db=db,lock=threading.RLock(),s=dict(roomRevision='original'))
        state=dict(clock=12.,roomRevision='original',portraitDigest='f'*64,quiltSurface=dict(seq=7))
        self.camera=dict(matrix=[float(i%5==0) for i in range(16)],fov=43,near=.03,far=65,focus=1.,lens='phone')
        doc=dict(version=1,requestId='a'*32,frame=0,capturedAt=100.,camera=self.camera,state=state,
                 physical=dict(format='room-physical/1',identity={k:state[k] for k in ('clock','roomRevision','portraitDigest')},
                               payload=dict(body=dict(pose=[1]),quilt={},textiles={})),
                 cameraBases=dict(eyes={},phone={},follow={},room={},eyePosition=[0,1,0]))
        self.source=scenes.save_retained(self.w,self.data,gzip.compress(json.dumps(doc).encode()))
        self.doc=doc
    def req(self,i):
        matrix=self.camera['matrix'][:];matrix[12]=i*.2
        return dict(id=f'{i:032x}',lens='room',width=32,height=48,sourceId=self.source['id'],sourceClock=self.source['clock'],
                    view=dict(matrix=matrix,fov=43,near=.03,far=65,focus=1+i*.1,aspect=2/3,yaw=i*.2,pitch=0,zoom=1,panX=0,panY=0))
    def test_five_independent_queued_angles_retain_same_source_after_world_changes(self):
        for i in range(1,6):
            with self.w.db:self.assertEqual(views.request(self.w.db,self.req(i),retained_required=True)['status'],'queued')
        with self.w.db:self.assertEqual(views.request(self.w.db,self.req(1),retained_required=True)['status'],'queued')
        self.assertEqual(self.w.db.execute('select count(*) from owner_view_captures').fetchone()[0],5)
        self.w.s=dict(roomRevision='future',clock=99)
        prior=deepcopy(self.w.s)
        digests=[]
        for i in range(1,6):
            stored=json.loads(self.w.db.execute('select request from owner_view_captures where id=?',(self.req(i)['id'],)).fetchone()[0])
            r=scenes.bind_retained(self.w,self.data,stored,self.source);digests.append(r['digest'])
            doc=json.loads(scenes.read_snapshot(self.data,r['digest']))
            self.assertEqual(doc['physical'],self.doc['physical'])
            self.assertEqual(doc['state']['clock'],12.)
            self.assertEqual(doc['camera']['matrix'][12],i*.2)
            self.assertEqual(doc['requestId'],self.req(i)['id'])
            self.assertEqual(scenes.bind_retained(self.w,self.data,stored,self.source),r)
        self.assertEqual(len(set(digests)),5)
        self.assertEqual(list(scenes._path(self.data,self.source['digest']).parent.glob('*.gz')),[scenes._path(self.data,self.source['digest'])])
        self.assertEqual(self.w.s,prior)
        scenes.prune_retained(self.w,self.data,set())
        self.assertTrue(scenes._path(self.data,self.source['digest']).exists())
        for i,r in enumerate(digests,1):
            scenes.discard(self.w.db,self.data,self.req(i)['id'])
            self.assertFalse(scenes._overlay(self.data,r).exists())
        scenes.prune_retained(self.w,self.data,set())
        self.assertFalse(scenes._path(self.data,self.source['digest']).exists())
    def test_unavailable_click_persisted_and_legacy_unbound_not_recreated(self):
        req=dict(self.req(1),sourceId='f'*32)
        with self.w.db:self.assertEqual(views.request(self.w.db,req,retained_required=True)['status'],'failed')
        self.assertIn('unavailable',views.status(self.w.db,req['id'])['error'])
        old=self.req(2);old.pop('sourceId');old.pop('sourceClock')
        with self.w.db:views.request(self.w.db,old)
        before=self.w.db.execute('select request from owner_view_captures where id=?',(old['id'],)).fetchone()[0]
        views.reconcile_unbound(self.w,self.data)
        self.assertEqual(views.status(self.w.db,old['id'])['status'],'failed')
        self.assertEqual(self.w.db.execute('select request from owner_view_captures where id=?',(old['id'],)).fetchone()[0],before)
        self.assertEqual(self.w.db.execute('select count(*) from photos').fetchone()[0],0)
    def test_same_id_cannot_replace_angle(self):
        req=self.req(1)
        with self.w.db:views.request(self.w.db,req,retained_required=True)
        changed=deepcopy(req);changed['view']['matrix'][12]+=.1
        with self.assertRaisesRegex(ValueError,'conflict'):views.request(self.w.db,changed,retained_required=True)


    def test_actual_distinct_material_sources_retain_old_shutter_across_ack_and_restart(self):
        import os,subprocess
        provider=Path(__file__).resolve().parents[1]
        subprocess.run(['node','--test','tests/accepted-capture-boundary.test.mjs'],cwd=provider,check=True,
                       env={**os.environ,'ROOM_CAPTURE_AB_TEST_DIR':str(self.data)},capture_output=True)
        docs=[json.loads((self.data/f'source-{i}.json').read_text()) for i in range(2)]
        self.assertEqual(docs[0]['state']['clock'],docs[1]['state']['clock'])
        self.assertNotEqual(docs[0]['state']['quiltSurface']['seq'],docs[1]['state']['quiltSurface']['seq'])
        self.w.s={'roomRevision':'neutral'}
        source=[]
        def add(i):
            doc=docs[i];source.append(scenes.save_retained(self.w,self.data,gzip.compress(json.dumps(doc,separators=(',',':')).encode())))
            with self.w.db:scenes.capture_delivered(self.w.db,'viewer',source[i]['id'])
        add(0)
        def request(i,s,view):
            return dict(id=f'{i+100:032x}',lens='room',width=32,height=48,sourceId=source[s]['id'],sourceClock=source[s]['clock'],view=view)
        first=request(1,0,docs[0]['testView'])
        second=request(2,0,docs[0]['testView2'])
        with self.w.db:views.request(self.w.db,first,retained_required=True)
        self.assertEqual(views.pending_source(self.w.db),first['id'])
        add(1)
        third=request(3,1,docs[1]['testView'])
        with self.w.db:
            # Earlier/current ACK cannot erase a newer in-flight delivery.
            scenes.acknowledge_delivery(self.w.db,'viewer',source[0]['id'],set())
            # B painted while second A shutter POST has not been delivered.
            scenes.acknowledge_delivery(self.w.db,'viewer',source[1]['id'],{source[0]['id']})
        scenes.prune_retained(self.w,self.data,set())
        self.assertTrue(all(scenes._path(self.data,x['digest']).is_file() for x in source))
        # Browser refresh after B ACK; its exact A request is retried by ID.
        self.w.db.close();db=sqlite3.connect(self.data/'room.sqlite');db.row_factory=sqlite3.Row
        self.addCleanup(db.close);self.w.db=db
        for req in (first,second,third,second,third):
            with db:self.assertEqual(views.request(db,req,retained_required=True)['status'],'queued')
        self.assertEqual(db.execute('SELECT count(*) FROM owner_view_captures').fetchone()[0],3)
        digests=[]
        for req,i in ((first,0),(second,0),(third,1)):
            r=scenes.bind_retained(self.w,self.data,req,source[i])
            self.assertEqual(scenes.bind_retained(self.w,self.data,req,source[i]),r)
            frozen=json.loads(scenes.read_snapshot(self.data,r['digest']))
            self.assertEqual(frozen['physical'],docs[i]['physical'])
            self.assertEqual(frozen['state']['quiltSurface']['seq'],docs[i]['state']['quiltSurface']['seq'])
            self.assertEqual(frozen['camera']['matrix'],req['view']['matrix'])
            digests.append(r['digest'])
        self.assertEqual(len(set(digests)),3)
        with db:scenes.acknowledge_delivery(db,'viewer',source[1]['id'],set())
        scenes.prune_retained(self.w,self.data,set())
        self.assertTrue(scenes._path(self.data,source[0]['digest']).is_file(),'durable request ref protects A after pending ACK clears')
