"""Isolated coordination tests. Providers here are test doubles, never resident policies."""
from copy import deepcopy
import json
import re
import resident_interface
import time
import unittest

import brain
import purpose
import resident_nova as nova
import resident_progress
import resident_prompt
import test_resident_nova as room
import test_resident_nova_feedback as handset


class MotorContinuity(unittest.TestCase):
    def setUp(self):
        self.fixture = f = room.GoalLoop()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.edit(goal="Explore the room")
        self.mind = f.w.s["residentMind"]

    def test_attempt_stays_uncertain_after_model_completion_claim(self):
        goal = self.mind["novaGoal"]
        nova._record(goal, dict(operation="op-1", status="outcome-unknown", action="submit",
                                confidence="unknown", executed=None))
        nova._record(goal, dict(status="goal-reported-complete", executed=False))
        goal["state"] = "yielded"
        view = self.fixture.view()
        self.assertEqual(view["operationLookup"], "operation:op-1")
        self.assertIn("delivery are unknown", view["lastAttempt"])
        self.assertIn("review", view)
        goal["recent"][0]["deviceEvidence"] = {"status":"input outcome unknown"}
        self.assertIn("risks a duplicate", self.fixture.view()["lastAttempt"])
        self.fixture.edit(self.fixture.view(), state="active", guidance="Consider a different route")
        self.assertIn("delivery are unknown", self.fixture.view()["lastAttempt"])
        self.assertEqual(self.fixture.view()["id"], view["id"])
        self.assertEqual(self.fixture.step(), "started")
        summary = self.fixture.provider.calls[-1]["state"]["delegation"]["summary"]
        self.assertIn("without duplicating", summary["lastDispatch"])

    def test_lookup_contract_preserves_pages_and_excludes_copied_placeholders(self):
        schema = resident_interface.schema({"context_lookup":[]}, {})
        pattern = schema["properties"]["operation"]["oneOf"][0]["properties"]["target"]["pattern"]
        for ref in ("operation:7f-e", "memory:42:127", "experience:12", "catalog:memory:0",
                    "detail:novaGoal:0", "catalog:message:7", "continuity:abc"):
            self.assertTrue(re.fullmatch(pattern, ref), ref)
        for ref in ("experience:<1>", "experience", "message:", "detail:<field>:0"):
            self.assertFalse(re.fullmatch(pattern, ref), ref)

    def test_advice_during_selection_does_not_restart_worker(self):
        f = self.fixture
        base = f.view()
        old = f.provider.predict

        def advise(body):
            if not f.provider.calls:
                f.edit(guidance="The light is uneven", reason="local private rationale")
            return old(body)

        f.provider.predict = advise
        self.assertEqual(f.step(), "started")
        op = f.finish()
        self.assertEqual(f.view()["latest"]["operation"], op)
        self.assertEqual(f.view()["revision"], base["revision"])
        self.assertIn("superseded", f.edit(base, guidance="obsolete"))
        self.assertEqual(f.step(), "started")
        self.assertEqual(f.provider.calls[-1]["state"]["delegation"]["guidance"], "The light is uneven")
        self.assertNotIn("local private rationale", json.dumps(f.provider.calls))
        self.assertEqual(f.view()["id"], base["id"])

    def test_commit_precedes_replacement_and_receipt_survives_restart(self):
        f = self.fixture
        before = f.view()
        self.assertEqual(f.step(), "started")
        self.assertIn("progress changed", f.edit(before, goal="Do an obsolete step"))
        op = f.view()["inFlight"]
        f.edit(goal="Explore a different subject", change="replace")
        self.assertEqual(f.view()["earlierOperationInFlight"]["operation"], op)
        f.w.db.close()
        f.open_room()
        f.finish()
        current = f.view()
        self.assertNotIn("earlierOperationInFlight", current)
        self.assertEqual(current["outcomes"], 0)
        self.assertTrue(current["method"]["spansGoals"])
        self.assertEqual(current["lastOperation"]["goalId"], before["id"])
        self.assertEqual(current["priorWork"]["latest"]["operation"], op)

    def test_no_obligation_to_edit_and_revise_without_losing_evidence(self):
        f = self.fixture
        f.step()
        op = f.finish()
        first = f.view()
        f.edit()
        f.edit(goal="Observe the room's lighting", change="revise")
        revised = f.view()
        self.assertEqual(revised["id"], first["id"])
        self.assertEqual(revised["latest"]["operation"], op)
        self.assertEqual(revised["revision"], first["revision"]+1)
        f.edit(state="paused")
        self.assertEqual(f.step(), "idle")
        f.edit(state="active")
        self.assertEqual(f.view()["outcomes"], 1)

    def test_all_waking_lanes_receive_method_and_latest_result(self):
        f = self.fixture
        f.step()
        op = f.finish()
        for lane in ("quick", "reflect", "critical", "deep"):
            obs = f.w.observe(time.time())
            obs.update(thinkingDepth=lane, sensorimotorRouting={"mode":"sensenova"},
                       resourceBudget={"capacity":32768})
            brain.resident_learning_context(f.w, obs, "", lane)
            body, guide, context, content = brain.resident_payload({}, obs, None, None, None, "local", f.s)
            body, _ = brain.resident_wire(body, guide, resident_prompt.project(context, 4096), content)
            raw = body["messages"][-1]["content"]
            view = json.loads(raw if isinstance(raw, str) else raw[0]["text"])["novaGoal"]
            self.assertEqual(view["method"]["operations"], 1)
            self.assertEqual(view["latest"]["operation"], op)
            self.assertIn("Omit novaGoal", guide)
            schema = body["response_format"]["json_schema"]["schema"]
            companion=next(b for b in resident_interface.decision_branches(schema) if "novaGoal" in b["properties"])
            self.assertNotIn("novaGoal",companion["required"])
            keys = list(companion["properties"])
            self.assertLess(keys.index("operation"),keys.index("novaGoal"))

    def test_past_result_has_temporal_context_after_a_question(self):
        import resident_context_data
        data = dict(novaGoal={"state":"yielded"}, activityContinuity={"recent":[{"id":42}]},
                    incomingMessages=[dict(channel="room",id=1,text="What happened?",**{"from":"owner"})],
                    posture="standing")
        original = deepcopy(data)
        turns, projected = resident_context_data.wire_correspondence(data)
        self.assertEqual(data, original)
        self.assertEqual(len(turns),1)
        self.assertNotIn("What happened?",json.dumps(projected))
        self.assertEqual(projected["activityContinuity"],data["activityContinuity"])
        self.assertIn("cannot establish what happened earlier",projected["observationSource"])


