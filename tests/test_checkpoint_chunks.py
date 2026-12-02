"""Durability, corruption, bounded publication and transactional restore tests."""
import asyncio
import base64
import copy
import contextlib
import hashlib
import json
import os
import pathlib
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from biomerte.checkpoint_chunks import (
    BLOCK_BYTES, STATE_FORMAT, ChunkStore, ChunkError, canonical,
    describe_shard, iter_records, state_blocks)
from biomerte.controller_checkpoint import publish_controller
from biomerte.service_checkpoint import CheckpointStore, CheckpointError, ReplicaStorageFull, checkpoint_ref

B = dict(service_id="controller", manifest_revision="r1", worker_id="mac",
    worker_incarnation="mac-1", boot_epoch="epoch-1", grant_token="grant-1")


def shard(store, value="value", key="artifact-1", kind="artifacts"):
    raw = canonical([[kind, key, value]])
    prefix = hashlib.sha256(key.encode()).hexdigest()[:2]
    return store.write_shard(kind, prefix, raw)


def root(shards):
    return dict(format=STATE_FORMAT, authority="authority", site="site", shards=shards)


class Blocks(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = os.path.join(self.directory.name, "checkpoint.sqlite")
        self.store = CheckpointStore(self.path, "controller", "scope", b"k" * 32)
        self.addCleanup(self.store.close)

    def test_inventory_allows_peer_reads_and_rechecks_concurrent_gc_before_its_barrier(self):
        chunks = self.store.chunks
        lost, reuploaded, last = [chunks.put(raw)["digest"] for raw in (b"first", b"again", b"last")]
        reached, resume = threading.Event(), threading.Event()
        has = chunks.has
        def paused(key, size=None):
            if key == last:
                reached.set()
                self.assertTrue(resume.wait(5))
            return has(key, size)
        def inventory_on_store():
            with self.store.lock:
                return self.store.chunks.missing([lost, reuploaded, last])
        def query_on_store():
            return self.store.chunks.missing([lost])
        with patch.object(chunks, "has", paused), ThreadPoolExecutor(max_workers=2) as pool:
            inventory = pool.submit(inventory_on_store)
            try:
                self.assertTrue(reached.wait(2))
                # All three bytesets still exist, and the full inventory has
                # already seen the two that concurrent staging GC will evict.
                self.assertEqual([], pool.submit(query_on_store).result(2))
                self.assertEqual(b"first", pool.submit(chunks.get, lost).result(2))
                self.assertEqual(2, chunks.prune({last}, staging_budget=0))
                chunks.put(b"again")
            finally:
                resume.set()
            self.assertEqual([lost], inventory.result(2))

    def test_unmapped_checkpoint_store_reopens_the_same_witness(self):
        path = os.path.join(self.directory.name, "unmapped-checkpoint.sqlite")
        with contextlib.closing(CheckpointStore(path, "controller", "scope", b"k" * 32,
                                                rollback_journal=True)) as store:
            desc = shard(store.chunks)
            packet = store.bootstrap(root([desc]), {"source_receipt": "fixture"})
            self.assertEqual("delete", store.db.execute("PRAGMA journal_mode").fetchone()[0])
            self.assertEqual(0, store.db.execute("PRAGMA mmap_size").fetchone()[0])
        with contextlib.closing(CheckpointStore(path, "controller", "scope", b"k" * 32,
                                                rollback_journal=True)) as reopened:
            self.assertEqual(packet, reopened.packet())
            reopened.require_chunks(packet["payload"]["state"])
            self.assertFalse(os.path.exists(path + "-shm"))

    def test_partial_upload_never_acknowledges_a_root(self):
        raw = canonical([["artifacts", "artifact-1", "x" * (BLOCK_BYTES * 2)]])
        desc = describe_shard("artifacts", hashlib.sha256(b"artifact-1").hexdigest()[:2], raw)
        self.store.chunks.put(raw[:BLOCK_BYTES])
        with self.assertRaises(CheckpointError):
            self.store.bootstrap(root([desc]), {"source_receipt": "frozen-fixture"})
        self.assertIsNone(self.store.head())
        for offset in range(BLOCK_BYTES, len(raw), BLOCK_BYTES):
            self.store.chunks.put(raw[offset:offset + BLOCK_BYTES])
        packet = self.store.bootstrap(root([desc]), {"source_receipt": "frozen-fixture"})
        reopened = CheckpointStore(self.path, "controller", "scope", b"k" * 32)
        try:
            reopened.require_chunks(packet["payload"]["state"])
            self.assertEqual(packet, reopened.packet())
        finally:
            reopened.close()

    def test_directory_sync_failure_blocks_duplicate_and_reopened_root_until_recovery(self):
        raw = canonical([["artifacts", "artifact-1", "value"]])
        desc = describe_shard("artifacts", hashlib.sha256(b"artifact-1").hexdigest()[:2], raw)
        key = desc["blocks"][0]["digest"]
        chunks = self.store.chunks
        with patch.object(ChunkStore, "_sync_directory", side_effect=OSError("directory fsync")):
            with self.assertRaisesRegex(OSError, "directory fsync"):
                chunks.put(raw, key)
            # File bytes were synced and renamed before the directory failed.
            self.assertEqual((pathlib.Path(chunks.directory) / key).read_bytes(), raw)
            with self.assertRaisesRegex(OSError, "directory fsync"):
                chunks.put(raw, key)
            with self.assertRaisesRegex(OSError, "directory fsync"):
                ChunkStore(chunks.directory).missing([key])
            with self.assertRaisesRegex(OSError, "directory fsync"):
                self.store.bootstrap(root([desc]), {"source_receipt": "fixture"})
            self.assertIsNone(self.store.head())

        self.assertEqual(ChunkStore(chunks.directory).missing([key]), [])
        self.assertTrue(chunks.put(raw, key)["durable"])
        packet = self.store.bootstrap(root([desc]), {"source_receipt": "fixture"})
        self.assertEqual(self.store.head(), checkpoint_ref(packet))

    @staticmethod
    def batch(count=8):
        return {hashlib.sha256(raw).hexdigest(): raw for raw in (bytes([i])*100 for i in range(count))}

    def test_peer_batch_syncs_all_writing_descriptors_before_first_rename_and_directory_barrier(self):
        chunks, blocks = self.store.chunks, self.batch()
        directory = pathlib.Path(chunks.directory)
        first_wave = threading.Barrier(4, timeout=5)
        sync_lock = threading.Lock()
        running = peak = started = finished = directory_syncs = 0
        real_sync, real_replace = os.fsync, os.replace

        def sync(fd):
            nonlocal running, peak, started, finished, directory_syncs
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                self.assertEqual(set(blocks), set(os.listdir(directory)))
                directory_syncs += 1
                return real_sync(fd)
            with sync_lock:
                ordinal = started
                started += 1
                running += 1
                peak = max(peak, running)
            self.assertEqual(len(blocks), len(list(directory.glob(".upload-*"))))
            self.assertTrue(set(blocks).isdisjoint(os.listdir(directory)))
            if ordinal < 4:
                first_wave.wait()
            real_sync(fd)
            with sync_lock:
                running -= 1
                finished += 1

        def rename(src, dst):
            self.assertEqual(len(blocks), finished)
            real_replace(src, dst)

        with patch("os.fsync", side_effect=sync), patch("os.replace", side_effect=rename):
            receipts = self.store.stage_peer_blocks(blocks)
        self.assertEqual((4, 1), (peak, directory_syncs))
        self.assertEqual([dict(digest=k, bytes=len(v), durable=True) for k, v in blocks.items()], receipts)
        self.assertEqual(blocks, {k: (directory/k).read_bytes() for k in blocks})

    def test_file_sync_failure_cleans_unpublished_batch_and_retry_accounts_once(self):
        chunks, blocks = self.store.chunks, self.batch()
        block_size = os.statvfs(chunks.directory).f_frsize
        with patch("os.fsync", side_effect=OSError("file fsync")), patch("os.replace") as rename:
            with self.assertRaisesRegex(OSError, "file fsync"):
                self.store.stage_peer_blocks(blocks)
            rename.assert_not_called()
        self.assertFalse(os.listdir(chunks.directory))
        self.assertEqual(len(blocks), len(self.store.stage_peer_blocks(blocks)))
        self.assertEqual(len(blocks) * block_size, self.store._staged_bytes)

    def test_partial_rename_retry_reuses_previously_synced_file_and_recounts_quota(self):
        chunks, blocks = self.store.chunks, self.batch(3)
        directory = pathlib.Path(chunks.directory)
        keys = list(blocks)
        real_replace = os.replace

        def rename(src, dst):
            if os.path.basename(dst) == keys[1]:
                raise OSError("rename interrupted")
            real_replace(src, dst)

        with patch("os.replace", side_effect=rename):
            with self.assertRaisesRegex(OSError, "rename interrupted"):
                self.store.stage_peer_blocks(blocks)
        self.assertEqual([keys[0]], os.listdir(directory))
        self.assertEqual(blocks[keys[0]], (directory/keys[0]).read_bytes())
        inode = (directory/keys[0]).stat().st_ino
        self.store.stage_peer_blocks(blocks)
        self.assertEqual(inode, (directory/keys[0]).stat().st_ino)
        self.assertEqual(set(blocks), set(os.listdir(directory)))
        self.assertEqual(sum((directory/k).stat().st_blocks*512 for k in keys), self.store._staged_bytes)

    def test_failed_directory_sync_fences_retries_for_all_present_batch(self):
        chunks, blocks = self.store.chunks, self.batch()
        with patch.object(chunks, "_sync_directory", side_effect=OSError("directory fsync")):
            for _ in range(2):
                with self.assertRaisesRegex(OSError, "directory fsync"):
                    self.store.stage_peer_blocks(blocks)
        self.assertEqual(set(blocks), set(os.listdir(chunks.directory)))
        with patch("os.replace") as rename, patch.object(chunks, "_sync_directory", wraps=chunks._sync_directory) as sync:
            self.assertEqual(len(blocks), len(self.store.stage_peer_blocks(blocks)))
            rename.assert_not_called()
            sync.assert_called_once_with()

    def test_peer_batch_reserves_rounded_space_before_opening_files(self):
        blocks = self.batch(3)
        chunks = self.store.chunks
        unit = os.statvfs(chunks.directory).f_frsize
        with patch("biomerte.service_checkpoint.REPLICA_STAGING_BYTES", 2*unit):
            with self.assertRaisesRegex(ReplicaStorageFull, "staging budget"):
                self.store.stage_peer_blocks(blocks)
        full = types.SimpleNamespace(f_bavail=2, f_frsize=unit)
        with patch("os.statvfs", return_value=full), patch("biomerte.service_checkpoint.REPLICA_FREE_BYTES", 0):
            with self.assertRaisesRegex(ReplicaStorageFull, "filesystem reserve"):
                self.store.stage_peer_blocks(blocks)
        self.assertFalse(os.listdir(chunks.directory))

    def test_one_directory_barrier_covers_all_present_digests_in_a_query(self):
        chunks = self.store.chunks
        keys = [chunks.put(str(i).encode())["digest"] for i in range(16)]
        missing = "f" * 64
        with patch.object(chunks, "_sync_directory", wraps=chunks._sync_directory) as sync:
            self.assertEqual(chunks.missing([missing, missing]), [missing])
            sync.assert_not_called()
            self.assertEqual(chunks.missing([*keys, missing]), [missing])
            sync.assert_called_once_with()

    def test_only_an_unchanged_verified_name_reuses_a_completed_directory_barrier(self):
        chunks, raw = self.store.chunks, b"original immutable data"
        key = chunks.put(raw)["digest"]
        path = pathlib.Path(chunks.directory) / key
        # An independently observed later filesystem ctime makes this identity
        # reusable. Wall-clock passage alone cannot disambiguate a coarse tick.
        other = chunks.put(b"later directory entry")["digest"]
        metadata = path.stat()
        chunks.latest_ctime_ns[metadata.st_dev] = max(chunks.latest_ctime_ns[metadata.st_dev],
                                                       metadata.st_ctime_ns + 1)
        with patch.object(chunks, "_sync_directory", wraps=chunks._sync_directory) as sync:
            self.assertEqual([], chunks.missing([key]))
            sync.assert_called_once_with()
            self.assertEqual([], chunks.missing([key]))
            self.assertTrue(chunks.put(raw)["durable"])
            sync.assert_called_once_with()
        with patch.object(ChunkStore, "_sync_directory", side_effect=OSError("failed barrier")):
            with self.assertRaisesRegex(OSError, "failed barrier"):
                ChunkStore(chunks.directory).missing([key])
            replacement = path.with_name(".replacement")
            replacement.write_bytes(raw)
            os.replace(replacement, path)
            for confirm in (lambda: chunks.missing([key]), lambda: chunks.put(raw)):
                with self.assertRaisesRegex(OSError, "failed barrier"):
                    confirm()
        self.assertEqual([], chunks.missing([key]))
        chunks.prune({other}, staging_budget=0)
        self.assertEqual([key], chunks.missing([key]))

    def test_ambiguous_file_tick_and_changed_directory_cannot_certify_a_future_barrier(self):
        chunks, raw = self.store.chunks, b"only observed ctime"
        key = chunks.put(raw)["digest"]
        with patch.object(chunks, "_sync_directory", wraps=chunks._sync_directory) as sync:
            self.assertEqual([], chunks.missing([key]))
            self.assertTrue(chunks.put(raw)["durable"])
            self.assertEqual(2, sync.call_count)
        sync_directory = chunks._sync_directory
        def changed_after_sync():
            before = sync_directory()
            (pathlib.Path(chunks.directory) / ".unrelated").touch()
            return before
        with patch.object(chunks, "_sync_directory", side_effect=changed_after_sync):
            with self.assertRaisesRegex(ChunkError, "directory changed"):
                chunks.missing([key])
        with patch.object(chunks, "_sync_directory", side_effect=OSError("failed retry")):
            with self.assertRaisesRegex(OSError, "failed retry"):
                chunks.missing([key])

    def test_same_length_corruption_is_detected_after_verified_upload(self):
        desc = shard(self.store.chunks)
        state = root([desc])
        self.store.bootstrap(state, {"source_receipt": "fixture"})
        key = desc["blocks"][0]["digest"]
        path = pathlib.Path(self.store.chunks.directory) / key
        path.write_bytes(b"x" * path.stat().st_size)
        self.assertEqual([key], self.store.chunks.missing([key]))
        with self.assertRaises(CheckpointError):
            self.store.require_chunks(state)
        with self.assertRaises(ChunkError):
            list(iter_records(state, self.store.chunks.get))

    def test_same_filesystem_timestamp_cannot_certify_changed_block_bytes(self):
        chunks = self.store.chunks
        key = chunks.put(b"first")["digest"]
        path = pathlib.Path(chunks.directory) / key
        unchanged_stat = path.stat()
        with patch("biomerte.checkpoint_chunks.os.stat", return_value=unchanged_stat):
            self.assertTrue(chunks.has(key))
            path.write_bytes(b"other")
            self.assertEqual([key], chunks.missing([key]))
            with self.assertRaises(ChunkError):
                chunks.get(key)

    def test_old_unchanged_block_reuses_verified_identity_after_an_observed_clock_tick(self):
        chunks = self.store.chunks
        first = chunks.put(b"first")["digest"]
        later = chunks.put(b"later")["digest"]
        real_stat = os.stat
        def tick(path, **kwargs):
            st = real_stat(path, **kwargs)
            return types.SimpleNamespace(st_mode=st.st_mode, st_dev=st.st_dev, st_ino=st.st_ino,
                st_size=st.st_size, st_ctime_ns=100 if str(path).endswith(first) else 200,
                st_mtime_ns=100 if str(path).endswith(first) else 200)
        reopened = ChunkStore(chunks.directory)
        with patch("biomerte.checkpoint_chunks.os.stat", side_effect=tick):
            self.assertTrue(reopened.has(first))
            self.assertTrue(reopened.has(later))
            self.assertTrue(reopened.has(first))
            with patch("builtins.open", side_effect=AssertionError("unchanged older block was reread")):
                self.assertTrue(reopened.has(first))

    def test_upload_digest_mismatch_and_oversize_are_refused(self):
        with self.assertRaises(ChunkError):
            self.store.chunks.put(b"wrong", "a" * 64)
        with self.assertRaises(ChunkError):
            self.store.chunks.put(b"x" * (BLOCK_BYTES + 1))
        self.assertEqual([], os.listdir(self.store.chunks.directory))

    def test_root_signature_and_full_block_description_are_verified(self):
        desc = shard(self.store.chunks)
        packet = self.store.bootstrap(root([desc]), {"source_receipt": "fixture"})
        changed = copy.deepcopy(packet)
        changed["payload"]["state"]["shards"][0]["blocks"][0]["digest"] = "f" * 64
        with self.assertRaises(CheckpointError):
            self.store.install(changed)
        bad = copy.deepcopy(packet["payload"])
        bad["state"]["shards"][0]["bytes"] += 1
        with self.assertRaises(CheckpointError):
            self.store.install(self.store._sign(bad))

    def test_duplicate_shard_and_wrong_record_custody_are_rejected(self):
        desc = shard(self.store.chunks)
        with self.assertRaises(ChunkError):
            state_blocks(root([desc, desc]))
        wrong = dict(desc, prefix="00" if desc["prefix"] != "00" else "01")
        with self.assertRaises(ChunkError):
            list(iter_records(root([wrong]), self.store.chunks.get))

    def test_published_gc_keeps_latest_root_and_recent_uncommitted_uploads(self):
        initial = shard(self.store.chunks, "old")
        self.store.bootstrap(root([initial]), {"source_receipt": "fixture"})
        old = pathlib.Path(self.store.chunks.directory) / initial["blocks"][0]["digest"]
        os.utime(old, (0, 0))
        current = shard(self.store.chunks, "new")
        staged = self.store.chunks.put(b"unfinished-upload")["digest"]
        packet = self.store.advance(root([current]), B)
        self.store.published(checkpoint_ref(packet))
        self.assertFalse(old.exists())
        self.assertTrue(self.store.chunks.has(staged))
        self.assertEqual([checkpoint_ref(packet)], self.store.retained())
        self.assertEqual([["artifacts", "artifact-1", "new"]],
                         list(iter_records(packet["payload"]["state"], self.store.chunks.get)))

    def test_transfer_history_is_bounded_by_scope_time_manifests_and_obsolete_bytes(self):
        with patch("biomerte.service_checkpoint.TRANSFER_ROOTS", 3), \
                patch("biomerte.service_checkpoint.time.monotonic", return_value=40) as clock:
            base = self.store.bootstrap(root([shard(self.store.chunks)]), {"source_receipt": "test"})
            ref = checkpoint_ref(base)
            self.store.published(ref, transfer_binding=B)
            self.store.transfer_blocks(ref, B)
            def advance(i, binding=B):
                packet = self.store.advance(root([shard(self.store.chunks, i)]), binding)
                new = checkpoint_ref(packet)
                self.store.published(new, transfer_binding=binding, lagging=True)
                return new
            first = advance(1)
            for i in range(2, 7):
                last = advance(i)
            self.assertEqual([last], self.store.retained())
            self.assertEqual(base, self.store.transfer_packet(ref, B))
            self.assertEqual(set(state_blocks(base["payload"]["state"])), self.store.transfer_blocks(ref, B))
            for wrong_ref, scope in [(first, B), (ref, dict(B, grant_token="changed")),
                                     (dict(ref, sequence=999), B)]:
                with self.assertRaises(CheckpointError):
                    self.store.transfer_packet(wrong_ref, scope)
            with patch("biomerte.service_checkpoint.TRANSFER_EXTRA_BLOCK_BYTES", 0):
                last = advance(7)
            with self.assertRaises(CheckpointError):
                self.store.transfer_packet(ref, B)
            clock.return_value = 140
            new = advance(8)
            with self.assertRaises(CheckpointError):
                self.store.transfer_packet(last, B)
            with patch("biomerte.service_checkpoint.TRANSFER_MANIFEST_BYTES", 1):
                last = advance(9)
            with self.assertRaises(CheckpointError):
                self.store.transfer_blocks(new, B)
            switched = dict(B, grant_token="new-generation")
            advance(10, switched)
            with self.assertRaises(CheckpointError):
                self.store.transfer_packet(last, switched)

    def test_slow_pull_renews_only_new_verified_members_of_an_exact_live_offer(self):
        from biomerte.checkpoint_peer import read_batch
        session = dict(worker_id=B["worker_id"], worker_incarnation=B["worker_incarnation"])
        helper = types.SimpleNamespace(store=self.store, connection=session, registered_epoch=B["boot_epoch"])
        with patch("biomerte.service_checkpoint.time.monotonic", return_value=100) as clock, \
                patch("biomerte.service_checkpoint.TRANSFER_PROGRESS_LIMIT_SECONDS", 220):
            shards = [shard(self.store.chunks, "value" + str(i), kind="kind" + str(i)) for i in range(4)]
            base = self.store.bootstrap(root(shards), {"source_receipt": "test"})
            ref = checkpoint_ref(base)
            self.store.published(ref, transfer_binding=B)
            newer = self.store.advance(root(shards[:2]), B)
            second = checkpoint_ref(newer)
            self.store.published(second, transfer_binding=B, lagging=True)
            self.store.transfer_packet(ref, B)
            self.store.transfer_packet(second, B)
            blocks = [s["blocks"][0] for s in shards]
            entry = self.store._transfer_roots[ref["digest"]]
            clock.return_value = 180
            # Two requested roots share this block. A legacy read with no
            # exact reference cannot refresh either grant indiscriminately.
            read_batch(helper, [blocks[0]], binding=B, session=session)
            read_batch(helper, [blocks[0]], binding=dict(B, grant_token="other"), session=session, reference=ref)
            read_batch(helper, [blocks[0]], binding=B, session=session, reference=dict(ref, sequence=999))
            read_batch(helper, [blocks[0]], binding=B, session=dict(session), reference=ref)
            with self.assertRaises(CheckpointError):
                read_batch(helper, [dict(blocks[0], bytes=3)], binding=B, session=session, reference=ref)
            self.assertEqual(190, entry["until"])
            # Only the first root contains the next exact page, including
            # when an older relay forwards just the validated descriptors.
            read_batch(helper, [blocks[2]], binding=B, session=session)
            self.assertEqual(270, entry["until"])
            self.assertEqual(190, self.store._transfer_roots[second["digest"]]["until"])
            clock.return_value = 215
            read_batch(helper, [blocks[2]], binding=B, session=session, reference=ref)
            self.assertEqual({blocks[2]["digest"]}, entry["delivered"])
            self.assertEqual(270, entry["until"])
            clock.return_value = 250
            read_batch(helper, [blocks[3]], binding=B, session=session, reference=ref)
            self.assertEqual(320, entry["until"])  # absolute lifetime still wins
            clock.return_value = 321
            read_batch(helper, [blocks[1]], binding=B, session=session, reference=ref)
            self.assertNotIn(blocks[1]["digest"], entry["delivered"])
            with self.assertRaises(CheckpointError):
                self.store.transfer_packet(ref, B)

    def test_failed_pull_gc_preserves_all_durable_roots_and_recent_partial_uploads(self):
        old = shard(self.store.chunks)
        self.store.bootstrap(root([old]), {"source_receipt": "test"})
        draft = shard(self.store.chunks, "newer draft")
        self.store.advance(root([draft]), B)
        abandoned = self.store.chunks.put(b"abandoned")["digest"]
        recent = self.store.chunks.put(b"fresh")["digest"]
        directory = pathlib.Path(self.store.chunks.directory)
        for key in [old["blocks"][0]["digest"], draft["blocks"][0]["digest"], abandoned]:
            os.utime(directory / key, (0, 0))
        with patch.object(self.store.chunks, "prune", wraps=self.store.chunks.prune) as gc:
            self.store.prune_failed_pull()
            self.store.prune_failed_pull()
            gc.assert_called_once()
        self.assertFalse((directory / abandoned).exists())
        self.assertTrue((directory / recent).exists())
        for ref in self.store.retained():
            self.store.require_chunks(self.store.get(ref)["payload"]["state"])
        self.assertEqual(len(self.store.retained()), 2)

    def test_peer_staging_and_disk_reserve_survive_reopen_and_preserve_existing_bytes(self):
        packet = self.store.bootstrap(root([shard(self.store.chunks)]), {"source_receipt": "test"})
        def put(store, value):
            return store.stage_peer_block(value, hashlib.sha256(value).hexdigest())
        with patch("biomerte.service_checkpoint.REPLICA_STAGING_BYTES", 8192):
            put(self.store, b"a" * 4096)
            put(self.store, b"b" * 4096)
            with self.assertRaises(ReplicaStorageFull):
                put(self.store, b"c")
            with contextlib.closing(CheckpointStore(self.path, "controller", "scope", b"k"*32)) as reopened:
                with self.assertRaises(ReplicaStorageFull):
                    put(reopened, b"c")
                full = types.SimpleNamespace(f_bavail=1, f_frsize=4096)
                with patch("biomerte.service_checkpoint.os.statvfs", return_value=full):
                    self.assertEqual(4096, put(reopened, b"a"*4096)["bytes"])
                    with self.assertRaisesRegex(ReplicaStorageFull, "reserve"):
                        put(reopened, b"d")
                self.assertEqual(checkpoint_ref(packet), reopened.head())
                reopened.require_chunks(packet["payload"]["state"])

    def test_witnessed_pull_preserves_verified_fallback_and_bounds_unpublished_root_receipts(self):
        base = self.store.bootstrap(root([shard(self.store.chunks)]), {"source_receipt": "test"})
        def version(i):
            desc = shard(self.store.chunks, i)
            return self.store._sign(dict(base["payload"], state=root([desc]), binding=B, sequence=i,
                                         previous_digest=base["digest"]))
        versions = [version(i) for i in range(1, 6)]
        for packet in versions[:3]:
            self.store.retain(packet, peer=True)
        with self.assertRaisesRegex(ReplicaStorageFull, "outstanding"):
            self.store.retain(versions[3], peer=True)
        latest = versions[-1]
        before = self.store.retained()
        for invalid, wrong in [(dict(latest, signature="bad"), checkpoint_ref(latest)),
                               (latest, checkpoint_ref(versions[3]))]:
            with self.assertRaises(CheckpointError):
                self.store.begin_witnessed_pull(invalid, wrong)
            self.assertEqual(before, self.store.retained())
        self.store.begin_witnessed_pull(latest, checkpoint_ref(latest))
        fallback = checkpoint_ref(versions[2])
        self.assertEqual([fallback], self.store.retained())
        self.assertEqual(fallback, self.store.head())
        # An interrupted attempt leaves the fallback entirely readable.
        self.store.prune_failed_pull()
        self.store.require_chunks(self.store.get(fallback)["payload"]["state"])
        self.store.retain_witnessed_offer(latest)
        self.assertEqual([checkpoint_ref(latest)], self.store.retained())

    def test_full_peer_wal_receipt_recovers_after_process_exit_before_publication(self):
        raw = canonical([["artifacts", "artifact-1", "original contents"]])
        packet = self.store.bootstrap(root([shard(self.store.chunks, "original contents")]),
                                      {"source_receipt": "source"})
        packet = self.store._sign(dict(packet["payload"], binding=B, sequence=1))
        ref = checkpoint_ref(packet)
        replica = os.path.join(self.directory.name, "replica.sqlite")
        writer = """
import json, os, sys
from biomerte.service_checkpoint import CheckpointStore
path, raw, packet = json.load(sys.stdin)
store = CheckpointStore(path, "controller", "scope", b"k" * 32)
store.chunks.put(raw.encode())
store.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
store.db.execute("PRAGMA wal_autocheckpoint=1")
seen = []
store.db.set_trace_callback(seen.append)
store.retain(packet, peer=True)
assert "PRAGMA wal_autocheckpoint=0" in seen
assert store.db.execute("PRAGMA wal_autocheckpoint").fetchone() == (1,)
assert store.db.execute("PRAGMA synchronous").fetchone() == (2,)
os._exit(0)  # No SQLite connection close or published() checkpoint.
"""
        subprocess.run([sys.executable, "-c", writer],
                       input=json.dumps([replica, raw.decode(), packet]), text=True, check=True)
        self.assertGreater(os.stat(replica + "-wal").st_size, 0)
        with sqlite3.connect(f"file:{replica}?immutable=1", uri=True) as main_file:
            self.assertIsNone(main_file.execute("SELECT digest FROM packets").fetchone())
        with contextlib.closing(CheckpointStore(replica, "controller", "scope", b"k"*32)) as reopened:
            self.assertEqual(ref, reopened.head())
            self.assertEqual(packet, reopened.get(ref))
            reopened.verify(reopened.get(ref))
            self.assertEqual(raw, reopened.chunks.get(hashlib.sha256(raw).hexdigest()))
            reopened.published(ref)
            self.assertEqual(0, os.stat(replica + "-wal").st_size)

    def test_deferred_peer_wal_respects_size_mode_and_failed_commit(self):
        db = self.store.db
        self.assertEqual(0, self.store._peer_checkpoint_pages(2 * 1024 * 1024 + 1))
        with patch("biomerte.service_checkpoint.PEER_WAL_START_BYTES", 0):
            self.assertEqual(0, self.store._peer_checkpoint_pages(100))
        with contextlib.closing(CheckpointStore(os.path.join(self.directory.name, "rollback.sqlite"),
                                 "controller", "scope", b"k"*32, rollback_journal=True)) as rollback:
            self.assertEqual(0, rollback._peer_checkpoint_pages(100))
        base = self.store.bootstrap(root([shard(self.store.chunks)]), {"source_receipt": "source"})
        packet = self.store._sign(dict(base["payload"], sequence=1, binding=B))
        db.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE parent(id INTEGER PRIMARY KEY);
            CREATE TABLE child(id REFERENCES parent(id) DEFERRABLE INITIALLY DEFERRED);
            CREATE TRIGGER fail_peer_commit AFTER INSERT ON lineage
            BEGIN INSERT INTO child VALUES (1); END;
            PRAGMA wal_checkpoint(TRUNCATE);
            PRAGMA wal_autocheckpoint=7;
        """)
        traced = []
        db.set_trace_callback(traced.append)
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.retain(packet, peer=True)
        self.assertIn("PRAGMA wal_autocheckpoint=0", traced)
        self.assertEqual((7,), db.execute("PRAGMA wal_autocheckpoint").fetchone())
        self.assertEqual(checkpoint_ref(base), self.store.head())
        self.assertEqual([checkpoint_ref(base)], self.store.retained())
        db.execute("DROP TRIGGER fail_peer_commit")
        self.assertEqual(checkpoint_ref(packet), self.store.retain(packet, peer=True))

    def test_unpublished_roots_revert_to_normal_wal_scheduling_and_trim_reenables_it(self):
        db = self.store.db
        base = self.store.bootstrap(root([shard(self.store.chunks)]), {"source_receipt": "source"})
        state = dict(base["payload"]["state"], description="m" * (512 * 1024))
        def version(sequence):
            return self.store._sign(dict(base["payload"], sequence=sequence, binding=B, state=state))
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        traced = []
        db.set_trace_callback(traced.append)
        first, second, third = map(version, (1, 2, 3))
        self.store.retain(first, peer=True)
        self.assertIn("PRAGMA wal_autocheckpoint=0", traced)
        self.assertGreater(os.stat(self.path + "-wal").st_size, 512 * 1024)
        traced.clear()
        self.store.retain(second, peer=True)
        self.store.retain(third, peer=True)
        with self.assertRaises(ReplicaStorageFull):
            self.store.retain(version(4), peer=True)
        self.assertNotIn("PRAGMA wal_autocheckpoint=0", traced)
        self.store.published(checkpoint_ref(third))
        self.assertEqual(0, os.stat(self.path + "-wal").st_size)
        traced.clear()
        self.store.retain(version(4), peer=True)
        self.assertIn("PRAGMA wal_autocheckpoint=0", traced)

    def test_damaged_fallback_preserves_older_valid_roots_and_cancelled_pins_cannot_bypass_quota(self):
        import threading
        genesis = self.store.bootstrap(root([shard(self.store.chunks)]), {"source_receipt": "test"})
        damaged = self.store.advance(root([shard(self.store.chunks, "broken")]), B)
        key = next(iter(state_blocks(damaged["payload"]["state"])))
        (pathlib.Path(self.store.chunks.directory) / key).write_bytes(b"bad")
        raw = canonical([["artifacts", "artifact-1", "a" * 8000]])
        wanted = describe_shard("artifacts", hashlib.sha256(b"artifact-1").hexdigest()[:2], raw)
        packet = self.store._sign(dict(damaged["payload"], sequence=2, state=root([wanted])))
        cancelled = threading.Event()
        self.store.begin_witnessed_pull(packet, checkpoint_ref(packet), cancelled)
        self.assertIn(checkpoint_ref(genesis), self.store.retained())
        cancelled.set()
        with patch("biomerte.service_checkpoint.REPLICA_STAGING_BYTES", 4096):
            with self.assertRaises(ReplicaStorageFull):
                self.store.stage_peer_block(raw, wanted["blocks"][0]["digest"])
        self.store.require_chunks(genesis["payload"]["state"])

    def test_restore_is_exact_and_corruption_rolls_back_the_whole_replacement(self):
        try:
            from biomerte.service_daemon import restore_state
        except ModuleNotFoundError as error:
            if error.name == "aiohttp":
                self.skipTest("Optional helper restore integration requires aiohttp")
            raise
        from biomerte.store import Store
        home = pathlib.Path(self.directory.name) / "authority"
        private = pathlib.Path(self.directory.name) / "private"
        private.mkdir()
        (private / "node.json").write_text("{}")
        (private / "node.key").write_text("fixture")
        config = dict(authority_kind="controller", authority_id="authority",
                      site="site", service_id="controller", controller_aliases=[])
        first = root([shard(self.store.chunks, {"state": "paused"}, kind="assistant_responsibilities")])
        packet = self.store.bootstrap(first, {"source_receipt": "fixture"})
        restore_state(str(home), str(private), packet, config, self.store.chunks.get)
        local = Store(str(home), "site")
        try:
            self.assertEqual({"state": "paused"}, local.execute(
                lambda tx: tx.get("assistant_responsibilities", "artifact-1"), read_only=True))
        finally:
            local.close()
        self.assertEqual("managed-authority",
                         json.loads((home / "controller-authority.json").read_text())["mode"])
        desc = shard(self.store.chunks, "replacement")
        wrong = dict(desc, prefix="00" if desc["prefix"] != "00" else "01")
        corrupt = self.store._sign(dict(packet["payload"], sequence=1, state=root([wrong])))
        with self.assertRaises(ChunkError):
            restore_state(str(home), str(private), corrupt, config, self.store.chunks.get)
        local = Store(str(home), "site")
        try:
            self.assertEqual({"state": "paused"}, local.execute(
                lambda tx: tx.get("assistant_responsibilities", "artifact-1"), read_only=True))
            self.assertIsNone(local.execute(lambda tx: tx.get("artifacts", "artifact-1"), read_only=True))
        finally:
            local.close()



class ControllerRestoreModes(unittest.TestCase):
    """Exercise complete restores, interruption recovery and unchanged-row behavior."""

    def setUp(self):
        try:
            from biomerte import service_daemon
        except ModuleNotFoundError as error:
            if error.name == "aiohttp":
                self.skipTest("Optional helper restore integration requires aiohttp")
            raise
        from biomerte.store import Store, Records
        self.restore = service_daemon.restore_state
        self.Store, self.Records = Store, Records
        self.source = pathlib.Path(service_daemon.__file__).resolve().parents[1]
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = pathlib.Path(self.directory.name)
        self.home, self.private = self.path / "authority", self.path / "private"
        self.private.mkdir()
        (self.private / "node.json").write_text("{}")
        (self.private / "node.key").write_text("fixture")
        self.chunks = ChunkStore(str(self.path / "chunks"))
        self.config = dict(authority_kind="controller", authority_id="authority",
                           site="site", service_id="controller", controller_aliases=[])
        self.marker = self.home / "controller-authority.json"

    def packet(self, rows):
        groups = {}
        for row in rows:
            prefix = hashlib.sha256(row[1].encode()).hexdigest()[:2]
            groups.setdefault((row[0], prefix), []).append(row)
        descriptors = [self.chunks.write_shard(kind, prefix,
                       canonical(sorted(values, key=lambda row: row[1])))
                       for (kind, prefix), values in sorted(groups.items())]
        return {"payload": {"state": root(descriptors)}}

    def apply(self, packet, reader=None):
        self.restore(str(self.home), str(self.private), packet, self.config,
                     self.chunks.get if reader is None else reader)

    def observe(self, packet):
        connections, observed = [], []
        original = self.Store.connect

        def connect(store):
            db = original(store)
            connections.append(db)
            return db

        def read(key):
            if not observed:
                db = connections[-1]
                observed.append(dict(
                    mode=db.execute("PRAGMA journal_mode").fetchone()[0],
                    synchronous=db.execute("PRAGMA synchronous").fetchone()[0],
                    temp_store=db.execute("PRAGMA temp_store").fetchone()[0],
                    temp_cache=(db.execute("PRAGMA temp.cache_size").fetchone()[0]
                                if any(row[1] == "temp" for row in db.execute("PRAGMA database_list"))
                                else None),
                    in_transaction=db.in_transaction))
            return self.chunks.get(key)

        with patch.object(self.Store, "connect", connect):
            self.apply(packet, read)
        for db in connections:
            with self.assertRaises(sqlite3.ProgrammingError):
                db.execute("SELECT 1")
        return observed[0]

    def database(self):
        return sqlite3.connect(str(self.home / "site.sqlite"), isolation_level=None)

    def snapshot(self):
        with contextlib.closing(self.database()) as db:
            return dict(records=db.execute("SELECT kind,id,value FROM records ORDER BY kind,id").fetchall(),
                        position=db.execute("SELECT seq,hash FROM position WHERE id=1").fetchone(),
                        marker=self.marker.read_bytes() if self.marker.exists() else None)

    def assert_rows(self, rows):
        expected = sorted((kind, key, canonical(value).decode()) for kind, key, value in rows)
        self.assertEqual(expected, self.snapshot()["records"])

    def test_fresh_load_is_extra_durable_and_returns_to_normal_store_modes(self):
        rows = [["actions", "terminal", {"state": "succeeded", "destination": "owner"}],
                ["assistant_responsibilities", "paused", {"state": "paused"}],
                ["artifacts", "unicode", {"text": "\u2603", "values": [1, False, None]}]]
        observed = self.observe(self.packet(rows))
        self.assertEqual(("delete", 3, True),
                         (observed["mode"], observed["synchronous"], observed["in_transaction"]))
        self.assert_rows(rows)  # A terminal action must not acquire new-write expiry defaults.
        self.assertEqual((0, ""), self.snapshot()["position"])
        self.assertEqual("managed-authority", json.loads(self.marker.read_text())["mode"])
        local = self.Store(str(self.home), "site")
        try:
            with contextlib.closing(local.connect()) as db:
                self.assertEqual("wal", db.execute("PRAGMA journal_mode").fetchone()[0])
                self.assertEqual(2, db.execute("PRAGMA synchronous").fetchone()[0])
                self.assertEqual(0, db.execute("PRAGMA temp_store").fetchone()[0])
                self.assertEqual([], db.execute("SELECT name FROM sqlite_temp_master").fetchall())
                self.assertEqual([("@dirty", "", None, 0)] * len(rows), db.execute(
                    "SELECT state,lease,expires_at,delivery FROM record_lifecycle").fetchall())
        finally:
            local.close()

    def test_restore_keeps_host_shared_database_unmapped_for_fresh_and_warm_targets(self):
        self.config["site_rollback_journal"] = True
        original = [["artifacts", "old", "starting content"]]
        observed = self.observe(self.packet(original))
        self.assertEqual(("delete", 3), (observed["mode"], observed["synchronous"]))
        self.assert_rows(original)
        updated = [["artifacts", "new", "replacement content"], ["runs", "ready", {"state": "ready"}]]
        observed = self.observe(self.packet(updated))
        self.assertEqual(("delete", 2), (observed["mode"], observed["synchronous"]))
        self.assert_rows(updated)
        with contextlib.closing(self.database()) as db:
            self.assertEqual("delete", db.execute("PRAGMA journal_mode").fetchone()[0])
        self.assertFalse((self.home / "site.sqlite-shm").exists())

    def test_late_corruption_rolls_back_empty_target_and_retry_still_uses_fresh_path(self):
        rows = [["artifacts", "first", "accepted-before-error"],
                ["runs", "last", {"state": "ready"}]]
        packet = self.packet(rows)
        bad = packet["payload"]["state"]["shards"][-1]["blocks"][0]["digest"]

        def corrupt(key):
            return b"!" if key == bad else self.chunks.get(key)

        with self.assertRaises(ChunkError):
            self.apply(packet, corrupt)
        self.assertEqual([], self.snapshot()["records"])
        self.assertFalse(self.marker.exists())
        observed = self.observe(packet)
        self.assertEqual(("delete", 3), (observed["mode"], observed["synchronous"]))
        self.assert_rows(rows)

    def test_populated_restore_only_changes_different_or_absent_canonical_rows(self):
        unchanged = ["artifacts", "same", {"text": "x" * 70000}]
        rows = [unchanged, ["artifacts", "change", {"old": True}],
                ["artifacts", "remove", {"reference": "obsolete"}],
                ["actions", "terminal", {"state": "succeeded"}],
                ["runs", "status", {"state": "waiting"}]]
        self.apply(self.packet(rows))
        # Repair the normal lookup projection before measuring the next restore.
        local = self.Store(str(self.home), "site")
        local.close()
        with contextlib.closing(self.database()) as db:
            db.executescript(
                "CREATE TABLE canonical_changes(event TEXT,kind TEXT,id TEXT);"
                "CREATE TRIGGER audit_insert AFTER INSERT ON records BEGIN "
                "INSERT INTO canonical_changes VALUES('insert',NEW.kind,NEW.id); END;"
                "CREATE TRIGGER audit_update AFTER UPDATE ON records BEGIN "
                "INSERT INTO canonical_changes VALUES('update',NEW.kind,NEW.id); END;"
                "CREATE TRIGGER audit_delete AFTER DELETE ON records BEGIN "
                "INSERT INTO canonical_changes VALUES('delete',OLD.kind,OLD.id); END;"
                "CREATE TABLE lifecycle_changes(kind TEXT,id TEXT);"
                "CREATE TRIGGER audit_lifecycle AFTER UPDATE ON record_lifecycle BEGIN "
                "INSERT INTO lifecycle_changes VALUES(NEW.kind,NEW.id); END;")
            db.execute("UPDATE record_lifecycle SET state='succeeded',expires_at=1 WHERE kind='actions'")
            db.execute("UPDATE record_lifecycle SET state=NULL WHERE kind='artifacts' AND id='same'")
            db.execute("DELETE FROM lifecycle_changes")
            db.execute("UPDATE position SET seq=17,hash='stale-position'")
            for key in ("same", "change", "remove"):
                db.execute("INSERT OR REPLACE INTO retention_ref_progress VALUES(?,?,123,1,0,'partial',0)",
                           ("artifacts", key))
            self.assertEqual([], db.execute("SELECT * FROM record_lookup_dirty").fetchall())
        expected = [unchanged, ["artifacts", "change", {"new": True}],
                    ["artifacts", "new", "added"],
                    ["actions", "terminal", {"state": "succeeded"}],
                    ["runs", "status", {"state": "ready"}]]
        observed = self.observe(self.packet(expected))
        self.assertEqual(("wal", 2, 1, -2048, True),
                         (observed["mode"], observed["synchronous"], observed["temp_store"],
                          observed["temp_cache"], observed["in_transaction"]))
        self.assert_rows(expected)
        self.assertEqual((0, ""), self.snapshot()["position"])
        with contextlib.closing(self.database()) as db:
            self.assertEqual([
                ("delete", "artifacts", "remove"),
                ("insert", "artifacts", "new"),
                ("update", "artifacts", "change"),
                ("update", "runs", "status")],
                db.execute("SELECT * FROM canonical_changes ORDER BY event,kind,id").fetchall())
            self.assertEqual([("actions", "terminal"), ("artifacts", "same")],
                             db.execute("SELECT * FROM lifecycle_changes ORDER BY kind,id").fetchall())
            self.assertEqual([("@dirty", "", None, 0)] * len(expected), db.execute(
                "SELECT state,lease,expires_at,delivery FROM record_lifecycle").fetchall())
            self.assertEqual([("artifacts", "same", 123)], db.execute(
                "SELECT kind,id,offset FROM retention_ref_progress").fetchall())
            self.assertEqual([("runs", "status")],
                             db.execute("SELECT * FROM record_lookup_dirty").fetchall())
            self.assertEqual([{"state": "ready"}],
                             self.Records(db).matching("runs", "state", ["ready"]))
            self.assertEqual([], self.Records(db).matching("runs", "state", ["waiting"]))
            # Changed/deleted reference projections must stay fail closed until rebuilt.
            self.assertIn(("artifacts", "remove"),
                          db.execute("SELECT * FROM retention_ref_dirty").fetchall())

    def test_warm_verified_base_hashes_all_bytes_but_decodes_only_dirty_and_changed_shards(self):
        from biomerte import controller_restore
        rows = [["runs", "old", {"n": 1}], ["actions", "keep", {"n": 2}],
                ["artifacts", "same", {"n": 3}], ["removed", "gone", True]]
        baseline = self.packet(rows)
        self.apply(baseline)
        updated = self.packet([rows[0], ["actions", "keep", {"n": 4}], rows[2]])
        with contextlib.closing(self.database()) as db:
            db.execute("UPDATE records SET value='{}' WHERE kind='runs'")
            db.execute("INSERT OR REPLACE INTO records VALUES('foreign','extra','1')")
        counts, reads = [], []
        parse = controller_restore.canonical_shard_rows
        def record(shard, raw):
            counts.append(shard["kind"])
            return parse(shard, raw)
        def read(key):
            reads.append(key)
            return self.chunks.get(key)
        with patch.object(controller_restore, 'canonical_shard_rows', record):
            self.apply(updated, read)
            self.assertEqual(["actions", "runs"], sorted(counts))
            self.assertEqual(sum(len(s["blocks"]) for s in updated["payload"]["state"]["shards"]), len(reads))
            counts.clear()
            self.apply(updated, read)
            self.assertEqual([], counts)
        self.assert_rows([rows[0], ["actions", "keep", {"n": 4}], rows[2]])

    def test_warm_unchanged_corrupt_shard_aborts_changed_rows_and_retains_dirty_proof(self):
        rows = [["actions", "first", 1], ["runs", "last", {"z": 3}]]
        self.apply(self.packet(rows))
        with contextlib.closing(self.database()) as db:
            db.execute("UPDATE records SET value='99' WHERE kind='actions'")
        packet = self.packet([["actions", "first", 2], rows[1]])
        bad = packet["payload"]["state"]["shards"][-1]["blocks"][0]["digest"]
        before = self.snapshot()
        with self.assertRaises(ChunkError):
            self.apply(packet, lambda key: b"bad" if key == bad else self.chunks.get(key))
        self.assertEqual(before, self.snapshot())
        self.apply(packet)
        self.assert_rows([["actions", "first", 2], rows[1]])

    def test_replaced_rowid_broken_tracker_or_invalid_baseline_cannot_hide_local_edits(self):
        expected = [["runs", "original", 1], ["artifacts", "other", 2]]
        packet = self.packet(expected)
        self.apply(packet)
        with contextlib.closing(self.database()) as db:
            rowid = db.execute("SELECT rowid FROM records WHERE kind='runs'").fetchone()[0]
            db.execute("INSERT OR REPLACE INTO records(rowid,kind,id,value) VALUES(?,'injected','new','9')", (rowid,))
        self.apply(packet)
        self.assert_rows(expected)
        with contextlib.closing(self.database()) as db:
            db.execute("CREATE TABLE destination(id TEXT PRIMARY KEY)")
            db.execute("INSERT INTO destination VALUES('original')")
            db.execute("CREATE TRIGGER fail_move AFTER UPDATE ON records BEGIN INSERT INTO destination VALUES(OLD.id); END")
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE OR FAIL records SET kind='displaced' WHERE kind='runs'")
            db.execute("DROP TRIGGER fail_move")
        self.apply(packet)
        self.assert_rows(expected)
        with contextlib.closing(self.database()) as db:
            db.execute("UPDATE controller_restore_base SET manifest='[]'")
            db.execute("INSERT INTO records VALUES('extra','old','7')")
        self.apply(packet)
        self.assert_rows(expected)

    def test_writable_incremental_blob_edits_are_repaired_from_the_witnessed_bytes(self):
        expected = [["artifacts", "record", {"n": 100}]]
        self.apply(self.packet(expected))
        with contextlib.closing(self.database()) as db:
            rowid = db.execute("SELECT rowid FROM records").fetchone()[0]
            if hasattr(db, "blobopen"):
                with db.blobopen("records", "value", rowid, readonly=False) as blob:
                    blob.write(b'{"n":999}')
                self.assertEqual('{"n":999}', db.execute("SELECT value FROM records").fetchone()[0])
            else:
                db.execute("UPDATE records SET value='{}'")
        self.apply(self.packet(expected))
        self.assert_rows(expected)

    def test_legacy_and_new_nullable_keys_are_removed_from_the_complete_canonical_state(self):
        local = self.Store(str(self.home), "site")
        local.close()
        expected = [["artifacts", "known", {"value": 1}]]
        for key in (None, None, sqlite3.Binary(b"key")):
            with contextlib.closing(self.database()) as db:
                db.execute("INSERT INTO records VALUES('legacy',?,'1')", (key,))
            self.apply(self.packet(expected))
            self.assert_rows(expected)

    def test_noncanonical_input_never_becomes_a_materialized_base(self):
        import hashlib
        key = 'pretty'
        prefix = hashlib.sha256(key.encode()).hexdigest()[:2]
        for raw in (b'[["runs","pretty",{"a": 1}]]', b'[["runs","pretty",1], ]',
                    b'[["runs","pretty",{"a":1,"a":1}]]', b'[["runs","pretty",1] ]'):
            with self.subTest(raw=raw):
                shard = self.chunks.write_shard('runs', prefix, raw)
                with self.assertRaises(ChunkError):
                    self.apply({"payload":{"state":root([shard])}})
                self.assertFalse(self.marker.exists())

    def test_null_raw_value_cannot_be_mistaken_for_unchanged_canonical_data(self):
        rows = [["artifacts", "nullable", None]]
        self.apply(self.packet(rows))
        with contextlib.closing(self.database()) as db:
            db.execute("UPDATE records SET value=NULL WHERE kind='artifacts'")
        self.apply(self.packet(rows))
        self.assert_rows(rows)
        self.assertEqual("null", self.snapshot()["records"][0][2])

    def test_bad_late_input_preserves_prior_records_position_and_marker(self):
        baseline = [["artifacts", "keep", {"original": True}],
                    ["actions", "pending", {"state": "pending"}]]
        self.apply(self.packet(baseline))
        with contextlib.closing(self.database()) as db:
            db.execute("UPDATE position SET seq=23,hash='prior-durable-position'")
        before = self.snapshot()
        for failure in ("corrupt-block", "duplicate-id"):
            with self.subTest(failure=failure):
                rows = [["artifacts", "new", {"changed-before-error": True}],
                        ["runs", "late", {"state": "ready"}]]
                if failure == "duplicate-id":
                    rows.append(["runs", "late", {"state": "ready"}])
                packet = self.packet(rows)
                bad = packet["payload"]["state"]["shards"][-1]["blocks"][0]["digest"]

                def read(key):
                    return b"!" if failure == "corrupt-block" and key == bad else self.chunks.get(key)

                with self.assertRaises(ChunkError):
                    self.apply(packet, read)
                self.assertEqual(before, self.snapshot())

    def test_foreign_marker_rejects_restore_before_existing_canonical_changes(self):
        baseline = [["artifacts", "kept", {"value": "original"}]]
        self.apply(self.packet(baseline))
        marker = json.loads(self.marker.read_text())
        marker["authority_id"] = "foreign"
        self.marker.write_bytes(canonical(marker))
        before = self.snapshot()
        with self.assertRaisesRegex(CheckpointError, "marker differs"):
            self.apply(self.packet([["artifacts", "new", "unaccepted"]]))
        self.assertEqual(before, self.snapshot())


    def test_failed_return_to_wal_cannot_publish_marker_and_retry_is_exact(self):
        rows = [["artifacts", "committed", {"body": "durable-but-not-prepared"}]]
        packet = self.packet(rows)
        original, connections = self.Store.connect, []

        class TransitionFailure:
            def __init__(self, connection):
                self.connection = connection

            def __getattr__(self, name):
                return getattr(self.connection, name)

            def execute(self, statement, *args):
                if statement == "PRAGMA journal_mode=WAL":
                    return types.SimpleNamespace(fetchone=lambda: ("delete",))
                return self.connection.execute(statement, *args)

        def connect(store):
            db = original(store)
            connections.append(db)
            # The first connection is ordinary Store initialization. Simulate
            # failure only at the bulk connection's post-commit transition.
            return db if len(connections) == 1 else TransitionFailure(db)

        with patch.object(self.Store, "connect", connect):
            with self.assertRaisesRegex(CheckpointError, "return to WAL"):
                self.apply(packet)
        self.assertFalse(self.marker.exists())
        self.assert_rows(rows)
        observed = self.observe(packet)
        self.assertEqual(("wal", 2), (observed["mode"], observed["synchronous"]))
        self.assert_rows(rows)
        self.assertTrue(self.marker.is_file())

    def test_process_exit_recovers_hot_journal_without_manual_file_cleanup(self):
        # A spilled first row leaves a real rollback journal when Python cannot
        # run exception/finally cleanup. The next normal Store must recover it.
        rows = [["artifacts", "large", {"body": "x" * (8 * 1024 * 1024)}],
                ["runs", "after-crash", {"state": "ready"}]]
        packet = self.packet(rows)
        packet_path = self.path / "packet.json"
        packet_path.write_bytes(canonical(packet))
        stop_digest = packet["payload"]["state"]["shards"][-1]["blocks"][0]["digest"]
        program = (
            "import json,os,pathlib,sys\n"
            "from biomerte.checkpoint_chunks import ChunkStore\n"
            "from biomerte.service_daemon import restore_state\n"
            "home,private,packet_path,chunk_path,stop=sys.argv[1:]\n"
            "chunks=ChunkStore(chunk_path)\n"
            "def read(key):\n"
            "    if key==stop: os._exit(73)\n"
            "    return chunks.get(key)\n"
            "config=" + repr(self.config) + "\n"
            "restore_state(home,private,json.loads(pathlib.Path(packet_path).read_text()),config,read)\n")
        result = subprocess.run([sys.executable, "-B", "-c", program,
            str(self.home), str(self.private), str(packet_path), self.chunks.directory, stop_digest],
            cwd=str(self.source), capture_output=True, text=True, timeout=40)
        self.assertEqual(73, result.returncode, result.stderr)
        journal = self.home / "site.sqlite-journal"
        self.assertTrue(journal.is_file())
        self.assertGreater(journal.stat().st_size, 0)
        self.assertGreater((self.home / "site.sqlite").stat().st_size, 128 * 1024)
        self.assertFalse(self.marker.exists())
        observed = self.observe(packet)
        self.assertEqual(("delete", 3), (observed["mode"], observed["synchronous"]))
        self.assertFalse(journal.exists())
        self.assert_rows(rows)


class Publisher(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.blocks = ChunkStore(self.directory.name)
        self.calls, self.reads = [], []
        self.raws = {}
        self.manifest = root([])
        self.bad_ack = False
        self.daemon = types.SimpleNamespace(authority=types.SimpleNamespace(
            snapshot=lambda: self.manifest, snapshot_chunk=self.read), helper=self.helper)

    def read(self, key):
        self.reads.append(key)
        return self.raws[key]

    def add(self, key, value):
        raw = canonical([["artifacts", key, value]])
        desc = describe_shard("artifacts", hashlib.sha256(key.encode()).hexdigest()[:2], raw)
        self.raws[desc["digest"]] = raw
        self.manifest["shards"].append({k: v for k, v in desc.items() if k != "blocks"})
        return desc

    async def helper(self, operation, **body):
        self.calls.append((operation, body))
        if operation == "chunk_missing":
            return {"missing": self.blocks.missing(body["digests"])}
        if operation == "chunk_put":
            block = body["block"]
            raw = base64.b64decode(block["data"], validate=True)
            receipt = self.blocks.put(raw, block["digest"])
            return dict(receipt, durable=False) if self.bad_ack else receipt
        if operation == "publish":
            self.blocks.require(body["state"])
            return {"checkpoint": {"digest": "c" * 64}, "replication": "complete"}
        raise AssertionError(operation)

    async def test_large_shard_uses_bounded_packets_and_unchanged_state_reads_no_bodies(self):
        desc = self.add("large", "x" * (33 * 1024 * 1024))
        await publish_controller(self.daemon)
        self.assertEqual([desc["digest"], desc["digest"]], self.reads)
        uploads = [body["block"] for operation, body in self.calls if operation == "chunk_put"]
        self.assertTrue(uploads)
        self.assertTrue(all(len(base64.b64decode(block["data"])) <= BLOCK_BYTES for block in uploads))
        # Identical full blocks deduplicate even within the same large shard.
        self.assertLess(len(uploads), len(desc["blocks"]))
        self.calls.clear()
        await publish_controller(self.daemon)
        self.assertEqual([desc["digest"], desc["digest"]], self.reads)
        self.assertEqual(["publish"], [operation for operation, unused in self.calls])

    async def test_incremental_snapshot_uploads_only_changed_shard(self):
        old = self.add("one", "first")
        await publish_controller(self.daemon)
        self.calls.clear()
        new = self.add("two", "second")
        await publish_controller(self.daemon)
        self.assertEqual([old["digest"], old["digest"], new["digest"], new["digest"]], self.reads)
        uploaded = [body["block"]["digest"] for operation, body in self.calls if operation == "chunk_put"]
        self.assertEqual([new["blocks"][0]["digest"]], uploaded)

    async def test_negotiated_mixed_size_blocks_share_witness_checks_and_retain_exact_receipts(self):
        from biomerte.service_daemon import CheckpointHelper
        from unittest.mock import AsyncMock
        helper = CheckpointHelper.__new__(CheckpointHelper)
        helper.store = types.SimpleNamespace(chunks=self.blocks, lock=threading.RLock())
        helper.validate = AsyncMock()
        self.daemon.checkpoint_bulk_upload = True
        pages = []
        async def adapter(operation, **body):
            if operation == "chunk_put_many":
                blocks = body["blocks"]
                pages.append([len(base64.b64decode(b["data"])) for b in blocks])
                return await helper.chunk_put_many(dict(body, binding=B))
            return await self.helper(operation, **body)
        self.daemon.helper = adapter
        # The production 16-client workload changed 208 distinct small blocks.
        prefixes = set()
        index = 0
        while len(prefixes) < 208:
            key = str(index)
            index += 1
            prefix = hashlib.sha256(key.encode()).hexdigest()[:2]
            if prefix not in prefixes:
                prefixes.add(prefix)
                self.add(key, "v" * 24000)
        await publish_controller(self.daemon)
        self.assertEqual(sum(map(len, pages)), 208)
        self.assertEqual(len(pages), 5)
        self.assertTrue(all(sum(page) <= 4 * BLOCK_BYTES for page in pages))
        self.assertEqual(helper.validate.await_count, 2 * len(pages))
        self.assertEqual([operation for operation, _ in self.calls], ["chunk_missing", "publish"])

    async def test_packed_page_cannot_fan_out_as_scalar_writes_after_helper_downgrade(self):
        from biomerte.controller_checkpoint import read_shard
        from biomerte.service_daemon import AuthorityDaemon
        from biomerte.store import Fault

        by_prefix = {}
        index = 0
        while len(by_prefix) < 16:
            descriptor = self.add(str(index), index)
            by_prefix[descriptor["prefix"]] = descriptor
            index += 1
        self.manifest = root(list(by_prefix.values()))
        self.daemon.checkpoint_bulk_upload = True
        in_flight = peak = 0
        attempted_batches = []

        async def replacement(operation, **body):
            nonlocal in_flight, peak
            if operation == "status":
                return {"phase": "active"}
            if operation == "chunk_put_many":
                attempted_batches.append(len(body["blocks"]))
                raise Fault("Unknown service adapter operation", 400)
            if operation == "chunk_put":
                in_flight += 1
                peak = max(peak, in_flight)
                try:
                    await asyncio.sleep(0)
                    return await self.helper(operation, **body)
                finally:
                    in_flight -= 1
            return await self.helper(operation, **body)

        async def observe_replacement(daemon, shard):
            # Health can refresh the helper capability while the publisher
            # yields to read the next shard of an already sized bulk page.
            if daemon.checkpoint_bulk_upload:
                await AuthorityDaemon.phase(daemon)
            return await read_shard(daemon, shard)

        self.daemon.helper = replacement
        with patch("biomerte.controller_checkpoint.read_shard", observe_replacement):
            with self.assertRaisesRegex(Fault, "Unknown service adapter operation"):
                await publish_controller(self.daemon)
        self.assertEqual(attempted_batches, [16])
        self.assertEqual(peak, 0)
        self.assertEqual([op for op, _ in self.calls], ["chunk_missing"])
        self.assertEqual(self.daemon._controller_shard_blocks, {})

        await publish_controller(self.daemon)
        self.assertEqual(peak, 4)
        self.assertEqual(sum(op == "chunk_put" for op, _ in self.calls), 16)
        self.assertEqual(self.calls[-1][0], "publish")
        self.blocks.require(self.manifest)

    async def test_bulk_ack_must_cover_every_exact_block_before_root_publication(self):
        a = self.add("a", "first")["blocks"][0]
        b = self.add("b", "second")["blocks"][0]
        expected = [dict(block, durable=True) for block in (a, b)]
        self.daemon.checkpoint_bulk_upload = True
        for bad in [expected[:1], expected[::-1], [expected[0], dict(expected[1], durable=False)]]:
            async def adapter(operation, **body):
                if operation == "chunk_put_many":
                    return {"receipts": bad}
                return await self.helper(operation, **body)
            self.daemon.helper = adapter
            with self.assertRaises(CheckpointError):
                await publish_controller(self.daemon)
            self.assertNotIn("publish", [operation for operation, _ in self.calls])
            self.assertEqual(self.daemon._controller_shard_blocks, {})

    async def test_bulk_revocation_fences_ack_and_retry_reconciles_immutable_bytes(self):
        from biomerte.service_daemon import CheckpointHelper
        from biomerte.store import Fault
        from unittest.mock import AsyncMock
        helper = CheckpointHelper.__new__(CheckpointHelper)
        helper.store = types.SimpleNamespace(chunks=self.blocks, lock=threading.RLock())
        helper.validate = AsyncMock(side_effect=[None, Fault("binding superseded", 409)])
        self.daemon.checkpoint_bulk_upload = True
        self.add("first", "data")
        async def adapter(operation, **body):
            if operation == "chunk_put_many":
                return await helper.chunk_put_many(dict(body, binding=B))
            return await self.helper(operation, **body)
        self.daemon.helper = adapter
        with self.assertRaisesRegex(Fault, "binding superseded"):
            await publish_controller(self.daemon)
        self.assertNotIn("publish", [op for op, _ in self.calls])
        self.calls.clear()
        await publish_controller(self.daemon)
        self.assertEqual([op for op, _ in self.calls], ["chunk_missing", "publish"])

    async def test_lost_or_false_durable_ack_prevents_root_publication_and_retry_reconciles(self):
        self.add("one", "value")
        self.bad_ack = True
        with self.assertRaises(CheckpointError):
            await publish_controller(self.daemon)
        self.assertNotIn("publish", [operation for operation, unused in self.calls])
        self.bad_ack = False
        self.calls.clear()
        await publish_controller(self.daemon)
        self.assertEqual(["chunk_missing", "publish"], [operation for operation, unused in self.calls])

    async def test_overlapping_block_uploads_finish_before_publishing_root(self):
        for index in range(6):
            self.add("key-" + str(index), "unique value " + str(index))
        current = 0
        peak = 0
        saturated = asyncio.Event()
        release = asyncio.Event()

        async def helper(operation, **body):
            nonlocal current, peak
            if operation == "chunk_put":
                current += 1
                peak = max(peak, current)
                if current == 4:
                    saturated.set()
                try:
                    await release.wait()
                    return await self.helper(operation, **body)
                finally:
                    current -= 1
            if operation == "publish":
                self.assertEqual(current, 0)
            return await self.helper(operation, **body)

        self.daemon.helper = helper
        publication = asyncio.create_task(publish_controller(self.daemon))
        try:
            await asyncio.wait_for(saturated.wait(), 2)
            self.assertFalse(publication.done())
            self.assertFalse(any(operation == "publish" for operation, unused in self.calls))
        finally:
            release.set()
            await publication
        self.assertEqual(peak, 4)
        self.assertEqual(self.calls[-1][0], "publish")

    async def test_cold_4050_shard_4405_block_root_uses_18_bounded_queries(self):
        # Use the real 256 KiB block size and generate large shard bodies on
        # demand, so the production-sized descriptor fixture stays bounded.
        self.assertEqual(BLOCK_BYTES, 256 * 1024)
        expected, indexes = [], {}
        def raw_for(index):
            kind, key = "cold-%04d" % index, "record-%04d" % index
            value = str(index) + ("x" * BLOCK_BYTES if index < 355 else "") + str(index)
            return canonical([[kind, key, value]])
        for index in range(4050):
            kind, key = "cold-%04d" % index, "record-%04d" % index
            desc = describe_shard(kind, hashlib.sha256(key.encode()).hexdigest()[:2],
                                  raw_for(index))
            expected.append(desc)
            indexes[desc["digest"]] = index
        expected_root = root(expected)
        refs = state_blocks(expected_root)
        self.assertEqual(len(refs), 4405)
        self.manifest = expected_root
        def read(key):
            self.reads.append(key)
            return raw_for(indexes[key])
        self.daemon.authority.snapshot_chunk = read
        async def seeded_helper(operation, **body):
            self.calls.append((operation, body))
            if operation == "chunk_missing":
                self.assertTrue(set(body["digests"]).issubset(refs))
                return {"missing": []}
            self.assertEqual(operation, "publish")
            self.assertEqual(body["state"], expected_root)
            return {"checkpoint": {"digest": "c" * 64}, "replication": "complete"}
        self.daemon.helper = seeded_helper
        await publish_controller(self.daemon)
        queries = [body["digests"] for operation, body in self.calls
                   if operation == "chunk_missing"]
        self.assertEqual(len(queries), 18)
        self.assertEqual([len(query) for query in queries], [256] * 17 + [53])
        asked = [key for query in queries for key in query]
        self.assertEqual(len(asked), len(set(asked)))
        self.assertEqual(set(asked), set(refs))
        self.assertEqual(self.reads, [])
        self.assertEqual([operation for operation, unused in self.calls].count("publish"), 1)
        self.calls.clear()
        await publish_controller(self.daemon)
        self.assertEqual(self.reads, [])
        self.assertEqual(["publish"], [operation for operation, unused in self.calls])

    async def test_missing_subset_and_shared_blocks_upload_once_across_shards(self):
        first = self.add("one", "x" * (BLOCK_BYTES * 3))
        second = self.add("two", "x" * (BLOCK_BYTES * 3))
        complete = self.add("three", "already present")
        descriptors = [first, second, complete]
        shared = set(block["digest"] for block in first["blocks"]) & set(
            block["digest"] for block in second["blocks"])
        self.assertTrue(shared)
        missing = {next(iter(shared)), first["blocks"][0]["digest"]}
        refs = state_blocks(root(descriptors))
        for desc in descriptors:
            raw = self.raws[desc["digest"]]
            for index, block in enumerate(desc["blocks"]):
                if block["digest"] not in missing:
                    self.blocks.put(raw[index * BLOCK_BYTES:(index + 1) * BLOCK_BYTES],
                                    block["digest"])
        await publish_controller(self.daemon)
        queries = [body["digests"] for operation, body in self.calls
                   if operation == "chunk_missing"]
        self.assertEqual(len(queries), 1)
        self.assertEqual(len(queries[0]), len(refs))
        self.assertEqual(set(queries[0]), set(refs))
        uploads = [body["block"]["digest"] for operation, body in self.calls
                   if operation == "chunk_put"]
        self.assertEqual(len(uploads), len(missing))
        self.assertEqual(set(uploads), missing)
        self.assertEqual(self.reads.count(complete["digest"]), 1)
        self.blocks.require(root(descriptors))
        self.assertEqual(self.calls[-1], ("publish", {"state": root(descriptors)}))

    async def test_invalid_missing_reply_never_uploads_or_publishes(self):
        desc = self.add("one", "value")
        key = desc["blocks"][0]["digest"]
        for values in (None, "not a list", ["f" * 64], [key, key], [{}]):
            with self.subTest(values=values):
                self.calls.clear()
                self.daemon._controller_shard_blocks = {}
                async def invalid(operation, **body):
                    self.calls.append((operation, body))
                    self.assertEqual(operation, "chunk_missing")
                    return {"missing": values}
                self.daemon.helper = invalid
                with self.assertRaises(CheckpointError):
                    await publish_controller(self.daemon)
                self.assertEqual(["chunk_missing"], [operation for operation, unused in self.calls])
                self.assertEqual(self.daemon._controller_shard_blocks, {})

    async def test_changed_shard_between_description_and_upload_is_rejected(self):
        desc = self.add("one", "value")
        raw = self.raws[desc["digest"]]
        def changed(key):
            self.reads.append(key)
            return raw if len(self.reads) == 1 else b"!" + raw[1:]
        self.daemon.authority.snapshot_chunk = changed
        with self.assertRaisesRegex(CheckpointError, "shard changed"):
            await publish_controller(self.daemon)
        self.assertEqual(["chunk_missing"], [operation for operation, unused in self.calls])
        self.assertEqual(self.daemon._controller_shard_blocks, {})

    async def test_invalid_complete_root_fails_before_any_helper_rpc(self):
        self.add("one", "value")
        self.manifest["shards"].append(dict(self.manifest["shards"][0]))
        with self.assertRaisesRegex(ChunkError, "Distinct"):
            await publish_controller(self.daemon)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.daemon._controller_shard_blocks, {})

    async def test_lost_root_reply_clears_cache_and_retry_checks_existing_blocks(self):
        desc = self.add("one", "value")
        async def lost(operation, **body):
            result = await self.helper(operation, **body)
            if operation == "publish":
                raise OSError("Root reply lost")
            return result
        self.daemon.helper = lost
        with self.assertRaises(OSError):
            await publish_controller(self.daemon)
        self.assertEqual(self.daemon._controller_shard_blocks, {})
        self.calls.clear()
        self.daemon.helper = self.helper
        await publish_controller(self.daemon)
        self.assertEqual(["chunk_missing", "publish"], [operation for operation, unused in self.calls])
        self.assertEqual(self.daemon._controller_shard_blocks[desc["digest"]], desc["blocks"])

    async def test_real_helper_revalidates_grant_between_batches_and_rejects_wrong_host(self):
        from biomerte.service_daemon import CheckpointHelper
        from biomerte.store import Fault
        for index in range(257):
            kind, key = "grant-%d" % index, "record-%d" % index
            raw = canonical([[kind, key, "value"]])
            desc = describe_shard(kind, hashlib.sha256(key.encode()).hexdigest()[:2], raw)
            self.raws[desc["digest"]] = raw
            self.manifest["shards"].append({k: v for k, v in desc.items() if k != "blocks"})
        helper = CheckpointHelper.__new__(CheckpointHelper)
        helper.config = {"worker_id": B["worker_id"], "service_id": B["service_id"]}
        helper.store = types.SimpleNamespace(chunks=types.SimpleNamespace(missing=lambda keys: []))
        validations = []
        async def validate(current):
            validations.append(current)
            if len(validations) == 3:
                raise Fault("Grant revoked between batches", 503)
        helper.transport = types.SimpleNamespace(validate=validate)
        sent_binding = dict(B)
        async def adapter(operation, **body):
            self.calls.append((operation, body))
            self.assertEqual(operation, "chunk_missing")
            return await helper.chunk_missing(dict(body, binding=sent_binding))
        self.daemon.helper = adapter
        with self.assertRaisesRegex(Fault, "revoked between batches"):
            await publish_controller(self.daemon)
        self.assertEqual([len(body["digests"]) for operation, body in self.calls], [256, 1])
        self.assertEqual(len(validations), 3)
        self.assertEqual(self.daemon._controller_shard_blocks, {})
        self.calls.clear()
        validations.clear()
        sent_binding["worker_id"] = "unrelated-host"
        with self.assertRaisesRegex(Fault, "another host or service"):
            await publish_controller(self.daemon)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(validations, [])
        self.assertEqual(self.daemon._controller_shard_blocks, {})


if __name__ == "__main__":
    unittest.main()
