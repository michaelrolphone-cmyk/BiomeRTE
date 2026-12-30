"""Sampling cannot move a frozen body between sleep ticks."""
import unittest
from world import sample, initial


class SleepSampleClock(unittest.TestCase):
    def test_stationary_clock_keeps_accepted_material_boundary(self):
        s=initial(100.)
        s.update(paused=False,sleepBeganAt=99.,clock=10.,_wardrobeCheckpoint={'frameClock':10.125})
        self.assertEqual(sample(s,100.3)['clock'],10.125)
        s['time']=100.31
        self.assertEqual(sample(s,100.32)['clock'],10.125)
        self.assertEqual(s['clock'],10.)
        s.pop('sleepBeganAt')
        s.update(clock=10.125)
        self.assertAlmostEqual(sample(s,100.41)['clock'],10.225)
