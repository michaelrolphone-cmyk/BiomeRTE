"""Requests use the real Room HTTP server and vault with an isolated home."""
from contextlib import closing
from datetime import datetime
import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import resident_sleep
import server
import tiktok_study as study
import tiktok_study_android as android
import tiktok_study_notes as notes


class Android:
    def __init__(self, roster=()):
        self.roster = roster
        self.calls = []
        self.follow_checks=[]
        self.key = 'one'

    def friends(self):
        if self.roster is None:
            raise android.StudyUnavailable("No roster")
        yield from self.roster

    def ensure_follow(self,handle,added):
        self.follow_checks.append((handle,added))

    def items(self, handle, section, known, *, requested=False):
        self.calls.append((handle, section, requested))
        if section == "likes":
            raise android.Hidden()
        if self.key not in known:
            yield dict(key=self.key, followed="@author", frames=["frame"], playback="clock", watchedSeconds=5)


class OwnerProfiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.now = datetime(2026, 12, 31, 1, tzinfo=resident_sleep.ZONE).timestamp()
        self.start()
        def analyze(service, name, section, item, check):
            check()
            return dict(description="A blue kite", uncertainty="", model="Qwen",
                        **{key: "kite" for key in notes.SECTIONS[section][1]})
        fake = patch.multiple(notes, analyze=analyze, summarize=lambda *a, **kw: {})
        fake.start()
        self.addCleanup(fake.stop)

    def start(self):
        self.s = server.Resident(self.data)
        self.w = self.s.world
        self.http = server.Server(self.s, 0)
        threading.Thread(target=self.http.serve_forever, args=(.01,), daemon=True).start()
        self.addCleanup(self.w.db.close)
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.addCleanup(self.s.stop.set)

    def request(self, action, handle=None, role="owner", **kw):
        payload = json.dumps(dict(operation="tiktok-study", action=action, handle=handle, **kw))
        with closing(http.client.HTTPConnection(*self.http.server_address, timeout=4)) as conn:
            conn.request("POST", "/api/memory", payload,
                         {"Authorization": "Bearer " + self.s.keys[role], "Content-Type": "application/json"})
            res = conn.getresponse()
            if role != "owner":
                self.assertEqual(res.status, 403)
                return
            self.assertEqual(res.status, 200)
            return json.loads(res.read())

    def night(self):
        self.w.s["paused"] = False
        return study.Study(self.s, resident_sleep.window(self.w, self.now), clock=lambda: self.now)

    def test_owner_only_validation_persistence_and_no_daytime_side_effects(self):
        for role in ("renderer", "phone", "coach"):
            self.request("add", "@other", role=role)
        for value in ("", "a.", "@@wrong", "abc/def", "https://tiktok.com/@example", "x"*25, 12, "a b"):
            self.assertIn("error", self.request("add", value))
        self.assertEqual([], self.request("list")["accounts"])
        before = self.s.epoch
        self.request("add", "  ExAmple.1  ")
        row, = self.request("add", "@example.1")["accounts"]
        self.assertEqual("@example.1", row["handle"])
        self.assertTrue(row["requested"])
        self.assertEqual("Queued for sleep", row["phase"])
        self.assertEqual(row["relationship"],dict(status="queued",observedAt=None))
        self.assertEqual(before, self.s.epoch)
        self.assertIn("error", self.request("ask", "example.1", question="What did they post?"))
        self.assertFalse(getattr(self.s, "tiktok_study_worker", None))
        self.http.shutdown()
        self.s.stop.set()
        self.w.db.close()
        self.start()
        self.assertEqual([row], self.request("list")["accounts"])
        self.assertEqual([], self.request("remove", "example.1")["accounts"])

    def test_request_and_mutual_share_one_checkpoint_and_removal_keeps_history(self):
        phone = Android(["@Mutual", "@other"])
        self.request("add", "chosen")
        self.request("add", "mutual")
        self.assertEqual(3, self.night().sweep(phone))
        self.assertEqual({name for name,_ in phone.follow_checks},{"@chosen","@mutual"})
        self.assertEqual(12, len(set(phone.calls)))
        self.assertEqual(12, len(phone.calls))
        self.assertEqual(4, sum(manual for _, _, manual in phone.calls))
        self.assertTrue(all(name != "@other" for name, _, _ in phone.calls[:8]))
        self.request("remove", "chosen")
        self.request("remove", "mutual")
        phone.calls.clear();phone.follow_checks.clear()
        self.night().sweep(phone)
        self.assertEqual(phone.follow_checks,[])
        self.assertEqual({"@other", "@mutual"}, {c[0] for c in phone.calls})
        row = self.request("detail", "chosen")
        self.assertFalse(row["requested"])
        self.assertEqual(3, row["retained"])
        self.assertEqual("private", row["sections"]["likes"]["status"])
        self.assertIn("@chosen", row["overview"])

    def test_authenticated_owner_add_queues_only_new_explicit_follow(self):
        self.request("list")
        with self.w.lock,self.w.db:
            # Existing nomination from the old read-only profiler has no
            # follow authority. Discovered accounts have none either.
            self.w.db.execute("INSERT INTO tiktok_study_requests VALUES(?,?)",("@old",1.))
        self.request("add","@Chosen")
        self.request("add","chosen")
        phone=Android(["@discovered"])
        self.night().sweep(phone)
        self.assertEqual([name for name,_ in phone.follow_checks],["@chosen"])
        self.assertEqual([tuple(row) for row in self.w.db.execute("SELECT handle,operation,status FROM tiktok_study_follow_requests")],
                         [("@chosen",None,"queued")])
        self.assertNotIn("relationship",self.request("detail","old"))
        self.assertNotIn("relationship",self.request("detail","discovered"))

    def test_owner_add_through_real_adapter_one_shot_receipt(self):
        from test_tiktok_study_android import Bridge
        self.request("add","Chosen")
        bridge=Bridge();bridge.device_mode="physical";bridge.result=bridge.opened="@chosen";bridge.paint()
        bridge.world.db=self.w.db
        added=self.w.db.execute("SELECT added FROM tiktok_study_requests WHERE handle=?",("@chosen",)).fetchone()[0]
        with patch("resident_sleep.asleep",return_value=True):
            browser=android.Browser(bridge,lambda:None)
            self.assertEqual(browser.ensure_follow("@chosen",added),"following")
            self.assertEqual(browser.ensure_follow("@chosen",added),"following")
        row=self.request("detail","chosen")
        self.assertEqual(row["relationship"]["status"],"following")
        self.assertIsNotNone(row["relationship"]["observedAt"])
        self.assertEqual(row["phase"],"Queued for sleep") # no profile facts claimed
        self.assertEqual(sum(p=="requested" and verb=="tap" and data["x"]==500 for p,verb,data in bridge.trace),1)

    def test_manual_route_without_roster_and_archive_of_newer_overview_source(self):
        self.request("add", "chosen")
        phone = Android(None)
        self.night().sweep(phone)
        phone.key = "two"
        self.night().sweep(phone)
        row = self.request("detail", "chosen")
        self.assertEqual(6, row["retained"])
        self.assertIn("@chosen", row["overview"])
        with self.w.lock, self.w.db:
            self.w.db.execute("UPDATE vault_notes SET archived=1 WHERE id=(SELECT max(note) FROM tiktok_study_items)")
        row = self.request("detail", "chosen")
        self.assertEqual(5, row["retained"])
        self.assertFalse(row["overview"])

    def test_removing_active_request_cancels_before_fact_commit(self):
        self.request("add", "chosen")
        def cancel(*args):
            self.request("remove", "chosen")
            args[-1]()
            self.fail("Study should have stopped")
        with patch.object(notes, "analyze", cancel), self.assertRaises(study.Interrupted):
            self.night().sweep(Android())
        self.assertIsNone(self.s.tiktok_active_subject)
        self.assertEqual(0, self.request("detail", "chosen")["retained"])
        self.assertEqual(0, self.night().sweep(Android()))

    def test_question_wait_is_off_lock_and_ticket_is_bound_to_account_and_live_note(self):
        self.request("add", "chosen")
        self.night().sweep(Android(["@second"]))
        started, release = threading.Event(), threading.Event()
        def model(service, check, config, guide, data, schema, lane):
            assert lane == "tiktok-question" and data["handle"] == "@chosen"
            started.set()
            release.wait(3)
            return dict(answer="A blue kite.", sources=[data["notes"][0]["id"]])
        with patch.object(notes, "_ask", model):
            job = self.request("ask", "chosen", question="What do the posts show?")
            self.assertEqual("pending", job["status"])
            ticket = job["ticket"]
            try:
                self.assertTrue(started.wait(2))
                self.assertIn("error", self.request("result", "second", ticket=ticket))
                self.assertEqual(job, self.request("result", "chosen", ticket=ticket))
            finally:
                release.set()
            until = time.monotonic() + 3
            while time.monotonic() < until:
                reply = self.request("result", "chosen", ticket=ticket)
                if reply.get("status") != "pending":
                    break
                time.sleep(.01)
        self.assertEqual("complete", reply.get("status"), reply)
        self.assertEqual("A blue kite.", reply["answer"])
        self.assertTrue(self.request("detail", "chosen", displayTicket=ticket)["answerCurrent"])
        source, = reply["sources"]
        self.assertIn("blue kite", source["text"])
        with self.w.lock, self.w.db:
            self.w.db.execute("UPDATE vault_notes SET archived=1 WHERE id=?", (source["id"],))
        self.assertFalse(self.request("detail", "chosen", displayTicket=ticket)["answerCurrent"])
        self.assertIn("error", self.request("result", "chosen", ticket=ticket))

    def test_discussions_isolate_context_across_switching_and_restart(self):
        self.request("add","chosen")
        self.night().sweep(Android())
        a=self.request("thread-new","chosen")["thread"]["id"]
        b=self.request("thread-new","chosen")["thread"]["id"]
        first=threading.Event();release=threading.Event();seen=[]
        def answer(service,name,question,check,history=()):
            seen.append((question,list(history)))
            if question=="First discussion":
                first.set();release.wait(3)
            return dict(answer="Answer to "+question,sources=[])
        def done(thread):
            deadline=time.monotonic()+3
            while time.monotonic()<deadline:
                turns=self.request("thread-detail","chosen",thread=thread)["thread"]["turns"]
                if turns and all(t["status"]!="pending" for t in turns):return turns
                time.sleep(.01)
            self.fail("Discussion did not finish")
        with patch("tiktok_study_questions.answer",answer):
            t=self.request("ask","chosen",thread=a,question="First discussion")
            try:
                self.assertTrue(first.wait(2))
                self.request("ask","chosen",thread=b,question="Second discussion")
                self.request("ask","chosen",thread=a,question="Follow-up")
                self.assertEqual(2,len(self.request("thread-list","chosen")["threads"]))
                self.assertEqual(1,len(self.request("thread-detail","chosen",thread=b)["thread"]["turns"]))
                self.assertIn("error",self.request("thread-detail","other",thread=a))
                self.assertEqual(t,self.request("result","chosen",ticket=t["ticket"]))
            finally:release.set()
            self.assertEqual(["First discussion","Follow-up"],[x["question"] for x in done(a)])
            self.assertEqual(["Second discussion"],[x["question"] for x in done(b)])
        self.assertEqual(seen,[("First discussion",[]),("Second discussion",[]),
            ("Follow-up",[dict(question="First discussion",answer="Answer to First discussion",sources=[])])])
        self.request("thread-save","chosen",thread=a,title="My saved discussion")
        self.http.shutdown();self.s.stop.set();self.w.db.close();self.start()
        self.assertEqual(self.request("thread-detail","chosen",thread=a)["thread"]["title"],"My saved discussion")
        self.assertEqual(len(self.request("thread-detail","chosen",thread=a)["thread"]["turns"]),2)
        self.assertEqual(len(self.request("thread-detail","chosen",thread=b)["thread"]["turns"]),1)
