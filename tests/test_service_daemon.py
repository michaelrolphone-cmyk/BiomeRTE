"""Cross-repository TLS/WS integration with real helpers and scoped authorities.

Set GATEWAY_SOURCE to the companion BiomeRTE-Heorku-Gateway-Stream checkout.
An adjacent checkout with that repository name is also detected. The default
local suite skips these cases when the companion checkout is absent. Setting
GATEWAY_SOURCE makes the companion protocol tests mandatory.
Both HTTP and WebSocket RPCs run over a local TLS server; native signatures, checkpoint
storage, preparation, fencing, and activation use their real implementations.
Only the physical provider is a generated-key fixture.
"""
import asyncio
import contextlib
import importlib
import json
import os
import pathlib
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import types
import unittest
import uuid
from unittest.mock import AsyncMock, Mock, patch

try:
    from aiohttp import ServerDisconnectedError, ClientSession, ClientConnectorCertificateError, TCPConnector, web
    from aiohttp.test_utils import TestServer
except ModuleNotFoundError as error:
    if os.environ.get("GATEWAY_SOURCE"):
        raise
    raise unittest.SkipTest(
        'Optional companion integration requires aiohttp; install the companion '
        'gateway requirements and set GATEWAY_SOURCE to run it') from error

from biomerte.app import Application, initialize
from biomerte.api import Context
from biomerte import providers
from biomerte.identity import generate, fingerprint, sign
from biomerte.service_authority import ScopedAuthority
from biomerte.service_checkpoint import ADAPTER_PROTOCOL, CheckpointError, CheckpointStore, checkpoint_ref, same_ref
from biomerte.service_daemon import CheckpointHelper, AuthorityDaemon, local_rpc, scope_digest
from biomerte.store import Fault


SECRET = "gateway-fixture-secret-" + "s" * 40
SERVICE = "relay-authority"
RESOURCE = "relay.integration"
CONTRACT = "relay.integration:1"


class Clock:
    def __init__(self):
        self.now = 0.0
    def __call__(self):
        return self.now
    def advance(self, seconds):
        self.now += seconds


class DaemonEntryPointTest(unittest.TestCase):
    def test_module_entry_point_can_prepare_controller_before_serving_forever(self):
        # Importing service_daemon as a library runs past its __main__ guard.
        # Use the container's execution order and exercise a real prepare call
        # at the moment the CLI hands over to the long-running event loop.
        import runpy
        with tempfile.TemporaryDirectory() as home:
            config = pathlib.Path(home) / "service.json"
            config.write_text(json.dumps(dict(authority_kind="controller", authority_home=home)))
            grant = dict(service_id="controller", manifest_revision="revision", worker_id="mac",
                         worker_incarnation="one", boot_epoch="epoch", grant_token="token")
            original_run = asyncio.run

            async def probe(config, role):
                self.assertEqual(role, "helper")
                cls = program["CheckpointHelper"]
                helper = cls.__new__(cls)
                helper.validate = AsyncMock()
                helper.config = config
                helper.lock = asyncio.Lock()
                helper.store = Mock()
                helper.store.receipt.return_value = {"ready": True}
                helper.store.phase.return_value = dict(binding=grant)
                self.assertEqual(await helper.prepare({"binding": grant}), {"ready": True})
                helper.validate.assert_awaited_with(grant)

            def startup(coro):
                nonlocal program
                program = coro.cr_frame.f_globals
                program["serve"] = probe
                original_run(coro)

            program = None
            with patch.object(sys, "argv", ["service_daemon", "--role", "helper", "--config", str(config)]), \
                    patch.object(asyncio, "run", side_effect=startup) as started, \
                    patch('logging.basicConfig'), patch.dict(sys.modules):
                sys.modules.pop("biomerte.service_daemon", None)
                runpy.run_module("biomerte.service_daemon", run_name="__main__")
                started.assert_called_once()


