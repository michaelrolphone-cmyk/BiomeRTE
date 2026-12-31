"""Exercise the resident handoff without a provider, a handset or an account."""
from copy import deepcopy
import json
import sqlite3
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import quinn_config
import resident_experience as journal
import resident_field_author as author
import resident_nova as nova
import resident_progress as progress
import vault


class Handoff(unittest.TestCase):
    def setUp(self):
        self.mind = {}
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.world = SimpleNamespace(s={"residentMind":self.mind}, db=db, lock=threading.RLock(),
                                     vault=vault.Vault(db, ":memory:"), persist=lambda: None)
        journal.initialize(db, self.world.s)
        self.edit(goal="Find the mineral collection")

    def edit(self, **change):
        before = nova.view(self.mind, 12)
        nova.apply(self.world, change, {"novaGoal":before}, "local-private-thought", 12)
        self.goal = self.mind["novaGoal"]
        self.origin = dict(goalId=self.goal["id"], goalRevision=self.goal["revision"], thoughtId="local-private-thought")

    def episode(self, device=None):
        return nova._episode(self.goal, nova._results(self.mind, device), progress.view(self.mind, device))

    def result(self, confidence="input accepted"):
        operation = dict(action="phone", target="tap", id="local-native-id", novaOrigin=self.origin)
        event = dict(action="phone", target="tap", operation=operation["id"], at=14, confidence=confidence)
        nova.completed(self.world, operation, event)
        return event

    def test_device_receipt_times_and_exact_input_survive_a_revision(self):
        event = self.result()
        receipt = dict(operation=event["operation"], receiptAt=14, observedAt=15,
                       after={"package":"example.museum", "frameSequence":18},
                       status="post-input change observed", changed=["package"])
        progress.observe_device(self.mind, receipt)
        self.edit(goal="Locate the quartz catalogue", change="revise")
        before = deepcopy(self.mind)
        rows = nova._results(self.mind)
        episode = self.episode()
        self.assertEqual(episode["steps"][0]["device"], nova.view(self.mind, 15)["latest"]["deviceEvidence"])
        self.assertEqual(episode["steps"][0]["goalRevision"], 1)
        self.assertEqual(episode["revision"], 2)
        self.assertEqual(episode["steps"][0]["goalOutcome"], "unverified")
        # A refreshed input with identical timestamps and target can be unrelated.
        snapshot = dict(lastInput={"target":"tap", "receiptAt":14})
        nova._link_input(snapshot, receipt, rows)
        self.assertEqual(snapshot["lastInput"]["reportOrdinal"], 1)
        nova._link_input(snapshot, dict(receipt, operation="different"), rows)
        self.assertNotIn("reportOrdinal", snapshot["lastInput"])
        self.assertIn("No link", snapshot["lastInput"]["scope"])
        self.assertEqual(before, self.mind)
        self.assertNotIn("local-native-id", json.dumps([episode, snapshot]))

    def test_model_claim_stays_a_report_when_replaced_and_journal_survives(self):
        claim = "I located the sample."
        nova._notice(self.world, self.goal, self.origin, claim, 13,
                     outcome="goal-reported-complete", reason_source="model selection report")
        report, = self.episode()["steps"]
        self.assertFalse(report["executed"])
        self.assertEqual(report["observationSource"], "model selection report")
        self.assertIn("unverified", report["goalOutcome"])
        from resident_grounding import active_projection
        projection = active_projection(dict(novaGoal=nova.view(self.mind,13)))
        self.assertNotIn(claim,json.dumps(projection))
        self.assertFalse(projection["decisionEvidence"]["delegation"]["latestReport"]["executed"])
        self.edit(goal="Choose a geology exhibit", change="replace")
        prior = self.goal["priorWork"]["latest"]
        self.assertEqual(prior["goalOutcome"], report["goalOutcome"])
        self.assertEqual(prior["observationSource"], report["observationSource"])
        self.assertNotIn(claim, json.dumps(prior))
        self.assertIn(claim, json.dumps(list(self.world.db.execute("SELECT body FROM resident_experience_events"))))
        self.assertEqual(self.episode()["steps"], [])

    def test_historical_link_cannot_upgrade_an_unconfirmed_operation(self):
        event=self.result("unknown")
        progress.observe_device(self.mind,dict(operation=event["operation"],status="post-input change observed",
                                                changed=["package"],observedAt=15))
        latest=nova.view(self.mind,16)["latest"]
        self.assertEqual(latest["effect"],"unknown")
        self.assertIsNone(latest["executed"])
        self.assertEqual(latest["deviceEvidence"]["changed"],["package"])

    def test_declined_choice_does_not_overwrite_an_uncertain_dispatch(self):
        self.result("unknown")
        nova._notice(self.world, self.goal, self.origin, "private model explanation", 15,
                     {"action":"phone", "target":"open"}, outcome="action-unavailable",
                     reason_source="model selection report")
        view = nova.view(self.mind, 15)
        self.assertEqual(view["operationLookup"], "operation:local-native-id")
        self.assertIn("unknown", view["lastAttempt"])
        self.assertFalse(view["lastRejectedChoice"]["executed"])
        self.edit(goal="Look for fossils", change="replace")
        episode = self.episode()
        self.assertEqual(episode["previousOperation"]["scope"], "different delegation")
        self.assertIsNone(episode["previousOperation"]["executed"])
        self.assertEqual(episode["lastRejectedChoice"]["scope"], "different delegation")
        self.assertNotIn("private", json.dumps(episode))
        self.assertEqual(episode["summary"]["priorSteps"], 0)
        self.mind["lastMotorResult"].pop("goalId")
        self.assertEqual(self.episode()["previousOperation"]["scope"], "unattributed history")

    def test_native_admission_evidence_remains_available_without_redirect(self):
        nova._notice(self.world, self.goal, self.origin, "Approach obstructed", 13,
                     dict(action="move_object", target="brush"), reason_source="native operation admission")
        self.edit(guidance="Prefer a reachable surface", reason="private reasoning")
        episode = self.episode()
        self.assertEqual(episode["lastRejectedChoice"]["observation"], "Approach obstructed")
        self.assertEqual(episode["lastRejectedChoice"]["scope"], "same delegation")
        self.assertEqual(episode["guidance"], "Prefer a reachable surface")
        self.assertNotIn("private", json.dumps(episode))
        self.assertEqual(self.goal["revision"], 1)
        self.assertEqual(self.goal["state"], "active")

    def test_native_literal_unavailable_and_model_yield_have_distinct_origins(self):
        from test_resident_nova_feedback import Delegation
        handset = Delegation()
        handset.setUp()
        self.addCleanup(handset.doCleanups)
        handset.delegate("Find the exhibition programme")
        # The chosen capability needs a literal URL which the goal lacks.
        self.assertEqual(handset.choose("browse"), "yielded")
        failed = handset.view()["lastRejectedChoice"]
        self.assertEqual(failed["observationSource"], "native operation admission")
        self.assertFalse(failed["executed"])
        handset.delegate("Compare the available exhibits")
        self.assertEqual(handset.choose("No physical input"), "yielded")
        earlier = handset.calls[-1]["state"]["goalEpisode"]["lastRejectedChoice"]
        self.assertEqual(earlier["scope"], "different delegation")
        self.assertEqual(earlier["observation"], failed["observation"])
        self.assertEqual(handset.view()["review"]["results"][-1]["observationSource"], "model selection report")
        self.assertIsNone(handset.pair(handset.ui))

    def test_author_gets_one_bound_instruction_and_original_current_capture(self):
        request = dict(operationId="op", mode="fill", purpose="Identify the displayed exhibit.",
                       goal={k:self.goal[k] for k in ("id", "revision", "goal")},
                       audience="catalog", context=dict(capturedAt=16, frameSequence=32,
                       controls=["Quartz"], earlierObservationBeforeInput=dict(capturedAt=13, frameSequence=9)),
                       field=dict(package="example.museum", window="editor", id="search"), references={})
        original = deepcopy(request)
        lane = quinn_config.lane("draft", "editor", "reflect", 100, effort="minimal")
        service = SimpleNamespace(data=None, world=self.world)
        interface = SimpleNamespace(read_owner_app_instructions=lambda _: {},
                                    read_personality_instructions=lambda _: "Owner instructions")
        with patch.dict("sys.modules", resident_interface=interface):
            payload = author.payload(service, request, {}, "model", dict(row=lane, profile={}))
        guide, observation = payload["messages"]
        self.assertIn("Owner instructions", guide["content"])
        raw = observation["content"]
        view = json.loads(raw)
        self.assertEqual(request, original)
        self.assertEqual(view["fieldRequest"], original)
        self.assertEqual(raw.count(request["purpose"]), 1)
        self.assertEqual(raw.count(request["goal"]["goal"]), 1)
        evidence = view["decisionEvidence"]
        self.assertEqual(evidence["android"]["frameSequence"], 32)
        self.assertEqual(evidence["android"]["capturedAt"], 16)
        path = evidence["delegation"]["instructionReference"]
        value = view
        for key in path.split("."):
            value = value[key]
        self.assertEqual(value, request["goal"]["goal"])
