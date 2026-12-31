"""Deterministic integration tests for the room, reasoning interface and receipts."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import brain
from world import World, PLACES, initial, motion, sample, angle, free

class Geometry(unittest.TestCase):
    def test_every_pair(self):
        for src,(x,z,h) in PLACES.items():
            for end,(tx,tz,th) in PLACES.items():
                s=dict(initial(0),x=x,z=z,yaw=h)
                if src==end:
                    with self.assertRaises(ValueError): motion(s,dict(action='walk',target=end),0)
                    continue
                a=motion(s,dict(action='walk',target=end),0)
                s['activity']=a
                prev=0
                for i in range(151):
                    p=sample(s,a['duration']*i/150)
                    self.assertTrue(free(p['x'],p['z']),(src,end,i))
                    self.assertGreaterEqual(p['distance']+.0001,prev)
                    prev=p['distance']
                self.assertAlmostEqual(p['x'],tx)
                self.assertAlmostEqual(p['z'],tz)
                self.assertAlmostEqual(angle(p['yaw']-th),0)

    def test_model_payloads(self):
        self.assertEqual(brain.parse('<think>discard</think>{"action":"sit"}'),{'action':'sit'})
        with self.assertRaises(ValueError): brain.parse('[{"action":"text"}]')
        s=initial(0)
        for bad in [None,'open_shell',dict(action='teleport'),dict(action='walk',target='../x'),
                    dict(action='apply',target='berry'),dict(action='text',text='')]:
            with self.assertRaises(ValueError): motion(s,bad,0)
        self.assertTrue(motion(s,dict(action='read'),0,online=False)['directRoom'])
        self.assertTrue(motion(s,dict(action='text',text='x'),0,online=False)['directRoom'])

class WorldTest(unittest.TestCase):
    def setUp(self):
        self.d=tempfile.TemporaryDirectory()
        self.path=Path(self.d.name)/'room.sqlite'
        self.now=100.
        self.w=World(self.path,self.now)
    def tearDown(self):
        self.w.db.close()
        self.d.cleanup()
    def reopen(self):
        self.w.db.close()
        self.w=World(self.path,self.now)
    def act(self,k,t='',**extra):
        self.w.phone(self.now)
        uid=self.w.begin(dict(action=k,target=t,**extra),self.now)
        self.now+=self.w.s['activity']['duration']+.001
        self.w.tick(self.now)
        return uid
    def hold(self):
        self.act('walk','vanity')
        self.act('pick_up')
    def test_attended_bed(self):
        self.hold()
        self.act('walk','bed')
        self.act('sit')
        self.act('lie')
        self.assertTrue(self.w.s['phoneHeld'])
        self.assertEqual(self.w.s['posture'],'lying')
        self.act('sit')
        self.act('stand')
        self.act('walk','vanity')
        self.act('put_down')
        self.act('walk','bed')
        self.act('sit')
        self.act('lie')
        before=self.w.s['energy']
        self.act('sleep',seconds=600)
        self.assertGreater(self.w.s['energy'],before)
        self.act('sit')
        self.act('stand')
        self.assertEqual(self.w.s['posture'],'standing')
    def test_closet_and_vanity(self):
        self.act('walk','closet')
        with self.assertRaises(ValueError): self.act('change','sage')
        self.act('open_closet')
        self.act('change','sage')
        self.act('close_closet')
        self.act('walk','vanity')
        self.act('apply','berry')
        self.act('switch_lamp')
        self.reopen()
        self.assertEqual(self.w.s['outfit'],'sage')
        self.assertEqual(self.w.s['makeup'],'berry')
        self.assertFalse(self.w.s['lamp'])
    def test_pause_and_restart(self):
        self.w.begin(dict(action='walk',target='window'),self.now)
        self.now+=.6
        self.w.pause(True,self.now)
        last=self.w.snapshot(self.now)
        self.reopen()
        self.now+=400
        self.assertEqual(self.w.snapshot(self.now)['x'],last['x'])
        self.w.pause(False,self.now)
        self.assertAlmostEqual(self.w.snapshot(self.now)['progress'],last['progress'])
        self.w.tick(self.now+20)
        self.assertEqual(self.w.s['last'],'walk window')
    def test_read_watermark_and_duplicate_delivery(self):
        self.hold()
        m=self.w.inbox('New text','owner-001',self.now)
        self.assertEqual(m,self.w.inbox('New text','owner-001',self.now))
        with self.assertRaises(ValueError): self.w.inbox('different','owner-001',self.now)
        self.assertEqual(self.w.observe(self.now)['conversation'],[])
        uid=self.act('read')
        self.w.inbox('Second','owner-002',self.now)
        self.w.ack(dict(id=uid,ok=True),self.now)
        self.assertTrue(self.w.snapshot(self.now)['unread'])
        self.assertEqual([m['text'] for m in self.w.thread(True)],['New text'])
        self.assertNotIn('text',self.w.snapshot(self.now)['available'])
        self.w.ack(dict(id=self.act('read'),ok=True),self.now)
        uid=self.act('text',text='Héllo 🌱')
        with self.assertRaises(ValueError): self.w.ack(dict(id=uid,ok=True,text='wrong'),self.now)
        self.assertEqual(len(self.w.thread()),3) # Room already committed once, not waiting for Android.
        payload=dict(id=uid,ok=True,text='Héllo 🌱')
        self.w.ack(payload,self.now)
        self.reopen()
        self.w.ack(payload,self.now+1)
        self.assertEqual([m['text'] for m in self.w.thread()],['New text','Second','Héllo 🌱'])
        with self.assertRaises(ValueError): self.w.ack(dict(id=uid,ok=False),self.now+2)
    def test_followup_respects_actual_reply(self):
        self.hold()
        sent=self.act('text',text='How are you?')
        self.w.ack(dict(id=sent,text='How are you?',ok=True),self.now)
        self.assertNotIn('text',self.w.snapshot(self.now)['available'])
        self.w.inbox('Good morning','morning-001',self.now)
        self.w.ack(dict(id=self.act('read'),ok=True),self.now)
        self.assertIn('text',self.w.snapshot(self.now)['available'])
        self.assertNotIn('read',self.w.snapshot(self.now)['available'])

    def test_lens_identity_and_timeout(self):
        self.hold()
        self.w.frame_seen=self.now
        self.w.frame_action='earlier'
        uid=self.act('photo')
        self.assertIsNone(self.w.phone(self.now)['command'])
        self.w.frame_action=uid
        self.w.frame_seen=self.now-9
        self.assertIsNone(self.w.phone(self.now)['command'])
        self.w.frame_seen=self.now
        self.assertEqual(self.w.phone(self.now)['command']['action'],'photo')
        self.w.tick(self.now+42)
        with self.assertRaises(ValueError):
            self.w.ack(dict(id=uid,ok=True),self.now+43,b'\xff\xd8\xff\xd9','renderer')
        self.assertIsNone(self.w.s['photoId'])
    def test_pause_cancels_unsent(self):
        self.hold()
        uid=self.w.begin(dict(action='text',text='example'),self.now)
        msg=dict(id=uid,ok=True,text='example')
        self.now+=.01
        self.w.pause(True,self.now)
        self.w.pause(False,self.now+1)
        with self.assertRaises(ValueError): self.w.ack(msg,self.now+2)
        self.assertEqual(self.w.thread(),[])
    def test_offline_and_notification(self):
        self.hold()
        self.now+=20
        self.assertNotIn('read',self.w.snapshot(self.now)['available'])
        self.w.begin(dict(action='wait',seconds=175),self.now)
        self.w.inbox('hello','notification',self.now+2)
        self.assertIsNone(self.w.s['activity'])
        self.assertTrue(self.w.snapshot(self.now+2)['unread'])
    def test_recall(self):
        self.act('wait',remember='I like to paint the mountains')
        for i in range(20): self.act('wait',remember='Window '+str(i),intent='Paint landscapes')
        self.assertIn('I like to paint the mountains',[m['note'] for m in self.w.observe(self.now)['memories']])
    def test_native_cycle(self):
        import biome_cycle as module
        try: import biomerte.app
        except ImportError: self.skipTest('requires BiomeRTE checkout')
        cycle=module.Cycle(Path(self.d.name))
        self.assertTrue(cycle.ready(self.w))
        self.w.begin(dict(action='walk',target='bed'),self.now)
        self.assertTrue(cycle.record(self.w.s['activity']))
        self.assertFalse(cycle.ready(self.w))
        self.w.tick(self.now+15)
        cycle=module.Cycle(Path(self.d.name))
        self.assertTrue(cycle.ready(self.w))
        self.assertTrue(cycle.ready(self.w))
        with patch.object(module,'RENEW_STEPS',3):
            first=cycle.run
            self.now+=20
            self.act('sit')
            self.assertTrue(cycle.ready(self.w))
            self.assertNotEqual(first,cycle.run)

if __name__=='__main__': unittest.main()
