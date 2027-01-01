"""Real SQLite/Vault restart tests. Android and model boundaries are replayed."""
from datetime import datetime
from pathlib import Path
import sqlite3
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import resident_priority
import resident_sleep
import tiktok_study as study
import tiktok_study_android as android
import tiktok_study_notes as notes
import vault


class Replay:
    def __init__(self):
        self.roster = ["@Alex", "@alex"]
        self.content = {s: ["same"] for s in study.SECTIONS}
        self.opened = []
        self.sections = []

    def friends(self):
        yield from self.roster

    def items(self, handle, section, known):
        self.sections.append((handle, section))
        for key in self.content[section]:
            if isinstance(key, Exception):
                raise key
            if key in known:
                continue
            self.opened.append((handle, section, key))
            yield dict(key=key, followed="@someone", text="RAW SCREEN", frames=["RAW PHOTO"],
                       playback="clock", watchedSeconds=4)


class StudyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"room.sqlite"
        self.now = datetime(2026, 12, 10, 1, tzinfo=resident_sleep.ZONE).timestamp()
        dev = SimpleNamespace(session="phone", manual=None, live_observation=lambda: True,
                              ui=dict(device="play", physical=False))
        self.w = SimpleNamespace(sleep_start="00:00", sleep_generation=1, device=dev,
                                 s=dict(paused=False), lock=threading.RLock())
        self.s = SimpleNamespace(data=self.path.parent,world=self.w, epoch=4, stop=threading.Event(), brain={},
                                 model_priority=resident_priority.Priority())
        self.open()
        self.device = Replay()
        a = patch.object(notes, "analyze", side_effect=self.analysis)
        self.analyze = a.start()
        self.addCleanup(a.stop)
        b = patch.object(notes, "summarize", side_effect=self.summary)
        self.summarize = b.start()
        self.addCleanup(b.stop)

    def open(self):
        self.db = self.w.db = sqlite3.connect(self.path, check_same_thread=False)
        self.addCleanup(self.db.close)
        with self.db:
            self.w.vault = vault.Vault(self.db, self.path)
        self.night = resident_sleep.window(self.w, self.now)
        self.job = study.Study(self.s, self.night, clock=lambda: self.now)

    def next_night(self):
        self.db.close()
        self.now = self.night["nextStart"] + 10
        self.w.sleep_generation += 2
        self.s.epoch += 2
        self.open()

    def analysis(self, service, handle, section, item, check):
        check()
        self.assertFalse(self.db.in_transaction)
        return dict(description="Plays the violin", model="Qwen", uncertainty="context limited",
                    **{field:"music" for field in notes.SECTIONS[section][1]})

    def summary(self, service, handle, facts, coverage, check, cache):
        check()
        self.assertFalse(self.db.in_transaction)
        return {"posts": {"topics": dict(text="music", sources=[facts[0]["id"]])}}

    def count(self, table="tiktok_study_items"):
        return self.db.execute("SELECT count(*) FROM " + table).fetchone()[0]

    def _tail_mode(self):
        import quinn_study_burst as b
        mode=dict(enabled=True,burst="fixture-tail",lease=123,model=b.MODEL,threshold=30,finalBatch="resume")
        b.mode_path(self.s.data).parent.mkdir(exist_ok=True)
        b._atomic(b.mode_path(self.s.data),mode)
        b._atomic(b.receipt_path(self.s.data),dict(burst=mode["burst"],lease=mode["lease"],model=b.MODEL,
                  modelSHA256=b.MODEL_SHA,projectorSHA256=b.PROJECTOR_SHA))
        return b

    def test_final_tail_receipt_only_after_full_profile_and_local_compaction(self):
        b=self._tail_mode()
        self.job.sweep(self.device)
        receipt=b._read(b.producer_complete_path(self.s.data))
        self.assertEqual("fixture-tail",receipt["burst"])
        self.assertEqual("@alex",receipt["handle"])
        self.assertEqual(self.night["id"],receipt["night"])
        self.assertIsNone(receipt["nominationAdded"])
        self.assertEqual(dict.fromkeys(study.SECTIONS,"complete"),receipt["sections"])
        self.assertEqual("complete",receipt["compaction"])
        self.assertEqual(1,self.count("tiktok_study_profiles"))

    def test_final_tail_receipt_not_on_incomplete_or_interrupted_producer(self):
        b=self._tail_mode()
        self.device.content["posts"]=[android.StudyUnavailable("Navigation target missing")]
        with patch.object(self.job,"_capture_retry_source",return_value=False):
            self.job.sweep(self.device)
        self.assertIsNone(b._read(b.producer_complete_path(self.s.data)))
        self.device.content["posts"]=[study.Interrupted()]
        self.job=study.Study(self.s,self.night,clock=lambda:self.now)
        with self.assertRaises(study.Interrupted):self.job.sweep(self.device)
        self.assertIsNone(b._read(b.producer_complete_path(self.s.data)))

    def test_final_tail_receipt_uses_verified_preceding_section_on_resume(self):
        b=self._tail_mode()
        with self.db:study.initialize(self.db)
        self.job.scan(self.device,"@alex","posts",1)
        self.assertIsNone(b._read(b.producer_complete_path(self.s.data)))
        self.job._pipeline_profile(self.device,"@alex",study.SECTIONS[1:],1)
        receipt=b._read(b.producer_complete_path(self.s.data))
        self.assertEqual(dict.fromkeys(study.SECTIONS,"complete"),receipt["sections"])
        self.assertEqual("pending",receipt["compaction"])
        self.job.compact("@alex",1)
        self.assertEqual("complete",b._read(b.producer_complete_path(self.s.data))["compaction"])

    def test_pipeline_runs_ahead_and_preserves_prepared_owner_pause(self):
        from tiktok_study_prepared import PreparedStore
        self.device.content["posts"]=["a","b","c"]
        first_started=threading.Event();third_captured=threading.Event()
        opened=[]
        def items(handle,section,known):
            for key in self.device.content[section]:
                if key in known:continue
                opened.append(key)
                if key=="b":self.assertTrue(first_started.wait(2))
                if key=="c":third_captured.set()
                yield dict(key=key,followed="@someone",text="RAW SCREEN",frames=["RAW PHOTO"])
        self.device.items=items
        def analyze(*args):
            key=args[3]["key"]
            if key=="a":
                first_started.set()
                self.assertTrue(third_captured.wait(2))
                self.assertTrue(self.s.tiktok_study_status["pipeline"]["overlapObserved"])
                self.w.s["paused"]=True;self.w.s["pauseTime"]=self.now
                args[-1]()
            return self.analysis(*args)
        self.analyze.side_effect=analyze
        with self.assertRaises(study.Interrupted):self.job.sweep(self.device)
        self.assertEqual(1,self.count())
        cache=PreparedStore(self.s.data)
        rows=cache.records("@alex","posts")
        self.assertIn("b",[x["key"] for x in rows])
        self.assertIn("c",[x["key"] for x in rows])
        self.assertFalse(self.s.tiktok_study_phone_owned)
        self.w.s["paused"]=False
        # New Study instance (ordinary restart) loads the same durable
        # prepared records, not a new native clip replay.
        self.job=study.Study(self.s,self.night,clock=lambda:self.now)
        self.analyze.side_effect=self.analysis
        self.job.sweep(self.device)
        self.assertEqual(1,opened.count("b"));self.assertEqual(1,opened.count("c"))
        rows=self.db.execute("SELECT item FROM tiktok_study_items WHERE section='posts' ORDER BY note").fetchall()
        self.assertEqual([("a",),("b",),("c",)],rows)
        self.assertFalse(cache.records())

    def test_producer_recovers_distinct_native_grid_while_consumer_busy(self):
        first=threading.Event();retried=threading.Event();attempts=[]
        self.device.content["posts"]=["a","b"]
        def items(handle,section,known):
            if section!="posts":
                yield from ()
                return
            attempts.append(set(known))
            if len(attempts)==1:
                yield dict(key="a",frames=["RAW PHOTO"])
                self.assertTrue(first.wait(2))
                raise android.StudyUnavailable("Observed Android navigation target changed; reobserve")
            self.assertIn("a",known)
            retried.set()
            yield dict(key="b",frames=["RAW PHOTO"])
        self.device.items=items
        def analyze(*args):
            if args[3]["key"]=="a":
                first.set()
                self.assertTrue(retried.wait(2))
                self.assertTrue(self.s.tiktok_study_status["pipeline"]["analysisActive"])
            return self.analysis(*args)
        self.analyze.side_effect=analyze
        with patch.object(self.job,"_capture_retry_source",return_value=True):
            self.job.sweep(self.device)
        self.assertEqual(2,self.count());self.assertEqual(2,len(attempts))
        self.assertEqual(0,self.job.failures)
        self.assertEqual([],list((self.s.data/"tiktok-study-prepared").glob("*.meta")))

    def test_native_recovery_requires_exact_profile_and_distinct_source(self):
        b=object.__new__(android.Browser)
        ui=dict(package="com.zhiliaoapp.musically",view="view-a",surface="surface",focusWindow={"windowId":1})
        b._read=lambda **kw:(ui,b"frame")
        seen=set();exc=android.StudyUnavailable("Observed Android navigation target changed; reobserve")
        with patch.object(android,"_eligible",return_value=True),patch.object(android,"_header",return_value="@alex"), \
             patch.object(android,"_active",return_value=True),patch.object(android,"_study_list_region",return_value={"id":"grid"}):
            self.assertTrue(self.job._capture_retry_source(b,"@alex","posts",exc,seen))
            self.assertFalse(self.job._capture_retry_source(b,"@alex","posts",exc,seen))
            ui["view"]="view-b"
            self.assertTrue(self.job._capture_retry_source(b,"@alex","posts",exc,seen))
            self.assertFalse(self.job._capture_retry_source(b,"@other","posts",exc,seen))
            # Same semantic source is eligible again only after genuine
            # new paired transport evidence while Quinn is still active.
            self.job.pipeline={"analysisActive":True}
            ui.update(frameSequence=20,capturedAt=100.,bridgeInstance="paired")
            frames=iter([dict(ui),dict(ui,frameSequence=21,capturedAt=101.)])
            b._read=lambda **kw:(next(frames),b"frame")
            self.assertTrue(self.job._capture_retry_source(b,"@alex","posts",exc,seen))

    def test_identity_is_per_friend_and_section_and_refresh_inserts_only_new(self):
        self.device.roster.append("@b")
        self.job.sweep(self.device)
        self.assertEqual((8,2), (self.count(), self.count("tiktok_study_profiles")))
        self.assertEqual(self.job.failures, 0)
        self.assertEqual(self.count("vault_links"), 8)
        self.next_night()
        self.device.roster = ["@alex"]  # No longer mutual with b.
        self.device.content["likes"].insert(0, "new-at-top")
        self.device.opened.clear()
        self.job.sweep(self.device)
        self.assertEqual([("@alex","likes","new-at-top")], self.device.opened)
        self.job.sweep(self.device)
        self.assertEqual((9,3,11), (self.analyze.call_count, self.summarize.call_count,
                                   self.count("vault_notes")))
        with self.w.lock:
            self.w.vault.export()
        md = "\n".join(p.read_text() for p in (self.path.parent/"Memory").glob("*.md"))
        self.assertIn("[[Note-", md)
        self.assertIn("profile overview", md)
        self.assertNotIn("RAW", md)

    def test_wake_after_model_and_reorder(self):
        self.device.content["posts"] = ["a","b","c"]
        def wake(*args):
            result = self.analysis(*args)
            if args[3]["key"] == "b":
                self.now = self.night["end"]
            return result
        self.analyze.side_effect = wake
        with self.assertRaises(study.Interrupted):
            self.job.sweep(self.device)
        self.assertEqual((1,1), (self.count(), self.count("vault_notes")))
        self.next_night()
        self.analyze.side_effect = self.analysis
        self.device.opened.clear()
        self.device.content["posts"] = ["new","b","a","c"]
        self.job.sweep(self.device)
        # Previously fully prepared b/c survive wake/restart. A subsequent
        # verified refresh sees a newly inserted top item without recapture.
        # If the producer had not yet written completed section coverage
        # at wake, this resume itself discovers the new top item; otherwise
        # the next verified refresh discovers it. Never reopen prepared b.
        self.job.sweep(self.device)
        reopened=[k for _,s,k in self.device.opened if s=="posts"]
        self.assertNotIn("b",reopened)
        self.assertEqual(1,reopened.count("new"))
        self.assertLessEqual(reopened.count("c"),1)
        self.assertEqual((7,1), (self.count(), self.count("tiktok_study_profiles")))

    def test_rollback_after_note_before_progress(self):
        original = notes.write_fact
        def fail(*args):
            original(*args)
            raise sqlite3.OperationalError("interrupted insert")
        with patch.object(notes,"write_fact",side_effect=fail):
            self.job.sweep(self.device)
        self.assertEqual((0,0), (self.count(), self.count("vault_notes")))
        self.next_night()
        self.job.sweep(self.device)
        self.assertEqual(4, self.count())

    def test_private_and_stalled_are_distinct_and_are_rechecked(self):
        self.device.content["likes"] = [android.Hidden()]
        self.device.content["reposts"] = ["a",android.StudyUnavailable()]
        self.job.sweep(self.device)
        statuses = dict(self.db.execute("SELECT section,status FROM tiktok_study_scans"))
        self.assertEqual(dict(posts="complete", likes="private", reposts="incomplete"), statuses)
        self.assertEqual(2, self.count())
        self.next_night()
        self.device.content.update(likes=["x"], reposts=["a","b"])
        self.device.sections.clear()
        self.job.sweep(self.device)
        self.assertEqual("reposts", self.device.sections[0][1])
        self.assertEqual(4, self.count())
        self.job.sweep(self.device)  # only a complete refresh revisits prior private section
        self.assertEqual(5, self.count())
        self.assertEqual(1, self.count("tiktok_study_profiles"))

    def test_cache_survives_interrupted_compaction(self):
        def interrupt(*args, cache):
            cache["page"] = {"validated": True}
            self.s.stop.set()
            args[-1]()
        self.summarize.side_effect = interrupt
        with self.assertRaises(study.Interrupted):
            self.job.sweep(self.device)
        self.assertEqual((4,0), (self.count(), self.count("tiktok_study_profiles")))
        self.s.stop.clear()
        self.next_night()
        self.assertEqual({"validated":True}, self.job.get("page"))
        self.summarize.side_effect = self.summary
        self.job.sweep(self.device)
        self.assertEqual((4,1), (self.analyze.call_count, self.count("tiktok_study_profiles")))

    def test_owner_change_while_compacting_invalidates_snapshot(self):
        def archive(*args, **kw):
            result = self.summary(*args, **kw)
            with self.db:
                self.db.execute("UPDATE vault_notes SET archived=1 WHERE id=1")
            return result
        self.summarize.side_effect = archive
        self.job.sweep(self.device)
        self.assertEqual(0, self.count("tiktok_study_profiles"))

    def test_interrupts_on_owner_model_priority_session_schedule_and_daylight(self):
        for obj, key, value in [(self.w.s, "paused", True), (self.s.brain,"imagePriority",True),
                                (vars(self.s.model_priority),"active",True), (self.w.s,"pauseTime",6),
                                (vars(self.w.device),"manual",{"id":1}), (vars(self.w.device),"session","new"),
                                (vars(self.w),"sleep_generation",99)]:
            with patch.dict(obj, {key:value}), self.assertRaises(study.Interrupted):
                self.job.check()
        self.now = self.night["end"]
        with self.assertRaises(study.Interrupted):
            self.job.sweep(self.device)
        self.assertEqual([], self.device.opened)

    def test_new_goal_does_not_cancel_or_enter_the_study(self):
        self.w.s["phoneTask"] = {"goal":"daytime goal"}
        self.s.epoch += 1
        self.job.sweep(self.device)
        self.assertEqual(4, self.count())
        self.assertEqual({"goal":"daytime goal"}, self.w.s["phoneTask"])

    def test_single_worker_and_sleep_review_gap(self):
        with patch.object(study.time, "time", return_value=self.now), \
                patch.object(android,"Browser",return_value=self.device), \
                patch.object(study.Study,"sweep",return_value=0) as sweep:
            with self.w.lock:
                self.assertFalse(study.admit(self.s,self.night,self.now,True))
                self.w.device.ui["physical"] = True
                self.assertFalse(study.admit(self.s,self.night,self.now,False))
                self.w.device.ui["physical"] = False
                self.assertTrue(study.admit(self.s,self.night,self.now,False))
                self.assertTrue(study.admit(self.s,self.night,self.now,False))
            self.s.tiktok_study_worker.join(2)
            self.assertEqual(sweep.call_count, 1)
            with self.w.lock:
                self.assertTrue(study.admit(self.s,self.night,self.now+1,False))
            self.s.tiktok_study_worker.join(2)
            self.assertEqual(sweep.call_count,2)
