"""Actual native selection boundary, cross-revision rejection evidence and support semantics."""
from copy import deepcopy
import json
import time
import unittest
import brain
import grasp
import resident_dream
import resident_nova as nova
import resident_progress
import resident_prompt
import resident_sensorimotor
import test_resident_nova as room
import test_sensenova_spatial as placement

class RejectedChoiceContinuity(unittest.TestCase):
    def setUp(self):
        f=self.fixture=room.GoalLoop();f.setUp();self.addCleanup(f.doCleanups)
        self.eye=f.eye;self.svc=f.s
        self.box=placement.RegisteredPlacement.box.__get__(self)
        self.provider=placement.RegisteredPlacement.provider.__get__(self)

    def test_actual_native_rejections_survive_rephrasing_yield_and_restart(self):
        f=self.fixture;f.edit(goal="Store the brush on a clear surface")
        goals=[]
        for i in range(5):
            goals.append(f.view()["id"])
            bad,calls=self.provider("brush","vanity",(.32,-1.97))
            self.assertEqual(nova.step(f.s,bad),"placement not executed")
            self.assertIsNone(f.w.s.get("activity"))
            progress=f.view()
            self.assertEqual(progress["selectionMethod"]["attempts"],i+1)
            self.assertEqual(progress["selectionMethod"]["statuses"],{"not-started":i+1})
            self.assertNotIn("method",progress)
            failed=progress["lastRejectedChoice"]
            self.assertFalse(failed["executed"]);self.assertNotIn("operation",failed)
            self.assertIn("collide",failed["placementFeedback"]["reason"])
            if i:
                self.assertEqual(calls[-1]["state"]["delegation"]["selectionMethod"]["attempts"],i)
                self.assertFalse(calls[-1]["state"]["delegation"]["lastRejectedChoice"]["executed"])
            if i<4:f.edit(goal="Find another clear place "+str(i),change="replace")
        self.assertEqual(len(set(goals)),5);self.assertTrue(f.view()["selectionMethod"]["spansGoals"])
        f.provider=room.Provider(None);self.assertEqual(f.step(),"yielded")
        self.assertEqual(f.view()["selectionMethod"]["attempts"],5)
        self.assertFalse(f.view()["lastRejectedChoice"]["executed"])
        f.edit(state="active");f.w.db.close();f.open_room();self.svc=f.s;self.eye=f.eye
        same=f.view();self.assertEqual(same["selectionMethod"]["attempts"],5)
        self.assertTrue(same["selectionMethod"]["spansGoals"])
        # The next genuine valid placement remains an option; the evidence
        # does not terminate, schedule a retry or bypass native checks.
        good,calls=self.provider("brush","floor",(.817,1.113),yaw=.32)
        self.assertEqual(nova.step(f.s,good),"started")
        self.assertEqual(calls[-1]["state"]["delegation"]["selectionMethod"]["attempts"],5)
        self.assertEqual(f.view()["state"],"active")

    def test_existing_recent_rejections_remain_evidence_without_claiming_full_history(self):
        mind={"novaGoal":{"id":"existing","recent":[
            dict(action="grasp",target="basket",executed=False,status="not-started",at=1,observation="occupied hand"),
            dict(status="no-action-selected",executed=False,at=2)]}}
        original=deepcopy(mind);proof=resident_progress.view(mind)
        self.assertEqual(mind,original);self.assertNotIn("method",proof)
        self.assertEqual(proof["selectionMethod"]["attempts"],1)
        self.assertIn("Surviving recent",proof["selectionMethod"]["priorCoverage"])
        self.assertEqual(proof["lastRejectedChoice"]["observation"],"occupied hand")
        resident_progress.record_selection(mind,dict(goalId="new",action="grasp",target="basket",
            executed=False,status="not-started",at=3,observation="clearance"))
        proof=resident_progress.view(mind)
        self.assertEqual(proof["selectionMethod"]["attempts"],2)
        self.assertTrue(proof["selectionMethod"]["spansGoals"])

    def test_every_waking_lane_and_sleep_review_get_rejected_evidence_without_actions(self):
        f=self.fixture;f.edit(goal="Move an object")
        now=time.time();g=f.w.s["residentMind"]["novaGoal"]
        with f.w.lock,f.w.db:
            nova._notice(f.w,g,dict(goalId=g["id"],goalRevision=g["revision"],thoughtId="fixture"),
                "Not executed: approach clearance",now,dict(action="grasp",target="brush"))
        for lane in ("quick","reflect","critical","deep"):
            obs=f.w.observe(now);obs.update(thinkingDepth=lane,sensorimotorRouting={"mode":"sensenova"},
                  resourceBudget={"capacity":32768})
            brain.resident_learning_context(f.w,obs,"",lane)
            body,guide,context,content=brain.resident_payload({},obs,None,None,None,"local",f.s)
            body,_=brain.resident_wire(body,guide,resident_prompt.project(context,4096),content)
            raw=body["messages"][-1]["content"]
            view=json.loads(raw if isinstance(raw,str) else raw[0]["text"])["novaGoal"]
            self.assertEqual(view["selectionMethod"]["attempts"],1)
            self.assertFalse(view["lastRejectedChoice"]["executed"])
            self.assertIn("not that an object is hovering",guide)
        sleep=resident_dream.nova_context(f.w)
        self.assertEqual(sleep["selectionMethod"]["attempts"],1)
        self.assertFalse(sleep["physicalAvailable"]);self.assertIn("retrospective",sleep["meaning"])
        self.assertIsNone(f.w.s.get("activity"))

    def test_owner_literal_prompt_preserved_and_live_capabilities_supplied(self):
        import resident_interface
        f=self.fixture
        literal="Owner-authored personality and priorities. {{#deep}}Reflect privately.{{/deep}}"
        resident_interface.save_system_prompt(f.root,literal)
        f.edit(goal="Observe the room")
        obs=f.w.observe(time.time())
        obs.update(thinkingDepth="deep",sensorimotorRouting={"mode":"sensenova"},resourceBudget={"capacity":32768})
        brain.resident_learning_context(f.w,obs,"","deep")
        body,guide,ctx,content=brain.resident_payload({},obs,None,None,None,"local",f.s)
        body,_=brain.resident_wire(body,guide,resident_prompt.project(ctx,4096),content)
        raw=body["messages"][-1]["content"]
        observed=json.loads(raw if isinstance(raw,str) else raw[0]["text"])
        self.assertIn("Omit novaGoal",observed["sensorimotorRouting"]["guidance"])
        self.assertIn("not that an object is hovering",observed["sensorimotorRouting"]["guidance"])
        self.assertIn("Owner-authored personality and priorities",guide)
        self.assertEqual(resident_interface.read_system_prompt(f.root,""),literal)

    def test_unknown_support_is_not_physical_motion_or_contact(self):
        f=self.fixture;w=f.w
        # Arbitrary static neutral fixture outside a furniture support; no
        # real resident or media are touched. Independent geometric result.
        w.s.setdefault("objects",{})["brush"]=[2.45,0.83,2.22,0.]
        obs=w.observe(time.time())
        item=obs["placement"]["brush"]
        self.assertEqual(item["on"],"unresolved");self.assertFalse(item["supportClassified"])
        for mode in ("direct","sensenova"):
            text=resident_sensorimotor.guidance({"mode":mode})
            self.assertIn("not that an object is hovering",text)
            self.assertIn("contact receipts",text)
        f.edit(goal="Observe the room");f.provider=room.Provider(None)
        self.assertEqual(f.step(),"yielded")
        meaning=f.provider.calls[-1]["state"]["supportEvidenceMeaning"]
        self.assertIn("not evidence of hovering",meaning)
        self.assertIsNone(w.s.get("activity"))

    def test_measured_previous_contact_is_not_relabelled_as_success(self):
        row=dict(action="grasp_fabric",target="quilt",status="operation-failed",executed=True,
                 confidence="observed failure",effect="unchanged",
                 physical={"movement":"attempted"},fabricContact={"closest":{"padToClothMm":23.9}})
        proof=nova._feedback([row])[0]
        self.assertEqual(proof["fabricContact"]["closest"]["padToClothMm"],23.9)
        self.assertTrue(proof["executed"]);self.assertEqual(proof["status"],"operation-failed")
        self.assertEqual(proof["physical"],{"movement":"attempted"})
