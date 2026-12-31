"""Offline paired handset and world, using the native receipt paths."""
import io
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image
import resident_nova as nova
import resident_working_memory
import sensenova_android as android
from world import World


class Delegation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = 100.
        for module in (nova, android):
            clock = patch.object(module, "time", SimpleNamespace(time=lambda:self.now))
            clock.start()
            self.addCleanup(clock.stop)
        self.w = World(Path(tmp.name)/"room.sqlite", self.now, portrait=True, silk=True)
        self.addCleanup(self.w.db.close)
        self.w.autonomous_resident = True
        self.w.s["phoneHeld"] = True
        self.w.device.attach("isolated-handset")
        self.mind = self.w.s.setdefault("residentMind", {})
        screen = io.BytesIO()
        Image.new("RGB", (240, 320), "gray").save(screen, "JPEG")
        self.s = SimpleNamespace(world=self.w, data=Path(tmp.name), epoch=0, stop=threading.Event(),
                                 brain={}, screen=screen.getvalue(), eye=None)
        self.ui = dict(device="play", package="org.sample.reader", apps=["org.sample.reader"],
                       catalog=["org.sample.puzzle"], internet=True, physical=False, sensitive=False,
                       view="a"*64, surface="c"*64, blocked="", bridgeInstance="isolated-handset",
                       nodes=[dict(label="Explore", clickable=True, x=250, y=350, bounds=[50, 150, 450, 550])])
        self.pair(self.ui)
        self.calls = []

    def pair(self, ui):
        self.now += 1
        now = self.now
        out = self.w.handset(ui, now)
        self.s.screen_at = now
        self.s.screen_view = ui["view"]
        android.observe(self.s, now, ui)
        return out["command"]

    def view(self):
        return nova.view(self.mind, self.now, None, self.w.device.action_evidence.context(self.w.s.get("activity")))

    def delegate(self, goal, intention=None):
        with self.w.lock, self.w.db:
            nova.apply(self.w, {"goal":goal}, {"novaGoal":self.view()}, "thought", self.now, intention)
            self.w.persist()

    def choose(self, prefix=None, *, choice_id=None):
        def predict(payload):
            self.calls.append(payload)
            answers = {}
            for key, question in payload["questions"].items():
                criteria = question["criteria"]
                choice = choice_id if choice_id is not None else next(k for k,v in criteria.items() if v.startswith(prefix))
                self.assertIn(choice, criteria)
                answers[key] = dict(choice=choice)
            return {"answers":answers}
        return nova.step(self.s, SimpleNamespace(predict=predict))

    def test_android_without_room_eye_then_receipt_change_and_yield(self):
        self.delegate("Explore the puzzle collection")
        self.assertEqual(self.choose("tap #"), "started")
        body = self.calls[-1]
        self.assertNotIn("Owner goal", json.dumps(body))
        inventory = body["state"]["android"]["inventory"]
        self.assertEqual(inventory["launcherMatches"], [])
        self.assertEqual(inventory["installerMatches"], ["org.sample.puzzle"])
        self.assertEqual(self.view()["pendingOperation"]["parameters"], {"x":250, "y":350})
        cmd = self.pair(self.ui)
        self.assertEqual(cmd["input"], {"x":250, "y":350})
        self.now += 1
        self.w.ack({"id":cmd["id"], "ok":True}, self.now)
        accepted = self.view()["latest"]
        self.assertTrue(accepted["executed"])
        self.assertEqual(accepted["status"], "input-accepted")
        self.assertEqual(accepted["effect"], "unknown")
        self.assertEqual(accepted["goalOutcome"], "unverified")
        # No re-use of a frame which predates input confirmation.
        self.assertIn("awaiting", self.choose("tap #"))
        self.assertEqual(len(self.calls), 1)
        changed = dict(self.ui, view="b"*64, nodes=[dict(label="Collections", x=500, y=760, clickable=True)])
        self.assertIsNone(self.pair(dict(changed, afterReceipt="different")))
        self.assertEqual(self.view()["latest"]["effect"], "unknown")
        self.assertIsNone(self.pair(dict(changed, afterReceipt=cmd["id"])))
        self.assertEqual(self.view()["latest"]["effect"], "post-input change observed")
        self.assertEqual(self.choose("No physical input"), "yielded")
        prior = self.calls[-1]["state"]["goalEpisode"]["steps"][-1]
        self.assertEqual(prior["parameters"], cmd["input"])
        self.assertIn("labels", prior["device"]["changed"])
        results = self.view()["review"]["results"]
        self.assertEqual([r["status"] for r in results], ["input-accepted", "no-action-selected"])
        self.assertFalse(results[-1]["executed"])
        self.assertEqual(self.choose("tap #"), "idle")
        self.assertEqual(len(self.calls), 2)

    def test_native_back_waits_for_own_receipt_and_correlated_observation(self):
        # Actual rev15: Back admitted 7612.367, Room-only decision 7614.034,
        # native receipt 7616.017, paired changed screen 7616.426. Reproduce
        # independent pending phone with idle body and available Room eye.
        import sensenova_android as hybrid
        import sensenova_manual as motor
        self.delegate("Return to the previous screen")
        physical=dict(self.w.physical_work(),pending=True)
        with patch.object(self.w,"physical_work",return_value=physical):
            self.assertEqual(self.choose("Android Back"),"started")
        pending=self.w.s.get("residentPendingAndroid")
        self.assertIsNone(self.w.s.get("activity"))
        self.assertTrue(pending["independentAndroid"])
        operation=pending["id"]
        g=self.mind["novaGoal"]
        self.assertEqual(nova._owned_native_android(self.w,g),
                         dict(operation=operation,phase="awaiting native Android receipt"))
        self.assertIsNone(nova._owned_native_android(self.w,dict(g,id="different-goal")))
        self.assertIsNone(nova._owned_native_android(self.w,dict(g,editVersion=g["editVersion"]+1)))
        observed=self.view()
        with patch.object(motor,"readiness",return_value={"eyeMatchesRoom":True}), \
             patch.object(hybrid,"capture",side_effect=AssertionError("No unrelated Room selection")) as capture:
            self.assertEqual(self.choose("unused"),"awaiting native Android receipt")
            capture.assert_not_called()
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.view(),observed)
        command=self.pair(self.ui)
        self.assertEqual(command["id"],operation)
        self.assertEqual(command["target"],"back")
        self.now+=1
        self.w.ack(dict(id=operation,ok=True),self.now)
        self.assertIsNone(nova._owned_native_android(self.w,g))
        self.assertEqual(self.view()["latest"]["status"],"input-accepted")
        self.assertEqual(self.view()["latest"]["editVersion"],g["editVersion"])
        actual_receipt=hybrid._input_feedback(self.w)
        self.assertEqual(actual_receipt["operation"],operation)
        self.assertEqual(actual_receipt["status"],"input accepted; effect pending")
        # Current Android observation is unpaired; a real Room capability may
        # exist. Use the authentic action evidence and no invented pixels.
        def mixed(*args, **kwargs):
            return dict(room={"telemetry":{}},meta=hybrid.readiness(self.s,self.now),
                        lastInput=hybrid._input_feedback(self.w),residentGoal=True,
                        androidAvailability={"postInputReady":False,"protected":False})
        with patch.object(motor,"readiness",return_value={"eyeMatchesRoom":True}), \
             patch.object(motor,"recall"),patch.object(hybrid,"capture",side_effect=mixed), \
             patch.object(hybrid,"select",side_effect=AssertionError("No selection before actual observation")):
            self.assertEqual(self.choose("unused"),"awaiting current Android observation")
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.view()["state"],"active")
        self.assertEqual(self.view()["outcomes"],1)
        changed=dict(self.ui,view="b"*64,nodes=[dict(label="Previous page",x=250,y=350,clickable=True)])
        self.assertIsNone(self.pair(dict(changed,afterReceipt=operation)))
        self.assertEqual(self.choose("No physical input"),"yielded")
        self.assertIn("labels",self.calls[-1]["state"]["goalEpisode"]["steps"][-1]["device"]["changed"])

    def test_empty_android_failure_stays_a_failure(self):
        self.delegate("Inspect the catalog")
        self.assertEqual(self.choose("tap #"), "started")
        command=self.pair(self.ui)
        self.w.ack(dict(id=command["id"], ok=False, error=""), self.now+1)
        view=self.view()
        self.assertEqual(view["latest"]["status"], "operation-failed")
        self.assertIn("reported failure",view["lastAttempt"])
        episode=nova._episode(self.mind["novaGoal"],[view["latest"]],{})
        self.assertIn("reported failure",episode["summary"]["lastDispatch"])
        self.assertEqual(view["recentDelivery"]["inputAccepted"],0)
        self.assertFalse(self.w.s["lastOutcome"]["ok"])

    def test_no_measured_change_cannot_be_a_completed_physical_effect(self):
        self.delegate("Move to the vanity")
        goal=self.mind["novaGoal"]
        activity=dict(id="still",action="walk",target="vanity",novaOrigin=dict(goalId=goal["id"],goalRevision=goal["revision"]))
        event=dict(kind="action result",action="walk",operation="still",at=self.now,
                   observation="Arrived",confidence="observed",worldBefore={"x":1,"energy":1},
                   worldAfter={"x":1,"energy":.99})
        nova.completed(self.w,activity,event)
        result=self.view()["latest"]
        self.assertEqual(result["status"],"no-change-observed")
        self.assertEqual(result["effect"],"unchanged")
        self.assertNotIn("Arrived",result["observation"])
        self.assertEqual(result["goalOutcome"],"unverified")

    def test_claim_and_unavailable_are_distinct_from_execution(self):
        self.delegate("Find the selected article")
        self.assertEqual(self.choose("Visible evidence"), "yielded")
        report = self.view()["review"]["results"][-1]
        self.assertEqual(report["status"], "goal-reported-complete")
        self.assertFalse(report["executed"])
        self.assertIn("unverified", report["goalOutcome"])
        self.assertEqual(self.view()["recentDelivery"]["inputAccepted"], 0)
        self.assertEqual(self.view()["recentDelivery"]["notExecuted"], 1)
        self.delegate("Open the reference")
        self.assertEqual(self.choose("browse"), "yielded")
        rejected = self.view()["review"]["results"][-1]
        self.assertEqual(rejected["status"], "action-unavailable")
        self.assertEqual(rejected["target"], "browse")
        self.assertFalse(rejected["executed"])
        self.assertIsNone(self.pair(self.ui))

    def test_destination_edit_during_inference_invalidates_the_old_open(self):
        first,second = self.ui["package"], "org.sample.second"
        self.ui["apps"].append(second)
        self.pair(self.ui)
        nova.apply(self.w, dict(goal="Read the app",targetPackage=first), {"novaGoal":self.view()}, "old", self.now)
        def edit_during_selection(payload):
            answers={key:dict(choice=next(k for k,v in q["criteria"].items()
                    if v.startswith("Open installed app "+first))) for key,q in payload["questions"].items()}
            nova.apply(self.w, dict(targetPackage=second), {"novaGoal":self.view()}, "edit", self.now)
            return dict(answers=answers)
        self.assertEqual(nova.step(self.s,SimpleNamespace(predict=edit_during_selection)), "superseded")
        self.assertIsNone(self.w.s.get("activity"))
        self.assertEqual(self.view()["recentDelivery"]["awaitingReceipt"], 0)
        self.assertEqual(self.choose("Open installed app "+second), "started")
        self.assertEqual(self.view()["pendingOperation"]["parameters"], {"package":second})
        self.assertEqual(self.view()["recentDelivery"]["awaitingReceipt"], 1)

    def test_linked_resolution_without_effect_keeps_request_visible_until_set_aside(self):
        memory=resident_working_memory
        mid=self.w.inbox("Find the article", "local-test", self.now)
        ident=memory.apply(self.mind,dict(inputInterpretations=[dict(messageId=mid,kind="request",meaning="Find the article")],
            intention=dict(description="Find the article",sourceMessageIds=[mid])),self.w.observe(self.now),1,"a",self.now)
        self.delegate("Find the article",ident)
        def annotate(state):
            memory.apply(self.mind,dict(requestNotes=[dict(messageId=mid,state=state)]),
                         self.w.observe(self.now),1,state,self.now)
            return memory.request_view(self.mind,{})
        self.assertEqual(self.choose("tap #"), "started")
        self.assertIn("resolutionEvidence",annotate("resolved")["current"])
        cmd=self.pair(self.ui)
        self.w.ack(dict(id=cmd["id"],ok=True),self.now)
        self.pair(dict(self.ui,afterReceipt=cmd["id"]))
        self.assertEqual(self.choose("Visible evidence"),"yielded")
        report=annotate("resolved")["current"]
        self.assertEqual(report["ids"],[mid])
        self.assertIn("unverified",report["resolutionEvidence"])
        self.assertEqual(self.view()["state"],"yielded")
        self.assertIsNone(annotate("set_aside")["current"])
        self.assertIsNone(self.w.s.get("activity"))

    def test_source_bound_revision_without_exporting_private_intention(self):
        wm = resident_working_memory.get(self.mind)
        wm["intentions"]["i"] = dict(description="Local private intention", sources=[11])
        self.delegate("Compare two articles", "i")
        self.delegate("Check publication years", "i")
        self.assertEqual(self.view()["originalIntent"], "Local private intention")
        self.assertEqual(self.view()["sourceMessageIds"], [11])
        self.assertEqual(self.view()["priorWork"]["goal"], "Compare two articles")
        self.assertEqual(self.view()["goal"], "Check publication years")
        self.assertEqual(self.choose("No physical input"), "yielded")
        self.assertNotIn("Local private intention", json.dumps(self.calls))
        self.delegate("Arrange the room")
        self.assertEqual(self.view()["originalIntent"], "Arrange the room")

    def test_room_report_requires_separate_evidence(self):
        self.w.s["phoneHeld"] = False
        self.s.eye = self.s.screen
        self.s.eye_at = self.now
        self.s.eye_revision = self.w.s["roomRevision"]
        self.delegate("Rest the brush on the vanity")
        self.assertEqual(self.choose("The observed scene supports"), "yielded")
        self.assertEqual(self.view()["review"]["results"][-1]["status"], "goal-reported-complete")
        self.assertIsNone(self.w.s.get("activity"))


if __name__ == "__main__":
    unittest.main()
