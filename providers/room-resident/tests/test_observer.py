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

    def test_two_tabs_keep_separate_generations_and_check_each_revision(self):
        r=self.r
        a,b='a'*32,'b'*32
        self.cmd['viewer']=a
        self.poll()
        first=r.viewers[a].observer['id']
        self.cmd.update(viewer=b,lens='follow')
        self.poll()
        second=r.viewers[b].observer['id']
        self.assertNotEqual(first,second)
        self.assertEqual({r.render_demand()['id'] for _ in range(3)},{first,second,self.key})
        for generation,image in ((first,b'room'),(second,b'follow')):
            r.camera_for(generation).accept_observer(generation,self.rev,'',image)
        self.assertEqual(self.poll()[0],b'follow')
        self.cmd.update(viewer=a,lens='room')
        self.assertEqual(self.poll()[0],b'room')
        self.cmd.update(lens='eyes')
        self.assertIsNone(self.poll()[1].get('X-Observer'))
        with self.assertRaises(ValueError):r.camera_for(first)
        self.cmd.update(viewer=b,lens='follow')
        self.assertEqual(self.poll()[0],b'follow')
        r.world.s['roomRevision']='new'
        self.assertIsNone(self.poll()[1].get('X-Observer'))
        for key in ['c'*32,'d'*32]:
            r.viewer(key).observe(dict(lens='room',yaw=0,pitch=0,zoom=1,aspect=1))
        for bad in ['x',123,'e'*32]:
            with self.assertRaises(ValueError):r.viewer(bad)
        for v in r.viewers.values():v.observer_until=0
        self.assertEqual(r.cameras(),[r])

    def test_progress_from_any_live_camera_prevents_a_cold_restart(self):
        r=self.r
        r.world.frame_seen=20
        r.eye_at=95
        self.assertFalse(r.restart_camera(10,110))
        r.observer_at=135
        self.assertFalse(r.restart_camera(10,188))
        self.assertTrue(r.restart_camera(10,201))

    def test_per_page_still_and_frame_cursor_expire_without_saving_pixels(self):
        r=self.r
        viewer='e'*32
        self.cmd.update(viewer=viewer)
        with patch.object(server,'time',wraps=time) as clock:
            clock.monotonic.return_value=10
            self.poll()
            cam=r.viewers[viewer]
            key=cam.observer['id']
            cam.accept_observer(key,self.rev,'',b'jpeg')
            self.cmd['after']=cam.frame_cursor
            self.assertTrue(json.loads(self.poll()[0])['current'])
            cam.accept_observer(key,self.rev,'',b'fresh')
            self.assertEqual(self.poll(True)[0],b'fresh')
            with patch.object(cam.observer_ready,'wait'):
                for now in range(15,100,5):
                    clock.monotonic.return_value=now
                    buf,headers=self.poll(True)
                    self.assertEqual(headers.get('X-Observer'),key)
                    self.assertEqual(json.loads(buf)['stillFor'],min(15000,(100-now)*1000))
                    self.assertIsNone(cam.observer_frame)
                clock.monotonic.return_value=101
                self.assertIsNone(self.poll(True)[1].get('X-Observer'))
                self.assertIsNone(cam.observer_context)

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

    def test_camera_load_has_a_bounded_head_start_over_studio(self):
        r=self.r
        with patch.object(server,'time',wraps=time) as clock:
            clock.monotonic.return_value=40
            r.world.frame_seen=None
            self.assertTrue(r.wait_for_camera(20))
            r.world.frame_seen=21
            r.observer_until=45
            self.assertTrue(r.wait_for_camera(20))
            r.observer_frame=(40,'base','',b'jpeg')
            self.assertFalse(r.wait_for_camera(20))
            r.observer_frame=None
            clock.monotonic.return_value=46
            self.assertFalse(r.wait_for_camera(20))
            r.world.frame_seen=None
            clock.monotonic.return_value=171
            self.assertFalse(r.wait_for_camera(20))

    def test_shutdown_while_cold_and_warm_stall_detection(self):
        r=self.r
        r.world.frame_seen=3
        self.assertFalse(r.restart_camera(10,90))
        self.assertTrue(r.restart_camera(10,161))
        r.world.frame_seen=34
        self.assertFalse(r.restart_camera(10,90))
        self.assertTrue(r.restart_camera(10,100))
        r.world.frame_seen=None
        r.stop.set()
        with patch.object(server.studio,'worker') as worker:
            r.develop_offline()
            worker.assert_not_called()

    def test_export_yields_only_on_continuous_stall_and_resumes_after_viewer(self):
        r=self.r
        stop=server.studio.RenderStop(r.stop,r.camera_busy)
        with patch.object(server,'time',wraps=time) as clock:
            clock.monotonic.return_value=100
            r.studio_after=0
            r.observer_until=0
            r.observe(self.cmd,wait=True)
            self.assertTrue(r.camera_busy())
            self.assertFalse(stop.wait(0))
            clock.monotonic.return_value=104
            r.accept_observer(r.observer['id'],self.rev,'',b'jpeg')
            clock.monotonic.return_value=108
            r.observe(self.cmd,wait=True)
            self.assertFalse(stop.wait(0))
            clock.monotonic.return_value=110
            self.assertTrue(stop.wait(0))
            self.assertFalse(stop.is_set())
            clock.monotonic.return_value=120
            self.assertFalse(stop.wait(0))
            self.assertTrue(r.camera_busy())
            clock.monotonic.return_value=135
            self.assertFalse(r.camera_busy())
            r.stop.set()
            self.assertTrue(stop.wait(0))
            self.assertTrue(stop.is_set())

    def test_slow_links_retain_no_jpeg_or_phone_pixels(self):
        r=self.r
        with patch.object(server,'time',wraps=time) as clock:
            for view in ('','a'*64):
                clock.monotonic.return_value=50
                r.observe(self.cmd,wait=True)
                generation=r.observer['id']
                r.screen,r.screen_view,r.screen_at=b'screen',view,time.time()
                with patch.object(r.world.device,'current',return_value=dict(sensitive=False,view=view)):
                    r.accept_observer(generation,self.rev,view,b'jpeg')
                    for t in (55,60,66,71):
                        clock.monotonic.return_value=t
                        self.assertIsNone(r.observe(self.cmd,wait=True))
                        self.assertEqual(r.observer['id'],generation)
                        self.assertIsNone(r.observer_frame)
                        self.assertEqual(bool(r.observer_context),t<=(58 if view else 70))
                    clock.monotonic.return_value=82
                    self.assertIsNone(r.observer_demand())


class PanProtocol(unittest.TestCase):
    def test_pose_identity_keeps_legacy_and_includes_pan(self):
        from server import camera_pose
        old=dict(lens='follow',yaw=0,pitch=0,zoom=1,aspect=1)
        self.assertEqual(camera_pose(old),[0,0,1,1])
        self.assertEqual(camera_pose(dict(old,panX=.15,panY=-.20)),[0,0,1,1,.15,-.20])
        self.assertEqual(camera_pose(dict(old,panX=0,panY=0)),[0,0,1,1])
