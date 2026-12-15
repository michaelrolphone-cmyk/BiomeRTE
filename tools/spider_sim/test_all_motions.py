"""Coverage regressions for the complete dynamically replaceable motion set."""
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from experiment import HERE, load_inputs
from gaits import BOUNDS, LOCOMOTION_BOUNDS, PLANT, locomotion_targets, targets
from maneuvers import Body, JUMP_CLEARANCE
from playback import maneuver_program, sample_program
from export_bank import ALL_ACTIONS, generate, skill_sources, qualify_programs
from skills import FAMILIES, configuration
import skills
import named_actions


class AllMotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.robot, cls.suite = load_inputs()

    def test_corrected_forward_waveform_is_shared_without_drift(self):
        params = {k: v[2] for k, v in BOUNDS.items()}
        expected = targets(self.robot, params, 410)
        actual = locomotion_targets(self.robot, "forward", params, 410)
        np.testing.assert_array_equal(expected, actual)

    def test_every_direction_has_raised_plateau_and_distinct_stroke(self):
        params = {k: v[2] for k, v in LOCOMOTION_BOUNDS.items()}
        waves = []
        for name in ("forward", "backward", "shift_left", "shift_right", "turn_left", "turn_right"):
            with self.subTest(name=name):
                program = maneuver_program(self.robot, name, params)
                replay = sample_program(program, cycles=2)
                self.assertEqual(replay["completed_cycles"], 2)
                self.assertEqual(replay["final_state"], "idle")
                rows = np.asarray(program["frames"])
                for leg in self.robot["legs"]:
                    knee = leg["channels"][1]
                    self.assertGreater(np.ptp(rows[:, knee]), 40)
                waves.append(rows[:, :8].tobytes())
        self.assertEqual(len(set(waves)), 6)

    def test_training_and_export_cover_same_sixteen_names(self):
        self.assertEqual(len(ALL_ACTIONS), 16)
        self.assertEqual(set(ALL_ACTIONS), set(FAMILIES))
        self.assertIn("backward", ALL_ACTIONS)
        self.assertIn("jump", ALL_ACTIONS)
        self.assertNotIn("zero", ALL_ACTIONS)
        spec = configuration(self.robot, self.suite, 101, 4)
        self.assertEqual(set(spec["actions"]), set(ALL_ACTIONS))

    def test_training_uses_exact_compression_at_both_physics_steps(self):
        # This trained dense-program winner lost a known low-output swing
        # after compression. Its compressed artifact must participate in
        # future search fitness, not first appear at final export.
        suite = json.loads((HERE / "profiles/carpet_v3.json").read_text())
        case = next(row for row in suite["train"] if row["id"] == "known-v2-low-output")
        suite = {**suite, "train": [case], "holdout": [suite["holdout"][0]]}
        params = dict(duty=.870321, front_ratio=1.12131, lift_deg=51.523928,
                      lift_share=.352374, lower_share=.212214, period_s=4.220222,
                      rear_phase=.212502, side_bias=.139423, stance_deg=-4,
                      stride_deg=45.563705, sweep_deg=3.039275, weight_shift_deg=26.205415)
        spec = configuration(self.robot, suite, 101, 4, ["shift_right"])
        skills.initialize(spec)
        result = skills.assess(("shift_right", params))
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["passes"], 0)
        self.assertEqual({row["integration_ms"] for row in result["failed_cases"]}, {1., 2.})
        self.assertTrue(all(row["case"] == case["id"] for row in result["failed_cases"]))
        with self.assertRaisesRegex(ValueError, "both integration steps"):
            configuration(self.robot, suite, 101, 4, ["shift_right"], playback={
                "frame_ms": 20, "max_error_deg": 1., "physics_substeps": [10]})

    def test_incomplete_training_cannot_masquerade_as_complete_bank(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            forward, skills = root / "forward", root / "skills"
            forward.mkdir(); skills.mkdir()
            spec = {"robot": self.robot, "suite": self.suite}
            (forward / "config.json").write_text(json.dumps(spec))
            (forward / "state.json").write_text(json.dumps({"best": {"params": {
                k: v[2] for k, v in BOUNDS.items()}}}))
            (skills / "skills-config.json").write_text(json.dumps(spec))
            (skills / "skills-state.json").write_text(json.dumps({"best": {}}))
            with self.assertRaisesRegex(ValueError, "missing requested action: backward"):
                generate(forward, skills)
            subset = generate(forward, skills, actions=["forward"])
            self.assertEqual(set(subset), {"forward"})

    def test_independent_action_runs_keep_sources_and_reject_ambiguity(self):
        with tempfile.TemporaryDirectory() as tmp:
            roots = []
            for i, name in enumerate(("backward", "hello")):
                root = Path(tmp) / str(i)
                root.mkdir()
                spec = {"robot": self.robot, "suite": self.suite,
                        "source": {"controller.py": "source-" + str(i)}}
                (root / "skills-config.json").write_text(json.dumps(spec))
                (root / "skills-state.json").write_text(json.dumps({
                    "generation": i + 1, "best": {name: {"params": {"example": i}}}}))
                roots.append(root)
            winners, provenance = skill_sources(roots, self.robot)
            self.assertEqual(set(winners), {"backward", "hello"})

            self.assertEqual(provenance["backward"]["spec"]["source"]["controller.py"], "source-0")
            self.assertEqual(provenance["hello"]["generation"], 2)
            with self.assertRaisesRegex(ValueError, "ambiguous action"):
                skill_sources([roots[0], roots[0]], self.robot)
            root = Path(tmp) / "updated"
            root.mkdir()
            (root / "skills-config.json").write_text((roots[0] / "skills-config.json").read_text())
            (root / "skills-state.json").write_text(json.dumps({"generation": 4,
                "best": {"backward": {"params": {"example": 42}}}}))
            winners, provenance = skill_sources([*roots, root], self.robot, {"backward": root})
            self.assertEqual(winners["backward"]["params"]["example"], 42)
            self.assertEqual(provenance["backward"]["generation"], 4)
            self.assertEqual(set(winners), {"backward", "hello"})

    def test_selected_forward_does_not_construct_an_incompatible_legacy_fallback(self):
        params = {key: value[2] for key, value in LOCOMOTION_BOUNDS.items()}
        self.assertGreater(params["stride_deg"], BOUNDS["stride_deg"][1])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec = {"robot": self.robot, "suite": self.suite}
            (root / "config.json").write_text(json.dumps(spec))
            (root / "state.json").write_text(json.dumps({"best": {"params": params}}))
            (root / "skills-config.json").write_text(json.dumps(spec))
            (root / "skills-state.json").write_text(json.dumps({"generation": 0,
                "best": {"forward": {"params": params}}}))
            programs = generate(root, root, actions=["forward"])
            self.assertEqual(programs, {"forward": maneuver_program(self.robot, "forward", params)})

    def test_nonforward_subset_does_not_require_an_unused_forward_state(self):
        params = named_actions.initial("hello")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec = {"robot": self.robot, "suite": self.suite}
            (root / "config.json").write_text(json.dumps(spec))
            (root / "skills-config.json").write_text(json.dumps(spec))
            (root / "skills-state.json").write_text(json.dumps({"generation": 0,
                "best": {"hello": {"params": params}}}))
            programs = generate(root, root, actions=["hello"])
            self.assertEqual(programs, {"hello": named_actions.program(self.robot, "hello", params)})

    def test_per_action_compression_is_explicit_and_does_not_change_other_actions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            params = {key: value[2] for key, value in BOUNDS.items()}
            (root / "config.json").write_text(json.dumps({"robot": self.robot, "suite": self.suite}))
            (root / "state.json").write_text(json.dumps({"best": {"params": params}}))
            (root / "skills-config.json").write_text(json.dumps({"robot": self.robot, "suite": self.suite}))
            (root / "skills-state.json").write_text(json.dumps({"generation": 0, "best": {
                "forward": {"params": params}, "backward": {"params": params}}}))
            baseline = generate(root, root, actions=["forward", "backward"], max_error_deg=1.)
            changed = generate(root, root, actions=["forward", "backward"], max_error_deg=1.,
                               action_errors={"forward": 2.})
            self.assertEqual(changed["backward"], baseline["backward"])
            self.assertEqual(changed["forward"]["compression"]["max_error_deg"], 2.)
            self.assertLess(len(changed["forward"]["frames"]), len(baseline["forward"]["frames"]))
            self.assertTrue(changed["forward"]["compression"]["requires_physical_qualification"])
            for overrides in ({"hello": 2.}, {"forward": float("nan")}, {"forward": -1.}):
                with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                    generate(root, root, actions=["forward", "backward"], action_errors=overrides)

    def test_jump_push_off_dwell_reaches_low_output_servo_before_tuck(self):
        params = {k: v[2] for k, v in JUMP_CLEARANCE.items()}
        scene = {"id": "low-output-timing", **self.suite["terrains"]["rug"], "power": .5}
        controls = []
        for hold in (0., params["extension_hold"]):
            p = {**params, "extension_hold": hold}
            playback = sample_program(maneuver_program(self.robot, "jump", p), repeat=False)
            body = Body(self.robot, scene).reset()
            low = 90.
            end = .5 + p["thrust"] + hold + .02
            for time, row in zip(playback["times_ms"], playback["targets_deg"]):
                if time / 1000 > end:
                    break
                q = (np.asarray(row) - PLANT)[body.channels] * body.sign
                body.tick(q, dt=.01, measure_feet=False)
                low = min(low, float(np.max(np.rad2deg(body.d.ctrl)[1::2])))
            controls.append(low)
        self.assertGreater(controls[0], -15.)
        self.assertLess(controls[1], -20.)
        # This asserts the actuator command reaches push-off. Flight remains a
        # separate physical criterion; it is not inferred from this target.

    def test_parallel_qualification_retains_identical_failed_jump_evidence(self):
        suite = {**self.suite, "holdout": [self.suite["holdout"][0]],
                 "train": [self.suite["train"][0]]}
        params = {k: v[2] for k, v in JUMP_CLEARANCE.items()}
        programs = {"jump": maneuver_program(self.robot, "jump", params)}
        serial = qualify_programs(self.robot, suite, programs)
        parallel = qualify_programs(self.robot, suite, programs, workers=2)
        self.assertEqual(serial, parallel)
        self.assertEqual(len(parallel["actions"]["jump"]["fine_cases"]), 1)
        result = parallel["actions"]["jump"]
        for key in ("training_cases", "training_fine_cases"):
            self.assertEqual(len(result[key]), 1)
            self.assertEqual(result[key][0]["case"], suite["train"][0]["id"])
            self.assertEqual(result[key][0]["group"], "training")


if __name__ == "__main__":
    unittest.main()
