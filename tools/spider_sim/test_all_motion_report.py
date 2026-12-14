"""A report must retain failures and never animate a different physical result."""

import copy
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from all_motion_report import build_report, export_stem, replay_program, sidecar, write_report
from experiment import load_inputs
from export_bank import ALL_ACTIONS, qualify_programs
from playback import maneuver_program
from maneuvers import Body
import named_actions


class FullBankReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        robot, _ = load_inputs()
        suite = {"terrains": {"flat": {"friction": 1.1, "contact_ms": 13}},
                 "holdout": [{"id": "report-control", "terrain": "flat"}],
                 "assumptions": "Frozen negative control; no hardware evidence."}
        params = dict(crouch=25.471615, extension=15.706788, soften=.172616,
                      thrust=.086247, tuck=21.901536)
        cls.programs = {"jump": maneuver_program(robot, "jump", params)}
        cls.qualification = qualify_programs(robot, suite, cls.programs)

    def write_sidecars(self, directory, report=None, *, candidate=True):
        stem = Path(directory) / "complete-bank"
        sidecar(stem, ".qualification.json").write_text(json.dumps(
            self.qualification if report is None else report))
        if candidate:
            sidecar(stem, ".candidate.json").write_text(json.dumps(
                {"qualified": False, "programs": self.programs}))
        return stem

    def test_stem_forms_are_consistent(self):
        for suffix in ("", ".mb01", ".mb", ".qualification.json", ".candidate.json", ".json"):
            self.assertEqual(export_stem("/tmp/complete-bank" + suffix), Path("/tmp/complete-bank"))

    def test_failed_bank_still_shows_every_required_action_and_actual_replay(self):
        self.assertFalse(self.qualification["passed"])
        with tempfile.TemporaryDirectory() as tmp:
            stem = self.write_sidecars(tmp)
            data = build_report(str(stem) + ".mb01", actions=["jump"])
        self.assertEqual({r["name"] for r in data["actions"]}, set(ALL_ACTIONS))
        self.assertFalse(data["stored_passed"])
        self.assertFalse(data["exported"])
        self.assertFalse(data["complete_program_set"])
        self.assertEqual(data["hardware_status"], "unverified")
        action = next(r for r in data["actions"] if r["name"] == "jump")
        self.assertEqual(action["status"], "failed")
        self.assertIsNotNone(action["replay"], action["replay_note"])
        replay = action["replay"]
        self.assertTrue(replay["metrics_verified"])
        self.assertGreater(len(replay["frames_mm"]), 100)
        self.assertEqual(len(replay["frames_mm"]), len(replay["times_s"]))
        self.assertEqual(replay["times_s"][0], 0)
        self.assertAlmostEqual(replay["times_s"][-1], 2.1)
        self.assertTrue(all(len(frame) == 13 for frame in replay["frames_mm"]))

    def test_changed_stored_metric_prevents_a_misleading_animation(self):
        report = copy.deepcopy(self.qualification)
        report["actions"]["jump"]["cases"][0]["x_mm"] += 5
        with tempfile.TemporaryDirectory() as tmp:
            stem = self.write_sidecars(tmp, report)
            data = build_report(stem, actions=["jump"])
        action = next(r for r in data["actions"] if r["name"] == "jump")
        self.assertIsNone(action["replay"])
        self.assertIn("x_mm", action["replay_note"])
        self.assertIn("differs from stored qualification", action["replay_note"])

    def test_stand_replay_uses_the_verified_lie_transition_instead_of_a_noop(self):
        robot, _ = load_inputs()
        suite = {"terrains": {"rug": dict(friction=1.1, contact_ms=13, pile_mm=6,
                                         fiber_force_n=.8, fiber_stiffness_n_m=150)},
                 "holdout": [dict(id="stand-report-control", terrain="rug", power=.85)]}
        scene = {**suite["terrains"]["rug"], **suite["holdout"][0]}
        programs = {name: named_actions.program(robot, name) for name in ("stand", "lie")}
        expected = named_actions.assess_stand(Body(robot, scene), program_override=programs["stand"],
                                             start_programs=programs, start_names=("lie",))
        replay = replay_program(robot, suite, "stand", programs["stand"], expected, programs)
        self.assertTrue(replay["metrics_verified"])
        self.assertIn("lie", replay["starting_state"])
        self.assertGreater(replay["frames_mm"][-1][0][2] - replay["frames_mm"][0][0][2], 8)
        without_transition = {**expected, "transitions": []}
        with self.assertRaisesRegex(ValueError, "no no-op animation substituted"):
            replay_program(robot, suite, "stand", programs["stand"], without_transition, programs)

    def test_failed_export_does_not_reuse_a_stale_success_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            stem = self.write_sidecars(tmp, candidate=False)
            sidecar(stem, ".json").write_text(json.dumps(self.programs))
            data = build_report(stem, no_replay=True)
        self.assertFalse(data["artifact"]["manifest_available"])
        self.assertFalse(data["artifact"]["matches_evidence"])
        self.assertTrue(all(not a["program_available"] for a in data["actions"]))

    def test_offline_html_keeps_evidence_strings_out_of_script_markup(self):
        report = copy.deepcopy(self.qualification)
        report["training_source"] = {"note": "</script><script>alert('fixture')</script>"}
        with tempfile.TemporaryDirectory() as tmp:
            stem = self.write_sidecars(tmp, report)
            output, data = write_report(stem, no_replay=True)
            html = output.read_text()
            self.assertNotIn("</script><script>alert", html)
            self.assertIn("\\u003c/script>", html)
            self.assertNotIn("__DATA__", html)
            self.assertTrue(all(a["replay"] is None for a in data["actions"]))
            self.assertNotIn("navigation.json", html)
            node = shutil.which("node")
            if node:
                script = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
                source = Path(tmp) / "report.js"
                source.write_text(script)
                result = subprocess.run([node, "--check", str(source)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
