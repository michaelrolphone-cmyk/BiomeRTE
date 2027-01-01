"""Profiler routing: retain configured cognitive deliberation, but avoid it for
routine reduction of already sourced text.  No live model/phone required."""
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
import json
import sys
import tempfile
import threading

import model_log
import quinn_config
import resident_priority
import thought_budget
import tiktok_study_notes as notes


class ProfileRoutineInference(TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.service=SimpleNamespace(data=Path(self.tmp.name),
            model_priority=resident_priority.Priority(),
            thought_budget=thought_budget.SharedContext(lambda state:None,threading.Event()))
        self.cfg=quinn_config.default()
        self.cfg["model"]=quinn_config.STANDARD_MODEL_ALIAS
        self.learning=next(x for x in self.cfg["lanes"] if x["role"]=="learning")
        self.learning.update(reasoningEffort="high",reasoningTokens=8192,
                             contextTokens=32768,outputTokens=16000)
        self.store=quinn_config.Store(self.service.data)
        self.store.submit(self.cfg,0)
        self.before=self.store.path.read_bytes()
        self.complete=Mock()
        self.reasoning=Mock(side_effect=lambda body,depth:dict(body,reasoning_effort="high",temperature=1.0))
        self.fake=SimpleNamespace(
            model_access=lambda cfg:(nullcontext(self.cfg["model"]),{}),
            _complete=self.complete,qwen_general_reasoning=self.reasoning,
            TruncatedResponse=type("TruncatedResponse",(ValueError,),{}))
        self.module_patch=patch.dict(sys.modules,brain=self.fake)
        self.module_patch.start()
        self.addCleanup(self.module_patch.stop)
        self.measure=patch.object(thought_budget,"measure",return_value=(32768,1000))
        self.measure.start()
        self.addCleanup(self.measure.stop)
        self.check=Mock()

    def test_actual_wire_preserves_output_and_context_and_deep_real_analysis(self):
        schema=notes._object(dict(description=dict(type="string")))
        def capture(body,headers):
            self.assertEqual(model_log.context.get(),(None,"tiktok_study"))
            active=self.service.thought_budget.snapshot()["active"]["tiktok-study"]
            self.assertEqual(active["laneContext"],32768)
            self.assertEqual(active["reasoning"],body["thinking_budget_tokens"])
            self.assertEqual(body["max_tokens"],16000)
            return {"description":"Actual source"}
        self.complete.side_effect=capture
        notes._ask(self.service,self.check,self.cfg,"Merge",{"text":"source"},schema,routine=True)
        actual=self.complete.call_args.args[0]
        self.assertEqual(actual["reasoning_effort"],"none")
        self.assertEqual(actual["thinking_budget_tokens"],0)
        self.assertEqual((actual["temperature"],actual["top_p"],actual["top_k"],actual["min_p"],
                          actual["presence_penalty"],actual["repeat_penalty"]),(0.7,0.8,20,0.0,1.5,1.0))
        self.reasoning.assert_not_called()
        notes._ask(self.service,self.check,self.cfg,"Observe",{"text":"source"},schema,
                   ["data:image/jpeg;base64,YQ=="])
        deep=self.complete.call_args.args[0]
        self.assertEqual(deep["thinking_budget_tokens"],8192)
        self.assertEqual(deep["reasoning_effort"],"high")
        self.reasoning.assert_called_once()
        self.assertEqual(self.store.path.read_bytes(),self.before)

    def test_speech_interpretation_direct_and_preserves_all_samples(self):
        segments=[dict(text="I use blue paint."),dict(text="Then I repair the window.")]
        self.complete.return_value={"speechSummary":"Blue paint; later repairs the window.",
                                    "topics":"Painting, window repair","tone":"Casual"}
        audio=notes._interpret_speech(self.service,self.check,self.cfg,("topics","tone"),{},segments)
        body=self.complete.call_args.args[0]
        data=json.loads(body["messages"][1]["content"][0]["text"])
        self.assertEqual(data["speechSamples"],[x["text"] for x in segments])
        self.assertEqual(body["reasoning_effort"],"none")
        self.assertIn("window",audio["speechSummary"])
        self.assertEqual(audio["themes"]["topics"],"Painting, window repair")

    def test_merge_exact_fields_and_distinct_authored_points_no_generation_when_identical(self):
        field_schema=notes._object({k:dict(type="string") for k in ("description","tone")})
        segments=[dict(description="A ceramic bowl.",tone="Calm",authoredStatements=["Blue glaze"],soundChoice=""),
                  dict(description="A ceramic bowl.",tone="Calm",authoredStatements=["Blue glaze","Baked at noon"],soundChoice="Named instrumental")]
        row=notes._merge_descriptions(self.service,self.check,self.cfg,{},segments,field_schema,("description","tone"))
        self.complete.assert_not_called()
        self.assertEqual(row,dict(description="A ceramic bowl.",tone="Calm",
                       authoredStatements=["Blue glaze","Baked at noon"],soundChoice="Named instrumental"))

    def test_merge_sends_only_differing_prose_and_preserves_exact_parts(self):
        field_schema=notes._object({k:dict(type="string") for k in ("description","tone")})
        segments=[dict(description="A potter shapes a blue bowl.",tone="Calm",authoredStatements=["Blue glaze"],soundChoice="Named instrumental"),
                  dict(description="The potter sets the bowl near a red mug.",tone="Calm",authoredStatements=["Repairing red mug"],soundChoice="Named instrumental")]
        def reply(body,headers):
            data=json.loads(body["messages"][1]["content"][0]["text"])
            self.assertEqual(data["fields"],{"description":[p["description"] for p in segments]})
            self.assertEqual(set(body["response_format"]["json_schema"]["schema"]["properties"]),{"description"})
            self.assertEqual(body["reasoning_effort"],"none")
            return {"description":"A potter shapes a blue bowl, then sets it near a red mug."}
        self.complete.side_effect=reply
        row=notes._merge_descriptions(self.service,self.check,self.cfg,{},segments,field_schema,("description","tone"))
        self.assertIn("red mug",row["description"])
        self.assertEqual(row["tone"],"Calm")
        self.assertEqual(row["authoredStatements"],["Blue glaze","Repairing red mug"])
        self.assertEqual(row["soundChoice"],"Named instrumental")
        self.complete.side_effect=None
        self.complete.return_value={"description":""}
        fallback=notes._merge_descriptions(self.service,self.check,self.cfg,{},segments,field_schema,("description","tone"))
        for segment in segments:self.assertIn(segment["description"],fallback["description"])

    def test_whole_clip_ocr_survives_visual_cap_and_runs_once(self):
        self.fake.read_config=lambda p:self.cfg
        # Only the first written statement is available in the single kept
        # frame; the other captions were observed elsewhere in the clip.
        current=dict(frames=["data:image/jpeg;base64,YQ=="],
            ocrSamples=[dict(frame=0,text=["Blue glaze"])],
            wholeClipText=["Blue glaze",{"text":"I painted a red mug","alternateReadings":["I painted a red muq"]},"#ceramics"])
        def reply(body,headers):
            evidence=json.loads(body["messages"][1]["content"][0]["text"])
            if "wholeClipText" in evidence:
                self.assertEqual(evidence["wholeClipText"],current["wholeClipText"])
                self.assertEqual(body["reasoning_effort"],"none")
                return dict(authoredStatements=["Blue glaze","Painted a red mug","#ceramics"],soundChoice="Named instrumental")
            self.assertNotIn("wholeClipText",evidence)
            self.assertEqual(body["reasoning_effort"],"high")
            return dict(description="A bowl appears.",interests="Ceramics",mood="Calm",
                atmosphere="Workshop",tone="Friendly",authoredStatements=["Blue glaze"],
                soundChoice="Named instrumental",depictedPhysicalItems=[])
        self.complete.side_effect=reply
        row=notes.analyze(self.service,"@friend","likes",current,self.check)
        self.assertEqual(self.complete.call_count,2)
        self.assertIn("Painted a red mug",row["description"])
        self.assertIn("#ceramics",row["description"])
        self.assertEqual(row["description"].count("Blue glaze"),1)
        self.assertEqual(row["description"].count("Named instrumental"),1)
        self.assertNotIn("muq",str(row))
        self.assertNotIn("wholeClipText",row)

    def test_text_coverage_dedup_and_measured_split_keeps_distinct_lines(self):
        present=dict(wholeClipText=["A","B","A"],ocrSamples=[dict(frame=0,text=["A","B"])])
        self.assertEqual(notes._whole_text_evidence(present),[])
        lines=["One","Two",{"text":"Three","alternateReadings":["Threc"]},"Four","Five"]
        calls=[]
        def reply(service,check,config,guide,data,schema,frames=(),**kw):
            self.assertTrue(kw["routine"])
            group=data["wholeClipText"];calls.append(group)
            if len(group)>2:raise notes._TooLarge("actual measured overflow")
            return dict(authoredStatements=[x["text"] if isinstance(x,dict) else x for x in group],soundChoice="")
        with patch.object(notes,"_ask",side_effect=reply):
            result=notes._interpret_whole_text(self.service,self.check,self.cfg,"Posted video",lines)
        self.assertEqual(result,(["One","Two","Three","Four","Five"],[]))
        self.assertEqual(calls[0],lines)
        self.assertEqual([x for group in calls if len(group)<=2 for x in group],lines)

    def test_legacy_single_midpoint_retains_unselected_written_evidence(self):
        frames=["data:image/jpeg;base64,"+v for v in ("YQ==","Yg==","Yw==","ZA==")]
        item=dict(frames=frames,watchedSeconds=32,
            frameSources=[dict(index=i,offsetSeconds=t) for i,t in enumerate((0,15,27,32))],
            ocrSamples=[dict(frame=i,text=[f"caption {i}"]) for i in range(4)],
            visibleTextSamples=[dict(frame=0,text=dict(visibleText=["A native statement","Like video"],
                interfaceControls=["Like video"]))],wholeClipText=["independent caption"])
        indices=notes._study_frame_indices(item,"likes")
        self.assertEqual(indices,[1])
        self.assertEqual(notes._whole_text_evidence(item,indices),
            ["independent caption","caption 0","caption 2","caption 3","A native statement"])
        self.assertEqual(notes._study_frame_indices(dict(frames=frames),"likes"),[2])
        self.assertEqual(notes._study_frame_indices(dict(frames=frames,playback="authored photo post"),"likes"),[0,1,2,3])
        self.fake.read_config=lambda p:self.cfg
        calls=[]
        def reply(body,headers):
            content=body["messages"][1]["content"]
            data=json.loads(content[0]["text"]);calls.append(content)
            if "wholeClipText" in data:
                return dict(authoredStatements=data["wholeClipText"],soundChoice="")
            self.assertEqual(content[1]["image_url"]["url"],frames[1])
            self.assertEqual(len(content),2)
            return dict(description="Actual midpoint scene.",interests="Scene",mood="Calm",
                atmosphere="Workshop",tone="Friendly",authoredStatements=["caption 1"],
                soundChoice="",depictedPhysicalItems=[])
        self.complete.side_effect=reply
        row=notes.analyze(self.service,"@friend","likes",item,self.check)
        self.assertEqual(len(calls),2)
        for text in ["independent caption","caption 0","caption 1","caption 2","caption 3","A native statement"]:
            self.assertIn(text,row["description"])
        self.assertNotIn("Like video",row["description"])