class ControllerPublicationTest(unittest.IsolatedAsyncioTestCase):
    def controller(self):
        daemon = AuthorityDaemon.__new__(AuthorityDaemon)
        daemon.binding = {"boot_epoch": "current"}
        daemon.config = {"authority_kind": "controller"}
        daemon.lock = asyncio.Lock()
        daemon.event_lock = asyncio.Lock()
        daemon.require_effect = Mock()
        daemon.authority = Mock()
        daemon.publish = AsyncMock()
        daemon.events = Mock()
        daemon.last_generation = None
        daemon.execution = Mock(active_phase=True, read=asyncio.to_thread,
            status_read=AsyncMock(return_value={"state": "succeeded"}),
            wait_for=AsyncMock(return_value=True), dirty=Mock(return_value=17))
        async def write(key, work, **options):
            result = await asyncio.to_thread(work)
            return result, 1, False
        daemon.execution.write = write
        return daemon

    async def test_empty_events_and_maintenance_do_not_publish_from_tick(self):
        daemon = self.controller()
        daemon.events.active.return_value = False
        daemon.authority.checkpoint_is_dirty.return_value = False
        await daemon.maintain_once()
        await daemon.maintain_events_once()
        daemon.authority.maintain.assert_called_once()
        daemon.events.deliver.assert_not_called()
        daemon.publish.assert_not_awaited()
        daemon.execution.dirty.assert_not_called()
        daemon.events.active.return_value = True
        daemon.authority.checkpoint_is_dirty.return_value = True
        await daemon.maintain_events_once()
        daemon.events.deliver.assert_called_once()
        daemon.execution.dirty.assert_called_once()
        daemon.publish.assert_not_awaited()

    async def test_slow_event_callback_leaves_controller_reads_and_tick_available(self):
        daemon = self.controller()
        entered, release = threading.Event(), threading.Event()
        daemon.events.deliver.side_effect = lambda: (entered.set(), release.wait(5))
        delivery = asyncio.create_task(daemon.maintain_events_once())
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            await asyncio.wait_for(daemon.maintain_once(), 1)
            reply = await asyncio.wait_for(daemon.dispatch({"type": "call", "id": "status",
                "binding": daemon.binding, "envelope": {"operation": "cap.status"}}), 1)
            self.assertEqual(reply["status"], 200)
            self.assertFalse(delivery.done())
            daemon.authority.maintain.assert_called_once()
        finally:
            release.set()
            await delivery

    async def test_event_callback_barrier_waits_for_sequence_and_rechecks_grant(self):
        from biomerte.controller_events import ManagedEvents
        daemon = self.controller()
        events = ManagedEvents.__new__(ManagedEvents)
        events.daemon, events.config = daemon, {}
        events.loop = asyncio.get_running_loop()
        events._barrier_override = None
        await asyncio.to_thread(events.barrier)
        daemon.execution.wait_for.assert_awaited_once_with(17)
        daemon.require_effect.assert_called_once()
        daemon.execution.wait_for.return_value = False
        with self.assertRaises(Fault):
            await asyncio.to_thread(events.barrier)
        daemon.require_effect.assert_called_once()

    async def test_disconnect_retries_preparation_before_authority_registration(self):
        daemon = self.controller()
        daemon.execution = None
        daemon.transport = Mock(validate=AsyncMock(side_effect=asyncio.CancelledError))
        daemon.phase = AsyncMock(side_effect=[
            ServerDisconnectedError("private transport detail"),
            {"checkpoint": "stale"}, {"checkpoint": "current"}])
        with patch.dict(os.environ, BIOME_SERVICE_CHECKPOINT="current"), \
             patch("biomerte.service_daemon.asyncio.sleep", new_callable=AsyncMock) as backoff, \
             self.assertLogs("biomerte.service", level="WARNING") as logs:
            with self.assertRaises(asyncio.CancelledError):
                await daemon.authority_loop()
        self.assertEqual(backoff.await_count, 2)
        self.assertEqual(daemon.phase.await_count, 3)
        daemon.authority.prepare_fences.assert_called_once_with("current", {})
        daemon.publish.assert_awaited_once()
        daemon.transport.validate.assert_awaited_once_with(daemon.binding)
        self.assertNotIn("private transport detail", " ".join(logs.output))

    async def test_helper_rechecks_incarnation_after_a_dropped_status_response(self):
        helper = CheckpointHelper.__new__(CheckpointHelper)
        helper.config = {"authority_kind": "controller", "incarnation_check_s": 0}
        helper.registered_epoch = "one"
        worker = {"worker_id": "mac", "worker_incarnation": "a"}
        helper.workers = AsyncMock(side_effect=[
            ServerDisconnectedError(), ServerDisconnectedError(),
            ({"boot_epoch": "one"}, {"mac": worker}), ServerDisconnectedError(),
            ({"boot_epoch": "two"}, {"mac": worker})])
        ws = Mock(closed=False, close=AsyncMock())
        await asyncio.wait_for(helper.watch_incarnation(ws, worker), 1)
        self.assertEqual(helper.workers.await_count, 5)
        ws.close.assert_awaited_once()

    async def test_grant_renewal_survives_public_network_disconnect(self):
        daemon = self.controller()
        daemon.transport = Mock(check_grant=AsyncMock(side_effect=[
            ServerDisconnectedError(), {"grant_generation": 22, "lease_ttl_s": 12}]))
        with patch("biomerte.service_daemon.asyncio.sleep", side_effect=[None, asyncio.CancelledError]):
            with self.assertRaises(asyncio.CancelledError):
                await daemon.renew_controller_grant()
        self.assertEqual(daemon.last_generation, 22)
        self.assertEqual(daemon.transport.check_grant.await_count, 2)

    async def test_start_fences_checks_exact_controller_grant_once_per_attempt(self):
        grant = dict(service_id="controller", manifest_revision="revision", worker_id="mac",
                     worker_incarnation="incarnation", boot_epoch="epoch", grant_token="token")
        coordinator = Mock(validate=AsyncMock())
        helper = CheckpointHelper.__new__(CheckpointHelper)
        helper.config = dict(authority_kind="controller", service_id="controller", worker_id="mac")
        helper.transport, helper.token, helper.replication = coordinator, "helper-token", "complete"
        helper.store = Mock()
        helper.store.phase.return_value = dict(binding=grant, phase="prepared", checkpoint="root")
        helper.store.generation_floors.return_value = {}
        app = web.Application()
        app.router.add_post("/adapter", helper.handle)
        async with TestServer(app) as server, ClientSession() as session:
            daemon = AuthorityDaemon.__new__(AuthorityDaemon)
            daemon.config, daemon.session, daemon.binding = helper.config, session, grant
            daemon.url, daemon.token = str(server.make_url("/adapter")), helper.token
            daemon.transport, daemon.lock = coordinator, asyncio.Lock()
            daemon.authority, daemon.publish = Mock(), AsyncMock()
            with patch.dict(os.environ, BIOME_SERVICE_CHECKPOINT="root"):
                await daemon.start_fences()
                coordinator.validate.assert_awaited_once_with(grant)
                daemon.authority.prepare_fences.assert_called_once_with("root", {})
                daemon.publish.assert_awaited_once()

                for expected_status in (503, 409):
                    with self.subTest(expected_status=expected_status):
                        coordinator.validate.reset_mock()
                        coordinator.validate.side_effect = (Fault("Revoked grant", 503)
                                                            if expected_status == 503 else None)
                        helper.store.phase.return_value = dict(binding=dict(grant, boot_epoch="old"))
                        with self.assertRaises(Fault) as failure:
                            await daemon.start_fences()
                        self.assertEqual(failure.exception.status, expected_status)
                        coordinator.validate.assert_awaited_once_with(grant)
                        self.assertEqual(daemon.authority.prepare_fences.call_count, 1)
                        self.assertEqual(daemon.publish.await_count, 1)

    async def test_event_delivery_reports_the_failing_stage_and_status_without_data(self):
        daemon = self.controller()
        daemon.events.deliver.side_effect = Fault("private callback payload", 409)
        with self.assertLogs("biomerte.service", level="WARNING") as logs, \
             patch("biomerte.service_daemon.asyncio.sleep", side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                await daemon.event_loop()
        self.assertIn("stage=event_delivery status=409", " ".join(logs.output))
        self.assertNotIn("private callback payload", " ".join(logs.output))

    async def test_live_publication_without_standby_avoids_full_status_probe(self):
        helper = CheckpointHelper.__new__(CheckpointHelper)
        helper.config = {"authority_kind": "controller", "worker_id": "mac",
                         "replica_workers": ["mac", "pi"]}
        binding = {"boot_epoch": "boot"}
        packet = {"payload": {"service_id": "controller", "sequence": 5, "state": {}},
                  "digest": "a" * 64}
        ref = checkpoint_ref(packet)
        reply = {"binding": binding, "checkpoint": ref,
                 "head": dict(ref, boot_epoch="boot"), "acknowledgements": []}
        helper.witness_reference_epoch = None
        helper.replica_blocks = {}
        helper.validate = AsyncMock()
        helper.workers = AsyncMock(return_value=({"boot_epoch": "boot"}, {"mac": {"worker_id": "mac"}}))
        helper.status = AsyncMock(side_effect=AssertionError("No standby to inspect"))
        helper.replicate_chunks = AsyncMock()
        helper.transport = types.SimpleNamespace(request=AsyncMock(return_value=reply))
        helper.store = types.SimpleNamespace(published=Mock())

        from biomerte.checkpoint_archive import CustodyPending
        with self.assertRaises(CustodyPending):
            await helper.publish_packet(binding, packet)
        helper.status.assert_not_awaited()
        helper.transport.request.assert_not_awaited()
        helper.store.published.assert_not_called()
        self.assertEqual("degraded", helper.replication)

    async def test_large_historical_join_uses_archive_and_reconsiders_warm_or_staged_peers(self):
        from biomerte.checkpoint_archive import CustodyPending
        from biomerte.checkpoint_chunks import BLOCK_BYTES, STATE_FORMAT, describe_shard, state_blocks
        from biomerte.service_daemon import CATCHUP_LARGE_PROBE_S
        helper = CheckpointHelper.__new__(CheckpointHelper)
        helper.archive = object()
        helper.join_probes = {}
        helper.ensure_remote_custody = AsyncMock()
        binding = {"boot_epoch": "boot", "grant_token": "grant"}
        pi = {"worker_id": "pi", "worker_incarnation": "one"}
        joining = {("pi", "one"): {"sequence": 1}}
        key = helper.replica_key(binding, pi)
        helper.replica_blocks = {key: set()}
        parts = [describe_shard("records", "%02x" % i, bytes([i]) * BLOCK_BYTES) for i in range(5)]
        state = dict(format=STATE_FORMAT, authority="controller", site="test", shards=parts)
        packet = {"payload": {"state": state}}
        async def choose():
            return await helper.custody_targets(binding, packet, [pi], joining, None)
        with patch("biomerte.service_daemon.time.monotonic", return_value=100) as clock:
            self.assertEqual([], await choose())
            helper.ensure_remote_custody.assert_awaited_with(binding, packet, [], None)
            clock.return_value = 100 + CATCHUP_LARGE_PROBE_S
            self.assertEqual([pi], await choose())  # progress since the peer's last signed base
            self.assertEqual([], await choose())
            helper.replica_blocks[key] = set(state_blocks(state)) - {parts[-1]["blocks"][0]["digest"]}
            self.assertEqual([pi], await choose())  # do not delay a newly warm base
            helper.replica_blocks[key].clear()
            helper.ensure_remote_custody.side_effect = CustodyPending()
            self.assertEqual([pi], await choose())  # the peer must actually ACK if the archive fails
            helper.archive = None
            helper.ensure_remote_custody.side_effect = None
            self.assertEqual([pi], await choose())
            helper.ensure_remote_custody.assert_awaited_with(binding, packet, [pi], None)

    async def test_advancing_peer_still_far_behind_does_not_displace_archive_custody(self):
        from biomerte.checkpoint_archive import CustodyPending
        from biomerte.checkpoint_chunks import BLOCK_BYTES, STATE_FORMAT, describe_shard, state_blocks

        helper = CheckpointHelper.__new__(CheckpointHelper)
        binding = {"boot_epoch": "boot", "grant_token": "grant"}
        peer = {"worker_id": "pi", "worker_incarnation": "one"}
        key = helper.replica_key(binding, peer)
        helper.join_probes = {"pi": (key, 160, 12)}
        helper.replica_blocks = {key: set()}
        helper.catching_up = {("pi", "one")}
        helper.archive = types.SimpleNamespace(seal=AsyncMock())
        state = dict(format=STATE_FORMAT, authority="controller", site="test", shards=[
            describe_shard("records", "%02x" % i, bytes([i]) * BLOCK_BYTES) for i in range(5)])
        packet = {"digest": "a" * 64, "payload": {"service_id": "controller", "sequence": 40, "state": state}}
        helper.config = {"authority_kind": "controller"}
        joining = {("pi", "one"): {"sequence": 13}}

        async def choose():
            return await helper.custody_targets(binding, packet, [peer], joining, None)

        with patch("biomerte.service_daemon.time.monotonic", return_value=101) as clock:
            for sequence in (13, 17, 19):
                joining[("pi", "one")]["sequence"] = sequence
                self.assertEqual([], await choose())
                self.assertEqual((binding, checkpoint_ref(packet)), helper.archive_recoverable)
            self.assertEqual((key, 160, 12), helper.join_probes["pi"])
            self.assertEqual({("pi", "one")}, helper.catching_up)

            # An unavailable or unconfigured archive must still try the peer.
            helper.archive.seal.side_effect = CustodyPending()
            self.assertEqual([peer], await choose())
            helper.archive.seal.side_effect = None
            archive, helper.archive = helper.archive, None
            self.assertEqual([peer], await choose())
            helper.archive = archive

            clock.return_value = 160
            self.assertEqual([peer], await choose())  # Previously staged bytes get a bounded reconsideration.
            clock.return_value = 161
            helper.join_probes["pi"] = (key, 220, 19)
            joining[("pi", "one")]["sequence"] = 20
            helper.replica_blocks[key] = set(list(state_blocks(state))[:-1])
            self.assertEqual([peer], await choose())  # Verified newer base with one block outstanding.
            self.assertNotIn("pi", helper.join_probes)

    async def test_missing_join_receipt_reaches_deadline_without_granting_custody(self):
        from biomerte.checkpoint_archive import CustodyPending
        helper = CheckpointHelper.__new__(CheckpointHelper)
        helper.config = dict(authority_kind="controller", worker_id="mac", replica_workers=["mac", "pi"])
        peer = {"worker_id": "pi", "worker_incarnation": "one"}
        workers = {"pi": peer}
        helper.validate = AsyncMock()
        helper.push_bases = {("pi", "one"): {"sequence": 1}}
        helper.archive = None
        helper.replica_blocks = {}
        helper.replicate_chunks = AsyncMock()
        helper.publication_workers = AsyncMock(return_value=workers)
        helper.ensure_remote_custody = AsyncMock(side_effect=[None, CustodyPending()])
        helper.store = Mock()
        packet = dict(digest="a" * 64, payload=dict(service_id="controller", sequence=2))
        requested = asyncio.Event()
        async def no_receipt(path, body):
            self.assertEqual(body["targets"], [peer])
            requested.set()
            await asyncio.Event().wait()
        helper.transport = Mock(request=no_receipt)
        with patch("biomerte.service_daemon.CATCHUP_PUSH_BUDGET_S", .05):
            with self.assertRaises(CustodyPending):
                await asyncio.wait_for(helper.publish_packet({"boot_epoch": "one"}, packet, workers), 2)
        self.assertTrue(requested.is_set())
        helper.store.published.assert_not_called()

    async def test_periodic_join_probe_and_exact_archive_custody_overlap(self):
        from biomerte.checkpoint_archive import CustodyPending
        from biomerte.checkpoint_chunks import BLOCK_BYTES, STATE_FORMAT, describe_shard

        b = dict(boot_epoch="boot", grant_token="grant")
        pi = dict(worker_id="pi", worker_incarnation="one")
        workers = {"pi": pi, "mac": dict(worker_id="mac", worker_incarnation="one")}
        state = dict(format=STATE_FORMAT, authority="controller", site="test", shards=[
            describe_shard("rows", "%02x" % i, bytes([i]) * BLOCK_BYTES) for i in range(5)])
        packet = dict(digest="a"*64, payload=dict(service_id="controller", sequence=9,
            scope_digest="b"*64, previous_digest="c"*64, state=state))
        ref = checkpoint_ref(packet)
        for peer_ok, archive_ok in ((False, True), (True, False), (False, False)):
            with self.subTest(peer=peer_ok, archive=archive_ok):
                h = CheckpointHelper.__new__(CheckpointHelper)
                h.config = dict(authority_kind="controller", worker_id="mac", replica_workers=["mac", "pi"])
                h.validate = AsyncMock()
                h.store = types.SimpleNamespace(published=Mock())
                h.catching_up = {("pi", "one")}
                h.push_bases = {("pi", "one"): dict(ref, sequence=2)}
                key = h.replica_key(b, pi)
                h.join_probes = {"pi": (key, 0, 2)}
                h.replica_blocks = {key: set()}
                h.witness_reference_epoch = h.catchup_reference_epoch = b["boot_epoch"]
                h.archive_recoverable = None
                h.archive_gc = None
                h.publication_workers = AsyncMock(return_value=workers)
                peer_started, archive_started, overlapped = asyncio.Event(), asyncio.Event(), asyncio.Event()

                async def send(*args):
                    peer_started.set()
                    # Force overlap independent of the test machine's speed.
                    await asyncio.wait_for(archive_started.wait(), .5)
                    overlapped.set()
                    if not peer_ok:
                        raise Fault("Peer transfer interrupted", 503)

                async def seal(*args):
                    archive_started.set()
                    await asyncio.wait_for(peer_started.wait(), .5)
                    if not archive_ok:
                        raise Fault("Archive unavailable", 503)

                async def witness(path, body):
                    if body["targets"]:
                        self.assertTrue(peer_ok)
                    else:
                        self.assertTrue(archive_ok)
                        self.assertEqual(h.archive_recoverable, (b, ref))
                    return dict(binding=b, checkpoint=ref, head=dict(ref, boot_epoch="boot"),
                                acknowledgements=[dict(t, durable=True, checkpoint=ref) for t in body["targets"]],
                                owner_only_witness_reference=True, archived_catchup_reference=True)

                h.archive = types.SimpleNamespace(seal=AsyncMock(side_effect=seal), collect_at=float("inf"))
                h.transport = types.SimpleNamespace(request=AsyncMock(side_effect=witness))
                h.replicate_chunks = AsyncMock(side_effect=send)
                if peer_ok or archive_ok:
                    self.assertEqual(ref, (await h.publish_packet(b, packet, workers))["checkpoint"])
                    h.store.published.assert_called_once()
                else:
                    with self.assertRaises(CustodyPending):
                        await h.publish_packet(b, packet, workers)
                    h.transport.request.assert_not_awaited()
                    h.store.published.assert_not_called()
                self.assertTrue(overlapped.is_set())
                h.archive.seal.assert_awaited_once_with(b, packet)

    async def test_active_replica_transfer_deadline_preserves_custody_and_witness(self):
        from biomerte.checkpoint_chunks import STATE_FORMAT

        binding = dict(boot_epoch="boot", grant_token="grant")
        pi = dict(worker_id="pi", worker_incarnation="one")
        workers = {"pi": pi, "mac": dict(worker_id="mac", worker_incarnation="one")}
        state = dict(format=STATE_FORMAT, authority="controller", site="test", shards=[])
        def packet(sequence):
            return dict(digest=("%064x" % sequence), payload=dict(service_id="controller",
                sequence=sequence, scope_digest="b"*64, previous_digest="c"*64, state=state))

        for mode in ("fast", "archive", "peer_only", "both_fail", "wrong_grant", "bad_ack", "all", "no_archive"):
            with self.subTest(mode=mode):
                h = CheckpointHelper.__new__(CheckpointHelper)
                h.config = dict(authority_kind="controller", worker_id="mac", replica_workers=["mac", "pi"])
                h.validate = AsyncMock()
                h.replica_blocks = {}
                h.witness_reference_epoch = None
                h.store = types.SimpleNamespace(published=Mock())
                h.archive_gc = None
                h.archive = types.SimpleNamespace(seal=AsyncMock(), collect_at=float("inf"))
                if mode == "no_archive":
                    h.archive = None
                if mode in ("peer_only", "both_fail"):
                    h.archive.seal.side_effect = Fault("Archive unavailable", 503)
                h.publication_membership = (binding, float("inf"), workers)
                h.publication_workers = AsyncMock(return_value=workers)
                async def transfer(*args):
                    if mode in ("all", "no_archive"):
                        await asyncio.sleep(.03)  # These transfers have no archive fallback deadline.
                    elif mode != "fast" and h.replicate_chunks.await_count == 1:
                        await asyncio.Event().wait()
                    elif mode == "both_fail":
                        raise Fault("Replica offline", 503)
                h.replicate_chunks = AsyncMock(side_effect=transfer)
                async def witness(path, body):
                    recipients = body["targets"]
                    ref = checkpoint_ref(body["checkpoint"]["package"])
                    if not recipients:
                        self.assertEqual((binding, ref), h.archive_recoverable)
                    if mode == "fast":
                        await asyncio.sleep(.03)  # A slow CAS reply must not start a second publication.
                    if mode == "wrong_grant":
                        raise Fault("Binding superseded", 409)
                    return dict(binding=binding, checkpoint=ref, head=dict(ref, boot_epoch="boot"),
                        owner_only_witness_reference=True,
                        acknowledgements=[dict(target, durable=mode != "bad_ack", checkpoint=ref)
                                          for target in recipients])
                h.transport = types.SimpleNamespace(request=AsyncMock(side_effect=witness))
                first = packet(1)
                if mode == "bad_ack":
                    # A live peer returned its blocks, but the witness withheld durable custody.
                    h.replicate_chunks = AsyncMock()
                async def publish():
                    return await asyncio.wait_for(h.publish_packet(binding, first, workers,
                        require_all=mode == "all"), .8)
                with patch("biomerte.service_daemon.ACTIVE_PEER_TRANSFER_BUDGET_S", .01):
                    if mode in ("wrong_grant", "bad_ack", "both_fail"):
                        with self.assertRaises(Fault):
                            await publish()
                        h.store.published.assert_not_called()
                        self.assertFalse(getattr(h, "confirmed_controller_checkpoint", None))
                    else:
                        self.assertEqual(checkpoint_ref(first), (await publish())["checkpoint"])
                        h.store.published.assert_called_once()
                    self.assertEqual(0 if mode == "both_fail" else 1, h.transport.request.await_count)
                    if mode in ("fast", "all", "bad_ack"):
                        h.archive.seal.assert_not_awaited()
                    elif h.archive:
                        h.archive.seal.assert_awaited_once_with(binding, first)
                    if mode == "peer_only":
                        # A real ACK restores normal routing while the archive stays down.
                        self.assertEqual(pi, h.publication_membership[2]["pi"])
                        second = packet(2)
                        reply = await h.publish_packet(binding, second, h.publication_membership[2])
                        self.assertEqual(checkpoint_ref(second), reply["checkpoint"])
                        self.assertEqual([pi], h.transport.request.await_args.args[1]["targets"])
                        self.assertEqual(1, h.archive.seal.await_count)

    async def test_compact_publication_negotiates_then_reverts_to_full_for_returning_peer(self):
        helper = CheckpointHelper.__new__(CheckpointHelper)
        helper.config = {"authority_kind": "controller", "worker_id": "mac",
                         "replica_workers": ["mac", "pi"]}
        helper.witness_reference_epoch = None
        helper.replica_blocks = {}
        helper.validate = AsyncMock()
        helper.store = types.SimpleNamespace(published=Mock())
        helper.replicate_chunks = AsyncMock()
        binding = {"boot_epoch":"boot", "grant_token":"grant"}
        mac = dict(worker_id="mac", worker_incarnation="one")
        pi = dict(worker_id="pi", worker_incarnation="two")
        owner = {"mac": mac}
        both = dict(owner, pi=pi)
        helper.publication_workers = AsyncMock(return_value=owner)
        packet = {"payload": {"service_id": "controller", "scope_digest":"c"*64,
                  "sequence":5, "previous_digest":"d"*64, "state":{"opaque":"x"*933000}},
                  "digest":"a"*64}
        ref = checkpoint_ref(packet)
        response = {"binding":binding, "checkpoint":ref, "head":dict(ref, boot_epoch="boot"),
                    "acknowledgements":[], "owner_only_witness_reference":True}
        request = AsyncMock(return_value=response)
        helper.transport = types.SimpleNamespace(request=request)

        await helper.publish_packet(binding, packet, reaffirm=ref)  # Reaffirm the verified baseline.
        self.assertIs(packet, request.await_args.args[1]["checkpoint"]["package"])
        await helper.publish_packet(binding, packet)
        compact = request.await_args.args[1]
        self.assertEqual(ref, compact["checkpoint"])
        self.assertEqual({"scope_digest":"c"*64, "previous_digest":"d"*64}, compact["witness_reference"])
        self.assertLess(len(json.dumps(compact)), 1024)
        helper.replicate_chunks.assert_not_awaited()

        helper.publication_workers.side_effect = [owner, both]
        response_with_peer = dict(response, acknowledgements=[dict(pi, checkpoint=ref, durable=True)])
        request.side_effect = [Fault("Full publication required", 409), response_with_peer]
        await helper.publish_packet(binding, packet)
        full = request.await_args.args[1]
        self.assertIs(packet, full["checkpoint"]["package"])
        self.assertEqual([pi], full["targets"])
        self.assertNotIn("witness_reference", full)
        helper.replicate_chunks.assert_awaited_once_with(binding, packet, [pi])

        # A new boot and an old gateway's reply disable compact publication.
        binding = dict(binding, boot_epoch="other")
        request.side_effect = None
        request.return_value = {**response, "head":dict(ref, boot_epoch="other"), "binding":binding}
        del request.return_value["owner_only_witness_reference"]
        for _ in range(2):
            await helper.publish_packet(binding, packet, owner, reaffirm=ref)
            self.assertIs(packet, request.await_args.args[1]["checkpoint"]["package"])

    async def test_archived_catchup_metadata_requires_current_negotiation_and_exact_custody(self):
        helper = CheckpointHelper.__new__(CheckpointHelper)
        helper.config = {"authority_kind": "controller", "worker_id": "mac", "replica_workers": ["mac", "pi"]}
        b = {"boot_epoch": "epoch", "grant_token": "current"}
        packet = {"digest": "a"*64, "payload": {"service_id": "s", "sequence": 10, "scope_digest": "b"*64,
                  "previous_digest": "c"*64, "state": {"fixture": "x"*990000}}}
        ref = checkpoint_ref(packet)
        peer = dict(worker_id="pi", worker_incarnation="two")
        owner = dict(worker_id="mac", worker_incarnation="one")
        both = {"mac": owner, "pi": peer}
        helper.catching_up = {("pi", "two")}
        helper.push_bases = {}
        helper.join_probes = {}
        helper.witness_reference_epoch = b["boot_epoch"]
        helper.catchup_reference_epoch = None
        helper.replica_blocks = {}
        helper.archive_recoverable = (b, ref)
        helper.archive = types.SimpleNamespace(collect_at=float("inf"))
        helper.archive_gc = None
        helper.store = types.SimpleNamespace(published=Mock())
        helper.validate = AsyncMock()
        helper.ensure_remote_custody = AsyncMock()
        helper.replicate_chunks = AsyncMock()
        helper.publication_workers = AsyncMock(return_value=both)
        ack = dict(binding=b, checkpoint=ref, head=dict(ref, boot_epoch=b["boot_epoch"]), acknowledgements=[],
                   owner_only_witness_reference=True, archived_catchup_reference=True)
        call = AsyncMock(return_value=ack)
        helper.transport = types.SimpleNamespace(request=call)
        await helper.publish_packet(b, packet, both)
        self.assertIs(packet, call.await_args.args[1]["checkpoint"]["package"])
        await helper.publish_packet(b, packet, both)
        short = call.await_args.args[1]
        self.assertEqual(short["catchup_reference"], dict(archived=ref, workers=[peer]))
        self.assertEqual(short["checkpoint"], ref)
        self.assertLess(len(json.dumps(short)), 1100)
        self.assertEqual(short["targets"], [])

        body = dict(short, checkpoint=dict(ref, package=packet))
        body.pop("witness_reference")
        body.pop("catchup_reference")
        for custody in (None, (dict(b, grant_token="obsolete"), ref), (b, dict(ref, sequence=8))):
            helper.archive_recoverable = custody
            self.assertIs(helper.witness_publication(body, packet, b, require_all=False), body)
        helper.archive_recoverable = (b, ref)
        self.assertIs(helper.witness_publication(body, packet, b, require_all=True), body)
        self.assertIs(helper.witness_publication(body, packet, dict(b, boot_epoch="next"), require_all=False), body)

        # A 409 can follow a durable commit. Reobserve membership and send the
        # identical signed root to a now-ready peer before accepting any ACK.
        def ready(*args, **kwargs):
            helper.catching_up.clear()
            return both
        helper.publication_workers.side_effect = ready
        call.side_effect = [Fault("membership changed", 409),
                            dict(ack, acknowledgements=[dict(peer, checkpoint=ref, durable=True)])]
        await helper.publish_packet(b, packet, both)
        signed = call.await_args.args[1]
        self.assertEqual(signed["targets"], [peer])
        self.assertIs(signed["checkpoint"]["package"], packet)

        # An actual foreground push failure can use the negotiated short request
        # only after the fallback has independently sealed this same root.
        helper.catching_up.add(("pi", "two"))
        helper.push_bases = {("pi", "two"): dict(ref, sequence=9)}
        helper.ensure_remote_custody.reset_mock()
        helper.publication_workers.side_effect = None
        helper.replicate_chunks.side_effect = Fault("timed out", 503)
        call.side_effect = None
        await helper.publish_packet(b, packet, both)
        self.assertEqual(call.await_args.args[1]["catchup_reference"], dict(archived=ref, workers=[peer]))
        helper.ensure_remote_custody.assert_awaited_with(b, packet, [], None)

        # The timed-out peer's original block inventory is gone. Further owner
        # checkpoints may change without the standby advancing its verified base.
        self.assertFalse(helper.replica_blocks)
        for sequence in (11, 12):
            changed = dict(packet, payload=dict(packet["payload"], sequence=sequence))
            self.assertEqual([], await helper.custody_targets(b, changed, [peer], helper.push_bases, None))
            helper.ensure_remote_custody.assert_awaited_with(b, changed, [], None)
        from biomerte.checkpoint_archive import CustodyPending
        helper.ensure_remote_custody.side_effect = CustodyPending()
        self.assertEqual([peer], await helper.custody_targets(b, changed, [peer], helper.push_bases, None))
        helper.ensure_remote_custody.side_effect = None
        helper.push_bases[("pi", "two")] = ref
        self.assertEqual([peer], await helper.custody_targets(b, changed, [peer], helper.push_bases, None))

    async def test_unchanged_root_reuses_ack_but_failed_dirty_publication_retries(self):
        daemon = AuthorityDaemon.__new__(AuthorityDaemon)
        daemon.config = {"authority_kind": "controller"}
        daemon.confirmed_controller_publication = None
        daemon.controller_publication_refresh_at = 0
        dirty = True
        daemon.authority = types.SimpleNamespace(checkpoint_is_dirty=lambda: dirty)

        async def witness(instance):
            nonlocal dirty
            dirty = False
            if response == "lost":
                raise Fault("Lost publication acknowledgement", 503)
            return {"checkpoint": response}

        response = "initial"
        with patch("biomerte.controller_checkpoint.publish_controller", side_effect=witness) as publish:
            self.assertEqual({"checkpoint": "initial"}, await daemon.publish())
            self.assertEqual({"checkpoint": "initial"}, await daemon.publish())
            publish.assert_awaited_once_with(daemon)
            dirty = True
            response = "lost"
            with self.assertRaises(Fault):
                await daemon.publish()
            self.assertFalse(dirty)
            response = "reconciled"
            self.assertEqual({"checkpoint": "reconciled"}, await daemon.publish())
            self.assertEqual(3, publish.await_count)
            daemon.controller_publication_refresh_at = 0
            await daemon.publish()
            self.assertEqual(4, publish.await_count)

    async def test_scoped_publication_reuses_only_exact_state_and_grant(self):
        daemon = AuthorityDaemon.__new__(AuthorityDaemon)
        daemon.config = {"authority_kind": "scoped"}
        daemon.binding = {"grant_token": "first"}
        daemon.confirmed_scoped_publication = None
        daemon.authority = Mock(stream_publishers={})
        state = {"records": [["guards", "relay", {"generation": 7}]]}
        daemon.authority.publication_snapshot.side_effect = lambda: (json.loads(json.dumps(state)), {})
        daemon.helper = AsyncMock(return_value={"checkpoint": "witnessed"})
        self.assertEqual(await daemon.publish(), await daemon.publish())
        self.assertEqual(1, daemon.helper.await_count)
        state["records"][0][2]["generation"] = 8
        daemon.helper.side_effect = asyncio.TimeoutError
        with self.assertRaises(asyncio.TimeoutError):
            await daemon.publish()
        state["records"][0][2]["generation"] = 7
        daemon.helper.side_effect = None
        await daemon.publish()
        self.assertEqual(3, daemon.helper.await_count)
        daemon.binding["grant_token"] = "second"
        await daemon.publish()
        self.assertEqual(4, daemon.helper.await_count)
        daemon.confirmed_scoped_publication["refresh_at"] = 0
        await daemon.publish()
        self.assertEqual(5, daemon.helper.await_count)


class DaemonIntegration(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        path = pathlib.Path(os.environ.get("GATEWAY_SOURCE") or
            pathlib.Path(__file__).resolve().parents[2] / "BiomeRTE-Heorku-Gateway-Stream")
        required = ("service_coordinator.py", "checkpoint_transport.py", "service_transport.py")
        if any(not (path / "biomerte" / name).is_file() for name in required):
            if os.environ.get("GATEWAY_SOURCE"):
                raise FileNotFoundError(f"GATEWAY_SOURCE lacks the required gateway modules: {path}")
            raise unittest.SkipTest(
                "Optional companion integration: set GATEWAY_SOURCE to the tested "
                "BiomeRTE-Heorku-Gateway-Stream checkout, or place it beside BiomeRTE")
        package = types.ModuleType("_service_gateway_integration")
        package.__path__ = [str(pathlib.Path(path) / "biomerte")]
        sys.modules[package.__name__] = package
        cls.coordinator_module = importlib.import_module(package.__name__ + ".service_coordinator")
        cls.workers_module = importlib.import_module(package.__name__ + ".checkpoint_transport")
        cls.authorities_module = importlib.import_module(package.__name__ + ".service_transport")
        cls.keys = tempfile.TemporaryDirectory()
        cls.key_root = pathlib.Path(cls.keys.name)
        cls.private = cls.key_root / "private"
        cls.private.mkdir()
        cls.identity = initialize(str(cls.private), "integration-site")
        private_config = json.loads((cls.private / "node.json").read_text())
        private_config.update(stream_router_secret="fixture-stream-secret-" + "t" * 48,
                              stream_gateway_url="wss://fixture.invalid/stream")
        (cls.private / "node.json").write_text(json.dumps(private_config))
        cls.provider_key = str(cls.key_root / "provider.key")
        cls.provider_public = generate(cls.provider_key)
        cls.provider_actor = fingerprint(cls.provider_public)
        cls.consumer_key = str(cls.key_root / "consumer.key")
        cls.consumer_public = generate(cls.consumer_key)
        cls.consumer_actor = fingerprint(cls.consumer_public)
        cls.cert = cls.key_root / "server.crt"
        cls.tls_key = cls.key_root / "server.key"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                        "-subj", "/CN=localhost", "-days", "1",
                        "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
                        "-keyout", str(cls.tls_key), "-out", str(cls.cert)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cls.server_tls.load_cert_chain(str(cls.cert), str(cls.tls_key))

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "keys"):
            cls.keys.cleanup()

    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = pathlib.Path(self.directory.name)
        self.tasks, self.runners, self.gateway_objects = [], [], []
        self.helpers, self.configs, self.helper_tasks = {}, {}, {}
        self.daemons, self.authority_tasks, self.closed_apps = {}, {}, set()
        self.addAsyncCleanup(self.cleanup)
        # This fixture trusts only its generated local TLS listener. Production
        # Transport still requires HTTPS and uses its normal verified session.
        self.client = ClientSession(connector=TCPConnector(ssl=False))
        self.clock = Clock()
        self.spec = dict(id=SERVICE, images={"linux/arm64": "sha256:" + "a" * 64},
            effect_policy="externally_fenced", state_policy="externally_managed",
            activation={"protocol": ADAPTER_PROTOCOL, "binding": "relay-authority"},
            authority={"id": self.identity["node"], "resources": [RESOURCE],
                       "providers": [self.provider_actor]},
            lease_ttl_s=5, worker_ttl_s=10, startup_grace_s=20,
            preferred_workers=["pi", "mac"])
        self.spec["revision"] = self.coordinator_module.manifest_revision(self.spec)
        await self.start_gateway()
        self.clock.advance(5)
        self.grant = self.heartbeat("pi")["assignments"][0]
        self.heartbeat("mac")
        self.binding = self.coordinator_module.grant_binding(self.grant)
        self.common = dict(service_id=SERVICE, authority_id=self.identity["node"],
            site="integration-site", resources=[RESOURCE], providers=[self.provider_actor],
            contracts=[CONTRACT], fence_contracts={RESOURCE: CONTRACT},
            replica_workers=["pi", "mac"], private_dir=str(self.private),
            coordinator_origin=self.origin, request_timeout_s=3)
        for name, value in (("coordinator", self.coordinator.key),
                            ("helper", "h" * 48), ("checkpoint", "k" * 48)):
            path = self.root / (name + ".key")
            path.write_text(value)
            self.common[name + "_key_file"] = str(path)
        seed_home = self.root / "seed"
        seed_home.mkdir()
        for name in ("node.json", "node.key"):
            shutil.copy2(self.private / name, seed_home / name)
        seed = Application(str(seed_home))
        def populate(tx):
            context = Context(seed, scope="site")
            providers.define(tx, context, "relay.integration", {}, {}, version=1)
            providers.offer(tx, context, self.provider_actor, CONTRACT, RESOURCE,
                            configuration={"stream": {"enabled": True, "lanes": ["control"],
                                "direction": "bidirectional"}},
                            capacity=1, lease_class="persistent")
            tx.put("peers", self.provider_actor, dict(id=self.provider_actor,
                key=self.provider_public, enabled=True,
                scopes=["cap.offer", "provider.poll", "cap.fenced", "provider.result",
                        "cap.status", "stream.attach", "offer:" + CONTRACT, "resource:" + RESOURCE]))
            tx.put("peers", self.consumer_actor, dict(id=self.consumer_actor,
                key=self.consumer_public, enabled=True, scopes=[
                    "cap.acquire", "cap.lease", "cap.release", "cap.status",
                    "stream.open", "stream.attach", "stream.inspect", "stream.list", "stream.close",
                    "use:" + CONTRACT, "contract:" + CONTRACT, "resource:" + RESOURCE]))
            tx.put("_fence_generations", RESOURCE, 183)
            tx.put("guards", RESOURCE, dict(holder="", generation=184, resource=RESOURCE))
        seed.stores["site"].execute(populate)
        state = ScopedAuthority(seed, self.common, self.binding).snapshot()
        for store in seed.stores.values():
            store.close()
        genesis_store = CheckpointStore(str(self.root / "genesis.sqlite"), SERVICE,
            scope_digest(self.common), ("k" * 48).encode())
        packet = genesis_store.bootstrap(state, {"source_receipt": "isolated-signed-fixture"})
        genesis_store.close()
        self.genesis = packet
        bootstrap = self.root / "bootstrap.json"
        bootstrap.write_text(json.dumps(packet))
        for worker in ("pi", "mac"):
            config = dict(self.common, worker_id=worker,
                checkpoint_db=str(self.root / worker / "checkpoint.sqlite"),
                authority_home=str(self.root / worker / "authority"),
                bootstrap_packet=str(bootstrap), child_url_template="http://127.0.0.1:1")
            helper = CheckpointHelper(config, self.client)
            app = web.Application()
            app.router.add_get("/health", helper.health)
            app.router.add_post("/adapter", helper.handle)
            app.router.add_post("/fence", helper.handle)
            base, unused = await self.server(app)
            config["adapter_url"] = base + "/adapter"
            self.helpers[worker], self.configs[worker] = helper, config
            self.start_helper(worker)
        await self.eventually(lambda: len(self.workers.links) == 2,
                              "both independent helpers must register")

    async def server(self, app, tls=False):
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        self.runners.append(runner)
        site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=self.server_tls if tls else None)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        return ("https" if tls else "http") + "://127.0.0.1:" + str(port), runner

    async def start_gateway(self):
        self.coordinator = self.coordinator_module.Coordinator(
            SECRET, max_lease_ttl_s=5, clock=self.clock)
        self.workers = self.workers_module.CheckpointWorkers(self.coordinator, timeout=1)
        self.services = self.authorities_module.ServiceAuthorities(self.coordinator, SECRET, timeout=2)
        self.gateway_objects.extend((self.services, self.workers))
        app = web.Application()
        self.coordinator.mount(app)
        self.workers.mount(app)
        self.services.mount(app)
        self.origin, self.gateway_runner = await self.server(app, tls=True)

    def heartbeat(self, worker, grant=None, proof=None, fence=None, incarnation=None, healthy=None):
        row = dict(manifest=self.spec, manifest_revision=self.spec["revision"],
            platform="linux/arm64", image_ref=self.spec["images"]["linux/arm64"],
            prepared=True, dependencies_ready=True, healthy=healthy)
        if grant:
            row.update(boot_epoch=grant["boot_epoch"], grant_token=grant["grant_token"])
        if proof:
            row.update(state_ready=True, state_proof=proof)
        if fence:
            row["fence_ack"] = fence
        return self.coordinator.heartbeat(dict(worker_id=worker,
            worker_incarnation=incarnation or worker + "-1", services=[row]))

    def start_helper(self, worker):
        task = asyncio.create_task(self.helpers[worker].worker_loop())
        self.tasks.append(task)
        self.helper_tasks[worker] = task

    async def stop_helper(self, worker):
        task = self.helper_tasks.pop(worker, None)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self.eventually(lambda: (worker, SERVICE) not in self.workers.links,
                              "helper socket must retire")

    async def stop_authority(self, worker):
        task = self.authority_tasks.pop(worker, None)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        daemon = self.daemons.get(worker)
        if daemon and id(daemon) not in self.closed_apps:
            for store in daemon.app.stores.values():
                store.close()
            self.closed_apps.add(id(daemon))

    async def test_controller_blocks_repair_and_root_publication_use_real_tls_helpers(self):
        from biomerte.checkpoint_chunks import STATE_FORMAT, BLOCK_BYTES, canonical
        import hashlib
        primary, standby = self.helpers["pi"], self.helpers["mac"]
        key = "checkpoint-artifact"
        raw = canonical([["artifacts", key, "payload" * (BLOCK_BYTES // 3)]])
        desc = primary.store.chunks.write_shard(
            "artifacts", hashlib.sha256(key.encode()).hexdigest()[:2], raw)
        state = dict(format=STATE_FORMAT, authority=self.identity["node"],
                     site="integration-site", shards=[desc])
        packet = primary.store.advance(state, self.binding)
        result = await primary.publish_packet(self.binding, packet)
        self.assertEqual("complete", primary.replication)
        self.assertEqual(checkpoint_ref(packet), result["checkpoint"])
        self.assertEqual(packet, standby.store.get(checkpoint_ref(packet)))
        standby.store.require_chunks(state)
        await self.eventually(lambda: not self.workers.pending, "replica cleanup settles")
        # A same-root retry uses the exact retained block set, but a corrupted
        # recipient must refuse its root ACK; the sender clears its optimization.
        primary.config["authority_kind"] = "controller"
        missing = desc["blocks"][0]["digest"]
        path = pathlib.Path(standby.store.chunks.directory) / missing
        path.write_bytes(b"z" * path.stat().st_size)
        await primary.publish_packet(self.binding, packet)
        standby.store.require_chunks(state)
        self.assertEqual(primary.store.chunks.get(missing), standby.store.chunks.get(missing))
        self.assertNotIn("package", self.workers.head(SERVICE))

    async def test_fifty_new_blocks_use_one_diff_and_one_upload_per_peer(self):
        from collections import Counter
        from biomerte import checkpoint_peer
        from biomerte.checkpoint_chunks import STATE_FORMAT, canonical
        primary, standby = self.helpers["pi"], self.helpers["mac"]
        requests = Counter()
        connections = set()
        async def lan(request):
            requests[request.match_info["op"]] += 1
            connections.add(request.transport)
            return await standby.lan_blocks(request)
        app = web.Application()
        app.router.add_post("/peer/blocks/{op}", lan)
        url, unused = await self.server(app, tls=True)
        standby.config.update(checkpoint_lan_url=url, helper_tls_cert_file=str(self.cert),
                              helper_tls_key_file=str(self.tls_key))
        target = standby.connection
        pin = checkpoint_peer.advertisement(standby.config)["checkpoint_lan"]
        primary.lan_peers[(target["worker_id"], target["worker_incarnation"])] = pin
        shards = [primary.store.chunks.write_shard("sample", f"{i:02x}", canonical([i]))
                  for i in range(50)]
        packet = primary.store.advance(dict(format=STATE_FORMAT, authority=self.identity["node"],
                                site="integration-site", shards=shards), self.binding)
        await primary.publish_packet(self.binding, packet, {"pi": primary.connection, "mac": target})
        self.assertEqual({"chunk-missing": 1, "chunk-put-many": 1}, requests)
        self.assertEqual(checkpoint_ref(packet), standby.store.head())
        # Re-advertising the same root consumes no block RPCs.
        await primary.publish_packet(self.binding, packet, {"pi": primary.connection, "mac": target})
        self.assertEqual({"chunk-missing": 1, "chunk-put-many": 1}, requests)
        # The peer has acknowledged that exact root, so a small subsequent
        # delta needs just one verified upload, including a block already staged.
        extra = primary.store.chunks.write_shard("sample", "ff", canonical([999]))
        standby.store.chunks.put(canonical([999]))
        state = dict(packet["payload"]["state"], shards=[*shards, extra])
        advanced = primary.store.advance(state, self.binding)
        await primary.publish_packet(self.binding, advanced, {"pi": primary.connection, "mac": target})
        self.assertEqual({"chunk-missing": 1, "chunk-put-many": 2}, requests)
        self.assertEqual(checkpoint_ref(advanced), standby.store.head())
        self.assertEqual(len(connections), 1)

    async def test_source_specific_peer_route_keeps_pin_and_relay_fallback(self):
        from biomerte import checkpoint_peer
        source, peer = self.helpers["mac"], self.helpers["pi"]
        calls = []
        async def serve(request):
            calls.append(request.match_info["op"])
            return await peer.lan_blocks(request)
        app = web.Application()
        app.router.add_post("/peer/blocks/{op}", serve)
        via, route_server = await self.server(app, tls=True)
        declared, native_server = await self.server(web.Application(), tls=True)
        await native_server.cleanup()  # Native LAN unreachable from this test source.
        target = peer.connection
        peer.config.update(checkpoint_lan_url=declared, helper_tls_cert_file=str(self.cert),
                           helper_tls_key_file=str(self.tls_key))
        ad = checkpoint_peer.advertisement(peer.config)["checkpoint_lan"]
        source.lan_peers[(target["worker_id"], target["worker_incarnation"])] = ad
        source.config["checkpoint_lan_routes"] = {"pi": dict(advertised_url=declared,
            cert_sha256=ad["cert_sha256"], via=via)}
        block = peer.store.chunks.put(b"peer-route-test")["digest"]
        async def probe():
            result = await checkpoint_peer.call(source, target, "chunk-missing", self.binding, digests=[block])
            self.assertEqual((200, [], self.binding), (result["status"], result["result"]["missing"], result["binding"]))
        await probe()
        self.assertEqual(calls, ["chunk-missing"])
        self.assertEqual(checkpoint_peer.advertisement(peer.config)["checkpoint_lan"], ad)
        self.assertEqual(checkpoint_peer.connection_origin({}, target, ad), declared)
        broken = dict(source.config["checkpoint_lan_routes"]["pi"], via=37)
        self.assertEqual(checkpoint_peer.connection_origin({"checkpoint_lan_routes": {"pi": broken}}, target, ad), declared)
        self.assertEqual(checkpoint_peer.connection_origin(source.config, {"worker_id": "other"}, ad), declared)
        changed = dict(ad, cert_sha256="1"*64)
        self.assertEqual(checkpoint_peer.connection_origin(source.config, target, changed), declared)
        other_url = "https://127.0.0.1:18999"
        self.assertEqual(checkpoint_peer.connection_origin(source.config, target, dict(ad, url=other_url)), other_url)
        await route_server.cleanup()
        await probe()
        self.assertEqual(calls, ["chunk-missing"])

    async def test_reconnecting_standby_pulls_500_blocks_while_owner_serves_reads(self):
        from biomerte import checkpoint_peer
        from biomerte.checkpoint_chunks import STATE_FORMAT, canonical
        from collections import Counter
        import hashlib

        primary, standby = self.helpers["pi"], self.helpers["mac"]
        await self.stop_helper("mac")
        await self.stop_helper("pi")
        entered, resume = asyncio.Event(), asyncio.Event()
        requests = Counter()
        async def lan(request):
            requests[request.match_info["op"]] += 1
            entered.set()
            await resume.wait()
            return await primary.lan_blocks(request)
        app = web.Application()
        app.router.add_post("/peer/blocks/{op}", lan)
        url, unused = await self.server(app, tls=True)
        primary.config.update(authority_kind="controller", checkpoint_lan_url=url,
                              helper_tls_cert_file=str(self.cert), helper_tls_key_file=str(self.tls_key))
        standby.config["authority_kind"] = "controller"
        anchor = {}
        async def commit(packet):
            anchor.update(checkpoint_ref(packet), boot_epoch=self.binding["boot_epoch"], binding=None)
        self.workers.durable_witness = types.SimpleNamespace(commit=commit, head=lambda sid: anchor or None)
        self.start_helper("pi")
        await self.eventually(lambda: primary.connection, "source registration")

        def create_root():
            shards = []
            for i in range(500):
                key = f"record-{i}"
                kind = f"observations-{i}"
                prefix = hashlib.sha256(key.encode()).hexdigest()[:2]
                shards.append(primary.store.chunks.write_shard(kind, prefix, canonical([[kind, key, i]])))
            return primary.store.advance(dict(format=STATE_FORMAT, authority=self.identity["node"],
                site="integration-site", shards=shards), self.binding)
        packet = await asyncio.to_thread(create_root)
        ref = checkpoint_ref(packet)
        from tests.test_checkpoint_archive import ArchiveObjects
        primary.archive = ArchiveObjects().connect(primary)
        await primary.publish_packet(self.binding, packet, {"pi": primary.connection})
        self.start_helper("mac")
        await asyncio.wait_for(entered.wait(), 4)
        try:
            self.assertEqual("catching_up", standby.replication)
            candidates = await asyncio.wait_for(primary.publication_workers(self.binding), 1)
            self.assertEqual({"pi"}, set(candidates))
            result = await asyncio.wait_for(self.workers.rpc(primary.connection,
                "checkpoint.chunk.missing", SERVICE, binding=self.binding, digests=[packet["digest"]]), 1)
            self.assertEqual(200, result["status"])
        finally:
            resume.set()
        await self.eventually(lambda: self.workers.links["mac", SERVICE]["retained_head"] == ref,
                              "standby confirms the witnessed root with all blocks")
        self.assertEqual({"get": 1, "chunk-get-many": 2}, requests)
        await asyncio.to_thread(standby.store.require_chunks, packet["payload"]["state"])
        self.assertEqual(ref, standby.store.head())
        self.assertEqual("complete", standby.replication)

        # A pinned TLS failure falls back to a single authenticated relay batch.
        target = primary.connection
        standby.lan_peers[(target["worker_id"], target["worker_incarnation"])] = {
            "url": url, "cert_sha256": "a" * 64}
        with patch.object(standby.transport, "request", wraps=standby.transport.request) as relay:
            descriptor = packet["payload"]["state"]["shards"][0]["blocks"][0]
            reply = await checkpoint_peer.call(standby, target, "chunk-get-many", self.binding,
                                                blocks=[descriptor])
            self.assertEqual(descriptor["digest"], reply["result"]["blocks"][0]["digest"])
            self.assertEqual("/api/service-checkpoints/chunk-get-many", relay.await_args.args[0])

    async def test_advancing_witness_accepts_only_exact_peer_ack_after_historical_offer(self):
        import hashlib
        import sqlite3
        from urllib.parse import quote
        from biomerte.checkpoint_chunks import STATE_FORMAT, canonical
        from tests.test_checkpoint_archive import local_archive_worker, stop_archive_worker
        from biomerte.checkpoint_archive import CustodyPending
        primary, standby = self.helpers["pi"], self.helpers["mac"]
        await self.stop_helper("mac")
        await self.stop_helper("pi")
        first_read, resume, later_read, finish = (asyncio.Event() for _ in range(4))
        count = 0
        async def peer(request):
            nonlocal count
            if request.match_info["op"] == "get":
                count += 1
                if count == 1:
                    first_read.set()
                    await resume.wait()
                else:
                    later_read.set()
                    await finish.wait()
            return await primary.lan_blocks(request)
        app = web.Application()
        app.router.add_post("/peer/blocks/{op}", peer)
        url, _ = await self.server(app, tls=True)
        primary.config.update(authority_kind="controller", checkpoint_lan_url=url,
                              helper_tls_cert_file=str(self.cert), helper_tls_key_file=str(self.tls_key))
        standby_errors = []
        async def standby_peer(request):
            response = await standby.lan_blocks(request)
            if response.status >= 400:
                standby_errors.append(response.status)
            return response
        standby_app = web.Application()
        standby_app.router.add_post("/peer/blocks/{op}", standby_peer)
        standby_url, _ = await self.server(standby_app, tls=True)
        standby.config.update(authority_kind="controller", checkpoint_lan_url=standby_url,
                              helper_tls_cert_file=str(self.cert), helper_tls_key_file=str(self.tls_key))
        server, archive_root, witness = await local_archive_worker(self, SERVICE, SECRET)
        self.addAsyncCleanup(stop_archive_worker, server)
        await witness.commit(primary.store.packet())
        self.workers.durable_witness = witness
        def archived(ref):
            with contextlib.closing(sqlite3.connect(archive_root / "archive.db")) as db:
                row = db.execute("SELECT pack FROM checkpoint_archive_roots WHERE seq=? AND digest=?",
                                 (ref["sequence"], ref["digest"])).fetchone()
            if row is None:
                return False
            saved = json.loads((archive_root / "bucket" / quote(row[0], safe="")).read_bytes())
            packet = json.loads(primary.archive.decrypt("root", ref["digest"], saved["root"]))
            return checkpoint_ref(packet) == ref and bool(primary.store.verify(packet))
        self.start_helper("pi")
        await self.eventually(lambda: primary.connection, "owner registered")
        def next_packet(n):
            key, kind = "one", "observations"
            shard = primary.store.chunks.write_shard(kind, hashlib.sha256(key.encode()).hexdigest()[:2],
                                                    canonical([[kind,key,{"version":n}]]))
            return primary.store.advance(dict(format=STATE_FORMAT, authority=self.identity["node"],
                                             site="integration-site", shards=[shard]), self.binding)
        first = await asyncio.to_thread(next_packet, 0)
        initial = checkpoint_ref(first)
        await primary.publish_packet(self.binding, first, {"pi":primary.connection})
        self.start_helper("mac")
        try:
            await asyncio.wait_for(first_read.wait(), 4)
            for n in range(1, 14):
                targets = await primary.publication_workers(self.binding)
                self.assertNotIn("mac", targets)
                packet = await asyncio.to_thread(next_packet, n)
                await primary.publish_packet(self.binding, packet, targets)
            advanced = checkpoint_ref(packet)
            self.assertEqual(13, advanced["sequence"] - initial["sequence"])
            self.assertTrue(archived(advanced))
            self.assertNotIn(initial, primary.store.retained())
            self.assertEqual(initial, checkpoint_ref(primary.store.transfer_packet(initial, self.binding)))
            resume.set()
            await asyncio.wait_for(later_read.wait(), 4)
            link = self.workers.links[("mac", SERVICE)]
            await self.eventually(lambda: link.get("push_base")==initial, "older offered ACK enabled next push")
            self.assertNotEqual(advanced, link.get("retained_head"))
            self.assertTrue(standby.connection)
            targets = await primary.publication_workers(self.binding, refresh=True)
            self.assertIn("mac", targets)
            pending = await asyncio.to_thread(next_packet, 14)
            ref = checkpoint_ref(pending)
            archive = primary.archive
            normal_request = primary.transport.request
            # Stall the receipt after the blocks arrived. Artificially shortening
            # the whole TLS transfer budget could instead time out a block upload,
            # which correctly defers the next join probe for this incarnation.
            stalled_receipts = []
            async def stall_join(path, body=None, **kw):
                if path.endswith("/replicate") and body.get("targets"):
                    stalled_receipts.append(body["checkpoint"]["digest"])
                    raise asyncio.TimeoutError("simulated missing root receipt")
                return await normal_request(path, body, **kw)
            with patch.object(primary.transport, "request", side_effect=stall_join):
                primary.archive = None
                with self.assertRaises(CustodyPending):
                    await primary.publish_packet(self.binding, pending, targets)
                self.assertTrue(same_ref(self.workers.head(SERVICE), advanced))
                self.assertFalse(archived(ref))
                primary.archive = archive
                await primary.publish_packet(self.binding, pending, targets)
                self.assertTrue(archived(ref))
                self.assertTrue(same_ref(self.workers.head(SERVICE), ref))
                self.assertNotEqual(ref, link.get("retained_head"))
            self.assertEqual(stalled_receipts, [ref["digest"], ref["digest"]])
            newest = await asyncio.to_thread(next_packet, 15)
            result = await primary.publish_packet(self.binding, newest, targets)
            ref = checkpoint_ref(newest)
            self.assertEqual(ref, result["checkpoint"])
            self.assertEqual(ref, link["retained_head"])
            self.assertTrue(same_ref(self.workers.head(SERVICE), ref))
            self.assertEqual(ref, standby.store.head())
            self.assertEqual("complete", primary.replication)
            self.assertGreaterEqual(standby.catchup_progress["completed"], 1)
            self.assertEqual(initial["sequence"], standby.catchup_progress["verified_sequence"])
            # A full, registered healthy Pi cannot certify a new write. Only a
            # separately sealed archive permits D1 to then move to this root.
            from biomerte.service_checkpoint import ReplicaStorageFull
            full = await asyncio.to_thread(next_packet, 16)
            with patch.object(standby.store, "stage_peer_blocks", side_effect=ReplicaStorageFull("test reserve")):
                primary.archive = None
                targets = await primary.publication_workers(self.binding, refresh=True)
                with self.assertRaises(CustodyPending):
                    await primary.publish_packet(self.binding, full, targets)
                self.assertTrue(same_ref(witness.head(SERVICE), ref))
                primary.archive = archive
                await primary.publish_packet(self.binding, full, targets)
                self.assertTrue(archived(checkpoint_ref(full)))
                self.assertTrue(same_ref(witness.head(SERVICE), checkpoint_ref(full)))
                self.assertNotEqual(checkpoint_ref(full), standby.store.head())
                self.assertIn(507, standby_errors)
            # A fully registered standby can also stall before its first block
            # receipt. D1 may advance only after the real archive has sealed the
            # same root; the standby then receives and verifies that exact head.
            finish.set()
            await self.eventually(lambda: link.get("retained_head") == checkpoint_ref(full),
                                  "standby returned to the preceding full head")
            delayed = await asyncio.to_thread(next_packet, 17)
            slow_ref = checkpoint_ref(delayed)
            targets = await primary.publication_workers(self.binding, refresh=True)
            self.assertIn("mac", targets)
            self.assertFalse(primary.catching_up)
            async def stalled_transfer(*args):
                await asyncio.Event().wait()
            with patch.object(primary, "replicate_chunks", side_effect=stalled_transfer), \
                    patch("biomerte.service_daemon.ACTIVE_PEER_TRANSFER_BUDGET_S", .025), \
                    patch.object(primary.transport, "request", wraps=primary.transport.request) as requests:
                answer = await asyncio.wait_for(primary.publish_packet(self.binding, delayed, targets), 3)
                self.assertEqual(slow_ref, answer["checkpoint"])
                calls = [c for c in requests.await_args_list if c.args[0].endswith("/replicate")]
                self.assertEqual(1, len(calls))
                self.assertEqual([], calls[0].args[1]["targets"])
            self.assertTrue(archived(slow_ref))
            self.assertTrue(same_ref(witness.head(SERVICE), slow_ref))
            await self.eventually(lambda: standby.store.head() == slow_ref, "ordinary standby caught up")
            await self.eventually(lambda: link.get("retained_head") == slow_ref, "witness verified standby")

        finally:
            resume.set()
            finish.set()

    async def cleanup(self):
        for task in self.tasks:
            task.cancel()
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)
        if hasattr(self, "client"):
            await self.client.close()
        for service in reversed(self.gateway_objects):
            await service.close()
        for runner in reversed(self.runners):
            await runner.cleanup()
        for daemon in self.daemons.values():
            if id(daemon) not in self.closed_apps:
                for store in daemon.app.stores.values():
                    store.close()
        for helper in self.helpers.values():
            helper.store.close()

    async def eventually(self, predicate, message):
        deadline = asyncio.get_running_loop().time() + 5
        while not predicate():
            if asyncio.get_running_loop().time() >= deadline:
                self.fail(message)
            await asyncio.sleep(.02)

    async def post(self, url, body, *, token=None):
        headers = {"Authorization": "Bearer " + token} if token else {}
        async with self.client.post(url, json=body, headers=headers) as response:
            text = await response.text()
            try:
                value = json.loads(text)
            except ValueError:
                value = {"error": text}
            return response.status, value

    def adapter_request(self, operation, current_binding, **fields):
        return dict(protocol=ADAPTER_PROTOCOL, operation=operation,
            id=operation + "-" + current_binding["grant_token"], binding=current_binding, **fields)

    async def prepare(self, worker, grant):
        current_binding = self.coordinator_module.grant_binding(grant)
        request = self.adapter_request("prepare", current_binding)
        status, reply = await self.post(self.configs[worker]["adapter_url"], request, token="h" * 48)
        self.assertEqual(200, status, reply)
        self.assertEqual(current_binding, reply["binding"])
        self.assertEqual("prepared", reply["phase"])
        proof = dict(protocol=ADAPTER_PROTOCOL, binding=current_binding, **reply["state"])
        assignment = self.heartbeat(worker, grant, proof=proof)["assignments"][0]
        self.assertTrue(assignment["state_ready"])
        self.assertFalse(assignment["effect_ready"])
        return request, reply, proof

    async def start_authority(self, worker, grant, prepared):
        current_binding = self.coordinator_module.grant_binding(grant)
        names = ("ID", "REVISION", "WORKER", "INCARNATION", "BOOT_EPOCH", "GRANT")
        env = {"BIOME_SERVICE_" + name: current_binding[key]
               for name, key in zip(names, self.coordinator_module.BINDING_KEYS)}
        env["BIOME_SERVICE_CHECKPOINT"] = prepared["state"]["checkpoint"]
        env["BIOME_SERVICE_ADAPTER_URL"] = self.configs[worker]["adapter_url"]
        with patch.dict(os.environ, env):
            daemon = AuthorityDaemon(self.configs[worker], self.client)
            self.daemons[worker] = daemon
            app = web.Application()
            app.router.add_post("/fence", daemon.fence)
            app.router.add_get("/health", daemon.health)
            base, unused = await self.server(app)
            self.configs[worker]["child_url_template"] = base
            task = asyncio.create_task(daemon.authority_loop())
            self.tasks.append(task)
            self.authority_tasks[worker] = task
            await self.eventually(lambda: daemon.connected, "prepared child must register exact authority")
        return daemon

    def signed(self, operation, arguments, *, consumer=False, request_id=None):
        body = dict(site="integration-site", realm="site", operation=operation,
                    arguments=arguments, id=request_id or uuid.uuid4().hex)
        if consumer:
            body["controller"] = self.identity["node"]
        actor, key = ((self.consumer_actor, self.consumer_key) if consumer
                      else (self.provider_actor, self.provider_key))
        return dict(body, auth=dict(actor=actor, signature=sign(key, body)))

    async def call(self, envelope):
        return await self.post(self.origin + "/api/service-authorities/call", envelope)

    async def activate(self, worker, grant, *, check_gates=False):
        current_binding = self.coordinator_module.grant_binding(grant)
        request, prepared, proof = await self.prepare(worker, grant)
        daemon = await self.start_authority(worker, grant, prepared)
        if check_gates:
            status, value = await self.call(self.signed("cap.acquire",
                dict(contract=CONTRACT, resource=RESOURCE, task="blocked"), consumer=True))
            self.assertEqual(503, status, value)
        status, value = await self.call(self.signed("provider.poll", {"provider": self.provider_actor}))
        self.assertEqual(200, status, value)
        poll = value["result"]
        self.assertEqual([], poll["actions"])
        self.assertEqual([], poll["streams"])
        self.assertEqual(1, len(poll["fences"]))
        lease = poll["fences"][0]
        status, reply = await self.call(self.signed("cap.fenced", dict(
            provider=self.provider_actor, lease=lease["id"], generation=lease["generation"])))
        self.assertEqual(200, status, reply)
        fence_url = self.configs[worker]["adapter_url"].rsplit("/", 1)[0] + "/fence"
        status, fence = await self.post(fence_url, dict(current_binding, prepared_state=proof),
                                        token="h" * 48)
        self.assertEqual(200, status, fence)
        self.assertEqual(prepared["state"]["checkpoint"], fence["checkpoint"])
        self.assertEqual(current_binding, fence["binding"])
        assignment = self.heartbeat(worker, grant, proof=proof, fence=fence)["assignments"][0]
        self.assertTrue(assignment["effect_ready"])
        self.assertTrue(self.coordinator.validate(current_binding)["valid"])
        if check_gates:
            # Coordinator fencing readiness cannot bypass the child's own
            # durable active-phase check.
            status, value = await self.call(self.signed("cap.acquire",
                dict(contract=CONTRACT, resource=RESOURCE, task="still-blocked"), consumer=True))
            self.assertEqual(503, status, value)
        activation = self.adapter_request("activate", current_binding,
            checkpoint=prepared["state"]["checkpoint"], fence_ack=fence)
        status, active = await self.post(self.configs[worker]["adapter_url"], activation,
                                         token="h" * 48)
        self.assertEqual(200, status, active)
        self.assertEqual("active", active["phase"])
        self.heartbeat(worker, grant, proof=proof, fence=fence, healthy=True)
        return daemon, prepared, proof, fence, activation, active

    async def test_real_tls_wire_prepare_signed_fence_and_activate(self):
        daemon, prepared, proof, fence, activation, active = await self.activate(
            "pi", self.grant, check_gates=True)
        self.assertEqual(185, fence["resources"][RESOURCE]["generation"])
        head = self.workers.head(SERVICE)
        self.assertNotEqual(prepared["state"]["checkpoint"], head["digest"])
        self.assertTrue(self.coordinator.validate(self.binding)["valid"])
        self.assertEqual(checkpoint_ref(self.helpers["pi"].store.get(head)),
                         checkpoint_ref(self.helpers["mac"].store.get(head)))
        malformed = self.signed("provider.poll", {"provider": self.provider_actor})
        malformed["arguments"]["limit"] = 1
        status, value = await self.call(malformed)
        self.assertIn(status, (400, 403), value)
        self.assertNotIn("result", value)
        status, value = await self.call(self.signed("provider.poll", {"provider": self.provider_actor}))
        self.assertEqual(200, status, value)
        self.assertEqual([], value["result"]["fences"])
        child = self.configs["pi"]["child_url_template"]
        async with self.client.get(child + "/health") as response:
            self.assertEqual(200, response.status)
            self.assertTrue((await response.json())["ready"])

    async def test_prepare_and_activation_lost_reply_are_exactly_idempotent(self):
        request, prepared, proof = await self.prepare("pi", self.grant)
        status, repeated = await self.post(self.configs["pi"]["adapter_url"], request, token="h" * 48)
        self.assertEqual(200, status, repeated)
        self.assertEqual(prepared, repeated)
        daemon, prepared2, proof, fence, request, active = await self.activate("pi", self.grant)
        status, repeated = await self.post(self.configs["pi"]["adapter_url"], request, token="h" * 48)
        self.assertEqual(200, status, repeated)
        self.assertEqual(active, repeated)
        self.assertEqual(185, fence["resources"][RESOURCE]["generation"])
        envelope = self.signed("cap.acquire", dict(contract=CONTRACT, resource=RESOURCE,
            task="stable-acquire", enqueue=False), consumer=True, request_id="lost-acquire-reply")
        status, first = await self.call(envelope)
        self.assertEqual(200, status, first)
        status, second = await self.call(envelope)
        self.assertEqual(200, status, second)
        self.assertEqual(first["result"]["id"], second["result"]["id"])

    async def test_current_witness_allows_survivor_takeover_and_old_binding_cannot_answer(self):
        old, prepared, proof, fence, unused, active = await self.activate("pi", self.grant)
        witnessed = dict(self.workers.head(SERVICE))
        await self.stop_authority("pi")
        await self.stop_helper("pi")
        self.clock.advance(6)
        new_grant = self.heartbeat("mac")["assignments"][0]
        self.assertNotEqual(self.grant["grant_token"], new_grant["grant_token"])
        new, prepared2, proof2, fence2, unused, active2 = await self.activate("mac", new_grant)
        self.assertEqual(witnessed["digest"], prepared2["state"]["checkpoint"])
        self.assertGreater(fence2["resources"][RESOURCE]["generation"],
                           fence["resources"][RESOURCE]["generation"])
        self.assertEqual("degraded", self.helpers["mac"].replication)
        old_reply = await old.dispatch(dict(type="call", id="old-resumed",
            binding=self.binding, envelope=self.signed("provider.poll", {"provider": self.provider_actor})))
        self.assertEqual(503, old_reply["status"])
        self.assertNotIn("result", old_reply)
        with self.assertRaises(Fault):
            await old.maintain_once()
        self.assertTrue(self.coordinator.validate(
            self.coordinator_module.grant_binding(new_grant))["valid"])

    async def test_takeover_fetches_current_packet_from_available_previous_host(self):
        daemon, prepared, proof, fence, unused, active = await self.activate("pi", self.grant)
        await self.stop_helper("mac")
        daemon.app.stores["site"].execute(lambda tx: tx.put("integration", "latest", {"value": 7}))
        await daemon.publish()
        head = dict(self.workers.head(SERVICE))
        with self.assertRaises(ValueError):
            self.helpers["mac"].store.get(head)
        self.start_helper("mac")
        await self.eventually(lambda: ("mac", SERVICE) in self.workers.links, "standby helper reconnects")
        await self.stop_authority("pi")
        self.coordinator.release(self.binding)
        self.clock.advance(6)
        grant = self.heartbeat("mac")["assignments"][0]
        request, prepared, proof = await self.prepare("mac", grant)
        self.assertEqual(head["digest"], prepared["state"]["checkpoint"])
        packet = self.helpers["mac"].store.get(head)
        self.assertIn(["integration", "latest", {"value": 7}], packet["payload"]["state"]["records"])
        self.assertEqual("complete", self.helpers["mac"].replication)

    async def test_degraded_writer_high_water_blocks_stale_survivor(self):
        daemon, prepared, proof, fence, unused, active = await self.activate("pi", self.grant)
        await self.stop_helper("mac")
        daemon.app.stores["site"].execute(lambda tx: tx.put("integration", "solo-write", {"value": 1}))
        await daemon.publish()
        current = dict(self.workers.head(SERVICE))
        self.assertEqual("degraded", self.helpers["pi"].replication)
        with self.assertRaises(ValueError):
            self.helpers["mac"].store.get(current)
        await self.stop_authority("pi")
        await self.stop_helper("pi")
        self.clock.advance(6)
        new_grant = self.heartbeat("mac")["assignments"][0]
        self.start_helper("mac")
        await self.eventually(lambda: ("mac", SERVICE) in self.workers.links, "survivor helper reconnects")
        request = self.adapter_request("prepare", self.coordinator_module.grant_binding(new_grant))
        status, reply = await self.post(self.configs["mac"]["adapter_url"], request, token="h" * 48)
        self.assertIn(status, (409, 503), reply)
        self.assertFalse(self.coordinator.validate(
            self.coordinator_module.grant_binding(new_grant))["valid"])

    async def test_real_witness_restart_without_peer_never_blesses_cached_state(self):
        await self.activate("pi", self.grant)
        await self.stop_authority("pi")
        await self.stop_helper("mac")
        await self.services.close()
        await self.workers.close()
        await self.gateway_runner.cleanup()
        await self.start_gateway()
        for worker, helper in self.helpers.items():
            self.configs[worker]["coordinator_origin"] = self.origin
            helper.transport.origin = self.origin
        self.heartbeat("pi")
        self.clock.advance(5)
        new_grant = self.heartbeat("pi")["assignments"][0]
        self.assertIsNone(self.workers.head(SERVICE))
        await self.eventually(lambda: ("pi", SERVICE) in self.workers.links, "helper reconnects to new witness")
        request = self.adapter_request("prepare", self.coordinator_module.grant_binding(new_grant))
        status, reply = await self.post(self.configs["pi"]["adapter_url"], request, token="h" * 48)
        self.assertIn(status, (409, 503), reply)
        self.assertIsNone(self.workers.head(SERVICE))
        self.assertFalse(new_grant["state_ready"])

    async def test_helper_follows_supervisor_incarnation_without_waiting_for_rpc(self):
        self.clock.advance(11)
        self.heartbeat("mac", incarnation="mac-2")
        await self.eventually(
            lambda: self.workers.links.get(("mac", SERVICE), {}).get("key") == ("mac", "mac-2"),
            "helper must refresh the supervisor incarnation while its WS remains connected")


    async def acquire_stream(self, task="stream"):
        status, value = await self.call(self.signed("cap.acquire",
            dict(task=task, contract=CONTRACT, resource=RESOURCE), consumer=True))
        self.assertEqual(200, status, value)
        lease = value["result"]
        self.assertEqual("fencing", lease["state"])
        status, poll = await self.call(self.signed("provider.poll", {"provider": self.provider_actor}))
        self.assertEqual(200, status, poll)
        self.assertIn(lease["id"], [row["id"] for row in poll["result"]["fences"]])
        status, fenced = await self.call(self.signed("cap.fenced", dict(
            provider=self.provider_actor, lease=lease["id"], generation=lease["generation"])))
        self.assertEqual(200, status, fenced)
        status, opened = await self.call(self.signed("stream.open",
            dict(lease=lease["id"], ttl_seconds=60), consumer=True))
        self.assertEqual(200, status, opened)
        return lease, opened["result"]

    async def test_signed_stream_expiry_is_rejected_and_scoped_maintenance_allows_reopen(self):
        daemon, unused, proof, fence, unused, active = await self.activate("pi", self.grant)
        lease, stream = await self.acquire_stream()
        for consumer, role in ((True, "server"), (False, "provider")):
            status, attached = await self.call(self.signed("stream.attach",
                dict(session=stream["id"], role=role), consumer=consumer))
            self.assertEqual(200, status, attached)
            self.assertTrue(attached["result"]["attachment_credential"])
        before = self.workers.head(SERVICE)["sequence"]
        with patch("time.time", return_value=stream["expires_at"] + 1):
            # Expiry is checked directly: an expired attachment is rejected even
            # before the scoped maintenance transaction deletes the old grant.
            for name, arguments in (
                    ("stream.inspect", {"session": stream["id"]}),
                    ("stream.attach", {"session": stream["id"], "role": "server"})):
                status, value = await self.call(self.signed(name, arguments, consumer=True))
                self.assertEqual(409, status, value)
            status, poll = await self.call(self.signed("provider.poll", {"provider": self.provider_actor}))
            self.assertEqual(200, status, poll)
            self.assertNotIn(stream["id"], [row["id"] for row in poll["result"]["streams"]])
            await daemon.maintain_once()
            status, held = await self.call(self.signed("cap.lease", {"lease": lease["id"]}, consumer=True))
            self.assertEqual(200, status, held)
            # Persistent leases intentionally have no heartbeat/watch timeout.
            self.assertEqual("bound", held["result"]["state"])
            status, reopened = await self.call(self.signed("stream.open",
                dict(lease=lease["id"], ttl_seconds=60), consumer=True))
            self.assertEqual(200, status, reopened)
            self.assertNotEqual(stream["id"], reopened["result"]["id"])
            status, closed = await self.call(self.signed("stream.close",
                dict(session=reopened["result"]["id"]), consumer=True))
            self.assertEqual(200, status, closed)
            status, released = await self.call(self.signed("cap.lease",
                {"lease": lease["id"]}, consumer=True))
            self.assertEqual(200, status, released)
            self.assertEqual("released", released["result"]["state"])
        head = self.workers.head(SERVICE)
        self.assertGreater(head["sequence"], before)
        self.assertEqual(checkpoint_ref(self.helpers["pi"].store.get(head)),
                         checkpoint_ref(self.helpers["mac"].store.get(head)))

    async def test_scoped_maintenance_recovers_fence_timeout_and_promotes_waiter(self):
        daemon, unused, proof, fence, unused, active = await self.activate("pi", self.grant)
        # A streaming offer intentionally shares its persistent reservation.
        # This timeout case uses an exclusive nonstreaming interface so the
        # second independent request actually waits for the first fence.
        status, offered = await self.call(self.signed("cap.offer", dict(
            provider=self.provider_actor, contract=CONTRACT, resource=RESOURCE,
            configuration={}, capacity=1, lease_class="persistent")))
        self.assertEqual(200, status, offered)
        leases = []
        for task, expected in (("missing-provider-fence", "fencing"), ("queued-next", "queued")):
            status, value = await self.call(self.signed("cap.acquire",
                dict(task=task, contract=CONTRACT, resource=RESOURCE), consumer=True))
            self.assertEqual(200, status, value)
            self.assertEqual(expected, value["result"]["state"])
            leases.append(value["result"])
        before = self.workers.head(SERVICE)["sequence"]
        expires = leases[0]["fencing_since"] + leases[0]["lease_policy"]["fence_ttl_seconds"] + 1
        with patch("time.time", return_value=expires):
            # provider.poll is read-only and cannot settle these on its own.
            status, prior = await self.call(self.signed("provider.poll", {"provider": self.provider_actor}))
            self.assertEqual(200, status, prior)
            self.assertIn(leases[0]["id"], [row["id"] for row in prior["result"]["fences"]])
            await daemon.maintain_once()
            states = []
            for lease in leases:
                status, value = await self.call(self.signed("cap.lease",
                    {"lease": lease["id"]}, consumer=True))
                self.assertEqual(200, status, value)
                states.append(value["result"])
            self.assertEqual(["released", "fencing"], [row["state"] for row in states])
            self.assertGreater(states[1]["generation"], states[0]["generation"])
            status, poll = await self.call(self.signed("provider.poll", {"provider": self.provider_actor}))
            self.assertEqual(200, status, poll)
            self.assertEqual([leases[1]["id"]], [row["id"] for row in poll["result"]["fences"]])
        head = self.workers.head(SERVICE)
        self.assertGreater(head["sequence"], before)
        self.assertEqual(checkpoint_ref(self.helpers["pi"].store.get(head)),
                         checkpoint_ref(self.helpers["mac"].store.get(head)))


    async def test_legacy_relay_and_scoped_controller_share_workers_with_complete_enrollment(self):
        from tests.legacy_checkpoint_helper_fixture import LegacyCheckpointHelper
        from biomerte.checkpoint_chunks import STATE_FORMAT, canonical
        import hashlib

        # Run the actual deployed registration, RPC, prepare and publish methods.
        # The same durable fixture stores survive this isolated protocol switch.
        for worker in ("pi", "mac"):
            await self.stop_helper(worker)
            self.helpers[worker].__class__ = LegacyCheckpointHelper
            self.start_helper(worker)
        await self.eventually(lambda: len(self.workers.links) == 2,
                              "legacy helpers must answer the pre-ACK status probe")
        self.assertTrue(all(link["legacy"] for link in self.workers.links.values()))

        controller_service = "controller-runtime"
        aliases = ["1" * 64, "2" * 64]
        self.coordinator.reserved_authorities = frozenset(aliases)
        controller_private = self.root / "controller-private"
        controller_identity = initialize(str(controller_private), "integration-site")
        controller_spec = dict(self.spec, id=controller_service,
            authority=dict(kind="controller", id=controller_identity["node"],
                           resources=[], providers=[], controller_aliases=aliases),
            activation=dict(protocol=ADAPTER_PROTOCOL, binding=controller_service))
        controller_spec["revision"] = self.coordinator_module.manifest_revision(controller_spec)
        controller_grant = None
        for worker in ("pi", "mac"):
            row = dict(manifest=controller_spec, manifest_revision=controller_spec["revision"],
                platform="linux/arm64", image_ref=controller_spec["images"]["linux/arm64"],
                prepared=True, dependencies_ready=True, healthy=None)
            result = self.coordinator.heartbeat(dict(worker_id=worker,
                worker_incarnation=worker + "-1", services=[row]))
            self.assertEqual({}, result["errors"])
            if worker == "pi":
                controller_grant = result["assignments"][0]
        controller_binding = self.coordinator_module.grant_binding(controller_grant)
        checkpoint_key = self.root / "controller-checkpoint.key"
        checkpoint_key.write_text("controller-key-" + "c" * 48)
        controllers, controller_tasks = {}, {}
        for worker in ("pi", "mac"):
            config = dict(self.common, authority_kind="controller",
                service_id=controller_service, authority_id=controller_identity["node"],
                controller_aliases=aliases, operator_actors=[],
                checkpoint_key_file=str(checkpoint_key), private_dir=str(controller_private),
                worker_id=worker, checkpoint_db=str(self.root / ("controller-" + worker) / "checkpoint.sqlite"),
                authority_home=str(self.root / ("controller-" + worker) / "authority"))
            helper = CheckpointHelper(config, self.client)
            controllers[worker] = helper
            self.helpers["controller-" + worker] = helper
        primary, standby = controllers["pi"], controllers["mac"]
        artifact_id = "controller-only"
        raw = canonical([["artifacts", artifact_id, "initial controller state"]])
        prefix = hashlib.sha256(artifact_id.encode()).hexdigest()[:2]
        desc = primary.store.chunks.write_shard("artifacts", prefix, raw)
        controller_state = dict(format=STATE_FORMAT, authority=controller_identity["node"],
                                site="integration-site", shards=[desc])
        packet = primary.store.bootstrap(controller_state, {"source_receipt": "isolated-controller"})
        for block in desc["blocks"]:
            standby.store.chunks.put(primary.store.chunks.get(block["digest"]), block["digest"])
        standby.store.install(packet)

        def start_controller(worker):
            task = asyncio.create_task(controllers[worker].worker_loop())
            self.tasks.append(task)
            controller_tasks[worker] = task

        for worker in ("pi", "mac"):
            start_controller(worker)
        expected = {(worker, service) for worker in ("pi", "mac")
                    for service in (SERVICE, controller_service)}
        await self.eventually(lambda: set(self.workers.links) == expected,
                              "two services must coexist on each physical worker")
        for worker in ("pi", "mac"):
            self.assertTrue(self.workers.links[(worker, SERVICE)]["legacy"])
            self.assertFalse(self.workers.links[(worker, controller_service)]["legacy"])

        async def status_for(helper):
            result = await helper.transport.request("/api/service-checkpoints/status",
                {"service_id": helper.config["service_id"], "workers": []})
            self.assertEqual({"pi", "mac"}, {row["worker_id"] for row in result["workers"]})
            self.assertEqual(2, len(result["workers"]))
            self.assertTrue(all(row["status"] == 200 and row["result"]["durable"]
                                for row in result["workers"]))
            self.assertTrue(all(row["checkpoint"]["service_id"] == helper.config["service_id"]
                                for row in result["workers"]))
            return result

        await asyncio.gather(status_for(self.helpers["pi"]), status_for(primary))
        for worker in ("pi", "mac"):
            requests = []
            for helper in (self.helpers[worker], controllers[worker]):
                requests.append(helper.transport.request("/api/service-checkpoints/get", {
                    "service_id": helper.config["service_id"],
                    "worker": {"worker_id": worker, "worker_incarnation": worker + "-1"},
                    "checkpoint": helper.store.head()}))
            relay_reply, controller_reply = await asyncio.gather(*requests)
            self.assertEqual(self.genesis, relay_reply["result"]["package"])
            self.assertEqual(packet, controller_reply["result"]["package"])

        # No first witness can be created from one replica of either service.
        # The other service's same-host socket cannot stand in for a missing copy.
        await self.stop_helper("mac")
        with self.assertRaises((Fault, CheckpointError)):
            await self.helpers["pi"].prepare(self.adapter_request("prepare", self.binding))
        self.assertIsNone(self.workers.head(SERVICE))
        await status_for(primary)
        self.start_helper("mac")
        await self.eventually(lambda: ("mac", SERVICE) in self.workers.links, "relay must reconnect")
        await self.prepare("pi", self.grant)
        self.assertEqual("complete", self.helpers["pi"].replication)
        relay_head = dict(self.workers.head(SERVICE))

        controller_tasks["mac"].cancel()
        await asyncio.gather(controller_tasks["mac"], return_exceptions=True)
        await self.eventually(lambda: ("mac", controller_service) not in self.workers.links,
                              "only the controller helper must retire")
        request = self.adapter_request("prepare", controller_binding)
        with self.assertRaises((Fault, CheckpointError)):
            await primary.prepare(request)
        self.assertIsNone(self.workers.head(controller_service))
        await status_for(self.helpers["pi"])
        start_controller("mac")
        await self.eventually(lambda: ("mac", controller_service) in self.workers.links,
                              "controller must reconnect without disturbing relay")
        prepared = await primary.prepare(request)
        self.assertEqual("prepared", prepared["phase"])
        self.assertEqual("complete", primary.replication)

        next_raw = canonical([["artifacts", artifact_id, "new controller state"]])
        next_desc = primary.store.chunks.write_shard("artifacts", prefix, next_raw)
        advanced = primary.store.advance(dict(controller_state, shards=[next_desc]), controller_binding)
        primary.replica_blocks.clear()
        with patch.object(primary.transport, "request", wraps=primary.transport.request) as requests:
            published = await primary.publish_packet(controller_binding, advanced)
        self.assertFalse(any(args.args[0].endswith("/chunk-missing") for args in requests.await_args_list))
        uploads = [[block["digest"] for block in args.args[1]["blocks"]] for args in requests.await_args_list
                   if args.args[0].endswith("/chunk-put-many")]
        self.assertEqual([[block["digest"] for block in next_desc["blocks"]]], uploads)
        # The peer already certified its previous full root. Warm publication
        # still requires exact peer retention and witness receipts.
        with patch.object(primary.transport, "request", wraps=primary.transport.request) as requests:
            await primary.publish_packet(controller_binding, advanced)
        paths = [args.args[0] for args in requests.await_args_list]
        self.assertNotIn("/api/service-checkpoints/status", paths)
        self.assertNotIn("/api/service-checkpoints/chunk-missing", paths)
        self.assertIn("/api/service-checkpoints/replicate", paths)
        self.assertEqual(checkpoint_ref(advanced), published["checkpoint"])
        self.assertEqual(advanced, standby.store.get(checkpoint_ref(advanced)))
        standby.store.require_chunks(advanced["payload"]["state"])
        self.assertEqual(relay_head, self.workers.head(SERVICE))
        self.assertEqual(expected, set(self.workers.links))
        await self.eventually(lambda: not self.workers.pending, "replica cleanup settles")

        # A live supervisor and a sibling relay link do not provide a
        # controller-checkpoint transport. Recover from the witnessed head
        # while the missing controller helper is disconnected.
        controller_tasks["mac"].cancel()
        await asyncio.gather(controller_tasks["mac"], return_exceptions=True)
        await self.eventually(lambda: ("mac", controller_service) not in self.workers.links,
                              "standby controller helper disconnects")
        self.assertIn(("mac", SERVICE), self.workers.links)
        self.assertIn("mac", (await primary.transport.candidates())[1])
        # The disconnected replica misses this deletion and must catch up on rejoin.
        same_state = primary.store.advance(dict(controller_state, shards=[]), controller_binding)
        from biomerte.checkpoint_archive import CustodyPending
        prior = self.workers.head(controller_service)
        with self.assertRaises(CustodyPending):
            await primary.publish_packet(controller_binding, same_state)
        self.assertEqual(prior, self.workers.head(controller_service))
        self.assertEqual("degraded", primary.replication)
        self.assertEqual(relay_head, self.workers.head(SERVICE))

        body = dict(binding=controller_binding, state=same_state["payload"]["state"])
        with patch.object(primary, "publish_packet", wraps=primary.publish_packet) as republish:
            # An unchanged root must still catch up a newly registered helper.
            start_controller("mac")
            await self.eventually(lambda: ("mac", controller_service) in self.workers.links,
                                  "standby controller helper rejoins")
            primary.controller_checkpoint_refresh_at = 0
            refreshed = await primary.publish(body)
            republish.assert_awaited_once()
        self.assertEqual(checkpoint_ref(same_state), refreshed["checkpoint"])
        self.assertEqual("complete", refreshed["replication"])
        self.assertEqual(same_state, standby.store.get(checkpoint_ref(same_state)))
        # After a full remote verification of this same root, the periodic
        # refresh needs neither another megabyte upload nor a new witness CAS.
        primary.controller_checkpoint_refresh_at = 0
        with patch.object(primary, "publish_packet", wraps=primary.publish_packet) as retransmit:
            verified = await primary.publish(body)
            retransmit.assert_not_awaited()
        self.assertEqual(checkpoint_ref(same_state), verified["checkpoint"])


    async def test_private_helper_https_requires_trusted_certificate_and_completes_activation(self):
        helper = self.helpers["pi"]
        app = web.Application()
        app.router.add_post("/adapter", helper.handle)
        app.router.add_post("/fence", helper.handle)
        base, unused = await self.server(app, tls=True)
        self.configs["pi"].update(adapter_url=base + "/adapter", adapter_ca_file=str(self.cert))
        request = dict(operation="status", binding=self.binding)
        async with ClientSession() as verified:
            with self.assertRaises(ClientConnectorCertificateError):
                await local_rpc(verified, base + "/adapter", "h" * 48, request, timeout=2)
            await self.prepare("pi", self.grant)
            phase = await local_rpc(verified, base + "/adapter", "h" * 48, request,
                                    timeout=2, ca_file=str(self.cert))
            self.assertEqual(self.binding, phase["binding"])
            self.assertEqual("prepared", phase["phase"])
        daemon, unused, proof, fence, unused, active = await self.activate("pi", self.grant)
        self.assertEqual("active", (await daemon.phase())["phase"])


if __name__ == "__main__":
    unittest.main()
