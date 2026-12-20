"""Protocol regressions for the Room mobile viewer."""
import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import server


class ObserverContinuity(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.r=server.Resident(Path(tmp.name))
        self.addCleanup(self.r.world.db.close)
        self.httpd=server.Server(self.r,0)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        threading.Thread(target=self.httpd.serve_forever,daemon=True).start()
        self.cmd=dict(lens='room',yaw=0,pitch=0,zoom=1,aspect=1)
        self.r.observe(self.cmd)
        self.key=self.r.observer['id']
        self.rev=self.r.world.s['roomRevision']

    def poll(self,wait=False):
        c=http.client.HTTPConnection(*self.httpd.server_address,timeout=3)
        try:
            c.request('POST','/api/observer',json.dumps(dict(self.cmd,waitForFrame=wait)),
                      {'Authorization':'Bearer '+self.r.keys['owner']})
            response=c.getresponse()
            return response.read(),response.headers
        finally:
            c.close()

    def test_gap_authorization_expires_without_retaining_jpeg(self):
        r=self.r
        with patch.object(server,'time',wraps=time) as clock:
            clock.monotonic.return_value=1
            r.accept_observer(self.key,self.rev,'',b'jpeg')
            self.assertEqual(self.poll()[0],b'jpeg')
            for t in (3.3,5.1,7.8,9.1):
                clock.monotonic.return_value=t
                data,headers=self.poll()
                self.assertEqual(json.loads(data),{'waiting':True})
                self.assertIsNone(r.observer_frame)
                self.assertEqual(headers.get('X-Observer'),self.key if t<=9 else None)

    def test_wait_releases_lock_and_does_not_replay_old_lens(self):
        for switch in (False,True):
            with self.r.world.lock:
                self.r.observer_frame=None
                ready=self.r.observer_ready
            entered=threading.Event()
            wait=ready.wait
            def signal(timeout):
                entered.set()
                return wait(timeout)
            result=[]
            with patch.object(ready,'wait',signal):
                t=threading.Thread(target=lambda:result.append(self.poll(True)))
                t.start()
                self.assertTrue(entered.wait(2))
                with self.r.world.lock:
                    if switch:self.r.observe(dict(self.cmd,lens='follow'))
                    else:self.r.accept_observer(self.key,self.rev,'',b'jpeg')
                t.join(2)
                data,headers=result[0]
                if switch:
                    self.assertIsNone(headers.get('X-Observer'))
                    self.assertEqual(self.r.observer['lens'],'follow')
                else:
                    self.assertEqual(data,b'jpeg')

    def test_invalidated_screen_never_grants_hold(self):
        r=self.r
        v='b'*64
        with patch.object(r.world.device,'current') as current:
            current.return_value=dict(sensitive=False,view=v)
            r.screen,r.screen_view,r.screen_at=b'screen',v,time.time()
            r.accept_observer(self.key,self.rev,v,b'jpeg')
            self.assertEqual(self.poll()[1].get('X-View'),v)
            current.return_value=dict(sensitive=True,view=v)
            self.assertIsNone(self.poll()[1].get('X-Observer'))
            self.assertIsNone(r.observer_context)
            r.accept_observer(self.key,self.rev,'',b'jpeg')
            r.world.s['roomRevision']='next'
            self.assertIsNone(self.poll()[1].get('X-Observer'))
