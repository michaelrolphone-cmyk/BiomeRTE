"""Check the worker's next real payload separately from the local journal."""
import json
import math
import unittest
from unittest.mock import patch

import resident_motor_feedback as feedback
import resident_nova as nova
import room_fabric
import test_resident_nova as room
import test_room_fabric_feedback as contact
from test_room_fabric import packet


class WorkerFeedback(unittest.TestCase):
    def setUp(self):
        self.fixture = f = room.GoalLoop()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.edit(goal="Organize supplies")

    def select(self, hand):
        choice = dict(domain="room", operation=dict(action="grasp_fabric",
                      target="quilt", hand=hand, point=[.74, .55]))
        with patch("sensenova_android.select", return_value=(choice, [])):
            return self.fixture.step()

    def test_occupied_hand_is_current_and_rejection_is_no_measurement(self):
        f = self.fixture
        f.w.s["phoneHeld"] = True
        self.assertEqual(self.select("left"), "operation rejected")
        self.assertIn("holding the phone", f.view()["latest"]["observation"])
        self.assertEqual(f.step(), "started")
        state = f.provider.calls[-1]["state"]
        self.assertEqual(state["body"]["currentHolds"], {"left":["phone"], "right":[]})
        previous = state["previousPhysicalEffects"][-1]
        self.assertEqual(previous["parameters"]["hand"], "left")
        self.assertFalse(previous["executed"])
        self.assertNotIn("physical", previous)
        self.assertNotIn("observation", previous)
        self.assertNotIn("finalContact", previous)

    def test_measured_miss_reaches_next_selector_without_promoting_closest_sample(self):
        f = self.fixture
        f.w.s.update(x=-.7, z=-1.15, yaw=math.pi/2, posture="lying")
        self.assertTrue(room_fabric.receive(f.w, packet(f.w)))
        self.assertEqual(self.select("right"), "started")
        q = packet(f.w, f.w.s["activity"]["id"], 2)
        diagnostic = contact.MeasuredContactFeedback().diagnostic([.74, .55])
        diagnostic["last"].update(plannedTarget=[-1.44, .569, -.47], targetDriftMm=10.)
        diagnostic["closest"]["padToClothMm"] = 11.
        q.update(outcome="missed", contactDiagnostic=diagnostic)
        self.assertTrue(room_fabric.receive(f.w, q))
        f.finish()
        f.provider.action = "sit"
        self.assertEqual(f.step(), "started")
        previous = f.provider.calls[-1]["state"]["previousPhysicalEffects"][-1]
        self.assertTrue(previous["executed"])
        self.assertEqual(previous["status"], "operation-failed")
        evidence = previous["finalContact"]
        self.assertEqual(evidence["contact"], "missed")
        self.assertFalse(evidence["gripObserved"])
        self.assertEqual(evidence["padToClothMm"], 1059.9)
        self.assertEqual(evidence["targetDriftMm"], 10.)
        self.assertEqual(evidence["approach"], "posture-limited")

    def test_approach_feedback_does_not_claim_movement_or_expose_private_text(self):
        row = dict(action="take_textile", observation="private", executed=False,
                   physical=dict(movement="not-started", approach=dict(
                       status="obstructed", obstruction="private", reason="private")))
        item = nova._feedback([row])[0]
        self.assertEqual(item["finalContact"], {"movement":"not-started", "approach":"obstructed",
                                           "obstructed":True})
        self.assertEqual(item["physical"], row["physical"])
        self.assertNotIn("private", json.dumps(item["finalContact"]))

    def test_travel_can_succeed_while_contact_integration_fails(self):
        row = dict(physical=dict(movement="performed", travelM=1.8,
                                 contact="integration-rejected", hand="right"))
        projected = feedback.prior_contact(row)
        self.assertEqual(projected, row["physical"])
        self.assertNotIn("gripObserved", projected)
        row["physical"]["grip"] = {"hand":"right", "name":"private"}
        self.assertIs(feedback.prior_contact(row)["gripObserved"], True)

    def test_rigid_and_textile_measurements_remain_typed(self):
        rigid = dict(physical=dict(contact="contact-missed", gripState="private",
                     hands=[dict(hand="right", gapM=.07, opposed=False, note="private")]))
        textile = dict(physical=dict(contact="private", reading=dict(
            hand="left", padGap=.03, opposed=True, distance=float("nan"))))
        rows = [dict(physical=r["finalContact"]) for r in nova._feedback([rigid, textile])]
        self.assertEqual(rows[0]["physical"]["hands"], [dict(hand="right", gapM=.07, opposed=False)])
        self.assertEqual(rows[1]["physical"]["hands"], [dict(hand="left", padGap=.03, opposed=True)])
        self.assertNotIn("private", json.dumps(rows, allow_nan=False))

    def test_possession_uses_current_registries_without_names_or_prior_grips(self):
        state = dict(phoneHeld=True, ringLight={"mounted":True}, fabricHold={"hand":"left"},
                     textiles=dict(holds={"right":{"id":"private"}}, tools=[{"id":"private"}]))
        self.assertEqual(feedback.current_holds(state), {"left":["fabric"], "right":["tool"]})
        state.pop("fabricHold")
        state["textiles"]["tools"] = []
        self.assertEqual(feedback.current_holds(state), {"left":[], "right":["textile"]})
