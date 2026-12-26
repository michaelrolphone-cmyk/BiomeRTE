"""Exercise release recovery from encrypted bytes after the only owner disappears."""
import gzip
import hashlib
import json
import math
import pathlib
import shutil
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch

from biomerte.checkpoint_archive import CheckpointArchive
from biomerte.checkpoint_chunks import ChunkError, STATE_FORMAT, canonical, iter_records, state_blocks
from biomerte.service_checkpoint import CheckpointError, CheckpointStore, checkpoint_ref, same_ref, select_current
from biomerte.service_daemon import CheckpointHelper
from biomerte.store import Fault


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


async def local_archive_worker(site, service, secret):
    """Run real archive/witness handlers over TLS against disposable R2/D1 bindings."""
    import asyncio
    import importlib
    import os
    root = site.root / "worker"
    root.mkdir()
    witness_secret = "disposable-witness-credential-" * 2
    config = dict(cert=str(site.cert), key=str(site.tls_key), env=dict(
        SERVICE_AUTHORITY_ORIGIN=site.origin, STREAM_ROUTER_SECRET=secret,
        DURABLE_WITNESS_SECRET=witness_secret, DURABLE_WITNESS_ID="archive-fixture",
        CONTROLLER_RUNTIME=json.dumps(dict(service_id=service, authority=site.identity["node"],
            operator_actor=site.consumer_actor, controller_aliases=["1" * 64, "2" * 64]))))
    (root / "fixture.json").write_text(json.dumps(config))
    program = pathlib.Path(__file__).parent / "load" / "archive-worker.mjs"
    server = await asyncio.create_subprocess_exec("node", str(program), str(root),
        stdout=asyncio.subprocess.PIPE, env=dict(os.environ, NODE_EXTRA_CA_CERTS=str(site.cert)))
    try:
        port = int(await asyncio.wait_for(server.stdout.readline(), 5))
        origin = f"https://127.0.0.1:{port}"
        for helper in site.helpers.values():
            helper.archive = CheckpointArchive(helper, origin)
        module = importlib.import_module(site.workers_module.__package__ + ".durable_witness")
        clock = site.coordinator_module.Coordinator(secret)
        witness = module.DurableWitness(site.client, clock, origin, witness_secret, witness_id="archive-fixture")
        await witness.refresh()
        return server, root, witness
    except BaseException:
        await stop_archive_worker(server)
        raise


async def stop_archive_worker(server):
    if server and server.returncode is None:
        server.terminate()
        await server.wait()


class ArchiveRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_negotiated_gzip_sends_exact_envelope_and_only_falls_back_on_unsupported_route(self):
        store = types.SimpleNamespace(key=b"k" * 32, service_id="runtime", scope_digest="c"*64)
        helper = types.SimpleNamespace(store=store, config={}, transport=types.SimpleNamespace(key="test"))
        archive = CheckpointArchive(helper, "https://archive.test")
        binding, ref = {"service_id": "runtime"}, {"digest": "b"*64}
        encrypted = archive.encrypt("block", ref["digest"], b"exact archived bytes")
        fields = dict(blocks=[{"digest": ref["digest"], "bytes": 20, "data": encrypted}])
        def reply(status):
            context = AsyncMock()
            context.__aenter__.return_value = types.SimpleNamespace(status=status, json=AsyncMock(return_value={"ok": True}))
            return context
        for status in (200, 404, 405, 415, 400, 401, 403, 409, 503, 507):
            with self.subTest(status=status):
                archive.gzip_three_pack = True
                helper.session = types.SimpleNamespace(post=Mock(side_effect=[reply(status), reply(200)]))
                if status in (200, 404, 405, 415):
                    self.assertEqual(await archive.request("put", binding, ref, **fields), {"ok": True})
                else:
                    with self.assertRaises(Fault) as raised:
                        await archive.request("put", binding, ref, **fields)
                    self.assertEqual(raised.exception.status, status)
                calls = helper.session.post.call_args_list
                self.assertTrue(calls[0].args[0].endswith("/gzip-put"))
                self.assertEqual(calls[0].kwargs["headers"]["Content-Type"], "application/gzip")
                wire = json.loads(gzip.decompress(calls[0].kwargs["data"]))
                self.assertEqual(wire, dict(binding=binding, checkpoint=ref, scope_digest=store.scope_digest, **fields))
                if status in (404, 405, 415):
                    self.assertFalse(archive.gzip_three_pack)
                    self.assertTrue(calls[1].args[0].endswith("/put"))
                    self.assertEqual(calls[1].kwargs["json"], wire)
                else:
                    self.assertEqual(len(calls), 1)

    async def test_paged_fallback_retains_exact_stage_after_indeterminate_final_and_restores(self):
        store = types.SimpleNamespace(key=b"k"*32,service_id="runtime",scope_digest="a"*64)
        archive = CheckpointArchive(types.SimpleNamespace(store=store),"https://archive.test")
        packet={"digest":"b"*64,"payload":{"service_id":"runtime","sequence":2,"large":"x"*3200000}}
        ref=checkpoint_ref(packet)
        binding={"service_id":"runtime","grant_token":"fixture"}
        refs={hashlib.sha256(str(i).encode()).hexdigest():i+1 for i in range(13016)}
        staged={}
        calls=[]
        lost=True
        async def worker(op,binding,checkpoint,**fields):
            nonlocal lost
            calls.append(op)
            if op=="seal":
                raise Fault("legacy body too large",413)
            if op=="seal-page":
                self.assertLessEqual(len(json.dumps(dict(binding=binding,checkpoint=checkpoint,scope_digest=store.scope_digest,**fields)).encode()),4*1024*1024)
                stage,index,parts,digest=(fields[k] for k in ("stage","index","parts","hash"))
                self.assertEqual(archive._page_hash(parts),digest)
                self.assertEqual(stage["pack_hashes"][index],digest)
                staged[index]=(stage,parts)
                return dict(staged=True,index=index,hash=digest)
            if op=="seal-paged":
                self.assertEqual(len(staged),len(fields["stage"]["pack_hashes"]))
                if lost:
                    lost=False
                    raise TimeoutError("lost final receipt")
                return dict(durable=True,checkpoint=checkpoint,paged_seal=True)
            all_parts=[part for _,parts in staged.values() for part in parts]
            encrypted="".join(row[2] for row in sorted((r for r in all_parts if r[0]=="root"),key=lambda r:r[1]))
            if op=="root-info":
                return dict(root_bytes=len(encrypted),root_pages=(len(encrypted)+512*1024-1)//(512*1024),root_hash=archive._page_hash(encrypted))
            if op=="root-page":
                index=fields["index"]
                data=encrypted[index*512*1024:(index+1)*512*1024]
                return dict(index=index,data=data,hash=archive._page_hash(data))
            raise AssertionError(op)
        archive.request=worker
        with self.assertRaises(TimeoutError):
            await archive.seal_root(binding,packet,refs)
        old_stage=archive.pending_paged["stage"]
        previous_calls=calls.count("seal-page")
        await archive.seal_root(binding,packet,refs)
        self.assertEqual(calls.count("seal-page"),previous_calls)
        self.assertEqual(calls.count("seal"),1)
        self.assertEqual(calls.count("seal-paged"),2)
        self.assertIsNone(archive.pending_paged)
        self.assertEqual(archive.sealed_reference,ref)
        self.assertEqual(archive.sealed_blocks,set(refs))
        root=(await archive.root_paged(binding,ref))["root"]
        self.assertEqual(archive._page_hash(root),old_stage["root_hash"])
        self.assertEqual(json.loads(archive.decrypt("root",ref["digest"],root)),packet)

    async def test_archive_collection_is_shared_and_drains_bounded_backlog(self):
        archive=CheckpointArchive(types.SimpleNamespace(store=types.SimpleNamespace(key=b'k'*32)),'https://archive.test')
        archive.request=AsyncMock(side_effect=[{'more':True},{'more':False}])
        with patch('biomerte.checkpoint_archive.time.monotonic',return_value=100) as clock:
            self.assertTrue(await archive.collect({},{}))
            self.assertFalse(await archive.collect({},{}))
            clock.return_value=102
            self.assertTrue(await archive.collect({},{}))
            clock.return_value=150
            self.assertFalse(await archive.collect({},{}))
        self.assertEqual(archive.request.await_count,2)

    async def test_transient_seal_failure_preserves_last_durable_block_cache(self):
        store = types.SimpleNamespace(key=b"k" * 32, service_id="runtime", scope_digest="a" * 64)
        archive = CheckpointArchive(types.SimpleNamespace(store=store), "https://archive.test")
        packet = {"digest": "b" * 64, "payload": {"service_id": "runtime", "sequence": 2}}
        previous = {"service_id": "runtime", "digest": "c" * 64, "sequence": 1}
        block = "d" * 64
        archive.sealed_blocks = {block}
        archive.sealed_reference = previous
        archive.request = AsyncMock(side_effect=[Fault("Overloaded", 503), Fault("Missing blocks", 409)])
        with self.assertRaises(Fault):
            await archive.seal_root({}, packet, {block: 9})
        self.assertEqual(archive.sealed_reference, previous)
        self.assertEqual(archive.sealed_blocks, {block})
        with self.assertRaises(Fault):
            await archive.seal_root({}, packet, {block: 9})
        self.assertIsNone(archive.sealed_reference)
        self.assertFalse(archive.sealed_blocks)

    async def test_background_seed_is_bounded_and_foreground_reuses_sealed_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            store = CheckpointStore(str(pathlib.Path(directory) / "checkpoint.db"), "runtime", "a"*64, b"k"*32)
            self.addCleanup(store.close)
            binding = dict(service_id="runtime", boot_epoch="epoch", worker_id="mac", worker_incarnation="one",
                           manifest_revision="b"*64, grant_token="token")
            archive = CheckpointArchive(types.SimpleNamespace(store=store), "https://archive.test")
            objects = ArchiveObjects()
            archive.request = AsyncMock(side_effect=objects.request)
            def shard(index):
                kind = "data" + str(index)
                raw = canonical([[kind, "row", {"value": "x"*210000}]])
                return store.chunks.write_shard(kind, hashlib.sha256(b"row").hexdigest()[:2], raw)
            state = dict(format=STATE_FORMAT, site="test", authority="runtime", shards=[shard(i) for i in range(11)])
            packet = store.bootstrap(state, {"source_receipt": "paired"})
            objects.head = checkpoint_ref(packet)
            archive.seed_candidate = (binding, packet)
            for _ in range(10):
                before = sum(block["bytes"] for block in objects.blocks.values())
                await archive.seed_step()
                growth = sum(block["bytes"] for block in objects.blocks.values()) - before
                self.assertLessEqual(growth, 1024*1024)
                if archive.sealed_reference:
                    break
            self.assertEqual(archive.sealed_reference, objects.head)
            self.assertEqual(len(objects.blocks), 11)
            archive.request.reset_mock()
            await archive.seed_step()
            archive.request.assert_not_awaited()
            newer = store.advance(dict(state, shards=state["shards"]+[shard(12)]), binding)
            await archive.seal(binding, newer)
            pending = [op.kwargs["digests"] for op in archive.request.await_args_list if op.args[0] == "missing"]
            self.assertEqual(pending, [])
            self.assertEqual([c.args[0] for c in archive.request.await_args_list], ["put", "seal"])
            self.assertEqual(len(objects.blocks), 12)
            self.assertEqual(objects.head, checkpoint_ref(packet))

            # A newer archive advertises sparse sealing on a complete, checked
            # receipt. Its next warm delta uses a single membership commit.
            archive.sparse_seal = True
            later = store.advance(dict(state, shards=state["shards"]+[shard(13)]), binding)
            async def sparse(op, binding, ref, **body):
                self.assertEqual("seal-delta", op)
                for block in body["delta"]:
                    self.assertIn({"bytes": block["bytes"], "digest": block["digest"]}, body["blocks"])
                    objects.blocks[block["digest"]] = block
                return dict(await objects.request("seal", binding, ref, **body), sparse_seal=True, two_pack_seal=True)
            archive.request = AsyncMock(side_effect=sparse)
            await archive.seal(binding, later)
            archive.request.assert_awaited_once()
            self.assertTrue(archive.sparse_seal)
            self.assertEqual(checkpoint_ref(later), archive.sealed_reference)

            pair = store.advance(dict(state, shards=state["shards"]+[shard(i) for i in range(20, 27)]), binding)
            archive.request.reset_mock()
            await archive.seal(binding, pair)
            archive.request.assert_awaited_once()
            delta = archive.request.await_args.kwargs["delta"]
            self.assertGreater(sum(row["bytes"] for row in delta), 1024 * 1024)
            pair_digest = checkpoint_ref(pair)["digest"]
            self.assertEqual(json.loads(archive.decrypt("root", pair_digest, objects.roots[pair_digest])), pair)
            for row in delta:
                plaintext = archive.decrypt("block", row["digest"], objects.blocks[row["digest"]]["data"])
                self.assertEqual(hashlib.sha256(plaintext).hexdigest(), row["digest"])

            # A gzip-capable archive can accept the third independently bounded
            # pack without an earlier PUT. The sole surviving old reader still
            # receives its ordinary v1 ciphertext for every member.
            archive.gzip_three_pack = True
            triple = store.advance(dict(state, shards=state["shards"]+[shard(i) for i in range(30, 42)]), binding)
            archive.request.reset_mock()
            await archive.seal(binding, triple)
            archive.request.assert_awaited_once()
            rows = archive.request.await_args.kwargs["delta"]
            self.assertGreater(sum(row["bytes"] for row in rows), 2 * 1024 * 1024)
            reader = CheckpointArchive(types.SimpleNamespace(store=store), "https://archive.test")
            for row in rows:
                raw = reader.decrypt("block", row["digest"], row["data"])
                self.assertEqual((len(raw), hashlib.sha256(raw).hexdigest()), (row["bytes"], row["digest"]))

            # An archive rollback can reject the extension after negotiating
            # it. Recover through the original protocol on this same call.
            async def rollback(op, binding, ref, **body):
                if op == "seal-delta":
                    raise Fault("Unknown archive operation", 404)
                return await objects.request(op, binding, ref, **body)
            archive.request = AsyncMock(side_effect=rollback)
            last = store.advance(dict(state, shards=state["shards"]+[shard(14)]), binding)
            await archive.seal(binding, last)
            self.assertEqual([call.args[0] for call in archive.request.await_args_list],
                             ["seal-delta", "put", "seal"])
            self.assertFalse(archive.sparse_seal)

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
                shards = []
                for key in ("rover", "spider"):
                    raw = canonical([["leases", key, {"state": lease_state, "generation": generation}]])
                    prefix = hashlib.sha256(key.encode()).hexdigest()[:2]
                    shards.append(owner.store.chunks.write_shard("leases", prefix, raw))
                return dict(format=STATE_FORMAT, site="house", authority="authority", shards=shards)
            try:
                held = owner.store.bootstrap(state("held", 1), {"source_receipt": "paired"})
                for block in state_blocks(held["payload"]["state"]):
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
                recovery = objects.connect(standby)
                refs = state_blocks(released["payload"]["state"])
                last = list(refs)[-1]
                bad_data = recovery.encrypt("block", last, b"x" * refs[last])
                with patch.dict(objects.blocks[last], data=bad_data):
                    with self.assertRaisesRegex(ChunkError, "digest mismatch"):
                        await recovery.restore(successor, objects.head)
                self.assertEqual(standby.store.chunks.missing(refs), list(refs))
                self.assertEqual(standby.store.retained(), [checkpoint_ref(held)])

                chunks = standby.store.chunks
                with patch.object(chunks, "put_many", wraps=chunks.put_many) as install:
                    restored = await recovery.restore(successor, objects.head)
                install.assert_called_once()
                self.assertEqual(list(install.call_args.args[0]), list(refs))
                selection = select_current("runtime", objects.head, {"pi": restored}, ["mac", "pi"], "two")
                restored_packet = standby.store.select_witnessed(selection["head"])
                rows = list(iter_records(restored_packet["payload"]["state"], standby.store.chunks.get))
                self.assertEqual(rows, [["leases", key, {"state": "released", "generation": 2}]
                                        for key in ("rover", "spider")])

                # A substituted old root fails authentication against the witnessed digest.
                objects.roots[ref["digest"]] = archive.encrypt("root", held["digest"], canonical(held))
                with self.assertRaises(CheckpointError):
                    await objects.connect(standby).restore(successor, objects.head)
            finally:
                standby.store.close()


class OfflineReleaseFailover(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        from tests.load.replica import Replica
        Replica.setUpClass()
        cls.addClassCleanup(Replica.tearDownClass)

    async def test_survivor_serves_only_confirmed_reads_until_a_second_copy_returns(self):
        import asyncio
        import uuid
        from tests.load.replica import Replica, SERVICE
        site = Replica()

        async def call(op, args):
            return await site.call_measured(op, args, uuid.uuid4().hex)

        try:
            await site.setup_cluster()
            args = dict(task="survivor", contract="core.echo:1", resource="load.0", enqueue=False)
            status, lease, _ = await call("cap.acquire", args)
            self.assertEqual(status, 200)
            status, release, _ = await call("cap.release", dict(lease=lease["id"], generation=lease["generation"]))
            self.assertEqual(status, 200)
            head = site.workers.head(SERVICE)
            await site.stop_authority("mac")
            await site.daemon.execution.close()
            await site.stop_helper("mac")
            site.clock.advance(31)
            grant = site.heartbeat("pi")["assignments"][0]
            await site.promote("pi", grant)
            self.assertTrue(same_ref(site.daemon.read_only_checkpoint, head))
            status, rows, _ = await call("cap.leases", {"task": "survivor"})
            self.assertEqual((status, rows[0]["state"], rows[0]["generation"]), (200, "released", release["generation"]))
            for op, arguments in (("cap.acquire", args), ("knowledge.put", {"key": "new", "body": {"x": 1}}),
                                  ("provider.poll", {"provider": "builtin"})):
                status, _, _ = await call(op, arguments)
                self.assertEqual(status, 503, op)
            self.assertTrue(same_ref(head, site.workers.head(SERVICE)))
            helper = site.helpers["pi"]
            with self.assertRaisesRegex(Fault, "differs"):
                await helper.confirm_read_baseline(dict(binding=site.binding, checkpoint=head["digest"],
                                                        read_state="0"*64))
            site.heartbeat("mac")
            site.start_helper("mac")
            await site.eventually(lambda: ("mac", SERVICE) in site.workers.links, "peer did not reconnect")
            async with asyncio.timeout(15):
                while site.daemon.read_only_checkpoint is not None:
                    await asyncio.sleep(.1)
            status, new_lease, _ = await call("cap.acquire", args)
            self.assertEqual(status, 200)
            self.assertGreater(new_lease["generation"], release["generation"])
            self.assertGreater(site.workers.head(SERVICE)["sequence"], head["sequence"])
        finally:
            await site.cleanup()
            if getattr(site, "daemon", None) and site.daemon.execution:
                await site.daemon.execution.close()
            site.directory.cleanup()

    async def test_signed_release_is_recoverable_after_owner_is_destroyed(self):
        import asyncio
        import time
        import uuid
        from tests.load.replica import Replica, SERVICE, SECRET
        site = Replica()
        server = None
        try:
            await site.setup_cluster()
            server, root, witness = await local_archive_worker(site, SERVICE, SECRET)
            async def signed(op, args):
                status, result, details = await site.call_measured(op, args, uuid.uuid4().hex)
                self.assertEqual(200, status, details)
                return result
            task = "archive-failover-lease"
            lease = await signed("cap.acquire", dict(task=task, resource="load.0", contract="core.echo:1", enqueue=False))
            base = site.workers.head(SERVICE)
            # Seed the fixture's durable witness with the already dual-custody
            # bootstrap head, then exercise the production CAS and archive handlers.
            await witness.commit(site.helpers["mac"].store.get(base))
            site.workers.durable_witness = witness
            await site.set_fault("pi-offline")
            samples = []
            async def measured(op, args):
                started = time.monotonic()
                value = await signed(op, args)
                samples.append(dict(operation=op, elapsed_ms=round(1000 * (time.monotonic()-started), 2)))
                return value
            released = await measured("cap.release", dict(lease=lease["id"], generation=lease["generation"]))
            expected = {released["id"]: released["generation"]}
            for _ in range(getattr(self, "sample_pairs", 0)):
                entry = await measured("cap.acquire", dict(task=task, resource="load.0",
                                                         contract="core.echo:1", enqueue=False))
                released = await measured("cap.release", dict(lease=entry["id"], generation=entry["generation"]))
                expected[released["id"]] = released["generation"]
            released_at = time.monotonic()
            self.assertEqual("released", released["state"])
            head = witness.head(SERVICE)
            self.assertNotEqual(site.helpers["pi"].store.head()["digest"], head["digest"])
            self.assertGreater(len(list((root / "bucket").iterdir())), 0)
            await asyncio.sleep(1)
            loss_at = time.monotonic()
            await site.stop_authority("mac")
            await site.daemon.execution.close()
            site.helper_tasks["mac"].cancel()
            await asyncio.gather(site.helper_tasks["mac"], return_exceptions=True)
            site.helpers["mac"].store.close()
            shutil.rmtree(site.root / "mac")
            await site.eventually(lambda: ("mac", SERVICE) not in site.workers.links, "owner helper still connected")
            site.clock.advance(31)
            grant = site.heartbeat("pi")["assignments"][0]
            site.start_helper("pi")
            await site.eventually(lambda: ("pi", SERVICE) in site.workers.links, "standby did not reconnect")
            await site.promote("pi", grant)
            rows = await signed("cap.leases", {"task": task})
            self.assertEqual(expected, {r["id"]: r["generation"] for r in rows if r["state"] == "released"})
            self.assertEqual(len(expected), len(rows))
            counts = json.loads((root / "operations.json").read_text())
            self.assertGreaterEqual(counts["root"], 1)
            self.assertGreaterEqual(counts["blocks"], 1)
            times = sorted(row["elapsed_ms"] for row in samples)
            self.archive_report = dict(format="managed-archive-failover/1", samples=samples,
                witnessed_p95_ms=times[math.ceil(.95*len(times))-1], cold_release_ms=samples[0]["elapsed_ms"],
                released_leases_recovered=len(rows), final_release_generation=released["generation"],
                owner_loss_after_release_s=round(loss_at-released_at, 3), archive_requests=counts,
                byte_custody="filesystem R2 binding fixture, production Worker archive and D1 CAS handlers",
                transport="signed managed runtime over loopback TLS with the Pi helper offline",
                owner_removed=True, expiry_simulated_s=31, restored_from_current_witness=True)
        finally:
            await stop_archive_worker(server)
            await site.cleanup()
            if getattr(site, "daemon", None) and site.daemon.execution:
                await site.daemon.execution.close()
            site.directory.cleanup()


if __name__ == "__main__":
    import argparse
    import sys
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", required=True, type=pathlib.Path)
    parser.add_argument("--pairs", type=int, default=10)
    options = parser.parse_args()
    case = OfflineReleaseFailover("test_signed_release_is_recoverable_after_owner_is_destroyed")
    case.sample_pairs = options.pairs
    outcome = unittest.TextTestRunner().run(unittest.TestSuite([case]))
    if not outcome.wasSuccessful() or outcome.skipped:
        sys.exit(1)
    options.report.write_text(json.dumps(case.archive_report, indent=2) + "\n")
