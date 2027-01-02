"""The actual owner API, scheduler, ledger and notebook with a replay phone."""
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import tiktok_dm as dm
import tiktok_dm_android as android
import tiktok_dm_memory as memory
import vault


def incoming(text):
    return dict(direction="in", text=text)


class Phone:
    def __init__(self):
        self.rows = [dict(name="A", handle="@first", preview="Morning"),
                     dict(name="B", handle="@second", preview="Hello")]
        self.history = {"@first": [incoming("Morning")], "@second": [incoming("Hello")]}
        self.opened = []
        self.sent = []
        self.on_send = None

    def inbox(self):
        return "@resident", self.rows

    def open_thread(self, row):
        self.peer = row["handle"]
        self.opened.append(self.peer)
        return self.peer

    def messages(self, previous=()):
        return self.history[self.peer].copy()

    def shared_item(self,message,expected,key):
        return None

    def send(self, text, expected, reserve):
        if expected != self.history[self.peer]:
            raise android.Unavailable("changed")
        if not reserve("dm-" + uuid4().hex):
            raise android.Unavailable("disabled")
        self.sent.append((self.peer, text))
        self.history[self.peer].append(dict(direction="out", text=text))
        if self.on_send:
            self.on_send()
        return self.messages()


class Flow(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        path = Path(home.name) / "room.sqlite"
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.addCleanup(self.db.close)
        phone = SimpleNamespace(manual=None, session="play", lineage={}, await_next=False,
            live_observation=lambda: True, ui=dict(package="com.zhiliaoapp.musically", nodes=[]))
        self.w = SimpleNamespace(lock=threading.RLock(), db=self.db, device=phone,
            vault=vault.Vault(self.db, path), sleep_generation=1, s={"paused":False}, dm_active=True)
        self.s = SimpleNamespace(world=self.w, stop=threading.Event(), epoch=0, brain={},
            model_priority=SimpleNamespace(active=False), thought_budget=object())
        self.phone = Phone()
        self.qwen = patch("tiktok_dm_qwen.replies", return_value=["yes"]).start()
        self.addCleanup(patch.stopall)
        self.assertEqual(self.call("list")["conversations"], [])
        self.run_scan()
        self.first, self.second = [r["id"] for r in self.call("list")["conversations"]]
        self.call("set", id=self.first, enabled=True)
        self.run_scan()

    def call(self, action, **data):
        return dm.handle(self.s, dict(action=action, **data))

    def run_scan(self):
        dm.Sweep(self.s).run(self.phone)

    def test_selection_memory_and_inbound_priority(self):
        self.assertEqual(self.phone.opened, ["@first"])
        self.qwen.assert_not_called()
        self.call("set", id=self.second, enabled=True)
        self.run_scan()
        self.phone.rows[1].update(unread=True)
        self.phone.history["@second"].extend([incoming("question one"), incoming("question two")])
        ordinary = Mock()
        self.s.dm_yieldable = {ordinary}
        self.qwen.return_value = ["one", "two", "three", "four"]
        self.run_scan()
        ordinary.cancel.assert_called_once()
        self.assertEqual(self.phone.opened[-2:], ["@second", "@first"])
        self.assertEqual([text for _, text in self.phone.sent], ["one", "two", "three"])
        context = self.qwen.call_args.args[1]
        self.assertEqual(context["new"], [incoming("question one"), incoming("question two")])
        self.assertEqual(context["thread"], [incoming("Hello")])
        self.run_scan()
        self.qwen.assert_called_once()
        self.assertEqual(self.call("history", id=self.second)["messages"], self.phone.history["@second"])
        self.assertEqual(self.call("history", id=self.first)["messages"], [incoming("Morning")])
        self.phone.history["@second"].append(incoming("Again"))
        self.run_scan()
        self.assertEqual(len(self.phone.sent), 6)

    def test_disable_and_sleep_during_generation(self):
        self.phone.history["@first"].append(incoming("Are you there?"))
        def disable(service, context, check):
            self.call("set", id=self.first, enabled=False)
            return ["old answer"]
        self.qwen.side_effect = disable
        with self.assertRaises(dm.Interrupted):
            self.run_scan()
        self.assertEqual(self.phone.sent, [])
        self.call("set", id=self.first, enabled=True)
        self.run_scan()
        self.phone.history["@first"].append(incoming("New question"))
        with patch("resident_sleep.asleep", return_value=False) as sleep:
            def bedtime(service, context, check):
                sleep.return_value = True
                return ["too late"]
            self.qwen.side_effect = bedtime
            with self.assertRaises(dm.Interrupted):
                self.run_scan()
            self.assertEqual(self.phone.sent, [])
            sleep.return_value = False
            self.qwen.side_effect = None
            self.run_scan()
            self.assertEqual(self.phone.sent, [("@first", "yes")])

    def test_send_readback_supersedes_leftover_drafts(self):
        self.phone.history["@first"].append(incoming("one"))
        self.qwen.return_value = ["first", "outdated"]
        self.phone.on_send = lambda: self.phone.history["@first"].append(incoming("two"))
        self.run_scan()
        self.assertEqual(self.phone.sent, [("@first", "first")])
        self.assertEqual(memory.context(self.db, self.first)["new"], [incoming("two")])

    def test_wrong_peer_or_changed_tail_never_sends(self):
        self.phone.history["@first"].append(incoming("one"))
        with patch.object(self.phone, "open_thread", return_value="@other"):
            self.run_scan()
        self.qwen.assert_not_called()
        def change(*args):
            self.phone.history["@first"].append(incoming("two"))
            return ["obsolete"]
        self.qwen.side_effect = change
        self.run_scan()
        self.assertFalse(self.phone.sent)
        self.qwen.side_effect = None
        self.run_scan()
        self.assertEqual(self.qwen.call_args.args[1]["new"], [incoming("one"), incoming("two")])

    def test_watch_on_badge_and_idle_poll_with_no_overlap(self):
        self.w.dm_active = False
        with patch("threading.Thread") as thread, patch("time.monotonic",return_value=50):
            self.s.dm_due = 100
            self.assertFalse(dm.admit(self.s))
            self.w.device.ui["nodes"] = [dict(label="Inbox, 2 new messages", y=930)]
            self.w.device.manual = {"id":"manual"}
            self.assertFalse(dm.admit(self.s))
            self.w.device.manual = None
            with patch("resident_sleep.asleep", return_value=True):
                self.assertFalse(dm.admit(self.s))
            self.assertTrue(dm.admit(self.s))
            self.assertTrue(dm.admit(self.s))
            thread.return_value.start.assert_called_once()
            self.w.dm_active = False
            self.assertFalse(dm.admit(self.s))
            self.call("scan")
            self.assertTrue(dm.admit(self.s))

    def test_no_phone_work_for_disabled_account(self):
        self.call("set", id=self.first, enabled=False)
        self.w.dm_active = False
        self.assertFalse(dm.admit(self.s))
        self.assertTrue("error" in self.call("set", id=self.first, enabled="true"))
        self.assertTrue("error" in self.call("set", id=True, enabled=True))
        self.assertEqual(len(self.call("history", id=self.first)["messages"]), 1)

    def test_end_to_end_worker_releases_phone_and_recovers(self):
        self.phone.history["@first"].append(incoming("retry"))
        with patch("tiktok_dm_android.Browser", return_value=self.phone):
            self.qwen.side_effect = RuntimeError("private")
            dm._worker(dm.Sweep(self.s))
            self.assertFalse(self.w.dm_active)
            self.assertNotIn("private", str(self.call("list")["status"]))
            self.assertTrue(memory.context(self.db, self.first))
            self.w.dm_active = True
            self.qwen.side_effect = None
            dm._worker(dm.Sweep(self.s))
            self.assertEqual(self.phone.sent, [("@first", "yes")])

    def test_sleeping_owner_can_scan_without_a_model_or_cancelling_study_analysis(self):
        import tiktok_study as study
        self.w.dm_active = False
        del self.s.thought_budget
        night = {"id":"sleep", "start":10, "end":100}
        with patch("resident_sleep.asleep", return_value=True), \
             patch("resident_sleep.window", return_value=night), \
             patch("tiktok_dm_android.Browser", return_value=self.phone):
            profiler = study.Study(self.s, night, clock=lambda: 40)
            profiler.check_phone()
            self.w.study_input = {"issued":True}
            self.call("scan")
            self.assertFalse(dm.admit(self.s))
            profiler.check_phone()
            del self.w.study_input
            from types import SimpleNamespace
            self.s.tiktok_study_worker=SimpleNamespace(is_alive=lambda:True)
            self.s.tiktok_study_pipeline_active=True
            self.s.tiktok_study_phone_owned=True
            self.assertFalse(dm.admit(self.s))
            self.s.tiktok_study_phone_owned=False
            self.s.model_priority.active = True
            self.assertTrue(dm.admit(self.s))
            self.s.dm_worker.join(3)
            self.assertEqual(self.call("list")["status"]["phase"], "Inbox checked")
            self.s.model_priority.active = False
            profiler.check()
            with self.assertRaises(study.Interrupted):
                profiler.check_phone()
            study.Study(self.s, night, clock=lambda: 40).check_phone()
            self.assertFalse(self.w.dm_active)
            self.assertFalse(self.w.dm_owner_read)
            self.assertEqual(self.phone.opened, ["@first"])
            self.qwen.assert_not_called()

    def test_restart_resumes_unfinished_owner_selection_only(self):
        self.w.dm_active = False
        self.w.s["paused"] = True
        with patch("resident_sleep.asleep", return_value=True), patch(
                "tiktok_dm_android.Browser", return_value=self.phone):
            self.call("set", id=self.second, enabled=True)
            del self.s.dm_enabled
            self.assertTrue(self.call("list")["active"])
            self.assertEqual(self.s.dm_baselines, {self.second})
            self.assertTrue(dm.admit(self.s))
            self.s.dm_worker.join(3)
            self.assertEqual(self.phone.opened, ["@first", "@second"])
            self.assertTrue(self.call("history", id=self.second)["conversation"]["initialized"])
            self.assertFalse(dm.admit(self.s))
            self.qwen.assert_not_called()

    def test_wake_does_not_upgrade_owner_scan_or_lose_concurrent_selection(self):
        self.w.dm_active = False
        with patch("resident_sleep.asleep", return_value=True) as sleep, \
             patch("tiktok_dm_android.Browser", return_value=self.phone):
            self.call("scan")
            self.phone.history["@first"].append(incoming("new"))
            old_inbox = self.phone.inbox
            def switch():
                self.call("set",id=self.second,enabled=True)
                self.w.sleep_generation += 1
                sleep.return_value = False
                return old_inbox()
            self.phone.inbox = switch
            self.assertTrue(dm.admit(self.s))
            self.s.dm_worker.join(3)
            self.assertTrue(self.call("list")["active"])
            self.phone.inbox = old_inbox
            self.assertTrue(dm.admit(self.s))
            self.s.dm_worker.join(3)
            self.qwen.assert_not_called()
            self.assertTrue(self.call("history", id=self.second)["conversation"]["initialized"])
            self.assertTrue(dm.admit(self.s))
            self.s.dm_worker.join(3)
            self.assertEqual(self.phone.sent, [("@first", "yes")])

    def test_shared_video_context_prepared_once_before_reply_and_reused_after_failure(self):
        self.phone.history["@first"].append(incoming("Watch video"))
        self.s.data=Path(self.db.execute("PRAGMA database_list").fetchone()[2]).parent
        item=dict(frames=["data:image/jpeg;base64,YQ=="],audio=dict(status="speech",segments=[dict(text="Actual audio")]),
                  ocrSamples=[dict(frame=0,text=["Actual text"])],wholeClipText=["Actual text","Later text"])
        seen=[]
        def capture(message,expected,key):
            self.assertEqual(message["text"],"Watch video")
            seen.append(message["seq"]);return dict(item,key=key)
        def semantic(service,handle,section,source,check,shared=False):
            self.assertTrue(shared);self.assertEqual(handle,"@first")
            self.assertEqual(source["wholeClipText"],item["wholeClipText"])
            self.assertEqual(source["audio"],item["audio"])
            return dict(description="A pottery demonstration with actual text and speech.",topics="Ceramics",objects=[])
        def reply(service,context,check):
            self.assertEqual(context["new"],[incoming("Watch video")])
            shared,=context["sharedMedia"]
            self.assertEqual(shared["content"]["topics"],"Ceramics")
            self.assertNotIn("frames",str(shared));return ["I like the pottery!"]
        with patch.object(self.phone,"shared_item",side_effect=capture) as acquisition, \
             patch("tiktok_study_notes.analyze",side_effect=[RuntimeError("interrupted"),dict(description="A pottery demonstration with actual text and speech.",topics="Ceramics",objects=[])]) as analyze:
            self.run_scan()
            self.assertEqual(self.phone.sent,[]);self.qwen.assert_not_called()
            record=memory.media_record(self.db,self.first,seen[0])
            self.assertIsNotNone(record["prepared"]);self.assertIsNone(record["analysis"])
            analyze.side_effect=semantic;self.qwen.side_effect=reply
            self.run_scan()
            acquisition.assert_called_once()
            self.assertEqual(self.phone.sent,[("@first","I like the pottery!")])
            record=memory.media_record(self.db,self.first,seen[0])
            self.assertIsNone(record["prepared"]);self.assertEqual(record["analysis"]["topics"],"Ceramics")
            note=self.db.execute("SELECT body FROM vault_notes WHERE id=?",(memory.get(self.db,self.first)["note"],)).fetchone()[0]
            self.assertIn("pottery demonstration",note)
            self.assertNotIn("base64",note)

    def test_owner_sleep_scan_never_opens_shared_video_or_replies(self):
        self.phone.history["@first"].append(incoming("Watch video"))
        with patch("resident_sleep.asleep",return_value=True),patch.object(self.phone,"shared_item") as media:
            dm.Sweep(self.s,owner_read=True).run(self.phone)
            media.assert_not_called();self.qwen.assert_not_called()
            self.assertEqual(self.phone.sent,[])
