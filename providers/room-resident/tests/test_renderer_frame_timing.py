import unittest
from renderer_progress import RendererProgress
class FrameTiming(unittest.TestCase):
    def test_measured_profile_does_not_change_renderer_authority(self):
        r=RendererProgress();r.begin('session')
        self.assertTrue(r.record(dict(session='session',seq=1,phase='publishing',stage='accepted',frameTiming=dict(bodyClock=2,totalMs=180,bodyMs=90,poseWaitMs=12,invalid='x',bad=float('nan'))),now=1))
        self.assertEqual(r.snapshot(1)['frameTiming'],dict(bodyClock=2,totalMs=180,bodyMs=90,poseWaitMs=12))
        self.assertFalse(r.record(dict(session='old',seq=2,phase='physical',stage='stale',frameTiming=dict(totalMs=1,bodyClock=99)),now=1))
        self.assertEqual(r.snapshot(1)['frameTiming']['bodyClock'],2)
