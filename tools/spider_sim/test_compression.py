"""Compression bounds refer to the actual integer playback, never gait success."""

import copy
import unittest

import numpy as np

from experiment import load_inputs
from export_bank import pack
from maneuvers import JUMP, initial
from playback import (STAND, compress_program, duration_ms, forward_program,
                      maneuver_program, sample_program)


PARAMS = dict(stride_deg=44.0, lift_deg=52.968566, period_s=4.0,
              duty=.854601, rear_phase=.220631, sweep_deg=3.142629,
              front_ratio=1.012027, stance_deg=-3.939088,
              lift_share=.38, lower_share=.202776, weight_shift_deg=25.231021,
              side_bias=.16)


def linear_fixture():
    rows = []
    for i in range(21):
        pose = list(STAND)
        pose[1] += i
        pose[3] -= i
        rows.append(pose + [20])
    return {"frames": rows, "loop": 5, "frame_ms": 20}


class CompressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.robot, _ = load_inputs()

    def assert_targets(self, original, compressed, tolerance, *, repeat=True, start=STAND):
        args = dict(cycles=3 if repeat else None, repeat=repeat,
                    tick_ms=1, start_angles=start)
        before = sample_program(original, **args)
        after = sample_program(compressed, **args)
        self.assertEqual(before["times_ms"], after["times_ms"])
        self.assertEqual(before["states"], after["states"])
        self.assertEqual(before["cycle_counts"], after["cycle_counts"])
        error = np.max(np.abs(np.asarray(before["targets_deg"])
                              - np.asarray(after["targets_deg"])))
        self.assertLessEqual(error, tolerance)

    def test_lossless_linear_compression_preserves_intro_wrap_and_arbitrary_start(self):
        original = linear_fixture()
        untouched = copy.deepcopy(original)
        compressed = compress_program(original, max_error_deg=0)
        self.assertEqual(original, untouched)
        self.assertLess(len(compressed["frames"]), len(original["frames"]) // 2)
        self.assertEqual(compressed["frames"][0], original["frames"][0])
        self.assertEqual(compressed["frames"][compressed["loop"]],
                         original["frames"][original["loop"]])
        self.assertEqual(sum(r[8] for r in compressed["frames"][:compressed["loop"]]),
                         sum(r[8] for r in original["frames"][:original["loop"]]))
        self.assertEqual(duration_ms(compressed, 4), duration_ms(original, 4))
        for start in (STAND, [1] * 8, [180] * 8):
            with self.subTest(start=start):
                self.assert_targets(original, compressed, 0, start=start)

    def test_explicit_angle_bound_includes_all_integer_tick_phases(self):
        original = forward_program(self.robot, PARAMS, frame_ms=20)
        compressed = compress_program(original, max_error_deg=1)
        evidence = compressed["compression"]
        self.assertEqual(evidence["max_error_deg"], 1)
        self.assertLessEqual(evidence["observed_max_error_deg"], 1)
        self.assertEqual(evidence["verification_interval_ms"], 1)
        self.assertEqual(evidence["verified_cycles"], 2)
        self.assertTrue(evidence["requires_physical_qualification"])
        self.assertEqual(len(evidence["source_program_sha256"]), 64)
        self.assertLess(len(compressed["frames"]), 80)
        self.assert_targets(original, compressed, 1)
        with self.assertRaises(ValueError):
            compress_program(compressed, max_error_deg=1)

    def test_finite_action_preserves_final_hold_and_duration(self):
        original = maneuver_program(self.robot, "jump", initial(JUMP), frame_ms=20)
        compressed = compress_program(original, max_error_deg=1, repeat=False)
        self.assertEqual(compressed["loop"], 0)
        self.assertEqual(compressed["frames"][-1][:8], original["frames"][-1][:8])
        self.assertEqual(duration_ms(compressed), duration_ms(original))
        self.assert_targets(original, compressed, 1, repeat=False)

    def test_new_forward_builder_is_identical_to_existing_forward_path(self):
        for frame_ms in (20, 40):
            with self.subTest(frame_ms=frame_ms):
                self.assertEqual(maneuver_program(self.robot, "forward", PARAMS, frame_ms),
                                 forward_program(self.robot, PARAMS, frame_ms))

    def test_slow_seven_motion_candidate_fits_without_dropping_an_action(self):
        programs = {"forward": forward_program(self.robot, PARAMS)}
        maneuver = {**PARAMS, "period_s": 4.2, "front_ratio": 1.044275, "side_bias": .195434}
        for name in ("backward", "turn_left", "turn_right", "shift_left", "shift_right"):
            programs[name] = maneuver_program(self.robot, name, maneuver)
        programs["jump"] = maneuver_program(self.robot, "jump", initial(JUMP))
        self.assertGreater(sum(len(p["frames"]) for p in programs.values()), 512)
        compressed = {name: compress_program(p, max_error_deg=1, repeat=name != "jump")
                      for name, p in programs.items()}
        self.assertEqual(set(compressed), set(programs))
        count = sum(len(p["frames"]) for p in compressed.values())
        self.assertLessEqual(count, 360)  # Leaves at least152 frames for nine finite actions.
        self.assertEqual(len(pack(compressed)), 4 + 16 * 18 + 10 * count)
        for name in programs:
            self.assertEqual(duration_ms(programs[name]), duration_ms(compressed[name]))


if __name__ == "__main__":
    unittest.main()
