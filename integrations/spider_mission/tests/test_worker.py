"""Offline qualification of the shipped XML in Biome's real process engine."""
from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from biomerte import api, knowledge, process, providers
from biomerte.store import Store, digest
from biomerte.xmlprofile import compile_xml
from integrations.spider_mission.activities import Activities, owner_grant
from integrations.spider_mission.mapping import ObservationCache
from integrations.spider_mission.policy import guard, prepare
from integrations.spider_mission.queue_binding import RhizomeQueue, TurnLedger

DIRECTORY = Path(__file__).resolve().parents[1]
ROBOT = "robotvision.mac.ae3c74c06d1909a1ccdc.spider"
BOUNDS = {"min_x": -1, "min_y": -1, "max_x": 1, "max_y": 1}
GRANT = "a" * 64
NAMES = ("gait", "turn", "worker")
CONTRACTS = {"robot.world.read:2": {"world_id": "str", "limit": "int?"},
             "robot.mission.queue:1": {"action": "str", "data": "obj"},
             "robot.mission.observation:1": {"action": "str", "data": "obj"},
             "agent.lmstudio.delegate:1": {"request": "str", "context": "obj"},
             "robot.session.control:1": {"action": "str", "arguments": "obj", "ttl_s": "int"},
             "robot.map.checkpoint:1": {"map_id": "str"}}


