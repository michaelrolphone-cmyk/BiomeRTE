"""The native request, camera delivery and Android confirmation have distinct owners."""
import json
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

import test_retained_presentation as fixture


class IndependentEndpoints(unittest.TestCase):
    def setUp(self):
        self.f = f = fixture.RetainedPresentation()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.r = f.r
        self.w = f.r.world
        self.call = f.call
        self.w.autonomous_resident = True

    def test_progress_session_and_stale_capture(self):
        f, w = self.f, self.w
        url = '/api/physical-progress'
        self.assertEqual(self.call('owner','GET',url)[0],403)
        beat = dict(session=f.r.presentation_session,serial=1,phase='simulation')
        self.assertEqual(self.call('renderer','POST',url,dict(beat,session='retired'))[0],409)
        self.assertFalse(w.physical_work()['pending'])
        self.assertEqual(self.call('renderer','POST',url,beat)[0],200)
        self.assertTrue(w.physical_work()['pending'])
        self.assertTrue(f.r.restart_camera(1,time.time()+151))
        self.assertFalse(f.r.restart_camera(1,time.time()))
        self.assertIsNone(w.frame_seen)
        headers={'X-Room-Revision':f.revision, 'X-Action':'capture'}
        for pending, clock in ((False,3),(True,18)):
            headers['X-Material-Freshness']=json.dumps(dict(pending=pending,bodyClock=clock))
            if pending:
                w.s['activity']=dict(id='capture',action='photo',issued=False,start=1,duration=1)
            self.assertEqual(self.call('renderer','PUT','/api/lens',f.jpeg,headers)[0],200)
        self.assertIsNone(w.frame_action)
        self.assertIsNone(w.frame_recipe)
        self.assertEqual(w.physical_work()['lastAccepted']['bodyClock'],3)
        w.s['activity']=None
        self.assertEqual(self.call('renderer','POST',url,dict(beat,serial=2,phase=None))[0],200)
        self.call('renderer','POST',url,beat)
        self.assertFalse(w.physical_work()['pending'])

    def test_poll_matches_owner_and_omits_geometry(self):
        w = self.w
        now = time.time()
        for i in range(2):
            with self.subTest(active=bool(i)):
                if i:
                    w.begin(dict(action='wait',seconds=15),now,resident=True)
                full = w.snapshot(now)
                owner = w.numerical_owner(now)
                self.assertEqual(owner,{k:full.get(k) for k in owner})
                with patch.object(w,'snapshot',side_effect=AssertionError('rebuilt world')):
                    status, _, body = self.call('renderer','GET','/api/physical-progress')
                self.assertEqual(status,200)
                row = json.loads(body)
                for k in ('silk','outfit','wardrobeFitScales','objects','actionId','roomRevision','physicalEpoch'):
                    self.assertEqual(row.get(k),full.get(k),k)
                self.assertNotIn('positions',row['quiltSurface'])
                self.assertNotIn('residentMind',row)
                self.assertNotIn('available',row)

    def test_active_numerical_owner_survives_chat_and_bridge_input(self):
        w = self.w
        entered, resume = threading.Event(), threading.Event()
        def suspended(q, valid):
            self.assertTrue(valid(q))
            entered.set()
            self.assertTrue(resume.wait(10))
            return dict(ownerUnchanged=valid(q))
        self.r.textile_sessions=SimpleNamespace(close=lambda:None,physical=SimpleNamespace(
            call=suspended,payload_limit=lambda:65536))
        ui=dict(package='org.example.reader',device='play',apps=['org.example.reader'],
                internet=True,view='a'*64,bridgeInstance='bridge-one',
                lastOperation=None,activeOperation=None,nodes=[])
        w.s['phoneHeld']=True
        w.device.attach('fixture')
        ui['sessionId']='fixture'
        def poll():
            return json.loads(self.call('phone','POST','/api/handset',ui)[2])['command']
        self.assertIsNone(poll())
        owner=w.numerical_owner(time.time())
        packet=dict(kind='local-physical-propose',session='fixture',owner=owner)
        with ThreadPoolExecutor(1) as pool:
            result=pool.submit(self.call,'renderer','POST','/api/textile-local-physical',packet)
            try:
                self.assertTrue(entered.wait(3))
                self.assertTrue(w.physical_work()['pending'])
                self.assertFalse(self.r.restart_camera(1,time.time()+600))
                message=dict(id='private-q',text='Compare the observed alternatives.')
                self.assertEqual(self.call('owner','POST','/api/thread',message)[0],200)
                self.assertIn(message['text'],self.call('owner','GET','/api/thread')[2].decode())
                self.assertIn('phone',w.snapshot(time.time())['available'])
                uid=w.begin(dict(action='phone',target='home',input={},view=ui['view']),time.time()-1,resident=True)
                self.assertIsNone(w.s['activity'])
                self.assertNotIn('residentPendingAndroid',w.snapshot(time.time()))
                self.assertEqual(poll()['id'],uid)
                self.assertIsNone(poll())
                for _ in range(2):
                    self.assertEqual(self.call('phone','POST','/api/ack',dict(id=uid,ok=True))[0],200)
                self.assertEqual(w.s['lastOutcome']['action'],'phone')
                self.assertNotIn('physical',w.s['lastOutcome'])
                self.assertEqual(w.numerical_owner(time.time()),owner)
                self.assertFalse(result.done())
            finally:
                resume.set()
            self.assertTrue(json.loads(result.result()[2])['ownerUnchanged'])
        self.assertFalse(w.physical_work()['pending'])
