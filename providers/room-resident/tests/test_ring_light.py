"""Physical setup, persistence and one handset across resident actions."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import camera_roll
import grasp
import room_paths
from world import World, places


class PortableLight(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'room.sqlite'
        self.now=10.
        self.open()

    def open(self):
        self.w=World(self.path,self.now,silk=True)
        self.addCleanup(self.w.db.close)

    def finish(self,ok=True):
        a=self.w.s['activity']
        self.now+=a['duration']+.01
        self.w.tick(self.now)
        self.assertIsNone(self.w.s['activity'])
        self.assertEqual(self.w.s['lastOutcome']['ok'],ok)
        return self.w.s['ringLight']

    def start(self,target,**fields):
        self.w.begin(dict(action='ring_light',target=target,**fields),self.now)
        return self.w.s['activity']['phases'][-1]['motion']

    def test_resident_only_and_migration_preserve_activity(self):
        self.w.begin(dict(action='wait',seconds=7),self.now)
        uid=self.w.s['activity']['id']
        self.w.s.pop('ringLight')
        with self.w.db: self.w.persist()
        self.w.db.close()
        self.open()
        self.assertEqual(self.w.s['activity']['id'],uid)
        self.assertFalse(self.finish()['on'])
        obs=self.w.observe(self.now)
        self.assertIn('mount',obs['available']['ring_light'])
        self.assertIn('kelvin',obs['ringLightGuide'])
        for payload in (dict(action='ring_light',target='set',on=True),
                        dict(action='move_object',target='ring_light')):
            with self.assertRaises(ValueError):
                self.w.style(payload,self.now)
        self.assertFalse(self.w.s['ringLight']['on'])

    def test_limits_real_height_and_atomic_invalid_edits(self):
        for height,tilt,pan,power,temp in ((0,-90,-180,0,2700),(84,90,180,100,6500)):
            self.start('set',height=height,tilt=tilt,pan=pan,brightness=power,kelvin=temp,on=True)
            light=self.finish()
            self.assertEqual((light['height'],light['tilt'],light['pan'],light['brightness'],light['kelvin']),
                             (height,tilt,pan,power,temp))
            self.assertTrue(light['on'])
        for target,fields in [('set',dict(height=-1)),('set',dict(height=True)),('set',dict(height=85)),
                              ('set',dict(brightness=101)),('set',dict(kelvin=1000)),('set',dict(on=1)),
                              ('set',dict(pan=181)),('set',dict(tilt=math.nan)),('move',dict(support='bed')),
                              ('move',dict(x=0)),('move',dict(x=math.inf,z=1)),
                              ('move',dict(x=-1.7,z=-1.2)),('move',dict(x=0,z=0,support='vanity')),
                              ('move',dict(support='vanity',height=84))]:
            with self.subTest(target=target,fields=fields), self.assertRaises(ValueError):
                self.start(target,**fields)
            self.assertIsNone(self.w.s['activity'])
            self.assertEqual(self.w.s['ringLight'],light)

    def test_carry_and_clamp_survive_paused_restart_and_follow_support(self):
        self.start('mount')
        self.assertTrue(self.finish()['mounted'])
        step=self.start('move',support='vanity',height=0)
        self.now=step['start']+step['duration']/2
        self.w.pause(True,self.now)
        mid=self.w.snapshot(self.now)
        self.assertTrue(mid['grip']['contact'])
        self.assertGreater(mid['ringLight']['baseY'],.78)
        self.assertTrue(mid['ringLight']['mounted'])
        self.w.db.close()
        self.open()
        self.now+=180
        self.assertEqual(self.w.snapshot(self.now)['ringLight'],mid['ringLight'])
        self.w.pause(False,self.now)
        light=self.finish()
        self.assertEqual(light['baseY'],.78)
        self.assertEqual(light['height'],0)
        self.assertGreater(math.hypot(light['x']+.54,light['z']+1.96),.15)
        self.assertGreater(light['x']-(-.1+.075/2),.098)
        self.w.begin(dict(action='move_object',target='vanity'),self.now)
        moved=self.finish()
        self.assertAlmostEqual(moved['z']-light['z'],.2,places=3)
        self.assertTrue(moved['mounted'])
        self.start('move',support='bench',height=80)
        self.assertAlmostEqual(self.finish()['baseY'],.509)
        self.start('move',support='floor',x=1.3,z=-.84,height=84)
        light=self.finish()
        self.assertEqual((light['x'],light['baseY'],light['z']),(1.3,0.,-.84))
        self.assertFalse(room_paths.free(self.w.s,1.3,-.84))
        self.w.db.close()
        self.open()
        self.assertEqual(self.w.s['ringLight'],light)
        self.assertTrue(light['mounted'])

    def test_move_preserves_settings_and_honors_an_explicit_change(self):
        self.start('set',height=31,pan=30,tilt=-15,brightness=95,kelvin=3200,on=True)
        before=self.finish().copy()
        self.start('move',support='floor',x=1.3,z=-.84)
        after=self.finish().copy()
        for key in ('height','pan','tilt','brightness','kelvin','on','mounted'):
            self.assertEqual(after[key],before[key],key)
        self.assertEqual((after['x'],after['z']),(1.3,-.84))
        self.start('move',support='floor',x=1.3,z=-.84)
        self.assertEqual(self.finish(),after)
        self.start('move',support='floor',x=1.3,z=-.84,height=40,pan=50)
        after=self.finish()
        self.assertEqual((after['height'],after['pan'],after['tilt']),(40,50,-15))

    def test_move_obeys_clearance_without_silently_lowering_light(self):
        self.start('set',height=84,pan=45,tilt=-10)
        before=self.finish().copy()
        with self.assertRaises(ValueError):
            self.start('move',support='vanity')
        self.assertIsNone(self.w.s['activity'])
        self.assertEqual(self.w.s['ringLight'],before)

    def test_model_capability_exposes_real_units_and_move_effect(self):
        import resident_interface
        available={'ring_light':['set','move']}
        effects=resident_interface.capability_effects(available)['ring_light']
        self.assertIn('inches',effects['set'][0])
        self.assertIn('metres',effects['move'][0])
        self.assertIn('retained',effects['move'][0])
        variants=resident_interface.schema(available,{})['properties']['operation']['oneOf']
        args={v['properties']['target']['enum'][0]:v['properties'] for v in variants}
        self.assertIn('Inches',args['set']['height']['description'])
        self.assertIn('Degrees',args['set']['pan']['description'])
        self.assertIn('metres',args['move']['x']['description'])
        self.assertEqual(args['set']['height']['maximum'],84)

    def test_single_handset_walking_free_and_immutable_front_capture(self):
        step=self.start('mount')
        self.assertIn('pick_up',[a['motion']['action'] for a in self.w.s['activity']['phases']])
        mid=self.w.snapshot(step['start']+step['duration']/2)
        self.assertAlmostEqual(mid['ringPhoneMix'],.5)
        self.assertTrue(mid['phoneHeld'])
        self.assertFalse(mid['ringLight']['mounted'])
        self.finish()
        self.assertFalse(self.w.s['phoneHeld'])
        self.assertIn('mounted',self.w.observe(self.now)['phoneLocation'])
        for bad in (dict(action='pick_up'),dict(action='move_object',target='phone'),
                    dict(action='ring_light',target='mount')):
            with self.assertRaises(ValueError): self.w.begin(bad,self.now)
        self.w.begin(dict(action='walk',target='rug'),self.now)
        light=self.finish()
        x,z,h=places(self.w.s)['rug']
        self.assertAlmostEqual(h,math.atan2(light['x']-x,light['z']-z))
        self.assertAlmostEqual(self.w.s['yaw'],h)
        self.w.s['yaw']+=1.
        self.w.phone_seen=self.w.frame_seen=self.now
        choices=self.w.choices(self.now)
        for k in ('phone','read','pick_up','put_down'):
            self.assertNotIn(k,choices)
        self.assertIn('text',choices) # direct Room channel doesn't consume a mounted phone
        for k in ('photo','video'):
            self.assertIn('front',choices[k])
        self.w.begin(dict(action='video',target='front',seconds=2),self.now)
        a=self.w.s['activity']
        frame=self.w.snapshot(self.now+a['duration'])
        self.assertAlmostEqual(frame['yaw'],h)
        self.assertFalse(frame['phoneHeld'])
        recipe=camera_roll.exposure(frame,a,None,[])
        frame['ringLight']['tilt']=11
        self.assertEqual(recipe['state']['ringLight'],light)
        self.assertTrue(recipe['state']['ringLight']['mounted'])
        self.assertEqual(recipe['frames'],48)

    def test_failed_pick_prevents_mount_and_unmount_restores_phone(self):
        with patch.dict(grasp.OBJECTS['phone'],friction=0):
            self.start('mount')
            self.assertFalse(self.finish(False)['mounted'])
            self.assertFalse(self.w.s['phoneHeld'])
        self.w.begin(dict(action='pick_up'),self.now)
        self.finish()
        self.assertTrue(self.w.s['phoneHeld'])
        self.start('mount')
        self.assertEqual([p['motion']['action'] for p in self.w.s['activity']['phases']],['walk','ring_light'])
        self.finish()
        self.w.inbox('hello','new-message',self.now)
        self.assertIn('Read directly in the Room',self.w.observe(self.now)['notification'])
        self.start('unmount')
        self.assertFalse(self.finish()['mounted'])
        self.assertTrue(self.w.s['phoneHeld'])
        self.w.phone_seen=self.now
        self.assertIn('read',self.w.choices(self.now))
        self.assertEqual(self.w.s['readThrough'],0)
        self.assertIsNone(self.w.phone(self.now)['command'])
