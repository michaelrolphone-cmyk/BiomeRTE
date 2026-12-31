"""Loopback Room service with a replayed paired phone and isolated model transport."""
from contextlib import closing, nullcontext
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
from uuid import uuid4
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
import tiktok_dm
import tiktok_dm_android
import tiktok_dm_memory
import resident_reset
from test_tiktok_dm_android import Bridge, incoming, outgoing


class ServiceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = server.Resident(self.root)
        self.w = self.app.world
        self.http = server.Server(self.app, 0)
        threading.Thread(target=self.http.serve_forever, args=(.01,), daemon=True).start()
        self.addCleanup(self.w.db.close)
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.addCleanup(self.app.stop.set)

    def request(self, action, role="owner", **data):
        with closing(http.client.HTTPConnection(*self.http.server_address, timeout=5)) as conn:
            conn.request("POST", "/api/memory", json.dumps(dict(operation="tiktok-dm",action=action,**data)),
                         {"Authorization": "Bearer "+self.app.keys[role],"Content-Type":"application/json"})
            response=conn.getresponse()
            self.assertEqual(response.status, 200 if role=="owner" else 403)
            if response.status==200:
                return json.loads(response.read())

    def test_only_owner_can_request_scan_or_enable(self):
        for role in ("phone","coach","renderer"):
            self.request("scan",role=role)
            self.request("set",role=role,id=1,enabled=True)
        self.assertFalse(getattr(self.app,"dm_requested",False))
        self.assertFalse(self.request("list")["conversations"])
        self.assertTrue(self.request("scan")["active"])
        self.assertFalse(self.app.dm_enabled)

    def test_native_rejections_and_reset(self):
        self.request("list")
        db, m = self.w.db, tiktok_dm_memory
        with db:
            row, = m.discover(db, "@sophia", [dict(name="Lee", handle="@lee", preview="hello")])
            ident = row["id"]
            m.set_enabled(db, ident, True)
            m.observe(db, ident, [incoming("hello")])
            batch = [incoming("new 1"), incoming("new 2")]
            row = m.observe(db, ident, [incoming("hello"), *batch], vault=self.w.vault)
            uid = "dm-" + uuid4().hex
            self.assertTrue(m.reserve(db, ident, row["version"], uid, "one"))
        receipt = dict(id=uid, ok=False, inputStarted=False)
        for _ in range(2):
            self.w.ack(receipt, time.time(), _already_ticked=True)
        restored = m.context(db, ident)
        self.assertEqual((restored["new"], restored["remaining"]), (batch, 3))
        with db:
            second = "dm-" + uuid4().hex
            self.assertTrue(m.reserve(db, ident, restored["version"], second, "two"))
        self.w.ack(dict(id=second, ok=False, uncertain=True), time.time(), _already_ticked=True)
        with self.assertRaisesRegex(ValueError, "receipt conflict"):
            self.w.ack(dict(receipt, id=second), time.time(), _already_ticked=True)
        self.assertIsNone(m.context(db, ident))
        self.assertEqual(m.get(db, ident)["replies"], 1)
        resident_reset.clear_history(self.root, ["notes"])
        for table in m.TABLES:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0], 0)

    def test_owner_selection_to_paired_readback(self):
        b=Bridge()
        self.w.s["paused"]=False
        self.w.dm_active=True
        b.world.device.live_observation=lambda: True
        self.w.device=b.world.device
        b.world=self.w
        self.w.device.update=lambda data,now,frame: None
        self.app.phone_ready=b
        def run():
            job=tiktok_dm.Sweep(self.app)
            job.run(tiktok_dm_android.Browser(self.app,job.check))
            self.assertFalse(self.app.dm_status.get("errors"),self.app.dm_status)
        def paint():
            original()
            self.app.screen_view,self.app.screen_at=b.screen_view,b.screen_at
            self.w.device.ui=b.ui
        original=b.paint
        b.paint=paint
        b.paint()
        with patch("resident_sleep.asleep",return_value=False),patch.object(self.w,"tick"), \
             patch.object(self.app,"display",b.display), \
             patch("brain.model_access",return_value=(nullcontext("replay-model"),{})), \
             patch("thought_budget.measure",return_value=(32768,2300)), \
             patch("brain._complete",return_value={"replies":["Saturday works!"]}) as model:
            self.request("list")
            run()
            rows=self.request("list")["conversations"]
            self.assertEqual(len(rows),3)
            self.assertFalse(any(row["enabled"] for row in rows))
            ident=rows[1]["id"]
            self.request("set",id=ident,enabled=True)
            run()
            model.assert_not_called()
            self.assertEqual(self.request("history",id=ident)["messages"],b.messages)
            self.assertFalse(tiktok_dm_android.thread_changed(self.w.device, self.app.dm_watched))
            b.messages.append(incoming("Is Saturday good?"))
            b.paint()
            self.assertTrue(tiktok_dm_android.thread_changed(self.w.device, self.app.dm_watched))
            run()
            model.assert_called_once()
            self.assertEqual(model.call_args.args[0]["messages"][-1],dict(role="user",content="Is Saturday good?"))
            receipt=self.request("history",id=ident)
            self.assertEqual(receipt["messages"][-1],outgoing("Saturday works!"))
            self.assertFalse(receipt["conversation"]["uncertain"])
            self.assertEqual(receipt["conversation"]["replies"],1)
            self.assertEqual(receipt["conversation"]["handle"],"@lee")
            run()
            model.assert_called_once()
            self.request("set",id=ident,enabled=False)
            b.messages.append(incoming("Don't answer"))
            run()
            self.assertEqual(self.request("history",id=ident)["messages"],receipt["messages"])
            self.assertFalse(self.w.db.in_transaction)
            self.assertTrue(self.w.db.execute("SELECT observed FROM tiktok_dm_sends").fetchone()[0])

    def test_asleep_owner_inbox_and_selection_then_first_awake_reply(self):
        """HTTP owner actions through real shortcuts, dispatcher, ACK and readback."""
        import brain
        b = Bridge()
        self.w.s["paused"] = False
        self.w.device = b.world.device
        b.world = self.w
        self.w.device.live_observation = lambda: True
        self.w.device.update = lambda data, now, frame: None
        self.app.phone_ready = b
        original = b.paint
        def paint():
            original()
            self.app.screen_view, self.app.screen_at = b.screen_view, b.screen_at
            self.w.device.ui = b.ui
        b.paint = paint
        b.paint()
        def sweep():
            # One iteration of the genuine shortcut scheduler, including its
            # sleep check. A queued owner read must start without Qwen.
            old = getattr(self.app, 'dm_worker', None)
            with patch.object(self.app.stop, "wait", side_effect=[False, True]):
                brain.shortcuts(self.app)
            current = self.app.dm_worker
            self.assertIsNot(old, current)
            current.join(5)
            self.assertFalse(current.is_alive())
            result = self.request("list")
            self.assertFalse(result["active"], result["status"])
            self.assertFalse(result["status"].get("errors"), result["status"])
            return result

        with patch("resident_sleep.asleep", return_value=True) as sleep, \
             patch.object(self.w, "tick"), patch.object(self.app, "display", b.display), \
             patch("tiktok_dm_qwen.replies", return_value=["Good morning"]) as qwen:
            self.w.s["paused"] = True
            self.assertTrue(self.request("scan")["active"])
            rows = sweep()
            self.assertTrue(self.w.s["paused"])
            self.assertEqual(len(rows["conversations"]), 3)
            self.assertTrue(rows["status"]["asleep"])
            self.assertTrue(rows["checkedAt"])
            self.assertEqual(rows["status"]["phase"], "Inbox checked")
            self.assertFalse(any(page == 'thread' for page, *_ in b.trace))
            ident = rows["conversations"][1]["id"]
            self.assertTrue(self.request("set", id=ident, enabled=True)["active"])
            current = sweep()
            self.assertTrue(current["conversations"][1]["initialized"])
            self.assertEqual(self.request("history", id=ident)["messages"], b.messages)
            b.messages.append(incoming("How are you?"))
            b.paint()
            # Refresh is read-only even when a thread has a new inbound.
            self.request("scan")
            sweep()
            self.assertFalse(tiktok_dm.admit(self.app))
            qwen.assert_not_called()
            self.assertFalse(any(v[1] in ('type', 'replace') for v in b.trace))
            self.assertEqual(self.w.db.execute('SELECT COUNT(*) FROM tiktok_dm_sends').fetchone()[0], 0)
            sleep.return_value = False
            self.assertFalse(tiktok_dm.admit(self.app))
            self.w.s["paused"] = False
            self.w.sleep_generation += 1
            self.app.thought_budget = object()
            sweep()
            self.assertEqual(qwen.call_args.args[1]["new"], [incoming("How are you?")])
            self.assertEqual(b.messages[-1], outgoing("Good morning"))
            sleep.return_value = True
            disabled = self.request("set", id=ident, enabled=False)
            self.assertFalse(disabled["conversations"][1]["enabled"])
            self.assertFalse(disabled["active"])
            self.assertEqual(self.request("history", id=ident)["messages"], b.messages)

    def test_sleeping_inbox_accepts_paired_usb_and_play_frames(self):
        b = Bridge()
        def publish(device, physical):
            state = dict(device=device, physical=physical, capturedAt=time.time(),
                         sensitive=False, view=b.screen_view, bridgeInstance=device, frameSequence=1)
            meta = json.dumps(state).encode()
            packet = len(meta).to_bytes(4, "big") + meta + b.jpeg
            with closing(http.client.HTTPConnection(*self.http.server_address, timeout=5)) as conn:
                conn.request("POST", "/api/handset", packet,
                             {"Authorization": "Bearer "+self.app.keys["phone"],
                              "Content-Type":"application/x-room-android"})
                reply = conn.getresponse()
                reply.read()
                return reply.status
        with patch("resident_sleep.asleep",return_value=True), \
             patch.object(self.w, "handset", return_value=dict(command=None)) as handset, \
             patch.object(self.app.owner_touch, "poll"),patch("sensenova_android.observe"):
            self.w.device.session_managed = False
            for dev, physical in (("physical", True), ("play", False)):
                self.assertEqual(publish(dev, physical), 200)
                self.assertEqual(handset.call_args.args[2], b.jpeg)
                self.assertEqual(self.app.screen_view, b.screen_view)
            self.assertEqual(publish("play", True), 409)
            self.assertEqual(publish("physical", False), 409)
            self.assertEqual(handset.call_count, 2)
