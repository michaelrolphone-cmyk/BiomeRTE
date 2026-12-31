import hashlib
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from execution_authority import ExecutionAuthority, Fenced


class ExecutionAuthorityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "authority.db"
        self.now = 1234.
        self.mac = self.open()
        self.origin = struct.pack("<4d", 0., -0., 1.0000000000000002, -1e-312)
        self.seed = self.mac.seed(self.origin, sequence=77, clock=1.4)
        self.epoch = self.mac.acquire("mac", ttl=30)

    def open(self):
        journal = ExecutionAuthority(self.path, now=lambda: self.now)
        self.addCleanup(journal.close)
        return journal

    def test_native_effect_can_finish_on_successor_only_for_original_action(self):
        a = self.mac
        a.enqueue("grab", {"kind":"fabric"})
        a.dispatch("mac", self.epoch)
        a.checkpoint("mac",self.epoch,78,1.5,b'admitted',outcomes={"grab":{"actionId":"native-a"}})
        a.release("mac",self.epoch)
        e = a.acquire("remote",ttl=30)
        with self.assertRaises(Fenced):
            a.checkpoint("remote",e,79,1.6,b'wrong',effects={"grab":{"id":"native-b","ok":True}})
        self.assertEqual(a.status()["sequence"],78)
        row = {"id":"native-a","ok":False,"fabricContact":{"outcome":"integration-rejected"}}
        a.checkpoint("remote",e,79,1.6,b'measured',effects={"grab":row})
        self.assertEqual(self.open().effect("grab")["outcome"],row)
        with self.assertRaises(Fenced):
            a.checkpoint("remote",e,80,1.7,b'late',effects={"grab":dict(row,ok=True)})
        self.assertEqual(a.status()["sequence"],79)

    def test_unconsumed_operations_need_a_matching_drain_proof(self):
        a = self.mac
        a.enqueue("dispatched", {"kind": "message"})
        queued = a.dispatch("mac", self.epoch)
        with self.assertRaises(Fenced):
            a.parked("mac", self.epoch, 76, queued)
        with self.assertRaises(Fenced):
            a.parked("mac", self.epoch, 77, queued + [dict(id="unknown",order=55)])
        self.assertEqual(a.command("dispatched")["state"], "dispatched")
        a.parked("mac", self.epoch, 77, queued)
        a.release("mac", self.epoch)
        new = a.acquire("other", ttl=12)
        self.assertEqual(a.dispatch("other", new), queued)
        with self.assertRaises(Fenced):
            a.parked("mac", self.epoch, 77, queued)

    def test_grant_and_orderly_handoff_preserve_exact_bytes_and_clock(self):
        a = self.mac
        with self.assertRaises(Fenced):
            a.seed(b"blank")
        with self.assertRaises(Fenced):
            self.open().acquire("remote", ttl=5)
        self.assertEqual(a.restore("mac", self.epoch), dict(snapshot=self.origin, sequence=77,
                                                            clock=1.4, sha256=self.seed))
        a.release("mac", self.epoch)
        b = self.open()
        remote = b.acquire("remote", ttl=8)
        self.assertEqual(b.restore("remote", remote)["snapshot"], self.origin)
        self.assertGreater(remote, self.epoch)
        self.now += 2
        self.assertEqual(b.renew("remote", remote, ttl=12), self.now + 12)
        updated = self.origin + b"next"
        digest = b.checkpoint("remote", remote, 85, 1.6, updated, parent_sha256=self.seed)
        b.release("remote", remote)
        local = a.acquire("mac", ttl=20)
        self.assertEqual(a.restore("mac", local), dict(sequence=85, clock=1.6, sha256=digest,
                                                      snapshot=updated))
        self.assertEqual(a.boundary(85)["parent_sha256"], self.seed)
        with self.assertRaises(Fenced):
            a.checkpoint("mac", self.epoch, 86, 2., b"old incarnation")
        with self.assertRaises(Fenced):
            b.renew("remote", remote, ttl=9)
        self.assertFalse(a.admit("remote", remote, "eyes", 1, 86))

    def test_interruption_quarantines_sent_intent_and_retains_pending(self):
        a = self.mac
        first = a.enqueue("hand", {"target": "quilt"})
        self.assertEqual(a.enqueue("hand", {"target": "quilt"}), first)
        with self.assertRaises(Fenced):
            a.enqueue("hand", {"target": "blanket"})
        self.assertEqual(a.dispatch("mac", self.epoch),
                         [dict(id="hand", order=first, payload={"target": "quilt"})])
        a.enqueue("next", {"action": "release"})
        self.assertEqual(a.dispatch("mac", self.epoch), [])
        self.assertEqual(a.unresolved(), [])
        self.now += 30
        self.assertFalse(a.status()["active"])
        self.assertEqual(a.unresolved(), ["hand"])
        self.assertEqual(a.command("hand")["state"], "uncertain")
        self.assertFalse(a.admit("mac", self.epoch, "view", 99, 78))
        with self.assertRaises(Fenced):
            a.renew("mac", self.epoch, ttl=10)
        b = self.open()
        epoch = b.acquire("recovery", ttl=5)
        self.assertEqual(b.unresolved(), ["hand"])
        self.assertEqual(b.command("hand")["state"], "uncertain")
        self.assertEqual(b.command("next")["state"], "pending")
        self.assertEqual(b.restore("recovery", epoch)["snapshot"], self.origin)
        self.assertEqual(b.dispatch("recovery", epoch), [])
        with self.assertRaises(Fenced):
            a.checkpoint("mac", self.epoch, 78, 1.5, b"late", outcomes={"hand": {"grip": True}})
        with self.assertRaises(Fenced):
            b.checkpoint("recovery", epoch, 78, 1.5, b"fake", outcomes={"hand": {"grip": True}})
        with self.assertRaises(ValueError):
            b.resolve("recovery", epoch, "hand", decision="not_executed", evidence="")
        b.resolve("recovery", epoch, "hand", decision="retire", evidence="No outcome, do not replay")
        self.assertEqual(b.unresolved(), [])
        self.assertEqual(b.command("hand")["state"], "retired")
        self.assertIsNone(b.command("hand")["receipt"])
        self.assertEqual([i["id"] for i in b.dispatch("recovery", epoch)], ["next"])

    def test_delayed_input_cannot_supersede_a_newer_command_on_restart(self):
        a = self.mac
        first = a.enqueue("move", {"x": 7}, source="owner/7", revision=5)
        a.enqueue("stop", {"x": 0}, source="owner/7", revision=6)
        a.release("mac", self.epoch)
        b = self.open()
        self.assertEqual(b.enqueue("move", {"x": 7}, source="owner/7", revision=5), first)
        with self.assertRaises(Fenced):
            b.enqueue("stale", {"x": 4}, source="owner/7", revision=4)
        with self.assertRaises(Fenced):
            b.enqueue("other", {"x": 1}, source="owner/7", revision=6)
        with self.assertRaises(Fenced):
            b.enqueue("stale-host", {"x": 9}, host_id="mac", epoch=self.epoch)
        with self.assertRaises(ValueError):
            b.enqueue("invalid", {}, source="owner/8")
        b.enqueue("fresh", {"x": 1}, source="owner/8", revision=1)
        new = b.acquire("recovery", ttl=7)
        self.assertEqual([r["id"] for r in b.dispatch("recovery", new, 4)], ["move", "stop", "fresh"])

    def test_retry_only_after_explicit_nonexecution_evidence(self):
        a = self.mac
        a.enqueue("step", {"move": 1})
        a.dispatch("mac", self.epoch)
        a.release("mac", self.epoch)
        e = a.acquire("mac", ttl=8)
        a.resolve("mac", e, "step", decision="not_executed", evidence="transport failed before send")
        self.assertEqual([i["id"] for i in a.dispatch("mac", e)], ["step"])
        with self.assertRaises(Fenced):
            a.resolve("mac", e, "step", decision="not_executed", evidence="mistake")

    def test_lost_ack_can_be_reconciled_without_rewind_or_second_effect(self):
        a = self.mac
        e = self.epoch
        a.enqueue("step", {"move": 1})
        a.dispatch("mac", e)
        outcomes = {"step": {"contact": "touched", "distance": 0.3}}
        a.checkpoint("mac", e, 78, 1.7, b"touched", outcomes=outcomes)
        latest = a.checkpoint("mac", e, 82, 1.9, b"newer")
        old = a.checkpoint("mac", e, 78, 1.7, b"touched", outcomes=outcomes)
        self.assertEqual(old, hashlib.sha256(b"touched").hexdigest())
        self.assertEqual(a.status()["sha256"], latest)
        with self.assertRaises(Fenced):
            a.checkpoint("mac", e, 78, 1.7, b"touched", outcomes={"step": {"contact": "missed"}})
        self.now += 80
        b = self.open()
        other = b.acquire("new", ttl=3)
        self.assertEqual(b.boundary(78)["sha256"], old)
        self.assertEqual(b.command("step")["receipt"], outcomes["step"])
        self.assertEqual(b.command("step")["sequence"], 78)
        self.assertEqual(b.command("step")["state"], "settled")
        b.enqueue("step", {"move": 1})
        self.assertEqual(b.dispatch("new", other), [])

    def test_prefix_and_validation_rollback_all_mutations(self):
        a = self.mac
        e = self.epoch
        for key in ("one", "two", "three"):
            a.enqueue(key, {"op": key})
        self.assertEqual([x["id"] for x in a.dispatch("mac", e, limit=2)], ["one", "two"])
        for results in ({"two": {}}, {"one": {}, "three": {}}, {"unknown": {}}):
            with self.assertRaises(Fenced):
                a.checkpoint("mac", e, 78, 1.5, b"changed", outcomes=results)
        with self.assertRaises(Fenced):
            a.checkpoint("mac", e, 78, 1.3, b"past")
        with self.assertRaises(Fenced):
            a.checkpoint("mac", e, 78, 1.5, b"bad parent", parent_sha256="stale")
        self.assertEqual(a.status()["sequence"], 77)
        self.assertEqual(a.command("one")["state"], "dispatched")
        # A failed physical attempt has no incremental accepted time.
        a.checkpoint("mac", e, 78, 1.4, self.origin, outcomes={"one": {"accepted": False}})
        self.assertEqual(a.command("one")["receipt"], {"accepted": False})
        self.assertEqual(a.command("two")["state"], "dispatched")
        a.checkpoint("mac", e, 79, 1.5, b"good", outcomes={"two": {"accepted": True}})
        self.assertEqual([r["id"] for r in a.dispatch("mac", e)], ["three"])

    def test_expiry_during_snapshot_rolls_back_effects_and_metadata(self):
        a = self.mac
        e = self.epoch
        a.enqueue("step", {"move": 1})
        a.dispatch("mac", e)
        times = iter([self.now, self.now + 31])
        a._now = lambda: next(times)
        with self.assertRaises(Fenced):
            a.checkpoint("mac", e, 78, 1.8, b"late", outcomes={"step": {"moved": True}})
        self.now += 32
        b = self.open()
        new = b.acquire("local", ttl=60)
        self.assertIsNone(b.boundary(78))
        self.assertEqual(b.restore("local", new)["snapshot"], self.origin)
        self.assertIsNone(b.command("step")["receipt"])
        self.assertEqual(b.command("step")["state"], "uncertain")

    def test_expiry_during_renewal_cannot_revive_owner(self):
        times = iter([self.now, self.now + 30])
        self.mac._now = lambda: next(times)
        with self.assertRaises(Fenced):
            self.mac.renew("mac", self.epoch, ttl=60)
        self.now += 31
        self.assertFalse(self.open().status()["active"])

    def test_abrupt_process_loss_keeps_last_durable_prefix(self):
        self.mac.release("mac", self.epoch)
        self.mac.close()
        # No Python finalizers, connection.close or clean lease relinquishment.
        worker = """
import os, sys
from execution_authority import ExecutionAuthority
j = ExecutionAuthority(sys.argv[1], now=lambda: float(sys.argv[2]))
e = j.acquire('rental', ttl=7)
j.enqueue('committed', {'motion': 'move'})
j.enqueue('unknown', {'motion': 'touch'})
j.enqueue('waiting', {'motion': 'lift'})
j.dispatch('rental', e, 2)
j.checkpoint('rental', e, 78, 1.5, b'exact accepted bytes', outcomes={'committed': {'m': 0.2}})
os._exit(23)
"""
        result = subprocess.run([sys.executable, "-B", "-c", worker, str(self.path), str(self.now)],
                                cwd=Path(__file__).resolve().parents[1], timeout=10)
        self.assertEqual(result.returncode, 23)
        self.now += 8
        recovered = self.open()
        epoch = recovered.acquire("mac", ttl=8)
        self.assertEqual(recovered.restore("mac", epoch)["snapshot"], b"exact accepted bytes")
        self.assertEqual(recovered.command("committed")["receipt"], {"m": 0.2})
        self.assertEqual(recovered.unresolved(), ["unknown"])
        self.assertEqual(recovered.command("waiting")["state"], "pending")

    def test_independent_camera_and_receipt_order_does_not_advance_simulation(self):
        a = self.mac
        e = self.epoch
        self.assertTrue(a.admit("mac", e, "view/1", 2, 77))
        self.assertTrue(a.admit("mac", e, "view/1", 3, 77))
        self.assertTrue(a.admit("mac", e, "view/2", 1, 77))
        self.assertTrue(a.admit("mac", e, "eyes", 1, 79))
        self.assertFalse(a.admit("mac", e, "eyes", 1, 79))
        self.assertFalse(a.admit("mac", e, "eyes", 2, 78))
        self.assertFalse(a.admit("mac", e, "view/2", 2, 76))
        self.assertFalse(a.admit("other", e, "eyes", 4, 88))
        self.assertFalse(self.open().admit("mac", e, "eyes", 2, 79))
        self.assertEqual(a.status()["sequence"], 77)
        a.checkpoint("mac", e, 79, 2., b"accepted")
        self.assertFalse(a.admit("mac", e, "view/1", 4, 78))
        self.assertTrue(a.admit("mac", e, "view/1", 4, 79))

    def test_only_one_concurrent_takeover_can_win(self):
        self.now += 31
        wait = threading.Barrier(2)
        other = self.open()
        def start(journal, name):
            wait.wait(timeout=10)
            try:
                return journal.acquire(name, ttl=30)
            except Fenced:
                return None
        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(start, journal, name)
                       for journal, name in [(self.mac, "one"), (other, "two")]]
            grants = [f.result() for f in futures]
        self.assertCountEqual(grants, [None, self.epoch + 1])
        self.assertEqual(self.mac.status(), other.status())

    def test_corruption_and_malformed_input_fail_closed(self):
        a = self.mac
        e = self.epoch
        for value in (float("nan"), float("inf"), -0.1, True):
            with self.assertRaises(ValueError):
                a.checkpoint("mac", e, 78, value, b"bad")
            with self.assertRaises(ValueError):
                a.renew("mac", e, ttl=value)
            self.assertFalse(a.admit("mac", e, "eyes", value, 78))
        with self.assertRaises(ValueError):
            a.enqueue("invalid", {"amount": float("nan")})
        with self.assertRaises(Fenced):
            a.restore("mac", True)
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE room_snapshot SET snapshot=?", (b"altered",))
        db.close()
        with self.assertRaises(Fenced):
            a.restore("mac", e)


if __name__ == "__main__":
    unittest.main()
