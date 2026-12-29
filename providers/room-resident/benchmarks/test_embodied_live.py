"""Exercise the probe on a temporary service with a synthetic observer and no studio."""
import argparse
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest

from PIL import Image

from benchmarks import embodied_live as probe


class EmbodiedProbe(unittest.TestCase):
    def test_durable_replay_needs_only_sqlite_and_omits_camera(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            db=sqlite3.connect(Path(tmp)/'room.sqlite')
            self.addCleanup(db.close)
            db.execute('CREATE TABLE state(id INTEGER PRIMARY KEY,data TEXT)')
            db.execute('CREATE TABLE owner_capture_sources(receipt TEXT)')
            db.execute("INSERT INTO state VALUES(1,?)",(json.dumps(dict(physicalEpoch='a',
                _wardrobeCheckpoint=dict(sha256='stable',frameClock=42),
                quiltSurface=dict(materialClock=dict(acceptedSteps=4)))),))
            db.execute("INSERT INTO owner_capture_sources VALUES(?)",
                       (json.dumps(dict(id='c'*32,clock=42,cameraBases='excluded')),))
            db.commit()
            result=probe.durable_window(Path(tmp),.01,.005)
            self.assertGreaterEqual(len(result['samples']),2)
            self.assertEqual(result['firstArchive']['clock'],42)
            self.assertNotIn('excluded',str(result))
            self.assertEqual(result['observedChanges'],dict(wardrobe=0,wardrobeClock=0,motionClock=None,quiltSteps=0))

    def test_redraw_is_not_a_body_update(self):
        rows=[dict(at=i,state={'fitSamples':0},physical={'wardrobeClock':3,'quiltSteps':2},
                   eye={'renderedAt':i,'sourceId':'same'},android={}) for i in range(4)]
        result=probe.summary(rows)
        self.assertEqual(result['eyeRenderChanges'],3)
        self.assertEqual(result['eyeSourceChanges'],0)
        self.assertEqual(result['bodyChanges'],0)
        self.assertEqual(result['quiltDelta'],0)
        self.assertIsNone(result['motionChanges'])
        self.assertIsNone(result['androidChanges'])

    @unittest.skipUnless(os.environ.get('CHROME'),'requires CHROME and Room browser dependencies')
    def test_browser_burst_and_reconnect(self):
        import server
        with tempfile.TemporaryDirectory() as tmp:
            data=Path(tmp)/'data'
            service=server.Resident(data)
            service.portrait='f'*64
            service.presentation_session='e'*32
            w=service.world
            source=dict(id='b'*32,digest='c'*64,capturedAt=time.time()-120,clock=18.,cameraBases={})
            with w.lock,w.db:
                w.db.execute("INSERT INTO owner_capture_sources VALUES(?,?)",(source['id'],json.dumps(source)))
            httpd=server.Server(service,0)
            threading.Thread(target=httpd.serve_forever,daemon=True).start()

            def publish():
                last=None
                while not service.stop.wait(.025):
                    with w.lock:
                        for viewer in service.viewers.values():
                            d=viewer.observer_demand()
                            if not d:
                                continue
                            pose=server.camera_pose(d)
                            if last==(d['id'],pose):
                                continue
                            last=d['id'],pose
                            matrix=[int(i%5==0) for i in range(16)]
                            matrix[12]=d['yaw']
                            display=dict(lens='room',width=160,height=120,view=dict(
                                fov=43,near=.01,far=30,aspect=4/3,focus=2,matrix=matrix))
                            img=io.BytesIO()
                            Image.new('RGB',(160,120),(int(120+80*d['yaw']),80,130)).save(img,'JPEG')
                            viewer.accept_observer(d['id'],w.s['roomRevision'],'',img.getvalue(),
                                pose=json.dumps(pose),capture_source=dict(source,display=display),
                                presentation=dict(poseAt=source['capturedAt'],bodyClock=18.,materialPending=True))
            thread=threading.Thread(target=publish,daemon=True)
            thread.start()
            try:
                for real in (False,True):
                    if real:
                        import resident_eye
                        # One old, explicitly retained eye source. Polling it
                        # should increase its measured age without counting new frames.
                        camera=dict(matrix=[int(i%5==0) for i in range(16)],near=.01,far=5,fov=43)
                        receipt=dict(source,cameraBases={'eyes':camera},portraitDigest=service.portrait,
                                     physicalEpoch=w.s.get('physicalEpoch'),roomRevision=w.s['roomRevision'])
                        marker=dict(camera=camera,renderedAt=time.time(),id=receipt['id'],clock=18.,
                                    revision=receipt['roomRevision'],pending=True,outfit=service.fitting())
                        stream=io.BytesIO()
                        Image.new('RGB',(20,10),'teal').save(stream,'JPEG')
                        with w.lock:
                            resident_eye.accept(service,stream.getvalue(),receipt,marker,time.time())
                    args=argparse.Namespace(port=httpd.server_port,data=data,seconds=2,
                        captures=3,live_captures=real,timeout=5,interval=.5)
                    result=probe.run(args)
                    ui=result['owner']
                    self.assertTrue(ui.get('reconnected'),ui)
                    self.assertEqual(len([c for c in ui['controls'] if c.get('controlToImageMs')]),4,ui)
                    self.assertEqual(ui['distinctIds'],3,ui)
                    self.assertEqual(ui['clockCount'],1)
                    self.assertEqual(ui['sourceCount'],1)
                    for r in ui['captures']:
                        for key in ('observedAfterReload','sourceMatched','displayMatched','persistedExactly'):
                            self.assertTrue(r[key],r)
                    with w.lock:
                        self.assertEqual(w.db.execute('SELECT count(*) FROM owner_view_captures').fetchone()[0],
                                         3 if real else 0)
                    if real:
                        stats=result['summary']
                        self.assertGreater(stats['eyeVerifiedSamples'],1)
                        self.assertEqual(stats['eyeSourceChanges'],0)
                        self.assertEqual(stats['eyeRetainedSamples'],stats['eyeVerifiedSamples'])
                        self.assertGreater(stats['eyeSourceAgeSecondsMedian'],120)
                    else:
                        self.assertFalse(any(s['eye'].get('identified') for s in result['samples']))
            finally:
                service.stop.set()
                thread.join()
                httpd.shutdown()
                httpd.server_close()
                w.db.close()


if __name__=='__main__':
    unittest.main()
