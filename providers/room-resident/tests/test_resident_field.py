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

    def choose(self, name="search", *, delayed=False, limit=None, physical=False):
        f = self.f
        snapshot, goal, self.mode = field_selection.fixture(name)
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
        self.assertEqual(f.choose("Ask Quinn to compose text from context and "+prefix[self.mode]), "authoring")
        self.assertTrue(self.arrived.wait(2))
        self.operation = self.requests[-1]["operationId"]
        if not delayed:
            self.wait()

    def send(self):
        self.assertIsNotNone(self.w.s.get("activity"), self.f.view())
        self.assertEqual(self.f.view()["inFlight"], self.operation)
        cmd = self.f.pair(self.ui)
        self.assertIsNotNone(cmd, self.f.view())
        self.assertEqual(cmd["id"], self.operation)
        self.assertIsNone(self.f.pair(self.ui))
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
        self.assertIsNone(self.w.s.get("activity"))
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
        self.f.delegate("A new goal")
        self.wait()
        self.assertIsNone(self.w.s.get("activity"))
        self.assertNotIn("earlierOperationInFlight", self.f.view())
        self.assertEqual(self.f.view()["priorWork"]["latest"]["operation"], self.operation)
        self.assertEqual(self.f.view()["outcomes"], 0)

    def test_changed_after_admission(self):
        self.choose()
        self.f.delegate("Do something else now")
        self.assertIsNone(self.f.pair(self.ui))
        self.assertIsNone(self.w.s.get("activity"))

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
