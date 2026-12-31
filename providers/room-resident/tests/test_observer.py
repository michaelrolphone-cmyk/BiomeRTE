"""Protocol regressions for the Room mobile viewer."""
import http.client
import json
import struct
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

    def video(self,role,command):
        c=http.client.HTTPConnection(*self.httpd.server_address,timeout=3)
        try:
            c.request('POST','/api/observer',json.dumps(command),
                      {'Authorization':'Bearer '+self.r.keys[role]})
            response=c.getresponse()
            return response.status,json.loads(response.read())
        finally:
            c.close()

    def avc_camera(self):
        self.cmd['viewer']='a'*32
        self.poll()
        camera=self.r.viewers[self.cmd['viewer']]
        ticket=dict(viewer=self.cmd['viewer'],id=camera.observer['id'],key='b'*32)
        camera.accept_observer(ticket['id'],self.rev,'',b'jpeg',outfit='top')
        return camera,ticket,dict(ticket,rtc='avc',revision=self.rev,outfit='top')

    def open_avc(self,command):
        c=http.client.HTTPConnection(*self.httpd.server_address,timeout=3)
        self.addCleanup(c.close)
        c.request('POST','/api/observer',json.dumps(command),
                  {'Authorization':'Bearer '+self.r.keys['owner']})
        response=c.getresponse()
        self.addCleanup(response.close)
        self.assertEqual(response.status,200)
        self.assertEqual(response.headers.get_content_type(),'application/x-room-stream')
        self.assertIn('no-store',response.headers['Cache-Control'])
        return response

    def upload_avc(self,ticket,seq=1,intra=True,role='renderer',frame=None,**headers):
        if frame is None:frame=b'\0\0\0\1'+(b'\x65' if intra else b'\x41')+bytes([seq])
        h={'Content-Type':'video/h264','X-Video-Key':ticket['key'],'X-Video-Seq':str(seq),
           'X-Video-Intra':str(int(intra)),'X-Observer':ticket['id'],'X-Room-Revision':self.rev,
           'X-View':'','X-Observer-Outfit':'top','Authorization':'Bearer '+self.r.keys[role]}
        c=http.client.HTTPConnection(*self.httpd.server_address,timeout=3)
        try:
            c.request('PUT','/api/observer',frame,dict(h,**headers))
            r=c.getresponse()
            return r.status,json.loads(r.read())
        finally:c.close()

    @patch('server.observer_encoder.available',return_value=True)
    @patch('server.observer_encoder.Encoder')
    def test_native_frames_require_current_screen_free_camera(self,encoder,available):
        camera,ticket,command=self.avc_camera()
        stream=self.open_avc(dict(command,native=True))
        self.assertTrue(camera.render_request()['rtc']['native'])
        headers={'Content-Type':'application/x-room-rgba','X-Video-Width':'4','X-Video-Height':'2'}
        def upload(**changes):
            return self.upload_avc(ticket,frame=bytes(32),**{**headers,**changes})[0]
        self.assertEqual(upload(role='owner'),403)
        self.assertEqual(upload(**{'X-View':'f'*64}),409)
        self.assertEqual(upload(**{'X-Video-Key':'d'*32}),409)
        self.assertEqual(upload(**{'X-Video-Width':'3'}),409)
        self.assertEqual(upload(**{'X-Video-Height':'4'}),409)
        self.assertEqual(self.upload_avc(ticket)[0],409)
        encoder.assert_not_called()
        self.assertEqual(upload(),200)
        encoder.return_value.submit.assert_called_once_with(bytes(32))
        emit=encoder.call_args.args[2]
        emit(1,True,b'encoded')
        size,n=struct.unpack('!II',stream.read(8))
        self.assertEqual(json.loads(stream.read(n))['seq'],1)
        self.assertEqual(stream.read(size-4-n),b'encoded')
        self.assertEqual(self.video('owner',dict(ticket,rtc='close'))[0],200)
        self.assertEqual(stream.read(),b'')
        encoder.return_value.close.assert_called_once()
        self.assertEqual(upload(),409)

    def test_avc_authorized_stream_delivery_and_recovery(self):
        camera,ticket,command=self.avc_camera()
        status,config=self.video('owner',dict(ticket,rtc='config'))
        self.assertEqual(status,200)
        self.assertTrue(config['avc'])
        self.assertIn('ice',config)
        deadline=camera.observer_until
        stream=self.open_avc(command)
        self.assertEqual(camera.render_request()['rtc'],dict(key=ticket['key'],revision=self.rev,
                                                             outfit='top',avc=True))
        self.assertNotIn('rtc',camera.observer)
        with self.r.world.lock:camera.rtc['until']=time.monotonic()+2
        self.assertEqual(self.video('owner',dict(ticket,rtc='poll')),(200,{'answer':None}))
        self.assertGreater(camera.rtc['until'],time.monotonic()+6)
        self.assertEqual(camera.observer_until,deadline)
        # Lose seq 3 and receive a late upload. No dependent slice may escape.
        for seq,intra,deliver in [(1,True,True),(2,False,True),(4,False,False),(3,False,False),
                                  (5,False,False),(6,True,True)]:
            self.assertEqual(self.upload_avc(ticket,seq,intra),(200,{'accepted':deliver}))
            if not deliver:continue
            size,n=struct.unpack('!II',stream.read(8))
            self.assertEqual(json.loads(stream.read(n)),
                             dict(id=ticket['id'],key=ticket['key'],seq=seq,keyFrame=intra,
                                  revision=self.rev,outfit='top'))
            body=stream.read(size-4-n)
            self.assertEqual(body,b'\0\0\0\1'+(b'\x65' if intra else b'\x41')+bytes([seq]))
        self.assertEqual(self.video('owner',dict(ticket,rtc='close'))[0],200)
        self.assertEqual(stream.read(),b'')
        self.assertEqual(self.upload_avc(ticket)[0],409)
        self.assertEqual(self.poll()[0],b'jpeg')

    def test_avc_rejects_wrong_role_generation_and_texture(self):
        camera,ticket,command=self.avc_camera()
        for role in ('renderer','phone','coach'):
            self.assertEqual(self.video(role,command)[0],403)
        for bad in [dict(command,id=self.key),dict(command,viewer='d'*32),dict(command,sdp='x'),
                    dict(command,revision='old'),dict(command,outfit='other')]:
            self.assertEqual(self.video('owner',bad)[0],409)
        stream=self.open_avc(command)
        for role in ('owner','phone','coach'):
            self.assertEqual(self.upload_avc(ticket,role=role)[0],403)
        self.assertEqual(self.upload_avc(ticket,frame=b'jpeg')[0],409)
        for field,value in [('X-View','a'*64),('X-Observer',self.key),('X-Room-Revision','old'),
                            ('X-Observer-Outfit','other'),('X-Video-Key','0'*32),
                            ('X-Video-Seq','0'),('X-Video-Intra','no')]:
            self.assertEqual(self.upload_avc(ticket,**{field:value})[0],409)
        answer=dict(id=ticket['id'],key=ticket['key'],rtc='answer',
                    sdp='v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n')
        self.assertEqual(self.video('renderer',answer)[0],409)
        with self.r.world.lock,patch.object(self.r,'observer_safe',return_value=True):
            camera.accept_observer(ticket['id'],self.rev,'d'*64,b'texture',outfit='top')
            with self.assertRaises(ValueError):camera.signal_video('owner',command)
        self.assertEqual(stream.read(),b'')
        self.assertIsNone(camera.rtc)

    def test_avc_stream_revocation_and_replacement(self):
        camera,ticket,command=self.avc_camera()
        old=self.open_avc(command)
        stream=self.open_avc(dict(command,key='c'*32))
        self.assertEqual(old.read(),b'')
        self.assertEqual(camera.rtc['key'],'c'*32)
        self.assertEqual(self.upload_avc(ticket)[0],409)
        with self.r.world.lock:camera.rtc['avc'].deadline=0
        self.assertEqual(stream.read(),b'')
        for reason in ('lease','outfit','revision','camera','lens','role'):
            with self.subTest(reason=reason):
                camera,ticket,command=self.avc_camera()
                stream=self.open_avc(command)
                with self.r.world.lock:
                    if reason=='lease':camera.rtc['until']=0
                    elif reason=='outfit':camera.accept_observer(ticket['id'],self.rev,'',b'new',outfit='other')
                    elif reason=='revision':self.r.world.s['roomRevision']='next'
                    elif reason=='camera':camera.observer_until=0
                    elif reason=='lens':camera.observe(dict(lens='eyes',yaw=0,pitch=0,zoom=1,aspect=1))
                    elif reason=='role':self.r.keys['owner']='new-owner'
                self.assertEqual(stream.read(),b'')
                self.assertIsNone(camera.rtc)
                self.r.world.s['roomRevision']=self.rev

    def test_avc_backpressure_and_age_require_a_new_intra_frame(self):
        with patch.object(server,'time',wraps=time) as clock:
            clock.monotonic.return_value=100
            relay=server.AVCRelay()
            self.assertFalse(relay.put(1,False,b'delta'))
            self.assertTrue(relay.put(2,True,b'key'))
            for seq in range(3,6):self.assertTrue(relay.put(seq,False,b'delta'))
            self.assertFalse(relay.put(6,False,b'delta'))
            self.assertIsNone(relay.take())
            self.assertTrue(relay.put(7,True,b'key'))
            clock.monotonic.return_value=101
            self.assertIsNone(relay.take())
            self.assertFalse(relay.put(8,False,b'delta'))
            self.assertTrue(relay.put(9,True,b'new'))
            self.assertEqual(relay.take(),(9,True,b'new'))

    def test_video_offer_is_bound_to_the_live_camera_and_roles(self):
        self.cmd['viewer']='a'*32
        self.poll()
        camera=self.r.viewers[self.cmd['viewer']]
        generation=camera.observer['id']
        sdp='v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n'
        ticket=dict(id=generation,key='c'*32)
        owner=dict(ticket,viewer=self.cmd['viewer'])
        offer=dict(owner,rtc='offer',revision=self.rev,outfit='top',sdp=sdp)
        answer=dict(ticket,rtc='answer',sdp=sdp)
        self.assertEqual(self.video('owner',offer)[0],409)
        camera.accept_observer(generation,self.rev,'',b'jpeg',outfit='top')
        self.assertEqual(self.video('phone',offer)[0],403)
        self.assertEqual(self.video('renderer',offer)[0],409)
        for bad in (dict(offer,viewer='b'*32),dict(offer,id=self.key),dict(offer,revision='expired'),
                    dict(offer,outfit='stale'),dict(offer,sdp=sdp+'m=audio 9 UDP/TLS/RTP/SAVPF 96\r\n')):
            self.assertEqual(self.video('owner',bad)[0],409)
        until=camera.observer_until
        self.assertEqual(self.video('owner',offer)[0],200)
        self.assertEqual(camera.render_request()['rtc']['offer'],sdp)
        self.assertNotIn('rtc',camera.observer)
        self.assertEqual(self.video('owner',dict(answer,viewer=owner['viewer']))[0],409)
        self.assertEqual(self.video('renderer',dict(answer,key='0'*32))[0],409)
        self.assertEqual(self.video('renderer',answer)[0],200)
        self.assertNotIn('offer',camera.render_request()['rtc'])
        self.assertEqual(self.video('owner',dict(owner,rtc='poll')),(200,{'answer':sdp}))
        self.assertEqual(camera.observer_until,until)
        self.cmd.update(lens='follow')
        self.poll()
        self.assertNotIn('rtc',camera.render_request())
        self.assertEqual(self.video('owner',dict(owner,rtc='poll'))[0],409)

    def test_video_drops_on_private_texture_outfit_revision_or_timeout(self):
        r=self.r
        offer=dict(rtc='offer',viewer='a'*32,id=self.key,key='b'*32,outfit='top',revision=self.rev,
                   sdp='v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n')
        for change in ('outfit','texture','revision','expiry'):
            r.world.s['roomRevision']=self.rev
            r.accept_observer(self.key,self.rev,'',b'jpeg',outfit='top')
            r.signal_video('owner',offer)
            if change=='outfit':r.accept_observer(self.key,self.rev,'',b'jpeg',outfit='other')
            elif change=='texture':
                with patch.object(r,'observer_safe',return_value=True):
                    r.accept_observer(self.key,self.rev,'f'*64,b'jpeg',outfit='top')
                    with self.assertRaises(ValueError):r.signal_video('owner',offer)
            elif change=='revision':r.world.s['roomRevision']='changed'
            else:r.observer_until=0
            r.observer_demand()
            self.assertIsNone(r.rtc)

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