class CausalFeedback(unittest.TestCase):
    def test_receipt_arriving_after_accepted_input_invalidates_obsolete_guidance(self):
        f = handset.Delegation()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.delegate("Find a new collection")
        self.assertEqual(f.choose("tap #"), "started")
        cmd = f.pair(f.ui)
        f.w.ack(dict(id=cmd["id"], ok=True), f.now)
        old = f.view()
        self.assertEqual(old["latest"]["localization"], "measured-control")
        new = dict(f.ui, view="d"*64, afterReceipt=cmd["id"],
                   nodes=[dict(label="Library", x=420, y=520, clickable=True)])
        f.pair(new)
        self.assertIn("progress changed",nova.apply(f.w,dict(guidance="outdated"),
                      {"novaGoal":old},"slow",f.now))
        for _ in range(27):
            purpose.resident_event(f.w.s, dict(kind="unrelated", at=f.now))
        f.w.device.action_evidence.current = None
        self.assertEqual(f.view()["method"]["sameForeground"], 1)
        self.assertEqual(f.view()["latest"]["effect"], "post-input change observed")
        self.assertEqual(f.view()["latest"]["goalOutcome"], "unverified")
        self.assertEqual(f.choose("No physical input"), "yielded")
        self.assertEqual(f.calls[-1]["state"]["goalEpisode"]["method"]["accepted"], 1)

    def test_long_run_tracks_variation_without_claiming_a_hit_or_forcing_a_stop(self):
        mind = {"novaGoal":{"id":"a"}}
        for i in range(43):
            if i==19:
                mind["novaGoal"]={"id":"b"}
            row = dict(goalId=mind["novaGoal"]["id"],operation=str(i),action="phone",target="tap",
                       parameters=dict(x=900+i%4,y=650+i%7),confidence="input accepted",effect="unknown")
            resident_progress.record(mind, row)
            resident_progress.observe_device(mind, dict(operation=str(i),before={"package":"sample"},
                    after={"package":"sample"},confidence="unknown"))
        before = deepcopy(mind)
        report = resident_progress.view(mind, {"lastReceipt":{"operation":"unrelated",
                                             "status":"post-input change observed"}})
        self.assertEqual(mind, before)
        self.assertEqual(report["method"]["effects"], {"unknown":43})
        self.assertEqual(report["method"]["sameForeground"], 43)
        self.assertTrue(report["method"]["spansGoals"])
        self.assertEqual(report["method"]["parameterRanges"], {"x":[900,903],"y":[650,656]})
        self.assertNotIn("state", mind["novaGoal"])

    def test_repeated_reviews_keep_recent_and_distinct_evidence_with_detail(self):
        rows = [dict(action="grasp", operation=str(i), status="operation-complete", effect="unchanged")
                for i in range(8)]
        rows[2]["status"] = "operation-failed"
        data = dict(novaGoal=dict(goal="Sort supplies", review=dict(through=8, results=rows)))
        page = resident_prompt.project(data, 2200)
        shown = page["novaGoal"]["review"]
        self.assertEqual([i["operation"] for i in shown["results"]], ["2","7"])
        self.assertEqual(shown["omittedFromPrompt"], 6)
        full = resident_prompt.detail(data,page["detailLookup"]["novaGoal"],8192)
        self.assertEqual(full["record"]["review"]["results"], rows)

    def test_unfamiliar_reader_fixture_reports_failed_route_then_changed_controls(self):
        # Supplied motor responses exercise the worker boundary. No local model,
        # live app or resident is involved. Only the simulator knows the endpoint.
        f = handset.Delegation()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.delegate("Find the archive's large type reading view")
        original = f.view()["id"]
        def page(version, label, x):
            return dict(f.ui, view=version*64, nodes=[dict(label=label, clickable=True,
                        x=x, y=480, bounds=[x-80,400,x+80,560])])
        screen = page("a","Archive",200)
        f.pair(screen)
        for new, expected in [(page("b","Archive unavailable. Browse local copies",530),200),
                              (page("c","Large type",740),530),
                              (page("d","Large type enabled",820),740)]:
            self.assertEqual(f.choose("tap #"), "started")
            cmd = f.pair(screen)
            self.assertEqual(cmd["input"]["x"],expected)
            f.w.ack(dict(id=cmd["id"],ok=True), f.now)
            screen = dict(new, afterReceipt=cmd["id"])
            f.pair(screen)
        self.assertEqual(f.view()["id"],original)
        self.assertEqual(f.view()["revision"],1)
        self.assertEqual(f.view()["method"]["operations"],3)
        self.assertEqual(f.view()["measurements"],{"post-input change observed":3})
        self.assertEqual(f.view()["latest"]["goalOutcome"],"unverified")
        self.assertEqual(f.calls[1]["state"]["goalEpisode"]["steps"][0]["parameters"]["x"],200)
        self.assertIn("unavailable",f.calls[1]["state"]["android"]["controls"][0]["label"])