class Fixture:
    def __init__(self, case):
        self.directory = case.enterContext(TemporaryDirectory())
        self.store = Store(self.directory, "sim")
        self.clock = 1000.0
        self.context = api.Context(SimpleNamespace(timer_anchors={}))
        self.grant = {"rev": GRANT, "body": {"enabled": True, "robot_id": "spider",
                                             "world_id": "room", "bounds": BOUNDS}}
        self.ledger = TurnLedger(Path(self.directory) / "turn.sqlite")
        self.ledger.provision(GRANT)
        self.events, self.calls, self.rows, self.plans = [], [], [], []
        self.effects, self.frame_count = [], 0
        self.drop_walk_reply = self.stale = self.bad_plan = self.block_path = self.no_pose = False
        self.no_growth = self.wrong_checkpoint = self.duplicate_heads = False
        self.on_plan = None
        self.run_state = "finished"
        self.mission_evidence = {}
        self.reconciliation = None
        self.paged = False
        self.reads_fail = 0
        self.board = RhizomeQueue(self.rhizome)
        stream = ObservationCache(self.projection, lambda *_: self.reconciliation,
                                  lambda *_: self.mission_evidence)
        self.activities = Activities(self.ledger, self.board, stream, lambda: self.grant, lambda: self.clock)
        scoped = case.enterContext(ExitStack())
        for module, name, impl in [(providers, "acquire", self.acquire), (providers, "dispatch", self.dispatch),
                                   (providers, "promote", lambda *a: None), (providers, "release", lambda *a, **k: None),
                                   (providers, "release_task", lambda *a: None),
                                   (knowledge, "put", lambda *a, **k: None)]:
            scoped.enter_context(patch.object(module, name, impl))
        scoped.enter_context(patch("time.time", lambda: self.clock))
        self.store.execute(self.install)

    def install(self, tx):
        for suffix in NAMES:
            graph = compile_xml((DIRECTORY / (suffix + ".bpmn")).read_text())
            process.publish(tx, self.context, "spider.mission." + suffix, graph)
        for name, fields in CONTRACTS.items():
            tx.put("contracts", name, {"id": name, "inputs": api.schema(fields)})

    def update_grant(self):
        def update(tx):
            tx.put("revisions", GRANT, self.grant)
            tx.put("documents", "spider.mission.activation", {"heads": [GRANT] * (2 if self.duplicate_heads else 1)})
        self.store.execute(update)

    def add_mission(self, key="mission-1", priority="normal", **more):
        item = dict(id=key, revision=1, status="queue", priority=priority, position=1,
                    project="Spider missions", title="Inspect the kitchen threshold",
                    completionCriteria="Threshold observation", dependencies=[])
        self.rows.append(dict(item, **more))

    def rhizome(self, name, arguments):
        if name == "list_work":
            if self.reads_fail:
                self.reads_fail -= 1
                raise ValueError("unavailable")
            if "taskId" in arguments:
                rows = [r for r in self.rows if r["id"] == arguments["taskId"]]
            else:
                rows = [r for r in self.rows if r["status"] == arguments["status"] and r["project"] == arguments["project"]]
            if self.paged and len(rows) > 1:
                if not arguments.get("cursor"):
                    return {"items": rows[:1], "nextCursor": "next"}
                rows = rows[1:]
            return {"items": rows, "nextCursor": None}
        assert name == "update_work"
        row = next(r for r in self.rows if r["id"] == arguments["id"])
        if row["revision"] != arguments["revision"]:
            raise ValueError("mission revision changed")
        row.update(arguments, revision=row["revision"] + 1)
        return row

    def projection(self, world, bounds):
        self.frame_count += 1
        n = self.frame_count
        rev = 10 + n
        qual = dict(region_id="survey", observed_cells=30 if self.no_growth else 30+n,
                    uncertain_cells=3, confirmed_loop_closures=0)
        frame = dict(robot_id="spider", world_id=world, local_map_id="local", pose_epoch="origin-2",
                     stream_epoch="boot", range_revision=rev, observed_at=self.clock - (5 if self.stale else 0),
                     frame_id=str(n), localized=not self.no_pose, lidar_ready=True, actuator_ready=True,
                     counted_gait_ready=True, stopped=True, map_quality=qual,
                     pose=[0, 0, 0], sensors=["lidar.front"], places=["threshold"])
        safe = {(0, 0), (1, 0), (2, 0), (0, 1)}
        first = {(1, 0): "forward", (0, 1): "shift_left"}
        if self.block_path and n > 1:
            first = {}
        return frame, dict(robot_id="spider", world_id=world, local_map_id="local", revision=rev,
                           frame_id=str(n), bounds=bounds, origin=(0, 0), safe=safe, observed=safe,
                           first_steps=first, uncertain={(0, 1)}, loop_candidates={(0, 1)},
                           places={(2, 0): ["threshold"]})

    def acquire(self, tx, ctx, holder, contract, resource, placement=None):
        lease = dict(id=digest([holder, contract, resource]), contract=contract, resource=resource, state="bound")
        tx.put("leases", lease["id"], lease)
        return lease

    def dispatch(self, tx, ctx, lease_id, inputs, operation_id):
        lease = tx.need("leases", lease_id)
        contract, resource = lease["contract"], lease["resource"]
        api.validate(api.schema(CONTRACTS[contract]), inputs)
        self.calls.append((contract, resource, inputs, operation_id))
        state = "succeeded"
        try:
            if contract == "robot.mission.queue:1":
                result = self.activities.queue(operation_id, **inputs)
            elif contract == "robot.mission.observation:1":
                result = self.activities.observation(operation_id, **inputs)
            elif contract == "robot.world.read:2":
                assert inputs["world_id"] == "room" and resource == ROBOT
                result = {"map": {"map_id": "room", "revision": 10}}
            elif contract == "agent.lmstudio.delegate:1":
                self.plans.append(inputs["context"])
                if self.on_plan:
                    self.on_plan()
                candidates = inputs["context"]["observation"]["candidates"]
                ids = ["invented"] if self.bad_plan else [r["id"] for r in candidates[:3]]
                result = {"model": "qwen3.5-9b", "text": json.dumps({"intent": "walk", "reason": "threshold",
                                                                     "candidate_ids": ids})}
            elif contract == "robot.session.control:1":
                assert resource == ROBOT + ".session"
                action = inputs["action"]
                if action == "robot.motion.command":
                    self.effects.append(inputs["arguments"])
                    if self.drop_walk_reply:
                        raise ValueError("reply lost after provider admission")
                    result = {"run_id": "walk-1", "state": "running"}
                elif action in ("robot.run.status", "robot.run.cancel"):
                    assert inputs["arguments"]["run_id"] == "walk-1"
                    result = {"run_id":"walk-1", "action":self.effects[-1]["action"], "state":self.run_state, "completed_steps":1,
                              "stop_delivery":"observed_gait_stopped"}
                else:
                    result = {"session_id": lease_id, "generation": 1, "state": "released" if action == "close" else "active"}
            elif contract == "robot.map.checkpoint:1":
                result = {"checkpoint_id": "cp-1", "map_id": "other" if self.wrong_checkpoint else "local", "map_revision": 19}
            else:
                raise AssertionError(contract)
        except ValueError as exc:
            result, state = {"error": str(exc)}, "failed"
        row = {"id":operation_id,"state":state,"result":{"result":result},"contract":contract,"resource":resource}
        tx.put("actions", operation_id, row)
        return row

    def start(self, number=0, name="worker", inputs=None):
        self.update_grant()
        wake = {"topic":"user.spider.mission.turn","payload":{"grant":GRANT,"number":number}}
        return self.store.execute(lambda tx: process.start(tx, self.context, "spider.mission." + name,
                                                           inputs if inputs is not None else {"event":wake}))["id"]

    def run(self, run, stop_when=None):
        for unused in range(450):
            self.store.execute(lambda tx: process.tick(tx, self.context))
            self.clock += .15
            row = self.store.execute(lambda tx: tx.need("runs", run))
            if row["state"] == "failed":
                raise AssertionError(row["result"])
            if row["state"] == "completed" or (stop_when and stop_when(row)):
                return row
        raise AssertionError("process did not reach expected state")

    def successors(self):
        return self.store.execute(lambda tx: [e["payload"] for e in tx.rows("events")
                                              if e["topic"] == "user.spider.mission.turn"])


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture(self)

    def test_only_the_current_owner_revision_can_authorize(self):
        row = dict(self.f.grant, key="spider.mission.activation", type="robot_mission_activation",
                   author="owner", writer="site-id:site:boot")
        document = {"heads": [GRANT], "revisions": [row]}
        self.assertEqual(owner_grant(document, "owner", "site-id"), row)
        self.assertIsNone(owner_grant(document, "other-owner", "site-id"))
        self.assertIsNone(owner_grant(document, "owner", "other-site"))
        self.assertIsNone(owner_grant(dict(document, heads=[GRANT, "conflict"]), "owner", "site-id"))

    def test_relocalization_or_wrong_robot_invalidates_the_first_step(self):
        cache = ObservationCache(self.f.projection, None, None)
        frame = cache.snapshot("room", BOUNDS, None)
        baseline = prepare(frame, "room", self.f.clock)
        proposal = {"candidate": baseline["planner_context"]["candidates"][0], "baseline": baseline["frame"]}
        self.f.clock += .2
        newest = cache.snapshot("room", BOUNDS, None)
        self.assertTrue(guard(proposal, newest, "room", self.f.clock)["allowed"])
        for change in [{"pose_epoch":"new"}, {"stream_epoch":"new"}, {"robot_id":"rover"},
                       {"local_map_id":"different"}, {"stopped":False}, {"counted_gait_ready":False}]:
            self.assertFalse(guard(proposal, dict(newest, **change), "room", self.f.clock)["allowed"])

    def test_publication_is_inert_and_disabled_wake_has_no_io(self):
        self.assertEqual(self.f.store.execute(lambda tx: (tx.rows("runs"), tx.rows("subscriptions"))), ([], []))
        self.f.grant["body"]["enabled"] = False
        self.f.run(self.f.start())
        self.assertEqual((self.f.calls, self.f.successors()), ([], []))

    def test_ambiguous_grant_and_disabled_direct_children(self):
        self.f.duplicate_heads = True
        self.f.run(self.f.start())
        self.assertEqual(self.f.calls, [])
        self.f.duplicate_heads = False
        self.f.grant["body"]["enabled"] = False
        inputs = {"turn": {}, "grant": GRANT, "world":"room", "bounds":BOUNDS}
        for child, extra in [("gait", {"proposal":{}}), ("turn", {"objective":{}})]:
            self.f.run(self.f.start(name=child, inputs=dict(inputs, **extra)))
        self.assertEqual(self.f.calls, [])

    def test_mapping_multiple_turns_single_steps_and_persistent_checkpoint(self):
        self.f.run(self.f.start())
        self.f.run(self.f.start(self.f.successors()[0]["number"]))
        self.assertEqual(len(self.f.effects), 2)
        for move in self.f.effects:
            self.assertIn(move["action"], {"forward", "backward", "shift_left", "shift_right"})
            self.assertEqual((move["steps"], move["mode"], move["robot_id"]), (1, "walk", "spider"))
        for plan in self.f.plans:
            self.assertEqual((plan["objective"]["mode"], plan["model"], plan["coding"]),
                             ("mapping", "qwen3.5-9b", False))
        self.assertEqual(self.f.plans[0]["observation"]["recent_turns"], [])
        self.assertEqual(self.f.plans[1]["observation"]["recent_turns"][0]["gains"]["new_cells"], 2)
        checkpoints = [c for c in self.f.calls if c[0] == "robot.map.checkpoint:1"]
        self.assertEqual(len(checkpoints), 2)
        self.assertEqual(self.f.successors(), [{"grant": GRANT, "number": n} for n in (1,2)])

    def test_highest_eligible_mission_across_pages_and_evidence(self):
        self.f.paged = True
        self.f.add_mission("low", "low")
        self.f.add_mission("high", "high")
        self.f.add_mission("blocked", "critical", dependencies=["low"])
        self.f.mission_evidence = {"Threshold observation":"frame:123"}
        self.f.run(self.f.start())
        self.assertEqual(self.f.plans[0]["objective"]["id"], "high")
        self.assertEqual([row["id"] for row in self.f.rows if row["status"] == "completed"], ["high"])

    def test_no_mission_completion_from_a_model_or_gait(self):
        self.f.add_mission()
        self.f.run(self.f.start())
        self.assertEqual(self.f.rows[0]["status"], "queue")

    def test_preempt_idle_if_mission_arrives_during_inference(self):
        self.f.on_plan = self.f.add_mission
        self.f.run(self.f.start())
        self.assertEqual(self.f.effects, [])
        self.assertEqual(self.f.successors()[0]["number"], 1)

    def test_changed_mission_revision_preempts(self):
        self.f.add_mission()
        self.f.on_plan = lambda: self.f.rows[0].update(revision=2)
        self.f.run(self.f.start())
        self.assertEqual(self.f.effects, [])

    def test_owner_pause_during_inference(self):
        self.f.on_plan = lambda: self.f.grant["body"].update(enabled=False)
        self.f.run(self.f.start())
        self.assertEqual((self.f.effects, self.f.successors()), ([], []))

    def test_unlocalized_and_stale_observations_are_stationary(self):
        self.f.stale = True
        self.f.run(self.f.start())
        self.f.stale, self.f.no_pose = False, True
        self.f.run(self.f.start(1))
        self.assertEqual((self.f.plans, self.f.effects), ([], []))

    def test_unknown_candidate_and_changed_directional_clearance(self):
        self.f.bad_plan = True
        self.f.run(self.f.start())
        self.f.bad_plan, self.f.block_path = False, True
        self.f.frame_count = 0
        self.f.run(self.f.start(1))
        self.assertEqual(self.f.effects, [])

    def test_no_quality_gain_and_checkpoint_map_mismatch(self):
        self.f.no_growth = True
        self.f.run(self.f.start())
        self.assertFalse(any(c[0] == "robot.map.checkpoint:1" for c in self.f.calls))
        self.f.no_growth, self.f.wrong_checkpoint = False, True
        self.f.add_mission()
        self.f.mission_evidence = {"Threshold observation":"frame:123"}
        self.f.run(self.f.start(1))
        self.assertEqual(self.f.rows[0]["status"], "queue")

    def test_duplicate_wakes_and_ledger_restart(self):
        first, duplicate = self.f.start(), self.f.start()
        self.f.run(first)
        self.f.run(duplicate)
        self.f.activities.ledger = TurnLedger(self.f.ledger.path)
        self.f.run(self.f.start())
        self.assertEqual((len(self.f.effects), len(self.f.successors())), (1, 1))

    def test_uncertain_physical_effect_parks_and_never_replays(self):
        self.f.drop_walk_reply = True
        run = self.f.start()
        row = self.f.run(run, lambda r: r["tokens"][0]["at"] == "await_receipt")
        self.assertEqual(row["state"], "running")
        self.f.run(self.f.start())
        self.assertEqual((len(self.f.effects), self.f.successors()), (1, []))
        turn = next(c[2]["data"]["turn"] for c in self.f.calls
                    if c[0] == "robot.mission.queue:1" and c[2]["action"] == "quarantine")
        session = next(c[2]["data"]["session"] for c in self.f.calls
                       if c[0] == "robot.mission.observation:1" and c[2]["action"] == "guard")
        self.f.reconciliation = {"turn": turn, "session_id": session["session_id"], "generation": session["generation"],
                                 "original_effect_resolved":True,
                                 "stopped":True, "source_receipt":"actuator:original-reconciled"}
        self.f.run(run)
        self.assertEqual((len(self.f.effects), len(self.f.successors())), (1, 1))

    def test_unavailable_queue_never_means_empty(self):
        self.f.add_mission()
        self.f.reads_fail = 1
        self.f.run(self.f.start())
        self.assertEqual([p["objective"]["mode"] for p in self.f.plans], ["mission"])

    def test_unconfirmed_stop_cancels_original_and_holds(self):
        self.f.run_state = "running"
        self.f.run(self.f.start(), lambda r: r["tokens"][0]["at"] == "await_receipt")
        actions = [c[2]["action"] for c in self.f.calls if c[0] == "robot.session.control:1"]
        self.assertEqual(actions.count("robot.motion.command"), 1)
        self.assertIn("robot.run.cancel", actions)
        self.assertEqual(self.f.successors(), [])


if __name__ == "__main__":
    unittest.main()
