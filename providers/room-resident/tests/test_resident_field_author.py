"""Offline contract tests and opt-in, isolated LM Studio field-language probe.

From providers/room-resident run
PYTHONPATH=. python3 tests/test_resident_field_author.py --probe [loaded-model]
No Android connection, resident service, live world, or external messages.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
import queue
import sqlite3
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import brain
import quinn_config
import quinn_local
import resident_experience
import resident_field_author as author
import resident_priority
import thought_budget
import vault


def example(name="search"):
    prompt, controls, audience = {
        "search": ("Find a recipe using both ingredients on the list.",
                   ["Shopping list", "ginger", "lemon", "Search"], "recipe search box"),
        "comment": ("Write a brief appreciative comment about the observed clip, with one emoji.",
                    ["A blue kite flies over the snowy ridge.", "Add a comment"], "kite pilot"),
        "missing": ("Enter the exact winner's full name from the results.",
                    ["Results are unavailable", "Winner name"], "results form"),
    }[name]
    return dict(operationId="editor-" + name, goal=dict(id="goal-" + name, revision=3, goal=prompt,
                guidance="Use only the observations."), purpose=prompt, audience=audience,
                field=dict(package="org.example.fixture", window="example-window", id="field-2",
                           inputMode="text", existingText="", requirements={"multiline": name == "comment"}),
                mode="fill", context=dict(controls=controls), references=["view:42"])


@contextmanager
def isolated(model="fixture", native=None):
    with tempfile.TemporaryDirectory() as root:
        data = Path(root)
        (data / "resident.json").write_text(json.dumps(dict(
            model=model, slot=False, personality="Write conversationally.")))
        db = sqlite3.connect(data / "room.sqlite", check_same_thread=False)
        try:
            world = SimpleNamespace(lock=threading.RLock(), db=db, s={"residentMind": {}})
            world.vault = vault.Vault(db, ":memory:")
            resident_experience.initialize(db, world.s)
            if native is None:
                native = dict(slots=2, contextPerSlot=32768, known={}, source="fixture")
            svc = SimpleNamespace(world=world, data=data, brain={}, epoch=42, stop=threading.Event(),
                                  model_priority=resident_priority.Priority(),
                                  quinn_controller=quinn_local.Controller(data, model, native["slots"], native=native))
            svc.thought_budget = thought_budget.SharedContext(lambda _: None, svc.stop)

            class ImmediateScheduler(queue.Queue):
                def put(self, item):
                    super().put(item)
                    author.admit_next(svc)
            svc.field_authors = ImmediateScheduler()
            yield svc
        finally:
            db.close()


def probe(request, model=quinn_config.MODEL_ALIAS):
    native = quinn_local.observed_native(model)
    if not native:
        raise RuntimeError("A single already-loaded Quinn instance with reported slot capacity is required")
    with isolated(native["instance"], native) as service:
        start = time.monotonic()
        result = author.author(service, request, lambda: False)
        elapsed = time.monotonic() - start
        receipts = service.world.db.execute(
            "SELECT ticket,lane_id,generation,status FROM quinn_lane_receipts").fetchall()
        return dict(operation=request["operationId"], model=native["instance"], result=result,
                    seconds=round(elapsed, 3), receipts=receipts, usage=service.brain.get("laneUsage"))


def response(text="a value", **extra):
    return dict({"operationId": "editor-search", "status": "authored", "reason": "", "text": text}, **extra)


class FieldAuthor(unittest.TestCase):
    def test_unavailable_diagnostic_is_sanitized_and_stage_exact(self):
        with isolated() as svc:
            req=example()
            with patch.object(author, "payload", return_value={"messages": []}), \
                 patch.object(thought_budget, "measure", side_effect=ValueError("PRIVATE DRAFT credential marker")):
                result=author.author(svc, req, lambda: False)
            self.assertEqual(result["status"],"unavailable")
            self.assertEqual(result["diagnostic"],dict(stage="token-measurement",faultClass="ValueError"))
            detail=author.durable_diagnostic(result)
            self.assertEqual(detail,dict(faultStage="token-measurement",faultClass="ValueError",diagnosticReason="Quinn authorship unavailable"))
            self.assertNotIn("PRIVATE DRAFT",json.dumps(result))
            self.assertEqual(author.durable_diagnostic(dict(diagnostic={"stage":"unknown private text","faultClass":"ValueError"})),{})

    def test_strict_identity_content_and_no_commands(self):
        value = "  🐝\nالسلام عليكم! e\u0301"
        self.assertEqual(author.decode(response(value), "editor-search")["text"], value)
        # Authorship may include a separate explanation. Only the exact text
        # reaches the bound editor transaction, never the auxiliary reason.
        self.assertEqual(author.decode(response(value, reason="Why this wording"), "editor-search"),
                         dict(status="authored", text=value, reason=""))
        self.assertEqual(author.decode(response(value, reason="navigate"), "editor-search")["text"], value)
        for reason in ("insufficient_context", "changed"):
            refusal = response("", status=reason, reason="More evidence needed")
            self.assertEqual(author.decode(refusal, "editor-search")["status"], reason)
        for invalid in (response(operationId="other"), response(action="phone"), response(novaGoal={}),
                        response(status="unavailable"), response(status="changed", reason="Stale"),
                        response(""), response("\ud800"), response(12), response(reason=12), response(status="changed",reason="")):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                author.decode(invalid, "editor-search")

    def test_optional_dependencies_never_required_or_inserted(self):
        controls=["Recipient display","Unrelated suggestion","Subject"]
        spec=author.schema("editor-search",controls)
        self.assertNotIn("contextDependencies",spec["required"])
        self.assertEqual(spec["properties"]["contextDependencies"]["items"]["enum"],[0,1,2])
        value="Hello 🌼"
        self.assertEqual(author.decode(response(value), "editor-search", controls),
                         dict(status="authored",text=value,reason=""))
        self.assertEqual(author.decode(response(value,contextDependencies=[0,0,2]),"editor-search",controls),
                         dict(status="authored",text=value,reason="",contextDependencies=[0,2]))
        self.assertEqual(author.decode(response(value,contextDependencies=[99]),"editor-search",controls),
                         dict(status="authored",text=value,reason=""))

    def test_native_controller_and_owner_config_grounded_payload(self):
        with isolated() as svc:
            ctl = svc.quinn_controller
            c = quinn_config.default()
            lane = quinn_config.lane("chosen", "editor", "reflect", 200, effort="minimal", context=8192)
            lane.update(instruction="Use vivid language.", outputTokens=1100)
            c["lanes"] = [lane]
            ctl.store.submit(c, 0)
            self.assertTrue(ctl.refresh())
            (svc.data / "personality-instructions.txt").write_text("Natural phrasing.")
            (svc.data / "owner-app-instructions.json").write_text(json.dumps({
                "org.example.fixture": "Prefer plain words.", "other.app": "Unrelated instructions."}))
            req = example()
            saved = deepcopy(req)
            db = svc.world.db
            for goal, fact in (("goal-search", "ginger and lemon"), ("unrelated", "ginger private data")):
                resident_experience.put(db, dict(kind="device observation", action="phone", at=1,
                                                 operation="test", goalId=goal, observation=fact))
            db.execute("INSERT INTO vault_notes VALUES (1, 'Ingredient skill', 'skill', 'Look at list', 1, 0, 0)")
            db.execute("INSERT INTO vault_provenance VALUES(1,'resident','observed','[1]')")
            db.execute("INSERT INTO resident_experience_skill_links VALUES(1,1)")
            def complete(body, headers):
                self.assertEqual(svc.thought_budget.snapshot()["reserved"], 2100)
                self.assertEqual(ctl.lanes.native_active, {"chosen"})
                self.assertEqual(body["max_tokens"], 1100)
                self.assertEqual(body["thinking_budget_tokens"], 200)
                self.assertEqual(body["reasoning_effort"], "minimal")
                guide, observation = body["messages"]
                for expected in ("Write conversationally.", "Use vivid language.", "Natural phrasing.", "Prefer plain words."):
                    self.assertIn(expected, guide["content"])
                self.assertNotIn("Unrelated instructions.", guide["content"])
                for statement in ("request to compose its literal field value, not to operate a device",
                                  "native wrapper attempts to write exactly that value",
                                  "those verbs in the goal or purpose describe its work, not yours",
                                  "You do not need device access or someone to type for you",
                                  "detail necessary to compose the actual field value is missing"):
                    self.assertIn(statement, guide["content"])
                context = json.loads(observation["content"])
                self.assertEqual(context["fieldRequest"], req)
                self.assertEqual(context["decisionEvidence"]["android"]["focusWindow"], "example-window")
                self.assertIn("memory:1", observation["content"])
                self.assertNotIn("private data", observation["content"])
                spec = body["response_format"]["json_schema"]["schema"]
                self.assertEqual(set(spec["required"]), set(response()))
                self.assertFalse(spec["additionalProperties"])
                return response("ginger lemon 🍋")
            with patch.object(thought_budget, "measure", return_value=(32768, 1000)), \
                    patch.object(brain, "_complete", side_effect=complete) as wire:
                result = author.author(svc, req, lambda: False)
            self.assertEqual(wire.call_count, 1)
            self.assertEqual(result, dict(status="authored", text="ginger lemon 🍋", reason=""))
            self.assertEqual(req, saved)
            self.assertFalse(ctl.lanes.running)
            self.assertFalse(ctl.lanes.native_active)
            self.assertEqual(svc.thought_budget.snapshot()["reserved"], 0)
            self.assertEqual(db.execute("SELECT ticket,lane_id,generation,status FROM quinn_lane_receipts").fetchall(),
                             [("field:editor-search", "chosen", 1, "authored")])
            self.assertNotIn("🍋", json.dumps(svc.brain, ensure_ascii=False))

    def test_exact_active_field_passes_native_ticket_and_cache_priority(self):
        with isolated() as svc:
            req=example()
            native=brain.model_access
            cancelled=threading.Event()
            def access(config):
                self.assertTrue(callable(config["inference_priority"]))
                self.assertTrue(config["inference_priority"]())
                return native(config)
            def complete(body,headers):
                active=svc.thought_budget.snapshot()["active"]
                self.assertEqual([row.get("fieldOperationId") for row in active.values()],[req["operationId"]])
                self.assertEqual(next(iter(active.values()))["reasoning"],body["thinking_budget_tokens"])
                return response()
            with patch.object(brain,"model_access",side_effect=access) as slot, \
                 patch.object(thought_budget,"measure",return_value=(32768,1000)), \
                 patch.object(brain,"_complete",side_effect=complete):
                result=author.author(svc,req,cancelled.is_set)
            self.assertEqual(result["status"],"authored")
            callback=slot.call_args.args[0]["inference_priority"]
            cancelled.set()
            self.assertFalse(callback())
            self.assertEqual(svc.thought_budget.snapshot()["reserved"],0)

    def test_general_reasoning_sampling_in_actual_field_payload(self):
        with isolated() as svc:
            req=example()
            ctl=svc.quinn_controller
            for depth,budget,output in (("critical",4096,None),("deep",8192,10000)):
                lane=quinn_config.lane("chosen","editor",depth,budget,effort="high",context=32768)
                lane["outputTokens"]=output
                execution={"row":lane,"profile":{"base":depth,"instruction":""},"explicit":True}
                cfg=brain.read_config(svc.data)
                b=author.payload(svc,req,cfg,quinn_config.MODEL_ALIAS,execution)
                for key,value in dict(temperature=1.0,top_p=.95,top_k=20,min_p=0.0,presence_penalty=1.5,repeat_penalty=1.0).items():
                    self.assertEqual(b[key],value)
                self.assertEqual(b["thinking_budget_tokens"],budget)
                self.assertEqual(b.get("max_tokens"),output)
                self.assertEqual(json.loads(b["messages"][-1]["content"])["fieldRequest"],req)
                self.assertEqual(b["response_format"]["json_schema"]["schema"],author.schema(req["operationId"],req["context"]["controls"]))

    def test_lane_wait_cancel_and_disabled_configuration(self):
        with isolated() as svc, ThreadPoolExecutor(max_workers=1) as worker:
            svc.field_authors = queue.Queue()
            ctl = svc.quinn_controller
            for n, row in enumerate(ctl.plan([])):
                ctl.admit(*row, f"existing-{n}", "Independent thought", 1)
            cancelled = threading.Event()
            task = worker.submit(author.author, svc, example(), cancelled.is_set)
            try:
                for _ in range(100):
                    if not svc.field_authors.empty():
                        break
                    time.sleep(.01)
                self.assertFalse(svc.field_authors.empty())
                self.assertFalse(author.admit_next(svc))
            finally:
                cancelled.set()
            self.assertEqual(task.result(3)["status"], "cancelled")
            self.assertEqual(len(ctl.lanes.running), 2)
        with isolated() as svc:
            ctl = svc.quinn_controller
            ctl.store.submit(dict(quinn_config.default(), lanes=[]), 0)
            ctl.refresh()
            self.assertEqual(author.author(svc, example(), lambda: False)["status"], "unavailable")

    def test_cancel_during_generation_releases_only_its_lane(self):
        with isolated() as svc:
            ctl = svc.quinn_controller
            own = ctl.admit(*ctl.plan([])[0], "another", "Independent thought", 0)
            cancelled = threading.Event()
            def generate(body, headers):
                cancelled.set()
                return response()
            with patch.object(thought_budget, "measure", return_value=(32768, 1000)), \
                    patch.object(brain, "_complete", side_effect=generate):
                self.assertEqual(author.author(svc, example(), cancelled.is_set)["status"], "cancelled")
            self.assertEqual(list(ctl.lanes.running), [own["id"]])
            self.assertEqual(svc.thought_budget.snapshot()["reserved"], 0)

    def test_real_loop_admits_one_operation_while_unrelated_thought_continues(self):
        from world import World
        with tempfile.TemporaryDirectory() as root:
            data = Path(root)
            world = World(data / "room.sqlite", time.time(), portrait=True)
            world.s["paused"] = False
            svc = SimpleNamespace(world=world, data=data, brain={}, stop=threading.Event(), epoch=1,
                                  fabric=[], eye_revision=None, display=lambda _: None)
            arrived, release, generating, continuing, stop = (threading.Event() for _ in range(5))
            first = set()
            def think(config, metadata, **kwargs):
                bundle = kwargs["refresh"]()
                kwargs["on_dispatch"](bundle)
                lane = metadata["thoughtLaneId"]
                if len(first) < 2:
                    first.add(lane)
                    if len(first) == 2:
                        arrived.set()
                    release.wait(5)
                elif generating.wait(5):
                    continuing.set()
                    stop.wait(5)
                return dict(action="think", target="", intent="Reflect", text="")
            def write(body, headers):
                generating.set()
                if not continuing.wait(5):
                    raise ValueError("Independent thinking stopped")
                return response()
            with patch.object(brain, "read_config", return_value=dict(model="fixture", slot=False, vision=False)), \
                    patch.object(brain, "resident_parallel_capacity", return_value=2), \
                    patch.object(brain, "choose", side_effect=think), \
                    patch.object(brain, "_complete", side_effect=write), \
                    patch.object(thought_budget, "measure", return_value=(32768, 1000)), \
                    patch("resident_nova.ensure_worker"), patch("mflux_jobs.local_image_work_pending", return_value=False), \
                    patch("resident_sleep.asleep", return_value=False), ThreadPoolExecutor(max_workers=1) as pool:
                loop = threading.Thread(target=brain.loop, args=(svc,), daemon=True)
                loop.start()
                try:
                    self.assertTrue(arrived.wait(5), svc.brain)
                    task = pool.submit(author.author, svc, example(), svc.stop.is_set)
                    for _ in range(100):
                        if not svc.field_authors.empty():
                            break
                        time.sleep(.01)
                    self.assertFalse(svc.field_authors.empty())
                    release.set()
                    self.assertEqual(task.result(10)["status"], "authored")
                    self.assertTrue(continuing.is_set())
                    with world.lock:
                        self.assertIsNone(world.s.get("activity"))
                        self.assertTrue(all(t["action"] == "think" for t in world.s["residentMind"]["decisions"]))
                        self.assertEqual(world.db.execute(
                            "SELECT count(*) FROM quinn_lane_receipts WHERE ticket=?", ("field:editor-search",)
                        ).fetchone()[0], 1)
                finally:
                    svc.stop.set()
                    stop.set()
                    release.set()
                    loop.join(5)
                    world.db.close()

    def test_overflow_and_malformed_responses_do_not_retry(self):
        for budget, expected_calls in ((40000, 0), (1000, 1)):
            with isolated() as svc, patch.object(thought_budget, "measure", return_value=(32768, budget)), \
                    patch.object(brain, "_complete", return_value=response(action="phone")) as wire:
                self.assertEqual(author.author(svc, example(), lambda: False)["status"], "unavailable")
                self.assertEqual(wire.call_count, expected_calls)
                self.assertFalse(svc.quinn_controller.lanes.running)
                self.assertFalse(svc.thought_budget.snapshot()["reserved"])


if __name__ == "__main__":
    if sys.argv[1:2] == ["--probe"]:
        for case in ("search", "comment", "missing"):
            print(json.dumps(probe(example(case), *sys.argv[2:]), ensure_ascii=False), flush=True)
    else:
        unittest.main()
