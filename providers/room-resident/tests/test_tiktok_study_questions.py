"""Question replay with the Room SQLite schema, real notebook and model admission."""
from contextlib import ExitStack, nullcontext
import json
from pathlib import Path
import sqlite3
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import model_log
import resident_priority
import thought_budget
import tiktok_study
import tiktok_study_notes as notes
import tiktok_study_questions as questions
from vault import Vault


class ProfileQuestions(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        with self.db:
            self.vault = Vault(self.db, ":memory:")
            tiktok_study.initialize(self.db)
        self.world = SimpleNamespace(db=self.db, lock=threading.RLock(), s={"goal":"unrelated goal"})
        self.service = SimpleNamespace(world=self.world, data=Path("."),
            model_priority=resident_priority.Priority(),
            thought_budget=thought_budget.SharedContext(lambda snap: None, threading.Event()))
        self.complete = Mock()
        fake = SimpleNamespace(read_config=lambda path: dict(model="qwen"),
            model_access=lambda config: (nullcontext(config["model"]), {}), _complete=self.complete)
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(sys.modules, brain=fake))
        self.measure = stack.enter_context(patch.object(thought_budget, "measure", return_value=(8192, 500)))

    def add(self, handle="@ari", section="posts", text="A potter makes a bowl."):
        index = self.db.execute("SELECT count(*) FROM vault_notes").fetchone()[0] + 1
        item = dict(key=f"{index:064x}", frames=["raw data"], followed="@potter")
        analysis = dict(description=text, uncertainty="No audio.", model="Qwen",
                        **{field:"Pottery" for field in notes.SECTIONS[section][1]})
        with self.db:
            ident = notes.write_fact(self.vault, handle, section, item, analysis, 1000)
            self.db.execute("INSERT INTO tiktok_study_items VALUES(?,?,?,?,?)",
                            (handle, section, item["key"], ident, json.dumps(analysis)))
        return ident

    def ask(self, question="How do they express themselves?", check=lambda:None):
        return questions.answer(self.service, "@ari", question, check)

    def prompt(self):
        return json.loads(self.complete.call_args.args[0]["messages"][1]["content"][0]["text"])

    def test_exact_account_only_cites_current_study_notes(self):
        kept = self.add()
        self.add("@aria", text="another profile")
        archived = self.add(text="retired evidence")
        edited = self.add(text="old evidence")
        with self.db:
            self.vault._write("Changed", "owner revision", "fact", 1001, i=edited, owner=True)
            self.db.execute("UPDATE vault_notes SET archived=1 WHERE id=?", (archived,))
            self.vault._write("TikTok @ari", "unrelated private memory", "person", 1001)
            self.db.execute("INSERT INTO tiktok_study_scans VALUES('@ari','likes','private',0,0)")

        def complete(body, headers, retry):
            self.assertFalse(self.db.in_transaction)
            self.assertFalse(self.world.lock._is_owned())
            self.assertEqual(model_log.context.get(), (None, "tiktok_study"))
            self.assertIn("tiktok-question", self.service.thought_budget.snapshot()["active"])
            self.assertEqual([msg["role"] for msg in body["messages"]], ["system", "user"])
            system, request = body["messages"]
            self.assertNotIn("How do they express themselves?", system["content"])
            self.assertIn("How do they express themselves?", request["content"][0]["text"])
            self.assertEqual([part["type"] for part in request["content"]], ["text"])
            schema = body["response_format"]["json_schema"]["schema"]
            self.assertEqual(schema["properties"]["sources"]["items"]["enum"], [kept])
            self.assertNotIn("tools", body)
            for omitted in ("another profile", "retired evidence", "owner revision", "old evidence",
                            "private memory", "unrelated goal", "raw data"):
                self.assertNotIn(omitted, json.dumps(body))
            return dict(answer="They show how they shape pottery.", sources=[kept, kept])

        self.complete.side_effect = complete
        out = self.ask()
        prompt = self.prompt()
        self.assertEqual(prompt["handle"], "@ari")
        self.assertEqual(prompt["coverage"]["likes"], dict(status="private", retained=0))
        self.assertEqual(prompt["coverage"]["reposts"]["status"], "unscanned")
        self.assertEqual(prompt["notes"], out["sources"])
        self.assertEqual([s["id"] for s in out["sources"]], [kept])
        self.assertIn("No audio.", out["sources"][0]["text"])
        self.assertNotIn("Item reference", out["sources"][0]["text"])
        self.assertFalse(self.service.thought_budget.snapshot()["active"])

    def test_no_eligible_observations_does_not_call_model(self):
        self.add("@other")
        with self.assertRaises(ValueError):
            self.ask()
        self.complete.assert_not_called()

    def test_no_evidence_reply_and_invalid_sources(self):
        valid = self.add()
        other = self.add("@other")
        self.complete.return_value = dict(answer="", sources=[])
        out = self.ask()
        self.assertFalse(out["sources"])
        self.assertIn("do not establish", out["answer"])
        for reply in (dict(answer="Claim", sources=[other]), dict(answer="Claim", sources=[True]),
                      dict(answer="Claim", sources=[]), dict(answer="", sources=[valid]),
                      dict(answer="Claim", sources=[valid], action="phone"), "bad output"):
            self.complete.return_value = reply
            with self.assertRaises(ValueError):
                self.ask()

    def test_ranks_older_specific_evidence_and_diverse_sections_in_bounded_context(self):
        match = self.add(text="A topographic map shows the Grand Tetons.")
        for _ in range(questions.PAGE * 2):
            self.add()
        for section in ("likes", "reposts", "following"):
            self.add(section=section)
        self.complete.return_value = dict(answer="One post shows the Grand Tetons.", sources=[match])
        out = self.ask("Any topographic maps of the Tetons?")
        data = self.prompt()
        self.assertEqual(data["coverage"]["posts"]["retained"], questions.PAGE * 2 + 1)
        self.assertEqual(data["notes"][0]["id"], match)
        self.assertEqual(set(x["section"] for x in data["notes"][:4]), set(notes.SECTIONS))
        self.assertLessEqual(len(data["notes"]), questions.CANDIDATES)
        self.assertIn("Tetons", out["sources"][0]["text"])

    def test_reduces_to_measured_budget_and_rejects_excluded_source(self):
        removed = self.add()
        match = self.add(text="Ceramic glaze demonstration.")
        self.measure.side_effect = [(1200, 1000), (8192, 500)]
        self.complete.return_value = dict(answer="A potter.", sources=[removed])
        with self.assertRaises(ValueError):
            self.ask("Which glaze?")
        self.assertEqual([x["id"] for x in self.prompt()["notes"]], [match])

    def test_rejects_stale_evidence_or_cancellation_during_inference(self):
        ident = self.add()
        def revise(*args, **kwargs):
            with self.db:
                self.db.execute("UPDATE vault_notes SET archived=1 WHERE id=?", (ident,))
            return dict(answer="A potter.", sources=[ident])
        self.complete.side_effect = revise
        with self.assertRaisesRegex(ValueError, "evidence changed"):
            self.ask()
        cancelled = threading.Event()
        def check():
            if cancelled.is_set():
                raise InterruptedError
        def interrupt(*args, **kwargs):
            cancelled.set()
            return dict(answer="A potter.", sources=[current])
        current = self.add()
        self.complete.side_effect = interrupt
        with self.assertRaises(InterruptedError):
            self.ask(check=check)
