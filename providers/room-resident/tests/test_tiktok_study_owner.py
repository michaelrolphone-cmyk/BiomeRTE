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
        self.key = 'one'

    def friends(self):
        if self.roster is None:
            raise android.StudyUnavailable("No roster")
        yield from self.roster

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
        self.assertEqual(12, len(set(phone.calls)))
        self.assertEqual(12, len(phone.calls))
        self.assertEqual(4, sum(manual for _, _, manual in phone.calls))
        self.assertTrue(all(name != "@other" for name, _, _ in phone.calls[:8]))
        self.request("remove", "chosen")
        self.request("remove", "mutual")
        phone.calls.clear()
        self.night().sweep(phone)
        self.assertEqual({"@other", "@mutual"}, {c[0] for c in phone.calls})
        row = self.request("detail", "chosen")
        self.assertFalse(row["requested"])
        self.assertEqual(3, row["retained"])
        self.assertEqual("private", row["sections"]["likes"]["status"])
        self.assertIn("@chosen", row["overview"])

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
