"""Real TLS relay, retained renderer markers and durable shutter admission."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import gzip
import http.client
import io
import json
import sqlite3
import threading
import time
import unittest
from unittest.mock import patch

from PIL import Image
import capture_refinement as scenes
import lan
import server
import test_lan_socket
import view_capture


class ShutterTransport(unittest.TestCase):
    # Reuse the production TLS/WS fixture and independent server thread.
    setUpClass = classmethod(test_lan_socket.LiveSocket.setUpClass.__func__)
    setUp = test_lan_socket.LiveSocket.setUp
    connect = test_lan_socket.LiveSocket.connect
    login = test_lan_socket.LiveSocket.login
    read = test_lan_socket.LiveSocket.read
    send = test_lan_socket.LiveSocket.send

    def owner(self, path, spec=None):
        with closing(http.client.HTTPSConnection(*self.proxy.server_address,
                                                  context=self.context, timeout=4)) as conn:
            conn.request('POST' if spec else 'GET', path, json.dumps(spec) if spec else None,
                         {'Authorization':'Bearer '+self.resident.keys['owner']})
            response = conn.getresponse()
            return response.status, json.loads(response.read())

    def test_admit_multiple_exact_frames_while_stream_survives_ack_and_reconnect(self):
        resident = self.resident
        world = resident.world
        self.login(resident.keys['owner'])
        self.assertTrue(self.read()[0]['waiting'])
        camera = resident.viewers[self.controls['viewer']]
        matrix = [float(i%5 == 0) for i in range(16)]
        matrix[12:15] = [.7192837639582738, 2.880000000000001, 6.129379483792104]
        width, height = 894, 1280
        view = dict(matrix=matrix, fov=43, near=.03, far=65, focus=4.988222021392569, aspect=width/height)
        display = dict(lens='room', width=width, height=height, view=view)
        state = dict(clock=18.7498, roomRevision=world.s['roomRevision'], portraitDigest=resident.portrait)
        # Full-sized floating point camera bases exercise the 4096-byte live header limit.
        base = dict(view, matrix=[.2398574914817398+i for i in range(16)])
        orbit = dict(fov=43, near=.03, far=65, minDistance=.06, maxDistance=8.3,
                     minPolar=.012, maxPolar=3.1295926535897933, target=matrix[12:15])
        bases = dict(room=orbit, follow=dict(orbit, position=matrix[12:15]), phone=base, eyes=base,
                     eyePosition=matrix[12:15])
        doc = dict(version=1, requestId='a'*32, frame=0, capturedAt=time.time()-125., state=state,
                   camera=dict(view, lens='phone'), cameraBases=bases,
                   physical=dict(format='room-physical/1', identity=state.copy(),
                                 payload=dict(body=dict(pose=[1]), quilt={}, textiles={})))
        source = scenes.save_retained(world, self.data, gzip.compress(json.dumps(doc).encode()))
        image = io.BytesIO()
        Image.new('RGB', (width,height), 'teal').save(image,'JPEG')
        jpeg = image.getvalue()
        resident.presentation_session = 'd'*32
        receipt = dict(session=resident.presentation_session, materialPending=True,
                       poseAt=source['capturedAt'], bodyClock=source['clock'])
        marker = dict(id=source['id'], clock=source['clock'], display=display)
        headers = {'Content-Type':'image/jpeg', 'Authorization':'Bearer '+resident.keys['renderer'],
                   'X-Observer':camera.observer['id'], 'X-Room-Revision':state['roomRevision'],
                   'X-Accepted-Presentation':json.dumps(receipt), 'X-Capture-Source':json.dumps(marker),
                   'X-Observer-Pose':json.dumps([0,0,1,.7])}
        with closing(http.client.HTTPConnection(*lan.UPSTREAM, timeout=3)) as conn:
            conn.request('PUT','/api/observer',jpeg,headers)
            response = conn.getresponse()
            self.assertEqual(response.status,200,response.read())
        limit = time.monotonic()+3.
        while time.monotonic()<limit:
            meta, payload = self.read()
            if payload:break
        else:self.fail('No accepted JPEG arrived')
        self.assertEqual(payload,jpeg)
        self.assertLess(len(json.dumps(meta,separators=(',',':')).encode()),4096)
        self.assertEqual(meta['captureSource']['display'],display)
        self.assertEqual(meta['presentation']['poseAt'],source['capturedAt'])

        # This transition used to close the live WebSocket with code 1008.
        self.controls.update(captureAck=source['id'],capturePending=[source['id']],yaw=.345,
                             panX=.04,panY=-.09)
        self.send(dict(controls=self.controls))
        limit = time.monotonic()+2.
        while camera.observer['yaw']!=.345 and time.monotonic()<limit:time.sleep(.01)
        self.assertEqual(camera.observer['yaw'],.345)
        self.assertEqual(camera.observer['panY'],-.09)

        # The displayed matrix belongs to the prior frame. The new yaw
        # cannot change it while admission or a later replay is pending.
        for i in range(1,6):
            spec = dict(display,id=f'{i:032x}',requestedAt=time.time(),
                        sourceId=source['id'],sourceClock=source['clock'])
            status, admitted = self.owner('/api/view-capture',spec)
            self.assertEqual(status,200)
            self.assertEqual(admitted['status'],'queued')
            self.assertEqual(admitted['sourceDigest'],source['digest'])
            self.assertEqual(admitted['sourceCapturedAt'],source['capturedAt'])
            self.assertEqual(admitted['requestedAt'],spec['requestedAt'])
            self.assertEqual(admitted['view'],view)
            self.assertEqual(self.owner('/api/view-capture/'+spec['id']),(200,admitted))
        self.send(b'',8)
        self.login(resident.keys['owner'])
        self.assertEqual(self.read()[0]['lens'],'room')
        self.assertEqual(self.owner('/api/view-capture',spec),(200,admitted))
        with closing(sqlite3.connect(self.data/'room.sqlite')) as db:
            self.assertEqual(db.execute("select count(*) from owner_view_captures where status='queued'" ).fetchone()[0],5)
            self.assertEqual(db.execute('select count(*) from owner_capture_source_refs').fetchone()[0],5)
        self.send(b'',8)

    def test_slow_transport_never_holds_world_lock_and_replies_only_after_commit(self):
        # Suspend the HTTP handler at the actual read/write edges, not SQLite.
        spec = dict(id='c'*32,lens='room',width=32,height=32,view=dict(zoom=1,aspect=1))
        gate = threading.Event()
        received, replying = threading.Event(), threading.Event()
        read, reply = server.Handler.data, server.Handler.reply
        def stall_read(handler, *args, **kwargs):
            if handler.path=='/api/view-capture':
                received.set()
                gate.wait(3)
                gate.clear()
            return read(handler,*args,**kwargs)
        def stall_reply(handler, *args, **kwargs):
            if handler.path=='/api/view-capture':
                replying.set()
                gate.wait(3)
            return reply(handler,*args,**kwargs)
        with patch.object(server.Handler,'data',stall_read),patch.object(server.Handler,'reply',stall_reply),ThreadPoolExecutor(1) as pool:
            future=pool.submit(self.owner,'/api/view-capture',spec)
            try:
                self.assertTrue(received.wait(2))
                self.assertTrue(self.resident.world.lock.acquire(timeout=.5))
                self.resident.world.lock.release()
                gate.set()
                self.assertTrue(replying.wait(2))
                self.assertTrue(self.resident.world.lock.acquire(timeout=.5))
                self.resident.world.lock.release()
                with closing(sqlite3.connect(self.data/'room.sqlite')) as db:
                    row=db.execute('SELECT status FROM owner_view_captures WHERE id=?',(spec['id'],)).fetchone()
                    self.assertEqual(row,('failed',),'unavailable shutter must already be durable')
            finally:
                gate.set()
            self.assertEqual(future.result()[1]['status'],'failed')

    def test_invalid_observer_receipts_rejected(self):
        for bad in (dict(captureAck='a'*32),dict(captureAck='z'*32,capturePending=[]),
                    dict(captureAck='a'*32,capturePending='wrong'),
                    dict(captureAck='a'*32,capturePending=[None]),
                    dict(captureAck='a'*32,capturePending=[],extra=True)):
            with self.assertRaises(ValueError):
                lan.camera_post('invalid',dict(self.controls,**bad),stream=False)
        view = dict(matrix=[float(i%5==0) for i in range(16)], near=.03, far=65,
                    fov=43, focus=1, aspect=.75)
        display = dict(lens='room',view=view,width=768,height=1024)
        for bad in (dict(display,lens='eyes'),dict(display,width=762),
                    dict(display,view=dict(view,focus=0)),
                    dict(display,view=dict(view,matrix=[float('nan')]*16))):
            with self.assertRaises(ValueError):
                view_capture.displayed_camera(bad,'room')
