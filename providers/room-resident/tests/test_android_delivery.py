"""Exercise authenticated phone and owner sockets without a live device."""
import http.client
import io
import json
from pathlib import Path
import struct
import tempfile
import threading
import time
import unittest

from PIL import Image

import server


class Delivery(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.r=server.Resident(Path(tmp.name))
        self.addCleanup(self.r.world.db.close)
        self.http=server.Server(self.r,0)
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.addCleanup(self.r.stop.set)
        threading.Thread(target=self.http.serve_forever,daemon=True).start()
        im=io.BytesIO()
        Image.new("RGB",(360,640),"blue").save(im,format="JPEG")
        self.jpeg=im.getvalue()
        self.ui=dict(device='play',physical=False,bridgeInstance='test',package='android',
                     view='a'*64,surface='b'*64,width=360,height=640,rotation=0,
                     sensitive=False,blocked='',nodes=[],rawTouch=True,
                     focusWindow=dict(kind='accessibility-window',windowId=8,windowType=3,
                                      package='android',resumedPackage='',rotation=0))
        self.session=self.call('phone','/api/handset/session',b'{"device":"play"}')
        self.assertEqual(self.session.read(1),b'1')
        self.ui['sessionId']=self.session.getheader('X-Handset-Session')

    def call(self,role,path,body=None,mime='application/json'):
        c=http.client.HTTPConnection(*self.http.server_address,timeout=4)
        self.addCleanup(c.close)
        c.request('POST' if body else 'GET',path,body,
                  {'Authorization':'Bearer '+self.r.keys[role],'Content-Type':mime})
        r=c.getresponse()
        self.addCleanup(r.close)
        return r

    def send(self,n,stamp,**kw):
        data=dict(self.ui,frameSequence=n,capturedAt=stamp,**kw)
        meta=json.dumps(data).encode()
        frame=b'' if data['sensitive'] else self.jpeg
        r=self.call('phone','/api/handset',struct.pack('!I',len(meta))+meta+frame,'application/x-room-android')
        self.assertEqual(r.status,200)
        return json.loads(r.read())

    def read_frame(self):
        size,n=struct.unpack('!II',self.stream.read(8))
        return json.loads(self.stream.read(n)),self.stream.read(size-4-n)

    def test_stream_keeps_capture_time_through_transition_and_protection(self):
        now=time.time()
        self.send(1,now-.3,captureTiming={'screenshotMs':17,'transportMs':5})
        self.stream=self.call('owner','/api/observer',b'{"android":true,"stream":true}')
        first,pixels=self.read_frame()
        self.assertEqual(pixels,self.jpeg)
        self.assertEqual(first['capturedAt'],now-.3)
        self.assertEqual(first['timing']['screenshotMs'],17)
        self.assertLess(first['validFor'],4.71)
        self.assertEqual(first['width'],360)
        r=self.call('owner','/api/screen.png')
        self.assertEqual(float(r.getheader('X-Captured-At')),now-.3)
        self.assertEqual(r.read(),pixels)
        self.send(2,time.time(),sensitive=True,blocked='unavailable',captureState='transition')
        gap,pixels=self.read_frame()
        self.assertEqual((gap['captureState'],gap['stale'],gap['sensitive'],pixels),('transition',True,False,b''))
        self.assertIsNone(self.r.display(time.time()))
        self.send(3,time.time(),sensitive=True,blocked='private')
        protected,pixels=self.read_frame()
        self.assertTrue(protected['sensitive'])
        self.assertFalse(pixels)
        self.assertEqual(self.call('owner','/api/screen.png').getheader('X-Android-Blocked'),'private')
        self.send(4,time.time())
        current,pixels=self.read_frame()
        self.assertEqual((current['frameSequence'],pixels),(4,self.jpeg))
        self.assertTrue(self.send(3,now)['superseded'])
        self.assertEqual(self.r.world.device.ui['frameSequence'],4)

    def test_old_first_packet_and_unrelated_motion(self):
        self.send(1,time.time()-6)
        self.assertIsNone(self.r.display(time.time()))
        self.assertEqual(self.r.world.device.ui['blocked'],'unavailable')
        self.send(2,time.time())
        w=self.r.world
        with w.lock:
            w.s['paused']=True
            press=dict(tab='t',gesture='g',view='c'*64,
                       events=[dict(id=1,phase='down',x=100,y=100,t=12,pressure=.5)])
            with self.assertRaisesRegex(ValueError,'geometry'):
                self.r.owner_raw_touch.submit(w,dict(press,display=dict(width=640,height=360,rotation=1)),False)
            self.r.owner_raw_touch.submit(w,dict(press,display=dict(width=360,height=640,rotation=0)),False)
            batch=self.r.owner_raw_touch.take(self.ui['sessionId'])['batches'][0]
            self.assertEqual(batch['display'],[360,640,0])
