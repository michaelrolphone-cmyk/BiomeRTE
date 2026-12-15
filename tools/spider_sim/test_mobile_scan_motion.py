"""Physical contracts for unrestricted-heading mobile scan composition."""

import math
import copy
import unittest
from unittest.mock import patch

import numpy as np

from maneuvers import Body
from mobile_scan_motion import MobileScanMotion, candidate_mobile_bank, load_inputs, scene_for, pose_program


class MobileScanMotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.robot, cls.suite, cls.bank = load_inputs()
        cls.scene = scene_for(cls.suite, cls.suite["train"][0])

    def run_body(self, **kwargs):
        return MobileScanMotion(self.robot, self.scene, self.bank, **kwargs)

    def test_pose_search_is_not_truncated_by_old_fighting_pose_or_foot_drift(self):
        motion = self.run_body()
        result = motion.execute({"action": "scan_up"})
        self.assertTrue(result["hard_valid"])
        self.assertGreater(result["achieved_hold_elevation_deg"], 15)
        self.assertGreater(result["max_foot_displacement_mm"], 25)
        self.assertEqual(result["minimum_contact_count"], 4)
        self.assertLess(result["final_joint_error_deg"], 2)
        # A body-ground collision must still be rejected: a wide search is not
        # permission to replace physical reachability with a desired angle.
        failed = self.run_body().execute_pose(front_knee_deg=60, rear_knee_deg=60)
        self.assertFalse(failed["hard_valid"])
        self.assertLess(failed["duration_s"], failed["requested_duration_s"])

    def test_turn_scan_translate_sequence_keeps_body_and_carpet_state(self):
        reset = Body.reset
        with patch.object(Body, "reset", autospec=True,
                          side_effect=lambda body, record=False: reset(body, record)) as spy:
            motion = self.run_body()
            carpet = motion.body.carpet
            result = motion.execute_sequence([
                {"action": "turn_left", "cycles": 2},
                {"action": "scan_down"},
                {"action": "forward", "cycles": 2},
                {"action": "shift_left", "cycles": 2},
                {"action": "turn_right", "cycles": 2},
            ])
        self.assertEqual(spy.call_count, 1)
        self.assertIs(motion.body.carpet, carpet)
        self.assertTrue(result["hard_valid"])
        self.assertTrue(result["travel_all_observed_swings_clear"])
        self.assertGreaterEqual(result["travel_observed_swing_count"], 32)
        for first, second in zip(result["segments"], result["segments"][1:]):
            self.assertEqual(first["end_s"], second["start_s"])
            self.assertEqual(first["final_pose"], second["initial_pose"])
        self.assertGreater(np.linalg.norm(np.asarray(result["final_pose"]["body_position_m"])[:2]), .08)
        times = [f["time_s"] for f in result["sensor_frames"]]
        self.assertTrue(np.allclose(np.diff(times), .2))
        self.assertTrue(all(f["stable_interval_ms"] >= 200 - 1e-6
                            for f in result["sensor_frames"] if f["capture_ready"]))

    def test_initial_placement_rotates_actual_motion_and_sensor_extrinsics(self):
        reference = self.run_body().execute_action("forward")
        placed = self.run_body(initial_placement=(1.2, -.4, 137)).execute_action("forward")
        yaw = math.radians(137)
        rot = np.array([[math.cos(yaw), -math.sin(yaw), 0],
                        [math.sin(yaw), math.cos(yaw), 0], [0, 0, 1]])
        self.assertTrue(np.allclose(placed["delta_world_m"], rot @ reference["delta_world_m"], atol=2e-6))
        self.assertAlmostEqual(placed["delta_yaw_deg"], reference["delta_yaw_deg"], delta=.002)
        for frame in placed["sensor_frames"]:
            R = np.asarray(frame["R_world_body"])
            self.assertTrue(np.allclose(frame["optical_axis_world"], R[:, 0]))
            self.assertTrue(np.allclose(frame["sensor_position_m"],
                                       np.asarray(frame["body_position_m"]) + R @ [.046, 0, .032]))
            self.assertEqual(frame["pose_source"], "physics_truth_for_raycast_and_validation_only")

    def test_only_mechanical_and_firmware_bounds_limit_pose_input(self):
        # These exceed the previous hip26/fold22 scan candidate, but fit the
        # actual modeled joints and firmware GPIO envelope.
        pose_program(self.robot, front_knee_deg=-35, rear_knee_deg=60, hip_deg=35)
        with self.assertRaises(ValueError):
            pose_program(self.robot, front_knee_deg=80)
        with self.assertRaises(ValueError):
            pose_program(self.robot, hip_deg=70)
        with self.assertRaises(ValueError):
            self.run_body(body_from_optical=np.diag([1., 1., -1.]))

    def test_extended_support_knees_fix_observed_post_scan_loaded_translation(self):
        # This is the actual discovered persistent-state failure, not a fresh
        # standing-start imitation of the movement generator.
        case = next(c for c in self.suite["train"] if c["id"] == "known-v2-low-output")
        prefix = MobileScanMotion(self.robot, scene_for(self.suite, case), self.bank, substeps=20)
        for _ in range(3):
            for name in ("scan_up", "scan_down", "turn_left"):
                prefix.execute({"action": name})
        revised = copy.deepcopy(prefix)
        before = prefix.body.d.qpos.copy()
        original = prefix.execute_action("forward", cycles=4)
        candidate_bank = candidate_mobile_bank(self.robot, self.bank)
        self.assertTrue(np.array_equal(before, revised.body.d.qpos))
        candidate = revised.execute_program("forward", candidate_bank["forward"], repeat=True,
                                             cycles=4, end_hold_ms=500, measure_feet=True)
        self.assertFalse(original["all_observed_swings_clear"])
        self.assertTrue(candidate["all_observed_swings_clear"])
        self.assertTrue(candidate["hard_valid"])
        self.assertGreater(candidate["delta_body_m"][0], .12)
        for name in set(self.bank) - {"forward", "backward", "shift_left", "shift_right"}:
            self.assertEqual(candidate_bank[name], self.bank[name])


if __name__ == "__main__":
    unittest.main()
