"""Real TLS, masked WebSocket frames, and the resident's local camera stream."""
import base64
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import socket
import ssl
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch

import lan
import server


class LiveSocket(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.data = Path(directory.name)
        cls.resident = server.Resident(cls.data)
        cls.addClassCleanup(cls.resident.world.db.close)
        local = server.Server(cls.resident, 0)
        network = (ipaddress.ip_interface('127.0.0.1/8'), 'test.local', 'pin')
        settings = patch.multiple(lan, PORT=0, UPSTREAM=local.server_address, discover=lambda: network)
        settings.start()
        cls.addClassCleanup(settings.stop)
        cls.proxy = lan.OwnerServer(cls.data, *network)
        for srv in (local, cls.proxy):
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            cls.addClassCleanup(srv.server_close)
            cls.addClassCleanup(srv.shutdown)
        cls.context = ssl.create_default_context(cafile=str(cls.data/'lan/room.crt'))

    def connect(self, path='/api/live', origin='same', expected=101):
        sock = socket.create_connection(self.proxy.server_address, timeout=3)
        self.sock = self.context.wrap_socket(sock, server_hostname='127.0.0.1')
        self.addCleanup(self.sock.close)
        self.stream = self.sock.makefile('rb')
        self.addCleanup(self.stream.close)
        host = '127.0.0.1:' + str(self.proxy.server_port)
        key = base64.b64encode(os.urandom(16)).decode()
        value = 'https://' + host if origin == 'same' else origin
        extra = f'Origin: {value}\r\n' if value else ''
        self.sock.sendall((f'GET {path} HTTP/1.1\r\nHost: {host}\r\n{extra}'
                           'Connection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\n'
                           f'Sec-WebSocket-Key: {key}\r\n\r\n').encode())
        self.assertEqual(int(self.stream.readline().split()[1]), expected)
        headers = http.client.parse_headers(self.stream)
        if expected == 101:
            digest = hashlib.sha1((key+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()
            self.assertEqual(headers['Sec-WebSocket-Accept'], base64.b64encode(digest).decode())

    def send(self, message, kind=1):
        data = message if isinstance(message, bytes) else json.dumps(message).encode()
        mask = os.urandom(4)
        size = bytes([128+len(data)]) if len(data) < 126 else b'\xfe' + struct.pack('!H',len(data))
        self.sock.sendall(bytes([128+kind])+size+mask+bytes(b ^ mask[i%4] for i,b in enumerate(data)))

    def read(self, kind=2):
        h, n = self.stream.read(2)
        self.assertEqual(h, 128+kind)
        self.assertLess(n, 128)
        if n >= 126:
            n = int.from_bytes(self.stream.read(2 if n == 126 else 8), 'big')
        data = self.stream.read(n)
        self.assertEqual(len(data), n)
        if kind != 2:
            return data
        total, size = struct.unpack('!II', data[:8])
        self.assertEqual(total, len(data)-4)
        return json.loads(data[8:8+size]), data[8+size:]

    def setUp(self):
        self.controls = dict(viewer=os.urandom(16).hex(), lens='room', yaw=0, pitch=0, zoom=1, aspect=.7)

    def login(self, key):
        self.connect()
        self.send(dict(auth='Bearer '+key, controls=self.controls))

    def test_live_owner_single_socket_updates_controls_and_receives_jpegs(self):
        self.login(self.resident.keys['owner'])
        meta, jpeg = self.read()
        self.assertTrue(meta['waiting'])
        self.assertEqual(jpeg, b'')
        self.send(b'hello', 9)
        self.assertEqual(self.read(10), b'hello')
        self.send(dict(ack=meta['seq']))
        self.send(dict(controls=dict(self.controls,lens='follow',yaw=.2)))
        meta, _ = self.read()
        self.assertEqual(meta['lens'], 'follow')
        for n in (900, 85000):
            jpeg = b'\xff\xd8'+b'x'*n+b'\xff\xd9'
            with self.resident.world.lock:
                camera = self.resident.viewers[self.controls['viewer']]
                self.assertEqual(camera.observer['yaw'], .2)
                camera.accept_observer(camera.observer['id'],self.resident.world.s['roomRevision'],'',jpeg)
            result, payload = self.read()
            self.assertEqual(payload, jpeg)
            self.assertGreater(result['seq'], meta['seq'])
            meta = result
        self.send(dict(controls=dict(self.controls,viewer='d'*32)))
        self.assertEqual(self.read(8),struct.pack('!H',1008))

    def test_revoked_pair_closes_before_next_record(self):
        device = lan.exchange(self.data,lan.invite(self.data))
        self.login(device)
        self.read()
        (self.data/'lan'/'paired.json').unlink()
        self.assertEqual(self.read(8),struct.pack('!H',1008))

    def test_motion_only_during_gaps_and_never_includes_private_state(self):
        self.login(self.resident.keys['owner'])
        first, payload = self.read()
        self.assertEqual(payload, b'')
        self.assertTrue(first['waiting'])
        pose = first['motion']
        self.assertTrue({'x','z','clock','action','hair','outfit'} <= pose.keys())
        self.assertFalse({'target','handset','screen','last','intent','phoneTask','activity'} & pose.keys())
        self.assertGreater(self.read()[0]['motion']['clock'], pose['clock'])
        jpeg = b'\xff\xd8motion\xff\xd9'
        with self.resident.world.lock:
            camera = self.resident.viewers[self.controls['viewer']]
            camera.accept_observer(camera.observer['id'], self.resident.world.s['roomRevision'],'',jpeg)
        meta, payload = self.read()
        self.assertEqual(payload, jpeg)
        self.assertNotIn('motion', meta)
        self.assertNotIn('motion', self.read()[0])  # still fresh at the 1 s heartbeat
        late, payload = self.read()
        self.assertEqual(payload,b'')
        self.assertGreater(late['motion']['clock'],pose['clock'])
        self.send(b'',8)

    def test_https_stream_fallback_sends_small_records_and_rechecks_pair(self):
        device = lan.exchange(self.data, lan.invite(self.data))
        conn = http.client.HTTPSConnection(*self.proxy.server_address, context=self.context, timeout=3)
        self.addCleanup(conn.close)
        conn.request('POST','/api/observer',json.dumps(dict(self.controls,stream=True,waitForFrame=True)),
                     {'Authorization':'Bearer '+device,'Content-Type':'application/json'})
        with conn.getresponse() as response:
            self.assertEqual(response.status, 200)
            self.assertTrue(response.will_close)
            self.assertEqual(response.headers.get_content_type(),'application/x-room-stream')
            def record():
                length = int.from_bytes(response.read(4),'big')
                payload = response.read(length)
                n = int.from_bytes(payload[:4],'big')
                return json.loads(payload[4:4+n]), payload[4+n:]
            self.assertTrue(record()[0]['waiting'])
            jpeg = b'\xff\xd8test\xff\xd9'
            with self.resident.world.lock:
                camera = self.resident.viewers[self.controls['viewer']]
                camera.accept_observer(camera.observer['id'], self.resident.world.s['roomRevision'],'',jpeg)
            self.assertEqual(record()[1],jpeg)
            (self.data/'lan'/'paired.json').unlink()
            self.assertEqual(response.read(4),b'')

    def test_origin_path_and_role_restrictions(self):
        self.connect(origin=None, expected=400)
        self.connect(origin='https://foreign.invalid', expected=403)
        self.connect(path='/api/live?key=x', expected=404)
        for key in (self.resident.keys['phone'], self.resident.keys['renderer'], 'invalid'):
            self.login(key)
            self.assertEqual(self.read(8),struct.pack('!H',1008))
        self.connect()
        self.sock.sendall(b'\x81\x00')
        self.assertEqual(self.read(8),struct.pack('!H',1008))
        self.connect()
        self.sock.sendall(b'\x81\xfe\x7f\xff')
        self.assertEqual(self.read(8),struct.pack('!H',1008))

    def test_android_push_and_private_clear(self):
        import time
        svc=self.resident
        dev=svc.world.device
        with svc.world.lock:
            dev.ui=dict(view='a'*64,sensitive=False,package='example',nodes=[])
            dev.seen=time.time()
            svc.screen_view=dev.ui['view']
            svc.screen_at=dev.seen
            svc.screen=b'\x89PNG\r\n\x1a\n'+b'x'*1600000
        try:
            self.connect()
            self.send(dict(auth='Bearer '+svc.keys['owner'],controls={'android':True}))
            meta,png=self.read()
            self.assertEqual(meta['view'],'a'*64)
            self.assertEqual(png,svc.screen)
            with svc.world.lock:
                dev.ui['sensitive']=True
                svc.phone_ready.set()
                svc.phone_ready=threading.Event()
            meta,png=self.read()
            self.assertIsNone(meta['view'])
            self.assertEqual(png,b'')
        finally:
            with svc.world.lock:
                dev.seen=svc.screen=svc.screen_view=None

    def test_paired_play_capture(self):
        svc=self.resident
        jpeg=b'\xff\xd8sample\xff\xd9'
        def send(private,pixels):
            meta=json.dumps(dict(device='play',physical=False,package='example',view='b'*64,
                                 sensitive=private,nodes=[])).encode()
            from contextlib import closing
            with closing(http.client.HTTPConnection(*lan.UPSTREAM,timeout=4)) as conn:
                conn.request('POST','/api/handset',struct.pack('>I',len(meta))+meta+pixels,
                             {'Authorization':'Bearer '+svc.keys['phone'],'Content-Type':'application/x-room-android'})
                res=conn.getresponse()
                res.read()
                return res.status
        try:
            self.assertEqual(send(False,jpeg),200)
            self.connect()
            self.send(dict(auth='Bearer '+svc.keys['owner'],controls={'android':True}))
            self.assertEqual(self.read()[1],jpeg)
            self.assertEqual(send(True,jpeg),409)
            self.assertEqual(send(True,b''),200)
            self.assertIsNone(self.read()[0]['view'])
            self.assertIsNone(svc.screen)
        finally:
            with svc.world.lock:
                svc.world.device.seen=svc.screen=svc.screen_view=None

    def test_phone_cannot_subscribe(self):
        self.connect()
        self.send(dict(auth='Bearer '+self.resident.keys['phone'],controls={'android':True}))
        self.assertEqual(self.read(8),struct.pack('!H',1008))
