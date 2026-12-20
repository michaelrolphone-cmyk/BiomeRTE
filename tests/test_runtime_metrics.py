"""Checkpoint diagnostic accounting must preserve outcomes and bounded state."""
import asyncio
import copy
import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from biomerte import runtime_metrics
from biomerte.runtime_metrics import RuntimeMetrics


OUTCOMES = {"success", "error", "timeout", "cancelled"}


class CheckpointMetricsTest(unittest.TestCase):
    def setUp(self):
        self.metrics = RuntimeMetrics()

    def record(self, stage, milliseconds, exception=None):
        """Exercise elapsed time without spending real seconds on deadlines."""
        with patch("biomerte.runtime_metrics.monotonic", side_effect=[0, milliseconds / 1000]):
            if exception is None:
                with self.metrics.checkpoint_stage(stage):
                    pass
            else:
                with self.assertRaises(type(exception)) as caught:
                    with self.metrics.checkpoint_stage(stage):
                        raise exception
                self.assertIs(caught.exception, exception)

    def stage(self, name="replicate_chunks"):
        return self.metrics.snapshot()["checkpoint_stages"][name]

    def assert_accounting(self, row):
        self.assertEqual(set(row["outcomes"]), OUTCOMES)
        self.assertEqual(row["count"], sum(outcome["count"] for outcome in row["outcomes"].values()))
        for outcome in row["outcomes"].values():
            histogram = outcome["latency_ms"]
            self.assertEqual(histogram["upper_bounds"], [*runtime_metrics.CHECKPOINT_MS, None])
            self.assertEqual(len(histogram["counts"]), len(histogram["upper_bounds"]))
            self.assertEqual(sum(histogram["counts"]), outcome["count"])

    def test_eight_sixteen_second_timeouts_are_separate_from_fast_success(self):
        for _ in range(8):
            self.record("replicate_chunks", 16000, TimeoutError("transfer deadline"))
        self.record("replicate_chunks", 3)

        row = self.stage()
        # The old summary remains an all-attempt summary for existing consumers.
        self.assertEqual((row["count"], row["last_ms"], row["max_ms"]), (9, 3, 16000))
        timeouts = row["outcomes"]["timeout"]
        self.assertEqual((timeouts["count"], timeouts["last_ms"], timeouts["max_ms"]), (8, 16000, 16000))
        histogram = timeouts["latency_ms"]
        self.assertEqual(histogram["counts"][histogram["upper_bounds"].index(16000)], 8)
        successful = row["outcomes"]["success"]
        self.assertEqual((successful["count"], successful["last_ms"], successful["max_ms"]), (1, 3, 3))
        self.assertEqual(row["outcomes"]["error"]["count"], 0)
        self.assertEqual(row["outcomes"]["cancelled"]["count"], 0)
        self.assert_accounting(row)

    def test_failure_timeout_and_cancellation_propagate_without_false_success(self):
        self.record("replicate_request", 2)
        self.record("replicate_request", 6, OSError("unavailable peer"))
        self.record("replicate_request", 15, asyncio.TimeoutError("witness deadline"))
        self.record("replicate_request", 30, asyncio.CancelledError("caller stopped waiting"))

        row = self.stage("replicate_request")
        self.assertEqual({key: value["count"] for key, value in row["outcomes"].items()},
                         {key: 1 for key in OUTCOMES})
        self.assertEqual(row["outcomes"]["cancelled"]["last_ms"], 30)
        self.assertEqual(row["outcomes"]["timeout"]["last_ms"], 15)
        self.assertEqual(row["outcomes"]["success"]["max_ms"], 2)
        self.assert_accounting(row)

    def test_base_exception_is_preserved_and_never_counted_as_success(self):
        class Interrupted(BaseException):
            pass

        self.record("archive_seal", 20, Interrupted("process interruption"))
        row = self.stage("archive_seal")
        self.assertEqual(row["outcomes"]["error"]["count"], 1)
        self.assertEqual(row["outcomes"]["success"]["count"], 0)
        self.assert_accounting(row)

    def test_histogram_uses_inclusive_bounds_unrounded_time_and_overflow(self):
        for elapsed in (0, -1, 1, 1.0001, 1000, 1000.001, 60000, 60000.001):
            self.record("membership_refresh", elapsed)

        row = self.stage("membership_refresh")
        histogram = row["outcomes"]["success"]["latency_ms"]
        expected = [0] * len(histogram["upper_bounds"])
        expected[histogram["upper_bounds"].index(1)] = 3
        expected[histogram["upper_bounds"].index(5)] = 1
        expected[histogram["upper_bounds"].index(1000)] = 1
        expected[histogram["upper_bounds"].index(1500)] = 1
        expected[histogram["upper_bounds"].index(60000)] = 1
        expected[-1] = 1
        self.assertEqual(histogram["counts"], expected)
        # Display rounding must not collapse a sample just beyond a boundary.
        self.assertEqual(row["last_ms"], 60000)
        self.assert_accounting(row)

    def test_snapshot_is_detached_from_future_updates_and_consumer_mutation(self):
        self.record("replicate_chunks", 1)
        before = self.metrics.snapshot()
        retained = copy.deepcopy(before)
        self.record("replicate_chunks", 2, OSError("failed transfer"))
        self.assertEqual(before, retained)

        current = self.metrics.snapshot()
        before_row = before["checkpoint_stages"]["replicate_chunks"]
        before_row["count"] = -1
        before_row["outcomes"]["success"]["count"] = -1
        before_row["outcomes"]["success"]["latency_ms"]["counts"][0] = 999
        before_row["outcomes"]["success"]["latency_ms"]["upper_bounds"][0] = -999
        before_row["outcomes"].pop("cancelled")
        before["checkpoint_stages"]["injected"] = before_row
        self.assertEqual(self.metrics.snapshot(), current)
        self.assert_accounting(self.stage())

    def test_unbounded_names_share_one_fixed_overflow_stage(self):
        with patch("biomerte.runtime_metrics.monotonic", return_value=0):
            for number in range(10000):
                with self.metrics.checkpoint_stage("peer-" + format(number, "064x")):
                    pass
            for name in runtime_metrics.CHECKPOINT_STAGES:
                with self.metrics.checkpoint_stage(name):
                    pass

        snapshot = self.metrics.snapshot()
        stages = snapshot["checkpoint_stages"]
        self.assertEqual(set(stages), set(runtime_metrics.CHECKPOINT_STAGES) | {"other"})
        self.assertEqual(stages["other"]["count"], 10000 + int("other" in runtime_metrics.CHECKPOINT_STAGES))
        self.assertNotIn("peer-", json.dumps(snapshot))
        for row in stages.values():
            self.assert_accounting(row)

    def test_concurrent_writers_and_snapshots_keep_complete_accounting(self):
        barrier = threading.Barrier(8)

        def observe(worker):
            barrier.wait(timeout=5)
            for number in range(400):
                try:
                    with self.metrics.checkpoint_stage("replicate_chunks"):
                        if number % 4 == 1:
                            raise OSError("unavailable")
                        if number % 4 == 2:
                            raise TimeoutError("deadline")
                        if number % 4 == 3:
                            raise asyncio.CancelledError()
                except (OSError, asyncio.CancelledError):
                    pass
                if number % 25 == 0:
                    self.assert_accounting(self.stage())

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(observe, range(8)))
        row = self.stage()
        self.assertEqual(row["count"], 3200)
        self.assertEqual({key: value["count"] for key, value in row["outcomes"].items()},
                         {key: 800 for key in OUTCOMES})
        self.assert_accounting(row)

    def test_nested_stages_account_only_for_completed_operations(self):
        with patch("biomerte.runtime_metrics.monotonic", return_value=0):
            with self.metrics.checkpoint_stage("replicate_attempt"):
                with self.metrics.checkpoint_stage("replicate_chunks"):
                    self.assertEqual(self.metrics.snapshot()["checkpoint_stages"], {})
                inside = self.metrics.snapshot()["checkpoint_stages"]
                self.assertEqual(set(inside), {"replicate_chunks"})
                self.assertEqual(inside["replicate_chunks"]["outcomes"]["success"]["count"], 1)
        stages = self.metrics.snapshot()["checkpoint_stages"]
        self.assertEqual(set(stages), {"replicate_chunks", "replicate_attempt"})
        for row in stages.values():
            self.assert_accounting(row)


if __name__ == "__main__":
    unittest.main()
