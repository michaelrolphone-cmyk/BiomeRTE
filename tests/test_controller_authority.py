"""Controller ownership, exact signatures, complete state and incremental snapshots."""
import asyncio
import copy
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from biomerte.app import Application, initialize
from biomerte.api import Context, command
from biomerte import assistant_support, authorization, providers
from biomerte.controller_authority import ControllerAuthority
from biomerte.checkpoint_chunks import describe_shard
from biomerte.identity import generate, fingerprint, sign
from biomerte.service_checkpoint import canonical
from biomerte.store import Fault, digest

B = dict(service_id="site-controller", manifest_revision="r1", worker_id="mac",
         worker_incarnation="mac-1", boot_epoch="epoch-1", grant_token="grant-1")


class ControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.keys = tempfile.TemporaryDirectory()
        cls.proxy_key = os.path.join(cls.keys.name, "proxy.key")
        cls.proxy_public = generate(cls.proxy_key)
        cls.proxy = fingerprint(cls.proxy_public)
        cls.peer_key = os.path.join(cls.keys.name, "peer.key")
        cls.peer_public = generate(cls.peer_key)
        cls.peer = fingerprint(cls.peer_public)

    @classmethod
    def tearDownClass(cls):
        cls.keys.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.node = initialize(self.tmp.name, "controller-test")
        self.config = dict(authority_kind="controller", service_id=B["service_id"],
            authority_id=self.node["node"], site=self.node["site"],
            controller_aliases=["physical-pi", "physical-mac"],
            operator_actors=[self.proxy], operator_actor_aliases={self.proxy: "admin"})
        self.marker("managed-authority")
        self.app = Application(self.tmp.name, controller_runtime=self.config)
        self.addCleanup(self.close_app, self.app)
        self.authority = ControllerAuthority(self.app, self.config, B)
        self.app.stores["site"].execute(lambda tx: [
            tx.put("peers", self.proxy, dict(id=self.proxy, key=self.proxy_public,
                   enabled=True, scopes=["controller.operator"])),
            tx.put("peers", self.peer, dict(id=self.peer, key=self.peer_public,
                   enabled=True, scopes=["system.info","knowledge.get"]))])

    @staticmethod
    def close_app(app):
        for store in app.stores.values():
            store.close()

    def marker(self, mode):
        value = dict(format=1, mode=mode, site=self.node["site"], service_id=B["service_id"],
                     authority_id=self.node["node"], controller_aliases=["physical-pi","physical-mac"])
        if mode == "frozen-source":
            value.update(source_node=self.node["node"], migration_id="migration-1", source_digest="a"*64)
        with open(os.path.join(self.tmp.name, "controller-authority.json"), "w") as stream:
            json.dump(value, stream)
        return value

    def envelope(self, operation, arguments=None, request="request-1", controller="physical-pi", peer=False):
        value = dict(site=self.node["site"], realm="site", operation=operation,
                     arguments=arguments or {}, id=request)
        if controller is not None:
            value["controller"] = controller
        key, actor = (self.peer_key, self.peer) if peer else (self.proxy_key, self.proxy)
        return dict(value, auth=dict(actor=actor, signature=sign(key, value)))

    def call(self, operation, arguments=None, request="request-1", **kwargs):
        return self.authority.call(self.envelope(operation, arguments, request, **kwargs), False)

    def records(self):
        state = self.authority.snapshot()
        rows = []
        for shard in state["shards"]:
            raw = self.authority.snapshot_chunk(shard["digest"])
            self.assertEqual(hashlib.sha256(raw).hexdigest(), shard["digest"])
            self.assertEqual(len(raw), shard["bytes"])
            rows.extend(json.loads(raw))
        return {(kind, key): value for kind, key, value in rows}

    def test_status_read_group_checks_every_signature_and_uses_one_committed_snapshot(self):
        def update(state):
            self.app.stores['site'].execute(lambda tx: tx.put('actions', 'vision',
                dict(id='vision', provider='builtin', state=state, result={})))
        update('running')
        def status(request, **kwargs):
            return self.envelope('cap.status', {'operation': 'vision'}, request, **kwargs)
        first, second, forged = status('first'), status('second'), status('signed')
        forged['id'] = 'tampered'
        different_controller = status('other-address', controller='physical-mac')
        denied_peer = status('other-actor', peer=True)
        with self.assertRaises(Fault) as original_error:
            self.authority.call(forged, False)
        def read_then_commit(tx, ctx, name, args, request_id):
            result = command(tx, ctx, name, args, request_id)
            if request_id == 'first':
                # The writer commits on a different SQLite connection before
                # the second authorization and the differently addressed lookup.
                with ThreadPoolExecutor(max_workers=1) as writer:
                    writer.submit(update, 'succeeded').result(timeout=5)
            return result
        with patch('biomerte.app.command', side_effect=read_then_commit) as execute:
            replies = self.authority.call_status_group([first, forged, denied_peer, second, different_controller])
        self.assertEqual([replies[n]['state'] for n in (0, 3, 4)], ['running'] * 3)
        self.assertEqual([replies[n].status for n in (1, 2)], [original_error.exception.status, 403])
        self.assertEqual(execute.call_count, 2)
        self.assertEqual(self.authority.call_status_group([first, second])[0]['state'], 'succeeded')
        write = self.envelope('knowledge.put', dict(key='forbidden', body={'value': 1}), 'write')
        self.assertIsInstance(self.authority.call_status_group([first, write])[1], Fault)
        self.assertIsNone(self.app.stores['site'].execute(lambda tx: tx.get('documents', 'forbidden'), read_only=True))
        def revoke(tx):
            tx.put('peers', self.proxy, dict(tx.need('peers', self.proxy), enabled=False))
        self.app.stores['site'].execute(revoke)
        self.assertEqual([r.status for r in self.authority.call_status_group([first, second])], [403, 403])

    def test_checkpoint_dirty_check_observes_canonical_writes(self):
        self.authority.snapshot()
        self.assertFalse(self.authority.checkpoint_is_dirty())
        self.call("knowledge.put", dict(key="checkpoint-dirty", body={"value": 1}))
        self.assertTrue(self.authority.checkpoint_is_dirty())
        self.authority.snapshot()
        self.assertFalse(self.authority.checkpoint_is_dirty())

    def test_restored_supervised_offer_requires_recent_contact_from_its_signed_provider(self):
        contract, resource = "host.terminal.run:1", "terminal.test"
        def seed(tx):
            peer = tx.need("peers", self.peer)
            tx.put("peers", self.peer, dict(peer, scopes=["provider.poll", "cap.offer", "cap.fenced", "provider.claim", "provider.result",
                "resource:" + resource, "offer:" + contract]))
            ctx = Context(self.app)
            providers.define(tx, ctx, "host.terminal.run", {}, {})
            providers.offer(tx, ctx, self.peer, contract, resource, "ready", "terminal",
                {"execution_custody": True, "heartbeat_interval_seconds": 2,
                 "missed_heartbeats_limit": 3})
            providers.offer(tx, ctx, "delegated-worker", contract, "terminal.delegated",
                            "ready", "terminal", {"execution_custody": True})
        self.app.stores["site"].execute(seed)

        def catalog():
            view = self.call("cap.discover", {"contract": contract})
            return {o["resource"]: o["state"] for o in view["offers"]}

        def reserve(task, request=None):
            return self.call("cap.acquire", dict(contract=contract, resource=resource, task=task), request or task)

        with patch("biomerte.providers.time.monotonic", return_value=100) as clock:
            self.assertEqual(catalog(), {resource: "offline", "terminal.delegated": "ready"})
            self.assertEqual(reserve("waiting")["state"], "queued")
            self.call("provider.poll", {"provider": self.peer}, "operator-reads-inbox")
            forged = self.envelope("provider.poll", {"provider": self.peer}, "wrong", peer=True)
            forged["id"] = "modified"
            with self.assertRaises(Fault):
                self.authority.call(forged, False)
            self.assertEqual(catalog()[resource], "offline")
            self.call("provider.poll", {"provider": self.peer}, "own-poll", peer=True)
            self.assertEqual(catalog()[resource], "ready")
            held = reserve("waiting", "refresh-after-contact")
            self.assertEqual(held["state"], "fencing")
            fence = dict(lease=held["id"], generation=held["generation"], provider=self.peer)
            self.call("cap.fenced", fence, "fence", peer=True)
            invocation = dict(lease=held["id"], inputs={}, operation="original-work")
            self.call("cap.invoke", invocation, "original-invoke")
            job = dict(provider=self.peer, generation=held["generation"], operation="original-work")
            self.call("provider.claim", job, "claim", peer=True)
            self.call("provider.result", dict(job, state="uncertain", result={}), "uncertain", peer=True)
            clock.return_value = 107
            self.assertEqual(catalog()[resource], "offline")
            self.assertEqual(reserve("another")["state"], "queued")
            with self.assertRaises(Fault):
                self.call("cap.invoke", dict(invocation, operation="new-work"), "new-invoke")
            original = self.call("cap.status", {"operation": "original-work"})
            self.assertEqual((original["state"], original["lease"]), ("uncertain", held["id"]))
            retained = self.call("cap.leases", {"task": "waiting"})[0]
            self.assertEqual((retained["id"], retained["generation"], retained["state"]),
                             (held["id"], held["generation"], "bound"))
            self.call("provider.poll", {"provider": self.peer}, "reconnected", peer=True)
            self.assertEqual(catalog()[resource], "ready")

    def test_contact_from_one_resource_cannot_reopen_a_withdrawn_or_unrelated_offer(self):
        contract = "docker.cli:1"
        def seed(tx):
            ctx = Context(self.app)
            providers.define(tx, ctx, "docker.cli", {}, {})
            peer = tx.need("peers", self.peer)
            tx.put("peers", self.peer, dict(peer, scopes=["provider.poll", "cap.offer",
                "offer:" + contract, "resource:first", "resource:second"]))
            for resource in ("first", "second"):
                providers.offer(tx, ctx, self.peer, contract, resource, "ready", "docker",
                                {"execution_custody": True})
        self.app.stores["site"].execute(seed)

        def states():
            return {o["resource"]: o["state"] for o in self.call("cap.discover",
                                                                {"contract": contract})["offers"]}
        publish = dict(provider=self.peer, resource="first", contract=contract, service="docker")
        old = self.call("cap.offer", publish, "own-register", peer=True)
        self.assertEqual(states(), {"first": "ready", "second": "offline"})

        self.app.provider_contacts.clear()
        entry = dict(definition=dict(name="docker.cli", inputs={}, outputs={}),
                     offer=dict(contract=contract), expected_registration=old["registration"])
        batch = dict(provider=self.peer, resource="first", service="docker", offers=[entry])
        self.assertEqual(self.call("cap.publish", batch, "admin-batch")["offers"][0]["status"], "unchanged")
        stale = dict(batch, offers=[dict(entry, expected_registration="0" * 32)])
        self.assertEqual(self.call("cap.publish", stale, "stale-batch", peer=True)["offers"][0]["status"], "superseded")
        self.assertEqual(states(), {"first": "offline", "second": "offline"})
        self.assertEqual(self.call("cap.publish", batch, "worker-batch", peer=True)["offers"][0]["status"], "unchanged")
        self.assertEqual(states(), {"first": "ready", "second": "offline"})

        lease = self.call("cap.acquire", dict(contract=contract, task="runner", resource="first"))
        self.app.provider_contacts.clear()  # A replacement controller has a new local observation set.
        pending = dict(provider=self.peer, lease=lease["id"], generation=lease["generation"])
        self.call("provider.poll", dict(pending, generation=pending["generation"]+1), "wrong-generation", peer=True)
        self.assertEqual(states(), {"first": "offline", "second": "offline"})
        self.call("provider.poll", pending, "exact-lease-inbox", peer=True)
        self.assertEqual(states(), {"first": "ready", "second": "offline"})
        self.call("cap.withdraw", dict(provider=self.peer, resource="first", service="docker",
                                      registrations={contract: old["registration"]}), "withdraw", peer=True)
        self.call("provider.poll", {"provider": self.peer}, "general-inbox", peer=True)
        self.assertEqual(states(), {"first": "offline", "second": "ready"})

    def test_signed_alias_preserves_original_signature(self):
        result = self.call("system.info")
        self.assertEqual(result["node"], self.node["node"])
        changed = self.envelope("system.info")
        changed["controller"] = "physical-mac"
        with self.assertRaises(Fault):
            self.authority.call(changed, False)
        with self.assertRaises(Fault):
            self.call("system.info", controller="unrelated")
        with self.assertRaises(Fault):
            self.app.call("system.info", realm="local", controller="physical-pi")

    def test_operator_mapping_replays_existing_admin_receipt_and_keeps_signer(self):
        args = dict(key="receipt-test", body={"value": 1})
        original = self.app.call("knowledge.put", args, "prior-native-admin")
        repeated = self.call("knowledge.put", args, "prior-native-admin")
        self.assertEqual(original, repeated)
        self.call("knowledge.put", dict(key="second", body=2), "proxy-new")
        receipt = self.app.stores["site"].execute(
            lambda tx: tx.need("_receipt", digest(["admin","proxy-new"])), read_only=True)
        self.assertEqual(receipt["authenticated_actor"], self.proxy)
        with self.assertRaises(Fault):
            self.call("knowledge.put", args, "unlisted", peer=True)

    def test_disabled_operator_key_is_not_elevated(self):
        def revoke(tx):
            peer = tx.need("peers", self.proxy)
            peer["enabled"] = False
            tx.put("peers", self.proxy, peer)
        self.app.stores["site"].execute(revoke)
        with self.assertRaises(Fault):
            self.call("system.info")

    def test_capability_demand_tracks_exact_exclusive_lease_without_touching_it(self):
        self.call("cap.define", dict(name="workspace.fixture", inputs={}, outputs={}), "demand-define")
        scope = dict(provider="fixture-worker", resource="fixture-slot", contract="workspace.fixture:1")
        self.call("cap.offer", dict(scope, capacity=1), "demand-offer")
        self.assertEqual({"lease": None}, self.authority.capability_demand(scope))
        lease = self.call("cap.acquire", dict(task="demand-test", resource=scope["resource"],
                                              contract=scope["contract"]), "demand-acquire")
        expected = {"lease": {"id": lease["id"], "generation": lease["generation"]}}
        before = self.records()
        self.assertEqual(expected, self.authority.capability_demand(scope))
        self.assertEqual({"lease": None}, self.authority.capability_demand(dict(scope, provider="different")))
        self.assertEqual(before, self.records())
        self.call("cap.fenced", dict(provider=scope["provider"], lease=lease["id"],
                                     generation=lease["generation"]), "demand-fenced")
        self.assertEqual(expected, self.authority.capability_demand(scope))
        self.call("cap.release", dict(lease=lease["id"]), "demand-release")
        self.assertEqual({"lease": None}, self.authority.capability_demand(scope))

    def test_pool_slots_follow_independent_fences_and_release(self):
        self.call("cap.define", dict(name="pooled", inputs={}, outputs={}), "define-pool")
        scope = dict(provider="pool-worker", resource="pool", contract="pooled:1")
        self.call("cap.offer", dict(scope, capacity=2), "pool-offer")
        leases = [self.call("cap.acquire", dict(resource="pool", contract="pooled:1", task=task), task)
                  for task in ("first", "second")]
        self.assertIsNone(self.authority.capability_demand(scope)["lease"])
        for index, lease in enumerate(leases):
            self.assertEqual(lease["id"], self.authority.capability_demand(dict(scope, slot=index))["lease"]["id"])
        inbox = dict(provider=scope["provider"], lease=leases[1]["id"], generation=leases[1]["generation"])
        self.assertEqual([leases[1]["id"]], [f["id"] for f in self.call("provider.poll", inbox)["fences"]])
        self.call("cap.fenced", dict(inbox), "fence-pool-second")
        self.call("cap.invoke", dict(lease=leases[1]["id"], operation="pool-command", inputs={}), "send-pool")
        self.assertEqual(["pool-command"], [a["id"] for a in self.call("provider.poll", inbox)["actions"]])
        self.assertFalse(self.call("provider.poll", dict(inbox, generation=inbox["generation"]+1))["actions"])
        observed = self.authority.capability_demand(dict(scope, slots=[0, 1]))["slots"]
        self.assertEqual([row["id"] for row in leases], [observed[str(i)]["id"] for i in (0, 1)])
        self.call("cap.release", dict(lease=leases[0]["id"]), "free-first")
        self.assertIsNone(self.authority.capability_demand(dict(scope, slot=0))["lease"])
        self.assertEqual(leases[1]["id"], self.authority.capability_demand(dict(scope, slot=1))["lease"]["id"])
        self.assertIsNone(self.authority.capability_demand(dict(scope, slot=2))["lease"])
        with self.assertRaises(Fault):
            self.authority.capability_demand(dict(scope, slot=True))

    def test_pending_preparation_and_external_sessions_are_not_execution_paths(self):
        with self.assertRaises(Fault) as raised:
            self.authority.call(self.envelope("system.info"), True)
        self.assertEqual(raised.exception.status, 503)
        with self.assertRaises(Fault):
            self.call("session.open", {"session":"external"})
        with self.assertRaises(Fault):
            self.authority.call(dict(self.envelope("system.info"), extra=True), False)

    def test_frozen_source_rejects_existing_app_startup_tick_and_all_write_entries(self):
        self.marker("frozen-source")
        with self.assertRaises(Fault):
            self.app.call("knowledge.put", dict(key="blocked", body=1), "blocked")
        with self.assertRaises(Fault):
            self.app.tick("site")
        with self.assertRaises(Fault):
            self.app.begin_pair(self.peer_public, "blocked")
        with self.assertRaises(Fault):
            self.app.stores["site"].execute(lambda tx: tx.put("future-kind","id",{}))
        for operation, arguments in (("provider.poll",{"provider":self.peer}),
                                      ("stream.inspect",{"session":"old-stream"}),
                                      ("bus.poll",{"name":"old-worker"})):
            with self.assertRaises(Fault) as raised:
                self.app.call(operation, arguments)
            self.assertEqual(raised.exception.status, 409)
        self.app.call("knowledge.put", dict(key="local-only", body=1), "local-only", "local")
        passive = Application(self.tmp.name)
        self.addCleanup(self.close_app, passive)
        self.assertEqual(passive.health["site"], "managed-read-only")
        self.assertEqual(passive.call("system.info")["node"], self.node["node"])
        with self.assertRaises(Fault):
            passive.call("knowledge.put", dict(key="blocked", body=1), "blocked")

    def test_plain_cli_cannot_write_managed_home(self):
        passive = Application(self.tmp.name)
        self.addCleanup(self.close_app, passive)
        with self.assertRaises(Fault):
            passive.call("knowledge.put", dict(key="bypass", body=1), "bypass")
        with self.assertRaises(Fault):
            passive.tick("site")

    def test_marker_identity_is_bound_to_source_node(self):
        value = self.marker("frozen-source")
        value["source_node"] = "different-node"
        with open(os.path.join(self.tmp.name, "controller-authority.json"), "w") as stream:
            json.dump(value, stream)
        with self.assertRaises(Fault):
            self.app.call("knowledge.put", dict(key="wrong-source", body=1), "wrong")

    def test_every_record_kind_is_checkpointed_and_idle_snapshot_does_not_read_payloads(self):
        supplied = {
            ("assistant_responsibilities","worker"): {"epoch": 7, "desired":"pause"},
            ("assistant_checkpoints","checkpoint"): {"revision": 9},
            ("runs","original-run"): {"state":"running"},
            ("waits","original-wait"): {"state":"waiting"},
            ("_receipt_stream","receipt-stream"): {"sequence":12},
            ("unknown_future_kind","new"): {"retained":"without whitelist"},
            ("artifacts","large"): {"body":"x"*120000}}
        self.app.stores["site"].execute(lambda tx: [tx.put(k,i,v) for (k,i),v in supplied.items()])
        restored = self.records()
        for key, value in supplied.items():
            self.assertEqual(restored[key], value)
        before = self.authority.snapshot_reads
        state = self.authority.snapshot()
        self.assertEqual(self.authority.snapshot_reads, before)
        self.assertEqual(state, self.authority.snapshot())

    def test_single_record_change_only_reads_its_bucket_and_removes_deleted_shard(self):
        self.app.stores["site"].execute(lambda tx: tx.put("artifacts","large",{"body":"x"*200000}))
        before = self.authority.snapshot()
        artifact = [row for row in before["shards"] if row["kind"]=="artifacts"]
        self.assertEqual(len(artifact), 1)
        shard = artifact[0]
        raw = self.authority.snapshot_chunk(shard["digest"])
        self.assertEqual(shard, describe_shard(shard["kind"], shard["prefix"], raw))
        reads = self.authority.snapshot_reads
        self.app.stores["site"].execute(lambda tx: tx.put("future-kind","one",{"value":1}))
        after = self.authority.snapshot()
        self.assertEqual(self.authority.snapshot_reads-reads, 1)
        self.assertEqual([row for row in after["shards"] if row["kind"]=="artifacts"], artifact)
        reads = self.authority.snapshot_reads
        self.app.stores["site"].execute(lambda tx: tx.drop("future-kind","one"))
        after = self.authority.snapshot()
        self.assertEqual(self.authority.snapshot_reads-reads, 1)
        self.assertFalse(any(row["kind"]=="future-kind" for row in after["shards"]))

    def full_snapshot_from_records(self):
        """Independent full canonical reconstruction without using the disposable indexes."""
        from biomerte.checkpoint_chunks import describe_shard
        from biomerte.controller_authority import FORMAT, bucket
        def read(tx):
            grouped = {}
            for kind, key, value in tx.db.execute("SELECT kind,id,value FROM records ORDER BY kind,id"):
                grouped.setdefault((kind,bucket(key)), []).append([kind,key,json.loads(value)])
            return [describe_shard(kind,prefix,canonical(rows)) for (kind,prefix),rows in sorted(grouped.items())]
        return dict(format=FORMAT, authority=self.node['node'], site=self.node['site'],
                    shards=self.app.stores['site'].execute(read, read_only=True))

    def test_restart_reuses_exact_descriptors_and_rebuilds_only_dirty_buckets(self):
        store = self.app.stores['site']
        store.execute(lambda tx: [tx.put('sensors', key, {'value':key}) for key in ('old','change','untouched')])
        original = self.authority.snapshot()
        new = ControllerAuthority(self.app,self.config,B)
        self.assertEqual(new.snapshot(), original)
        self.assertEqual(new.snapshot_reads, 0)
        def direct(tx):
            tx.db.execute("DELETE FROM records WHERE kind='sensors' AND id='old'")
            tx.db.execute("UPDATE records SET value=? WHERE kind='sensors' AND id='change'", ('{"value":42}',))
            tx.db.execute("INSERT INTO records VALUES(?,?,?)",('sensors','new','{"value":7}'))
        store.execute(direct)
        repaired = ControllerAuthority(self.app,self.config,B)
        self.assertEqual(repaired.snapshot(), self.full_snapshot_from_records())
        self.assertEqual(repaired.snapshot_reads, 3)
        self.assertEqual(new.snapshot(), repaired.snapshot())
        self.assertEqual(new.snapshot_reads, 0)

    def test_old_binary_payload_writes_and_partial_derived_index_are_repaired(self):
        store = self.app.stores['site']
        store.execute(lambda tx: [tx.put('sensors', key, {'value':key}) for key in ('old','change','untouched')])
        self.authority.snapshot()
        from biomerte.controller_authority import bucket
        def damaged(tx):
            db = tx.db
            db.execute("DELETE FROM controller_checkpoint_rows WHERE kind='sensors' AND id='old'")
            db.execute("DELETE FROM controller_checkpoint_payloads WHERE kind='sensors' AND prefix=?", (bucket('change'),))
            # A legacy four-column REPLACE can leave the old digest untouched while changing bytes.
            db.execute("INSERT OR REPLACE INTO controller_checkpoint_payloads SELECT kind,prefix,digest,? "
                       "FROM controller_checkpoint_payloads WHERE kind='sensors' AND prefix=?",
                       (b'[]',bucket('untouched')))
        store.execute(damaged)
        fresh = ControllerAuthority(self.app,self.config,B)
        self.assertEqual(fresh.snapshot(), self.full_snapshot_from_records())
        self.assertEqual(fresh.snapshot_reads, 3)
        # A stale descriptor must never override the actual payload table's digest.
        store.execute(lambda tx: tx.db.execute("UPDATE controller_checkpoint_descriptors SET digest=? "
                      "WHERE kind='sensors' AND prefix=?", ('0'*64,bucket('old'))))
        fresh = ControllerAuthority(self.app,self.config,B)
        self.assertEqual(fresh.snapshot(), self.full_snapshot_from_records())
        self.assertEqual(fresh.snapshot_reads, 1)

    def test_crash_during_descriptor_update_preserves_dirty_keys_and_previous_payload(self):
        import sqlite3
        store = self.app.stores['site']
        store.execute(lambda tx: tx.put('sensor','sample',{'n':1}))
        previous = self.authority.snapshot()
        digest = next(row['digest'] for row in previous['shards'] if row['kind']=='sensor')
        store.execute(lambda tx: tx.put('sensor','sample',{'n':2}))
        store.execute(lambda tx: tx.db.execute("CREATE TRIGGER force_abort BEFORE INSERT ON controller_checkpoint_descriptors "
                       "BEGIN SELECT RAISE(ABORT,'descriptor crash'); END"))
        with self.assertRaisesRegex(sqlite3.IntegrityError, 'descriptor crash'):
            self.authority.snapshot()
        self.assertTrue(self.authority.checkpoint_is_dirty())
        self.assertEqual(hashlib.sha256(self.authority.snapshot_chunk(digest)).hexdigest(),digest)
        store.execute(lambda tx: tx.db.execute("DROP TRIGGER force_abort"))
        fresh = ControllerAuthority(self.app,self.config,B)
        self.assertEqual(fresh.snapshot(),self.full_snapshot_from_records())
        self.assertEqual(fresh.snapshot_reads,1)

    def test_legacy_database_without_descriptors_and_missing_tracking_trigger(self):
        store=self.app.stores['site']
        store.execute(lambda tx: tx.put('sensor','sample',{'n':1}))
        expected=self.authority.snapshot()
        def legacy(tx):
            db=tx.db
            for event in ('insert','update','delete'):
                db.execute('DROP TRIGGER controller_checkpoint_payload_'+event)
            db.execute('DROP TABLE controller_checkpoint_descriptors')
        store.execute(legacy)
        upgraded=ControllerAuthority(self.app,self.config,B)
        self.assertEqual(upgraded.snapshot(),expected)
        self.assertEqual(upgraded.snapshot_reads,len(expected['shards']))
        self.assertEqual(ControllerAuthority(self.app,self.config,B).snapshot(),expected)
        def escaped_change(tx):
            tx.db.execute('DROP TRIGGER controller_checkpoint_delete')
            tx.db.execute("DELETE FROM records WHERE kind='sensor' AND id='sample'")
        store.execute(escaped_change)
        repaired=ControllerAuthority(self.app,self.config,B)
        self.assertEqual(repaired.snapshot(),self.full_snapshot_from_records())

    def test_same_name_incomplete_tracking_trigger_rebuilds_moved_key(self):
        store = self.app.stores['site']
        store.execute(lambda tx: tx.put('sensor','old-key',{'n':1}))
        old = self.authority.snapshot()
        def incomplete(tx):
            tx.db.execute('DROP TRIGGER controller_checkpoint_update_old')
            # Simulate an older schema that tracks the new key but misses its previous bucket.
            tx.db.execute('CREATE TRIGGER controller_checkpoint_update_old AFTER UPDATE ON records BEGIN '
                          'INSERT OR REPLACE INTO controller_checkpoint_dirty VALUES(NEW.kind,NEW.id); END')
            tx.db.execute("UPDATE records SET id='new-key' WHERE kind='sensor' AND id='old-key'")
        store.execute(incomplete)
        repaired = ControllerAuthority(self.app,self.config,B)
        root = repaired.snapshot()
        self.assertEqual(root, self.full_snapshot_from_records())
        self.assertNotEqual(old, root)
        self.assertGreaterEqual(repaired.snapshot_reads, len(root['shards']))
        again = ControllerAuthority(self.app,self.config,B)
        self.assertEqual(again.snapshot(), root)
        self.assertEqual(again.snapshot_reads, 0)

    def test_direct_sql_dirty_tracking_and_restart_preserve_full_root(self):
        before = self.authority.snapshot()
        self.app.stores["site"].execute(lambda tx: tx.db.execute(
            "INSERT INTO records VALUES(?,?,?)", ("future-kind","sql",json.dumps({"v":1}))))
        self.assertEqual(self.records()[("future-kind","sql")], {"v":1})
        before = self.authority.snapshot()
        replacement = ControllerAuthority(self.app, self.config, B)
        self.assertEqual(replacement.snapshot(), before)

    def test_logical_takeover_preserves_pending_effects_and_assistant_epoch(self):
        supplied = {
            ("actions","operation"): {"id":"operation","state":"uncertain","generation":13},
            ("leases","lease"): {"id":"lease","state":"bound","generation":13,"resource":"terminal","capacity":16},
            ("assistant_responsibilities","worker"): {"id":"worker","epoch":4,"active_cycle":"cycle"}}
        self.app.stores["site"].execute(lambda tx: [tx.put(k,i,v) for (k,i),v in supplied.items()])
        self.authority.prepare_fences("a"*64, {"terminal":999})
        evidence = self.authority.finish_fences()
        self.assertEqual(evidence["fence_kind"], "logical-controller")
        self.assertEqual(evidence["resources"], {})
        restored = self.records()
        for key, value in supplied.items():
            self.assertEqual(restored[key], value)
        self.assertEqual(evidence, self.authority.finish_fences())

    def test_conflicting_receipts_never_replay_after_normal_receipt_retention(self):
        args = dict(key="conflicting",body=1)
        key = digest(["admin","old-call"])
        self.app.stores["site"].execute(lambda tx: tx.put(
            "_controller_receipt_conflicts",key,{"replay_allowed":False}))
        with self.assertRaises(Fault) as raised:
            self.call("knowledge.put", args, "old-call")
        self.assertEqual(raised.exception.status, 409)
        self.assertIn("replay_allowed=false",str(raised.exception))
        slot_key = digest(["admin",2])
        def floor(tx):
            tx.put("_controller_receipt_stream_conflicts",slot_key,{"floor":8})
            tx.put("_receipt_stream",slot_key,{"sequence":8,"signature":"history"})
        self.app.stores["site"].execute(floor)
        with self.assertRaises(Fault):
            self.call("knowledge.put",args,{"stream":2,"sequence":8})
        self.call("knowledge.put",args,{"stream":2,"sequence":9})

    def test_maintenance_uses_full_workflow_tick(self):
        self.app.call("routine.publish", dict(name="controller-test",
            steps=[dict(type="service",operation="knowledge.put",
                        args={"key":"tick-result","body":True},save="result")],
            inputs={},outputs={},result={}), "routine")
        run = self.app.call("process.start",dict(name="controller-test",inputs={}),"start")
        for unused in range(6):
            self.authority.maintain()
        result = self.app.call("process.get",{"run":run["id"]})
        self.assertEqual(result["state"], "completed")

    def test_native_assistant_control_requires_exact_grant_and_preserves_ids(self):
        definition = dict(id="standing-worker",goal={"description":"test","criteria":["done"]},
            binding_revision="cycle-pin",cycle_definition="assistant.lifecycle",
            episode_definition="assistant.reasoning",episode_revision="episode-pin")
        def seed(tx):
            tx.put("assistant_config","current",{"operator_approved":True})
            tx.put("process_versions","cycle-pin",{"name":"assistant.lifecycle","graph":{}})
            tx.put("process_versions","episode-pin",{"name":"assistant.reasoning","graph":{}})
            action = assistant_support.cli_action(tx,{}, "assistant.register",
                                                   {"definition":definition},Context(self.app))
            self.assertEqual(action["contract"], assistant_support.CONTROLLER_CONTRACT)
            self.assertNotIn("argv", action["inputs"])
            return action
        action = self.app.stores["site"].execute(seed)
        with self.assertRaises(Fault):
            self.app.stores["site"].execute(lambda tx: providers.submit(
                tx,Context(self.app),action["contract"],action["resource"],action["inputs"],"without-grant"))
        proposal = assistant_support.proposal(action,{}, "Register exactly the reviewed worker")
        def permit_and_send(tx):
            tx.put("authorization_requests","approval",{"proposal_digest":digest(proposal)})
            tx.put("authorization_grants","grant",dict(id="grant",state="active",
                request_id="approval",proposal_digest=digest(proposal),proposal_revision=1,
                proposal=proposal,allowed_actions=[action],scope="single",
                response_id="signed-human-response",decision_id="decision"))
            return authorization.dispatch(tx,Context(self.app),"grant",proposal,"original-operation")
        result = self.app.stores["site"].execute(permit_and_send)
        self.assertEqual(result["state"], "succeeded")
        again = self.app.stores["site"].execute(lambda tx: authorization.dispatch(
            tx,Context(self.app),"grant",proposal,"original-operation"))
        self.assertEqual(again["result"], result["result"])
        row = self.app.stores["site"].execute(
            lambda tx: tx.need("actions","original-operation"),read_only=True)
        self.assertEqual(row["authorization_id"],"grant")
        self.assertEqual(row["controller_request_id"],
                         "assistant-"+digest(["assistant.register",{"definition":definition}]))
        changed = copy.deepcopy(proposal)
        changed["action"]["inputs"]["arguments"]["definition"]["goal"] = {"description":"changed"}
        with self.assertRaises(Fault):
            self.app.stores["site"].execute(lambda tx: authorization.dispatch(
                tx,Context(self.app),"grant",changed,"other-operation"))


    def test_legacy_stream_authority_keeps_its_identity_and_signing_secret(self):
        import base64
        import hashlib
        import hmac
        import time
        from biomerte import streams
        self.app.config.update(stream_router_secret="logical-secret-"+"l"*40,
            stream_gateway_url="wss://router.example/stream",
            stream_authorities={"physical-pi":{"secret":"legacy-secret-"+"p"*40,
                                               "url":"wss://router.example/stream"}})
        grant=dict(id="old-stream",authority="physical-pi",site=self.app.site,realm="site",
                   lease="old-lease",resource="camera",provider="provider",server="admin",
                   generation=8,state="open",expires_at=time.time()+600)
        def seed(tx):
            tx.put("leases","old-lease",dict(id="old-lease",guard="camera",resource="camera",
                                           owner="admin",generation=8,state="bound"))
            tx.put("guards","camera",dict(holder="old-lease",generation=8))
            tx.put("_stream_grants","old-stream",grant)
        self.app.stores["site"].execute(seed)
        observed=self.authority.inspect("old-stream","physical-pi")
        self.assertEqual(observed["authority"],"physical-pi")
        from biomerte.managed_execution import ManagedExecution
        self.assertIn(('resource','camera'), ManagedExecution.stream_keys({}, observed))
        self.assertIn(('resource','camera'), ManagedExecution.action_keys({}, dict(
            id='old-action', lease='old-lease', provider='provider', contract='sample:1', resource='camera')))
        status = self.app.call('cap.resource.status', {'resource':'camera'})
        self.assertIsNone(status['owners'][0]['contract'])
        def conflicting(tx):
            lease = tx.need('leases', 'old-lease')
            lease.update(provider='different-provider')
            tx.put('leases', lease['id'], lease)
        self.app.stores['site'].execute(conflicting)
        with self.assertRaisesRegex(Fault, 'superseded'):
            self.authority.inspect('old-stream','physical-pi')
        token=streams.token(Context(self.app),grant,"provider")
        encoded,signature=token.split(".")
        raw=base64.urlsafe_b64decode(encoded+"="*(-len(encoded)%4))
        expected=hmac.new(self.app.config["stream_authorities"]["physical-pi"]["secret"].encode(),
                          raw,hashlib.sha256).hexdigest()
        self.assertEqual(signature,expected)
        self.assertEqual(json.loads(raw)["authority"],"physical-pi")
        with self.assertRaises(Fault):
            self.authority.inspect("old-stream","physical-mac")

    def test_managed_status_distinguishes_controller_placement_from_shared_journal(self):
        value=self.app.call("cluster.status")
        self.assertEqual(value["mode"],"managed-controller")
        self.assertEqual(value["service_id"],B["service_id"])
        self.assertEqual(value["placement_binding"], {k:v for k,v in B.items() if k != "grant_token"})
        self.marker("frozen-source")
        passive=Application(self.tmp.name)
        self.addCleanup(self.close_app,passive)
        status=passive.call("cluster.status")
        self.assertEqual(status["mode"],"managed-source")
        self.assertEqual(status["site_writes"],"frozen")


    def test_frozen_background_reports_intentional_read_only_health(self):
        from biomerte.web import background
        self.marker("frozen-source")
        class Stop:
            def __init__(self): self.done=False
            def is_set(self): return self.done
            def wait(self,seconds): self.done=True
        background(self.app,Stop(),"site")
        self.assertEqual(self.app.health["site"],"managed-read-only")
        self.assertNotIn("site",getattr(self.app,"background_errors",{}))



    def legacy_package(self, destination="physical-pi", revision="pinned-revision"):
        payload = dict(format=1, site=self.app.site, sender=self.peer, to=destination,
            kind="outcome", data=dict(grant="offline-grant", rev=revision,
                run="original-offline-run", state="completed", result={"ok":True}, trace=[]))
        return dict(payload=payload, signature=sign(self.peer_key, payload))

    def prepare_legacy_outcome(self):
        def seed(tx):
            peer = tx.need("peers", self.peer)
            peer["scopes"] = ["return"]
            tx.put("peers", self.peer, peer)
            tx.put("grants", "offline-grant", dict(id="offline-grant", to=self.peer,
                task="offline-task", state="issued", rev="pinned-revision"))
            tx.put("work", "offline-task", dict(id="offline-task", state="delegated",
                revision=4, attempts=[]))
        self.app.stores["site"].execute(seed)

    def test_original_signed_offline_return_accepts_managed_destination_alias_once(self):
        self.prepare_legacy_outcome()
        packet = self.legacy_package()
        original = copy.deepcopy(packet)
        result = self.call("offline.reconcile", {"packet":packet}, "return-original")
        self.assertEqual(result["state"], "returned")
        self.assertEqual(result["outcome"]["run"], "original-offline-run")
        repeated = self.call("offline.reconcile", {"packet":packet}, "return-retry")
        self.assertEqual(repeated, result)
        self.assertEqual(packet, original)
        item = self.app.stores["site"].execute(
            lambda tx: tx.need("work", "offline-task"), read_only=True)
        self.assertEqual(item["attempts"], ["original-offline-run"])
        self.assertEqual(item["revision"], 5)

    def test_alias_package_keeps_exact_signature_and_original_grant_checks(self):
        self.prepare_legacy_outcome()
        packet = self.legacy_package()
        packet["payload"]["to"] = "physical-mac"
        with self.assertRaises(Fault):
            self.call("offline.reconcile", {"packet":packet}, "tampered-destination")
        with self.assertRaises(Fault):
            self.call("offline.reconcile",
                {"packet":self.legacy_package(revision="another-revision")}, "wrong-grant")
        with self.assertRaises(Fault):
            self.call("offline.reconcile",
                {"packet":self.legacy_package(destination="foreign-node")}, "foreign-destination")
        def revoke(tx):
            peer = tx.need("peers", self.peer)
            peer["enabled"] = False
            tx.put("peers", self.peer, peer)
        self.app.stores["site"].execute(revoke)
        with self.assertRaises(Fault):
            self.call("offline.reconcile", {"packet":self.legacy_package()}, "revoked-sender")

    def test_package_aliases_never_extend_local_or_unconfigured_authority(self):
        from biomerte import exchange
        packet = self.legacy_package()
        for realm in ("local",):
            with self.assertRaisesRegex(Fault, "Wrong package destination"):
                self.app.stores[realm].execute(
                    lambda tx: exchange.unpack(tx, Context(self.app, scope=realm),
                                               packet, "outcome", "return"),
                    read_only=True)
        with patch.object(self.app, "controller_runtime", {}):
            with self.assertRaisesRegex(Fault, "Wrong package destination"):
                self.app.stores["site"].execute(
                    lambda tx: exchange.unpack(tx, Context(self.app),
                                               packet, "outcome", "return"),
                    read_only=True)
        outbound = exchange.bundle(Context(self.app), "revisions", "remote-peer", {})
        self.assertEqual(outbound["payload"]["sender"], self.app.node)
        self.assertEqual(outbound["payload"]["to"], "remote-peer")


if __name__ == "__main__":
    unittest.main()
