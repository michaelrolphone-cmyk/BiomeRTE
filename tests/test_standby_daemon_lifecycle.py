import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from biomerte import service_daemon


class StandbyDaemonLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def exercise_helper(self, authority_kind, with_standby, expected):
        started, stopped = set(), set()
        ready = asyncio.Event()

        def loop(name):
            async def run():
                started.add(name)
                if "worker" in started and (not with_standby or "standby" in started):
                    ready.set()
                try:
                    await asyncio.Future()
                finally:
                    stopped.add(name)
            return run

        async def handler(request):
            raise AssertionError("No requests expected")

        helper = SimpleNamespace(
            worker_loop=loop("worker"), health=handler, handle=handler,
            watch_checkpoint_health=loop("checkpoint"),
            standby=SimpleNamespace(loop=loop("standby")) if with_standby else None,
            archive=None, archive_gc=None,
        )
        config = {"helper_port": 0, "authority_kind": authority_kind}
        with patch.object(service_daemon, "CheckpointHelper", return_value=helper):
            task = asyncio.create_task(service_daemon.serve(config, "helper"))
            gate = asyncio.create_task(ready.wait())
            try:
                done, _ = await asyncio.wait({task, gate}, timeout=5,
                                             return_when=asyncio.FIRST_COMPLETED)
                if task in done:
                    task.result()
                    self.fail("Helper exited before shutdown")
                self.assertIn(gate, done, "Expected helper loops did not start")
                self.assertEqual(started, expected)
            finally:
                gate.cancel()
                task.cancel()
                result, _ = await asyncio.wait_for(asyncio.gather(
                    task, gate, return_exceptions=True), 5)
            self.assertIsInstance(result, asyncio.CancelledError)
            self.assertEqual(stopped, expected)

    async def test_configured_controller_standby_starts_and_stops_with_helper(self):
        await self.exercise_helper("controller", True, {"worker", "checkpoint", "standby"})

    async def test_controller_without_standby_does_not_start_standby(self):
        await self.exercise_helper("controller", False, {"worker", "checkpoint"})

    async def test_non_controller_helper_does_not_start_controller_loops(self):
        await self.exercise_helper("adapter", False, {"worker"})
