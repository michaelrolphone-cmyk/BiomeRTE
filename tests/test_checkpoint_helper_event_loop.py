"""Checkpoint mutex contention must not stop the helper's HTTP event loop."""
import asyncio
import base64
import concurrent.futures
import json
import pathlib
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch

from biomerte.service_checkpoint import CheckpointStore
from biomerte.service_daemon import CheckpointHelper


BINDING = dict(service_id="controller", manifest_revision="a" * 64,
    worker_id="mac", worker_incarnation="boot1", boot_epoch="epoch",
    grant_token="isolated-grant")


class CheckpointHelperEventLoopTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = CheckpointStore(
            str(pathlib.Path(self.directory.name) / "checkpoint.sqlite"),
            "controller", "b" * 64, b"isolated-checkpoint-key" * 2)
        self.addCleanup(self.store.close)
        self.raw = b"verified checkpoint block"
        self.block = self.store.chunks.put(self.raw)
        self.helper = CheckpointHelper.__new__(CheckpointHelper)
        self.helper.store = self.store
        self.helper.archive = None
        self.helper.config = dict(authority_kind="controller",
            service_id="controller", worker_id="mac", replica_workers=["mac"],
            request_timeout_s=15, authority_home="/isolated/authority",
            private_dir="/isolated/identity")
        self.worker = dict(worker_id="mac", worker_incarnation="boot1")
        self.helper.connection = self.worker
        self.helper.replication = "degraded"
        self.reference = dict(service_id="controller", sequence=27, digest="c" * 64)
        self.helper.health_proof = (self.reference, time.monotonic() + 60)
        self.helper.lock = asyncio.Lock()
        self.helper.validate = AsyncMock(return_value={"valid": True})
        self.helper.transport = types.SimpleNamespace(
            request=AsyncMock(return_value={"boot_epoch": "epoch"}),
            validate=AsyncMock(return_value={"valid": True}))

    async def assert_health_while_checkpoint_locked(self, operation):
        """Probe actual health while a real CheckpointStore mutex is contended."""
        # First use initializes the file store under this mutex. Warm reads
        # can use its immutable handle while the enclosing store stays locked.
        self.store._chunks = None
        loop = asyncio.get_running_loop()
        locked, contending = threading.Event(), threading.Event()
        outcome = {}
        mutex = self.store.lock

        class ObservedLock:
            def __enter__(self):
                contending.set()
                return mutex.__enter__()

            def __exit__(self, *exc):
                return mutex.__exit__(*exc)

        def publisher():
            # Publication/pruning use this same real checkpoint-store lock.
            with mutex:
                locked.set()
                if not contending.wait(3):
                    outcome["error"] = "operation did not attempt the checkpoint mutex"
                    return
                probe = asyncio.run_coroutine_threadsafe(self.helper.health(None), loop)
                try:
                    response = probe.result(timeout=3)
                    outcome["status"] = response.status
                    outcome["body"] = json.loads(response.body)
                except concurrent.futures.TimeoutError:
                    outcome["error"] = "health event loop blocked by checkpoint mutex"
                    probe.cancel()

        publisher_thread = threading.Thread(target=publisher, daemon=True)
        publisher_thread.start()
        self.assertTrue(await asyncio.to_thread(locked.wait, 3))
        try:
            with patch.object(self.store, "lock", ObservedLock()):
                result = await operation()
        finally:
            await asyncio.to_thread(publisher_thread.join, 4)
        self.assertFalse(publisher_thread.is_alive())
        self.assertEqual(outcome.get("status"), 200, outcome)
        self.assertTrue(outcome["body"]["ready"])
        return result

    async def test_local_missing_block_query_keeps_http_health_responsive(self):
        result = await self.assert_health_while_checkpoint_locked(
            lambda: self.helper.chunk_missing(
                {"binding": BINDING, "digests": [self.block["digest"]]}))
        self.assertEqual(result, {"missing": []})
        self.assertEqual(self.helper.validate.await_count, 2)

    async def test_remote_get_put_and_missing_keep_http_health_responsive(self):
        for operation in ("get", "put", "put_many", "missing"):
            with self.subTest(operation=operation):
                message = dict(type="checkpoint.chunk." + operation,
                    id="request-" + operation, service_id="controller",
                    worker_id="mac", worker_incarnation="boot1",
                    boot_epoch="epoch", binding=BINDING)
                if operation == "missing":
                    message["digests"] = [self.block["digest"]]
                elif operation == "put_many":
                    message["blocks"] = [dict(digest=self.block["digest"],
                        data=base64.b64encode(self.raw).decode("ascii"))]
                else:
                    message["chunk"] = {"digest": self.block["digest"]}
                    if operation == "put":
                        message["chunk"]["data"] = base64.b64encode(self.raw).decode("ascii")
                result = await self.assert_health_while_checkpoint_locked(
                    lambda message=message: self.helper.worker_reply(message, self.worker))
                self.assertEqual(result["status"], 200, result)
                if operation == "get":
                    self.assertEqual(base64.b64decode(result["result"]["data"]), self.raw)
                elif operation == "put":
                    self.assertTrue(result["result"]["durable"])
                elif operation == "put_many":
                    self.assertEqual(result["result"]["receipts"], [self.block])
                else:
                    self.assertEqual(result["result"], {"missing": []})

    async def test_invalid_signed_rows_cannot_publish_or_record_a_prepare_receipt(self):
        import hashlib
        from biomerte.checkpoint_chunks import ChunkError, STATE_FORMAT
        key = "row"
        shard = self.store.chunks.write_shard("objects", hashlib.sha256(key.encode()).hexdigest()[:2],
            b'[["objects","row",{"n": 1}]]')
        self.store.bootstrap({"format":STATE_FORMAT, "authority":"authority", "site":"test", "shards":[shard]},
                             {"source_receipt":"isolated"})
        root = pathlib.Path(self.directory.name)
        self.helper.config.update(authority_id="authority", site="test",
                                  authority_home=str(root/"authority"), private_dir=str(root/"private"))
        self.helper.status = AsyncMock(return_value=({"head":dict(self.store.head(),boot_epoch="epoch"),"workers":[]}, {}))
        self.helper.fetch_chunks = AsyncMock()
        self.helper.publish_packet = AsyncMock()
        request = dict(protocol="biomerte-service-adapter/1",operation="prepare",id="malformed",binding=BINDING)
        with self.assertRaises(ChunkError):
            await self.helper.prepare(request)
        self.helper.publish_packet.assert_not_awaited()
        self.assertIsNone(self.store.receipt(request))
        self.assertIsNone(self.store.phase())
        self.assertFalse((root/"authority"/"controller-authority.json").exists())

    async def test_witness_reply_with_conflicting_checkpoint_cannot_mark_a_root_confirmed(self):
        from biomerte.checkpoint_chunks import STATE_FORMAT
        from biomerte.store import Fault
        packet = self.store.bootstrap({"format":STATE_FORMAT, "authority":"authority", "site":"test", "shards":[]},
                                      {"source_receipt":"isolated"})
        ref = self.store.head()
        self.helper.confirmed_controller_checkpoint = None
        self.helper.witness_reference_epoch = None
        self.helper.ensure_remote_custody = AsyncMock()
        self.helper.transport.request = AsyncMock(return_value={
            "binding":BINDING,"head":dict(ref,boot_epoch="epoch"),"checkpoint":dict(ref,digest="e"*64),
            "acknowledgements":[]})
        with patch.object(self.store, "published") as published, self.assertRaisesRegex(Fault, "exact durable checkpoint"):
            await self.helper.publish_packet(BINDING, packet, {})
        self.assertIsNone(self.helper.confirmed_controller_checkpoint)
        published.assert_not_called()

    async def test_prepare_defers_restore_reader_lookup_to_worker(self):
        packet = {"payload": {"state": {}}, "digest": self.reference["digest"]}
        request = dict(protocol="biomerte-service-adapter/1",
            operation="prepare", id="prepare-request", binding=BINDING)
        expected = {"prepared": True}
        self.helper.status = AsyncMock(return_value=(
            {"head": dict(self.reference, boot_epoch="epoch"), "workers": []}, {}))
        self.helper.fetch_chunks = AsyncMock()
        self.helper.publish_packet = AsyncMock()
        replacements = dict(receipt=Mock(return_value=None),
            phase=Mock(return_value=None), head=Mock(return_value=self.reference),
            packet=Mock(return_value=packet), require_chunks=Mock(return_value=None),
            retained=Mock(return_value=[self.reference]), get=Mock(return_value=packet),
            retain=Mock(return_value=None), select_witnessed=Mock(return_value=None),
            prepare=Mock(return_value=expected))
        with patch.multiple(self.store, **replacements), \
                patch("biomerte.service_daemon.restore_state") as restore:
            result = await self.assert_health_while_checkpoint_locked(
                lambda: self.helper.prepare(request))
        self.assertEqual(result, expected)
        restore.assert_called_once()
        self.assertEqual(restore.call_args.args[:4],
            ("/isolated/authority", "/isolated/identity", packet, self.helper.config))
        self.helper.fetch_chunks.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
