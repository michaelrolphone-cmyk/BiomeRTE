"""A styling action shares the ordinary pose, persistence and shutter paths."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import appearance
import brain
import camera_roll
import comfort
from server import live_motion
from world import DURATION, World, motion


class Groom(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'room.sqlite'
        self.now=10.
        self.open()
        self.w.s['hair']='HairLoose'

    def open(self):
        self.w=World(self.path,self.now,silk=True)
        self.addCleanup(self.w.db.close)

    def finish(self):
        self.now+=self.w.s['activity']['duration']+.01
        self.w.tick(self.now)
        self.assertIsNone(self.w.s['activity'])

    def test_either_hand_and_each_section_survive_pause_restart_and_exposure(self):
        w=self.w
        for posture,side in zip(('standing','sitting','lying'),('left','right','left')):
            w.s.update(posture=posture)
            target=side+'_temple_tuck'
            w.style(dict(action='groom',target=target),self.now)
            mid=self.now+DURATION['groom']/2
            pose=appearance.geometry(w,mid)
            self.assertEqual((pose['action'],pose['target']),('groom',target))
            self.assertAlmostEqual(pose['progress'],.5)
            self.assertFalse(comfort.hands(w.s,'waist',mid))
            with patch('server.time.time',return_value=mid):
                self.assertEqual(live_motion(w.s)['target'],target)
            self.finish()
            self.assertEqual(w.s['posture'],posture)
            self.assertEqual(w.s['hair'],'HairLoose')
            self.assertIn(side+'_temple_release',w.choices(self.now)['groom'])
        w.begin(dict(action='groom',target='right_back_drape'),self.now)
        w.pause(True,self.now+.6)
        w.db.close()
        self.open()
        w=self.w
        self.assertEqual(w.snapshot(self.now+20)['target'],'right_back_drape')
        self.now+=20
        w.pause(False,self.now)
        self.finish()
        pose=appearance.geometry(w,self.now)
        self.assertEqual(pose['hairSet'],dict(left_temple='tuck',right_temple='tuck',right_back='drape'))
        exposure=camera_roll.exposure(w.snapshot(self.now),dict(action='photo'),'',{})
        pose['hairSet'].clear()
        self.assertEqual(exposure['state']['hairSet'],w.s['hairSet'])
        w.begin(dict(action='groom',target='right_temple_release'),self.now)
        self.finish()
        self.assertNotIn('right_temple',w.s['hairSet'])
        w.begin(dict(action='groom',target='left_temple_lift'),self.now)
        self.finish()
        self.assertEqual(w.s['hairSet'],dict(right_back='drape'))
        self.assertEqual(exposure['state']['hairSet']['right_temple'],'tuck')
        w.begin(dict(action='hair',target='HairBraid'),self.now)
        self.finish()
        self.assertEqual(w.s['hairSet'],{})
        tied=w.choices(self.now)['groom']
        self.assertIn('left_length_drape',tied)
        self.assertIn('right_temple_lift',tied)
        self.assertNotIn('right_length_lift',tied)
        self.assertNotIn('left_back_sweep',tied)

    def test_walk_with_phone_keeps_its_path_and_the_support_hand(self):
        w=self.w
        w.s['phoneHeld']=True
        options=w.choices(self.now)['groom']
        self.assertTrue(options and all(k.startswith('right_') for k in options))
        for invalid in ['left_length_lift','right_length_unknown','right_temple_release','left']:
            with self.assertRaises(ValueError):
                w.begin(dict(action='groom',target=invalid),self.now)
            with self.assertRaises(ValueError):
                w.begin(dict(action='walk',target='vanity',groom=invalid),self.now)
        goal=dict(action='walk',target='vanity')
        ordinary=motion(w.s,goal,self.now)
        w.begin(dict(goal,groom='right_side_sweep'),self.now)
        self.assertEqual(w.s['activity']['poses'],ordinary['poses'])
        mid=self.now+DURATION['groom']/2
        pose=appearance.geometry(w,mid)
        self.assertEqual(pose['action'],'walk')
        self.assertEqual(pose['hairMotion']['target'],'right_side_sweep')
        self.assertAlmostEqual(pose['hairMotion']['progress'],.5)
        with patch('server.time.time',return_value=mid):
            self.assertEqual(live_motion(w.s)['hairMotion'],pose['hairMotion'])
        self.assertFalse(comfort.hands(w.s,'waist',mid))
        self.finish()
        self.assertTrue(w.s['phoneHeld'])
        self.assertEqual(w.s['hairSet'],dict(right_side='sweep'))
        self.assertEqual(w.s['lastOutcome']['action'],'walk')

    def test_stale_solve_and_older_read_cannot_confirm_a_new_gesture(self):
        w=self.w
        s=w.s
        sample=dict(revision=s['roomRevision'],clock=0,actionId='',outfit=s['outfit'],
                    hair=dict(style=s['hair'],leftFront=40,leftBack=15,rightFront=30,rightBack=15))
        self.assertTrue(appearance.receive(w,sample,self.now))
        self.assertEqual(w.observe(self.now)['hairFit']['status'],'measured')
        obs=dict(available=w.choices(self.now),last='read',lastOutcome=dict(action='read',ok=True),
                 readThrough=42,conversation=[])
        for text,target in [('Tuck your hair behind your left ear','left_temple_tuck'),
                            ('Sweep your hair behind your right shoulder','right_side_sweep'),
                            ('Drape your hair over your left shoulder','left_length_drape')]:
            obs['conversation']=[{'id':42,'from':'owner','text':text}]
            d=brain.directed_movement(obs)
            self.assertEqual((d['action'],d['target']),('groom',target))
            self.assertIsNone(brain.directed_movement(dict(obs,readThrough=41)))
        w.begin(d,self.now)
        self.finish()
        self.assertFalse(appearance.receive(w,dict(sample,clock=s['clock']),self.now))
        self.assertEqual(w.observe(self.now)['hairFit']['status'],'unavailable')
        updated=dict(sample,clock=s['clock'],revision=s['roomRevision'])
        self.assertTrue(appearance.receive(w,updated,self.now))
        self.assertEqual(w.observe(self.now)['hairFit']['status'],'measured')
