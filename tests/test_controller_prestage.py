import contextlib
import hashlib
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from biomerte import controller_prestage as seed
from biomerte.checkpoint_chunks import canonical, STATE_FORMAT, ChunkError
from biomerte.service_checkpoint import CheckpointError, CheckpointStore
from biomerte.service_daemon import CheckpointHelper, scope_digest
from tests.test_checkpoint_helper_event_loop import BINDING


class PrivateControllerStandby(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.home = self.root / "offline"
        private = self.root / "private"
        private.mkdir()
        key = private / "checkpoint"
        key.write_text("test-key-" * 6)
        for name in ("node.json", "node.key"):
            (private / name).write_text("{}")
        self.config = dict(authority_kind="controller", authority_id="a", site="s", service_id="controller",
                           private_dir=str(private), authority_home=str(self.root / "active"),
                           checkpoint_key_file=str(key), checkpoint_db=str(self.root / "checkpoint.sqlite"))
        self.store = CheckpointStore(self.config["checkpoint_db"], "controller", scope_digest(self.config), key.read_bytes())
        self.addCleanup(self.store.close)
        self.initial = self.store.bootstrap(self.state([("a", 1), ("b", 2), ("c", 3)]), {"source_receipt":"fixture"})

    def state(self, values):
        groups = {}
        for key, value in values:
            p = hashlib.sha256(key.encode()).hexdigest()[:2]
            groups.setdefault(p, []).append(["jobs",key,value])
        shards = [self.store.chunks.write_shard("jobs", p, canonical(sorted(rows))) for p, rows in sorted(groups.items())]
        return dict(format=STATE_FORMAT, authority="a", site="s", shards=shards)

    def run_stage(self, packet, **kwargs):
        return seed.stage(self.config, self.home, packet["digest"], reserve=1, **kwargs)

    def rows(self):
        with contextlib.closing(sqlite3.connect(self.home/"site.sqlite")) as db:
            return dict((key,json.loads(v)) for key,v in db.execute("select id,value from records"))

    def test_bounded_batches_coalesce_and_do_not_read_unchanged_shards(self):
        self.run_stage(self.initial, initialize=True)
        two = self.store.advance(self.state([("a",20),("b",2),("d",4)]), BINDING)
        with patch.object(seed, "verified_shard", wraps=seed.verified_shard) as checked:
            partial = self.run_stage(two, shard_limit=1)
            self.assertEqual(partial["applied_shards"],1)
            self.assertEqual(partial["remaining_shards"],2)
            self.assertLessEqual(checked.call_count,1)
        newest = self.store.advance(self.state([("a",30),("e",5),("b",2)]), BINDING)
        while self.run_stage(newest, shard_limit=1)["remaining_shards"]:
            pass
        self.assertEqual(self.rows(), {"a":30,"b":2,"e":5})
        with patch.object(seed, "verified_shard", side_effect=AssertionError("unchanged shard read")):
            self.assertEqual(self.run_stage(newest)["charged_bytes"],0)
        self.assertIsNone(self.store.phase())
        with self.assertRaises(CheckpointError):
            self.run_stage(two)
        with self.assertRaises(CheckpointError):
            seed.stage(self.config,self.config["authority_home"],two["digest"],initialize=True)

    def test_missing_changed_block_or_full_volume_cannot_advance_private_progress(self):
        self.run_stage(self.initial, initialize=True)
        newest = self.store.advance(self.state([("x",90),("y",42)]),BINDING)
        with self.assertRaises(CheckpointError):
            self.run_stage(newest, byte_limit=1)
        with patch.object(seed,"check_free", side_effect=CheckpointError("disk full")):
            with self.assertRaises(CheckpointError):
                self.run_stage(newest)
        with patch.object(seed,"verified_shard", side_effect=ChunkError("damaged signed block")):
            with self.assertRaises(ChunkError):
                self.run_stage(newest)
        self.assertEqual(self.rows(), {"a":1,"b":2,"c":3})
        with contextlib.closing(sqlite3.connect(self.home/"site.sqlite")) as db:
            self.assertEqual(db.execute("SELECT digest FROM standby_target").fetchone()[0],self.initial["digest"])
        self.assertIsNone(self.store.phase())

    def test_sealed_bytes_block_sql_writers_and_require_exact_external_signature(self):
        from biomerte.controller_seed_seal import open_verified, seal
        receipts=self.root/"seals"
        receipts.mkdir(mode=0o700)
        self.config["controller_seed_seal_dir"]=str(receipts)
        self.run_stage(self.initial,initialize=True)
        seal(self.config,self.home,self.initial["digest"])
        mounted=dict(self.config,authority_home=str(self.home))
        self.assertTrue(seed.claim_seed(self.home))
        with contextlib.closing(open_verified(mounted,self.initial["digest"])) as locked:
            self.assertIsNotNone(locked)
            with contextlib.closing(sqlite3.connect(self.home/"site.sqlite",timeout=0)) as db:
                with self.assertRaisesRegex(sqlite3.OperationalError,"locked"):
                    db.execute("UPDATE records SET value='9' WHERE id='a'")
            child = subprocess.run([sys.executable, "-c",
                "import sqlite3,sys; db=sqlite3.connect(sys.argv[1],timeout=0); "
                "db.execute('BEGIN IMMEDIATE'); db.execute('UPDATE records SET value=value'); db.commit()",
                str(self.home/"site.sqlite")], capture_output=True, text=True)
            self.assertNotEqual(child.returncode,0)
            self.assertIn("database is locked",child.stderr)
            locked.check()
        receipt=receipts/(self.initial["digest"]+".json")
        original=receipt.read_bytes()
        corrupted=json.loads(original)
        corrupted["record"]["sha256"]="e"*64
        receipt.write_text(json.dumps(corrupted))
        self.assertIsNone(open_verified(mounted,self.initial["digest"]))
        receipt.write_bytes(original)
        with contextlib.closing(sqlite3.connect(self.home/"site.sqlite")) as db, db:
            db.execute("update records set value='9' where id='a'")
        self.assertIsNone(open_verified(mounted,self.initial["digest"]))

    def test_seal_rechecks_identity_marker_and_private_links_at_admission_and_ack(self):
        from biomerte.controller_seed_seal import open_verified, seal
        receipts=self.root/"seals";receipts.mkdir(mode=0o700);self.config["controller_seed_seal_dir"]=str(receipts)
        self.run_stage(self.initial,initialize=True);seal(self.config,self.home,self.initial["digest"])
        seed.claim_seed(self.home);mounted=dict(self.config,authority_home=str(self.home))
        original=(self.home/"controller-authority.json").read_bytes()
        with contextlib.closing(open_verified(mounted,self.initial["digest"])) as held:
            (self.home/"controller-authority.json").write_text("{}")
            with self.assertRaises(CheckpointError): held.check()
        self.assertIsNone(open_verified(mounted,self.initial["digest"]))
        (self.home/"controller-authority.json").write_bytes(original)
        for name in ("node.json","node.key"):
            link=self.home/name;target=os.readlink(link);link.unlink()
            self.assertIsNone(open_verified(mounted,self.initial["digest"]))
            link.symlink_to("/unrelated")
            self.assertIsNone(open_verified(mounted,self.initial["digest"]))
            link.unlink();link.symlink_to(target)

    def test_seal_rejects_locally_drifted_shards_and_noncanonical_extra_rows(self):
        from biomerte.controller_seed_seal import seal
        receipts=self.root/"seals";receipts.mkdir(mode=0o700);self.config["controller_seed_seal_dir"]=str(receipts)
        self.run_stage(self.initial,initialize=True)
        with contextlib.closing(sqlite3.connect(self.home/"site.sqlite")) as db, db:
            db.execute("INSERT INTO records VALUES('extra','extra','1')")
        with self.assertRaisesRegex(CheckpointError,"unselected"):
            seal(self.config,self.home,self.initial["digest"])
        self.assertEqual(list(receipts.iterdir()),[])
        with contextlib.closing(sqlite3.connect(self.home/"site.sqlite")) as db, db:
            db.execute("DELETE FROM records WHERE kind='extra'")
            db.execute("UPDATE records SET value='99' WHERE id='a'")
        with self.assertRaisesRegex(CheckpointError,"differ"):
            seal(self.config,self.home,self.initial["digest"])

    def test_sealing_repairs_wrong_and_missing_lifecycle_before_hashing(self):
        from biomerte.controller_seed_seal import seal
        receipts=self.root/"seals";receipts.mkdir(mode=0o700);self.config["controller_seed_seal_dir"]=str(receipts)
        self.run_stage(self.initial,initialize=True)
        with contextlib.closing(sqlite3.connect(self.home/"site.sqlite")) as db, db:
            db.execute("UPDATE record_lifecycle SET state='released' WHERE id='a'")
            db.execute("DELETE FROM record_lifecycle WHERE id='b'")
            db.execute("UPDATE position SET seq=99,hash='incorrect'")
        seal(self.config,self.home,self.initial["digest"])
        with contextlib.closing(sqlite3.connect(self.home/"site.sqlite")) as db:
            self.assertEqual(db.execute("SELECT state FROM record_lifecycle ORDER BY id").fetchall(),[("@dirty",)]*3)
            self.assertEqual(db.execute("SELECT seq,hash FROM position").fetchone(), (0,""))

    async def test_moving_head_handoff_applies_only_changed_signed_shard_and_holds_lock_through_ack(self):
        import asyncio
        from biomerte.controller_seed_seal import seal
        receipts=self.root/"seals";receipts.mkdir(mode=0o700)
        self.config.update(controller_seed_seal_dir=str(receipts),controller_standby_reserve_mib=1)
        self.run_stage(self.initial,initialize=True)
        seal(self.config,self.home,self.initial["digest"])
        new=self.store.advance(self.state([("a",77),("b",2),("c",3)]),BINDING)
        helper=CheckpointHelper.__new__(CheckpointHelper);helper.store=self.store;helper.archive=None
        helper.config=dict(self.config,authority_home=str(self.home),worker_id="mac",replica_workers=["mac"])
        helper.lock=asyncio.Lock();helper.validate=AsyncMock(); helper.fetch_chunks=AsyncMock();helper.seed_verified_blocks=AsyncMock()
        ref=self.store.head();helper.status=AsyncMock(return_value=({"head":dict(ref,boot_epoch="epoch"),"workers":[]},{}))
        async def acknowledge(*_,**kwargs):
            changed=subprocess.run([sys.executable,"-c","import sqlite3,sys; "
                "db=sqlite3.connect(sys.argv[1],timeout=0);db.execute('BEGIN IMMEDIATE')",str(self.home/"site.sqlite")],
                capture_output=True,text=True)
            self.assertIn("database is locked",changed.stderr)
            self.assertIsNone(self.store.phase())
        helper.publish_packet=AsyncMock(side_effect=acknowledge)
        req=dict(protocol="biomerte-service-adapter/1", operation="prepare",id="move",binding=BINDING)
        with patch("biomerte.service_daemon.restore_state",side_effect=AssertionError("full restore")), \
                patch.object(seed,"verified_shard",wraps=seed.verified_shard) as checked:
            receipt=await helper.prepare(req)
        self.assertEqual(checked.call_count,1)
        self.assertEqual(receipt["state"]["checkpoint"],new["digest"])
        self.assertEqual(self.rows(),{"a":77,"b":2,"c":3})

    def test_moving_receipt_requires_exact_descriptors_and_rolls_back_over_budget_or_false_blocks(self):
        from biomerte.controller_seed_seal import open_handoff,seal
        receipts=self.root/"seals";receipts.mkdir(mode=0o700)
        self.config.update(controller_seed_seal_dir=str(receipts),controller_standby_reserve_mib=1)
        self.run_stage(self.initial,initialize=True);seal(self.config,self.home,self.initial["digest"]);seed.claim_seed(self.home)
        mounted=dict(self.config,authority_home=str(self.home))
        over=self.store.advance(self.state([("x",9),("y",8)]),BINDING)
        self.assertIsNone(open_handoff(dict(mounted,controller_standby_batch_shards=1),over,self.store.chunks.get))
        self.assertEqual(self.rows(),{"a":1,"b":2,"c":3})
        # Same claimed body digest with a different, independently valid block must be re-read.
        import copy
        forged=copy.deepcopy(self.initial["payload"]["state"])
        desc=forged["shards"][0]
        raw=self.store.chunks.get(desc["blocks"][0]["digest"])
        bad=self.store.chunks.put(b"x"*len(raw))
        desc["blocks"][0]=bad
        mismatch=self.store.advance(forged,BINDING)
        self.assertIsNone(open_handoff(mounted,mismatch,self.store.chunks.get))
        self.assertEqual(self.rows(),{"a":1,"b":2,"c":3})

    def assert_legacy_rule_refuses_recovery(self, rule, values):
        from biomerte.controller_seed_seal import open_handoff, seal
        from biomerte.service_daemon import restore_state
        receipts = self.root / "seals"
        receipts.mkdir(mode=0o700)
        self.config.update(controller_seed_seal_dir=str(receipts), controller_standby_reserve_mib=1)
        self.run_stage(self.initial, initialize=True)
        with contextlib.closing(sqlite3.connect(self.home / "site.sqlite")) as db, db:
            db.execute(rule)
        seal(self.config, self.home, self.initial["digest"])
        seed.claim_seed(self.home)
        mounted = dict(self.config, authority_home=str(self.home))
        new = self.store.advance(self.state(values), BINDING)
        self.assertIsNone(open_handoff(mounted, new, self.store.chunks.get))
        with self.assertRaises((CheckpointError, sqlite3.DatabaseError)):
            restore_state(str(self.home), mounted["private_dir"], new, mounted, self.store.chunks.get)
        self.assertEqual(self.rows(), {"a":1, "b":2, "c":3})
        self.assertIsNone(self.store.phase())

    def test_legacy_readonly_rule_cannot_silently_ignore_a_signed_edit(self):
        self.assert_legacy_rule_refuses_recovery(
            "CREATE TRIGGER immutable_jobs BEFORE UPDATE ON records BEGIN SELECT RAISE(IGNORE); END",
            [("a",4),("b",2),("c",3)])

    def test_legacy_archival_rule_cannot_silently_keep_removed_records(self):
        self.assert_legacy_rule_refuses_recovery(
            "CREATE TRIGGER retain_jobs BEFORE DELETE ON records BEGIN SELECT RAISE(IGNORE); END",
            [("b",2),("c",3)])

    def test_legacy_canonical_audit_writer_cannot_add_unsigned_rows(self):
        self.assert_legacy_rule_refuses_recovery(
            "CREATE TRIGGER audit_jobs AFTER UPDATE ON records BEGIN "
            "INSERT OR REPLACE INTO records VALUES('audit','last_job',NEW.value); END",
            [("a",4),("b",2),("c",3)])

    def test_target_or_sidecar_link_cannot_write_into_incumbent_authority(self):
        self.run_stage(self.initial,initialize=True)
        live=pathlib.Path(self.config["authority_home"])
        live.mkdir()
        (live/"site.sqlite").write_bytes(b"incumbent")
        (self.home/"site.sqlite").unlink()
        os.link(live/"site.sqlite",self.home/"site.sqlite")
        with self.assertRaisesRegex(CheckpointError,"Separate"):
            self.run_stage(self.initial)
        self.assertEqual((live/"site.sqlite").read_bytes(), b"incumbent")
        (self.home/"site.sqlite").unlink()
        (self.home/"site.sqlite").symlink_to(live/"site.sqlite")
        with self.assertRaisesRegex(CheckpointError,"Separate"):
            self.run_stage(self.initial)

    def test_imported_dirty_offline_database_is_fully_checked_before_use(self):
        from biomerte.service_daemon import restore_state
        old = self.root/"other-offline"
        restore_state(str(old), self.config["private_dir"], self.initial, self.config, self.store.chunks.get)
        with contextlib.closing(sqlite3.connect(old/"site.sqlite")) as db, db:
            db.execute("UPDATE records SET value='99' WHERE id='a'")
            db.execute("INSERT INTO records VALUES('jobs','orphan','null')")
        self.run_stage(self.initial,initialize=True,source_database=old/"site.sqlite")
        self.assertEqual(self.rows(), {"a":1,"b":2,"c":3})
        with contextlib.closing(sqlite3.connect(old/"site.sqlite")) as db, db:
            self.assertEqual(db.execute("SELECT value FROM records WHERE id='a'").fetchone(),("99",))

    def test_empty_or_claimed_directory_and_active_stage_cannot_be_reused(self):
        self.home.mkdir(mode=0o700)
        (self.home/"incumbent").touch()
        with self.assertRaises(CheckpointError):
            self.run_stage(self.initial,initialize=True)
        (self.home/"incumbent").unlink()
        self.home.rmdir()
        self.run_stage(self.initial,initialize=True)
        with seed.exclusive(self.home):
            with self.assertRaises(CheckpointError):
                seed.claim_seed(self.home)
        self.assertTrue(seed.claim_seed(self.home))
        with self.assertRaisesRegex(CheckpointError,"claimed"):
            self.run_stage(self.initial)

    async def test_normal_prepare_repairs_tampering_and_refuses_stale_receipt_from_other_volume(self):
        import asyncio
        self.run_stage(self.initial,initialize=True)
        self.assertEqual(json.loads((self.home/"controller-authority.json").read_bytes())["mode"],"offline-standby")
        latest=self.store.advance(self.state([("a",1),("b",2),("c",4)]),BINDING)
        self.run_stage(latest)
        with contextlib.closing(sqlite3.connect(self.home/"site.sqlite")) as db, db:
            db.execute("update records set value='999' where id='a'")
        helper=CheckpointHelper.__new__(CheckpointHelper)
        helper.store=self.store
        helper.config=dict(self.config,authority_home=str(self.home),worker_id="mac",replica_workers=["mac"])
        helper.lock=asyncio.Lock()
        helper.validate=AsyncMock()
        ref=self.store.head()
        helper.status=AsyncMock(return_value=({"head":dict(ref,boot_epoch="epoch"),"workers":[]},{}))
        helper.fetch_chunks=AsyncMock()
        helper.seed_verified_blocks=AsyncMock()
        helper.archive=None
        async def witness(*args, **kw):
            self.assertEqual(self.rows(), {"a":1,"b":2,"c":4})
            self.assertIsNone(self.store.phase())
        helper.publish_packet=AsyncMock(side_effect=witness)
        req=dict(protocol="biomerte-service-adapter/1", operation="prepare",id="real",binding=BINDING)
        result=await helper.prepare(req)
        self.assertEqual(result["state"]["checkpoint"],latest["digest"])
        self.assertEqual(await helper.prepare(req), result)
        helper.publish_packet.assert_awaited_once()
        self.assertEqual(json.loads((self.home/"controller-authority.json").read_bytes())["mode"],"managed-authority")
        with self.assertRaisesRegex(CheckpointError,"claimed"):
            self.run_stage(latest)
        (self.home/"controller-standby-prepared").unlink()
        with self.assertRaisesRegex(CheckpointError,"Newly mounted"):
            await helper.prepare(req)
