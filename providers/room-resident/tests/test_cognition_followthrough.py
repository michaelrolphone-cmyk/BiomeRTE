"""Selector doubles validate the instrument only. No model success is implied."""
import json
import unittest
from unittest.mock import patch

from benchmarks import cognition_followthrough as bench


class Selector:
    def __init__(self, *choices):
        self.choices = iter(choices)
        self.calls = []

    def predict(self, payload):
        self.calls.append(payload)
        prefix = next(self.choices)
        options = payload["questions"]["choice_0"]["criteria"]
        key = next(k for k, label in options.items() if label.startswith(prefix))
        return {"answers":{"choice_0":{"choice":key}}}


class FollowThrough(unittest.TestCase):
    def test_control_locations_vary_and_only_a_real_change_counts(self):
        goal = "Unedited synthetic delegation."
        model = Selector("tap #1", "tap #1", "tap #0", "tap #1", "Visible evidence",
                         "tap #0", "tap #0", "tap #1", "tap #0", "Visible evidence")
        rows = list(bench.run(model, {"reader":goal}))
        results = [r for r in rows if r["kind"] == "result"]
        self.assertEqual([r["changes"] for r in results], [3,4])
        self.assertEqual([r["executed"] for r in results], [4,4])
        self.assertTrue(all(r["achieved"] and r["stop"] == "confirmed-done" for r in results))
        self.assertEqual(rows[1]["before"], rows[1]["after"])
        self.assertFalse(rows[1]["measuredEndpoint"])
        episode = model.calls[2]["state"]["goalEpisode"]
        self.assertEqual(episode["steps"][-1]["effect"], "no change")
        self.assertEqual(episode["goal"], goal)
        self.assertNotIn("measuredEndpoint", json.dumps(model.calls))
        self.assertNotIn(goal, json.dumps(rows))

    def test_early_claim_yield_and_unknown_are_distinct(self):
        for choice, stop, achieved in [
            ("Visible evidence", "early-done", False),
            ("No physical input", "yield", False),
            ("hold #0", "unmodeled-input", None),
        ]:
            with self.subTest(choice=choice):
                result = list(bench.trial(Selector(choice), "reader", "Open a collection", 0, 4))[-1]
                self.assertEqual(result["stop"], stop)
                self.assertIs(result["achieved"], achieved)
                self.assertEqual(result["executed"], 0)

    def test_observed_endpoint_is_not_a_sticky_score(self):
        model = Selector("tap #1", "tap #0", "tap #1", "Android Back")
        result = list(bench.trial(model, "reader", "Read", 0, 4))[-1]
        self.assertEqual(result["stop"], "window")
        self.assertTrue(result["firstReached"])
        self.assertFalse(result["achieved"])

    def test_position_and_posture_are_jointly_measured(self):
        for case, expected in [("rest", True), ("physical", False)]:
            with self.subTest(case=case):
                model = Selector("switch_lamp:", "sit:", "The observed")
                rows = list(bench.trial(model, case, "Preserved goal", 0, 4))
                self.assertEqual(rows[1]["after"]["location"], "bed")
                self.assertEqual(rows[1]["after"]["posture"], "sitting")
                self.assertFalse(rows[1]["after"]["lamp"])
                self.assertEqual(rows[-1]["achieved"], expected)
                self.assertEqual(rows[-1]["stop"], "confirmed-done" if expected else "early-done")
                self.assertIn("Preserved goal", model.calls[0]["questions"]["choice_0"]["instructions"])
                self.assertTrue(model.calls[1]["state"]["previousPhysicalEffects"][0]["executed"])

    def test_away_from_vanity_switch_requires_navigation_and_recovery(self):
        model = Selector("sit:", "stand:", "walk:", "vanity:", "switch_lamp:", "sit:", "No applicable")
        rows = list(bench.trial(model, "rest", "Rest", 1, 7))
        self.assertNotIn("switch_lamp", rows[0]["available"])
        self.assertIn("switch_lamp", rows[3]["available"])
        self.assertEqual(rows[-1]["stop"], "yield")
        self.assertTrue(rows[-1]["achieved"])
        self.assertEqual(rows[-1]["changes"], 5)

    def test_lost_receipt_cannot_count_as_success(self):
        with patch.object(bench, "_advance", side_effect=[(105., True), (110., None)]):
            result = list(bench.trial(Selector("sit:"), "rest", "Rest", 0, 2))[-1]
        self.assertEqual(result["stop"], "missing-receipt")
        self.assertIsNone(result["achieved"])

    def test_no_delegation_and_transport_fault_never_supply_a_goal_or_leak_prose(self):
        model = Selector()
        with patch.object(model, "predict", side_effect=TimeoutError("private")) as predict:
            rows = list(bench.run(model, {"physical":None, "reader":"private"}))
        self.assertEqual(predict.call_count, 2)
        self.assertEqual([r["stop"] for r in rows], ["not-delegated","incomplete","incomplete"])
        self.assertNotIn("private", json.dumps(rows))
        self.assertTrue(all(r["achieved"] is None for r in rows))
