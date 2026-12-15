"""Managed controller admission, transaction isolation, and group durability."""
import asyncio
import json
import os
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, patch
import threading
import time
from biomerte.managed_execution import ManagedExecution

try:
    from biomerte.service_daemon import AuthorityDaemon, scope_digest
except ModuleNotFoundError as error:
    raise unittest.SkipTest("Controller daemon boundary tests require aiohttp") from error

from aiohttp import WSMsgType

from biomerte.app import Application, initialize
from biomerte.controller_authority import ControllerAuthority
from biomerte.identity import generate, fingerprint, sign
from biomerte.service_checkpoint import digest as checkpoint_digest
from biomerte.store import Fault

B = dict(service_id="site-controller",manifest_revision="revision",worker_id="mac",
         worker_incarnation="mac-1",boot_epoch="boot",grant_token="grant")


class ControllerDaemonTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.keys=tempfile.TemporaryDirectory()
        cls.key=os.path.join(cls.keys.name,"proxy.key")
        cls.public=generate(cls.key)
        cls.actor=fingerprint(cls.public)

    @classmethod
    def tearDownClass(cls):
        cls.keys.cleanup()

    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        conf=initialize(self.tmp.name,"controller-boundary")
        self.config=dict(authority_kind="controller",service_id=B["service_id"],
            authority_id=conf["node"],site=conf["site"],
            controller_aliases=["physical-pi","physical-mac"],
            operator_actors=[self.actor],operator_actor_aliases={self.actor:"admin"})
        self.app=Application(self.tmp.name,controller_runtime=self.config)
        self.addCleanup(self.close)
        self.authority=ControllerAuthority(self.app,self.config,B)
        self.app.stores["site"].execute(lambda tx: tx.put("peers",self.actor,
            dict(id=self.actor,key=self.public,enabled=True,scopes=[])))
        self.daemon=AuthorityDaemon.__new__(AuthorityDaemon)
        self.daemon.config=self.config
        self.daemon.binding=B
        self.daemon.app=self.app
        self.daemon.authority=self.authority
        self.daemon.lock = asyncio.Lock()
        self.daemon.event_lock = asyncio.Lock()
        self.daemon.execution = ManagedExecution(self.daemon)
        self.addAsyncCleanup(self.daemon.execution.close)
        self.daemon.execution.active_phase = True
        self.daemon.last_generation = 3
        self.daemon.require_effect = lambda: {"grant_generation": 3}
        self.current_phase = "active"
        async def phase():
            return {"phase": self.current_phase}
        self.daemon.phase = phase
        self.daemon.publish = AsyncMock(return_value={"checkpoint": "confirmed"})
        self.config.update(publish_debounce_s=.01, witness_wait_s=.15)

    def close(self):
        for store in self.app.stores.values():
            store.close()

    def message(self,key="boundary",request="request-1"):
        body=dict(site=self.config["site"],realm="site",controller="physical-pi",
            operation="knowledge.put",arguments={"key":key,"body":{"value":1}},id=request)
        envelope=dict(body,auth=dict(actor=self.actor,signature=sign(self.key,body)))
        return dict(type="call",id="rpc-1",binding=B,envelope=envelope)

    def document(self,key="boundary"):
        return self.app.stores["site"].execute(lambda tx: tx.get("documents",key),read_only=True)

    def test_managed_store_can_use_unmapped_full_durability_rollback_journal(self):
        with tempfile.TemporaryDirectory() as directory:
            identity = initialize(directory, "controller-rollback-journal")
            config = dict(self.config, authority_id=identity["node"],
                          site=identity["site"], site_rollback_journal=True)
            app = Application(directory, controller_runtime=config)
            try:
                site = app.stores["site"]
                local = app.stores["local"]
                with site.connection() as db:
                    self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "delete")
                    self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 2)
                    self.assertEqual(db.execute("PRAGMA mmap_size").fetchone()[0], 0)
                with local.connection() as db:
                    self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                authority = ControllerAuthority(app,config,B)
                site.execute(lambda tx:tx.put("documents","persistent",{"id":"persistent"}))
                snapshot = authority.snapshot()
                for shard in snapshot["shards"]:
                    self.assertIsInstance(authority.snapshot_chunk(shard["digest"]), bytes)
                self.assertFalse(os.path.exists(site.path+"-shm"))
            finally:
                for store in app.stores.values():
                    store.close()

    def test_scope_digest_preserves_physical_scope_and_binds_operator_mapping(self):
        physical=dict(service_id="physical",authority_id="id",site="site",
                      resources=["relay"],providers=["provider"],contracts=["relay:1"])
        self.assertEqual(scope_digest(physical),checkpoint_digest(physical))
        self.assertNotEqual(scope_digest(self.config),
            scope_digest(dict(self.config,controller_aliases=["different"])))
        self.assertNotEqual(scope_digest(self.config),
            scope_digest(dict(self.config,operator_actor_aliases={})))
        with self.assertRaises(ValueError):
            scope_digest(dict(self.config,authority_kind="unexpected"))

    def signed(self, operation, args=None, request=None):
        from uuid import uuid4
        key = request or uuid4().hex
        body = dict(site=self.app.site, realm="site", operation=operation, arguments=args or {}, id=key)
        return dict(type="call", id=key, binding=B, envelope=dict(body,
                    auth=dict(actor=self.actor, signature=sign(self.key, body))))

    async def start_publisher(self):
        task = asyncio.create_task(self.daemon.execution.publisher())
        async def stop():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.addAsyncCleanup(stop)
        return task

    async def test_degraded_snapshot_rechecks_every_signature_and_never_publishes(self):
        self.daemon.require_effect = lambda: (_ for _ in ()).throw(Fault("grant_expired", 503))
        good = self.signed("system.info")
        wrong = dict(good, envelope=dict(good["envelope"], auth=self.message()["envelope"]["auth"]))
        bad_binding = dict(good, binding=dict(B, grant_token="different"))
        responses = await asyncio.gather(*(self.daemon.dispatch(m) for m in
                                         (good, wrong, bad_binding, self.message())))
        self.assertEqual([r["status"] for r in responses], [200, 400, 409, 503])
        self.assertTrue(all("result" not in r for r in responses[1:]))
        self.daemon.publish.assert_not_awaited()

    async def test_preparation_check_rejects_unactivated_and_preparation_envelopes(self):
        self.daemon.execution.active_phase = False
        self.current_phase = "prepared"
        for m in (self.message(), self.signed("system.info")):
            self.assertEqual((await self.daemon.dispatch(m))["status"], 503)
        self.daemon.execution.active_phase = True
        self.assertEqual((await self.daemon.dispatch(dict(self.message(), preparation=True)))["status"], 503)
        self.assertIsNone(self.document())

    async def test_local_write_ack_precedes_witness_and_same_id_replays_once(self):
        await self.start_publisher()
        message = self.message()
        response = await self.daemon.dispatch(message)
        self.assertEqual(response["status"], 200)
        self.assertEqual(response["fence"], {"boot_epoch": B["boot_epoch"], "grant_generation": 3})
        self.assertIsNotNone(self.document())
        self.assertEqual((await self.daemon.dispatch(message))["result"], response["result"])
        self.assertEqual(len(self.document()["heads"]), 1)
        self.assertTrue(await self.daemon.execution.wait_for(self.daemon.execution.sequence))
        self.assertGreaterEqual(self.daemon.publish.await_count, 1)

    async def test_acquire_waits_for_one_shared_witness_and_same_resource_is_fifo(self):
        self.app.call("cap.define", {"name": "job", "inputs": {}, "outputs": {}}, "job")
        self.app.call("cap.offer", {"provider": "board", "contract": "job:1", "resource": "one", "capacity": 1}, "offer")
        self.app.call("cap.offer", {"provider": "board", "contract": "job:1", "resource": "two", "capacity": 1}, "offer2")
        messages = [self.signed("cap.acquire", {"contract": "job:1", "resource": resource,
                        "task": str(i), "enqueue": False}) for i, resource in enumerate(("one", "one", "two"))]
        entered, allow, both_waiting = asyncio.Event(), asyncio.Event(), asyncio.Event()
        async def publish():
            entered.set()
            await allow.wait()
        # Start the witness once both independent commits have reached it. A
        # slow filesystem can otherwise separate the two by an entire debounce.
        pending_sequences = set()
        wait_for_witness = self.daemon.execution.wait_for
        async def wait_for(sequence):
            pending_sequences.add(sequence)
            if len(pending_sequences) == 2:
                both_waiting.set()
            return await wait_for_witness(sequence)
        self.config["witness_wait_s"] = 2
        self.daemon.execution.wait_for = wait_for
        self.daemon.publish.side_effect = publish
        requests = [asyncio.create_task(self.daemon.dispatch(m)) for m in messages]
        await asyncio.wait_for(both_waiting.wait(), 2)
        await self.start_publisher()
        await asyncio.wait_for(entered.wait(), 2)
        self.assertFalse(requests[0].done())
        self.assertEqual((await requests[1])["status"], 409)
        self.assertEqual((await self.daemon.dispatch(self.signed("system.info")))["status"], 200)
        allow.set()
        results = await asyncio.gather(*requests)
        self.assertEqual([r["status"] for r in results], [200, 409, 200])
        self.assertTrue(all(results[i]["result"]["generation"] == 1 for i in (0, 2)))
        self.assertEqual(self.daemon.publish.await_count, 1)

    async def test_known_missing_byte_custody_returns_pending_without_waiting_for_timeout(self):
        from biomerte.checkpoint_archive import CustodyPending
        self.config.update(witness_wait_s=5, publish_debounce_s=0)
        self.daemon.publish.side_effect = CustodyPending()
        await self.start_publisher()
        msg = self.signed("cap.acquire", {"task": "sample", "contract": "core.echo:1"})
        reply = await asyncio.wait_for(self.daemon.dispatch(msg), 1)
        self.assertEqual((202, "durability_pending"), (reply["status"], reply["durability"]))
        replay = await asyncio.wait_for(self.daemon.dispatch(msg), .5)
        self.assertEqual((202, reply["result"]), (replay["status"], replay["result"]))
        self.assertEqual(0, self.daemon.execution.published)

    async def test_pending_witness_returns_committed_lease_original_id_and_recovery(self):
        self.config["witness_wait_s"] = .02
        msg = self.signed("cap.acquire", {"task": "sample", "contract": "core.echo:1"})
        first = await self.daemon.dispatch(msg)
        replay = await self.daemon.dispatch(msg)
        self.assertEqual((first["status"], first["durability"]), (202, "durability_pending"))
        self.assertEqual(replay["result"], first["result"])
        listing = await self.daemon.dispatch(self.signed("cap.lease.list"))
        self.assertEqual([l["id"] for l in listing["result"]], [first["result"]["id"]])
        await self.start_publisher()
        self.config["witness_wait_s"] = 1
        confirmed = await self.daemon.dispatch(msg)
        self.assertEqual((confirmed["status"], confirmed["result"]), (200, first["result"]))
        release = self.signed("cap.release", dict(lease=first["result"]["id"], generation=1))
        self.assertEqual((await self.daemon.dispatch(release))["result"]["generation"], 2)

    async def test_registration_ack_and_recovery_read_wait_for_witness(self):
        self.config["witness_wait_s"] = .025
        definition = dict(name="sensor.sample", inputs={}, outputs={})
        contract = "sensor.sample:1"
        self.app.call("cap.define", definition, "define-test-sensor", "site")
        scope = dict(provider=self.actor, resource="rover", service="vision")
        read = self.signed("cap.registrations", dict(scope, contracts=[contract]))
        unrelated = self.signed("cap.registrations", dict(scope, contracts=["sensor.other:1"]))

        async def witnessed(operation, arguments, state):
            message = self.signed(operation, arguments)
            for request in (message, message, read):
                pending = await self.daemon.dispatch(request)
                self.assertEqual(pending["status"], 503, pending)
                self.assertNotIn("result", pending)
            self.assertEqual((await self.daemon.dispatch(unrelated))["status"], 200)
            local = self.app.call("cap.registrations", read["envelope"]["arguments"],
                                  "inspect-local", "site")["registrations"][0]
            self.assertEqual(local["state"], state)
            task = await self.start_publisher()
            self.config["witness_wait_s"] = 1
            confirmed = await self.daemon.dispatch(message)
            self.assertEqual(confirmed["status"], 200, confirmed)
            self.assertEqual((await self.daemon.dispatch(read))["result"]["registrations"][0], local)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.config["witness_wait_s"] = .025
            return local, confirmed["result"]

        first, response = await witnessed("cap.offer", dict(scope, contract=contract), "ready")
        self.assertEqual(first["registration"], response["registration"])
        second, _ = await witnessed("cap.withdraw", dict(scope, registrations={
            contract:first["registration"]}), "offline")
        self.assertEqual(second["withdrawn_from"], first["registration"])
        entry = dict(definition=definition, offer=dict(contract=contract),
                     expected_registration=second["registration"])
        third, response = await witnessed("cap.publish", dict(scope, offers=[entry],
                                           publication_id="restart"), "ready")
        self.assertEqual(third["registration"], response["offers"][0]["registration"])
        self.assertEqual(third["published_by"], "restart")

    async def test_queued_write_rechecks_grant_and_commit_rolls_back_on_revocation(self):
        entered, proceed = threading.Event(), threading.Event()
        valid = True
        def fence():
            if not valid:
                raise Fault("grant_expired", 503)
        self.daemon.require_effect = fence
        store = self.app.stores["site"]
        def first():
            def transaction(tx):
                tx.put("test", "pending", 1)
                entered.set()
                proceed.wait(2)
            store.execute(transaction)
        active = asyncio.create_task(self.daemon.execution.write(None, first))
        await asyncio.to_thread(entered.wait, 1)
        queued = asyncio.create_task(self.daemon.dispatch(self.message()))
        valid = False
        proceed.set()
        with self.assertRaises(Fault):
            await active
        self.assertEqual((await queued)["status"], 503)
        self.assertIsNone(store.execute(lambda tx: tx.get("test", "pending"), read_only=True))
        self.assertIsNone(self.document())

    async def test_snapshot_upload_retains_exact_bytes_across_concurrent_mutation(self):
        await self.daemon.dispatch(self.message())
        root = self.authority.snapshot()
        shard = next(s for s in root["shards"] if s["kind"] == "documents")
        before = self.authority.snapshot_chunk(shard["digest"])
        self.app.stores["site"].execute(lambda tx: tx.put("documents", "boundary", {"replacement": True}))
        self.assertEqual(self.authority.snapshot_chunk(shard["digest"]), before)
        updated = self.authority.snapshot()
        self.assertNotEqual(root, updated)

    async def test_socket_bulkheads_and_disconnect_cancel_queue_while_writer_finishes(self):
        stop, queued, sent = object(), asyncio.Queue(), asyncio.Queue()
        class Socket:
            closed = False
            async def __aiter__(self):
                while True:
                    msg = await queued.get()
                    if msg is stop:
                        self.closed = True
                        return
                    yield types.SimpleNamespace(type=WSMsgType.TEXT, data=json.dumps(msg))
            async def send_json(self, value):
                await sent.put(value)
        entered, proceed = threading.Event(), threading.Event()
        original = self.authority.call
        def slow(envelope, preparing):
            if envelope["operation"] == "knowledge.put":
                entered.set()
                proceed.wait(3)
            return original(envelope, preparing)
        self.authority.call = slow
        self.config["admission_band_limits"] = {"general": 2}
        ws = Socket()
        task = asyncio.create_task(self.daemon.serve_controller_socket(ws))
        for i in range(3):
            m = self.message("key-" + str(i), "write-" + str(i))
            await queued.put(dict(m, id=str(i)))
        await queued.put(self.signed("system.info", request="diagnostic"))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 1))
            replies = [await asyncio.wait_for(sent.get(), 1) for _ in range(2)]
            self.assertEqual(sorted((r["id"], r["status"]) for r in replies),
                             [("2", 429), ("diagnostic", 200)])
            await queued.put(stop)
            await asyncio.wait_for(task, .5)
        finally:
            proceed.set()
        await self.daemon.execution.writer_task
        self.assertIsNotNone(self.document("key-0"))
        self.assertIsNone(self.document("key-1"))

    async def test_signed_status_returns_partial_without_disclosing_unpermitted_components(self):
        with patch("biomerte.app.cluster_status", side_effect=Fault("cluster unavailable", 503)):
            reply = await self.daemon.dispatch(self.signed("system.status"))
        self.assertEqual(reply["status"], 200)
        self.assertIn("controller", reply["result"])
        self.assertIn("progress", reply["result"])
        self.assertEqual(reply["result"]["errors"], {"cluster.status": "cluster unavailable"})
        self.assertNotIn("cluster", reply["result"])
        self.daemon.publish.assert_not_awaited()

    async def test_health_requires_registered_socket_and_active_local_phase(self):
        self.daemon.connected = True
        self.current_phase = "prepared"
        self.assertEqual((await self.daemon.health(None)).status, 503)
        self.current_phase = "active"
        self.assertEqual((await self.daemon.health(None)).status, 200)
        self.daemon.connected = False
        self.assertEqual((await self.daemon.health(None)).status, 503)

    async def test_pairing_only_begins_or_finishes_and_does_not_authorize_device(self):
        msg = dict(type="pair", id="pair", binding=B, operation="begin",
                   payload={"public_key": self.public, "label": "candidate"})
        self.assertEqual((await self.daemon.dispatch(msg))["type"], "pair_result")
        row = self.app.stores["site"].execute(lambda tx: tx.need("candidates", self.actor), read_only=True)
        self.assertEqual(row["state"], "pending")
        self.assertEqual((await self.daemon.dispatch(dict(msg, operation="approve")))["status"], 403)

    async def test_provider_poll_isolated_by_lease_generation_and_signature(self):
        scope = {"provider": "board", "resource": "resource", "contract": "job:1"}
        self.app.call("cap.define", {"name": "job", "inputs": {}, "outputs": {}}, "define")
        self.app.call("cap.offer", dict(scope, capacity=1), "offer")
        lease = self.app.call("cap.acquire", dict(task="one", resource="resource", contract="job:1"), "lease")
        args = dict(provider="board", lease=lease["id"], generation=lease["generation"])
        actual = await self.daemon.dispatch(self.signed("provider.poll", args))
        self.assertEqual([f["id"] for f in actual["result"]["fences"]], [lease["id"]])
        old = await self.daemon.dispatch(self.signed("provider.poll", dict(args, generation=99)))
        self.assertEqual(old["result"]["fences"], [])
        forged = self.signed("provider.poll", args)
        forged["envelope"]["arguments"]["lease"] = "other"
        self.assertEqual((await self.daemon.dispatch(forged))["status"], 400)
        demand = dict(type="capability_demand", id="probe", scope=scope, binding=B)
        self.assertEqual((await self.daemon.dispatch(demand))["result"]["lease"]["id"], lease["id"])
        self.assertEqual((await self.daemon.dispatch(dict(demand, preparation=True)))["status"], 503)

    async def test_signed_stream_inspection_rechecks_grant_authority_and_consumers(self):
        self.app.config.update(stream_router_secret="x" * 64, stream_gateway_url="wss://router.test/stream")
        def call(op, **kw):
            return self.app.call(op, kw, request_id=op)
        call("cap.define", name="device.outputs", inputs={}, outputs={})
        scope = dict(contract="device.outputs:1", resource="car.socket")
        call("cap.offer", **scope, provider="car", configuration={"lease_class": "persistent",
             "stream": {"enabled": True, "direction": "bidirectional", "delivery": "ordered"}})
        lease = call("cap.acquire", **scope, task="console")
        call("cap.fenced", provider="car", lease=lease["id"], generation=lease["generation"])
        descriptor = call("stream.open", lease=lease["id"])
        req = self.signed("stream.inspect", {"session": descriptor["id"]})
        self.assertEqual((await self.daemon.dispatch(req))["result"]["consumers"], [lease["id"]])
        probe = dict(type="inspect", id="inspect", session=descriptor["id"], binding=B,
                     authority=self.app.node)
        self.assertEqual((await self.daemon.dispatch(probe))["grant"]["generation"], lease["generation"])
        self.assertEqual((await self.daemon.dispatch(dict(probe, authority="other")))["status"], 403)
        forged = dict(req, envelope=dict(req["envelope"], auth=self.message()["envelope"]["auth"]))
        self.assertEqual((await self.daemon.dispatch(forged))["status"], 400)
        call("cap.release", lease=lease["id"])
        self.assertGreaterEqual((await self.daemon.dispatch(req))["status"], 400)

    async def test_drive_poll_retries_held_grant_but_observes_release(self):
        from uuid import uuid4
        def call(op, **args):
            return self.app.call(op, args, uuid4().hex)
        self.app.config.update(stream_router_secret="x" * 64, stream_gateway_url="wss://router.test/stream")
        self.config["witness_wait_s"] = .015
        scope = dict(contract="device.outputs.stream:1", resource="drive")
        call("cap.define", name="device.outputs.stream", inputs={}, outputs={})
        call("cap.offer", provider="board", capacity=2, **scope,
             configuration={"lease_class": "persistent", "stream": {"enabled": True}})
        lease = call("cap.acquire", task="dashboard", **scope)
        call("cap.fenced", provider="board", lease=lease["id"], generation=lease["generation"])
        session = call("stream.open", lease=lease["id"])["id"]
        poll = self.signed("provider.poll", dict(provider="board", limit=1))
        self.assertEqual((await self.daemon.dispatch(poll))["result"]["streams"][0]["id"], session)
        joining = await self.daemon.dispatch(self.signed("cap.acquire", dict(task="guest", **scope)))
        self.assertEqual(joining["status"], 202)
        self.assertEqual((await self.daemon.dispatch(poll))["status"], 503)
        self.config["witness_wait_s"] = .5
        publisher = await self.start_publisher()
        execution = self.daemon.execution
        self.assertTrue(await execution.wait_for(execution.sequence))
        self.assertEqual((await self.daemon.dispatch(poll))["result"]["streams"][0]["id"], session)
        call("stream.close", session=session, lease=lease["id"])
        self.assertEqual((await self.daemon.dispatch(poll))["result"]["streams"][0]["id"], session)
        call("stream.close", session=session, lease=joining["result"]["id"])
        self.assertEqual((await self.daemon.dispatch(poll))["result"]["streams"], [])
        publisher.cancel()
        await asyncio.gather(publisher, return_exceptions=True)

    async def test_stream_handouts_ignore_unrelated_sensor_fence_on_same_robot(self):
        from uuid import uuid4
        def call(op, **args):
            return self.app.call(op, args, uuid4().hex)
        self.app.config.update(stream_router_secret="x" * 64, stream_gateway_url="wss://router.test/stream")
        self.config["witness_wait_s"] = .015
        for contract in ("camera", "sensor"):
            call("cap.define", name=contract, inputs={}, outputs={})
            call("cap.offer", contract=contract + ":1", provider="board", resource="robot", capacity=2,
                 configuration={"lease_class": "persistent", "stream": {"enabled": contract == "camera"}})
        camera_scope = dict(contract="camera:1", resource="robot")
        camera = call("cap.acquire", task="dashboard", **camera_scope)
        call("cap.fenced", provider="board", lease=camera["id"], generation=camera["generation"])
        member = call("cap.acquire", task="dashboard-2", **camera_scope)
        stream = call("stream.open", lease=member["id"])
        session = stream["id"]
        attach = self.signed("stream.attach", dict(session=session, role="server", lease=member["id"]))
        resume = self.signed("stream.resume", dict(task="dashboard-2", **camera_scope))
        inspect = dict(type="inspect", id="inspect", session=session, binding=B, authority=self.app.node)
        poll = self.signed("provider.poll", dict(provider="board"))
        scoped_poll = self.signed("provider.poll", dict(provider="board", lease=camera["id"],
                                                        generation=camera["generation"]))
        pending = await self.daemon.dispatch(self.signed("cap.acquire", dict(task="sensor-task",
                                                       contract="sensor:1", resource="robot")))
        self.assertEqual(pending["status"], 202)
        self.assertNotEqual(camera["guard"], pending["result"]["guard"])
        for request in (attach, resume, inspect, self.signed("stream.inspect", dict(session=session))):
            reply = await self.daemon.dispatch(request)
            self.assertEqual(reply["status"], 200, request.get("type"))
            grant = reply.get("result") or reply["grant"]
            self.assertEqual((grant["id"], grant["generation"], grant["epoch"]),
                             (session, camera["generation"], stream["epoch"]))
        for request in (poll, scoped_poll):
            self.assertEqual([s["id"] for s in (await self.daemon.dispatch(request))["result"]["streams"]], [session])

        # A new subscriber modifies this stream's authoritative consumer set.
        joining = await self.daemon.dispatch(self.signed("cap.acquire", dict(task="another", **camera_scope)))
        self.assertEqual(joining["status"], 202)
        self.assertEqual((await self.daemon.dispatch(attach))["status"], 503)
        self.assertEqual((await self.daemon.dispatch(inspect))["status"], 503)
        self.assertEqual((await self.daemon.dispatch(poll))["result"]["streams"], [])
        self.config["witness_wait_s"] = .5
        publisher = await self.start_publisher()
        execution = self.daemon.execution
        self.assertTrue(await execution.wait_for(execution.sequence))
        self.assertIn(joining["result"]["id"], (await self.daemon.dispatch(inspect))["grant"]["consumers"])
        self.assertEqual((await self.daemon.dispatch(attach))["status"], 200)
        publisher.cancel()
        await asyncio.gather(publisher, return_exceptions=True)

        # A pending change to the original signing peer blocks its credential.
        # Revoke the grant while that attachment is waiting for its checkpoint.
        change = self.signed("peer.trust", dict(public_key=self.public, label="console", scopes=[]))
        self.assertEqual((await self.daemon.dispatch(change))["status"], 200)
        waiting = asyncio.Event()
        wait = execution.wait_for
        async def observe_wait(version):
            waiting.set()
            return await wait(version)
        with patch.object(execution, "wait_for", observe_wait):
            retry = asyncio.create_task(self.daemon.dispatch(attach))
            await asyncio.wait_for(waiting.wait(), 1)
            self.assertEqual((await self.daemon.dispatch(self.signed("stream.revoke", dict(session=session))))["status"], 200)
            await self.start_publisher()
            self.assertEqual((await retry)["status"], 409)

    async def test_queued_deadline_does_not_interrupt_running_commit(self):
        active, release = threading.Event(), threading.Event()
        def slow():
            active.set()
            release.wait(2)
            return self.authority.call(self.message()["envelope"], False)
        first = asyncio.create_task(self.daemon.execution.write(None, slow))
        await asyncio.to_thread(active.wait, 1)
        second = asyncio.create_task(self.daemon.dispatch(self.message("expired", "2"),
                                      deadline=time.monotonic() + .01))
        await asyncio.sleep(.03)
        release.set()
        await first
        self.assertEqual((await second)["status"], 503)
        self.assertIsNone(self.document("expired"))
        self.assertIsNotNone(self.document())

    async def test_result_poll_reads_current_state_and_refuses_retired_results(self):
        action = dict(id="action", provider="board", lease="active-lease", state="claimed")
        def put(row):
            self.app.stores["site"].execute(lambda tx: tx.put("actions", "action", row))
        put(action)
        message = self.signed("cap.status", dict(operation="action"))
        async with self.daemon.lock:
            self.assertEqual((await self.daemon.dispatch(message))["result"]["state"], "claimed")
            put(dict(action, state="succeeded", result={"v": 7}))
            self.assertEqual((await self.daemon.dispatch(message))["result"]["result"], {"v": 7})
            put(dict(action, state="succeeded", result_expired=True))
            self.assertEqual((await self.daemon.dispatch(message))["status"], 410)

    async def test_executor_result_and_status_cannot_acknowledge_an_unwitnessed_completion(self):
        from uuid import uuid4
        def call(op, **args):
            return self.app.call(op, args, uuid4().hex)

        call("cap.define", name="docker.cli", inputs={}, outputs={"exit_code": "int"})
        call("cap.offer", contract="docker.cli:1", resource="pi", provider="docker")
        lease = call("cap.acquire", contract="docker.cli:1", resource="pi", task="test")
        call("cap.fenced", provider="docker", lease=lease["id"], generation=lease["generation"])
        call("cap.invoke", operation="ps", inputs={}, lease=lease["id"], release_after_result=False)
        call("provider.claim", provider="docker", operation="ps", generation=lease["generation"])
        message = self.signed("provider.result", dict(provider="docker", operation="ps",
            state="succeeded", generation=lease["generation"], result={"exit_code": 0}))
        self.config["witness_wait_s"] = .025
        for pending in (message, self.signed("cap.status", dict(operation="ps")),
                        self.signed("cap.status", dict(operation="ps", recovery=True)), message):
            reply = await self.daemon.dispatch(pending)
            self.assertEqual(reply["status"], 503, reply)
            self.assertNotIn("result", reply)
        await self.start_publisher()
        self.assertTrue(await self.daemon.execution.wait_for(self.daemon.execution.sequence))
        for confirmed in (message, self.signed("cap.status", dict(operation="ps"))):
            reply = await self.daemon.dispatch(confirmed)
            self.assertEqual(reply["status"], 200, reply)
            self.assertEqual(reply["result"]["result"], {"exit_code": 0})

    async def test_claim_handout_restores_claimed_action_and_accepts_exact_finished_result(self):
        from biomerte.service_daemon import restore_state
        from biomerte.store import digest
        from uuid import uuid4
        def call(op, **args):
            return self.app.call(op, args, uuid4().hex)
        call('cap.define', name='host.terminal.run', inputs={}, outputs={'exit_code':'int'})
        call('cap.offer', contract='host.terminal.run:1', provider='worker', resource='mac',
             configuration={'execution_custody':True})
        lease = call('cap.acquire', task='uptime', contract='host.terminal.run:1', resource='mac')
        call('cap.fenced', provider='worker', lease=lease['id'], generation=lease['generation'])
        call('cap.invoke', lease=lease['id'], operation='uptime', inputs={})
        args = dict(provider='worker', operation='uptime', generation=lease['generation'])
        claim = self.signed('provider.claim', args)
        self.config['witness_wait_s'] = .025
        for pending in (claim, claim, self.signed('provider.claim', args)):
            reply = await self.daemon.dispatch(pending)
            self.assertEqual(503, reply['status'], reply)
            self.assertNotIn('result', reply)
        captured = {}
        async def publish():
            captured['state'] = self.authority.snapshot()
            captured['blocks'] = {entry['digest']:self.authority.snapshot_chunk(entry['digest'])
                                  for entry in captured['state']['shards']}
        self.daemon.publish = publish
        await self.start_publisher()
        self.assertTrue(await self.daemon.execution.wait_for(self.daemon.execution.sequence))
        reply = await self.daemon.dispatch(claim)
        self.assertEqual((200,'claimed'), (reply['status'], reply['result']['state']))
        with tempfile.TemporaryDirectory() as directory:
            restore_state(directory, self.tmp.name, {'payload':{'state':captured['state']}},
                          self.config, captured['blocks'].__getitem__)
            restored = Application(directory, controller_runtime=self.config)
            try:
                signature = digest(['host.terminal.run:1', {}, 'mac', lease['generation'], lease['id']])
                restored.call('provider.custody', dict(args, observation={'signature':signature, 'state':'finished'}), 'finished')
                result = restored.call('provider.result', dict(args, state='succeeded', result={'exit_code':0}), 'done')
                self.assertEqual(('succeeded', {'exit_code':0}), (result['state'],result['result']))
            finally:
                for store in restored.stores.values():
                    store.close()

    async def test_witnessed_replay_rejects_different_args_under_same_request_id(self):
        await self.start_publisher()
        original = self.signed("cap.submit", {"operation": "echo", "contract": "core.echo:1",
                              "inputs": {"value": 8}}, request="same")
        first = await self.daemon.dispatch(original)
        self.assertEqual(first["status"], 200)
        self.assertEqual((await self.daemon.dispatch(original))["result"], first["result"])
        altered = self.signed("cap.submit", dict(original["envelope"]["arguments"],
                              inputs={"value": 7}), request="same")
        self.assertEqual((await self.daemon.dispatch(altered))["status"], 409)
        self.assertEqual(self.daemon.publish.await_count, 1)

    async def test_lease_listing_only_returns_the_signed_actor(self):
        from biomerte.api import Context
        from biomerte.providers import owned_leases
        def insert(tx):
            for owner in ("one", "two"):
                tx.put("leases", owner, dict(id=owner, state="fencing", owner=owner))
        self.app.stores["site"].execute(insert)
        rows = self.app.stores["site"].execute(lambda tx: owned_leases(tx, Context(self.app, "one")),
                                               read_only=True)
        self.assertEqual([l["id"] for l in rows], ["one"])

    async def test_pending_grant_does_not_block_another_robot_on_the_same_provider(self):
        from uuid import uuid4
        def call(op, **args):
            return self.app.call(op, args, uuid4().hex)
        call("cap.define", name="job", inputs={}, outputs={})
        for resource in ("rover", "spider"):
            call("cap.offer", provider="board", resource=resource, contract="job:1", capacity=1)
        rover = call("cap.acquire", task="work1", contract="job:1", resource="rover")
        call("cap.fenced", provider="board", lease=rover["id"], generation=rover["generation"])
        call("cap.invoke", lease=rover["id"], operation="rover-job", inputs={})
        call("provider.claim", provider="board", operation="rover-job", generation=rover["generation"])
        self.config["witness_wait_s"] = .01
        pending = await self.daemon.dispatch(self.signed("cap.acquire", dict(task="work2",
                                                   contract="job:1", resource="spider")))
        self.assertEqual(pending["status"], 202)
        poll = await self.daemon.dispatch(self.signed("provider.poll", dict(provider="board")))
        self.assertEqual(poll["status"], 200)
        self.assertEqual([a["id"] for a in poll["result"]["actions"]], ["rover-job"])
        self.assertEqual(poll["result"]["fences"], [])
        claim = await self.daemon.dispatch(self.signed("provider.claim", dict(provider="board",
                                          operation="rover-job", generation=rover["generation"])))
        self.assertEqual(claim["status"], 200)
        self.assertEqual(claim["result"]["state"], "claimed")
        await self.start_publisher()
        await asyncio.wait_for(self.daemon.execution.wait_for(self.daemon.execution.sequence), 1)
        for _ in range(10):
            poll = await self.daemon.dispatch(self.signed("provider.poll", dict(provider="board")))
            if poll["result"]["fences"]:
                break
        self.assertEqual([f["id"] for f in poll["result"]["fences"]], [pending["result"]["id"]])

    async def test_sibling_slot_does_not_hide_witnessed_action_or_its_claim(self):
        from uuid import uuid4
        def call(op, **args):
            return self.app.call(op, args, uuid4().hex)
        call('cap.define', name='job', inputs={}, outputs={})
        call('cap.offer', provider='board', resource='robot', contract='job:1', capacity=2)
        lease = call('cap.acquire', task='first', resource='robot', contract='job:1')
        call('cap.fenced', provider='board', lease=lease['id'], generation=lease['generation'])
        call('cap.invoke', lease=lease['id'], operation='working-job', inputs={})
        args = dict(provider='board', operation='working-job', generation=lease['generation'])
        claim = self.signed('provider.claim', args)
        publisher = await self.start_publisher()
        self.assertEqual(200, (await self.daemon.dispatch(claim))['status'])
        publisher.cancel()
        await asyncio.gather(publisher, return_exceptions=True)
        self.config['witness_wait_s'] = .02
        other = await self.daemon.dispatch(self.signed('cap.acquire', dict(
            task='second', resource='robot', contract='job:1')))
        self.assertEqual(202, other['status'])
        poll = await self.daemon.dispatch(self.signed('provider.poll', dict(provider='board')))
        self.assertEqual([], poll['result']['fences'])
        self.assertEqual(['working-job'], [a['id'] for a in poll['result']['actions']])
        self.assertEqual(200, (await self.daemon.dispatch(claim))['status'])

    async def test_poll_exposes_witnessed_fence_while_another_slot_is_publishing(self):
        self.app.call("cap.define", dict(name="job", inputs={}, outputs={}), "define-job")
        self.app.call("cap.offer", dict(contract="job:1", provider="board", resource="robot", capacity=2), "offer-job")
        self.config["witness_wait_s"] = .05
        first = self.signed("cap.acquire", dict(task="first", contract="job:1", resource="robot"))
        second = self.signed("cap.acquire", dict(task="second", contract="job:1", resource="robot"))
        publisher = await self.start_publisher()
        grant = await self.daemon.dispatch(first)
        self.assertEqual(grant["status"], 200)
        publisher.cancel()
        await asyncio.gather(publisher, return_exceptions=True)
        other = await self.daemon.dispatch(second)
        self.assertEqual(other["status"], 202)
        poll = await self.daemon.dispatch(self.signed("provider.poll", dict(provider="board")))
        self.assertEqual([f["id"] for f in poll["result"]["fences"]], [grant["result"]["id"]])

    async def test_aliased_operators_only_list_their_own_signatures(self):
        from biomerte.api import Context
        from biomerte.providers import owned_leases
        store = self.app.stores["site"]
        ctx = Context(self.app, "admin")
        ctx.authenticated_actor = "actor-one"
        def insert(tx):
            for actor in ("actor-one", "actor-two"):
                tx.put("leases", actor, dict(id=actor, owner="admin", authenticated_owner=actor,
                                              generation=1, state="fencing"))
                old = "old-" + actor
                lease = dict(id=old, owner="admin", generation=3, state="bound")
                tx.put("leases", old, lease)
                tx.put("_receipt", old, dict(operation="cap.acquire", result=lease, authenticated_actor=actor))
        store.execute(insert)
        self.assertEqual({row["id"] for row in store.execute(lambda tx: owned_leases(tx, ctx), read_only=True)},
                          {"actor-one", "old-actor-one"})


if __name__ == "__main__":
    unittest.main()
