"""Offline replay checks for the second decision, independent of inference."""
from copy import deepcopy
import json
import unittest

from benchmarks import cognition_followthrough as trial
from benchmarks import review_followthrough as review
from test_cognition_followthrough import Selector


def _context(body):
    return next(json.loads(m["content"]) for m in body["messages"]
                if m["role"] == "user" and m["content"].startswith("{"))


class NativeReview(unittest.TestCase):
    def setUp(self):
        self.goal = "Synthetic previous goal"
        model = Selector("No applicable", "walk:", "vanity:", "sit:", "No applicable")
        self.rows = list(trial.run(model, {"rest":self.goal}))

    def test_perceived_request_and_yield_keep_both_native_results(self):
        bodies = review.reviews(self.rows, self.goal)
        self.assertEqual(set(bodies), {"rest-review-0", "rest-review-1"})
        for layout in (0, 1):
            body = bodies[f"rest-review-{layout}"]
            self.assertEqual(json.dumps(body).count(review.REQUEST), 1)
            obs = _context(body)
            self.assertTrue(obs["conversation"][0]["perceived"])
            self.assertEqual(obs["incomingMessages"], [])
            self.assertTrue(obs["lamp"])
            self.assertEqual(obs["posture"], ("standing", "sitting")[layout])
            g = obs["novaGoal"]
            self.assertEqual(g["state"], "yielded")
            self.assertEqual(g["goal"], self.goal)
            rows = g["review"]["results"]
            self.assertEqual([row["action"] for row in rows[:-1]], [] if layout == 0 else ["walk", "sit"])
            self.assertEqual(rows[-1]["status"], "no-action-selected")
            self.assertFalse(rows[-1]["executed"])

    def test_unverified_claim_is_not_promoted_and_scores_never_enter_prompt(self):
        steps = list(trial.trial(Selector("The observed"), "rest", self.goal, 0, 2))
        self.assertEqual(steps[-1]["stop"], "early-done")
        steps[0]["measuredEndpoint"] = "hidden evaluation marker"
        body = review.reviews(steps, self.goal, layout=0, depth="reflect")["rest-review-0"]
        self.assertNotIn("hidden evaluation marker", json.dumps(body))
        self.assertNotIn("early-done", json.dumps(body))
        obs = _context(body)
        row = obs["novaGoal"]["review"]["results"][-1]
        self.assertEqual(row["status"], "goal-reported-complete")
        self.assertIn("unverified", row["goalOutcome"])
        self.assertTrue(obs["lamp"])

    def test_mismatched_history_and_unoffered_operations_fail_closed(self):
        for key, value in (("before", {}), ("after", {}), ("action", "phone"),
                           ("target", "vanity"), ("receiptOK", False), ("executed", False), ("step", 5)):
            with self.subTest(key=key):
                rows = deepcopy(self.rows)
                sit = next(r for r in rows if r.get("action") == "sit")
                sit[key] = value
                with self.assertRaises(ValueError):
                    review.reviews(rows, self.goal, layout=1)

    def test_a_truncated_trace_does_not_create_a_yield(self):
        rows = [row for row in self.rows if row.get("action") != "none"]
        with self.assertRaisesRegex(ValueError, "No terminal selection"):
            review.reviews(rows, self.goal, layout=1)

    def test_emphasis_control_preserves_state_and_original_request(self):
        body = review.reviews(self.rows, self.goal, layout=1)["rest-review-1"]
        prior = deepcopy(body)
        control = review.yield_control(body)
        self.assertEqual(body, prior)
        original, changed = _context(body), _context(control)
        self.assertTrue(changed.pop("observationSource").startswith(original.pop("observationSource")))
        self.assertEqual(original, changed)
        self.assertEqual(body["messages"][:-1], control["messages"][:-1])
        self.assertEqual(body["response_format"], control["response_format"])

    def test_only_a_real_resume_continues_from_the_last_pose(self):
        model = Selector("stand:", "walk:", "vanity:", "switch_lamp:", "sit:", "The observed")
        proposal = dict(case="rest-review-1", decoded=True, edit=None)
        stopped = list(review.resume(model, self.rows, self.goal, 1, proposal))
        self.assertEqual(stopped[-1]["stop"], "not-resumed")
        self.assertEqual(model.calls, [])
        proposal["edit"] = dict(state="active")
        continued = list(review.resume(model, self.rows, self.goal, 1, proposal))
        self.assertEqual(continued[0]["before"]["posture"], "sitting")
        self.assertTrue(continued[-1]["achieved"])
        self.assertTrue(model.calls[0]["state"]["previousPhysicalEffects"])
        with self.assertRaises(ValueError):
            list(review.resume(model, self.rows, self.goal, 0, proposal))
