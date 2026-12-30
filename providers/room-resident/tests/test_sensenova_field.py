"""Typed field selection and authority boundaries. Never dispatch Android input."""
import json
from types import SimpleNamespace
import unittest

from benchmarks import field_selection
import phone_control as pc
import sensenova_android as hybrid


class FieldChoice(unittest.TestCase):
    def choose(self, snapshot, goal, description):
        def predict(body):
            self.assertEqual(set(body["questions"]), {"choice_0"})
            question = body["questions"]["choice_0"]
            self.assertEqual(question["type"], "choice")
            choices = [i for i, value in question["criteria"].items() if description in value]
            self.assertEqual(len(choices), 1, question["criteria"])
            return {"answers":{"choice_0":{"choice":choices[0]}}}
        return hybrid.select(SimpleNamespace(predict=predict),snapshot,goal)

    def test_modes_compete_with_ordinary_controls_and_keep_context_local(self):
        for name, wording in (("search","fill the empty"), ("reply","fill the empty"),
                              ("note","append to the focused"), ("form","rewrite the entire")):
            with self.subTest(case=name):
                snapshot, goal, mode = field_selection.fixture(name)
                snapshot["goalEpisode"].update(guidance="Keep it brief", audience="Intended reader")
                editor = pc.observed_editor(snapshot["ui"])
                selected, stages = self.choose(snapshot,goal,wording)
                self.assertEqual((selected["action"],selected["target"]),("author_field",mode))
                self.assertEqual(len(stages),1)
                values = selected["input"]
                self.assertEqual(values["purpose"],goal)
                self.assertEqual(values["audience"],"Intended reader")
                self.assertEqual(values["guidance"],"Keep it brief")
                self.assertEqual(values["references"]["fieldId"],editor["id"])
                self.assertEqual(values["references"]["view"],snapshot["ui"]["view"])
                self.assertEqual(values["references"]["frameSequence"],7)
                self.assertNotIn("text",values)
                if editor["existingText"]:
                    self.assertNotIn(editor["existingText"],json.dumps([selected, stages]))
                other, _ = self.choose(snapshot,goal,"No physical input is appropriate")
                self.assertEqual(other, {"target":"none"})

    def test_historical_physical_search_loop_routes_to_actual_field_author(self):
        # Actual failed rev3 goal and selected literal ID from native receipts
        # 5792–5813; the recorded editor lengths were 0→6→12→0 repeatedly.
        goal="Tap the search icon on TikTok to find creators posting about beauty, fashion, makeup, dance, gymnastics, cheer, and swim."
        self.assertEqual(hybrid._option({"text":"search"},"")["id"],"a_7db97dfc39ab40df9ffffacd")
        for name,old,phrase in (("search","","fill the empty"),
                                 ("form","searchsearch","rewrite the entire")):
            snap,_,_=field_selection.fixture(name)
            ui=snap["ui"]
            ui.update(device="physical",physical=True,canReplace=True,captureState="current")
            snap["meta"].update(device="physical")
            snap["goalEpisode"]["goal"]=goal
            ui["nodes"][1].update(label=old or "Dance trend ideas",hint="Search",
                                  editorState="text" if old else "empty",showingHint=not old,
                                  textUnits=len(old))
            editor=hybrid._editor(snap)
            self.assertEqual(editor["existingText"],old)
            self.assertEqual(hybrid.text_candidates(goal),[])
            choices=hybrid.options(ui,editor=editor,resident=True)
            self.assertFalse(any(row["operation"]["verb"] in ("type","replace") for row in choices))
            self.assertEqual(hybrid.arguments("type",ui,goal),[])
            self.assertTrue(any(row["operation"]["verb"]=="author_field" for row in choices))
            selection,_=self.choose(snap,goal,phrase)
            self.assertEqual(selection["action"],"author_field")
            self.assertEqual(selection["input"]["purpose"],goal)
            self.assertEqual(selection["input"]["references"]["fieldId"],editor["id"])
            explicit='Put “blue tiles” in the current field'
            literals=hybrid.text_candidates(explicit)
            self.assertEqual(literals,["blue tiles"])
            self.assertTrue(any(row["operation"]["verb"]=="type"
                                for row in hybrid.options(ui,editor=editor,resident=True,literals=literals)))
            self.assertEqual(hybrid.arguments("type",ui,explicit)[0]["operation"],{"text":"blue tiles"})

    def test_actual_editor_affordance_and_receipt_from_rev5_surface(self):
        import resident_delegation as delegation
        snap,_,_=field_selection.fixture("search")
        snap["ui"].update(device="physical",physical=True,canReplace=True,captureState="current")
        node=snap["ui"]["nodes"][1]
        node.update(hint="TikTok Duo Dance Trend",label="TikTok Duo Dance Trend",editorState="empty",
                    showingHint=True,textUnits=0)
        goal="Search TikTok's search bar and explore the 'For You' feed to find girls posting about dance."
        snap["goalEpisode"].update(goal=goal,objective="Navigate to feed, then explore relevant content")
        self.assertEqual(hybrid.text_candidates(goal),[])
        self.assertEqual(hybrid.text_candidates("Clear the search bar and type 'dance'"),["dance"])
        self.assertEqual(hybrid.text_candidates("Write 'don't forget 海 🌊'"),["don't forget 海 🌊"])
        self.assertEqual(hybrid.text_candidates("Enter ‘café — 明日は晴れ’"),["café — 明日は晴れ"])
        self.assertEqual(hybrid.text_candidates("She's in 'For You'; read the “Search” label"),[])
        self.assertEqual(hybrid.text_candidates('Input text="αβγ ☕"'),["αβγ ☕"])
        def predict(body):
            state=body["state"]["android"]
            editor=state["editorInteraction"]
            self.assertEqual(editor["fieldRole"],node["hint"])
            self.assertEqual(editor["currentText"]["state"],"empty")
            self.assertTrue(editor["currentText"]["showingHint"])
            self.assertEqual(editor["currentText"]["textUnits"],0)
            self.assertIn("does not submit",editor["expectedEffect"])
            q=body["questions"]["choice_0"];criteria=q["criteria"]
            offered=editor["authorOperations"]
            self.assertEqual(len(offered),1)
            self.assertEqual(offered[0]["mode"],"fill")
            self.assertEqual(next(iter(criteria)),offered[0]["choiceId"])
            # Also verify an actual offered Back and completion remain choices.
            self.assertTrue(any("Back" in v for v in criteria.values()))
            self.assertTrue(any("No physical input" in v for v in criteria.values()))
            chosen=next(k for k,v in criteria.items() if "Back" in v)
            answer={"answers":{"choice_0":{"choice":chosen,"confidence":0.5}}}
            row=delegation.receipt_decisions(body,answer)[0]
            self.assertEqual(row["offeredEditorOperations"],offered)
            self.assertNotIn("selectedEditorMode",row)
            author_answer={"answers":{"choice_0":{"choice":offered[0]["choiceId"]}}}
            self.assertEqual(delegation.receipt_decisions(body,author_answer)[0]["selectedEditorMode"],"fill")
            return answer
        selected,_=hybrid.select(SimpleNamespace(predict=predict),snap,goal)
        self.assertEqual(selected["target"],"back")

    def test_offered_without_goal_keywords_or_a_known_app(self):
        snapshot, _, _ = field_selection.fixture("reply")
        snapshot["ui"]["package"] = snapshot["ui"]["focusWindow"]["package"] = "another.domain"
        snapshot["ui"]["focusWindow"]["resumedPackage"] = "another.domain"
        snapshot["goalEpisode"]["goal"] = "続きをお願いします"
        selected, _ = self.choose(snapshot,"続きをお願いします","fill the empty")
        self.assertEqual(selected["input"]["purpose"],"続きをお願いします")

    def test_private_draft_stays_out_of_textual_options_and_metadata(self):
        body = field_selection.request("note")
        self.assertNotIn("Bring lunch.",json.dumps([body["questions"],body["state"]]))
        self.assertEqual(body["state"]["android"]["controls"][1]["label"],"Notes")
        self.assertTrue(body["state"]["android"]["controls"][1]["multiline"])
        self.assertIn("android",body["state"]["observedViews"])

    def test_mixed_domain_choice_keeps_both_faculties_and_previous_receipt(self):
        snapshot,goal,_ = field_selection.fixture("note")
        snapshot["room"] = dict(eye=snapshot["frame"],facts={"body":{}},available={"look":["vanity"]})
        previous = {"fieldResult":{"mode":"append","status":"field_changed","submitted":False}}
        snapshot["goalEpisode"]["steps"]=[previous]
        def predict(body):
            question = body["questions"]["choice_0"]
            state = body["state"]
            self.assertEqual(state["goalEpisode"]["steps"],[previous])
            self.assertNotIn("Bring lunch.",json.dumps(state))
            if "roomCapabilities" in state:
                self.assertIn("look",state["roomCapabilities"])
                phrase = "composing text with Quinn"
            else:
                phrase = "append to the focused"
            return {"answers":{"choice_0":{"choice":next(
                k for k,v in question["criteria"].items() if phrase in v)}}}
        selected, stages = hybrid.select(SimpleNamespace(predict=predict),snapshot,goal)
        self.assertEqual([stage["kind"] for stage in stages],["domain","choice"])
        self.assertEqual(selected["target"],"append")
        self.assertEqual(pc.observed_editor(snapshot["ui"])["existingText"],"Bring lunch.")

    def test_full_native_field_offers_replacement_but_no_append(self):
        snap,_,_ = field_selection.fixture("form")
        ui = snap["ui"]
        ui["nodes"][1].update(label="💡",textUnits=2,maxTextLength=2)
        editor = hybrid._editor(snap)
        modes = [row["operation"]["mode"] for row in hybrid.options(ui,editor=editor)
                 if row["operation"]["verb"]=="author_field"]
        self.assertEqual(modes,["replace"])
        ui["nodes"][1]["maxTextLength"]=0
        self.assertIsNone(hybrid._editor(snap))

    def test_manual_incomplete_and_ambiguous_observations_cannot_delegate(self):
        for invalid in ("manual","disabled","no_id","ambiguous","unfocused","stale","private","transition"):
            with self.subTest(invalid=invalid):
                snap, _, _ = field_selection.fixture("search")
                ui = snap["ui"]
                node = ui["nodes"][1]
                if invalid=="manual": snap["residentGoal"]=False
                if invalid=="disabled": snap.pop("_fieldLanguage")
                if invalid=="no_id": node.pop("editorId")
                if invalid=="ambiguous": ui["nodes"].append(dict(node,editorId="d"*64))
                if invalid=="unfocused": node["focused"]=False
                if invalid=="stale": ui["stale"]=True
                if invalid=="private": ui["sensitive"]=True
                if invalid=="transition": ui["captureState"]="transition"
                self.assertIsNone(hybrid._editor(snap))
                self.assertFalse(any(row["operation"]["verb"]=="author_field"
                                     for row in hybrid.options(ui, editor=hybrid._editor(snap))))

    def test_only_measured_editor_focus_is_distinct_from_an_external_effect(self):
        snap, goal, _ = field_selection.fixture("reply")
        ui = snap["ui"]
        focus,_ = self.choose(snap,goal,"tap #1")
        self.assertEqual(focus["target"],"tap")
        point, binding = focus["input"],focus["control"]
        with self.assertRaises(ValueError):
            hybrid.authorize_measured_operation(ui,"tap",point)  # Manual or raw tap.
        with self.assertRaises(ValueError):
            hybrid.authorize_measured_operation(ui,"enter",{},editor_focus=binding)
        ui["nodes"].append(dict(label="Send",x=505,y=505,bounds=[490,490,515,515],
                                clickable=True,editable=False))
        with self.assertRaises(ValueError):
            hybrid.authorize_measured_operation(ui,"tap",point,editor_focus=binding)

    def test_choice_uses_refreshed_focus_and_never_rebinds_after_inference(self):
        snap, goal, _ = field_selection.fixture("search")
        calls = []
        def refresh():
            calls.append(1)
            snap["ui"]["nodes"][1]["editorId"]="d"*64
        snap["_refreshAndroid"]=refresh
        selected,_ = self.choose(snap,goal,"fill the empty")
        self.assertEqual(calls,[1])
        self.assertEqual(selected["input"]["references"]["fieldId"],"d"*64)

    def test_probe_replay_rejects_unknown_or_stale_choice(self):
        request = field_selection.request("note")
        choices = request["questions"]["choice_0"]["criteria"]
        key = next(i for i,v in choices.items() if "append to the focused" in v)
        response = {"answers":{"choice_0":{"choice":key}}}
        self.assertTrue(field_selection.replay("note",response)["matched"])
        with self.assertRaisesRegex(ValueError,"Unrecognized decision candidate"):
            field_selection.replay("search",response)


if __name__=="__main__":
    unittest.main()
