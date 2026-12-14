"""Finite-action contracts: actual gestures, contact release, and calibration scope."""
from pathlib import Path
import re
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from experiment import load_inputs
from maneuvers import Body
import named_actions as named


class NamedActionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.robot, _ = load_inputs()

    def fixture(self):
        body = SimpleNamespace(d=SimpleNamespace(qpos=np.array([0., 0., .06])),
                               model=SimpleNamespace(opt=SimpleNamespace(timestep=.002)),
                               failed=False, result=lambda: {"case": "observer_fixture"})
        observer = named.Observation(body)
        stand = np.zeros((4, 2))
        stand[:, 1] = -10
        observer.sample(stand, [0] * 4, [True] * 4, .06, 0., 0., .01)
        return body, observer, stand

    def wave_samples(self, *, dragging=False, interrupted=False, late_drag=False):
        body, observer, stand = self.fixture()
        q = stand.copy()
        q[2, 1] = 54
        contacts = [True, True, dragging, True]
        gaps = [0, 0, 0 if dragging else 20, 0]
        for _ in range(30):
            observer.sample(q, gaps, contacts, .06, 0., 0., .01)
        current = 0.
        for target in (-20., 20., -20., 20.):
            for hip in np.linspace(current, target, 31)[1:]:
                q[2, 0] = hip
                observer.sample(q, gaps, contacts, .06, 0., 0., .01)
            current = target
            if interrupted:
                observer.sample(q, [0] * 4, [True] * 4, .06, 0., 0., .002)
        if late_drag:
            q[2, 1] = 20
            for hip in (-40, 40, -40, 40, 0):
                q[2, 0] = hip
                observer.sample(q, [0] * 4, [True] * 4, .06, 0., 0., .01,
                                commanded_knees=[-10] * 4)
        observer.sample(stand, [0] * 4, [True] * 4, .06, 0., 0., .01)
        return named.evaluate(body, "hello", observer, stand.reshape(8))

    def test_all_nine_builders_have_real_bounded_sparse_finite_programs(self):
        from export_bank import pack
        programs = {}
        for name in named.NAMES:
            limits = named.bounds(name)
            self.assertTrue(limits)
            self.assertTrue(all(lo < hi and lo <= default <= hi for lo, hi, default in limits.values()))
            programs[name] = named.program(self.robot, name)
            self.assertEqual(programs[name]["loop"], 0)
            self.assertLessEqual(sum(row[8] for row in programs[name]["frames"]), 30000)
            if name != "stand":
                self.assertGreater(len({tuple(row[:8]) for row in programs[name]["frames"]}), 1)
        self.assertLessEqual(sum(len(p["frames"]) for p in programs.values()), 182)
        self.assertTrue(pack(programs).startswith(b"MB01"))

    def test_zero_is_exact_supported_calibration_reference_not_learned_motion(self):
        root = Path(__file__).resolve().parents[2]
        source = (root / "firmware/spider/src/factory_keyframes.h").read_text()
        body = re.search(r"constexpr Keyframe zero\[\] = \{(.*?)\n\};", source, re.S).group(1)
        rows = [[int(v.strip()) for v in angles.split(",")] + [int(duration)]
                for angles, duration in re.findall(r"\{\{([^}]+)\},\s*(\d+)\}", body)]
        reference = named.reference_program("zero")
        self.assertEqual(reference["frames"], rows)
        self.assertEqual(reference["qualification_scope"], "supported_assembly_calibration")
        self.assertNotIn("zero", named.NAMES)
        with self.assertRaisesRegex(ValueError, "calibration"):
            named.program(self.robot, "zero")

    def test_factory_routine_references_are_preserved_without_learning_claim(self):
        expected = {"hello": (12, 3500), "fighting": (12, 6000),
                    "pushup": (13, 12700), "dance1": (10, 4000),
                    "dance2": (10, 2720), "dance3": (10, 4000)}
        for name, (count, duration) in expected.items():
            p = named.reference_program(name)
            self.assertEqual((len(p["frames"]), sum(r[8] for r in p["frames"])), (count, duration))
            self.assertEqual(p["provenance"], "factory_reference_not_learned")

    def test_standing_still_does_not_substitute_for_a_gesture(self):
        body, observer, stand = self.fixture()
        for _ in range(100):
            observer.sample(stand, [0] * 4, [True] * 4, .06, 0., 0., .01)
        for name in named.NAMES:
            with self.subTest(name=name):
                self.assertEqual(named.evaluate(body, name, observer, stand.reshape(8))["passed"], name == "stand")

    def test_achieved_wave_requires_contact_free_motion(self):
        # These are detector fixtures, not claims that a physical gesture passed.
        clear = self.wave_samples()
        dragging = self.wave_samples(dragging=True)
        self.assertTrue(clear["passed"])
        self.assertFalse(dragging["passed"])
        self.assertFalse(dragging["named_checks"]["released_waving_feet"])
        self.assertGreater(dragging["named_evidence"]["joint_range_deg"][2][0], 30)

    def test_brief_contact_breaks_the_wave_evidence_sequence(self):
        evidence = self.wave_samples(interrupted=True)
        self.assertFalse(evidence["passed"])
        self.assertFalse(evidence["named_checks"]["achieved_repeated_wave"])

    def test_dragging_during_lowering_is_retained_after_a_successful_wave(self):
        evidence = self.wave_samples(late_drag=True)
        self.assertTrue(evidence["named_checks"]["achieved_repeated_wave"])
        self.assertFalse(evidence["passed"])
        self.assertFalse(evidence["named_checks"]["wave_motion_clear_of_pile"])

    def test_exact_named_pose_observes_every_substep_and_holds_its_final_target(self):
        scene = dict(id="named-pose-control", friction=1.1, contact_ms=13,
                     pile_mm=6, fiber_force_n=.8, fiber_stiffness_n_m=150, power=.85)
        for substeps in (10, 20):
            observations = []

            class Counting(named.Observation):
                def observe(self, body):
                    observations.append(body.model.opt.timestep)
                    super().observe(body)

            body = Body(self.robot, scene, substeps)
            with patch("named_actions.Observation", Counting):
                result = named.trial(body, "lie")
            self.assertTrue(result["passed"])
            self.assertEqual(len(observations), round(body.time / body.model.opt.timestep))
            self.assertGreater(float(np.min(np.rad2deg(body.d.qpos[7:])[1::2])), 20)
            self.assertEqual(result["named_evidence"]["measurement_interval_ms"], 20 / substeps)


if __name__ == "__main__":
    unittest.main()
