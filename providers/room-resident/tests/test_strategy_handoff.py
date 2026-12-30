from copy import deepcopy
import time
import unittest
from unittest.mock import patch

import resident_nova as nova
import resident_reconcile as reconcile
import resident_progress
import test_resident_nova as room


class StrategyHandoff(unittest.TestCase):
    def setUp(self):
        self.f=room.GoalLoop()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.w=self.f.w
        self.w.inbox("Find a useful object", "strategy-owner", time.time())
        self.f.edit(goal="Look around the room")
        self.g=self.w.s["residentMind"]["novaGoal"]

    def snapshot(self):
        return dict(novaGoal=deepcopy(self.f.view()),
                    roomTurns=deepcopy(self.w.observe(time.time())["roomTurns"]))

    def submit(self,obs,edit,intention=None):
        with self.w.lock,self.w.db:
            result=nova.apply(self.w,edit,obs,"strategic-thought",time.time(),intention)
            self.w.persist()
            return result

    def current(self):
        return self.w.s["residentMind"]["novaGoal"]

    def test_new_outcome_rebases_same_authority_without_another_inference(self):
        old=self.snapshot();ident=self.g["id"]
        self.assertEqual(self.f.step(),"started")
        op=self.f.finish()
        new=dict(goal="Find a practical place to inspect the atlas",objective="Inspect the bookshelf",state="active")
        proposal=dict(operation=dict(action="delegate",delegation=new))
        self.assertIsNone(reconcile.changed(old,proposal,self.w))
        self.assertEqual(self.submit(old,new),"Physical goal active")
        g=self.current()
        self.assertEqual(g["id"],ident)
        self.assertEqual(g["revision"],old["novaGoal"]["revision"]+1)
        self.assertEqual(g["outcomes"],1)
        self.assertEqual(g["recent"][-1]["operation"],op)
        self.assertEqual(g["strategyHandoff"]["observedThrough"],0)
        self.assertEqual(g["strategyHandoff"]["admittedThrough"],1)
        ep=nova._episode(g,nova._results(self.w.s["residentMind"]),resident_progress.view(self.w.s["residentMind"]))
        self.assertEqual(ep["steps"][-1]["goalRevision"],old["novaGoal"]["revision"])
        self.assertIn("strategyHandoff",ep)
        self.assertIsNone(self.w.s["activity"])

    def test_deferred_native_strategy_waits_for_exact_receipt_and_settles_without_model(self):
        old=self.snapshot();ident=self.g["id"]
        self.assertEqual(self.f.step(),"started")
        op=self.w.s["activity"]["id"]
        edit=dict(goal="Inspect the shelf",objective="Look for the atlas")
        self.assertEqual(self.submit(old,edit),nova.STRATEGY_DIRECTION_DEFERRED)
        self.assertEqual(self.current()["id"],ident)
        self.assertEqual(self.current()["deferredStrategyDirection"]["dependencyOperations"],[op])
        self.assertEqual(self.w.s["activity"]["id"],op)
        public=self.f.view()["deferredStrategyDirection"]
        self.assertNotIn("snapshot",public)
        self.assertNotIn("edit",public)
        calls=len(self.f.provider.calls)
        self.assertEqual(self.f.step(),"awaiting current native strategy dependency")
        self.assertEqual(len(self.f.provider.calls),calls)
        self.f.finish()
        self.assertEqual(self.f.step(),"strategy handoff settled")
        self.assertEqual(len(self.f.provider.calls),calls)
        self.assertEqual(self.current()["id"],ident)
        self.assertEqual(self.current()["goal"],edit["goal"])
        self.assertEqual(self.current()["recent"][-1]["operation"],op)
        self.assertNotIn("deferredStrategyDirection",self.current())
        self.assertIsNone(self.w.s["activity"])

    def test_new_owner_turn_invalidates_deferred_direction_without_native_cancel(self):
        old=self.snapshot()
        self.assertEqual(self.f.step(),"started")
        op=self.w.s["activity"]["id"]
        self.assertEqual(self.submit(old,dict(goal="A different approach")),nova.STRATEGY_DIRECTION_DEFERRED)
        self.w.inbox("Change the task", "strategy-new-owner", time.time())
        self.assertEqual(self.w.s["activity"]["id"],op)
        self.f.finish()
        self.assertEqual(self.f.step(),"strategy handoff settled")
        self.assertEqual(self.current()["goal"],"Look around the room")
        self.assertNotIn("deferredStrategyDirection",self.current())
        self.assertEqual(self.current()["recent"][-1]["operation"],op)

    def test_changed_goal_edits_and_owner_turns_still_prevent_stale_adoption(self):
        old=self.snapshot()
        self.f.step();self.f.finish()
        self.w.inbox("A newer owner direction", "strategy-newer", time.time())
        self.assertFalse(nova.strategic_direction_current(self.w,old,{"goal":"New method"}))
        self.assertIn("progress changed",self.submit(old,{"goal":"New method"}))
        self.assertEqual(self.current()["goal"],"Look around the room")
        self.f.edit(guidance="New guidance")
        self.assertIn("superseded",self.submit(old,{"goal":"Old proposal"}))

    def test_exact_accepted_input_waits_for_its_correlated_observation(self):
        old=self.snapshot();g=self.current()
        row=dict(operation="phone1",goalId=g["id"],goalRevision=g["revision"],editVersion=g["editVersion"],
                 action="phone",target="swipe",status="input-accepted",confidence="input accepted",
                 executed=True,effect="unknown")
        nova._record(g,row)
        self.w.device.action_evidence.current=dict(operation="phone1",target="swipe",
                status="input accepted; effect pending",receiptAt=time.time(),before={})
        self.assertEqual(self.submit(old,dict(goal="Inspect another surface")),nova.STRATEGY_DIRECTION_DEFERRED)
        self.assertEqual(g["deferredStrategyDirection"]["dependencyOperations"],["phone1"])
        snapshot=dict(meta={},ui=False,androidAvailability={},lastInput=self.w.device.action_evidence.current)
        with patch.object(nova,"_current_android_snapshot",return_value=snapshot):
            self.assertEqual(self.f.step(),"awaiting current Android observation")
        self.assertEqual(self.current()["goal"],"Look around the room")
        snapshot["ui"]=True
        with patch.object(nova,"_current_android_snapshot",return_value=snapshot):
            self.assertEqual(self.f.step(),"strategy handoff settled")
        self.assertEqual(self.current()["goal"],"Inspect another surface")
        self.assertEqual(self.current()["id"],g["id"])
        self.assertEqual(self.current()["recent"][-1]["effect"],"unknown")
        self.assertEqual(len(self.f.provider.calls),0)

    def test_field_dependency_without_original_authority_keeps_advisory_semantics(self):
        old=self.snapshot();old.pop("roomTurns")
        with patch.object(nova,"field_direction_dependency",return_value=dict(operation="field1",phase="awaiting authorship")):
            self.assertEqual(self.submit(old,dict(goal="New approach")),nova.FIELD_DIRECTION_DEFERRED)
        self.assertEqual(self.current()["deferredFieldDirection"]["dependencyOperation"],"field1")
        self.assertNotIn("deferredStrategyDirection",self.current())


if __name__=="__main__":
    unittest.main()
