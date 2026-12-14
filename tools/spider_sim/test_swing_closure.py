"""Late servo motion must remain in swing evidence until actual replant."""

import unittest
from unittest.mock import patch

import numpy as np

from clearance import FootClearance
from experiment import load_inputs
from gaits import STAND
from physics import Arena


class SwingClosureTests(unittest.TestCase):
    def observer(self):
        return FootClearance(["FR"], {"qualification": {"min_swings": 1}})

    @staticmethod
    def sample(score, hip, *, knee=40, goal=None, touching=False, gap=20, dt=.01):
        score.observe([knee], [hip], [gap], [touching], dt,
                      hip_goal_deg=[hip if goal is None else goal])

    def clear_prefix(self, score, end=10, endpoint=30):
        for hip in range(end + 1):
            self.sample(score, hip, goal=0 if hip == 0 else endpoint)

    def settle(self, score, hip=30):
        for _ in range(12):
            self.sample(score, hip, knee=-10, goal=hip, touching=True, gap=0)

    def test_lowered_target_does_not_close_an_unplanted_foot(self):
        score = self.observer()
        self.clear_prefix(score)
        for hip in range(11, 21):
            self.sample(score, hip, knee=-10, goal=30, gap=0)
        self.assertTrue(score.result()["legs"][0]["unfinished_swing"])
        for hip in range(21, 31):
            self.sample(score, hip, knee=-10, goal=30, gap=0, touching=True)
        self.settle(score)
        result = score.result()
        swing = result["legs"][0]["swings"][0]
        self.assertFalse(result["passed"])
        self.assertFalse(swing["partial"])
        self.assertAlmostEqual(swing["hip_motion_deg"], 30)
        self.assertAlmostEqual(swing["post_lower_motion_deg"], 20)
        self.assertGreater(swing["low_clearance_motion_fraction"], .66)

    def test_first_contact_cannot_hide_the_following_grounded_advance(self):
        score = self.observer()
        self.clear_prefix(score)
        # The old contact-only closure would count one grounded degree and
        # pass, then omit the remaining nineteen degrees of planted advance.
        self.sample(score, 11, knee=-10, goal=30, touching=True, gap=0)
        self.assertTrue(score.result()["legs"][0]["unfinished_swing"])
        for hip in range(12, 31):
            self.sample(score, hip, knee=-10, goal=30, touching=True, gap=0)
        self.settle(score)
        swing = score.result()["legs"][0]["swings"][0]
        self.assertFalse(swing["passed"])
        self.assertAlmostEqual(swing["post_contact_motion_deg"], 20)
        self.assertGreater(swing["low_clearance_motion_fraction"], .66)

    def test_fully_clear_advance_and_actual_goal_convergence_pass(self):
        score = self.observer()
        self.clear_prefix(score, end=30)
        self.settle(score)
        self.assertTrue(score.result()["passed"])
        self.assertEqual(score.result()["legs"][0]["swings"][0]["closure"],
                         "contact and hip goal convergence")

    def test_endpoint_attained_before_touchdown_allows_planted_support_transfer(self):
        score = self.observer()
        self.clear_prefix(score, end=30)
        # The foot arrives while raised, then stays at its endpoint throughout
        # lowering. Small fast integration jitter is not continued advance.
        for i in range(15):
            self.sample(score, 30 + (.03 if i % 2 else -.03), goal=30, knee=10)
        self.sample(score, 30.02, knee=-5, goal=30, touching=True, gap=0)
        first = score.result()["legs"][0]["swings"][0]
        self.assertFalse(first["partial"])
        self.assertLessEqual(first["hip_goal_proven_s"], first["replant_contact_s"])
        # Subsequent commanded planted motion transfers body support. It is
        # outside a swing which already reached its goal and replanted.
        for hip in range(31, 68):
            self.sample(score, hip, knee=-5, goal=hip, touching=True, gap=0)
        result = score.result()
        self.assertTrue(result["passed"])
        self.assertLess(result["legs"][0]["swings"][0]["post_contact_motion_deg"], .1)

    def test_stale_endpoint_visit_does_not_hide_uncommanded_landing_motion(self):
        score = self.observer()
        self.clear_prefix(score, end=30)
        for _ in range(12):
            self.sample(score, 30, goal=30)
        self.sample(score, 20, knee=-5, goal=30, touching=True, gap=0)
        self.assertTrue(score.result()["legs"][0]["unfinished_swing"])
        for hip in range(21, 31):
            self.sample(score, hip, knee=-5, goal=30, touching=True, gap=0)
        self.settle(score)
        self.assertFalse(score.result()["passed"])

    def test_confirmed_planted_reverse_stroke_is_not_charged_as_drag(self):
        score = self.observer()
        for hip in range(21):
            self.sample(score, hip)
        self.sample(score, 20, knee=0, touching=True, gap=0)
        for hip in (19.9, 19.8, 19.6, 19., 10., 0.):
            self.sample(score, hip, knee=0, goal=18, touching=True, gap=0)
        result = score.result()
        self.assertTrue(result["passed"])
        swing = result["legs"][0]["swings"][0]
        self.assertEqual(swing["closure"], "contact and confirmed stance reversal")
        self.assertAlmostEqual(swing["hip_motion_deg"], 20)
        self.assertEqual(swing["low_clearance_motion_fraction"], 0)

    def test_brief_reverse_noise_does_not_close_remaining_forward_motion(self):
        score = self.observer()
        self.clear_prefix(score, end=20)
        self.sample(score, 20, knee=0, goal=29, touching=True, gap=0)
        self.sample(score, 19.9, knee=0, goal=29, touching=True, gap=0)
        self.assertTrue(score.result()["legs"][0]["unfinished_swing"])
        for hip in range(21, 31):
            self.sample(score, hip, knee=0, goal=30, touching=True, gap=0)
        self.settle(score)
        swing = score.result()["legs"][0]["swings"][0]
        self.assertFalse(swing["passed"])
        self.assertGreater(swing["low_clearance_motion_fraction"], .33)

    def test_next_requested_swing_retains_failed_unreplanted_event(self):
        score = self.observer()
        self.clear_prefix(score, end=20)
        self.sample(score, 20, knee=-10, goal=30, touching=False)
        self.sample(score, 20, knee=40, goal=30, touching=False)
        for hip in range(21, 31):
            self.sample(score, hip, goal=30)
        self.settle(score)
        result = score.result()
        self.assertFalse(result["passed"])
        self.assertEqual(len(result["legs"][0]["swings"]), 2)
        interrupted = result["legs"][0]["swings"][0]
        self.assertEqual(interrupted["closure"], "interrupted by next requested swing")
        self.assertFalse(interrupted["passed"])
        self.assertIsNone(interrupted["exclusion"])

    def test_arena_passes_physical_hip_goal_including_bias(self):
        robot, _ = load_inputs()
        arena = Arena(robot, dict(id="goal-trim", friction=1.1, contact_ms=13, bias_deg=3))
        goals = []

        class RecordedFeet(FootClearance):
            def observe(self, *args, hip_goal_deg):
                goals.append(np.asarray(hip_goal_deg).copy())
                return super().observe(*args, hip_goal_deg=hip_goal_deg)

        with patch("physics.FootClearance", RecordedFeet):
            arena.run_commands(np.tile(STAND, (3, 1)), sample_ms=10)
        self.assertEqual(len(goals), 2)
        for goal in goals:
            np.testing.assert_array_equal(goal, arena.bias[::2])


if __name__ == "__main__":
    unittest.main()
