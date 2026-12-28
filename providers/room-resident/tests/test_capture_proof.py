"""Private Studio transport, continuity and inference source tests.

These neutral plane packets test custody. They are not measurements of the
resident's solver. Set ROOM_TEST_SPARSE_CYCLES=1 to trace them in Blender.
"""
import contextlib
import gzip
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import struct
import tempfile
import types
import zipfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import auto_media_pipeline as auto
import camera_roll as roll
import capture_control
import capture_proof as proof
from photo_transform import PhotoJobs
import capture_refinement
import production_video
import remote_cycles
import studio
from test_remote_cycles import packet,recording
import test_sparse_capture


def digest(data):
    return hashlib.sha256(data).hexdigest()


def source(count,indices):
    return dict(version=1,requestId='a'*32,created=60.5,status='queued',indices=indices,
                frames=[dict(frame=i,sourceFrame=0,clock=2.5,capturedAt=61.0,
                             digest=digest(b'{}'),bytes=2) for i in range(count)])


def scene(ordinal,index,**changes):
    blob=packet(ordinal)
    end=4+int.from_bytes(blob[:4],'little')
    meta=json.loads(blob[4:end])
    meta['pose']={'Nose':dict(pixel=[10,10],inFrame=True)}
    stamp=dict(version=1,requestId='a'*32,status='resolved',frame=index,sourceFrame=0,capturedAt=61.,clock=2.5,digest=digest(b'{}'),
               refinementMs=3.5,material=dict(status='resolved',before=dict(strain=.5),after=dict(strain=.3)),
               contact=dict(status='resolved',metrics=dict(segments=111)))
    stamp.update(changes)
    head=json.dumps(dict(meta,refinement=stamp)).encode()
    return struct.pack('<I',len(head))+head+blob[end:]


