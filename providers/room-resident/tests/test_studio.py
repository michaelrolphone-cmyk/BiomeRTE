"""Android shutter, replay, privacy and owner-only media routes, over real HTTP."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

import camera_roll as roll
import lan
import phone_tasks
import server

JPEG=b'\xff\xd8first\xff\xd9'
OTHER=b'\xff\xd8later\xff\xd9'


class ShutterTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder=Path(temp.name)
        self.app=server.Resident(self.folder)
        self.addCleanup(lambda:self.app.world.db.close())
        self.http=server.Server(self.app,0)
        self.addCleanup(self.http.server_close)
        threading.Thread(target=self.http.serve_forever,args=(.02,),daemon=True).start()
        self.addCleanup(self.http.shutdown)

    def api(self,path,role='owner',body=None,status=200,verb=None,**headers):
        conn=http.client.HTTPConnection('127.0.0.1',self.http.server_port,timeout=5)
        try:
            if role:headers['Authorization']='Bearer '+self.app.keys[role]
            conn.request(verb or ('GET' if body is None else 'PUT'),path,body,headers)
            response=conn.getresponse()
            data=response.read()
            self.assertEqual(response.status,status,(path,data[:120]))
            return json.loads(data) if response.getheader('Content-Type')=='application/json' else data
        finally:conn.close()

    def start(self,action='video'):
        w=self.app.world
        now=time.time()
        w.s.update(phoneHeld=True,clock=25.)
        w.phone(now)
        w.frame_seen=now
        uid=w.begin(dict(action=action,target='front',seconds=1,intent='PRIVATE'),now)
        w.s['activity']['start']-=4
        w.tick(now)
        return uid

    def lens(self,uid,body=JPEG,clock=25,revision='base'):
        self.api('/api/lens','renderer',body,**{'X-Action':uid,'X-Shutter-Clock':str(clock),
                                              'X-Room-Revision':revision})

    def capture(self,uid,body=JPEG,status=200,source='renderer'):
        self.api('/api/capture/'+uid,'phone',body,status,**{'X-Camera-Source':source})

    def test_freshness_identity_restart_and_exactly_once(self):
        uid=self.start()
        for bad in (dict(uid='another'),dict(uid=uid,clock=0),dict(uid=uid,revision='old')):
            self.lens(**bad)
            self.assertIsNone(self.api('/api/phone','phone')['command'])
        self.lens(uid)
        command=self.api('/api/phone','phone')['command']
        self.assertEqual((command['id'],command['action']),(uid,'photo'))
        self.assertEqual(self.api('/api/roll'),[])
        self.app.world.db.close()
        self.http.resident=self.app=server.Resident(self.folder)
        self.lens(uid,OTHER)
        self.assertEqual(self.api('/api/camera.jpg','phone'),JPEG)
        self.capture(uid,OTHER,409)
        self.capture(uid,JPEG,409,'camera2')
        self.capture(uid)
        self.capture(uid)
        self.capture(uid,OTHER,409)
        db=self.app.world.db
        self.assertEqual(db.execute('SELECT count(*) FROM shutter').fetchone()[0],0)
        plan=db.execute('SELECT recipe FROM renders').fetchone()[0]
        self.assertNotIn('PRIVATE',plan)
        self.assertAlmostEqual(json.loads(plan)['state']['clock'],24+1/24)
        [item]=self.api('/api/roll')
        self.assertEqual((item['kind'],item['frames'],item['lens'],item['width'],item['height']),
                         ('video',24,'front',1080,1920))
        other=self.start('photo')
        self.lens(other,OTHER)
        self.capture(other,OTHER)
        latest,original=self.api('/api/roll')
        self.assertEqual(item['queuePosition'],1)
        self.assertEqual(original,dict(item,queuePosition=2))
        self.assertEqual(latest['queuePosition'],1)
        self.assertEqual((latest['id'],latest['width'],latest['height']),(other,2160,3840))
        self.assertEqual(self.api('/api/roll/'+uid+'/preview'),JPEG)
        self.capture(uid)
        self.assertEqual(self.app.world.s['photoId'],other)

    def test_photo_camera2_is_not_a_room_render(self):
        uid=self.start('photo')
        self.lens(uid)
        self.capture(uid,OTHER,source='camera2')
        self.assertEqual(self.api('/api/roll'),[])
        self.assertEqual(self.app.world.s['photoSource'],'camera2')

    def test_delete_any_photo_or_video_and_defer_active_render_cleanup(self):
        w=self.app.world
        root=roll.gallery(self.folder);root.mkdir(exist_ok=True)
        for i,(kind,status) in enumerate((("photo","ready"),("video","ready"),("photo","queued"),("video","failed"),("photo","rendering"),("video","rendering"))):
            key=f"{240+i:032x}"
            with w.db:
                w.db.execute("INSERT INTO photos(id,image,source) VALUES(?,?,?)",(key,JPEG,"renderer"))
                roll.enqueue(w.db,key,time.time(),dict(kind=kind,lens="front",frames=24 if kind=="video" else 1,fps=24,width=32,height=48))
                w.db.execute("UPDATE renders SET status=? WHERE id=?",(status,key))
            item=roll.items(w.db,key);master=roll.path(self.folder,item);master.write_bytes(b"fixture")
            if status=="rendering":w.active_render_id=key
            self.api("/api/roll/"+key+"/delete",role="phone",body=b"{}",verb="POST",status=403)
            result=self.api("/api/roll/"+key+"/delete",body=b'{"variant":"rendered"}',verb="POST")
            self.assertEqual(result,dict(id=key,status="deleted",variant="rendered",captureRemoved=kind=="video"))
            if kind=="photo":
                self.assertEqual(self.api("/api/roll/"+key+"/raw"),JPEG)
            else:self.assertIsNone(roll.items(w.db,key))
            if status=="rendering":
                import studio
                self.assertTrue(studio.CaptureStop(threading.Event(),w,key).is_set())
                self.assertTrue(master.exists())
                w.active_render_id=None;roll.cleanup_cancelled(w,self.folder,key)
            self.assertFalse(master.exists())
            self.assertEqual(self.api("/api/roll/"+key+"/delete",body=b'{"variant":"rendered"}',verb="POST")["status"],"deleted")
            if kind=="photo":
                self.assertEqual(self.api("/api/roll/"+key+"/raw"),JPEG)
                raw=self.api("/api/roll/"+key+"/delete",body=b'{"variant":"raw"}',verb="POST")
                self.assertTrue(raw["captureRemoved"])
            self.assertIsNone(roll.items(w.db,key))

    def test_media_activity_owner_endpoint_includes_all_work(self):
        uid=self.start("video");self.lens(uid);self.capture(uid)
        result=self.api("/api/roll?work=1")
        self.assertEqual(result["items"][0]["id"],uid)
        self.assertEqual(result["transforms"],[])
        self.assertEqual(result["training"],[])
        self.api("/api/roll?work=1",role="phone",status=403)

    def test_owner_only_and_retry(self):
        uid=self.start()
        self.lens(uid)
        self.capture(uid)
        path='/api/roll/'+uid
        for role in ('phone','renderer',None):
            for uri in ('/api/roll',path+'/preview',path+'/master'):
                self.api(uri,role,status=403 if role else 401)
        self.api(path+'/master',status=404)
        self.api(path+'/retry',body=b'{}',verb='POST',status=409)
        db=self.app.world.db
        with db:db.execute("UPDATE renders SET status='failed'")
        self.api(path+'/retry',body=b'{}',verb='POST')
        self.assertEqual(self.api(path)['status'],'queued')
        self.assertEqual(lan.owner_route('POST',path+'/retry'),'owner')
        self.assertEqual(lan.owner_route('GET',path+'/master'),'owner')
        for invalid in ('/api/roll/../models',path+'/../master',path+'/retry',path+'/master%00'):
            self.assertIsNone(lan.owner_route('GET',invalid))
        with self.assertRaises(ValueError):roll.path(self.folder,dict(id='../models',kind='photo'))

    def test_control_archive_owner_only_and_linked_to_exact_capture(self):
        uid=self.start('photo');self.lens(uid);self.capture(uid)
        w=self.app.world
        item=self.api('/api/roll/'+uid)
        self.assertEqual(item['controlData'],'union-v1')
        path='/api/roll/'+uid+'/controls'
        for role in ('phone','renderer',None):
            self.api(path,role,status=403 if role else 401)
        self.api(path,status=404)
        gallery=roll.gallery(self.folder);gallery.mkdir(exist_ok=True)
        roll.control_path(self.folder,item).write_bytes(b'neutral control fixture')
        with w.db:w.db.execute("UPDATE renders SET status='ready' WHERE id=?",(uid,))
        self.assertEqual(self.api(path),b'neutral control fixture')
        self.assertEqual(lan.owner_route('GET',path),'owner')
        self.assertIsNone(lan.owner_route('POST',path))

    def test_reject_malformed_video(self):
        w=self.app.world
        w.s.update(phoneHeld=True)
        now=time.time()
        w.phone(now)
        w.frame_seen=now
        for override in ({'target':'side'},{'seconds':True},{'seconds':1.5}):
            with self.assertRaises(ValueError):w.begin(dict(action='video',**override),now)
        self.assertIsNone(w.s['activity'])

    def test_camera_request_does_not_hide_capture_actions(self):
        s=self.app.world.s
        for request in ('Use your phone to record a selfie video','Make a video with your phone'):
            self.assertFalse(phone_tasks.request(s,request,1))
        self.assertTrue(phone_tasks.request(s,'Open TikTok on the phone and make a video',1))
