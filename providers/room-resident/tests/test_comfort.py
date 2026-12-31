"""Feedback from the actual renderer protocol through perception, choice and effect."""
import hashlib
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import brain
import server
from world import World


class Comfort(unittest.TestCase):
    def test_a_newly_donned_strap_can_settle_along_the_shoulder(self):
        self.w.s.update(outfit='Short',phoneHeld=True)
        for y,x in [(12,-32),(12,-30),(9,-20),(5,-9),(0,0)]:
            self.sustained(left_strap=[y,x],right_strap=[y,x])
            self.assertFalse(self.attempt())
        self.sustained(left_strap=[-18,24],right_strap=[4,-7])
        self.assertTrue(self.attempt())
        self.assertEqual(self.w.observe(self.now)['clothingFit']['status'],'adjusting')

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root/'room.sqlite'
        self.now = 100.
        self.open()
        self.cycle = Mock()
        self.cycle.ready.return_value = True

    def open(self):
        self.w = World(self.path, self.now, silk=True)
        self.addCleanup(self.w.db.close)

    def sense(self, delay=1, held=False, gripped=False, **offsets):
        self.now += delay
        w = self.w
        w.tick(self.now)
        report = dict(clock=w.s['clock'], actionId=(w.s['activity'] or {}).get('id', ''),
                      offsets=offsets, outfit=w.s['outfit'], held=held)
        if w.fit.motion:
            report.update(fitMotionId=w.fit.motion['id'],gripped=gripped)
        self.assertTrue(w.fit.report(w.s, report, self.now))
        return report

    def sustained(self, **offsets):
        for i in range(5):
            self.sense(**offsets)

    def attempt(self):
        return self.w.comfort_turn(self.now, self.cycle)

    def test_waist_release_requires_new_same_motion_reading(self):
        w = self.w
        self.sustained(waist=[-46,0], left_strap=[2,3])
        self.assertTrue(self.attempt())
        a = w.fit.motion
        self.assertFalse(self.attempt())
        self.assertEqual(a['target'], 'waist')
        self.assertEqual(a['fitHand'], 'both')
        self.assertEqual(a['fitDelta'], [32,0])
        self.cycle.record.assert_not_called()
        self.assertIsNone(w.s['activity'])
        self.assertNotIn('prefer_fit',w.choices(self.now))
        self.assertEqual(w.snapshot(self.now+1)['fitMotion']['fitDelta'], a['fitDelta'])
        self.sense(2.2,gripped=True,waist=[-1,0])
        w.tick(self.now+.4)
        self.assertIsNotNone(w.fit.motion)
        self.sense(.5,gripped=True,waist=[-45,0])
        w.tick(self.now+.05)
        self.assertEqual(w.fit.last,dict(target='waist',result='unchanged'))
        self.assertNotIn('lastOutcome',w.s)
        self.assertFalse(w.fit.motion)
        self.assertEqual(w.fit.history[-1]['after'],45)
        self.sustained(waist=[-46,0])
        self.assertFalse(self.attempt())
        self.assertFalse(w.observe(self.now)['memories'])
        for _ in range(20): self.sense(waist=[-41,0])
        self.assertTrue(self.attempt())
        self.sense(2.6,gripped=True,waist=[-7,0])
        w.tick(self.now+.01)
        self.assertTrue(w.fit.history[-1]['gripped'])
        self.assertEqual(w.fit.last['result'],'comfortable')
        self.assertEqual(w.s['turns'],0)

    def test_shoulder_side_and_free_hand_without_disrupting_phone(self):
        w = self.w
        w.s.update(phoneHeld=True,posture='sitting',intent='Choose a song')
        self.sustained(left_strap=[-20,14],right_strap=[1,1],waist=[-2,0])
        self.assertTrue(self.attempt())
        a = w.fit.motion
        self.assertEqual((a['target'],a['fitHand']),('left_strap','R'))
        self.assertGreater(a['fitDelta'][0],0)
        self.assertLess(a['fitDelta'][1],0)
        self.assertNotIn('phases',a)
        self.sense(2.6,gripped=True,left_strap=[-2,1])
        w.tick(self.now+.01)
        self.assertTrue(w.s['phoneHeld'])
        self.assertEqual(w.s['posture'],'sitting')
        self.assertEqual(w.s['intent'],'Choose a song')
        self.sustained(right_strap=[0,23])
        self.assertTrue(self.attempt())
        self.assertEqual(w.fit.motion['target'],'right_strap')

    def test_swing_noise_grip_and_missing_data_do_not_cause_tugging(self):
        w = self.w
        self.sustained(hem=[17,0],waist=[-6,0],right_strap=[1,-3])
        self.assertFalse(self.attempt())
        for i in range(9):
            self.sense(waist=[(-1)**i*27,0])
            self.assertFalse(self.attempt())
        self.sense(held=True, waist=[-45,0])
        self.assertEqual(w.observe(self.now)['clothingFit']['status'],'held')
        self.sense(waist=[-40,0])
        self.assertFalse(self.attempt())
        self.sense(waist=[-3,0])
        self.sustained(waist=[-40,0])
        self.now += 3
        self.assertFalse(self.attempt())
        stale=w.observe(self.now)['clothingFit']
        self.assertEqual(stale['status'],'stale')
        self.assertEqual(stale['ageSeconds'],3)
        self.assertEqual(stale['lastKnownMillimetres']['waist']['at'],[-40,0])
        self.assertNotIn('millimetres',stale)
        self.sense(waist=[-40,0])
        self.assertFalse(self.attempt())

    def test_stale_impossible_or_wrong_outfit_samples_are_ignored(self):
        w = self.w
        good = self.sense(waist=[-12,0])
        self.assertFalse(w.fit.report(w.s,good,self.now))
        for change in (dict(clock=20),dict(clock=-10),dict(actionId='past'),dict(outfit='Swim'),
                       dict(held='false'),dict(offsets={'left_cuff':[44,0]}),
                       dict(offsets={'waist':[True,0]}),dict(offsets={'hem':[3]}),
                       dict(offsets={'waist':[float('nan'),0]})):
            self.assertFalse(w.fit.report(w.s,{**good,'clock':1.1,**change},self.now+.1))
        self.assertEqual(w.fit.offsets,good['offsets'])
        w.begin(dict(action='change',target='Blush'),self.now)
        self.assertFalse(w.fit.report(w.s,dict(good,clock=1.1,actionId=w.s['activity']['id']),self.now+.1))
        self.now += w.s['activity']['duration']+.01
        w.tick(self.now)
        self.assertEqual(w.observe(self.now)['clothingFit'],dict(status='unavailable',outfit='Blush'))

    def test_pause_restart_and_unconfirmed_grip(self):
        self.sustained(waist=[-45,0])
        self.assertTrue(self.attempt())
        self.w.pause(True,self.now+.5)
        self.assertIsNone(self.w.s['activity'])
        self.assertIsNone(self.w.fit.motion)
        self.assertNotIn('lastOutcome',self.w.s)
        self.w.pause(False,self.now+.6)
        self.sense(waist=[-35,0])
        self.assertFalse(self.attempt())
        self.sustained(left_strap=[0,26])
        self.assertTrue(self.attempt())
        self.w.db.close()
        self.open()
        self.assertIsNone(self.w.s['activity'])
        self.assertIsNone(self.w.fit.motion)
        self.assertNotIn('lastOutcome',self.w.s)
        self.sustained(waist=[-45,0])
        self.assertTrue(self.attempt())
        self.w.tick(self.now+6)
        self.assertIsNone(self.w.fit.motion)
        self.assertNotIn('lastOutcome',self.w.s)
        self.assertEqual(self.w.fit.last['result'],'unconfirmed')

    def test_cuffs_wait_until_standing_free_then_check_again(self):
        w = self.w
        w.s.update(outfit='Blush',phoneHeld=True)
        self.sustained(left_cuff=[35,0])
        self.assertFalse(self.attempt())
        w.s.update(phoneHeld=False,posture='sitting')
        self.assertFalse(self.attempt())
        self.sense(left_cuff=[1,0])
        w.s['posture']='standing'
        self.assertFalse(self.attempt())
        self.sustained(left_cuff=[36,0])
        self.assertTrue(self.attempt())
        self.assertEqual(w.fit.motion['fitHand'],'R')
        self.assertLess(w.fit.motion['fitDelta'][0],0)

    def test_per_outfit_preference_survives_restart_but_live_state_does_not(self):
        self.sustained(waist=[-19,0])
        w = self.w
        with self.assertRaises(ValueError):
            w.begin(dict(action='prefer_fit',target='waist',fitSetting='inward'),self.now)
        w.begin(dict(action='prefer_fit',target='waist',fitSetting='current'),self.now)
        self.now += .6
        w.tick(self.now)
        w.db.close()
        self.open()
        self.assertEqual(self.w.observe(self.now)['clothingFit']['status'],'unavailable')
        self.sustained(waist=[-19,0])
        self.assertFalse(self.attempt())
        self.assertEqual(self.w.observe(self.now)['clothingFit']['millimetres']['waist']['prefer'],[-19,0])
        self.w.s['outfit']='Berry'
        self.sustained(waist=[-19,0])
        self.assertTrue(self.attempt())

    def test_natural_wait_keeps_resident_cycle_and_no_message_is_preempted(self):
        import biome_cycle
        try: import biomerte.app
        except ImportError: self.skipTest('requires BiomeRTE checkout')
        w = self.w
        self.cycle = cycle = biome_cycle.Cycle(self.root)
        self.assertTrue(cycle.ready(w))
        w.begin({'action':'wait'}, self.now)
        cycle.record(w.s['activity'])
        self.sustained(left_strap=[-22,18])
        self.assertTrue(self.attempt())
        self.assertEqual(cycle.phase,'effect')
        self.sense(2.6,gripped=True,left_strap=[-10,10])
        w.tick(self.now+.05)
        self.assertEqual(w.fit.last['result'],'improved')
        self.assertEqual(w.s['activity']['action'],'wait')
        self.assertEqual(cycle.phase,'effect')
        self.assertFalse(cycle.ready(w))
        self.now+=5
        w.tick(self.now)
        self.assertTrue(cycle.ready(w))
        self.assertEqual(cycle.phase,'choose')
        self.sustained(waist=[-31,0])
        w.inbox('Hello','unread-owner-message',self.now)
        self.assertFalse(self.attempt())

    def test_free_hand_during_wave_and_no_competing_viewer_grip(self):
        w=self.w
        service=Mock(world=w,cycle=self.cycle,epoch=5,fabric=[{'phase':'move'}])
        self.sustained(waist=[-60,0])
        self.assertFalse(brain.comfort_turn(service,self.now))
        service.fabric=[]
        w.begin(dict(action='pose',target='wave'),self.now)
        phase=w.s['activity']['phases'][-1]['motion']
        self.assertEqual(phase['action'],'pose')
        self.sense(phase['start']-self.now+.05,waist=[-41,0])
        self.sustained_short(waist=[-41,0])
        self.assertTrue(brain.comfort_turn(service,self.now))
        self.assertEqual(w.fit.motion['fitHand'],'L')
        self.assertEqual(w.snapshot(self.now)['action'],'pose')
        self.sense(.4,held=True,waist=[-30,0])
        self.assertFalse(w.fit.motion)
        self.assertEqual(w.fit.last['result'],'interrupted')
        self.assertEqual(w.s['activity']['action'],'pose')

    def sustained_short(self, **offsets):
        for _ in range(7):
            self.sense(.45,**offsets)

    def test_waist_tug_preserves_walk_and_next_action(self):
        w=self.w
        self.sustained(waist=[-1,0])
        uid=w.begin(dict(action='walk',target='door'),self.now)
        self.sense(.05,waist=[-42,0])
        self.sense(.74,waist=[-42,0])
        self.assertTrue(self.attempt())
        p=w.snapshot(self.now)
        self.assertEqual(p['actionId'],uid)
        self.assertEqual(p['action'],'walk')
        self.assertEqual(p['fitMotion']['fitHand'],'R')
        self.assertNotEqual(p['fitMotion']['id'],uid)
        self.sense(.55,waist=[-36,0])
        q=w.snapshot(self.now)
        self.assertGreater(q['distance'],p['distance'])
        self.assertGreater(q['progress'],p['progress'])
        self.assertGreater(q['fitMotion']['progress'],p['fitMotion']['progress'])
        self.sense(2.1,gripped=True,waist=[-12,0])
        self.now+=.1
        w.tick(self.now)
        self.assertEqual(w.fit.history[-1]['activity'],'walk')
        self.assertEqual(w.fit.last['result'],'comfortable')
        self.assertEqual(w.fit.history[-1]['before'],42)
        self.assertEqual(w.fit.history[-1]['after'],12)
        self.now+=10
        w.tick(self.now)
        self.assertEqual(w.s['lastOutcome'],dict(action='walk',id=uid,ok=True))
        self.assertEqual(w.s['turns'],1)
        self.cycle.record.assert_not_called()

    def test_strap_reach_during_dance_requires_same_overlay_and_contact(self):
        w=self.w
        uid=w.begin(dict(action='dance',target='Steps'),self.now)
        phase=w.s['activity']['phases'][-1]['motion']
        self.sense(phase['start']-self.now+.05,right_strap=[-30,10])
        self.sustained_short(right_strap=[-30,10])
        self.assertTrue(self.attempt())
        p=w.snapshot(self.now)
        self.assertEqual((p['action'],p['actionId']),('dance',uid))
        self.assertEqual(p['fitMotion']['fitHand'],'L')
        self.now+=2.6
        w.tick(self.now)
        release=dict(outfit=w.s['outfit'],clock=w.s['clock'],actionId=uid,held=False,
                     offsets={'right_strap':[0,0]},gripped=True)
        for bad in ({},{'fitMotionId':'old'},dict(fitMotionId=w.fit.motion['id'],gripped=1)):
            self.assertFalse(w.fit.report(w.s,dict(release,**bad),self.now))
        self.sense(.1,right_strap=[0,0])
        w.tick(self.now+.01)
        self.assertEqual(w.fit.last['result'],'unconfirmed')
        self.assertFalse(w.fit.history[-1]['gripped'])
        self.assertEqual(w.s['activity']['id'],uid)

    def test_explicit_adjustment_preempts_reflex_and_stays_deliberate(self):
        w=self.w
        self.sustained(waist=[-42,0])
        self.assertTrue(self.attempt())
        uid=w.begin(dict(action='adjust',target='left_strap'),self.now)
        self.assertFalse(w.fit.motion)
        self.assertEqual(w.fit.history[-1]['result'],'interrupted')
        self.assertNotIn('fitMotion',w.snapshot(self.now))
        self.now+=w.s['activity']['duration']+.01
        w.tick(self.now)
        self.assertEqual(w.s['lastOutcome'],dict(id=uid,action='adjust',ok=True))
        self.assertEqual(w.s['last'],'adjust left_strap')
        self.sustained(left_strap=[0,16])
        self.assertFalse(self.attempt())
        self.assertEqual(w.fit.goal(w.s,'left_strap'),[0,16])

    def test_delayed_android_refresh_does_not_steal_the_free_hand(self):
        w=self.w
        w.s['phoneHeld']=True
        w.device.await_next=True
        self.sustained(waist=[-30,0])
        self.assertTrue(self.attempt())
        self.assertEqual(w.fit.motion['fitHand'],'R')
        # The release was rendered late. The camera can still use the hand.
        self.now+=2.6
        w.tick(self.now)
        self.assertTrue(w.fit.motion)
        w.phone_seen=w.frame_seen=self.now
        w.begin(dict(action='photo',target='rear'),self.now)
        self.assertNotIn('fitMotion',w.snapshot(self.now))
        self.assertEqual(w.fit.last['result'],'interrupted')

    def test_protect_support_hands_camera_and_phone_taps_but_keep_sensing(self):
        w=self.w
        self.sustained(waist=[-44,0])
        for target in ('handstand','plank','tree'):
            w.begin(dict(action='practice',target=target),self.now)
            part=w.s['activity']['phases'][-1]['motion']
            self.sense(part['start']-self.now+.01,waist=[-41,0])
            self.sustained_short(waist=[-41,0])
            self.assertFalse(self.attempt())
            self.assertEqual(w.fit.observe(w.s,self.now)['shifted'],['waist'])
            self.now=w.s['activity']['start']+w.s['activity']['duration']+.01
            w.tick(self.now)
        w.s['phoneHeld']=True
        self.sustained(left_strap=[-25,5])
        self.assertTrue(self.attempt())
        w.phone_seen=w.frame_seen=self.now
        w.begin(dict(action='photo',target='rear'),self.now)
        self.assertFalse(w.fit.motion)
        self.assertEqual(w.fit.last['result'],'interrupted')
        self.sustained(waist=[-34,0])
        self.assertFalse(self.attempt())

    def test_every_decision_including_focused_android_receives_actual_fit(self):
        self.sustained(waist=[-8,0],left_strap=[2,4])
        self.assertNotIn('clothingFit',self.w.snapshot(self.now))
        obs=self.w.observe(self.now)
        config=brain.read_config(self.root)
        for focused in (False,True):
            if focused:
                obs['phoneTask']={'status':'active','request':obs['readThrough']}
                obs['available']['phone']=['tap']
                obs['android']={'package':'example'}
            with patch.object(brain,'SHARE',self.root),patch.object(brain.tasks,'next_step',return_value=None), \
                    patch.object(brain,'_complete',return_value={'action':'wait'}) as model:
                brain.choose(config,obs)
            body=model.call_args.args[0]
            payload=json.loads(body['messages'][1]['content'])
            self.assertEqual(payload['clothingFit']['millimetres']['waist']['at'],[-8,0])
            self.assertEqual(payload['clothingFit']['outfit'],'Pink')
            self.assertNotIn('fitPreferences',payload)
            if not focused:
                self.assertIn('prefer_fit',payload['available'])
                self.assertIn('fitSetting',body['response_format']['json_schema']['schema']['properties'])

    def test_only_authenticated_renderer_can_supply_revision_matched_positions(self):
        models=self.root/'sim'/'models'
        models.mkdir(parents=True)
        (models/'portrait.gz').write_bytes(b'test')
        for name in ('portrait','silk'):
            (models/(name+'.sha256')).write_text(hashlib.sha256(b'test').hexdigest())
        service=server.Resident(models.parent)
        self.addCleanup(service.world.db.close)
        httpd=server.Server(service,0)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        threading.Thread(target=httpd.serve_forever,daemon=True).start()
        def send(role, revision, values):
            conn=http.client.HTTPConnection(*httpd.server_address,timeout=3)
            try:
                conn.request('PUT','/api/lens',b'\xff\xd8\xff\xd9',{
                    'Authorization':'Bearer '+service.keys[role],
                    'X-Room-Revision':revision, 'X-Clothing-Fit':values})
                response=conn.getresponse()
                response.read()
                return response.status
            finally:
                conn.close()
        report=json.dumps(dict(outfit='Pink',clock=0,actionId='',held=False,offsets=dict(waist=[-8,0])))
        self.assertNotEqual(send('owner','base',report),200)
        self.assertEqual(send('renderer','old',report),200)
        self.assertEqual(send('renderer','base','bad'),200)
        self.assertEqual(service.world.fit.offsets,{})
        self.assertEqual(send('renderer','base',report),200)
        self.assertEqual(service.world.fit.offsets,{'waist':[-8,0]})
