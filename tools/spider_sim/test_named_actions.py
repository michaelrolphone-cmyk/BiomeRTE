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
        for _ in range(15):
            observer.sample(stand, [0] * 4, [True] * 4, .06, 0., 0., .01)
        return named.evaluate(body, "hello", observer, stand.reshape(8))

    def reposition_samples(self, *, dragging=False, replant_before_drag=False):
        body, observer, q = self.fixture()
        remained_open = []
        for leg, sign in enumerate((-1, 1, 1, -1)):
            intent = np.zeros(4, dtype=bool)
            intent[leg] = True
            endpoints = np.full(4, np.nan)
            endpoints[leg] = sign * 28
            goal = q[:, 0].copy()
            goal[leg] = sign * 28
            q[leg, 1] = 54
            for hip in np.linspace(0, 12 if dragging else 28, 31):
                q[leg, 0] = sign * hip
                gaps, contacts = [0] * 4, [True] * 4
                gaps[leg], contacts[leg] = 20, False
                observer.sample(q, gaps, contacts, .06, 0., 0., .01,
                                q[:, 1], goal, intent, endpoints)
            no_intent = np.zeros(4, dtype=bool)
            if dragging:
                q[leg, 1] = -10 if replant_before_drag else 20
                for _ in range(15):
                    observer.sample(q, [0] * 4, [True] * 4, .06, 0., 0., .01,
                                    [-10] * 4, goal, no_intent, np.full(4, np.nan))
                remained_open.append(bool(observer.lift_active[leg]))
                for hip in np.linspace(12, 28, 17)[1:]:
                    q[leg, 0] = sign * hip
                    observer.sample(q, [0] * 4, [True] * 4, .06, 0., 0., .01,
                                    [-10] * 4, goal, no_intent, np.full(4, np.nan))
            q[leg, 1] = -10
            for _ in range(15):
                observer.sample(q, [0] * 4, [True] * 4, .06, 0., 0., .01,
                                [-10] * 4, goal, no_intent, np.full(4, np.nan))
        q[:, 1] = -28
        observer.sample(q, [0] * 4, [True] * 4, .06, 0., 0., .01,
                        q[:, 1], q[:, 0], [False] * 4, [float("nan")] * 4)
        return body, observer, q, remained_open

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
        # The final combined walking/gesture bank enforces the512-frame limit.
        # A per-category allocation must not replace that actual packed limit.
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

    def test_sleep_replanted_knees_hold_terminal_geometry_during_later_lifts(self):
        from gaits import PLANT
        params = dict(named.initial("sleep"), extension_deg=24., splay_deg=20.)
        rows = named.program(self.robot, "sleep", params)["frames"]
        self.assertEqual(len(rows), 22)
        for leg, description in enumerate(self.robot["legs"]):
            knee = description["channels"][1]
            terminal = int(PLANT[knee] - description["lift_sign"] * params["extension_deg"])
            replant = 1 + 5*leg + 3
            self.assertEqual(rows[replant][knee], terminal)
            self.assertTrue(all(row[knee] == terminal for row in rows[replant:]))
            for later in range(leg+1, 4):
                lifting = 1 + 5*later + 1
                other = self.robot["legs"][later]
                self.assertEqual(rows[lifting][knee], terminal)
                self.assertGreater((rows[lifting][other["channels"][1]] -
                                    PLANT[other["channels"][1]]) * other["lift_sign"], 0)
        for action in ("dance2", "dance3"):
            rows = named.program(self.robot, action)["frames"]
            for leg, description in enumerate(self.robot["legs"]):
                knee = description["channels"][1]
                self.assertEqual(rows[1+5*leg+3][knee], int(PLANT[knee]-10*description["lift_sign"]))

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

    def test_reposition_drag_is_not_hidden_by_an_earlier_clear_segment(self):
        body, observation, q, _ = self.reposition_samples()
        self.assertTrue(named.evaluate(body, "sleep", observation, q.reshape(8))["passed"])
        for replant_first in (False, True):
            body, observation, q, remained_open = self.reposition_samples(
                dragging=True, replant_before_drag=replant_first)
            self.assertTrue(all(remained_open))
            for action in ("sleep", "dance2", "dance3"):
                result = named.evaluate(body, action, observation, q.reshape(8))
                self.assertFalse(result["passed"])
                self.assertFalse(result["named_checks"]["reposition_motion_clear_of_pile"])
                np.testing.assert_allclose(result["named_evidence"]["lift_low_clearance_motion_fraction"],
                                           [16 / 28] * 4)

    def test_intent_comes_from_exact_commands_and_excludes_constant_hip_body_rock(self):
        from gaits import PLANT
        from playback import sample_program
        candidate = named.program(self.robot, "dance3")
        sampled = sample_program(candidate, repeat=False, tick_ms=10)
        body = Body(self.robot, dict(id="intent", friction=1.1, contact_ms=13))
        joints = (np.asarray(sampled["targets_deg"]) - PLANT)[:, body.channels] * body.sign
        intent, endpoints = named.release_plan(joints)
        rocking_begins = sum(row[8] for row in candidate["frames"][:21])
        self.assertTrue(np.all(intent.any(axis=0)))
        self.assertFalse(np.any(intent[np.asarray(sampled["times_ms"]) >= rocking_begins]))
        for leg, expected in enumerate((-22, -22, 22, 22)):
            np.testing.assert_array_equal(np.unique(endpoints[intent[:, leg], leg]), [expected])

    def test_planted_body_rock_is_not_misclassified_as_another_reposition(self):
        scene = dict(id="named-rock-control", friction=1.1, contact_ms=13,
                     pile_mm=6, fiber_force_n=.8, fiber_stiffness_n_m=150, power=.85)
        result = named.trial(Body(self.robot, scene), "dance3")
        self.assertTrue(result["passed"])
        evidence = result["named_evidence"]
        self.assertEqual(evidence["completed_repositions"], [1] * 4)
        self.assertTrue(all(x <= .25 for x in evidence["lift_low_clearance_motion_fraction"]))
        self.assertFalse(any(evidence["unfinished_lifts"]))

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

    def test_persistent_stand_preserves_state_anchors_and_previous_first_target(self):
        from gaits import PLANT
        scene = dict(id="persistent-stand-control", friction=1.1, contact_ms=13,
                     pile_mm=6, fiber_force_n=.8, fiber_stiffness_n_m=150, power=.85)
        body = Body(self.robot, scene)
        prior = named.reference_program("lie")
        named.trial(body, "lie", program_override=prior)
        arrays = {key: getattr(body.d, key).copy() for key in ("qpos", "qvel", "ctrl")}
        old_time, old_height = body.d.time, body.d.qpos[2]
        carpet = body.carpet
        anchors = [None if x is None else x.copy() for x in carpet.anchors]
        named.reset_measurements(body)
        for key, expected in arrays.items():
            np.testing.assert_array_equal(getattr(body.d, key), expected)
        self.assertEqual(body.d.time, old_time)
        self.assertIs(body.carpet, carpet)
        for actual, expected in zip(carpet.anchors, anchors):
            if expected is None:
                self.assertIsNone(actual)
            else:
                np.testing.assert_array_equal(actual, expected)
        observed = []
        original_tick = body.tick

        def first_tick(q, *args, **kwargs):
            if not observed:
                for key, expected in arrays.items():
                    np.testing.assert_array_equal(getattr(body.d, key), expected)
                expected = (np.array(prior["frames"][-1][:8]) - PLANT)[body.channels] * body.sign
                np.testing.assert_array_equal(q, expected)
                observed.append(True)
            return original_tick(q, *args, **kwargs)

        with patch.object(body, "reset", side_effect=AssertionError("Hidden physical reset")):
            with patch.object(body, "tick", first_tick):
                result = named.trial(body, "stand", reset=False, start_angles=prior["frames"][-1][:8])
        self.assertTrue(observed)
        self.assertTrue(result["passed"])
        self.assertEqual(result["starting_state"], "preserved_physical_state")
        self.assertGreater(body.d.qpos[2] - old_height, .01)
        body.failed = True
        named.reset_measurements(body)
        self.assertTrue(body.failed)

    def test_stand_training_includes_actual_lie_and_sleep_transitions(self):
        scene = dict(id="stand-training-control", friction=1.1, contact_ms=13,
                     pile_mm=6, fiber_force_n=.8, fiber_stiffness_n_m=150, power=.85)
        result = named.assess_stand(Body(self.robot, scene))
        self.assertTrue(result["passed"])
        self.assertEqual([r["from_action"] for r in result["transitions"]], ["lie", "sleep"])
        for row in result["transitions"]:
            self.assertTrue(row["preparation"]["stable_terminal_pose"])
            self.assertEqual(row["starting_state"], "preserved_physical_state")
            self.assertEqual(row["starting_target_deg"], named.reference_program(row["from_action"])["frames"][-1][:8])
        # Preparing the old sleep endpoint does not certify its old dragging
        # transition as a new qualified sleep action.
        sleep = result["transitions"][1]
        self.assertFalse(sleep["preparation"]["source_action_passed"])
        self.assertTrue(sleep["passed"])

    def test_stand_replant_requires_clearance_then_settled_contact_before_next_lift(self):
        for dragging, premature in ((False, False), (True, False), (False, True)):
            body, observer, stand = self.fixture()
            observer.replant_expected = np.array([True, False, True, False])
            for leg in (0, 2):
                q = stand.copy()
                q[leg, 1] = 54
                intent = np.zeros(4, dtype=bool)
                intent[leg] = True
                endpoints = np.full(4, np.nan)
                endpoints[leg] = 0
                contacts, gaps = [True] * 4, [0] * 4
                contacts[leg], gaps[leg] = dragging, 0 if dragging else 20
                for _ in range(30):
                    observer.sample(q, gaps, contacts, .06, 0., 0., .01,
                                    q[:, 1], q[:, 0], intent, endpoints)
                for _ in range(4 if premature and leg == 0 else 15):
                    observer.sample(stand, [0] * 4, [True] * 4, .06, 0., 0., .01,
                                    stand[:, 1], stand[:, 0], [False] * 4, [float("nan")] * 4)
            result = named.evaluate(body, "stand", observer, stand.reshape(8))
            self.assertEqual(result["passed"], not dragging and not premature)
            self.assertEqual(result["named_checks"]["released_replanting_feet"], not dragging)
            self.assertEqual(result["named_checks"]["replanted_before_next_release"], not premature)

    def test_front_replant_recovers_low_output_after_achieved_dance3(self):
        from gaits import STAND
        from playback import compress_program
        params = dict(hip_deg=22.792718, knee_span=20.443024, lift_deg=52.811878,
                      tempo_ms=400., weight_shift_deg=22.280862)
        source = compress_program(named.program(self.robot, "dance3", params), 1, repeat=False)
        reference = {"frames": [np.rint(STAND).astype(int).tolist() + [500]], "loop": 0}
        recovery = compress_program(named.program(self.robot, "stand"), 1, repeat=False)
        _, suite = load_inputs(suite_path=Path(named.__file__).parent / "profiles/carpet_v3.json")
        case = next(c for c in suite["train"] if c["id"] == "known-v2-low-output")
        scene = {"qualification": suite["qualification"], **suite["terrains"][case["terrain"]], **case}
        for substeps in (10, 20):
            for candidate, expected in ((reference, False), (recovery, True)):
                body = Body(self.robot, scene, substeps)
                prepared = named.trial(body, "dance3", program_override=source)
                self.assertTrue(prepared["passed"])
                result = named.trial(body, "stand", program_override=candidate,
                                     reset=False, start_angles=source["frames"][-1][:8])
                self.assertEqual(result["passed"], expected, result["named_checks"])
                if expected:
                    evidence = result["named_evidence"]
                    self.assertEqual(evidence["cleared_replants"], [1, 0, 1, 0])
                    self.assertFalse(evidence["premature_replant_transfer"])
                    self.assertLess(evidence["final_joint_error_deg"], 4)


if __name__ == "__main__":
    unittest.main()
