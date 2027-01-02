"""Exercise observation and Send boundaries without a real phone or model."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tiktok_dm_memory as dm
import tiktok_study as study
import tiktok_study_notes as notes
from vault import Vault


def incoming(text, **kw):
    return dict(direction="in", text=text, **kw)


def outgoing(text, **kw):
    return dict(direction="out", text=text, **kw)


class ConversationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name) / "world.db")
        self.db = self.reopen()
        self.db.row_factory = sqlite3.Row
        self.ident = dm.discover(self.db, "@Sophia", [
            dict(name="Sam", handle="@Sam", unread=True, preview="Hi")])[0]["id"]

    def reopen(self):
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        dm.initialize(db)
        return db

    def begin(self, messages=(), **kwargs):
        dm.set_enabled(self.db, self.ident, True)
        return dm.observe(self.db, self.ident, messages, **kwargs)

    def read(self, *messages, **kwargs):
        return dm.observe(self.db, self.ident, messages, **kwargs)

    def prompt(self, **kwargs):
        return dm.context(self.db, self.ident, **kwargs)

    def test_enable_separates_history_from_inbound_batch(self):
        self.assertFalse(dm.get(self.db, self.ident)["enabled"])
        with self.assertRaises(ValueError):
            self.read(incoming("before selection"))
        old = [outgoing("hey"), incoming("yesterday")]
        self.begin(old)
        self.assertIsNone(self.prompt())
        new = [incoming("again"), incoming("again")]
        self.assertEqual(self.read(*old, *new)["pending"], 2)
        self.assertEqual(self.read(*old[1:], *new)["pending"], 2)
        self.assertEqual(dm.history(self.db, self.ident), old + new)
        self.assertEqual(self.prompt()["new"], new)
        self.assertEqual(self.prompt()["thread"], old)
        self.assertNotIn("again", self.prompt()["memory"])
        self.assertEqual(self.read(*new, *new)["pending"], 4)
        with self.assertRaises(dm.Gap):
            self.read(incoming("disconnected page"))
        self.assertEqual(len(dm.history(self.db, self.ident)), 6)

    def test_expanded_history_preserves_older_repeats_without_new_turn(self):
        middle = [outgoing("start"), incoming("again"), incoming("again")]
        self.begin(middle)
        older = [incoming("again"), incoming("again"), outgoing("before")]
        self.read(*older, *middle)
        self.assertIsNone(self.prompt())
        new = [incoming("again"), incoming("again")]
        self.read(*middle, *new)
        self.read(*older, *middle, *new)
        self.assertEqual(dm.history(self.db, self.ident), older + middle + new)
        self.assertEqual(self.prompt()["new"], new)
        self.assertEqual(self.prompt()["thread"], older + middle)
        turn = self.prompt()["turn"]
        self.read(incoming("even older"), *older, *middle, *new)
        self.assertEqual(self.prompt()["turn"], turn)
        self.assertEqual(self.prompt()["new"], new)

    def test_repeated_keyed_text_older_page_and_manual_response(self):
        old = incoming("same", key="a")
        new = incoming("same", key="b")
        self.begin([old])
        with self.assertRaises(dm.Gap):
            self.read(new)
        self.read(old, new)
        self.assertEqual(self.prompt()["new"], [new])
        self.read(new, outgoing("manual"))
        self.assertIsNone(self.prompt())
        self.assertIsNone(self.prompt(turn=2))

    def test_revoke_race_and_later_reenable(self):
        self.begin()
        self.read(incoming("first"))
        before = self.prompt()
        dm.set_enabled(self.db, self.ident, False)
        self.assertFalse(dm.reserve(self.db, self.ident, before["version"], "old", "reply"))
        self.assertIsNone(self.prompt())
        self.begin([incoming("first"), incoming("while off")])
        self.assertIsNone(self.prompt())
        self.read(incoming("while off"), incoming("now"))
        self.assertEqual(self.prompt()["new"], [incoming("now")])
        self.assertFalse(dm.reserve(self.db, self.ident, before["version"], "old", "reply"))
        dm.set_enabled(self.db, self.ident, True)
        self.assertEqual(self.prompt()["new"], [incoming("now")])

    def test_concurrent_dispatch_and_restart_during_uncertain_send(self):
        self.begin()
        self.read(incoming("one"))
        version = self.prompt()["version"]
        self.db.commit()
        barrier = threading.Barrier(2)

        def send(operation):
            db = sqlite3.connect(self.path)
            try:
                barrier.wait()
                with db:
                    return dm.reserve(db, self.ident, version, operation, "answer")
            finally:
                db.close()

        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertCountEqual(workers.map(send, ["a", "b"]), [True, False])
        self.db.close()
        self.db = self.reopen()
        row = self.read(incoming("one"))
        self.assertTrue(row["uncertain"])
        self.assertEqual(row["replies"], 1)
        self.assertIsNone(self.prompt())
        self.assertIsNone(self.prompt(turn=1))
        self.assertFalse(dm.reserve(self.db, self.ident, row["version"], "another", "answer"))
        self.assertEqual(dm.history(self.db, self.ident), [incoming("one")])
        row = self.read(incoming("one"), outgoing("answer"))
        self.assertFalse(row["uncertain"])
        self.assertIsNone(self.prompt())
        self.assertEqual(self.prompt(turn=1)["remaining"], 2)

    def test_late_outgoing_does_not_consume_a_new_prompt(self):
        self.begin()
        first = incoming("first")
        self.read(first)
        initial = self.prompt()
        self.assertTrue(dm.reserve(self.db, self.ident, initial["version"], "one", "previous reply"))
        second, late = incoming("another question"), outgoing("previous reply")
        self.read(first, second, late)
        self.assertIsNone(self.prompt(turn=initial["turn"]))
        self.assertEqual(self.prompt()["new"], [second])
        self.assertEqual(self.prompt()["thread"], [first, late])
        self.assertEqual(self.prompt()["remaining"], 2)
        third = incoming("one more")
        self.read(second, late, third)
        self.assertEqual(self.prompt()["new"], [second, third])
        self.assertEqual(self.prompt()["remaining"], 3)

    def test_three_replies_then_new_inbound_preempts(self):
        self.begin()
        messages = [incoming("one")]
        self.read(*messages)
        first = self.prompt()
        for idx in range(3):
            ctx = self.prompt(turn=first["turn"])
            self.assertEqual(ctx["remaining"], 3 - idx)
            self.assertTrue(dm.reserve(self.db, self.ident, ctx["version"], str(idx), "ok"))
            self.db.commit()
            self.db.close()
            self.db = self.reopen()
            messages.append(outgoing("ok"))
            row = self.read(*messages)
            self.assertEqual(row["replies"], idx + 1)
            self.assertFalse(dm.reserve(self.db, self.ident, row["version"], str(idx), "ok"))
        self.assertIsNone(self.prompt(turn=first["turn"]))
        self.assertFalse(dm.reserve(self.db, self.ident, row["version"], "four", "extra"))
        self.read(*messages, incoming("next"))
        self.assertIsNone(self.prompt(turn=first["turn"]))
        self.assertEqual(self.prompt()["remaining"], 3)
        self.assertEqual(self.prompt()["new"], [incoming("next")])
        next_ctx = self.prompt()
        self.read(incoming("next"), incoming("wait"))
        self.assertFalse(dm.reserve(self.db, self.ident, next_ctx["version"], "stale", "answer"))

    def test_refresh_hides_obsolete_previews_but_keeps_saved_threads(self):
        self.begin([incoming("older chat")])
        dm.set_enabled(self.db, self.ident, False)
        dm.discover(self.db, "@sophia", [dict(name="Former preview")])
        dm.discover(self.db, "@sophia", [dict(name="New row")])
        rows = dm.conversations(self.db)
        self.assertEqual([r["name"] for r in rows], ["New row", "Sam"])
        self.assertFalse(rows[1]["visible"])
        self.assertEqual(dm.history(self.db, self.ident), [incoming("older chat")])

    def test_switch_account_hides_stale_previews_and_keeps_selection_separate(self):
        rows = [dict(name="Sam", handle="@sam"), dict(name="Other")]
        dm.discover(self.db, "@sophia", rows)
        dm.set_enabled(self.db, self.ident, True)
        current = dm.discover(self.db, "@different", rows[:1])[0]
        visible, saved = dm.conversations(self.db)
        self.assertEqual(visible, current)
        self.assertFalse(visible["enabled"])
        self.assertTrue(saved["enabled"])
        self.assertFalse(saved["visible"])
        self.assertEqual(saved["id"], self.ident)
        restored = dm.discover(self.db, "@sophia", rows)[0]
        self.assertTrue(restored["enabled"])
        self.assertEqual(restored["id"], self.ident)

    def test_unverified_routes_and_account_isolation(self):
        name = dict(name="Same name")
        peer = dm.discover(self.db, "@sophia", [name])[0]
        dm.set_enabled(self.db, peer["id"], True)
        with self.assertRaises(ValueError):
            dm.observe(self.db, peer["id"], [incoming("unknown")])
        verified = dm.resolve(self.db, peer["id"], "@Pat")
        self.assertEqual(verified["handle"], "@pat")
        self.assertTrue(verified["enabled"])
        with self.assertRaises(ValueError):
            dm.resolve(self.db, peer["id"], "@else")
        self.assertEqual(dm.discover(self.db, "@sophia", [name])[0]["id"], peer["id"])
        duplicate = dm.discover(self.db, "@sophia", [name, name])
        self.assertEqual(len({r["id"] for r in duplicate}), 2)
        for row in duplicate:
            self.assertTrue(row["ambiguous"])
            with self.assertRaises(ValueError):
                dm.resolve(self.db, row["id"], "@pat")
        other = dm.discover(self.db, "@other", [dict(name="Pat", handle="@pat")])[0]
        self.assertFalse(other["enabled"])
        self.assertNotEqual(other["id"], verified["id"])
        self.assertEqual(dm.conversations(self.db, "@other"), [other])

    def test_inbox_omitting_a_handle_still_verifies_the_previous_peer(self):
        self.begin()
        row = dm.discover(self.db, "@sophia", [dict(name="Sam")])[0]
        self.assertEqual(row["id"], self.ident)
        self.assertTrue(row["enabled"])
        self.assertEqual(row["handle"], "@sam")
        with self.assertRaises(ValueError):
            dm.resolve(self.db, row["id"], "@not_sam")

    def test_reopen_changed_display_name_merges_with_verified_peer(self):
        self.begin([incoming("past")])
        candidate = dm.discover(self.db, "@sophia", [dict(name="New name")])[0]
        dm.set_enabled(self.db, candidate["id"], True)
        merged = dm.resolve(self.db, candidate["id"], "@sam")
        self.assertEqual(merged["id"], self.ident)
        self.assertEqual(len(dm.conversations(self.db)), 1)
        self.assertEqual(dm.history(self.db, self.ident), [incoming("past")])

    def test_nightly_profile_compaction_links_existing_conversation(self):
        book = Vault(self.db, self.path)
        study.initialize(self.db)
        note = self.begin([incoming("Hi")], vault=book)["note"]
        dm.set_enabled(self.db, self.ident, False)
        fact = book._write("TikTok post", "Dancing", "fact", 1, links=[], writer=notes.WRITER)
        self.db.execute("INSERT INTO tiktok_study_items VALUES('@sam','posts','one',?,'{}')", (fact,))
        for section in study.SECTIONS:
            self.db.execute("INSERT INTO tiktok_study_scans VALUES('@sam',?,'complete',1,1)", (section,))
        world = SimpleNamespace(db=self.db, lock=threading.RLock(), vault=book, s={},
                                device=SimpleNamespace(session="one"), sleep_generation=1)
        worker = study.Study(SimpleNamespace(world=world,data=Path(self.path).parent), {"id": "today"})
        with patch.object(worker, "check"), patch.object(notes, "summarize", return_value={}):
            worker.compact("@sam", 1)
        row = dm.get(self.db, self.ident)
        self.assertFalse(row["enabled"])
        self.assertIsNotNone(row["profile"])
        self.assertEqual([x["id"] for x in book._edges(row["profile"], reverse=True)], [note])
        self.assertEqual([x["id"] for x in book._edges(note)], [row["profile"]])
        self.assertIn(f"[[Note-{row['profile']:06d}|", book._markdown(note).decode())
        self.assertIn(f"[[Note-{note:06d}|", book._markdown(row["profile"]).decode())

    def test_note_profile_graph_and_owner_revisions(self):
        book = Vault(self.db, self.path)
        self.db.execute("CREATE TABLE tiktok_study_profiles(handle TEXT PRIMARY KEY, overview INTEGER, revision TEXT)")
        def links(ident):
            return [x["id"] for x in book._edges(ident)]
        old = [incoming("seen"), outgoing("real")]
        row = self.begin(old, vault=book)
        note = row["note"]
        self.assertEqual(links(note), [])
        self.db.execute("INSERT INTO vault_notes(id,body,kind) VALUES(99,'Enjoys dance','person')")
        self.db.execute("INSERT INTO vault_provenance(note_id,writer) VALUES(99,?)", (notes.WRITER,))
        self.db.execute("INSERT INTO tiktok_study_profiles VALUES('@sam',99,'test')")
        dm.link_profile(self.db, book, "@sam")
        self.assertEqual([x["id"] for x in book._edges(99, reverse=True)], [note])
        self.assertEqual(dm.get(self.db, self.ident)["profile"], 99)
        self.assertEqual(links(note), [99])
        row = self.read(*old, incoming("new"), vault=book)
        self.assertEqual(row["note"], note)
        self.assertEqual(self.prompt()["profile"], "Enjoys dance")
        self.assertIn("@sam · new", self.db.execute("SELECT body FROM vault_notes WHERE id=?",
                                                   (note,)).fetchone()[0])
        self.db.execute("UPDATE vault_notes SET archived=1 WHERE id=99")
        self.read(*old, incoming("new"), vault=book)
        self.assertEqual(links(note), [])
        self.assertEqual(self.prompt()["profile"], "")
        book._write("Sam", "Owner memory for Sam", "fact", 2, i=note, owner=True)
        row = self.read(incoming("new"), incoming("later"), vault=book)
        self.assertNotEqual(row["note"], note)
        self.assertIn(note, links(row["note"]))
        row = self.read(incoming("later"), incoming("another"), vault=book)
        self.assertIn(note, links(row["note"]))
        self.assertEqual(self.prompt()["memory"], "Owner memory for Sam")


if __name__ == "__main__":
    unittest.main()
