"""Managed placement cache and provider fence behavior across reconnection and restart."""
import asyncio
import pathlib
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, patch

from biomerte.service_daemon import Transport
from biomerte.store import Fault
from biomerte.worker import Worker


class GrantTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        key = pathlib.Path(self.tmp.name, "coordinator")
        key.write_text("t" * 40)
        self.transport = Transport(None, dict(coordinator_origin="https://test.invalid",
            coordinator_key_file=str(key), authority_kind="controller", service_id="site"))
        self.b = dict(service_id="site", manifest_revision="revision", worker_id="one",
                      worker_incarnation="incarnation", boot_epoch="witness-1", grant_token="grant")
        self.value = dict(valid=True, boot_epoch="witness-1", grant_generation=4, lease_ttl_s=15)

    async def test_validation_singleflight_expiry_outage_and_prep_separation(self):
        self.transport.request = AsyncMock(return_value=self.value)
        with patch("biomerte.service_daemon.time") as clock:
            clock.monotonic.return_value = 50
            await asyncio.gather(*(self.transport.validate(self.b) for _ in range(15)))
            self.assertEqual(self.transport.request.await_count, 1)
            with self.assertRaises(Fault):
                self.transport.cached_grant(self.b)
            await self.transport.validate(self.b, preparing=False)
            self.transport.request.side_effect = OSError("unavailable")
            clock.monotonic.return_value = 55
            with self.assertRaises(OSError):
                await self.transport.check_grant(self.b, refresh=True)
            self.assertEqual(self.transport.cached_grant(self.b)["grant_generation"], 4)
            clock.monotonic.return_value = 60
            with self.assertRaises(Fault):
                self.transport.cached_grant(self.b)

    async def test_push_revokes_an_inflight_renewal(self):
        entered, allow = asyncio.Event(), asyncio.Event()
        async def validate(path, body):
            entered.set()
            await allow.wait()
            return self.value
        self.transport.request = validate
        renew = asyncio.create_task(self.transport.check_grant(self.b, refresh=True))
        await entered.wait()
        self.transport.revoke(self.b)
        allow.set()
        with self.assertRaises(Fault):
            await renew
        with self.assertRaises(Fault):
            self.transport.cached_grant(self.b)

    async def test_membership_invalidated_while_query_inflight_is_not_recached(self):
        entered, allow = asyncio.Event(), asyncio.Event()
        async def status(path):
            entered.set()
            await allow.wait()
            return {"services": {"site": {"candidates": []}}}
        self.transport.request = AsyncMock(side_effect=status)
        lookup = asyncio.create_task(self.transport.candidates())
        await entered.wait()
        self.transport.invalidate_membership()
        allow.set()
        await lookup
        await self.transport.candidates()
        await self.transport.candidates()
        self.assertEqual(self.transport.request.await_count, 2)

    def test_worker_persists_rejects_old_epoch_generation_and_missing_tokens(self):
        path = str(pathlib.Path(self.tmp.name, "provider.sqlite"))
        remote = types.SimpleNamespace(node="observer", site="home", realm="site")
        token = dict(service_id="site", boot_epoch="bootA-11", grant_generation=4)
        worker = Worker(path, remote, [])
        worker.accept_controller_fence("sensor", token)
        worker.db.close()
        worker = Worker(path, remote, [])
        self.addCleanup(worker.db.close)
        for invalid in (None, dict(token, grant_generation=3), dict(token, boot_epoch="bootZ-10"),
                        dict(token, boot_epoch="bootB-11"), dict(token, service_id="old")):
            with self.subTest(invalid=invalid):
                with self.assertRaises(Fault):
                    worker.accept_controller_fence("sensor", invalid)
        worker.accept_controller_fence("sensor", dict(token, boot_epoch="bootB-12", grant_generation=1))
        with self.assertRaises(Fault):
            worker.accept_controller_fence("sensor", token)

    def test_stream_only_poll_and_configuration_reject_a_superseded_controller(self):
        remote = types.SimpleNamespace(node="provider", site="site", realm="site")
        worker = Worker(str(pathlib.Path(self.tmp.name, "stream-worker.sqlite")), remote, [])
        self.addCleanup(worker.db.close)
        current = dict(service_id="site", boot_epoch="boot-2", grant_generation=5)
        previous = dict(current, grant_generation=4)
        worker.accept_controller_fence("robot:1", current)
        remote.call = lambda *args: dict(fences=[], actions=[], activations=[],
            streams=[dict(id="control", resource="robot", guard="robot:1")], controller_fence=previous)
        worker.stream_handler = lambda _: self.fail("Superseded poll handed out a stream")
        with self.assertRaisesRegex(Fault, "Superseded controller grant"):
            worker.once(reconcile_receipts=False)
        worker.accept_controller_fence("robot", current)
        with patch("biomerte.worker.subprocess.call") as run:
            with self.assertRaisesRegex(Fault, "Superseded controller grant"):
                worker.configure(dict(id="activation", resource="robot", controller_fence=previous), ["/bin/true"])
            run.assert_not_called()
