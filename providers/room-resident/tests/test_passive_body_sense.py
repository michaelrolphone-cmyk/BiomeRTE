import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import appearance
from world import World

class PassiveBodySense(unittest.TestCase):
    def setUp(self):
        self.home=tempfile.TemporaryDirectory();self.addCleanup(self.home.cleanup)
        self.now=100.
        self.w=World(Path(self.home.name)/'room.sqlite',self.now,silk=True)
        self.addCleanup(self.w.db.close)
    def sample(self, **updates):
        s=self.w.snapshot(self.now)
        data=dict(clock=s['clock'],revision=s['roomRevision'],outfit=s['outfit'],
                  actionId=s['actionId'],fitMotionId=s.get('fitMotion',{}).get('id',''),
                  offsets={'waist':[-4,0]},held=False,
                  hair=dict(style=s['hair'],leftFront=10,rightFront=10,leftBack=40,rightBack=40),
                  sampleScope='body-before-room')
        data.update(updates);return data
    def test_passive_actual_body_clock_and_provenance(self):
        packet=self.sample()
        self.assertTrue(appearance.receive(self.w,packet,self.now+.2))
        a=self.w.appearance(self.now+.2)
        self.assertEqual(a['clothingFit']['sampleScope'],'body-before-room')
        self.assertEqual(a['hairFit']['sampleScope'],'body-before-room')
        self.assertEqual(self.w.fit.clock,packet['clock'])
        self.assertAlmostEqual(self.w.fit.at,self.now)
        self.assertFalse(appearance.receive(self.w,packet,self.now+3.))
        self.assertEqual(self.w.fit_samples,1)
        self.assertEqual(self.w.hair_samples,1)
    def test_passive_scope_never_records_motor_or_contact(self):
        for k in ('motorReport','tool','articulation','gripped'):
            with patch('motor.report') as motor,patch('articulation.receive') as articulation:
                self.assertFalse(appearance.receive(self.w,self.sample(**{k:{}}),self.now))
                motor.assert_not_called();articulation.assert_not_called()
        self.assertEqual(getattr(self.w,'fit_samples',0),0)
    def test_new_full_frame_replaces_passive_scope(self):
        self.assertTrue(appearance.receive(self.w,self.sample(),self.now))
        self.now+=.3;self.w.tick(self.now)
        packet=self.sample();packet.pop('sampleScope')
        self.assertTrue(appearance.receive(self.w,packet,self.now))
        a=self.w.appearance(self.now)
        self.assertEqual(a['clothingFit']['sampleScope'],'room-frame')
        self.assertEqual(a['hairFit']['sampleScope'],'room-frame')