class PhysicalCapture(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work=Path(temp.name)
        self.plan=dict(recording(),capturePhysical=source(3,[0,2]),rayKeyframes=[0,2])

    def test_offline_module_graph(self):
        seen=set()
        def visit(name):
            if name in seen:return
            seen.add(name)
            self.assertIn(name,studio.REPLAY_ASSETS)
            if not name.endswith('.js'):return
            code=(studio.HERE/'web'/name).read_text()
            for module in re.findall(r"""(?:from\s*|import\s*\()['"]\./([^'"]+)""",code):
                visit(module)
        visit('film.js')

    def test_snapshot_delivery_bound_to_private_job(self):
        data=self.work/'data'
        path=capture_refinement._path(data,digest(b'{}'))
        path.parent.mkdir(parents=True)
        path.write_bytes(gzip.compress(b'{}'))
        with studio.feed(self.work,self.plan,data/'models/releases/enrolled',data=data) as server:
            def get(key,token=server.key):
                conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5)
                try:
                    conn.request('GET','/physical/'+key,headers={'Authorization':'Bearer '+token})
                    response=conn.getresponse()
                    return response.status,response.read()
                finally:conn.close()
            self.assertEqual(get(digest(b'{}')), (200,b'{}'))
            self.assertEqual(get(digest(b'{}'),'invalid')[0],403)
            self.assertEqual(get(digest(b'[]'))[0],404)
            path.write_bytes(gzip.compress(b'[]'))
            self.assertEqual(get(digest(b'{}'))[0],409)
            self.assertTrue(server.failed.is_set())

    def test_resident_still_rejects_unresolved_before_cycles(self):
        plan=dict(self.plan,kind='photo',frames=1,capturePhysical=source(1,[0]))
        plan.pop('rayKeyframes')
        with studio.feed(self.work,plan,self.work) as server:
            conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5)
            self.addCleanup(conn.close)
            conn.request('POST','/frame/0',scene(0,0,material=dict(status='unresolved')),
                         {'Authorization':'Bearer '+server.key})
            self.assertEqual(conn.getresponse().status,409)
            self.assertTrue(server.failed.is_set())
            self.assertFalse(server.ready.is_set())
            self.assertFalse((self.work/'0.bin').exists())
        plan['capturePhysical']['frames']=[]
        with self.assertRaisesRegex(studio.CameraError,'Unresolved'):
            studio.render(self.work,plan,self.work,threading.Event(),lambda i:False)

    def test_scheduled_geometry_replay_and_frozen_clip_prefix(self):
        rows=proof.schedule(self.plan)
        self.assertEqual(list(rows),[0,2])
        self.assertEqual(rows[2]['sourceFrame'],0)
        self.assertEqual(proof.schedule(dict(self.plan,traceIndices=[],rawReplay=True)),{})
        with self.assertRaises(ValueError):
            proof.schedule(dict(self.plan,traceIndices=[]))
        replay,settings=remote_cycles.clip_plan(self.plan,dict(startFrame=0,frames=2))
        self.assertEqual(list(proof.schedule(replay)),[0])
        self.assertEqual(len(replay['capturePhysical']['frames']),2)
        self.assertNotIn('capturePhysical',settings)
        target=self.work/'1.bin'
        for field,bad in [('clock',0),('digest','b'*64),('requestId','b'*32),('status','unresolved'),
                          ('frame',1),('refinementMs',-1),('contact',dict(status='unresolved'))]:
            with self.subTest(field=field),self.assertRaises(ValueError):
                target.write_bytes(scene(1,2,**{field:bad}))
                proof.admit(self.plan,rows,target,1,2)
        target.write_bytes(scene(1,2))
        with self.assertRaisesRegex(ValueError,'camera'):
            proof.admit(self.plan,rows,target,1,2,dict(camera=dict(fov=90)))
        proof.admit(self.plan,rows,target,1,2)
        target.write_bytes(scene(1,2,refinementMs=1.05))
        proof.admit(self.plan,rows,target,1,2)
        target.write_bytes(target.read_bytes()+b'changed')
        with self.assertRaisesRegex(ValueError,'geometry changed'):
            proof.admit(self.plan,rows,target,1,2)

    def test_zero_time_receipt_retains_numerical_provenance_not_private_fields(self):
        rows=proof.schedule(self.plan)
        target=self.work/'0.bin'
        material=dict(status='resolved',method='zero-time-reconstruction',physicalSeconds=0,substeps=0,
                      normalForceSource='retained-source-only',
                      reconstruction=dict(status='resolved',staticDeltaJ=-.001,velocityErrorMps=0,
                                          components=[dict(deltaJ=-.001,articles=['private'])],
                                          staticAttachments=dict(checked=True,failedSeams=0)))
        target.write_bytes(scene(0,0,material=material))
        proof.admit(self.plan,rows,target,0,0)
        saved=json.loads((self.work/'0.physical.json').read_text())['material']
        self.assertEqual(saved['method'],'zero-time-reconstruction')
        self.assertEqual(saved['physicalSeconds'],0)
        self.assertEqual(saved['normalForceSource'],'retained-source-only')
        self.assertEqual(saved['reconstruction']['components'],[dict(deltaJ=-.001)])
        self.assertEqual(saved['reconstruction']['staticAttachments']['failedSeams'],0)

    @unittest.skipUnless(os.getenv('ROOM_TEST_SPARSE_CYCLES')=='1','Requires Blender Cycles')
    def test_still_published_with_proof_and_checked_before_inference(self):
        db=sqlite3.connect(self.work/'room.sqlite')
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        db.execute('CREATE TABLE photos(id TEXT PRIMARY KEY,image BLOB,source TEXT)')
        roll.init(db)
        key='a'*32
        db.execute('INSERT INTO photos VALUES(?,?,?)',(key,b'original','renderer'))
        world=types.SimpleNamespace(db=db,lock=threading.RLock(),s={'clock':42})
        plan=dict(kind='photo',lens='rear',frames=1,fps=24,width=64,height=48,samples=1,
                  renderProfile='v2',models=[],portraitDigest=None,state=dict(clock=2.5),
                  controlData='union-v1',capturePhysical=source(1,[0]))
        roll.enqueue(db,key,61.,plan)
        db.commit()
        real=studio.child
        @contextlib.contextmanager
        def child(cmd,log):
            if '--background' in cmd:
                with real(cmd,log) as proc:yield proc
            else:
                url=urlsplit(cmd[-1])
                with contextlib.closing(http.client.HTTPConnection(url.hostname,url.port,timeout=5)) as conn:
                    conn.request('POST','/frame/0',scene(0,0),{'Authorization':'Bearer '+url.fragment})
                    self.assertEqual(conn.getresponse().status,204)
                yield types.SimpleNamespace(poll=lambda:0)
        with patch.object(studio,'child',child):
            studio.develop(world,self.work,studio.claim(world),threading.Event())
        row=db.execute('SELECT * FROM renders').fetchone()
        self.assertEqual(row['status'],'ready',row['error'])
        self.assertEqual(world.s,{'clock':42})
        self.assertEqual(row['created'],61.)
        self.assertEqual(db.execute('SELECT image FROM photos').fetchone()[0],b'original')
        result=proof.validate_result(json.loads(row['recipe']))
        self.assertEqual(result['requestId'],key)
        self.assertEqual(result['refinementMs'],3.5)
        self.assertGreater(result['renderMs'],0)
        jobs=PhotoJobs(self.work)
        with patch('photo_transform.executable'),patch('photo_transform.model_snapshot'),patch.object(jobs,'ensure_worker'):
            job=jobs.queue_photo(db,key,dict(requestId='b'*32,variant='rendered'))
            self.assertEqual(digest((jobs.folder(job['id'])/'input.jpg').read_bytes()),result['frames'][0]['sha256'])
            self.assertEqual(job['strength'],.45)
            (roll.gallery(self.work)/(key+'.jpg')).write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'physical exposure'):
                jobs.queue_photo(db,key,dict(requestId='c'*32,variant='rendered',promptText='Other request'))

    @unittest.skipUnless(os.getenv('ROOM_TEST_SPARSE_CYCLES')=='1','Requires Blender Cycles')
    def test_sparse_cycles_and_resume_with_verified_inputs(self):
        replay=test_sparse_capture.SparseCapture()
        replay.setUp()
        self.addCleanup(replay.doCleanups)
        indices=replay.plan['rayKeyframes']
        replay.plan['capturePhysical']=source(replay.plan['frames'],indices)
        with patch.object(test_sparse_capture,'packet',lambda ordinal:scene(ordinal,indices[ordinal])):
            self.assertTrue(replay.render())
            rays=replay.work/'rays'
            first=(rays/'000000.png').stat().st_mtime_ns
            (rays/'000002.png').unlink()
            self.assertTrue(replay.render())
            self.assertEqual(first,(rays/'000000.png').stat().st_mtime_ns)
            self.assertEqual(replay.runs,['replay',(0,3),(2,3)])
        summary=proof.validate_result(replay.plan)
        retained=dict(replay.plan,rawDeleted=True)
        del retained['capturePhysical']
        self.assertEqual(proof.validate_result(retained),summary)
        self.assertEqual(summary['refinementMs'],len(indices)*3.5)
        self.assertGreater(summary['renderMs'],0)
        self.assertEqual([r['frame'] for r in summary['frames']],indices)
        master,_=studio.encode(replay.work,replay.plan)
        info=dict(replay.plan,sourceCaptureId=replay.uid,sourceSha256=digest(master.read_bytes()))
        folder=replay.data/'Gallery'
        folder.mkdir(exist_ok=True)
        master.replace(folder/(replay.uid+'.mp4'))
        archive=folder/(replay.uid+'.controls.zip')
        capture_control.bundle(replay.work/'controls',info,archive,ray_folder=rays)
        with zipfile.ZipFile(archive) as z:
            self.assertEqual(json.loads(z.read('manifest.json'))['physicalReceipt'],summary)
        replay.db.execute("UPDATE renders SET recipe=?,status='ready',completed=96",(json.dumps(replay.plan),))
        replay.db.commit()
        world=types.SimpleNamespace(db=replay.db,lock=threading.RLock())
        with patch('photo_transform.executable'),patch('photo_transform.model_snapshot'),patch.object(PhotoJobs,'ensure_worker'):
            self.assertTrue(auto.queue_ready(world,replay.data))
        jobs=PhotoJobs(replay.data)
        job=jobs.read(replay.plan['autoPipelineJob'])
        path=jobs.folder(job['id'])
        files,_=production_video.ray_inputs(path,job,indices,lambda:None)
        self.assertEqual([digest(f.read_bytes()) for f in files],[r['sha256'] for r in summary['frames']])
        with self.assertRaisesRegex(ValueError,'physical exposures'):
            production_video.ray_inputs(path,dict(job,physicalReceiptDigest='bad'),indices,lambda:None)
        (rays/'000000.png').write_bytes(b'bad output')
        with self.assertRaisesRegex(studio.CameraError,'verification'):
            replay.render()
