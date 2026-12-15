"""Negative controls for the failure that displacement-only scoring missed."""

import unittest
import numpy as np

from clearance import FootClearance, ground_height_mm
from gaits import BOUNDS, PLANT, targets, swing_curve
from experiment import load_inputs


class ClearanceTests(unittest.TestCase):
    def sequence(self, bad_leg=None, spike=False, dragging=False):
        score = FootClearance(["FR", "RR", "FL", "RL"], {"pile_mm": 8})
        for _ in range(2):
            score.observe([0]*4, [0]*4, [0]*4, [True]*4, .02, hip_goal_deg=[0]*4)
            for i in range(20):
                clear = not spike or i == 10
                heights = [16 if clear else 0 for _ in range(4)]
                contact = [not clear]*4
                if bad_leg is not None:
                    heights[bad_leg] = 0
                    contact[bad_leg] = True
                if dragging:
                    heights = [0]*4
                    contact = [True]*4
                score.observe([45]*4, [i]*4, heights, contact, .02, hip_goal_deg=[i]*4)
            for _ in range(6):
                score.observe([0]*4, [20]*4, [0]*4, [True]*4, .02, hip_goal_deg=[20]*4)
        return score.result()

    def test_sustained_clearance_on_every_leg(self):
        self.assertTrue(self.sequence()["passed"])
        for leg in range(4):
            result = self.sequence(bad_leg=leg)
            self.assertFalse(result["passed"])
            self.assertFalse(result["legs"][leg]["passed"])

    def test_vibration_and_clearance_spike_rejected(self):
        self.assertFalse(self.sequence(dragging=True)["passed"])
        self.assertFalse(self.sequence(spike=True)["passed"])
        score = FootClearance(["FR", "RR", "FL", "RL"], {})
        for _ in range(100):
            score.observe([0]*4, [30]*4, [0]*4, [True]*4, .02, hip_goal_deg=[30]*4)
        self.assertFalse(score.result()["passed"])

    def test_one_good_step_cannot_qualify_incomplete_cycle(self):
        result = self.sequence()
        self.assertEqual([r["completed_swings"] for r in result["legs"]], [2]*4)
        score = FootClearance(["FR"], {})
        for i in range(20):
            score.observe([45], [i], [20], [False], .02, hip_goal_deg=[i])
        self.assertFalse(score.result()["passed"])

    def test_lift_precedes_advance_and_stays_high(self):
        phase = np.linspace(0, 1, 1001)
        stroke, lift, rock = swing_curve(phase, .30, .24)
        advancing = np.diff(stroke) > 1e-8
        self.assertTrue(np.all(lift[:-1][advancing] > .999))
        self.assertEqual(stroke[0], -.5)
        self.assertEqual(stroke[-1], .5)
        self.assertEqual(lift[0], 0)
        self.assertEqual(lift[-1], 0)
        self.assertTrue(np.all(np.diff(stroke[phase > .76]) == 0))

    def test_seam_height_is_measured_not_flat_floor(self):
        np.testing.assert_allclose(ground_height_mm([[.095, 0], [.090, 0], [.095, 1.01]],
                                                  {"ridge_mm": 5}), [5, 0, 0], atol=1e-6)

    def test_new_and_rejected_old_families_remain_distinct(self):
        robot, _ = load_inputs()
        current = {k: b[2] for k, b in BOUNDS.items()}
        old = dict(stride_deg=48, lift_deg=21.097267, period_s=.56, duty=.592702,
                   rear_phase=-.118556, sweep_deg=.573381, front_ratio=1.109426, stance_deg=-6)
        old_q = targets(robot, old, 500)
        new_q = targets(robot, current, 500)
        self.assertGreater(np.max(new_q[:, 0] - PLANT[0]), 2 * np.max(old_q[:, 0] - PLANT[0]))


if __name__ == "__main__":
    unittest.main()
