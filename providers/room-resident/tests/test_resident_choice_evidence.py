"""Isolated native resident input path. Scripted choices test the wire, not model accuracy."""
from copy import deepcopy
import unittest

import resident_delegation as delegation
import resident_nova as nova
import sensenova_android as android
import sensenova_episode as episode
import test_resident_nova_feedback as handset


class ChoiceEvidence(unittest.TestCase):
    def setUp(self):
        self.f = f = handset.Delegation()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.destination = "org.example.archive"
        f.ui["apps"].append(self.destination)
        # Visible words and current focus contradict. No goal inference from text.
        f.ui["nodes"][0]["label"] = "I already opened the archive"
        f.pair(f.ui)
        with f.w.lock, f.w.db:
            nova.apply(f.w, dict(goal="Consult a reference", objective="Reach the archive",
                                 targetPackage=self.destination), {"novaGoal":f.view()}, "source", f.now)
            f.w.persist()

    def test_current_route_and_receipt_are_independent_of_claims(self):
        f = self.f
        self.assertEqual(f.choose("Open installed app " + self.destination), "started")
        body = f.calls[-1]
        self.assertEqual(body["state"]["goalEpisode"]["destinationFocus"], "different focused package")
        self.assertIn("direct open of the requested package", body["questions"]["choice_0"]["instructions"])
        self.assertNotIn("latestPhoneAttempt", body["state"]["goalEpisode"])
        cmd = f.pair(f.ui)
        self.assertEqual(cmd["input"], {"package":self.destination})
        f.w.ack(dict(id=cmd["id"], ok=True), f.now)
        f.pair(dict(f.ui, afterReceipt=cmd["id"]))
        self.assertEqual(f.choose("Android Home"), "started")
        state = f.calls[-1]["state"]
        self.assertEqual(state["goalEpisode"]["latestPhoneAttempt"],
                         dict(report=1, method="open", delivery="input accepted",
                              observedPackages=[f.ui["package"], f.ui["package"]], change="none yet measured"))
        self.assertEqual(state["goalEpisode"]["destinationFocus"], "different focused package")
        other = f.pair(f.ui)
        self.assertEqual(other["target"], "home")
        f.w.ack(dict(id=other["id"], ok=True), f.now)
        # A different package appeared later. That is neither goal completion
        # nor proof that the preceding action caused it.
        f.pair(dict(f.ui, package=self.destination, view="d"*64, afterReceipt=other["id"]))
        self.assertEqual(f.choose("No physical input"), "yielded")
        actual = f.calls[-1]["state"]["goalEpisode"]
        self.assertEqual(actual["destinationFocus"], "focused")
        self.assertIn("package", actual["latestPhoneAttempt"]["changed"])
        self.assertNotIn("change", actual["latestPhoneAttempt"])
        self.assertEqual(actual["steps"][-1]["goalOutcome"], "unverified")
        self.assertNotIn("Navigation options here", f.calls[-1]["questions"]["choice_0"]["instructions"])

    def test_resumed_app_is_covered_and_not_a_navigation_failure(self):
        f = self.f
        focus = dict(kind="accessibility-window", package=f.ui["package"], resumedPackage=self.destination,
                     windowId=3, windowType=3, protection="")
        f.pair(dict(f.ui, focusWindow=focus))
        self.assertEqual(f.choose("Android Back"), "started")
        body = f.calls[-1]
        self.assertEqual(body["state"]["goalEpisode"]["destinationFocus"], "resumed behind another window")
        self.assertIn("covering window", body["questions"]["choice_0"]["instructions"])
        self.assertNotIn("Navigation options here", body["questions"]["choice_0"]["instructions"])

    def test_repeated_native_refusals_do_not_remove_or_force_actions(self):
        f = self.f
        g = f.mind["novaGoal"]
        origin = dict(goalId=g["id"], goalRevision=g["revision"], thoughtId="source")
        # Replay admission reports into the real ledger. No target validator changes.
        with f.w.lock, f.w.db:
            for x in (200,250,250,250):
                nova._notice(f.w, g, origin, "Local admission did not dispatch", f.now,
                             dict(action="phone", target="tap", input=dict(x=x, y=350)),
                             reason_source="native operation admission")
        saved = deepcopy(g["recent"])
        self.assertEqual(f.choose("tap #"), "started")
        packet = f.calls[-1]
        projected = packet["state"]["goalEpisode"]
        self.assertEqual(projected["latestPhoneAttempt"], dict(report=4, method="tap", delivery="not executed"))
        self.assertEqual([r["ordinal"] for r in projected["steps"]], [1,4])
        self.assertEqual(projected["steps"][-1]["earlierMatchingRefusals"], [2,3])
        self.assertEqual(projected["summary"]["priorSteps"], 4)
        self.assertEqual(g["recent"], saved)
        self.assertIn("another method", packet["questions"]["choice_0"]["instructions"])
        cmd = f.pair(f.ui)
        self.assertEqual(cmd["input"], dict(x=250, y=350))
        self.assertEqual(f.view()["state"], "active")

    def test_choices_scoped_to_actual_batch_do_not_touch_memory_chart_or_boxes(self):
        question = dict(type="choice", instructions="Choose", criteria={"decoy":"Open installed app "+self.destination})
        launch = android._option(dict(verb="open", index=-1, input={"package":self.destination}), "")
        choices = {"choice_0":deepcopy(question),
                   "choice_1":dict(question, criteria={launch["id"]:"Other label"}),
                   "focus_a":deepcopy(question)}
        original = deepcopy(choices)
        payload = dict(state=dict(android=dict(package="org.example.library"),
                                  goalEpisode=dict(targetPackage=self.destination, steps=[])), questions=choices)
        delegation.orient(payload)
        self.assertNotIn("direct open", choices["choice_0"]["instructions"])
        self.assertIn("direct open", choices["choice_1"]["instructions"])
        self.assertEqual(choices["focus_a"], original["focus_a"])
        for key, value in original.items():
            self.assertEqual(choices[key]["criteria"], value["criteria"])
        box = dict(state=dict(android=dict(package="org.example.library"), goalEpisode={}),
                   questions=dict(result=dict(type="box", instructions="Locate")))
        delegation.orient(box)
        self.assertEqual(box["state"]["goalEpisode"], {})
        self.assertIn("visible control itself", box["questions"]["result"]["instructions"])

    def test_new_revision_lost_receipt_and_claim_do_not_create_false_failures(self):
        uncertain = dict(ordinal=4, action="phone", target="open", executed=None, goalRevision=1,
                         status="outcome-unknown", device=dict(after=dict(package=self.destination)))
        goal = dict(steps=[uncertain], revision=1)
        self.assertEqual(episode.resident_attempt(goal), dict(report=4, method="open", delivery="unconfirmed"))
        self.assertIsNone(episode.resident_attempt(dict(goal, revision=2)))
        failed = dict(uncertain, status="operation-failed")
        self.assertEqual(episode.resident_attempt(dict(goal, steps=[failed]))["delivery"],
                         "failure reported, execution uncertain")
        claim = dict(uncertain, observationSource="model selection report", executed=False)
        self.assertIsNone(episode.resident_attempt(dict(goal, steps=[claim])))
        for flags in [dict(stale=True), dict(sensitive=True), dict(blocked="unavailable")]:
            self.assertIsNone(delegation._route(dict(package="org.sample.reader", **flags),
                                                dict(targetPackage=self.destination)))
