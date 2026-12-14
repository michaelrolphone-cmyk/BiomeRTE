"""Physical requirements must dominate optimizer preferences and case averages."""

import unittest

from experiment import load_inputs, robust
from physics import Arena, forward_objective
from playback import forward_program, sample_program


class ForwardObjectiveTests(unittest.TestCase):
    @staticmethod
    def objective(**overrides):
        args = dict(raw_score=0.0, speed=10.0, yaw=0.0, cross_ratio=0.0,
                    foot_result={"passed": True, "quality": 1.0}, failed=False)
        args.update(overrides)
        return forward_objective(**args)

    def test_required_progress_outranks_smooth_slow_or_fast_dragging_motion(self):
        # Give invalid motion every preference advantage. A barely feasible
        # walk still must win, even with an extremely unfavorable raw score.
        valid = self.objective(raw_score=-1e6, speed=8.0, yaw=14.9, cross_ratio=.349)
        slow_clear = self.objective(raw_score=1e6, speed=7.999)
        fast_drag = self.objective(raw_score=1e6, speed=1000.0,
                                   foot_result={"passed": False, "quality": 1.0})
        fallen = self.objective(raw_score=1e6, speed=1000.0, failed=True)
        self.assertTrue(valid["passed"])
        for invalid in (slow_clear, fast_drag, fallen):
            self.assertFalse(invalid["passed"])
            self.assertGreater(valid["score"], invalid["score"])
        self.assertGreater(slow_clear["score"], fast_drag["score"])
        self.assertGreater(fast_drag["score"], fallen["score"])

    def test_speed_and_alignment_boundaries_are_actual_requirements(self):
        self.assertTrue(self.objective(speed=8.0)["passed"])
        self.assertTrue(self.objective(yaw=14.999, cross_ratio=.34999)["passed"])
        for change in ({"speed": 7.999}, {"speed": -20.0}, {"yaw": 15.0},
                       {"yaw": -15.0}, {"cross_ratio": .35}):
            with self.subTest(change=change):
                invalid = self.objective(raw_score=1e6, **change)
                self.assertFalse(invalid["passed"])
                self.assertGreater(self.objective(raw_score=-1e6)["score"], invalid["score"])
        self.assertFalse(self.objective(speed=24.999, minimum_speed=25.0)["passed"])
        self.assertTrue(self.objective(speed=25.0, minimum_speed=25.0)["passed"])

    def test_every_case_must_qualify_before_fast_cases_can_improve_ranking(self):
        low_valid = self.objective(raw_score=-1e6)
        fast_valid = self.objective(raw_score=1e6, speed=1000.0)
        slow_clear = self.objective(raw_score=1e6, speed=7.99)
        fast_drag = self.objective(raw_score=1e6, speed=1000.0,
                                   foot_result={"passed": False, "quality": 1.0})
        for gate in ("locomotion_pass", "passed"):
            def row(result):
                return {"score": result["score"], gate: result["passed"]}

            all_valid = [row(low_valid) for _ in range(5)]
            for invalid in (slow_clear, fast_drag):
                with self.subTest(gate=gate, invalid=invalid):
                    # Without an all-cases feasibility tier, four fast cases
                    # can average away the failed fifth case.
                    mixed = [row(fast_valid) for _ in range(4)] + [row(invalid)]
                    self.assertGreater(robust(all_valid), robust(mixed))
            missing_evidence = [row(low_valid) for _ in range(4)] + [{"score": low_valid["score"]}]
            self.assertGreater(robust(all_valid), robust(missing_evidence))

    def test_real_clear_walking_changes_feasibility_when_required_speed_changes(self):
        robot, _ = load_inputs()
        # Frozen first clearance-search winner (v2 profile), using the actual
        # quantized firmware waveform. The two trials differ only in the
        # declared minimum speed; physical motion and foot evidence must match.
        params = dict(duty=.8243, front_ratio=.979351, lift_deg=55.751255,
                      lift_share=.359391, lower_share=.212775, period_s=2.4,
                      rear_phase=.218914, stance_deg=-3.454361, stride_deg=44.,
                      sweep_deg=6., weight_shift_deg=10.841747)
        scene = dict(id="objective-training-fixture", friction=1.4, contact_ms=20,
                     pile_mm=10, fiber_force_n=1.2, fiber_stiffness_n_m=180,
                     payload_g=40, power=.72, link_scale=.96)
        program = forward_program(robot, params, frame_ms=20)
        targets = sample_program(program, cycles=4, include_return=False,
                                 tick_ms=10)["targets_deg"]
        rows = {}
        for minimum in (8.0, 25.0):
            arena = Arena(robot, {**scene, "minimum_progress_mm_s": minimum})
            rows[minimum] = arena.run_commands(targets, sample_ms=10)
            self.assertFalse(rows[minimum]["failed"])
            self.assertTrue(rows[minimum]["foot_clearance"]["passed"])
        valid, too_slow = rows[8.0], rows[25.0]
        self.assertGreaterEqual(valid["mm_s"], 8.0)
        self.assertLess(valid["mm_s"], 25.0)
        self.assertLess(abs(valid["yaw_deg"]), 15.0)
        self.assertLess(valid["cross_mm"], .35 * valid["mm"])
        for key in ("mm", "mm_s", "side_mm", "cross_mm", "yaw_deg", "tilt_deg",
                    "foot_clearance"):
            self.assertEqual(valid[key], too_slow[key])
        self.assertTrue(valid["locomotion_pass"])
        self.assertFalse(too_slow["locomotion_pass"])
        self.assertGreater(valid["score"], too_slow["score"])


if __name__ == "__main__":
    unittest.main()
