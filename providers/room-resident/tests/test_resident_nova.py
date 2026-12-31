"""Offline resident pipeline, real native simulation and scripted provider responses."""
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image
import brain
import resident_nova as nova
import resident_experience as history
import resident_interface
import resident_spatial
import resident_reset
import test_sensenova_spatial as placement
from world import World


class Provider:
    def __init__(self, action="walk", focus="point_1"):
        self.action, self.focus = action, focus
        self.calls = []

    def predict(self, body):
        self.calls.append(body)
        answers = {}
        for key, q in body["questions"].items():
            options = q["criteria"]
            if key.startswith("focus_"):
                choice = self.focus
            elif "native physical action" in q["instructions"]:
                prefix = self.action + ":" if self.action else "No applicable"
                choice = next(i for i, v in options.items() if v.startswith(prefix))
            else:
                choice = next(iter(options))
            answers[key] = {"choice": choice}
        return {"answers": answers}


class GoalLoop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root/"room.sqlite"
        self.open_room()

    def open_room(self):
        self.w = World(self.path, time.time(), portrait=True, silk=True)
        self.w.autonomous_resident = True
        self.addCleanup(self.w.db.close)
        eye = io.BytesIO()
        Image.new("RGB", (360, 640), "gray").save(eye, "JPEG")
        self.s = SimpleNamespace(world=self.w, data=self.root, brain={}, stop=threading.Event(),
                                 epoch=5, fabric=[], eye=eye.getvalue(), eye_at=time.time(),
                                 eye_revision=self.w.s["roomRevision"], display=lambda now:None)
        self.eye = self.s.eye
        self.svc = self.s
        self.provider = Provider()

    def view(self, now=None):
        return nova.view(self.w.s["residentMind"], now or time.time())

    def edit(self, snapshot=None, **update):
        mind = self.w.s.setdefault("residentMind", {})
        if snapshot is None:
            snapshot = nova.view(mind, time.time())
        with self.w.lock, self.w.db:
            result = nova.apply(self.w, update, {"novaGoal":snapshot}, "thinking", time.time())
            self.w.persist()
            return result

    def finish(self):
        a = self.w.s["activity"]
        self.w.tick(a["start"]+a["duration"]+1)
        self.assertIsNone(self.w.s["activity"])
        self.s.eye_revision = self.w.s["roomRevision"]
        self.s.eye_at = time.time()
        return a["id"]

    def step(self):
        return nova.step(self.s, self.provider)

    def test_delegated_passive_wait_keeps_physical_revision(self):
        self.edit(goal="Wait for the existing task")
        self.provider = Provider("wait")
        revision = self.w.s["roomRevision"]
        self.assertEqual(self.step(), "started")
        self.assertEqual(self.w.s["activity"]["action"], "wait")
        self.assertTrue(self.w.s["activity"].get("novaOrigin"))
        self.finish()
        self.assertEqual(self.w.s["roomRevision"], revision)

    def test_uninterrupted_steps_periodic_review_and_chart_feedback(self):
        self.w.inbox("private chat not for the worker", "private-inbox",time.time())
        self.edit(goal="Look around", expectedEffect="Local prediction", reviewEvery=2)
        self.assertEqual(self.step(), "started")
        first = self.finish()
        self.assertNotIn("review", self.view())
        self.assertEqual(self.step(), "started")
        second = self.finish()
        packet = self.view()
        self.assertEqual([r["operation"] for r in packet["review"]["results"]], [first,second])
        self.assertIn("attentionEventId", packet)
        self.assertIn("changes",packet["review"]["results"][0])
        # No response is needed before a third operation. Delayed review of
        # the first two cannot consume the third.
        self.assertEqual(self.step(), "started")
        third = self.finish()
        self.assertIn("recalledPhysicalEvidence", self.provider.calls[-1]["state"])
        self.assertEqual(self.s.epoch, 5)
        self.assertIsNone(self.edit(packet))
        self.assertEqual(self.view()["latest"]["operation"], third)
        elapsed = self.view(time.time()+65)
        self.assertEqual(elapsed["review"]["newOutcomes"], 1)
        self.assertEqual(elapsed["state"], "active")
        for call in self.provider.calls:
            wire = json.dumps(call)
            self.assertNotIn("private chat",wire)
            self.assertNotIn("Local prediction",wire)
            self.assertNotIn("Owner command:",wire)
            self.assertNotIn("android",call["state"])
        groups = history.paired_review(self.w.db,0,100000)["events"]
        pairs = [g["records"] for g in groups if g["reference"]=="operation:"+first]
        self.assertEqual([r["kind"] for r in pairs[0]],["decision and dispatch result","action result"])
        self.assertEqual(pairs[0][0]["expectedEffect"],"Local prediction")
        self.assertEqual(pairs[0][1]["goalId"],packet["id"])

    def test_no_invention_on_yield_and_explicit_resume(self):
        self.edit(goal="Find a comfortable position")
        self.provider = Provider(None)
        self.assertEqual(self.step(),"yielded")
        self.assertEqual(self.step(),"idle")
        self.assertIsNone(self.w.s["activity"])
        self.assertIn("unverified",self.view()["review"]["results"][0]["observation"])
        self.edit(state="active")
        self.provider = Provider()
        self.assertEqual(self.step(),"started")

    def test_concurrent_retarget_during_inference_with_free_world_lock(self):
        self.edit(goal="Look around")
        old = self.view()
        sent = threading.Event()
        original = self.provider.predict
        def delayed(body):
            def change():
                self.edit(goal="Look somewhere else")
                sent.set()
            t = threading.Thread(target=change)
            t.start()
            self.assertTrue(sent.wait(2))
            t.join()
            return original(body)
        self.provider.predict = delayed
        self.assertEqual(self.step(),"superseded")
        self.assertIsNone(self.w.s["activity"])
        self.assertIn("superseded",self.edit(old,state="ended"))
        self.assertEqual(self.view()["goal"],"Look somewhere else")
        self.assertEqual(len(self.provider.calls),1)

    def test_revised_goal_does_not_inherit_old_motion_after_restart(self):
        self.edit(goal="Look around")
        self.assertEqual(self.step(),"started")
        old = self.view()
        self.edit(goal="Explore another idea")
        self.w.db.close()
        self.open_room()
        self.assertEqual(self.step(),"body busy")
        op = self.finish()
        self.assertEqual(self.view()["outcomes"],0)
        group = next(g for g in history.paired_review(self.w.db,0,100000)["events"]
                     if g["reference"]=="operation:"+op)
        self.assertEqual(group["records"][-1]["goalId"],old["id"])
        self.assertNotEqual(old["id"],self.view()["id"])

    def test_pause_stop_busy_and_stale_eye(self):
        self.assertEqual(self.step(),"idle")
        self.edit(goal="Move somewhere")
        self.w.pause(True,time.time())
        self.assertEqual(self.step(),"idle")
        self.w.pause(False,time.time())
        self.s.eye_revision="stale"
        self.assertEqual(self.step(),"awaiting matching eye")
        self.s.eye_revision=self.w.s["roomRevision"]
        self.edit(state="paused")
        self.assertEqual(self.step(),"idle")
        self.edit(state="active")
        self.assertEqual(self.provider.calls,[])
        self.assertEqual(self.step(),"started")
        self.assertEqual(self.step(),"body busy")
        self.edit(state="ended")
        self.finish()
        self.assertEqual(self.step(),"idle")
        self.assertEqual(self.view()["outcomes"],1)

    def test_no_worker_creation_or_spending_when_session_unavailable(self):
        self.edit(goal="Explore the room")
        with patch("remote_sensenova.status",return_value=[dict(status="paused")]), \
                patch("remote_sensenova.RemoteDecisionProvider") as provider:
            self.assertEqual(nova.step(self.s),"awaiting ready SenseNova")
            provider.assert_not_called()
        self.assertFalse(self.w.s.get("activity"))
        self.assertEqual(self.view()["state"],"active")

    def test_real_native_rejected_placement_recovers_from_feedback(self):
        self.edit(goal="Move the brush",reviewEvery=1)
        self.box=placement.RegisteredPlacement.box.__get__(self)
        fake=placement.RegisteredPlacement.provider.__get__(self)
        bad,calls=fake("brush","vanity",(.32,-1.97))
        self.assertEqual(nova.step(self.s,bad),"placement not executed")
        report=self.view()["review"]["results"][0]
        self.assertIn("collide",report["placementFeedback"]["reason"])
        self.assertIsNone(self.w.s["activity"])
        good,follow=fake("brush","floor",(.817,1.113),yaw=.32)
        self.assertEqual(nova.step(self.s,good),"started")
        self.assertEqual(follow[0]["state"]["previousPhysicalEffects"][0]["placementFeedback"],report["placementFeedback"])
        self.assertNotIn("Owner command:",json.dumps(follow))
        self.finish()
        final=self.view()["review"]["results"][-1]
        self.assertEqual(final["confidence"],"observed")
        self.assertAlmostEqual(final["changes"]["objects"]["after"]["brush"]["pose"][0],.817,places=5)

    def test_unknown_selection_never_turns_into_motion(self):
        self.edit(goal="Look around")
        with patch.object(self.provider,"predict",return_value={"answers":{"choice_0":{"choice":"bogus"}}}):
            self.assertEqual(self.step(), "selection not executed")
        self.assertEqual(self.view()["latest"]["status"], "not-started")
        self.assertFalse(self.view()["latest"]["executed"])
        self.assertIsNone(self.w.s["activity"])

    def test_failure_is_visible_and_worker_recovers_without_a_new_goal(self):
        self.edit(goal="Look around", reviewEvery=1)
        bad = SimpleNamespace(predict=lambda payload: (_ for _ in ()).throw(OSError("private transport data")))
        with patch.object(nova, "ready_provider", side_effect=[bad, self.provider]):
            # Drive two ticks without waiting for the real backoff interval.
            with patch.object(self.s.stop, "wait", side_effect=[False, False, True]):
                nova._run(self.s)
        packet=self.view()
        self.assertIn("OSError",packet["review"]["results"][0]["observation"])
        self.assertNotIn("private transport data",json.dumps(packet))
        self.assertEqual(packet["inFlight"],self.w.s["activity"]["id"])
        self.finish()

    def test_provider_input_rejection_dedups_fault_without_fabricating_choice(self):
        from sensenova_media import ProviderInputRejected
        self.edit(goal="Observe current environment")
        before=self.view()
        fault=ProviderInputRejected("a"*32,{"assets":[{"dimensions":[720,1600]}]})
        with patch.object(nova,"step",side_effect=[fault,fault]),patch.object(self.s.stop,"wait",side_effect=[False,False,True]) as wait:
            nova._run(self.s)
        result=self.view()
        self.assertEqual(result["id"],before["id"]);self.assertEqual(result["state"],"active")
        self.assertFalse(result["latest"]["executed"])
        self.assertIn("rejected",result["latest"]["observation"])
        self.assertEqual(self.s.brain["physicalWorker"],"provider input rejected")
        self.assertEqual([x.args[0] for x in wait.call_args_list],[0.,1.,2.])
        self.assertIsNone(self.w.s["activity"])

    def test_linked_knowledge_is_live_local_and_separate_from_motor_payload(self):
        self.edit(goal="Look around")
        self.step()
        op=self.finish()
        db=self.w.db
        seq=db.execute("SELECT max(seq) FROM "+history.TABLE+" WHERE json_extract(body,'$.operation')=?",(op,)).fetchone()[0]
        note=db.execute("INSERT INTO vault_notes(title,kind,body,stamp) VALUES('Private memory','skill','local details',1)").lastrowid
        db.execute("INSERT INTO resident_experience_skill_links VALUES(?,?)",(note,seq))
        def linked():
            v=resident_spatial.view(db,self.w.s["residentMind"],"walk")
            resident_spatial.attach_knowledge(db,v,1000)
            return [k for region in v["regions"] for k in region.get("linkedKnowledge",[])]
        self.assertEqual(linked()[0]["reference"],"memory:"+str(note))
        db.execute("UPDATE vault_notes SET title='Edited title' WHERE id=?",(note,))
        self.assertEqual(linked()[0]["title"],"Edited title")
        self.step()
        self.assertNotIn("Edited title",json.dumps(self.provider.calls))
        db.execute("UPDATE vault_notes SET archived=1 WHERE id=?",(note,))
        self.assertEqual(linked(),[])

    def test_schema_optional_and_oversize_review_remains_retrievable(self):
        self.edit(goal="Look around",reviewEvery=1)
        self.assertEqual(self.step(),"started")
        op = self.finish()
        obs=self.w.observe(time.time())
        brain.resident_learning_context(self.w,obs,"","quick")
        schema=resident_interface.schema({"think":[]},obs)
        self.assertEqual(schema["required"],["operation"])
        self.assertTrue({"novaGoal","attention"} <= schema["properties"].keys())
        import resident_continuity
        ctx=brain.resident_context(obs)
        self.assertIn("review",ctx["novaGoal"])
        self.assertTrue(ctx["spatialAttention"]["regions"])
        self.assertGreater(resident_continuity.omit_details(ctx,10**6),0)
        self.assertEqual(ctx["novaGoal"]["review"]["results"][0]["contextLookupId"],"operation:"+op)
        self.assertTrue(self.w.query_context("operation:"+op)["record"])

    def test_real_brain_loop_releases_goal_and_keeps_working_while_remote_thinks(self):
        sent,release,continued = threading.Event(),threading.Event(),threading.Event()
        old = self.provider.predict
        def delayed(body):
            sent.set()
            release.wait(4)
            return old(body)
        self.provider.predict=delayed
        def choose(config,metadata,**cb):
            bundle=cb["refresh"]()
            cb["on_dispatch"](bundle)
            if not bundle["observation"]["novaGoal"].get("goal"):
                return dict(action="think",novaGoal={"goal":"Enjoy the room"},attention={"topic":"shape"})
            if sent.is_set():
                continued.set()
            return dict(action="think")
        with patch.object(brain,"resident_parallel_capacity",return_value=1), \
             patch.object(brain,"choose",side_effect=choose),patch.object(nova,"ready_provider",return_value=self.provider):
            t=threading.Thread(target=brain.loop,args=(self.s,),daemon=True)
            t.start()
            try:
                self.assertTrue(continued.wait(5),self.s.brain)
                self.assertTrue(self.s.resident_motor_worker.is_alive())
                self.assertEqual(self.w.s["residentMind"]["spatialAttention"]["topic"],"shape")
                self.edit(state="ended")
            finally:
                release.set()
                self.s.stop.set()
                t.join(3)
                if hasattr(self.s,"resident_motor_worker"):self.s.resident_motor_worker.join(3)
        self.assertIsNone(self.w.s["activity"])
        self.w.db.close()
        resident_reset.clear_history(self.root,["thoughts"])
        self.open_room()
        self.assertNotIn("novaGoal",self.w.s.get("residentMind",{}))
        self.assertNotIn("spatialAttention",self.w.s.get("residentMind",{}))

