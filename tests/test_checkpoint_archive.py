"""Exercise release recovery from encrypted bytes after the only owner disappears."""
import hashlib
import json
import math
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


class OfflineReleaseFailover(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        from tests.load.replica import Replica
        Replica.setUpClass()
        cls.addClassCleanup(Replica.tearDownClass)

    async def test_signed_release_is_recoverable_after_owner_is_destroyed(self):
        import asyncio
        import time
        import uuid
        import importlib
        import os
        from tests.load.replica import Replica, SERVICE, SECRET
        site = Replica()
        server = None
        try:
            await site.setup_cluster()
            root = site.root / "worker"
            root.mkdir()
            witness_secret = "disposable-witness-credential-" * 2
            config = dict(cert=str(site.cert), key=str(site.tls_key), env=dict(
                SERVICE_AUTHORITY_ORIGIN=site.origin, STREAM_ROUTER_SECRET=SECRET,
                DURABLE_WITNESS_SECRET=witness_secret, DURABLE_WITNESS_ID="archive-fixture",
                CONTROLLER_RUNTIME=json.dumps(dict(service_id=SERVICE, authority=site.identity["node"],
                    operator_actor=site.consumer_actor, controller_aliases=["1" * 64, "2" * 64]))))
            (root / "fixture.json").write_text(json.dumps(config))
            program = pathlib.Path(__file__).parent / "load" / "archive-worker.mjs"
            server = await asyncio.create_subprocess_exec("node", str(program), str(root),
                stdout=asyncio.subprocess.PIPE, env=dict(os.environ, NODE_EXTRA_CA_CERTS=str(site.cert)))
            port = int(await asyncio.wait_for(server.stdout.readline(), 5))
            origin = f"https://127.0.0.1:{port}"
            for helper in site.helpers.values():
                helper.archive = CheckpointArchive(helper, origin)
            async def signed(op, args):
                status, result, details = await site.call_measured(op, args, uuid.uuid4().hex)
                self.assertEqual(200, status, details)
                return result
            task = "archive-failover-lease"
            lease = await signed("cap.acquire", dict(task=task, resource="load.0", contract="core.echo:1", enqueue=False))
            base = site.workers.head(SERVICE)
            # Seed the fixture's durable witness with the already dual-custody
            # bootstrap head, then exercise the production CAS and archive handlers.
            module = importlib.import_module(site.workers_module.__package__ + ".durable_witness")
            clock = site.coordinator_module.Coordinator(SECRET)
            witness = module.DurableWitness(site.client, clock, origin, witness_secret, witness_id="archive-fixture")
            await witness.refresh()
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
            if server and server.returncode is None:
                server.terminate()
                await server.wait()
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
