"""Temporary Room databases and synthetic paired displays. Never contact an Android device."""
from copy import deepcopy
import hashlib
import json
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from benchmarks import field_selection
import resident_field
import resident_field_author
import resident_nova as nova
import test_resident_nova_feedback as handset


class Coordination(unittest.TestCase):
    def setUp(self):
        f = self.f = handset.Delegation()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.w, self.s = f.w, f.s
        clock = patch.object(resident_field, "time", SimpleNamespace(time=lambda:f.now))
        clock.start()
        self.addCleanup(clock.stop)
        self.requests = []
        self.result = dict(status="authored", text="北極光 🌌", reason="")
        self.arrived = threading.Event()
        self.release = threading.Event()
        def write(service, request, cancelled):
            self.requests.append(deepcopy(request))
            self.arrived.set()
            self.release.wait(6)
            return self.result
        m = patch.object(resident_field_author, "author", side_effect=write)
        m.start()
        self.addCleanup(m.stop)
        self.addCleanup(self.wait)

    def wait(self):
        self.release.set()
        if getattr(self.s, "_field_worker", None):
            worker = self.s._field_worker[1]
            worker.join(5)
            self.assertFalse(worker.is_alive())

    def choose(self, name="search", *, delayed=False, limit=None, physical=False, goal=None):
        f = self.f
        snapshot, fixture_goal, self.mode = field_selection.fixture(name)
        goal=goal or fixture_goal
        self.ui = dict(snapshot["ui"], bridgeInstance="isolated-handset")
        if physical:
            self.ui.update(device="physical",physical=True,canReplace=True,captureState="current")
        self.ui.pop("capturedAt")
        self.ui.pop("frameSequence")
        if limit is not None:
            self.ui["nodes"][1]["maxTextLength"] = limit
        f.pair(self.ui)
        f.delegate(goal)
        self.g = f.view()
        prefix = {"fill":"fill the empty", "append":"append to the focused", "replace":"rewrite the entire"}
        self.assertEqual(f.choose("Compose relevant text with Quinn and "+prefix[self.mode]), "authoring")
        self.assertTrue(self.arrived.wait(2))
        self.operation = self.requests[-1]["operationId"]
        if not delayed:
            self.wait()

    def native_field_pending(self):
        # A field write has one native owner. It may be independent of the
        # physical body action slot, but it must never be missing or duplicated.
        slots=[(key,self.w.s.get(key)) for key in ("activity","residentPendingAndroid")
               if self.w.s.get(key) is not None]
        self.assertEqual(len(slots),1,self.f.view())
        key, pending=slots[0]
        self.assertEqual(pending["id"],self.operation)
        self.assertEqual(pending["action"],"phone")
        self.assertEqual(bool(pending.get("independentAndroid")),key=="residentPendingAndroid")
        return pending

    def native_field_settled(self):
        self.assertIsNone(self.w.s.get("activity"))
        self.assertIsNone(self.w.s.get("residentPendingAndroid"))

    def send(self):
        self.native_field_pending()
        self.assertEqual(self.f.view()["inFlight"], self.operation)
        cmd = self.f.pair(self.ui)
        self.assertIsNotNone(cmd, self.f.view())
        self.assertEqual(cmd["id"], self.operation)
        self.assertIsNone(self.f.pair(self.ui))
        self.native_field_pending()
        return cmd

    def ack(self, cmd, **override):
        ack = dict(id=cmd["id"], ok=True, editorVerified=True, editorOperationId=self.operation,
                   editorId=self.ui["nodes"][1]["editorId"],
                   editorTextDigest=hashlib.sha256(cmd["input"]["text"].encode()).hexdigest())
        ack.update(override)
        self.w.ack(ack, self.f.now)
        self.w.ack(ack, self.f.now)

    def check(self, status):
        view = self.f.view()
        self.assertEqual(view["id"], self.g["id"])
        self.assertEqual(view["revision"], self.g["revision"])
        self.assertEqual(view["state"], "active")
        self.assertNotIn("inFlight", view)
        self.assertEqual(view["outcomes"], 1)
        self.assertEqual(view["latest"]["operation"], self.operation)
        self.assertEqual(view["latest"]["fieldResult"]["status"], status)
        self.assertNotIn(self.result["text"] or "no text", json.dumps(view, ensure_ascii=False))
        self.native_field_settled()
        self.assertEqual(len(self.requests), 1)

    def success(self, case, suffix, *, physical=False):
        self.result["text"] = suffix
        self.choose(case,physical=physical)
        cmd = self.send()
        field = self.requests[0]["field"]
        self.assertEqual(cmd["input"]["text"], (field["existingText"] if self.mode=="append" else "")+suffix)
        self.assertEqual(cmd["target"], "type" if self.mode=="fill" else "replace")
        self.ack(cmd)
        self.check("inserted")
        self.assertEqual(self.w.db.execute("SELECT payload FROM resident_field_payloads WHERE operation=?",
                                          (self.operation,)).fetchone()[0], suffix)
        self.assertIsNone(self.f.pair(dict(self.ui, afterReceipt=self.operation)))
        self.assertEqual(self.f.choose("No physical input"), "yielded")
        episode = self.f.calls[-1]["state"]["goalEpisode"]
        self.assertEqual(episode["goal"], self.g["goal"])
        self.assertEqual(episode["steps"][-1]["fieldResult"], dict(mode=self.mode,status="inserted",submitted=False))

    def strategy(self, goal, *, thought="selected-strategy", original=None):
        obs=original or dict(novaGoal=deepcopy(self.f.view()),
                            roomTurns=deepcopy(self.w.observe(self.f.now)["roomTurns"]))
        with self.w.lock,self.w.db:
            result=nova.apply(self.w,dict(goal=goal,objective="Inspect the relevant view"),obs,thought,self.f.now)
            self.w.persist()
            return result

    def test_prospective_strategy_crosses_author_and_native_field_receipt(self):
        self.choose("note",delayed=True,physical=True)
        ident=self.g["id"];revision=self.g["revision"]
        proposal="Inspect the previous screen for a useful next option"
        self.assertEqual(self.strategy(proposal),nova.STRATEGY_DIRECTION_DEFERRED)
        v=self.f.view()["deferredStrategyDirection"]
        self.assertEqual(v["dependencyOperations"],[self.operation])
        self.assertEqual(v["fieldOperation"],self.operation)
        self.assertEqual(v["dependencyPhase"],"awaiting authorship")
        self.assertEqual(self.f.choose("unused"),"authoring")
        self.wait()
        cmd=self.send()
        self.assertEqual(self.f.view()["deferredStrategyDirection"]["dependencyPhase"],"awaiting native field readback")
        self.assertEqual(self.f.choose("unused"),"awaiting current native strategy dependency")
        # The legacy fixture advances its observed timestamp only on pair().
        # Distinguish a real later receipt from the prior displayed frame.
        self.f.now+=1
        self.ack(cmd)
        self.check("inserted")
        self.assertEqual(self.f.view()["deferredStrategyDirection"]["dependencyPhase"],"terminal field receipt")
        n=len(self.f.calls)
        self.assertEqual(self.f.choose("unused"),"awaiting current Android observation")
        self.assertEqual(len(self.f.calls),n)
        self.assertIsNone(self.f.pair(dict(self.ui,afterReceipt=self.operation)))
        self.assertEqual(self.f.choose("unused"),"strategy handoff settled")
        g=self.f.view()
        self.assertEqual(g["id"],ident)
        self.assertEqual(g["revision"],revision+1)
        self.assertEqual(g["goal"],proposal)
        self.assertEqual(g["outcomes"],1)
        self.assertNotIn("deferredStrategyDirection",g)
        self.assertNotIn("inFlight",g)
        self.assertEqual(len(self.f.calls),n)
        self.assertEqual(len(self.requests),1)
        self.native_field_settled()
        self.assertEqual(self.f.choose("No physical input"),"yielded")
        ep=self.f.calls[-1]["state"]["goalEpisode"]
        self.assertEqual(ep["steps"][-1]["fieldResult"],dict(mode="append",status="inserted",submitted=False))
        self.assertIn("strategyHandoff",ep)

    def test_newest_valid_prospective_strategy_settles_after_actual_field_refusal(self):
        self.result=dict(status="insufficient_context",reason="Need context",text="")
        self.choose("search",delayed=True,physical=True)
        self.assertEqual(self.strategy("First approach",thought="one"),nova.STRATEGY_DIRECTION_DEFERRED)
        self.assertEqual(self.strategy("Next approach",thought="two"),nova.STRATEGY_DIRECTION_DEFERRED)
        self.assertEqual(self.f.view()["deferredStrategyDirection"]["thoughtId"],"two")
        self.wait()
        self.check("insufficient_context")
        n=len(self.f.calls)
        self.assertEqual(self.f.choose("unused"),"strategy handoff settled")
        self.assertEqual(self.f.view()["goal"],"Next approach")
        self.assertEqual(len(self.f.calls),n)
        self.assertEqual(self.f.view()["outcomes"],1)
        self.assertEqual(len(self.requests),1)

    def test_newer_owner_input_does_not_replay_deferred_field_strategy(self):
        self.result=dict(status="insufficient_context",reason="Need context",text="")
        self.choose("search",delayed=True,physical=True)
        self.assertEqual(self.strategy("Previous approach"),nova.STRATEGY_DIRECTION_DEFERRED)
        self.w.inbox("New owner request", "next-owner",self.f.now)
        self.wait();self.check("insufficient_context")
        self.assertEqual(self.f.choose("unused"),"strategy handoff settled")
        self.assertEqual(self.f.view()["goal"],self.g["goal"])
        self.assertEqual(self.f.view()["revision"],self.g["revision"])
        self.assertNotIn("deferredStrategyDirection",self.f.view())

    def test_later_advisory_edit_does_not_leave_older_strategy_pending(self):
        self.choose("search",delayed=True,physical=True)
        self.assertEqual(self.strategy("First approach"),nova.STRATEGY_DIRECTION_DEFERRED)
        obs=dict(novaGoal=deepcopy(self.f.view())) # legacy advisory, not authority-qualified
        self.assertEqual(self.strategy("Later alternative",original=obs),nova.FIELD_DIRECTION_DEFERRED)
        self.assertNotIn("deferredStrategyDirection",self.f.view())
        self.assertEqual(self.f.view()["deferredFieldDirection"]["proposal"]["goal"],"Later alternative")
        self.wait();self.ack(self.send());self.check("inserted")

    def test_unavailable_stage_persists_on_exact_operation_without_payload(self):
        self.result=resident_field_author.unavailable_result("token-measurement",ValueError("PRIVATE DRAFT credential marker"))
        self.choose()
        self.check("unavailable")
        rows=self.w.db.execute("SELECT body FROM resident_experience_events WHERE body LIKE ?",("%"+self.operation+"%",)).fetchall()
        result=[json.loads(raw) for (raw,) in rows if json.loads(raw).get("kind")=="action result"][-1]
        self.assertEqual(result["fieldResult"]["faultStage"],"token-measurement")
        self.assertEqual(result["fieldResult"]["faultClass"],"ValueError")
        self.assertNotIn("PRIVATE DRAFT",json.dumps(result))
        self.assertIsNone(self.w.db.execute("SELECT payload FROM resident_field_payloads WHERE operation=?",(self.operation,)).fetchone())

    def test_search_then_an_independent_selection(self):
        self.success("search", "北極光 🌌")

    def test_physical_search_and_same_goal_native_readback(self):
        self.success("search", "山の花 🌼", physical=True)

    def test_physical_replacement_and_same_goal_native_readback(self):
        self.success("form", "Original revised title", physical=True)

    def test_multiline_reply(self):
        self.success("reply", "¡Sí!\nWhen works? ☕️")

    def test_append(self):
        self.success("note", "  \n🍋 tomorrow!")

    def test_replace(self):
        self.success("form", "Sunrise — 海")

    def test_delayed_focus_and_duplicate_worker(self):
        self.choose(delayed=True)
        self.assertEqual(self.f.choose("unused"), "authoring")
        self.assertEqual(self.f.view()["pendingOperation"]["operation"], self.operation)
        changed = deepcopy(self.ui)
        changed["nodes"].append(dict(changed["nodes"][1],editorId="d"*64))
        changed["nodes"][1]["focused"] = False
        self.f.pair(changed)
        self.wait()
        self.check("field_changed")
        self.assertIsNone(self.f.pair(self.ui))

    def test_unrelated_notification_does_not_cancel_authored_draft(self):
        self.choose("reply",delayed=True)
        changed=deepcopy(self.ui)
        changed["nodes"].append(dict(label="New notification",x=50,y=30,editable=False,clickable=False))
        self.f.pair(changed)
        self.ui=changed
        self.wait()
        cmd=self.send()
        self.assertEqual(cmd["input"]["text"],self.result["text"])
        self.ack(cmd)
        self.check("inserted")

    def test_unrelated_replacement_does_not_veto_supplied_literal(self):
        self.result["text"]="北極光 🌌"
        self.choose("search",delayed=True,goal="Use the supplied literal '北極光 🌌' in the focused editor.")
        changed=deepcopy(self.ui)
        changed["nodes"][0]["label"]="Unrelated new suggestion"
        self.f.pair(changed);self.ui=changed
        self.wait();cmd=self.send()
        self.assertEqual(cmd["input"]["text"],self.result["text"])
        self.ack(cmd)
        # The literal is already in the explicit goal; it is not newly
        # leaked by the local field result or operation telemetry.
        outcome=self.f.view()["latest"]
        self.assertEqual(outcome["fieldResult"]["status"],"inserted")
        self.assertNotIn(self.result["text"],json.dumps(outcome,ensure_ascii=False))

    def test_optional_context_refs_keep_real_recipient_not_layout(self):
        req=dict(context=dict(controls=["Ari: Friday?","old suggestion","layout_id","layout_id"]),
                 goal=dict(goal="Compose a reply"),purpose="Draft a reply",audience="Ari")
        result=dict(status="authored",text="Friday works",reason="",contextDependencies=[0])
        fresh=["‎⁨Ari: Friday?⁩","new suggestion","different_id"]
        self.assertEqual(resident_field._bound_context(req,result,fresh)["missingIndices"],[])
        self.assertEqual(resident_field._bound_context(req,result,["Someone else: Friday?"])["missingIndices"],[0])
        # Omission still preserves a genuinely declared audience and the
        # existing exact editor binding; no layout labels become dependencies.
        result.pop("contextDependencies")
        self.assertEqual(resident_field._bound_context(req,result,fresh)["missingIndices"],[])
        self.assertEqual(resident_field._bound_context(req,result,["Someone else: Friday?"])["missingIndices"],[0])

    def test_same_editor_but_changed_conversation(self):
        self.choose("reply", delayed=True)
        changed = deepcopy(self.ui)
        changed["nodes"][0]["label"] = "Replying to someone else"
        self.f.pair(changed)
        self.wait()
        self.check("field_changed")

    def test_dialog_during_authorship(self):
        self.choose(delayed=True)
        self.f.pair(dict(self.ui,focusWindow=dict(self.ui["focusWindow"],windowId=99)))
        self.wait()
        self.check("field_changed")

    def test_app_transition(self):
        self.choose(delayed=True)
        self.f.pair(dict(self.ui,sensitive=True,blocked="unavailable",nodes=[]))
        self.wait()
        self.check("field_changed")

    def test_insufficient_context(self):
        self.result.update(status="insufficient_context",text="",reason="Which result?")
        self.choose()
        self.check("insufficient_context")
        observed = [e for e in self.f.mind["observations"] if e.get("operation") == self.operation]
        self.assertEqual(observed[-1]["fieldResult"]["reasonRef"], "field:"+self.operation)

    def test_admission_rollback_preserves_local_payload(self):
        def changed(*args, **kwargs):
            with self.w.db:
                raise ValueError("Interrupted admission")
        with patch.object(self.w, "begin", side_effect=changed):
            self.choose()
        self.check("admission_changed")
        self.assertEqual(self.w.db.execute("SELECT payload FROM resident_field_payloads WHERE operation=?",
                                          (self.operation,)).fetchone()[0], self.result["text"])

    def test_changed_intent(self):
        self.result.update(status="changed",text="",reason="Different audience")
        self.choose()
        self.check("changed")

    def test_native_limit(self):
        self.choose(limit=4)
        self.check("constraint_mismatch")

    def test_single_line(self):
        self.result["text"] = "one\ntwo"
        self.choose()
        self.check("constraint_mismatch")

    def test_revision_during_inference(self):
        self.choose(delayed=True)
        with self.w.lock,self.w.db:
            self.assertEqual(nova.apply(self.w,{"goal":"A new goal","change":"replace"},
                {"novaGoal":self.f.view()},"explicit-replacement",self.f.now),"Physical goal active")
        self.wait()
        self.native_field_settled()
        self.assertNotIn("earlierOperationInFlight", self.f.view())
        self.assertEqual(self.f.view()["priorWork"]["latest"]["operation"], self.operation)
        self.assertEqual(self.f.view()["outcomes"], 0)

    def test_changed_after_admission(self):
        self.choose()
        with self.w.lock,self.w.db:
            self.assertEqual(nova.apply(self.w,{"goal":"Do something else now","change":"replace"},
                {"novaGoal":self.f.view()},"explicit-native-replacement",self.f.now),"Physical goal active")
        self.assertIsNone(self.f.pair(self.ui))
        self.native_field_settled()

    def test_historical_rev7_field_dependency_retains_rephrased_rev8_proposal(self):
        import resident_reconcile
        # Actual 5883/5884/5886 source evidence. The later proposal referred to
        # the same broader task but changed the string without an explicit
        # replacement. Replay identities/phase, not any external operation.
        prior="Browse TikTok's Explore feed for creators posting about beauty, fashion, makeup, dance, gymnastics, cheer, or swim."
        later="Navigate to TikTok's main home feed from the search results to browse for creators posting about beauty, fashion, makeup, dance, gymnastics, cheer, or swim."
        self.choose(delayed=True,physical=True,goal=prior)
        g=self.f.view()
        observed={"novaGoal":deepcopy(g)}
        # A slower thought that was dispatched before the field dependency
        # acquired its exact identity should also retain its next proposal.
        observed["novaGoal"].pop("inFlight",None)
        observed["novaGoal"].pop("pendingOperation",None)
        edit={"goal":later,"targetPackage":"","state":"active",
              "expectedEffect":"The feed will display recommended content."}
        wrapped={"operation":{"action":"delegate","delegation":edit}}
        self.assertIsNone(resident_reconcile.changed(observed,wrapped,self.w))
        with self.w.lock,self.w.db:
            result=nova.apply(self.w,edit,observed,"actual-6965",self.f.now)
            self.assertEqual(result,nova.FIELD_DIRECTION_DEFERRED)
            record=self.f.view()["deferredFieldDirection"]
            self.assertEqual(record["dependencyOperation"],self.operation)
            self.assertEqual(record["status"],"pending field outcome")
            self.assertEqual(record["proposal"]["goal"],later)
            self.assertFalse(record["executed"])
            alt=resident_reconcile.unapplied(edit,observed,self.f.mind["novaGoal"],result,"actual-6965")
            self.assertEqual(alt["dependencyOperation"],self.operation)
            self.assertEqual(alt["conflict"],"field operation unresolved")
            self.assertEqual(self.f.view()["goal"],prior)
            self.assertEqual(self.f.view()["id"],g["id"])
            self.assertEqual(self.f.view()["revision"],g["revision"])
            self.assertEqual(self.f.view()["editVersion"],g["editVersion"])
            self.assertEqual(self.f.view()["inFlight"],self.operation)
            self.assertNotIn("earlierOperationInFlight",self.f.view())
            self.assertTrue(self.f.mind["fieldAuthor"])
            self.assertEqual(self.f.view()["outcomes"],0)
        # Existing local author/verified native wrapper completes exactly once
        # on the original undertaking. The proposal does not auto-execute.
        self.wait()
        self.assertEqual(self.f.view()["deferredFieldDirection"]["phase"],"awaiting native field readback")
        cmd=self.send();self.ack(cmd);self.check("inserted")
        deferred=self.f.view()["deferredFieldDirection"]
        self.assertEqual(deferred["fieldOutcome"]["operation"],self.operation)
        self.assertEqual(deferred["fieldOutcome"]["status"],"inserted")
        self.assertEqual(deferred["phase"],"terminal")
        self.assertEqual(self.f.view()["goal"],prior)
        with self.w.lock,self.w.db:
            self.assertEqual(nova.apply(self.w,{"goalId":g["id"],"objective":"Inspect the resulting field and choose the next action"},
                {"novaGoal":self.f.view()},"fresh-next-objective",self.f.now),"Physical goal active")
        self.assertEqual(self.f.view()["id"],g["id"])
        self.assertNotIn("deferredFieldDirection",self.f.view())

    def test_defer_goal_edit_after_local_authoring_before_native_readback(self):
        self.choose(physical=True)
        observed={"novaGoal":self.f.view()}
        with self.w.lock,self.w.db:
            self.assertEqual(nova.apply(self.w,{"objective":"Consider another relevant next step"},
                observed,"new-direction",self.f.now),nova.FIELD_DIRECTION_DEFERRED)
        self.assertEqual(self.f.view()["inFlight"],self.operation)
        self.assertEqual(self.f.view()["deferredFieldDirection"]["phase"],"awaiting native field readback")
        self.ack(self.send())
        self.check("inserted")
        self.assertEqual(self.f.view()["deferredFieldDirection"]["fieldOutcome"]["status"],"inserted")

    def test_native_field_readback_blocks_same_goal_room_only_selection(self):
        # Actual rev14: local authoring completed and native field edit was
        # admitted at 6523.867 while the body was independently idle. A room
        # decision started at 6524.307, before exact field receipt 6526.643.
        # Exercise the real World.begin independent Android ownership path,
        # with a pending native material proposal and no Android device.
        import sensenova_android as hybrid
        import sensenova_manual as motor
        self.choose("form",delayed=True,physical=True)
        physical=dict(self.w.physical_work(),pending=True)
        with patch.object(self.w,"physical_work",return_value=physical):
            self.wait()
        pending=self.w.s.get("residentPendingAndroid")
        self.assertIsNotNone(pending)
        self.assertIsNone(self.w.s.get("activity"))
        self.assertTrue(pending["independentAndroid"])
        self.assertNotIn("fieldAuthor",self.f.mind)
        self.assertEqual(pending["id"],self.operation)
        self.assertIs(self.native_field_pending(),pending)
        self.assertEqual(nova._field_dependency(self.w,self.f.mind["novaGoal"]),
                         dict(operation=self.operation,phase="awaiting native field readback"))
        other=deepcopy(self.f.mind["novaGoal"]);other["id"]="unrelated-goal"
        self.assertIsNone(nova._field_dependency(self.w,other))
        observed=self.f.view()
        calls=len(self.f.calls)
        with patch.object(motor,"readiness",return_value={"eyeMatchesRoom":True}), \
             patch.object(hybrid,"capture",side_effect=AssertionError("No unrelated room selection")) as capture:
            self.assertEqual(self.f.choose("unused"),"awaiting native field readback")
            self.assertEqual(self.f.choose("unused"),"awaiting native field readback")
            capture.assert_not_called()
        self.assertEqual(len(self.f.calls),calls)
        self.assertEqual(self.f.view(),observed)
        command=self.f.pair(self.ui)
        self.assertEqual(command["id"],self.operation)
        self.assertIsNone(self.f.pair(self.ui))
        self.ack(command)
        self.check("inserted")
        self.assertIsNone(nova._field_dependency(self.w,self.f.mind["novaGoal"]))
        self.assertIsNone(self.f.pair(dict(self.ui,afterReceipt=self.operation)))
        # Release exactly this same goal once, with actual receipt context.
        # The following model is free to choose no action or any real action.
        self.assertEqual(self.f.choose("No physical input"),"yielded")
        self.assertEqual(self.f.calls[-1]["state"]["goalEpisode"]["steps"][-1]["fieldResult"],
                         dict(mode="replace",status="inserted",submitted=False))

    def test_real_editor_invalidation_still_settles_deferred_proposal(self):
        self.choose(delayed=True,physical=True)
        with self.w.lock,self.w.db:
            self.assertEqual(nova.apply(self.w,{"goal":"Consider another approach"},
                {"novaGoal":self.f.view()},"direction",self.f.now),nova.FIELD_DIRECTION_DEFERRED)
        changed=deepcopy(self.ui)
        changed["nodes"][1]["editorId"]="d"*64
        self.f.pair(changed)
        self.wait();self.check("field_changed")
        self.assertEqual(self.f.view()["deferredFieldDirection"]["fieldOutcome"]["status"],"field_changed")
        self.assertIsNone(self.f.pair(changed))

    def test_explicit_pause_leaves_no_unintended_field_write(self):
        self.choose(delayed=True)
        with self.w.lock,self.w.db:
            self.assertEqual(nova.apply(self.w,{"state":"paused"},
                {"novaGoal":self.f.view()},"explicit-stop",self.f.now),"Physical goal paused")
        self.wait()
        self.native_field_settled()
        self.assertEqual(self.f.view()["state"],"paused")
        rows=self.w.db.execute("SELECT body FROM resident_experience_events WHERE json_extract(body,'$.operation')=? ORDER BY seq",(self.operation,)).fetchall()
        receipts=[json.loads(r[0]) for r in rows if json.loads(r[0]).get("fieldResult")]
        self.assertEqual(receipts[-1]["fieldResult"]["status"],"cancelled")
        self.assertFalse(receipts[-1]["executed"])

    def test_interrupted_worker_is_not_replayed(self):
        self.choose(delayed=True)
        other = SimpleNamespace(world=self.w, epoch=1)
        with self.w.lock, self.w.db:
            self.assertFalse(resident_field.reconcile(other))
        self.wait()
        self.check("interrupted")

    def test_unproven_ack_does_not_verify(self):
        self.choose()
        self.ack(self.send(),editorOperationId="another")
        self.check("uncertain")
        self.assertIsNone(self.f.view()["latest"]["executed"])

    def test_lost_receipt_after_input_does_not_reissue(self):
        self.choose("note")
        cmd = self.send()
        self.w.ack(dict(id=cmd["id"],ok=False,uncertain=True,transportInterrupted=True),self.f.now)
        self.assertIsNone(self.f.pair(self.ui))
        self.check("uncertain")
        self.assertIsNone(self.f.pair(self.ui))


if __name__ == "__main__":
    unittest.main()
