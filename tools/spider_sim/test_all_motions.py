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
        suite = {**self.suite, "holdout": [self.suite["holdout"][0]]}
        params = {k: v[2] for k, v in JUMP_CLEARANCE.items()}
        programs = {"jump": maneuver_program(self.robot, "jump", params)}
        serial = qualify_programs(self.robot, suite, programs)
        parallel = qualify_programs(self.robot, suite, programs, workers=2)
        self.assertEqual(serial, parallel)
        self.assertEqual(len(parallel["actions"]["jump"]["fine_cases"]), 1)


if __name__ == "__main__":
    unittest.main()
