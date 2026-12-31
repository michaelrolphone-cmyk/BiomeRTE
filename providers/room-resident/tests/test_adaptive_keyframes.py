"""Shutter-space scheduling fixtures, using the real camera delta encoder."""
from copy import deepcopy
import math
import sqlite3
import unittest

from adaptive_keyframes import select_keyframes
from camera_roll import record_frame, recording_recipe


def recording(changes, n=96):
    record = dict(lens='front', start=0., timeline=[])
    for i in range(n):
        record_frame(record, dict(clock=3+i/24, **changes(i)))
    return recording_recipe(record)


class AdaptiveKeyframes(unittest.TestCase):
    mandatory = [0, 48, 95]

    def selected(self, changes):
        plan = recording(changes)
        before = deepcopy(plan)
        indices = select_keyframes(plan, self.mandatory)
        self.assertEqual(indices, select_keyframes(plan, reversed(self.mandatory)))
        self.assertEqual(plan, before)
        self.assertEqual(indices, sorted(set(indices)))
        self.assertTrue(set(self.mandatory) <= set(indices))
        self.assertTrue(all(b-a >= 6 for a,b in zip(indices,indices[1:])))
        return indices

    def test_quiet_clip_and_wraparound_are_sparse(self):
        def quiet(i):
            return dict(actionId=str(i), progress=i/95, x=.01*math.sin(i),
                        faceChannels={'jaw': .04*math.cos(i)}, distance=i/12,
                        yaw=(math.pi-.01)*(-1)**i,
                        ringLight={'mounted':True,'pan':179.5*(-1)**i},
                        room={'daylight':50+i/100}, hour=10+i/86400)
        self.assertEqual(self.selected(quiet), self.mandatory)
        self.assertEqual(self.selected(lambda i: dict(x=i/125)), self.mandatory)
        self.assertEqual(select_keyframes(dict(frames=96),self.mandatory), self.mandatory)

    def test_corner_fast_travel_and_reversal(self):
        self.assertEqual(self.selected(lambda i: dict(x=.03*min(i,24), z=.03*max(0,i-24))),
                         [0,24,48,95])
        self.assertEqual(self.selected(lambda i: dict(x=max(0,1-abs(24-i)/24))),[0,24,48,95])
        self.assertIn(24, self.selected(lambda i: dict(x=i/16)))

    def test_pose_track_uses_progress_not_repeated_knots(self):
        track = [{'at':0}, {'at':.5, 'joints':{'UpperArmL':[85,0,0]}}, {'at':1}]
        def sample(i):
            return dict(motionTrack=track,progress=min(i/48,1))
        self.assertEqual(self.selected(sample),[0,24,48,95])
        self.assertEqual(self.selected(lambda i:sample(24)),self.mandatory)

    def test_motor_quaternion_sign_and_rotation(self):
        def sample(i,wave):
            a = max(0,1-abs(24-i)/24) if wave else 0.
            sign = (-1)**i
            return dict(motor={'pose':[sign*math.sin(a),0,0,sign*math.cos(a),0,0,0]})
        self.assertEqual(self.selected(lambda i:sample(i,False)),self.mandatory)
        self.assertIn(24,self.selected(lambda i:sample(i,True)))

    def test_expression_and_hand_contact(self):
        self.assertIn(26,self.selected(lambda i:dict(expression='Smile' if i==26 else 'Rest')))
        self.assertIn(66,self.selected(lambda i:dict(faceChannels={'jaw':max(0,1-abs(66-i)/10)})))
        self.assertEqual(self.selected(lambda i:dict(grip=dict(id='brush',contact=i>=23))),
                         [0,23,48,95])
        self.assertEqual(self.selected(lambda i:dict(grip=dict(id='brush')) if i<75 else {}),
                         [0,48,75,95])

    def test_handset_ring_and_lighting(self):
        self.assertIn(15,self.selected(lambda i:dict(objects={'phone':[0,.6 if i>=15 else .1,0,0]})))
        self.assertIn(28,self.selected(lambda i:dict(ringLight={'mounted':True,'tilt':32 if i>=28 else 0})))
        self.assertIn(72,self.selected(lambda i:dict(lamp=i>=72)))
        self.assertEqual(self.selected(lambda i:dict(ringLight={'on':False,'brightness':i})),self.mandatory)

    def test_keep_four_generated_context_frames_free_at_seams(self):
        self.assertEqual(self.selected(lambda i: dict(expression='Smile' if i>=45 else 'Rest')),
                         self.mandatory)
        self.assertLessEqual(len(self.selected(lambda i: dict(lamp=i%2==0))), 16)

    def test_apply_remove_before_set(self):
        plan = recording(lambda i:dict(lamp=i>=22))
        plan['timeline'][22]['remove'] = ['lamp','unknown']
        self.assertEqual(select_keyframes(plan, self.mandatory), [0,22,48,95])
        plan['timeline'].pop()
        with self.assertRaises(ValueError):
            select_keyframes(plan, self.mandatory)

    def test_new_shutter_pins_adaptive_indices_across_retry(self):
        import auto_media_pipeline as auto
        from native_video_test import CONTINUITY_WINDOW_POLICY, clip_windows, keyframe_window_offsets
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        auto.init(db)
        auto.set_settings(db,dict(enabled=True,raySamples=8,useControls=False))
        plan = recording(lambda i:dict(grip={'id':'brush','contact':20<=i<64}))
        shutter = auto.prepare(db,'a'*32,plan)
        self.assertEqual(shutter['wanWindowPolicy'], CONTINUITY_WINDOW_POLICY)
        indices = shutter['rayKeyframes']
        self.assertEqual(indices,[0,20,48,64,95])
        self.assertNotIn('rayKeyframes',plan)
        self.assertNotIn('rayKeyframes',auto.prepare(db,'a'*32,plan,new_capture=False))
        self.assertIs(auto.prepare(db,'a'*32,shutter),shutter)
        for start,end,skip,padded in clip_windows(96,CONTINUITY_WINDOW_POLICY):
            offsets = keyframe_window_offsets(start,end,padded,skip=skip,indices=indices)
            if start==0:
                self.assertEqual(offsets[20],20)
            else:
                self.assertEqual(offsets[64-start],64)
                self.assertTrue(all(offset>=4 for offset in offsets))
