import unittest
from threading import Event, Thread
from unittest.mock import Mock, patch

import numpy as np

from parked_gimbal import ParkedGimbal


class SurveyedHoldTests(unittest.TestCase):
    def setUp(self):
        self.parked = ParkedGimbal({})
        self.drive = ("b"*32, 2, 0)
        self.pose = np.eye(4)
        self.pose[:3, 3] = [1, 2, 3]

    def test_zero_uses_only_a_fresh_cached_neutral_observation(self):
        parked = self.parked
        parked.read_drive = Mock(side_effect=AssertionError("Zero performed network I/O"))
        sample = parked.latest = (self.drive, 9.8, 9.9)
        with patch("parked_gimbal.time.monotonic", return_value=10.):
            parked.surveyed("map", self.pose)
            self.assertEqual(parked.anchor[:2], ("map", self.drive))
            np.testing.assert_array_equal(parked.anchor[2], self.pose)
            self.assertIsNot(parked.anchor[2], self.pose)
            self.assertIs(parked.observation, sample)
            cached, anchor = parked.baseline("map")
            self.assertIs(cached, sample)
            np.testing.assert_array_equal(anchor, self.pose)
            for value in (None, (self.drive, 7., 7.1), (self.drive, 11., 11.1),
                          (("b"*32, 2, 1), 9.8, 9.9)):
                parked.latest = value
                parked.surveyed("new-map", self.pose)
                self.assertIsNone(parked.anchor)
        parked.read_drive.assert_not_called()

    def test_motion_and_boot_changes_still_invalidate_a_cached_survey_hold(self):
        parked = self.parked
        for drive in (("b"*32, 3, 0), ("c"*32, 0, 0), ("b"*32, 2, 1)):
            with self.subTest(drive=drive), patch("parked_gimbal.time.monotonic", return_value=10.):
                parked.latest = parked.observation = (self.drive, 9.8, 9.9)
                parked.surveyed("map", self.pose)
                self.assertIsNotNone(parked.anchor)
                parked.read_drive = Mock(return_value=drive)
                parked.sample()
                self.assertIsNone(parked.anchor)

    def test_concurrent_zero_cannot_attach_a_cleared_anchor_to_an_old_pose(self):
        parked, selected, release = self.parked, Event(), Event()
        class PausedPose(tuple):
            def __getitem__(self, index):
                value = super().__getitem__(index)
                if index == 2:
                    selected.set()
                    if not release.wait(3):
                        raise RuntimeError("Test did not release capture")
                return value
        original = parked.anchor = PausedPose(("map", self.drive, self.pose))
        parked.observation = parked.latest = (self.drive, 9., 9.5)
        parked.sample = Mock(return_value=(self.drive, 11., 11.1))
        replies = []
        with patch("parked_gimbal.time.monotonic", return_value=12.):
            worker = Thread(target=lambda: replies.append(parked.bracket("map", (0, 0), (10., 10.5))))
            worker.start()
            try:
                self.assertTrue(selected.wait(1))
                parked.surveyed("map", self.pose)
                self.assertIsNone(parked.anchor)
            finally:
                release.set()
                worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertIs(replies[0]["anchor"], original)
        # PoseGraph rejects a bracket whose anchor identity changed before ingestion.
        self.assertIsNot(replies[0]["anchor"], parked.anchor)


if __name__ == "__main__":
    unittest.main()
