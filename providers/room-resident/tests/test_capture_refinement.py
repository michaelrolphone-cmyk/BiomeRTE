"""Receipt and immutable recording boundary tests with no model access."""
from copy import deepcopy
import gzip
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
from types import SimpleNamespace
import unittest

import capture_refinement as scenes


class AcceptedExposure(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.key = 'b' * 32
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        scenes.init(self.db)
        self.db.execute('CREATE TABLE owner_view_captures(id TEXT,status TEXT,request TEXT)')
        self.action = dict(id=self.key,action='photo',target='front')
        self.world = SimpleNamespace(db=self.db,lock=threading.RLock(),
                                     s=dict(activity=self.action,roomRevision=7))
        self.plan = dict(frames=1,state=dict(clock=9.),kind='photo',lens='front',
                         portraitDigest='e'*64,sourceStrength=.52,
                         adapters=[dict(name='owner',weight=.75)])
        self.camera = dict(lens='front',matrix=[float(i%5 == 0) for i in range(16)],
                           fov=76,near=.012,far=35,focus=.45)

    def doc(self, frame=0):
        state = dict(clock=9.+frame/24,roomRevision=7,portraitDigest=self.plan['portraitDigest'],
                     actionId=self.key)
        return dict(version=1,requestId=self.key,frame=frame,capturedAt=101.+frame/24,
                    camera=deepcopy(self.camera),state=state,
                    physical=dict(format='room-physical/1',identity=state.copy(),
                                  payload=dict(body=dict(pose=[1]),quilt={},textiles={})))

    def save(self, doc):
        return scenes.save(self.world,self.root,gzip.compress(json.dumps(doc).encode(),mtime=0))

    def manifest(self):
        return scenes.manifest(self.db,self.key,100.,self.plan)

    def test_immutable_storage_and_cleanup(self):
        doc = self.doc()
        before = deepcopy((self.world.s,self.plan))
        receipt = self.save(doc)
        self.assertEqual(receipt,self.save(doc))
        self.assertEqual(receipt['requestId'],self.key)
        self.assertTrue(scenes.has_shutter(self.db,self.key,9.))
        self.assertFalse(scenes.has_shutter(self.db,self.key,10.))
        self.assertFalse(scenes.has_shutter(self.db,'c'*32,9.))
        doc['physical']['payload']['body']['pose'] = [2]
        with self.assertRaisesRegex(ValueError,'replace'):
            self.save(doc)
        record = self.manifest()
        self.assertEqual((record['created'],record['frames'][0]['capturedAt']),(100.,101.))
        self.assertEqual(json.loads(scenes.read_snapshot(self.root,receipt['digest'])),self.doc())
        self.assertEqual(before,(self.world.s,self.plan))
        path = scenes._path(self.root,receipt['digest'])
        path.write_bytes(gzip.compress(b'{}'))
        with self.assertRaisesRegex(ValueError,'Changed'):
            scenes.read_snapshot(self.root,receipt['digest'])
        scenes.discard(self.db,self.root,self.key)
        self.assertFalse(path.exists())
        self.assertEqual(self.manifest()['status'],'unresolved')

    def test_reject_mixed_physical_owner_and_camera(self):
        doc = self.doc()
        doc['physical']['identity']['clock'] += 1
        with self.assertRaises(ValueError):self.save(doc)
        with self.assertRaises(ValueError):self.save(dict(self.doc(),requestId='d'*32))
        with self.assertRaises(ValueError):self.save(dict(self.doc(),requestId='../stale'))
        with self.assertRaises(ValueError):self.save(dict(self.doc(),camera=dict(self.camera,lens='rear')))
        with self.assertRaises(ValueError):self.save(self.doc(1))
        self.save(self.doc())
        self.plan['captureCamera'] = dict(self.camera,focus=2.)
        with self.assertRaisesRegex(ValueError,'differ'):self.manifest()
        self.plan.pop('captureCamera')
        self.plan['state']['clock'] = 9.25
        with self.assertRaisesRegex(ValueError,'differ'):self.manifest()

    def test_sparse_recording_preserves_source_identity_and_both_clocks(self):
        self.world.s = dict(residentRecording=dict(id=self.key,seconds=1,lens='front'),roomRevision=7)
        self.plan.update(kind='video',frames=8)
        original = deepcopy(self.world.s)
        for i in (6,2,4):self.save(self.doc(i))
        result = self.manifest()
        self.assertEqual(self.world.s,original)
        self.assertEqual(result['leadingFrames'],2)
        self.assertEqual(result['accepted'],3)
        self.assertEqual([r['sourceFrame'] for r in result['frames']],[2,2,2,2,4,4,6,6])
        for i,r in enumerate(result['frames']):
            self.assertEqual(r['frame'],i)
            source = self.doc(r['sourceFrame'])
            self.assertEqual((r['clock'],r['capturedAt']),(source['state']['clock'],source['capturedAt']))
        self.plan['portraitDigest'] = 'f'*64
        self.assertEqual(self.manifest()['status'],'unresolved')
        with self.assertRaises(ValueError):self.save(self.doc(24))

    def test_owner_view_is_scoped_to_pending_request(self):
        self.world.s.pop('activity')
        self.db.execute("INSERT INTO owner_view_captures VALUES(?,'queued',?)",
                        (self.key,json.dumps(dict(lens='front'))))
        self.save(self.doc())
        self.db.execute("UPDATE owner_view_captures SET status='ready'")
        with self.assertRaises(ValueError):self.save(self.doc())

    def queued_recording(self):
        import camera_roll as roll
        self.db.row_factory=sqlite3.Row
        roll.init(self.db)
        self.world.s = dict(residentRecording=dict(id=self.key,seconds=1,lens='front'),roomRevision=7)
        self.plan.update(kind='video',frames=8,physicalRequest=self.key,fps=24,samples=17)
        self.save(self.doc(0))
        final=dict(self.doc(7),uploadId='c'*32)
        scenes.register(self.world,final)
        self.assertEqual(scenes.register(self.world,final)['frame'],7)
        self.world.s = dict(roomRevision=8)
        roll.enqueue(self.db,self.key,100.,self.plan)
        self.db.commit()
        return final

    def test_admitted_upload_can_finish_after_recording(self):
        import studio
        final=self.queued_recording()
        saved=deepcopy(self.world.s)
        self.db.execute("INSERT INTO renders(id,created,recipe,status) VALUES('other',101,?,'queued')",
                        (json.dumps(dict(kind='video',frames=8)),))
        self.assertEqual(studio.claim(self.world)['id'],'other')
        self.db.commit()
        self.assertIsNone(studio.claim(self.world))
        with self.assertRaises(ValueError):scenes.register(self.world,final)
        for bad in [dict(final,capturedAt=0.),dict(final,camera=dict(self.camera,focus=1)),
                    dict(final,uploadId='e'*32),dict(final,frame=6)]:
            with self.assertRaises(ValueError):self.save(bad)
        self.assertIsNone(studio.claim(self.world))
        receipt=self.save(final)
        item=studio.claim(self.world)
        plan=json.loads(item['recipe'])
        physical=plan.pop('capturePhysical')
        self.assertEqual(plan,self.plan)
        self.assertEqual(physical['indices'],[0,7])
        self.assertEqual(physical['frames'][7]['digest'],receipt['digest'])
        self.assertEqual(physical['frames'][6]['sourceFrame'],0)
        self.assertEqual(self.world.s,saved)
        with self.assertRaises(ValueError):self.save(final)

    def test_missing_admitted_upload_never_uses_old_pose(self):
        import studio
        final=self.queued_recording()
        self.db.execute('UPDATE capture_uploads SET deadline=0')
        self.assertIsNone(studio.claim(self.world))
        item=self.db.execute('SELECT * FROM renders').fetchone()
        self.assertEqual(item['status'],'failed')
        self.assertEqual(json.loads(item['recipe'])['capturePhysical']['status'],'unresolved')
        with self.assertRaises(ValueError):self.save(final)
        scenes.discard(self.db,self.root,self.key)
        self.assertFalse(scenes.pending(self.db,self.key))
