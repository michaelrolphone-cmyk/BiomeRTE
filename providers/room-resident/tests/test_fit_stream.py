"""Exercise the shared observer and style protocol with no private data."""
import hashlib
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import server
import studio
import lan


class WardrobeStream(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        h=Path(folder.name)
        self.models=m=h/'models'
        m.mkdir()
        (m/'portrait.gz').write_bytes(b'kit')
        self.digest=hashlib.sha256(b'kit').hexdigest()
        for k in ('portrait','silk'):
            (m/(k+'.sha256')).write_text(self.digest)
        (m/'face.png').write_bytes(b'study')
        self.r=r=server.Resident(h)
        self.addCleanup(r.world.db.close)
        self.controls=dict(lens='follow',yaw=.2,pitch=0,zoom=1,aspect=.75)
        r.observe(self.controls)
        self.pose='[0.2,0,1,0.75]'
        self.start=dict(id='b'*32,phase='start',x=0,y=.25,observer=r.observer['id'],pose=self.pose)
        self.move=dict(self.start,phase='move',y=.05)
        self.move.pop('pose')
        self.frame()

    def frame(self):
        r=self.r
        r.accept_observer(r.observer['id'],r.world.s['roomRevision'],'',b'jpg',
                          self.pose,r.world.s['outfit'])

    def test_gesture_has_bounded_memory_and_no_duplicate_after_release(self):
        r=self.r
        r.handle_fabric(self.start)
        for i in range(200):
            r.handle_fabric(dict(self.move,y=i/200))
        self.assertEqual([f['phase'] for f in r.fabric],['start','move'])
        self.assertEqual(r.fabric[-1]['y'],.995)
        ack=dict(id=self.start['id'],seq=1,hit=True)
        r.handle_fabric(ack,True)
        self.assertEqual(r.fabric_hit,ack)
        self.assertRaises(ValueError,r.handle_fabric,dict(ack,seq=3),True)
        r.handle_fabric(dict(self.move,phase='end'))
        self.assertRaises(ValueError,r.handle_fabric,self.move)
        self.assertRaises(ValueError,r.handle_fabric,self.start)
        self.assertNotIn('fabric',r.world.s)
        r.observe(dict(self.controls,lens='eyes'))
        self.assertFalse(r.fabric)
        self.assertRaises(ValueError,r.handle_fabric,self.start)

    def test_fresh_observer_cannot_prolong_a_lost_grip(self):
        r=self.r
        r.handle_fabric(self.start)
        with patch('server.time.monotonic',return_value=r.fabric_until-.5):
            r.observe(self.controls)
        with patch('server.time.monotonic',return_value=r.fabric_until+.1):
            self.assertIsNotNone(r.observer_demand())
            self.assertFalse(r.fabric)
            self.assertRaises(ValueError,r.handle_fabric,self.move)

    def test_stale_pose_outfit_and_invalid_samples_are_refused(self):
        r=self.r
        for bad in [dict(x=True),dict(y=1.5),dict(x=float('nan')),dict(id=''),dict(observer='stale'),
                    dict(phase='post'),dict(outfit='ignored'),dict(pose='[0,0,1,0.75]')]:
            self.assertRaises(ValueError,r.handle_fabric,dict(self.start,**bad))
        r.observe(dict(self.controls,yaw=1.2))
        self.assertRaises(ValueError,r.handle_fabric,self.start)
        r.observe(self.controls)
        r.world.s['outfit']='Berry' if r.world.s['outfit']!='Berry' else 'Stripe'
        self.assertRaises(ValueError,r.handle_fabric,self.start)
        self.frame()
        r.handle_fabric(self.start)
        r.world.s['roomRevision']='next'
        r.observer_demand()
        self.assertFalse(r.fabric)

    def test_authenticated_routes_and_hit_ack(self):
        r=self.r
        httpd=server.Server(r,0)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        threading.Thread(target=httpd.serve_forever,daemon=True).start()
        def req(path,verb='GET',role='owner',body=None):
            conn=http.client.HTTPConnection(*httpd.server_address,timeout=3)
            try:
                headers={'Authorization':'Bearer '+r.keys[role]} if role else {}
                conn.request(verb,path,json.dumps(body) if body else None,headers)
                res=conn.getresponse()
                return res.status,res.read(),res.headers
            finally:
                conn.close()
        for role in ('phone','renderer',None):
            self.assertNotEqual(req('/api/style','POST',role,dict(expression='Joy'))[0],200)
            self.assertNotEqual(req('/api/fabric','POST',role,self.start)[0],200)
            self.assertNotEqual(req('/model/face.png','GET',role)[0],200)
        self.assertEqual(req('/model/face.png')[1],b'study')
        hdr=req('/api/observer','POST','owner',self.controls)[2]
        self.assertEqual(hdr['X-Observer-Pose'],self.pose)
        self.assertEqual(hdr['X-Observer'],self.start['observer'])
        self.assertEqual(req('/api/fabric','POST','owner',self.start)[0],200)
        self.assertIn('fabric',json.loads(req('/api/state','GET','renderer')[1]))
        ack=dict(id=self.start['id'],seq=1,hit=True)
        self.assertEqual(req('/api/fabric','PUT','renderer',ack)[0],200)
        state=json.loads(req('/api/state')[1])
        self.assertEqual(state['fabricHit'],ack)
        self.assertNotIn('fabric',state)
        self.assertTrue(state['silk'])
        self.assertEqual(req('/api/style','POST','owner',dict(expression='Joy'))[0],200)
        self.assertEqual(r.world.s['expression'],'Joy')
        self.assertEqual(req('/api/style','POST','owner',dict(expression='bogus'))[0],409)
        self.assertEqual(r.world.s['expression'],'Joy')
        for path in ('/api/style','/api/fabric'):
            self.assertIn(path,lan.POST)
            self.assertNotIn(path,lan.PUBLIC)
        self.assertNotIn('/model/face.png',lan.PUBLIC)

    def test_capture_replay_selects_exact_enrolled_previous_model(self):
        m=self.models
        self.assertEqual(studio.capture_models(m,self.digest),m)
        folder=m/'releases'/self.digest
        folder.mkdir(parents=True)
        (m/'portrait.gz').rename(folder/'portrait.gz')
        (m/'portrait.gz').write_bytes(b'next')
        self.assertEqual(studio.capture_models(m,self.digest),folder)
        (folder/'portrait.gz').write_bytes(b'altered')
        for digest in (self.digest,'../invalid'):
            self.assertRaises(studio.CameraError,studio.capture_models,m,digest)
