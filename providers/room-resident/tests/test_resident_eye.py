"""Authenticated eye admission while the physical parent is unavailable."""
from contextlib import closing
import hashlib
import http.client
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PIL import Image

import inference_observations
import resident_eye
import server


class ResidentEyes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.r = r = server.Resident(Path(tmp.name))
        self.w = r.world
        self.addCleanup(self.w.db.close)
        r.portrait = 'c'*64
        r.presentation_session = 'd'*32
        self.http = server.Server(r,0)
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        threading.Thread(target=self.http.serve_forever,daemon=True).start()
        self.clock = time.time()-120
        self.camera = dict(matrix=[float(i%5==0) for i in range(16)],near=.045,far=40,fov=79)
        self.camera['matrix'][13] = 1.43
        data = io.BytesIO()
        Image.new('RGB',(360,640),'navy').save(data,'JPEG')
        self.frame = data.getvalue()
        self.first = self.source('1',90,self.clock)

    def source(self, key, clock, at, **extra):
        receipt = dict(id=key*32,digest=key*64,capturedAt=at,clock=clock,poseAt=at-.1,
                       physicalEpoch=self.w.s.get('physicalEpoch'),roomRevision=self.w.s['roomRevision'],
                       portraitDigest=self.r.portrait,cameraBases=dict(eyes=self.camera),
                       quiltSeq=9,shopSeq=11);receipt.update(extra)
        with self.w.lock, self.w.db:
            self.w.db.execute("INSERT INTO owner_capture_sources VALUES(?,?)",(receipt['id'],json.dumps(receipt)))
            self.r.latest_eye_source=receipt['id']
        return dict(id=receipt['id'],clock=clock,camera=self.camera,revision=receipt['roomRevision'],
                    renderedAt=time.time(),outfit=self.r.fitting(),pending=False)

    def request(self, marker=None, session=None, role=None):
        headers = {}
        if marker is not None:
            headers['X-Presentation-Session'] = session or self.r.presentation_session
            headers['X-Eye-Source'] = json.dumps(marker)
        headers['Authorization']='Bearer '+self.r.keys[role or ('renderer' if marker else 'owner')]
        with closing(http.client.HTTPConnection(*self.http.server_address,timeout=3)) as c:
            if marker:c.request('PUT','/api/eye',self.frame,headers)
            else:c.request('GET','/api/camera.jpg?lens=eyes',headers=headers)
            res=c.getresponse()
            return res.status,res.read(),json.loads(res.getheader('X-Eye-Observation','null'))

    def test_old_pixels_never_renew_progress_contact_or_pose(self):
        with self.r.renderer_progress.request():
            status,body,_=self.request(self.first)
            self.assertEqual(status,200,body)
            self.assertTrue(json.loads(body)['accepted'])
            status,frame,meta=self.request()
            self.assertEqual((status,frame),(200,self.frame))
            self.assertEqual(meta['camera'],self.camera)
            self.assertEqual(meta['pixelSha256'],hashlib.sha256(frame).hexdigest())
            self.assertEqual(meta['bodyClock'],90)
            self.assertEqual(meta['quiltSequence'],9)
            self.assertGreater(meta['ageSeconds'],120)
            self.assertTrue(meta['materialPending'] and meta['retained'])
            self.assertEqual(self.r.renderer_progress.seq,-1)
            self.assertIsNone(getattr(self.w,'articulation_observation',None))
            _,body,_=self.request(dict(self.first,renderedAt=time.time()))
            self.assertFalse(json.loads(body)['accepted'])
            self.assertEqual(self.request()[2]['receivedAt'],meta['receivedAt'])
        self.assertFalse(self.request()[2]['materialPending'])
        self.assertTrue(self.request()[2]['retained'])
        eye,rev,stamp,detail=inference_observations.eye(self.r,time.time())
        self.assertEqual((eye,stamp),(self.frame,self.clock-.1))
        unavailable=inference_observations.unavailable_eye(self.r,time.time(),rev,eye,rev,stamp)
        self.assertEqual(unavailable['lastMeasured']['sourceId'],self.first['id'])
        self.assertEqual(detail['freshness'],'retained')

    def test_late_encode_owner_camera_wrong_session_and_epoch(self):
        self.assertEqual(self.request(self.first,session='0'*32)[0],409)
        self.assertEqual(self.request(dict(self.first,camera=dict(self.camera,fov=43)))[0],409)
        self.assertEqual(self.request(dict(self.first,renderedAt=time.time()+600))[0],409)
        self.assertEqual(self.request(self.first)[0],200)
        second=self.source('2',91,time.time()-.5)
        self.assertFalse(self.request()[2]['latestSource'])
        status,body,_=self.request(self.first);self.assertEqual(status,200);self.assertFalse(json.loads(body)['accepted'])
        self.assertEqual(self.request(second)[0],200)
        self.assertEqual(self.request()[2]['freshness'],'current')
        self.assertEqual(self.request(self.first)[0],409)
        self.assertEqual(self.request()[2]['sourceId'],second['id'])
        self.w.s['physicalEpoch']='changed'
        self.assertEqual(self.request(second)[0],409)
        self.assertEqual(self.request()[0],503)
        self.assertIsNone(inference_observations.eye(self.r,time.time())[0])

    def test_retained_late_actual_source_is_not_current(self):
        second=self.source('2',91,time.time()-.2)
        self.assertEqual(self.request(self.first)[0],200)
        meta=self.request()[2];self.assertEqual(meta['sourceId'],self.first['id'])
        self.assertTrue(meta['retained']);self.assertFalse(meta['latestSource'])
        self.assertEqual(self.request(second)[0],200)
        self.assertEqual(self.request(self.first)[0],409)
        self.assertEqual(self.request()[2]['sourceId'],second['id'])
    def test_older_material_same_body_clock_cannot_replace_newer_eye(self):
        newer=self.source('2',90,time.time()-.1,quiltSeq=10)
        self.assertEqual(self.request(newer)[0],200)
        self.assertEqual(self.request(self.first)[0],409)
        self.assertEqual(self.request()[2]['quiltSequence'],10)
    def test_same_body_clock_and_recovery_unknown_time(self):
        self.assertEqual(self.request(self.first)[0],200)
        updated=self.source('3',90,time.time()-.2)
        self.assertEqual(self.request(updated)[0],200)
        meta=self.request()[2]
        self.assertTrue(meta['sameBodyPose'] and meta['retained'])
        self.assertEqual(meta['acceptedAt'],self.clock-.1)
        cold=self.source('4',92,time.time()-.1,recovered=True)
        self.assertEqual(self.request(cold)[0],200)
        self.assertIsNone(self.request()[2]['ageSeconds'])
        self.assertIsNone(inference_observations.eye(self.r,time.time())[2])

    def test_revoked_android_texture_cannot_outlive_display(self):
        self.r.screen_view='f'*64
        marker=dict(self.first,screenView=self.r.screen_view)
        with patch.object(self.r,'display',return_value=b'current'):
            self.assertEqual(self.request(marker)[0],200)
        self.assertEqual(self.request()[0],503)
        self.assertEqual(self.request(marker)[0],409)
        self.assertEqual(self.request(self.first)[0],200)
        self.assertEqual(self.request()[2]['screenView'],'')
        self.assertEqual(self.request()[2]['acceptedAt'],self.clock-.1)
