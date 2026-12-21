"""Camera-roll render budgets, continuous observation and recovery."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import camera_roll
import server


class Scheduling(unittest.TestCase):
    def test_capture_profile_preserves_camera_resolution_and_timebase(self):
        for kind, width, frames, samples in [('photo',2160,1,32), ('video',1080,48,12)]:
            recipe = camera_roll.exposure(dict(clock=20),dict(action=kind,seconds=2),'portrait',[])
            self.assertEqual((recipe['renderProfile'], recipe['samples']), ('v2',samples))
            self.assertEqual((recipe['width'],recipe['height']), (width,width*16//9))
            self.assertEqual((recipe['fps'],recipe['frames']), (24,frames))
            self.assertAlmostEqual(recipe['state']['clock']+(frames-1)/24,20.)

    def test_continuous_viewing_allows_export_after_stable_delivery(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(server,'time',wraps=time) as clock:
            clock.monotonic.return_value = 1
            r = server.Resident(Path(folder))
            try:
                def deliver(t):
                    clock.monotonic.return_value = t
                    r.observe(dict(lens='room',yaw=0,pitch=0,zoom=1,aspect=1),wait=True)
                    r.accept_observer(r.observer['id'],r.world.s['roomRevision'],'',b'frame')
                for t in range(60,76):
                    deliver(t)
                    self.assertEqual(r.camera_busy(),t<75)
                self.assertFalse(r.camera_busy(running=True))
                clock.monotonic.return_value = 78
                self.assertTrue(r.camera_busy())
                self.assertFalse(r.camera_busy(running=True))
                clock.monotonic.return_value = 81
                self.assertTrue(r.camera_busy(running=True))
                for t in range(82,98):
                    deliver(t)
                    self.assertEqual(r.camera_busy(),t<97)
            finally:
                r.world.db.close()
