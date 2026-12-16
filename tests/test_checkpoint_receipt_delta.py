"""Cold and negotiated receipt transfers leave the signed v1 format unchanged."""
import base64
import hashlib

from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch
from types import SimpleNamespace

from biomerte import checkpoint_peer
from biomerte.checkpoint_chunks import BLOCK_BYTES, STATE_FORMAT, canonical, iter_records, state_blocks
from biomerte.checkpoint_delta import expand, pull_basis
from biomerte.service_checkpoint import CheckpointStore, checkpoint_ref
from biomerte.service_daemon import CheckpointHelper
from biomerte.store import Fault


class ReceiptDeltaTests(unittest.IsolatedAsyncioTestCase):
    async def test_peer_copies_the_verified_base_or_receives_full_blocks(self):
        with tempfile.TemporaryDirectory() as temp:
            owner = CheckpointHelper.__new__(CheckpointHelper)
            replica = CheckpointHelper.__new__(CheckpointHelper)
            owner.receipt_delta_peers = {}
            owner.replica_blocks = {}
            owner.store = CheckpointStore(str(Path(temp)/"owner.db"), "test", "scope", b"k"*32)
            replica.store = CheckpointStore(str(Path(temp)/"peer.db"), "test", "scope", b"k"*32)
            self.addCleanup(owner.store.close)
            self.addCleanup(replica.store.close)
            target = {"worker_id": "peer", "worker_incarnation": 1}
            binding = dict(service_id="test", boot_epoch="epoch", grant_token="grant",
                           worker_id="owner", worker_incarnation="1", manifest_revision="manifest")
            empty = dict(format=STATE_FORMAT, authority="x", site="s", shards=[])
            replica.store.install(owner.store.bootstrap(empty, {"source_receipt": "fixture"}))
            identity = owner.replica_key(binding, target)
            keys = []
            for i in range(100000):
                key = str(i)
                if hashlib.sha256(key.encode()).hexdigest().startswith("ab"):
                    keys.append(key)
                    if len(keys) == 7:
                        break
            keys.sort()
            rows = [["_receipt", key, {"result": "a"*(BLOCK_BYTES//2), "signature": key}]
                    for key in keys[::2]]
            capable = True
            disappear = False
            batches = []

            async def send(helper, real_target, operation, real_binding, **fields):
                nonlocal disappear
                if operation == "chunk-missing":
                    return {"status": 200, "result": {"missing": replica.store.chunks.missing(fields["digests"]),
                                                      "receipt_copy_v1": capable}}
                batch = fields["blocks"]
                batches.append(batch)
                if any("copy_v1" in b for b in batch) and (disappear or not capable):
                    disappear = False
                    return {"status": 409, "result": {}}
                return {"status": 200, "result": {"receipts": await replica.store_batch(batch, peer=True, copy_binding=binding),
                                                  "receipt_copy_v1": capable}}

            async def publish():
                shard = owner.store.chunks.write_shard("_receipt", "ab", canonical(sorted(rows)))
                state = dict(format=STATE_FORMAT, authority="x", site="s", shards=[shard])
                sizes = state_blocks(state)
                packet = owner.store.advance(state, binding)
                with patch.object(checkpoint_peer, "call", side_effect=send):
                    await checkpoint_peer.replicate(owner, target, binding, sizes, Mock(), {"ab": shard}, checkpoint_ref(packet))
                replica.store.install(packet)
                self.assertEqual(list(iter_records(state, replica.store.chunks.get)), sorted(rows))
                owner.replica_blocks[identity] = set(sizes)

            await publish()
            self.assertTrue(all("data" in b for page in batches for b in page))
            batches.clear()
            rows.append(["_receipt", keys[1], {"signature": "new", "result": "bound"}])
            await publish()
            self.assertTrue(any("copy_v1" in b for page in batches for b in page))
            self.assertLess(len(canonical(batches)), 4096)
            batches.clear()
            rows.append(["_receipt", keys[3], {"signature": "other", "result": "fencing"}])
            disappear = True
            await publish()
            self.assertTrue(any("copy_v1" in b for page in batches for b in page))
            self.assertTrue(any("data" in b for page in batches for b in page))
            batches.clear()
            capable = False  # Same incarnation, helper binary rolled back to v1 only.
            rows.append(["_receipt", keys[5], {"signature": "more", "result": "bound"}])
            await publish()
            self.assertTrue(any("data" in b for page in batches for b in page))
            batches.clear()
            del rows[-1]
            await publish()
            self.assertTrue(all("copy_v1" not in b for page in batches for b in page))

    async def test_independent_pull_after_owner_collected_original_signed_base(self):
        with tempfile.TemporaryDirectory() as tmp:
            owner = CheckpointHelper.__new__(CheckpointHelper)
            peer = CheckpointHelper.__new__(CheckpointHelper)
            owner.store = CheckpointStore(str(Path(tmp)/"a"), "c", "scope", b"k"*32)
            peer.store = CheckpointStore(str(Path(tmp)/"b"), "c", "scope", b"k"*32)
            self.addCleanup(owner.store.close)
            self.addCleanup(peer.store.close)
            b = dict(service_id="c", boot_epoch="current", grant_token="grant",
                     worker_id="owner", worker_incarnation="w", manifest_revision="m")
            owner.connection = {"worker_id": "owner", "worker_incarnation": "w"}
            owner.registered_epoch = b["boot_epoch"]
            empty = dict(format=STATE_FORMAT, authority="id", site="s", shards=[])
            peer.store.install(owner.store.bootstrap(empty, {"source_receipt": "fixture"}))
            keys = [str(n) for n in range(50000) if hashlib.sha256(str(n).encode()).hexdigest()[:2]=="ac"]
            keys.sort()
            original = {k: {"signature": k, "result": k + "a"*1900} for k in keys[::2]}
            def make(store, rows):
                content = canonical([["_receipt", k, rows[k]] for k in sorted(rows)])
                return dict(empty, shards=[store.chunks.write_shard("_receipt", "ac", content)])
            base = owner.store.advance(make(owner.store, original), b)
            make(peer.store, original)
            peer.store.install(base)
            base_ref = checkpoint_ref(base)
            owner.store.published(base_ref, transfer_binding=b)
            rows = dict(original)
            for i in range(3):
                rows[keys[2*i+1]] = {"signature": "new", "result": "pending"}
                dest = owner.store.advance(make(owner.store, rows), b)
                ref = checkpoint_ref(dest)
                owner.store.published(ref, transfer_binding=b, lagging=i==2)
            # The source has neither the old signed packet nor all of its blocks.
            self.assertIsNone(owner.store.db.execute("SELECT 1 FROM archive WHERE digest=?", (base_ref["digest"],)).fetchone())
            for old_only in state_blocks(base["payload"]["state"]).keys() - state_blocks(dest["payload"]["state"]).keys():
                Path(owner.store.chunks._path(old_only)).unlink(missing_ok=True)
            self.assertTrue(owner.store.chunks.missing(state_blocks(base["payload"]["state"])))
            self.assertEqual(peer.store.head(), base_ref)
            owner.store.transfer_packet(ref, b)
            received = []
            available = state_blocks(dest["payload"]["state"])
            loc = {key: "ac" for key in available}
            evidence = pull_basis(peer.store, b, base_ref, ref, loc, list(available), {})
            descriptors = [{"digest": key, "bytes":size} for key,size in available.items()]
            for bad_binding, bad_ref, bad_evidence in (
                    (dict(b, grant_token="new"), ref, evidence),
                    (b, dict(ref, sequence=999), evidence),
                    (b, ref, dict(evidence, proof="0"*64))):
                exact = checkpoint_peer.read_batch(owner, descriptors, session=owner.connection,
                    binding=bad_binding, reference=bad_ref, receipt_basis=bad_evidence)
                self.assertTrue(all("data" in entry for entry in exact))
            pin = owner.store._transfer_roots[ref["digest"]]
            pin["requested"] = False
            plain = checkpoint_peer.read_batch(owner, descriptors, session=owner.connection,
                    binding=b, reference=ref, receipt_basis=evidence)
            self.assertTrue(all("data" in entry for entry in plain))
            owner.store.transfer_packet(ref, b)
            async def get(helper, source, op, binding, **kw):
                blocks = checkpoint_peer.read_batch(owner, kw["blocks"], binding=b, session=owner.connection,
                    reference=kw.get("offered_checkpoint"), receipt_basis=kw.get("receipt_basis"))
                received.extend(blocks)
                return {"status":200, "result":{"blocks":blocks}}
            with patch.object(checkpoint_peer, "call", side_effect=get):
                await checkpoint_peer.pull_blocks(peer, b, dest, owner.connection, progress={},
                    offered_ref=ref, receipt_copy=True)
            self.assertTrue(any("copy_v1" in block for block in received))
            self.assertLess(len(canonical(received)), 16000)
            peer.store.retain_witnessed_offer(dest)
            self.assertEqual(peer.store.head(), ref)
            self.assertEqual(dict((k,v) for _,k,v in iter_records(dest["payload"]["state"],
                             peer.store.chunks.get)), rows)
            # A different owner epoch cannot reuse a valid local base.
            self.assertFalse(peer.store.receipt_buckets(ref, dict(b, grant_token="new")))

    async def test_negotiated_push_retries_only_eligible_responses_with_exact_v1(self):
        raw = b"verified bytes"
        key = hashlib.sha256(raw).hexdigest()
        target = {"worker_id": "pi"}
        ref = dict(service_id="c", sequence=3, digest="a"*64)
        shard = {"prefix":"ab", "blocks":[{"digest":key, "bytes":len(raw)}]}
        for wrapped in (False, True):
            for code in (400, 409, 503, 403, 507):
                with self.subTest(wrapped=wrapped, code=code):
                    helper = SimpleNamespace(replica_key=lambda *_: ("pi","epoch"),
                        replica_blocks={("pi","epoch"):set()},
                        receipt_delta_peers={"pi": (("pi","epoch"),True,ref)},
                        _chunk_call=AsyncMock(return_value=raw), store=Mock())
                    attempts = []
                    async def transport(helper, target, operation, binding, blocks, **options):
                        attempts.append(blocks)
                        if "copy_v1" in blocks[0]:
                            if wrapped:
                                return {"status":code, "result":{}}
                            raise Fault("test negotiated rejection",code)
                        return {"status":200, "result":{"receipts":[dict(digest=key, bytes=len(raw),durable=True)]}}
                    with patch.object(checkpoint_peer,"call",side_effect=transport), \
                         patch("biomerte.checkpoint_delta.block_patches",return_value={key:dict(copy_v1=[],bytes=len(raw),digest=key)}):
                        async def run():
                            await checkpoint_peer.replicate(helper,target,{}, {key:len(raw)},Mock(),{"ab":shard},ref)
                        if code in (400,409,503):
                            await run()
                            self.assertEqual(len(attempts),2)
                            self.assertEqual(base64.b64decode(attempts[1][0]["data"]),raw)
                        else:
                            with self.assertRaises((ValueError, Fault)):
                                await run()
                            self.assertEqual(len(attempts),1)

    async def test_pull_retries_negotiated_errors_but_preserves_auth_and_disk_refusals(self):
        raw = b"checked"
        key = hashlib.sha256(raw).hexdigest()
        owner = {"worker_id":"mac"}
        ref = dict(service_id="s", sequence=5, digest="a"*64)
        block = dict(digest=key, bytes=len(raw))
        packet = {"payload": {"state": {"shards":[{"kind":"_receipt","prefix":"aa","blocks":[block]}]}}}
        for raises in (False,True):
            for code in (400,409,503,403,507):
                with self.subTest(raises=raises, code=code):
                    helper = SimpleNamespace(store=Mock(),_chunk_call=AsyncMock(return_value=[key]),
                        store_batch=AsyncMock(return_value=[dict(block,durable=True)]))
                    helper.store.begin_witnessed_pull.return_value = {key:len(raw)}
                    helper.store.head.return_value = dict(ref, sequence=3)
                    attempts = []
                    async def serve(helper, source, op, binding, **args):
                        attempts.append(args)
                        if "receipt_basis" in args:
                            if raises:
                                raise Fault("test pull refusal",code)
                            return {"status":code}
                        return {"status":200,"result":{"blocks":[dict(block,data=base64.b64encode(raw).decode())]}}
                    with patch.object(checkpoint_peer,"call",side_effect=serve), \
                         patch("biomerte.checkpoint_delta.pull_basis",return_value={"proof":"fixture"}):
                        async def run():
                            await checkpoint_peer.pull_blocks(helper,{},packet,owner,progress={},offered_ref=ref,receipt_copy=True)
                        if code in (400,409,503):
                            await run()
                            self.assertEqual(len(attempts),2)
                            self.assertNotIn("receipt_basis",attempts[1])
                        else:
                            with self.assertRaises((ValueError,Fault)):
                                await run()
                            self.assertEqual(len(attempts),1)
                            helper.store_batch.assert_not_called()

    def test_bad_copy_or_wrong_digest_never_materializes(self):
        source = b"some known bytes"
        key = hashlib.sha256(source).hexdigest()
        for block in (dict(digest=key, bytes=1, copy_v1=[[key, len(source), 1]]),
                      dict(digest=key, bytes=1, copy_v1=[[key, 0, 1]]),
                      dict(digest=key, bytes=1, copy_v1=[base64.b64encode(b"aa").decode()]),
                      dict(digest=key, bytes=BLOCK_BYTES+1, copy_v1=[[key, 0, 1]])):
            with self.assertRaises(ValueError):
                expand(block, lambda _: source)
