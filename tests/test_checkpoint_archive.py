"""Exercise release recovery from encrypted bytes after the only owner disappears."""
import hashlib
import pathlib
import shutil
import tempfile
import types
import unittest
from unittest.mock import AsyncMock

from biomerte.checkpoint_archive import CheckpointArchive
from biomerte.checkpoint_chunks import STATE_FORMAT, canonical, iter_records
from biomerte.service_checkpoint import CheckpointError, CheckpointStore, checkpoint_ref, same_ref, select_current
from biomerte.service_daemon import CheckpointHelper


class ArchiveObjects:
    def __init__(self):
        self.blocks = {}
        self.roots = {}
        self.head = None

    async def request(self, op, binding, checkpoint, **data):
        if op == "missing":
            return {"missing": [key for key in data["digests"] if key not in self.blocks]}
        if op == "put":
            for block in data["blocks"]:
                self.blocks.setdefault(block["digest"], dict(block))
            return {"durable": True, "digests": [b["digest"] for b in data["blocks"]]}
        if op == "seal":
            for block in data["blocks"]:
                assert self.blocks[block["digest"]]["bytes"] == block["bytes"]
            self.roots[checkpoint["digest"]] = data["root"]
            return {"durable": True, "checkpoint": checkpoint}
        if op == "collect":
            return {}
        if not same_ref(checkpoint, self.head):
            raise CheckpointError("Only the exact current witness head is available")
        if op == "root":
            return {"root": self.roots[checkpoint["digest"]]}
        if op == "blocks":
            return {"blocks": [self.blocks[key] for key in data["digests"]]}
        raise AssertionError(op)

    def connect(self, helper):
        archive = CheckpointArchive(helper, "https://archive.test")
        archive.request = self.request
        return archive


class ArchiveRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_offline_release_recovers_after_owner_storage_is_removed(self):
        with tempfile.TemporaryDirectory() as directory:
            def helper(host):
                result = CheckpointHelper.__new__(CheckpointHelper)
                result.config = {"worker_id": host, "service_id": "runtime"}
                result.transport = types.SimpleNamespace(validate=AsyncMock())
                result.store = CheckpointStore(str(pathlib.Path(directory) / host / "state.sqlite"),
                                                "runtime", "a" * 64, b"private" * 7)
                return result
            owner, standby = helper("mac"), helper("pi")
            binding = dict(service_id="runtime", boot_epoch="one", worker_id="mac", worker_incarnation="one",
                           manifest_revision="b" * 64, grant_token="grant-one")
            successor = dict(binding, worker_id="pi", grant_token="grant-two", boot_epoch="two")
            objects = ArchiveObjects()
            archive = objects.connect(owner)
            def state(lease_state, generation):
                raw = canonical([["leases", "lease", {"state": lease_state, "generation": generation}]])
                prefix = hashlib.sha256(b"lease").hexdigest()[:2]
                shard = owner.store.chunks.write_shard("leases", prefix, raw)
                return dict(format=STATE_FORMAT, site="house", authority="authority", shards=[shard])
            try:
                held = owner.store.bootstrap(state("held", 1), {"source_receipt": "paired"})
                block = held["payload"]["state"]["shards"][0]["blocks"][0]["digest"]
                standby.store.chunks.put(owner.store.chunks.get(block), block)
                standby.store.install(held)
                released = owner.store.advance(state("released", 2), binding)
                ref = checkpoint_ref(released)
                await archive.seal(binding, released)
                self.assertNotIn("released", str(objects.blocks))
                objects.head = dict(ref, boot_epoch="two")
                with self.assertRaisesRegex(CheckpointError, "unavailable"):
                    select_current("runtime", objects.head, {"pi": standby.store.head()}, ["mac", "pi"], "two")
                owner.store.close()
                shutil.rmtree(pathlib.Path(directory) / "mac")
                restored = await objects.connect(standby).restore(successor, objects.head)
                selection = select_current("runtime", objects.head, {"pi": restored}, ["mac", "pi"], "two")
                restored_packet = standby.store.select_witnessed(selection["head"])
                rows = list(iter_records(restored_packet["payload"]["state"], standby.store.chunks.get))
                self.assertEqual([["leases", "lease", {"state": "released", "generation": 2}]], rows)

                # A substituted old root fails authentication against the witnessed digest.
                objects.roots[ref["digest"]] = archive.encrypt("root", held["digest"], canonical(held))
                with self.assertRaises(CheckpointError):
                    await objects.connect(standby).restore(successor, objects.head)
            finally:
                standby.store.close()
