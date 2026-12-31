"""Repeatable contact training, transport, slip and serialization checks."""
import json
import math
import unittest
from unittest.mock import patch

import grasp
import room_paths


def at(key):
    s = dict(x=.22,z=.54,yaw=.34,distance=0,objects={},graspSkills={})
    s['x'],s['z'],s['yaw'] = room_paths.approach(s,key)
    return s


class Grips(unittest.TestCase):
    def test_training_is_measured_and_only_retained_on_completion(self):
        s = at('phone')
        g = grasp.plan(s,'phone',mode='pick')['grasp']
        self.assertTrue(g['passed'])
        self.assertFalse(s['graspSkills'])
        self.assertGreater(g['probes'][0][1],g['probes'][-1][1])
        self.assertGreater(g['probes'][-1][0],g['probes'][0][0])
        self.assertTrue(grasp.finish(s,g))
        restored = json.loads(json.dumps(s))
        retry = grasp.plan(restored,'phone',mode='release')['grasp']
        self.assertLess(len(retry['probes']),len(g['probes']))
        self.assertTrue(grasp.finish(restored,retry))
        self.assertEqual(restored['graspSkills']['phone']['successes'],2)
        self.assertLess(math.dist(grasp.pose(restored,'phone')[:3],
                                  grasp.OBJECTS['phone']['center']),.001)

    def test_grip_has_two_sides_before_motion_and_unloads_before_withdrawal(self):
        s = at('lipstick')
        src = grasp.pose(s,'lipstick')
        dest = grasp.destination(s,'lipstick')
        plan = grasp.plan(s,'lipstick',dest)
        g = json.loads(json.dumps(plan['grasp']))
        prev = src
        differing = False
        for i in range(151):
            visible = dict(s)
            grasp.sample(visible,g,i/150)
            p = grasp.pose(visible,'lipstick')
            hand = visible['grip']['hands'][0]
            if i < 30:
                self.assertEqual(p,src)
            if i > 138:
                self.assertFalse(visible['grip']['contact'])
            self.assertLess(math.dist(prev[:3],p[:3]),.035)
            if hand['close']==1:
                self.assertTrue(visible['grip']['contact'])
                self.assertEqual(len(hand['fingers']),4)
                def signed(v):
                    return sum(a*(x-y) for a,x,y in zip(hand['axis'],v,hand['center']))
                self.assertGreater(signed(hand['thumb']),0)
                for pad in hand['fingers']:
                    self.assertLess(signed(pad),0)
                differing |= math.dist(hand['center'],p[:3])>.0002
            prev = p
        self.assertTrue(differing, 'object must lag the hand under load')
        self.assertLess(math.dist(prev[:3],dest[:3]),.002)

    def test_no_traction_or_no_opposition_cannot_move_object(self):
        with patch.dict(grasp.OBJECTS['lipstick'],friction=0):
            s = at('lipstick')
            g = grasp.plan(s,'lipstick',grasp.destination(s,'lipstick'))['grasp']
            self.assertFalse(g['passed'])
            self.assertFalse(grasp.finish(s,g))
            self.assertEqual(grasp.pose(s,'lipstick')[:3],grasp.OBJECTS['lipstick']['center'])
        self.assertEqual(grasp._contact(.11,1,.6,44,1,0,opposing=False),0)
        self.assertEqual(grasp._contact(.11,1,.6,44,0,0),0)
        self.assertEqual(grasp._contact(.11,1,.6,44,1,.06),0)

    def test_fully_closed_digits_off_the_handle_transmit_no_force(self):
        # A motor closure command alone cannot pick up an object. Offset the
        # actual finger pads while preserving the thumb, wrist and force.
        original = grasp._hands
        def miss(*args):
            hands = original(*args)
            for hand in hands:
                for finger in hand['fingers']:
                    finger[1] += .09
            return hands
        s = at('lipstick')
        src = grasp.pose(s,'lipstick')
        with patch.object(grasp,'_hands',miss):
            g = grasp.plan(s,'lipstick',grasp.destination(s,'lipstick'))['grasp']
        self.assertTrue(any(row[14]==1. for row in g['samples']))
        self.assertFalse(any(row[16]>0 for row in g['samples']))
        self.assertFalse(grasp.finish(s,g))
        self.assertEqual(src,grasp.pose(s,'lipstick'))
        self.assertIn('missed',s['graspSkills']['lipstick']['lastFailure'])
        self.assertGreater(s['graspSkills']['lipstick']['pace'],1)
        # On a subsequent attempt the resident tries a slower carry and can
        # recover without an owner resetting the object or its learned grip.
        retry = grasp.plan(s,'lipstick',grasp.destination(s,'lipstick'))['grasp']
        self.assertTrue(grasp.finish(s,retry))
        self.assertGreater(len(retry['samples']),len(g['samples']))

    def test_release_in_midair_slips_to_surface(self):
        original = grasp._hands
        def slip(*args):
            hands = original(*args)
            if args[2][1] > .95:
                hands[0]['thumb'][1] -= .16
            return hands
        s = at('lipstick')
        with patch.object(grasp,'_hands',slip):
            g = grasp.plan(s,'lipstick',grasp.destination(s,'lipstick'))['grasp']
        self.assertFalse(g['passed'])
        self.assertGreater(max(row[9] for row in g['samples']),.94)
        # Momentum carries the falling tube onto the adjacent cotton pad.
        support = grasp.pose(s,'pad')[1]+grasp.OBJECTS['pad']['size'][1]/2
        self.assertAlmostEqual(g['samples'][-1][9],support+.06,places=4)
        self.assertFalse(grasp.finish(s,g))
        self.assertGreater(s['graspSkills']['lipstick']['force'],g['probes'][-1][0])

    def test_supports_and_bimanual_slide(self):
        s = at('vanity')
        supported = grasp.supported(s,'vanity')
        self.assertTrue({'brush_1','cup','tray','phone'} <= set(supported))
        self.assertNotIn('phone',grasp.supported(dict(s,phoneHeld=True),'vanity'))
        g = grasp.plan(s,'vanity',grasp.destination(s,'vanity'),free=room_paths.free)['grasp']
        self.assertTrue(g['passed'])
        self.assertEqual(g['hands'],2)
        before = grasp.pose(s,'brush_1')
        grasp.finish(s,g)
        self.assertAlmostEqual(grasp.pose(s,'brush_1')[2]-before[2],.2,places=4)
        self.assertAlmostEqual(grasp.pose(s,'vanity')[1],.39,places=5)

    def test_invalid_destination_and_blocked_footing(self):
        s = at('bed')
        for p in ([3,0,2,0],[0,.7,1,0],[0,0,math.inf,0],grasp.pose(s,'vanity')):
            with self.assertRaises(ValueError):
                grasp.destination(s,'bed',p)
        with self.assertRaises(ValueError):
            grasp.plan(s,'bed',grasp.destination(s,'bed'),free=lambda *_:False)
        self.assertFalse(s['objects'])

    def test_every_authored_object_enters_a_contact_trajectory(self):
        for key in grasp.OBJECTS:
            with self.subTest(key=key):
                s = at(key)
                src = grasp.pose(s,key)
                dest = grasp.destination(s,key)
                path = []
                if not grasp.heavy(key):
                    goal = room_paths.approach(s,key,dest)
                    path = [step[:4] for step in room_paths.walk(s,goal)]
                g = grasp.plan(s,key,dest,path=path,free=room_paths.free)['grasp']
                self.assertTrue(g['passed'],g['reason'])
                self.assertTrue(any(row[16]>0 for row in g['samples']))
                self.assertTrue(grasp.finish(s,g))
                final = grasp.pose(s,key)
                self.assertGreater(math.dist(final[:3],src[:3]),.02)
                self.assertLess(math.dist(final[:3],dest[:3]),.003)

    def test_brush_can_be_recovered_from_floor_and_used(self):
        s = at('brush')
        p = grasp.destination(s,'brush','rug')
        self.assertTrue(grasp.finish(s,grasp.plan(s,'brush',p)['grasp']))
        g = grasp.plan(s,'brush',mode='apply')['grasp']
        self.assertTrue(grasp.finish(s,g))
        self.assertLess(math.dist(grasp.pose(s,'brush')[:3],p[:3]),.002)

    def test_makeup_brush_tip_reaches_face_then_returns(self):
        s = at('brush')
        for mode in ('apply','remove'):
            g = grasp.plan(s,'brush',mode=mode)['grasp']
            visible = dict(s)
            grasp.sample(visible,g,.5)
            self.assertTrue(visible['grip']['contact'])
            x,y,z,yaw,pitch = visible['objects']['brush']
            tip = [x+.1*math.sin(pitch)*math.sin(yaw),
                   y+.1*math.cos(pitch), z+.1*math.sin(pitch)*math.cos(yaw)]
            self.assertLess(math.dist(tip,[s['x'],1.44,s['z']-.108]),.055)
            self.assertTrue(grasp.finish(s,g))
            self.assertLess(math.dist(grasp.pose(s,'brush')[:3],
                                      grasp.OBJECTS['brush']['center']),.002)
