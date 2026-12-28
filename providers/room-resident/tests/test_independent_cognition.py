"""Real Room and Android ledgers with synthetic transport and provider choices."""
import json
import unittest
from unittest.mock import patch

import brain
import inference_observations
import resident_nova as nova
import resident_phone
import resident_prompt
import resident_turns
import room_fabric
import sensenova_manual
import test_resident_nova_feedback as handset
import test_resident_turns as conversation
from test_room_fabric import packet
from world import World


class IndependentWork(unittest.TestCase):
    def setUp(self):
        self.f = f = handset.Delegation()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.w = f.w
        self.w.s.update(x=-1, z=-1)
        self.assertTrue(room_fabric.receive(self.w, packet(self.w)))
        f.delegate("Explore and compare the available information")
        goal = f.view()
        origin = dict(goalId=goal["id"], goalRevision=goal["revision"], thoughtId="source")
        self.op = self.w.begin(dict(action="grasp_fabric", target="quilt", hand="right", point=[.88,.42]),
                               f.now, resident=True, nova_origin=origin)
        f.now += self.w.s["activity"]["duration"]+2
        f.pair(f.ui)
        # The animation has elapsed. Only the cloth contact receipt may finish it.
        self.assertEqual(self.w.s["activity"]["id"], self.op)

    def miss(self):
        f = self.f
        receipt = dict(packet(self.w, self.op, 2), outcome="missed")
        self.assertTrue(room_fabric.receive(self.w, receipt))
        f.now += 1
        self.w.tick(f.now)
        self.assertIsNone(self.w.s["activity"])
        self.assertNotIn("fabricHold", self.w.s)

    def test_cognition_chat_and_handset_while_cloth_is_unresolved(self):
        f, w = self.f, self.w
        revision = w.s["roomRevision"]
        w.inbox("Private question", "cognitive-input", f.now)
        obs = w.observe(f.now)
        obs.update(sensorimotorRouting={"mode":"direct"}, thinkingDepth="quick",
                   eyeMaterialFreshness={"pending":True, "bodyClock":12, "acceptedAt":8})
        brain.resident_learning_context(w, obs, "", "quick")
        ctx = brain.resident_context(obs)
        self.assertTrue({"room_message","phone","memory"} <= ctx["available"].keys())
        self.assertNotIn("walk", ctx["available"])
        self.assertEqual(ctx["ongoingAction"]["actionId"], self.op)
        self.assertEqual(ctx["physicalWork"]["actionInProgress"]["status"], "unresolved")
        projected = resident_prompt.project(ctx, 4000)
        self.assertTrue(projected["eyeMaterialFreshness"]["pending"])
        self.assertEqual(projected["novaGoal"]["inFlight"], self.op)
        self.assertEqual(f.choose("tap #"), "started")
        episode = f.calls[-1]["state"]["goalEpisode"]
        self.assertNotIn("Private question", json.dumps(f.calls))
        self.assertEqual(episode["physicalWork"]["actionInProgress"],
                         dict(action="grasp_fabric",status="unresolved"))
        android_id = f.view()["concurrentOperations"][0]["operation"]
        self.assertNotEqual(android_id, self.op)
        self.assertEqual(f.view()["inFlight"], self.op)
        self.assertEqual(f.pair(f.ui)["id"], android_id)
        self.assertIsNone(f.pair(f.ui), "repeated observation must not issue another tap")
        self.assertEqual(f.choose("tap #"), "body busy")
        self.assertEqual(len(f.calls), 1)
        decision = dict(action="text", text="Independent reply", replyToMessageIds=[obs["incomingMessages"][0]["id"]])
        receipt = w.resident_correspondence(decision, obs, f.now, operation="reply")
        self.assertTrue(receipt["ok"])
        self.assertEqual(w.resident_correspondence(decision, obs, f.now, operation="reply"), receipt)
        w.ack(dict(id=android_id, ok=True), f.now)
        w.ack(dict(id=android_id, ok=True), f.now)
        self.assertEqual(w.s["roomRevision"], revision)
        self.assertEqual(w.s["activity"]["id"], self.op)
        self.assertEqual(f.view()["inFlight"], self.op)
        self.assertNotIn("concurrentOperations", f.view())
        self.assertEqual(f.view()["outcomes"], 1)
        self.assertEqual(f.view()["latest"]["effect"], "unknown")
        self.miss()
        self.assertNotIn("inFlight", f.view())
        self.assertEqual(f.view()["outcomes"], 2)
        self.assertEqual(f.view()["latest"]["status"], "operation-failed")
        self.assertEqual(f.view()["state"], "active")

    def test_body_finishes_first_and_receipts_stay_with_original_goal(self):
        f = self.f
        self.assertEqual(f.choose("tap #"), "started")
        phone = f.pair(f.ui)["id"]
        f.delegate("Reconsider another question")
        self.assertEqual(f.view()["earlierOperationInFlight"]["operation"], self.op)
        self.assertEqual(f.view()["otherEarlierOperationsInFlight"][0]["operation"], phone)
        self.miss()
        self.assertEqual(f.view()["earlierOperationInFlight"]["operation"], phone)
        f.w.ack(dict(id=phone, ok=True), f.now)
        self.assertNotIn("earlierOperationInFlight", f.view())
        self.assertEqual(f.view()["outcomes"], 0)
        self.assertEqual(f.view()["goal"], "Reconsider another question")
        f.pair(dict(f.ui, afterReceipt=phone))
        obs = f.w.observe(f.now)
        brain.resident_learning_context(f.w, obs, "", "reflect")
        previous = brain.resident_context(obs)["physicalWork"]["previousOutcome"]
        self.assertEqual(previous["operation"], self.op)
        self.assertEqual(previous["finalContact"]["contact"], "missed")
        self.assertEqual(f.choose("No physical input"), "yielded")
        remote = f.calls[-1]["state"]["goalEpisode"]["physicalWork"]["previousOutcome"]
        self.assertEqual(remote["finalContact"], previous["finalContact"])
        self.assertNotIn("operation", remote)

    def test_no_op_is_not_a_completion_or_a_request_to_repeat(self):
        f = self.f
        before = f.view()
        for _ in range(2):
            self.assertIn("body pending", f.choose("Visible evidence"))
        self.assertEqual(len(f.calls), 1)
        self.assertEqual(f.view()["state"], "active")
        self.assertEqual(f.view()["outcomes"], 0)
        self.assertEqual(f.view()["inFlight"], self.op)
        # An explicit edit can change what is relevant even on the same screen.
        with f.w.lock, f.w.db:
            nova.apply(f.w, {"change":"revise", "goal":"Compare these sources"},
                       {"novaGoal":before}, "next", f.now)
        self.assertEqual(f.view()["id"], before["id"])
        self.assertEqual(f.choose("tap #"), "started")

    def test_restored_overlap_never_resends_uncertain_input(self):
        f = self.f
        self.assertEqual(f.choose("tap #"), "started")
        command = f.pair(f.ui)
        goal = f.view()["id"]
        f.w.db.close()
        w = World(f.s.data/"room.sqlite", 300, silk=True, portrait=True)
        self.addCleanup(w.db.close)
        w.autonomous_resident = True
        w.device.attach("new-phone")
        self.assertEqual(w.s["activity"]["id"], self.op)
        self.assertEqual(w.s["residentPendingAndroid"]["id"], command["id"])
        # The bridge received this input, but its receipt did not survive.
        ui = dict(f.ui, lastOperation=command["id"])
        self.assertIsNone(w.handset(ui,301)["command"])
        self.assertIsNone(w.handset(ui,302)["command"])
        view = nova.view(w.s["residentMind"],302)
        self.assertEqual(view["id"],goal)
        self.assertEqual(view["inFlight"], self.op)
        self.assertEqual(view["review"]["results"][-1]["operation"], command["id"])
        self.assertEqual(view["review"]["results"][-1]["status"], "outcome-unknown")
        self.assertTrue(room_fabric.receive(w,dict(packet(w,self.op,2),outcome="missed")))
        w.tick(305)
        view = nova.view(w.s["residentMind"],305)
        self.assertEqual(view["outcomes"], 2)
        self.assertNotIn("inFlight", view)

    def test_unchanged_possession_and_native_exclusivity_are_required(self):
        f = self.f
        for prop, value in (("manual",{"id":"owner"}), ("await_next",True)):
            with patch.object(f.w.device, prop, value):
                self.assertEqual(f.choose("tap #"), "body busy")
        with patch.dict(f.w.s, phoneHeld=False):
            self.assertEqual(f.choose("tap #"), "body busy")
        self.assertFalse(f.calls)
        self.assertTrue(resident_phone.independent(f.w.s))
        for motion in (dict(action="put_down"), dict(action="ring_light", target="mount"),
                       dict(action="change", phases=[dict(motion=dict(action="put_down"))])):
            self.assertFalse(resident_phone.independent(dict(phoneHeld=True, activity=motion)))

    def test_expired_remote_frame_does_not_kill_independent_inference(self):
        f = self.f
        obs = f.w.observe(f.now)
        obs["sensorimotorRouting"] = {"mode":"direct"}
        with patch.object(inference_observations, "pixels",
                          side_effect=inference_observations.ObservationUnavailable("retired")):
            _, _, ctx, frames = brain.resident_payload(dict(vision=True),obs,b"retired",None,
                                                       f.s.screen,"model",f.s)
        self.assertIn("unavailable", ctx["eyeMaterialFreshness"]["status"])
        self.assertEqual([r["text"] for r in frames if r["type"]=="text"], ["Android screen"])
        self.assertTrue({"phone","room_message","think"} <= ctx["available"].keys())

    def test_hosted_pending_has_no_fictitious_room_frame(self):
        f = self.f
        f.w.s["executionPending"] = dict(id="host", action="walk", at=f.now)
        f.w.s["activity"] = None
        self.assertEqual(brain.resident_context(f.w.observe(f.now))["ongoingAction"]["actionId"], "host")
        self.assertEqual(f.choose("tap #"), "started")
        self.assertEqual(f.w.s["executionPending"]["id"], "host")
        self.assertNotIn("room", f.calls[-1]["state"])

    def test_grounding_snapshot_retains_geometry_without_cloning_memory(self):
        f = self.f
        self.miss()
        f.s.eye, f.s.eye_revision, f.s.eye_at = f.s.screen, f.w.s["roomRevision"], f.now
        f.s.eye_material = dict(pending=True, bodyClock=42)
        snap = sensenova_manual.capture(f.s, f.now)
        self.assertNotIn("residentMind", snap["geometryState"])
        self.assertEqual(snap["geometryState"]["quiltSurface"], f.w.s["quiltSurface"])
        self.assertIsNot(snap["geometryState"]["quiltSurface"], f.w.s["quiltSurface"])
        self.assertTrue(snap["telemetry"]["eyeObservation"]["materialState"]["pending"])
        self.assertEqual(snap["telemetry"]["physicalWork"]["previousOutcome"]["finalContact"]["contact"], "missed")


class CorrespondenceReads(unittest.TestCase):
    def test_projection_cost_and_link_authorship_are_independent_of_history_size(self):
        f = conversation.Conversation()
        f.setUp()
        self.addCleanup(f.doCleanups)
        for i in range(150):
            mid = f.message("owner", str(i))
            if i%3:
                f.deliver(f.mind, [mid], f.message("resident", "reply"))
        f.db.execute("UPDATE room_perception_legacy SET watermark=? WHERE id=1", (f.owner,))
        f.db.execute("INSERT INTO room_reply_links VALUES(?,?)", (mid, f.owner))
        state, messages = conversation.context.room_turns(f.db, f.owner)
        obs = dict(roomTurns=state, roomTurnMessages=messages)
        sql = []
        f.db.set_trace_callback(sql.append)
        resident_turns.project(f.db, f.mind, obs)
        f.db.set_trace_callback(None)
        self.assertLessEqual(len(sql), 3)
        self.assertEqual(len(state["replyReceipts"]), 100)
        self.assertIn(f.owner, state["unlinkedIncomingIds"])
        self.assertIn("legacy", f.thread(obs,f.owner)["perceptionSource"])


if __name__ == "__main__":
    unittest.main()
