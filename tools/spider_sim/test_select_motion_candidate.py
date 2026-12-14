"""Candidate selection retains provenance and uses the export gate's physics."""

import json
from pathlib import Path
import tempfile
import unittest

from all_motion_report import metric_differences
from experiment import load_inputs
from exported_qualification import evaluate_exported_program
from maneuvers import LEGACY_WALK, initial
from playback import compress_program, maneuver_program
from select_motion_candidate import evaluate_case, saved_candidates


class CandidateSelectionTests(unittest.TestCase):
    def test_deduplication_retains_each_original_round_and_rank(self):
        first = dict(params={"stride": 2}, passes=5, total=5, score=1001)
        second = dict(params={"stride": 3}, passes=4, total=5, score=1050)
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            (directory / "round-0001.json").write_text(json.dumps({"shift_right": [first, second]}))
            (directory / "round-0002.json").write_text(json.dumps({"shift_right": [first]}))
            ranked = saved_candidates(directory, "shift_right")
        self.assertEqual(len(ranked), 2)
        self.assertEqual(ranked[0]["training_result"], first)
        self.assertEqual([row["file"] for row in ranked[0]["occurrences"]],
                         ["round-0001.json", "round-0002.json"])
        self.assertTrue(all(len(row["sha256"]) == 64 for row in ranked[0]["occurrences"]))

    def test_individual_case_matches_exact_export_at_both_integration_steps(self):
        robot, _ = load_inputs()
        suite = {"terrains": {"floor": {"friction": 1.1, "contact_ms": 13}},
                 "train": [{"id": "select-training", "terrain": "floor"}],
                 "holdout": [{"id": "select-verification", "terrain": "floor"}]}
        program = compress_program(maneuver_program(robot, "shift_right", initial(LEGACY_WALK)))
        expected = evaluate_exported_program(robot, suite, "shift_right", program)
        for substeps, key in ((10, "cases"), (20, "fine_cases")):
            with self.subTest(substeps=substeps):
                actual = evaluate_case(robot, suite, "shift_right", program,
                                       suite["holdout"][0], "verification", substeps)
                self.assertEqual(metric_differences(expected[key][0], actual), [])
                self.assertEqual(actual["group"], "verification")
                self.assertEqual(actual["integration_ms"], 20 / substeps)


if __name__ == "__main__":
    unittest.main()
