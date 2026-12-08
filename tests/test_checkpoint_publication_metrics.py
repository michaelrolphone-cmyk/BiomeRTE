"""Publication diagnostics distinguish attempted work without changing custody."""
import asyncio
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch

from biomerte.checkpoint_archive import CustodyPending
from biomerte.checkpoint_chunks import STATE_FORMAT
from biomerte.runtime_metrics import RuntimeMetrics
from biomerte.service_checkpoint import checkpoint_ref
from biomerte.service_daemon import CheckpointHelper
from biomerte.store import Fault


class CheckpointPublicationMetricsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.metrics = RuntimeMetrics()
        self.now = 0.0
        for target, value in (("biomerte.service_daemon.metrics", self.metrics),
                              ("biomerte.runtime_metrics.monotonic", lambda: self.now)):
            replacement = patch(target, value)
            replacement.start()
            self.addCleanup(replacement.stop)
        self.binding = dict(boot_epoch="boot", grant_token="grant")
        self.peer = dict(worker_id="pi", worker_incarnation="one")
        self.owner = dict(worker_id="mac", worker_incarnation="one")
        self.workers = dict(mac=self.owner, pi=self.peer)
        self.packet = dict(digest="a" * 64, payload=dict(service_id="controller", sequence=9,
            scope_digest="b" * 64, previous_digest="c" * 64,
            state=dict(format=STATE_FORMAT, authority="controller", site="test", shards=[])))
        self.reference = checkpoint_ref(self.packet)

    def reply(self, body):
        return dict(binding=self.binding, checkpoint=self.reference,
            head=dict(self.reference, boot_epoch=self.binding["boot_epoch"]),
            acknowledgements=[dict(target, durable=True, checkpoint=self.reference)
                              for target in body["targets"]],
            owner_only_witness_reference=True, archived_catchup_reference=True)

    def helper(self):
        helper = CheckpointHelper.__new__(CheckpointHelper)
        helper.config = dict(authority_kind="controller", worker_id="mac",
                             service_id="controller", replica_workers=["mac", "pi"])
        helper.validate = AsyncMock()
        helper.replica_blocks = {}
        helper.catching_up = set()
        helper.push_bases = {}
        helper.join_probes = {}
        helper.witness_reference_epoch = helper.catchup_reference_epoch = None
        helper.store = types.SimpleNamespace(published=Mock())
        helper.archive_gc = None
        helper.archive = types.SimpleNamespace(seal=AsyncMock(), collect_at=float("inf"))
        helper.publication_workers = AsyncMock(return_value=self.workers)
        helper.status = AsyncMock(return_value=({}, self.workers))
        helper.publication_membership = (self.binding, float("inf"), self.workers)
        helper.replicate_chunks = AsyncMock()
        helper.transport = types.SimpleNamespace(request=AsyncMock(
            side_effect=lambda path, body: self.reply(body)))
        return helper

    def assert_stage(self, stage, **expected):
        row = self.metrics.snapshot()["checkpoint_stages"][stage]
        observed = {outcome: value["count"] for outcome, value in row["outcomes"].items()
                    if value["count"]}
        self.assertEqual(expected, observed, stage)
        self.assertEqual(sum(expected.values()), row["count"], stage)
        for value in row["outcomes"].values():
            self.assertEqual(value["count"], sum(value["latency_ms"]["counts"]), stage)
        return row

    async def publish(self, helper, **kwargs):
        return await helper.publish_packet(self.binding, self.packet, **kwargs)

    def joining(self, helper):
        helper.catching_up = {("pi", "one")}
        helper.push_bases = {("pi", "one"): dict(self.reference, sequence=2)}
        helper.join_probes = {"pi": (helper.replica_key(self.binding, self.peer), 0, 2)}

    async def test_transfer_timeout_refresh_archive_and_witness_have_separate_latencies(self):
        helper = self.helper()

        async def membership(*args, refresh=False):
            self.now += 3 if refresh else .25
            return self.workers

        async def transfer(*args):
            self.now += 16
            raise asyncio.TimeoutError()

        async def seal(*args):
            self.now += 2

        async def witness(path, body):
            self.now += .75
            self.assertEqual([], body["targets"])
            self.assertEqual((self.binding, self.reference), helper.archive_recoverable)
            helper.store.published.assert_not_called()
            return self.reply(body)

        helper.publication_workers.side_effect = membership
        helper.replicate_chunks.side_effect = transfer
        helper.archive.seal.side_effect = seal
        helper.transport.request.side_effect = witness
        await self.publish(helper)
        for stage, outcome, elapsed in (("publication_membership", "success", 250),
                ("replicate_chunks", "timeout", 16000), ("membership_refresh", "success", 3000),
                ("archive_seal", "success", 2000), ("replicate_request", "success", 750)):
            row = self.assert_stage(stage, **{outcome: 1})
            self.assertEqual(elapsed, row["outcomes"][outcome]["last_ms"])
        self.assert_stage("replicate_attempt", timeout=1, success=1)
        self.assert_stage("witness_validation", success=1)
        helper.transport.request.assert_awaited_once()
        helper.archive.seal.assert_awaited_once_with(self.binding, self.packet)
        helper.store.published.assert_called_once()

    async def test_failed_archive_remains_visible_when_same_peer_retry_succeeds(self):
        helper = self.helper()
        helper.replicate_chunks.side_effect = [asyncio.TimeoutError(), None]
        helper.archive.seal.side_effect = Fault("Archive unavailable", 503)
        await self.publish(helper)
        self.assert_stage("replicate_chunks", timeout=1, success=1)
        self.assert_stage("archive_seal", error=1)
        self.assert_stage("ensure_remote_custody", success=1, error=1)
        self.assert_stage("replicate_request", success=1)
        self.assertEqual([self.peer], helper.transport.request.await_args.args[1]["targets"])
        self.assertEqual(self.peer, helper.publication_membership[2]["pi"])
        helper.store.published.assert_called_once()

    async def test_custody_selection_cannot_hide_an_archive_failure_recovered_by_peer(self):
        helper = self.helper()
        helper.catching_up = {("pi", "one")}
        helper.push_bases = {("pi", "one"): dict(self.reference, sequence=2)}
        helper.defer_join_probe = Mock(return_value=True)
        helper.archive.seal.side_effect = Fault("Archive unavailable", 503)
        await self.publish(helper)
        # The selection call returned a viable peer, but the archive itself failed.
        self.assert_stage("ensure_remote_custody", success=1)
        self.assert_stage("archive_seal", error=1)
        self.assert_stage("replicate_chunks", success=1)
        self.assert_stage("replicate_request", success=1)
        self.assertEqual([self.peer], helper.transport.request.await_args.args[1]["targets"])
        helper.store.published.assert_called_once()

    async def test_archive_timeout_is_recorded_before_custody_pending_translation(self):
        helper = self.helper()
        helper.publication_workers.return_value = {"mac": self.owner}
        helper.archive.seal.side_effect = asyncio.TimeoutError()
        with self.assertRaises(CustodyPending):
            await self.publish(helper)
        self.assert_stage("archive_seal", timeout=1)
        self.assert_stage("ensure_remote_custody", error=1)
        helper.transport.request.assert_not_awaited()
        helper.store.published.assert_not_called()

    async def test_both_custody_paths_fail_without_witness_submission(self):
        helper = self.helper()
        helper.replicate_chunks.side_effect = [asyncio.TimeoutError(), Fault("Replica offline", 503)]
        helper.archive.seal.side_effect = Fault("Archive unavailable", 503)
        with self.assertRaises(Fault):
            await self.publish(helper)
        self.assert_stage("replicate_chunks", timeout=1, error=1)
        self.assert_stage("archive_seal", error=1)
        self.assert_stage("replicate_attempt", timeout=1, error=1)
        helper.transport.request.assert_not_awaited()
        helper.store.published.assert_not_called()

    async def test_initial_membership_failure_is_observed_before_any_transfer(self):
        helper = self.helper()
        failure = Fault("Membership unavailable", 503)
        helper.publication_workers.side_effect = failure
        with self.assertRaises(Fault) as raised:
            await self.publish(helper)
        self.assertIs(failure, raised.exception)
        self.assert_stage("publication_membership", error=1)
        helper.replicate_chunks.assert_not_awaited()
        helper.archive.seal.assert_not_awaited()
        helper.transport.request.assert_not_awaited()

    async def test_refresh_failure_is_distinct_from_replica_failure(self):
        helper = self.helper()
        helper.replicate_chunks.side_effect = Fault("Replica unavailable", 503)
        failure = asyncio.TimeoutError()
        helper.publication_workers.side_effect = failure
        with self.assertRaises(asyncio.TimeoutError) as raised:
            await self.publish(helper, workers=self.workers)
        self.assertIs(failure, raised.exception)
        helper.publication_workers.assert_awaited_once_with(self.binding, refresh=True)
        self.assert_stage("replicate_chunks", error=1)
        self.assert_stage("membership_refresh", timeout=1)
        helper.archive.seal.assert_not_awaited()
        helper.transport.request.assert_not_awaited()
        helper.store.published.assert_not_called()

    async def test_slow_witness_keeps_one_cas_beyond_the_transfer_budget(self):
        helper = self.helper()
        started, release = asyncio.Event(), asyncio.Event()

        async def witness(path, body):
            started.set()
            await release.wait()
            self.now += 16
            return self.reply(body)

        helper.transport.request.side_effect = witness
        with patch("biomerte.service_daemon.ACTIVE_PEER_TRANSFER_BUDGET_S", .01):
            task = asyncio.create_task(self.publish(helper))
            try:
                await asyncio.wait_for(started.wait(), 1)
                await asyncio.sleep(.03)
                self.assertFalse(task.done())
                self.assertEqual(1, helper.transport.request.await_count)
                release.set()
                await task
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        row = self.assert_stage("replicate_request", success=1)
        self.assertEqual(16000, row["outcomes"]["success"]["last_ms"])
        self.assert_stage("witness_validation", success=1)
        helper.archive.seal.assert_not_awaited()
        helper.store.published.assert_called_once()

    async def test_witness_timeout_remains_visible_after_exact_root_retry(self):
        helper = self.helper()

        def witness(path, body):
            if helper.transport.request.await_count == 1:
                self.now += 16
                raise asyncio.TimeoutError()
            self.assertIs(self.packet, body["checkpoint"]["package"])
            return self.reply(body)

        helper.transport.request.side_effect = witness
        await self.publish(helper)
        self.assert_stage("replicate_chunks", success=1)
        row = self.assert_stage("replicate_request", timeout=1, success=1)
        self.assertEqual(16000, row["outcomes"]["timeout"]["last_ms"])
        self.assert_stage("replicate_attempt", timeout=1, success=1)
        self.assert_stage("membership_refresh", success=1)
        self.assert_stage("archive_seal", success=1)
        self.assert_stage("witness_validation", success=1)
        helper.store.published.assert_called_once()

    async def test_invalid_witness_receipts_fail_after_successful_transport_without_retry(self):
        for mode in ("binding", "head", "epoch", "durable", "missing", "duplicate", "archive"):
            with self.subTest(mode=mode), patch("biomerte.service_daemon.metrics", RuntimeMetrics()) as measured:
                self.metrics = measured
                helper = self.helper()
                if mode == "archive":
                    helper.publication_workers.return_value = {"mac": self.owner}

                def witness(path, body):
                    reply = self.reply(body)
                    if mode == "binding":
                        reply["binding"] = dict(self.binding, grant_token="superseded")
                    elif mode == "head":
                        reply["head"]["digest"] = "f" * 64
                    elif mode == "epoch":
                        reply["head"]["boot_epoch"] = "obsolete"
                    elif mode == "durable":
                        reply["acknowledgements"][0]["durable"] = False
                    elif mode == "missing":
                        reply["acknowledgements"] = []
                    elif mode == "duplicate":
                        reply["acknowledgements"] *= 2
                    else:
                        del reply["owner_only_witness_reference"]
                    return reply

                helper.transport.request.side_effect = witness
                with self.assertRaises(Fault):
                    await self.publish(helper)
                self.assert_stage("replicate_request", success=1)
                self.assert_stage("witness_validation", error=1)
                helper.transport.request.assert_awaited_once()
                helper.store.published.assert_not_called()
                self.assertFalse(getattr(helper, "confirmed_controller_checkpoint", None))

    async def test_parallel_archive_probe_cancellation_does_not_become_success(self):
        helper = self.helper()
        self.joining(helper)
        archive_started = asyncio.Event()

        async def seal(*args):
            archive_started.set()
            await asyncio.Event().wait()

        helper.archive.seal.side_effect = seal

        async def transfer(*args):
            await archive_started.wait()

        helper.replicate_chunks.side_effect = transfer
        await asyncio.wait_for(self.publish(helper), 1)
        self.assert_stage("archive_seal", cancelled=1)
        self.assert_stage("replicate_chunks", success=1)
        self.assert_stage("replicate_request", success=1)
        self.assert_stage("witness_validation", success=1)
        helper.archive.seal.assert_awaited_once()
        helper.store.published.assert_called_once()

    async def test_join_budget_timeout_explains_inner_transfer_cancellation(self):
        helper = self.helper()
        self.joining(helper)

        async def transfer(*args):
            await asyncio.Event().wait()

        helper.replicate_chunks.side_effect = transfer
        with patch("biomerte.service_daemon.CATCHUP_PUSH_BUDGET_S", .01):
            await self.publish(helper)
        self.assert_stage("replicate_chunks", cancelled=1)
        self.assert_stage("replicate_attempt", timeout=1, success=1)
        self.assert_stage("archive_seal", success=1)
        self.assert_stage("replicate_request", success=1)
        helper.archive.seal.assert_awaited_once()
        helper.transport.request.assert_awaited_once()
        helper.store.published.assert_called_once()

    async def test_caller_cancellation_propagates_from_each_publication_wait(self):
        for stage in ("publication_membership", "membership_refresh", "replicate_chunks",
                      "archive_seal", "replicate_request", "witness_validation"):
            with self.subTest(stage=stage), patch("biomerte.service_daemon.metrics", RuntimeMetrics()) as measured:
                self.metrics = measured
                helper = self.helper()
                started = asyncio.Event()

                async def blocked(*args, **kwargs):
                    started.set()
                    await asyncio.Event().wait()

                kwargs = {}
                if stage == "publication_membership":
                    helper.publication_workers.side_effect = blocked
                elif stage == "membership_refresh":
                    kwargs["workers"] = self.workers
                    helper.replicate_chunks.side_effect = Fault("Replica unavailable", 503)
                    helper.publication_workers.side_effect = blocked
                elif stage == "replicate_chunks":
                    helper.replicate_chunks.side_effect = blocked
                elif stage == "archive_seal":
                    helper.publication_workers.return_value = {"mac": self.owner}
                    helper.archive.seal.side_effect = blocked
                elif stage == "replicate_request":
                    helper.transport.request.side_effect = blocked
                else:
                    async def validate(*args):
                        if helper.validate.await_count == 2:
                            await blocked()
                    helper.validate.side_effect = validate
                task = asyncio.create_task(self.publish(helper, **kwargs))
                try:
                    await asyncio.wait_for(started.wait(), 1)
                    task.cancel("caller stopped publication")
                    with self.assertRaises(asyncio.CancelledError) as raised:
                        await task
                    self.assertEqual(("caller stopped publication",), raised.exception.args)
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                self.assert_stage(stage, cancelled=1)
                helper.store.published.assert_not_called()

    async def test_scoped_service_fallback_records_both_witness_requests(self):
        helper = self.helper()
        helper.config["authority_kind"] = "service"
        helper.archive = None

        def witness(path, body):
            if helper.transport.request.await_count == 1:
                raise Fault("Initial witness request failed", 503)
            self.assertEqual([], body["targets"])
            return self.reply(body)

        helper.transport.request.side_effect = witness
        await self.publish(helper)
        self.assert_stage("replicate_chunks", success=1)
        self.assert_stage("replicate_request", error=1, success=1)
        self.assert_stage("replicate_attempt", error=1, success=1)
        self.assert_stage("witness_validation", success=1)
        self.assertEqual(2, helper.transport.request.await_count)
        helper.store.published.assert_called_once_with(self.reference)


if __name__ == "__main__":
    unittest.main()
