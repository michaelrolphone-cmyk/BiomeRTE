import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from mflux_jobs import atomic_json
import remote_sensenova as remote
from resident_sleep_compute import reconcile
import vast_compute as vast
import vast_watchdog


class NightCompute(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.data = Path(root.name)
        self.settings = vast.Settings(self.data)
        self.now = time.time() - 100
        self.key = "a" * 32
        self.path = self.worker(self.key, 42)
        no_cloud = patch.object(vast.Client, "request", side_effect=AssertionError("Unexpected cloud call"))
        no_cloud.start()
        self.addCleanup(no_cloud.stop)

    def worker(self, key, instance):
        path = remote.sessions(self.data) / key
        path.mkdir(parents=True)
        atomic_json(path / "session.json", dict(id=key, instanceId=instance, retainDiskControl=True,
                    status="ready", readiness={"event": "ready"}))
        atomic_json(path / "vast-lease.json", dict(id=instance, state="active", retainDisk=True,
                    computeState="running", deadline=self.now + 86400 * 3))
        return path

    def update(self, name="session", path=None, **changes):
        file = (path or self.path) / (name + ".json")
        atomic_json(file, {**json.loads(file.read_text()), **changes})

    def tick(self, asleep=True, day=1):
        result = reconcile(self.data, asleep, "2026-12-%02d" % day,
                           self.now + (day-1)*86400 + (0 if asleep else 28800),
                           window_start=self.now + (day-1)*86400)
        json.dumps(result, allow_nan=False)
        self.assertTrue(result["summary"])
        return result["status"]

    def confirm_pause(self, lost_ack=False):
        # Exercise the real controller's operation/verification files, using
        # the same in-memory fake transport for the PUT as the lifecycle tests.
        client = MagicMock()
        client.request.return_value = {"success": True}
        if lost_ack:
            client.request.side_effect = vast.CloudUnavailable("lost acknowledgement")
        lease = vast.Lease(self.settings, self.path, client)
        remote.change_compute(lease, self.path, remote.control_request(self.path),
                              dict(id=42, actual_status="running"), lambda: None)
        remote.save_compute_state(lease, dict(id=42, storage_total_cost=.003), "stopped")
        self.update(status="paused", providerState="stopped")

    def test_exact_pause_then_wake_once_even_after_schedule_change(self):
        self.assertEqual(self.tick(), "pause-requested")
        first = remote.control_request(self.path)
        self.assertEqual(first["desired"], "stopped")
        self.assertEqual(self.tick(), "pause-requested")
        self.assertEqual(self.tick(False), "pause-requested")
        self.assertEqual(remote.control_request(self.path), first)
        self.confirm_pause(lost_ack=True)
        self.assertEqual(self.tick(), "stopped")
        self.assertEqual(self.tick(False, day=2), "resume-requested")
        wake = remote.control_request(self.path)
        self.assertEqual((wake["desired"], wake["instanceId"]), ("running", 42))
        self.assertNotEqual(first["id"], wake["id"])
        self.assertEqual(wake["sleepPauseId"], first["id"])
        self.assertEqual(self.tick(False, day=2), "resume-requested")
        self.assertEqual(remote.control_request(self.path), wake)
        self.update(status="resume-blocked")
        self.assertEqual(self.tick(False, day=2), "resume-blocked")
        self.assertEqual(remote.control_request(self.path), wake)

    def test_superseded_wake_during_account_check_cannot_start_compute(self):
        self.tick()
        self.confirm_pause()
        self.tick(False)
        command = remote.control_request(self.path)
        client = MagicMock()
        lease = vast.Lease(self.settings, self.path, client)

        def owner_intervenes():
            remote.request_compute(self.data, self.key, "stopped")
            return {"credit": 4, "canPay": True}

        client.account.side_effect = owner_intervenes
        remote.change_compute(lease, self.path, command, dict(id=42, actual_status="stopped"), lambda: None)
        client.request.assert_not_called()
        self.assertEqual(lease.read()["computeState"], "stopped")
        self.assertEqual(self.tick(False), "owner-paused")

    def test_owner_pause_before_or_after_schedule_wins_without_duplicate_put(self):
        other = self.worker("b"*32, 43)
        before = remote.request_compute(self.data, other.name, "stopped")
        self.tick()
        self.confirm_pause()
        scheduled = remote.control_request(self.path)
        owner = remote.request_compute(self.data, self.key, "stopped")
        self.assertEqual(scheduled["id"], owner["id"])
        self.assertNotIn("sleepWindow", owner)
        self.tick(False)
        self.assertEqual(remote.control_request(self.path), owner)
        self.assertEqual(remote.control_request(other), before)

    def test_owner_resume_overrides_this_night_only(self):
        self.tick()
        self.confirm_pause()
        owner = remote.request_compute(self.data, self.key, "running")
        self.update(status="ready")
        self.update("vast-lease", computeState="running")
        self.assertEqual(self.tick(), "owner-running")
        self.assertEqual(reconcile(self.data, True, "2026-12-01", self.now)["status"], "owner-running")
        self.assertEqual(remote.control_request(self.path), owner)
        self.assertEqual(self.tick(day=2), "pause-requested")
        self.assertEqual(remote.control_request(self.path)["desired"], "stopped")

    def test_mismatched_operation_external_stop_or_replaced_contract_never_wake(self):
        self.tick()
        self.confirm_pause()
        command = remote.control_request(self.path)
        self.update("compute-operation", id="c"*32)
        self.assertEqual(self.tick(False), "unattributed")
        self.update("compute-operation", id=command["id"], outcome="rejected")
        self.assertEqual(self.tick(False), "unattributed")
        self.update("compute-operation", outcome="accepted")
        self.update(instanceId=43)
        self.update("vast-lease", id=43)
        self.assertEqual(self.tick(False), "invalid")
        self.assertEqual(remote.control_request(self.path), command)

    def test_failed_resume_does_not_cycle_or_take_over_repair(self):
        self.tick()
        self.confirm_pause()
        self.tick(False)
        self.update("compute-control", desired="stopped", sleepWindow=None, reason="resume-failed")
        failed = remote.control_request(self.path)
        self.assertEqual(self.tick(False), "resume-blocked")
        self.assertEqual(self.tick(False, day=2), "resume-blocked")
        self.assertEqual(remote.control_request(self.path), failed)

    def test_nonblocking_lock_and_late_ready_session(self):
        with remote.compute_control(self.data, self.key):
            self.assertEqual(self.tick(), "busy")
        self.update(readiness=None, status="installing")
        self.assertEqual(self.tick(), "unqualified")
        self.assertIsNone(remote.control_request(self.path))
        self.update(readiness={"event":"ready"}, status="ready")
        self.assertEqual(self.tick(), "pause-requested")

    def test_transient_disconnect_and_corrupt_peer_are_independent(self):
        other = self.worker("b"*32, 43)
        (other / "session.json").write_text("{")
        self.update(status="connection-delayed")
        self.assertEqual(self.tick(), "mixed")
        self.assertEqual(remote.control_request(self.path)["desired"], "stopped")
        self.assertIsNone(remote.control_request(other))

    def test_legacy_unsupported_and_unrelated_gpu_ignored(self):
        self.update(retainDiskControl=False)
        training = self.data / "mflux-jobs" / "jobs" / ("b"*32)
        training.mkdir(parents=True)
        atomic_json(training / "vast-lease.json", {"state":"active", "id":43})
        (remote.sessions(self.data) / training.name).symlink_to(training)
        self.assertEqual(self.tick(), "unsupported")
        self.assertIsNone(remote.control_request(self.path))
        self.assertEqual(list(training.iterdir()), [training / "vast-lease.json"])
        self.update("vast-lease", state="released")
        self.assertEqual(self.tick(), "none")

    def test_stop_budget_and_expiry_prevent_wake(self):
        self.tick()
        self.confirm_pause()
        first = remote.control_request(self.path)
        for file in (self.path / "stop", self.settings.root / "budget-stop.json"):
            atomic_json(file, {"reason":"stop"})
            self.assertEqual(self.tick(False), "blocked")
            file.unlink()
        self.update("vast-lease", watchdogVersion=vast_watchdog.VERSION, watchdogDeadline=self.now+60)
        self.assertEqual(self.tick(False), "blocked")
        self.update("vast-lease", watchdogVersion=None, deadline=self.now + 100)
        self.assertEqual(self.tick(False), "blocked")
        self.assertEqual(remote.control_request(self.path), first)


if __name__ == "__main__":
    unittest.main()
