"""Docker entry points for replicated service state and scoped authorities."""
import argparse
import asyncio
import base64
import contextlib
import hmac
import json
import logging
import math
import os
import pathlib
import sqlite3
import ssl
import time
import tempfile
from collections import Counter
from functools import lru_cache
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout, WSMsgType, web
from .runtime_metrics import metrics
from . import checkpoint_delta, checkpoint_peer, fresh_reads
from .completion_receipts import terminal_outcome
from .checkpoint_archive import CheckpointArchive, CustodyPending
from .app import Application
from .store import Store, Fault
from .service_checkpoint import (
    ADAPTER_PROTOCOL, PROTOCOL, BINDING_FIELDS, CheckpointError,
    CheckpointStore, binding, canonical, checkpoint_ref, digest, same_ref,
    select_current)
from .service_authority import ScopedAuthority
from .controller_authority import ControllerAuthority
from .controller_restore import materialize
from .controller_seed_seal import open_handoff
from .controller_prestage import claim_seed, preparing_home, record_validated_seed, verify_replayed_prepare
from .checkpoint_chunks import (ChunkError, STATE_FORMAT, BLOCK_BYTES, UPLOAD_BATCH_BYTES,
                                UPLOAD_BATCH_BLOCKS, state_blocks, valid_digest)
from .managed_execution import REGISTRATION_WRITES, ManagedExecution, hands_out_work, read_only, resource_key
from .docker_services import container_name

LOG = logging.getLogger("biomerte.service")
MAX_BODY = 32 * 1024 * 1024
CATCHUP_PUSH_BUDGET_S = 1.5
CATCHUP_LARGE_PROBE_S = 60
# Leave time in the authority's 15s local RPC for an exact archive seal and CAS.
ACTIVE_PEER_TRANSFER_BUDGET_S = 4
class StageTimes:
    """Measure completed stages using fixed labels and a monotonic clock."""
    def __init__(self):
        self.start = self.previous = time.monotonic()
        self.seconds = {}

    def mark(self, name):
        now = time.monotonic()
        self.seconds[name] = now - self.previous
        self.previous = now

    def report(self, activity, count=1):
        total = time.monotonic() - self.start
        metrics.durability_operation(activity, total)
        if total >= 2.0:
            LOG.warning("Managed runtime stages activity=%s count=%d seconds=%.3f %s",
                        activity, count, total, " ".join(
                            "%s=%.3f" % (name, seconds) for name, seconds in self.seconds.items()))


def secret(path):
    value = pathlib.Path(path).read_text().strip()
    if len(value) < 32:
        raise CheckpointError("Private service credential is missing")
    return value


def env_binding():
    names = ("ID", "REVISION", "WORKER", "INCARNATION", "BOOT_EPOCH", "GRANT")
    return binding({key:os.environ.get("BIOME_SERVICE_"+name)
                    for key,name in zip(BINDING_FIELDS,names)})


def scope_digest(config):
    if config.get("authority_kind", "physical") == "controller":
        return digest(dict(authority_kind="controller",
            service_id=config["service_id"],authority_id=config["authority_id"],site=config["site"],
            controller_aliases=sorted(config.get("controller_aliases",[])),
            operator_actors=sorted(config.get("operator_actors",[])),
            operator_actor_aliases=config.get("operator_actor_aliases",{}),
            replication_policy=config.get("replication_policy","available-peers"),
            event_default_controller=config.get("event_default_controller")))
    if config.get("authority_kind", "physical") != "physical":
        raise CheckpointError("Unknown logical authority kind")
    # Preserve existing physical-service checkpoint identities byte for byte.
    return digest({k:config[k] for k in (
        "service_id","authority_id","site","resources","providers","contracts")})


class Transport:
    def __init__(self, session, config):
        self.session, self.config = session, config
        self.origin = config["coordinator_origin"].rstrip("/")
        parts = urlsplit(self.origin)
        if parts.scheme != "https" or parts.username or parts.password or parts.query or parts.fragment:
            raise CheckpointError("HTTPS coordinator origin required")
        self.key = secret(config["coordinator_key_file"])
        self.grants = {}
        self.revoked = set()
        self.denied_read_bindings = set()
        self.validation_lock = asyncio.Lock()
        self.membership = None
        self.membership_lock = asyncio.Lock()
        self.membership_revision = 0

    async def request(self, path, body=None):
        metrics.request(path)
        # Root manifests contain thousands of repetitive block descriptors.
        # aiohttp servers decode standard HTTP content encoding before parsing JSON.
        bulk = path == "/api/service-checkpoints/chunk-put-many" or (
            path == "/api/service-checkpoints/replicate" and body and "package" in body.get("checkpoint", {}))
        compress = "gzip" if bulk else None
        async with self.session.request(
                "GET" if body is None else "POST", self.origin+path,
                json=body, compress=compress, headers={"Authorization":"Bearer "+self.key},
                allow_redirects=False,
                timeout=ClientTimeout(total=self.config.get("request_timeout_s",15))) as response:
            if response.status != 200:
                raise Fault("Service coordinator returned HTTP"+str(response.status),response.status)
            return await response.json()

    async def validate(self, current_binding, preparing=True):
        return await self.check_grant(current_binding, preparing)

    def is_revoked(self, current_binding):
        key = tuple(binding(current_binding).values())
        return key in self.revoked or key in self.denied_read_bindings

    def revoke(self, current_binding):
        key = tuple(binding(current_binding).values())
        self.revoked.add(key)
        self.grants.pop((key, True), None)
        self.grants.pop((key, False), None)

    def cached_grant(self, current_binding, preparing=False):
        key = tuple(binding(current_binding).values())
        entry = self.grants.get((key, preparing))
        if key in self.revoked or not entry or time.monotonic() >= entry[0]:
            raise Fault("Service placement grant_expired", 503)
        return entry[1]

    async def check_grant(self, current_binding, preparing=False, *, refresh=False):
        current_binding = binding(current_binding)
        key = tuple(current_binding.values())
        async with self.validation_lock:
            if key in self.revoked:
                raise Fault("Service placement grant_expired", 503)
            managed = self.config.get("authority_kind") == "controller"
            if managed and not refresh:
                entry = self.grants.get((key, preparing))
                if entry and time.monotonic() < entry[0]:
                    return entry[1]
            started = time.monotonic()
            try:
                value = await self.request("/api/service-coordinator/"+
                    ("validate-preparation" if preparing else "validate"), current_binding)
            except Fault as exc:
                if exc.status in (401, 403, 409):
                    self.grants.pop((key, preparing), None)
                raise
            if self.config.get("controller_read_lan") and not preparing and (
                    value.get("reason") == "stale_or_revoked_grant" or
                    value.get("boot_epoch") != current_binding["boot_epoch"]):
                self.denied_read_bindings.add(key)
            ttl = value.get("lease_ttl_s", 0)
            if (value.get("valid") is not True or value.get("boot_epoch") != current_binding["boot_epoch"]
                    or type(ttl) not in (int, float) or not math.isfinite(ttl) or key in self.revoked):
                self.grants.pop((key, preparing), None)
                raise Fault("Service placement grant_expired", 503)
            deadline = started + ttl - (max(3, ttl / 3) if managed else 0)
            if time.monotonic() >= deadline:
                self.grants.pop((key, preparing), None)
                raise Fault("Service placement grant_expired", 503)
            # Drop expired entries, including placements that have moved to another owner.
            self.grants = {k: entry for k, entry in self.grants.items()
                           if entry[0] > time.monotonic()}
            self.grants[(key, preparing)] = (deadline, value)
            if not preparing:
                self.denied_read_bindings.discard(key)
                self.grants[(key, True)] = (deadline, value)
            return value

    def invalidate_membership(self):
        self.membership = None
        self.membership_revision += 1

    async def candidates(self):
        async with self.membership_lock:
            if self.membership and self.membership[0] > time.monotonic():
                return self.membership[1]
            revision = self.membership_revision
            status = await self.request("/api/service-coordinator/status")
            result = self._candidates(status)
            if revision == self.membership_revision:
                ttl = self.config.get("incarnation_check_s", 10) if self.config.get("authority_kind") == "controller" else 0
                self.membership = (time.monotonic() + ttl, result)
            return result

    def _candidates(self, status):
        service = status.get("services",{}).get(self.config["service_id"],{})
        by_worker = {}
        ambiguous = set()
        for row in service.get("candidates",[]):
            worker = row["worker_id"]
            if worker in by_worker and by_worker[worker]["worker_incarnation"] != row["worker_incarnation"]:
                ambiguous.add(worker)
            by_worker[worker] = {key:row[key] for key in ("worker_id","worker_incarnation")}
            if row.get("checkpoint_lan"):
                by_worker[worker]["checkpoint_lan"] = row["checkpoint_lan"]
        return status, {worker:row for worker,row in by_worker.items() if worker not in ambiguous}


async def local_rpc(session, url, token, body, timeout=15, ca_file=None):
    parsed = urlsplit(url)
    if parsed.scheme not in ("http","https") or parsed.username or parsed.password:
        raise CheckpointError("Invalid private adapter URL")
    tls=ssl.create_default_context(cafile=ca_file) if parsed.scheme=="https" and ca_file else None
    async with session.post(url,json=body,headers={"Authorization":"Bearer "+token},
                            compress="gzip" if body.get("operation") == "chunk_put_many" else None,
                            allow_redirects=False,timeout=ClientTimeout(total=timeout),ssl=tls) as response:
        if response.status == 503 and body.get("operation") == "publish":
            try:
                detail = await response.json()
            except (ValueError, ClientError):
                detail = {}
            if isinstance(detail, dict) and detail.get("code") == "checkpoint_custody_pending":
                raise CustodyPending()
        if response.status != 200:
            raise Fault("Private adapter returned HTTP"+str(response.status),response.status)
        return await response.json()


def restore_state(home, private_dir, packet, config, chunk_reader=None):
    state = packet["payload"]["state"]
    if state.get("authority") != config["authority_id"] or state.get("site") != config["site"]:
        raise CheckpointError("Checkpoint private identity mismatch")
    controller = config.get("authority_kind") == "controller"
    if controller:
        if state.get("format") != STATE_FORMAT or chunk_reader is None:
            raise CheckpointError("Complete controller shard root and block reader required")
        state_blocks(state)
    else:
        rows = state.get("records")
        if not isinstance(rows,list) or any(not isinstance(row,list) or len(row)!=3 for row in rows):
            raise CheckpointError("Canonical scoped records required")
    directory = pathlib.Path(home)
    directory.mkdir(parents=True,exist_ok=True,mode=0o700)
    for name in ("node.json","node.key"):
        target = directory/name
        expected = str(pathlib.Path(private_dir)/name)
        if target.is_symlink():
            if os.readlink(target) != expected:
                raise CheckpointError("Unexpected service private material link")
        elif target.exists():
            raise CheckpointError("Service private material must use its read-only binding")
        else:
            target.symlink_to(expected)
    marker = directory/"controller-authority.json"
    expected_marker = {"format":1, "mode":"managed-authority", "site":config["site"],
        "service_id":config["service_id"], "authority_id":config["authority_id"],
        "controller_aliases":config.get("controller_aliases", [])}
    if controller and marker.exists():
        if marker.is_symlink() or json.loads(marker.read_text()) != expected_marker:
            raise CheckpointError("Controller authority marker differs from prepared identity")
    # The runner calls prepare before child creation. The helper owns this replace.
    rollback_journal = controller and config.get("site_rollback_journal") is True
    store = Store(str(directory), "site", rollback_journal=rollback_journal, restore_target=controller)
    try:
        if controller:
            # Restore canonical values directly in one transaction. Using an
            # ordinary command's change accumulator would duplicate the entire
            # history in RAM and would apply new-write lifecycle defaults.
            with contextlib.closing(store.connect()) as db:
                # Store has already performed normal SQLite journal recovery.
                # An initialized but empty target from a failed first attempt
                # must retain the fresh-load path on retry.
                empty = db.execute("SELECT 1 FROM records LIMIT 1").fetchone() is None
                if empty:
                    if db.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                        raise CheckpointError("Controller restore requires rollback journaling")
                    db.execute("PRAGMA synchronous=EXTRA")
                    if db.execute("PRAGMA synchronous").fetchone()[0] != 3:
                        raise CheckpointError("Controller restore requires EXTRA durability")
                else:
                    db.execute("PRAGMA synchronous=FULL")
                    expected = "delete" if rollback_journal else "wal"
                    if db.execute("PRAGMA journal_mode").fetchone()[0] != expected:
                        raise CheckpointError("Existing controller restore journal mode changed")
                    # Keep only record identities, with a bounded page cache.
                    # A build that forces temporary data into RAM cannot provide
                    # this restore's disk-backed key-set guarantee.
                    options = {row[0] for row in db.execute("PRAGMA compile_options")}
                    if "TEMP_STORE=3" in options:
                        raise CheckpointError("Disk-backed controller restore keys required")
                    db.execute("PRAGMA temp_store=FILE")
                    db.execute("PRAGMA temp.cache_size=-2048")
                db.execute("BEGIN IMMEDIATE")
                try:
                    if empty and db.execute("SELECT 1 FROM records LIMIT 1").fetchone() is not None:
                        raise CheckpointError("Controller restore target changed before transaction")
                    materialize(db, state, chunk_reader, canonical(expected_marker).decode("utf-8"), empty)
                    if not empty:
                        db.execute("INSERT INTO record_lifecycle SELECT kind,id,'@dirty','',NULL,0 "
                                   "FROM records AS r WHERE NOT EXISTS(SELECT 1 FROM record_lifecycle AS m "
                                   "WHERE m.kind=r.kind AND m.id=r.id)")
                        # Full replacement previously dirtied all lifecycle
                        # metadata. Preserve its fallback-expiry/default behavior
                        # without rewriting unchanged canonical record bodies.
                        db.execute("UPDATE record_lifecycle SET state='@dirty',lease='',expires_at=NULL,delivery=0 "
                                   "WHERE (state IS NOT '@dirty' OR lease IS NOT '' OR expires_at IS NOT NULL "
                                   "OR delivery IS NOT 0) AND EXISTS("
                                   "SELECT 1 FROM records WHERE records.kind=record_lifecycle.kind "
                                   "AND records.id=record_lifecycle.id)")
                    db.execute("UPDATE position SET seq=0,hash='' WHERE id=1")
                    db.commit()
                    if empty and not rollback_journal:
                        # Bulk data is now durable in the main database. Return
                        # the target to ordinary Store mode before its marker or
                        # any preparation receipt can be published.
                        if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                            raise CheckpointError("Controller restore could not return to WAL")
                        db.execute("PRAGMA synchronous=FULL")
                    if (not rollback_journal and
                            db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] != 0):
                        raise CheckpointError("Controller restore checkpoint is still busy")
                except BaseException:
                    if db.in_transaction:
                        db.rollback()
                    raise
            if not marker.exists():
                fd, temporary = tempfile.mkstemp(prefix=".controller-authority-", dir=directory)
                try:
                    with os.fdopen(fd, "wb") as output:
                        output.write(canonical(expected_marker))
                        output.flush()
                        os.fsync(output.fileno())
                    os.replace(temporary, marker)
                    fd = os.open(str(directory), os.O_RDONLY)
                    try:
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                finally:
                    if os.path.exists(temporary):
                        os.unlink(temporary)
        else:
            def replace(tx):
                for kind,key in list(tx.db.execute("SELECT kind,id FROM records")):
                    tx.drop(kind,key)
                for kind,key,value in rows:
                    tx.put(kind,key,value)
            store.execute(replace)
    finally:
        store.close()


def controller_read_state(state, read_shard):
    # Logical grant ownership changes during promotion. Every other canonical
    # shard, including all grants, resources and release generations, must match.
    shards = []
    for shard in state["shards"]:
        if shard["kind"] != "_controller_authority":
            shards.append(shard)
            continue
        rows = json.loads(read_shard(shard))
        if len(rows) != 1 or rows[0][:2] != ["_controller_authority", "current"]:
            raise Fault("Unexpected records in the private controller ownership shard", 409)
    return digest(dict(state, shards=shards))


class CheckpointHelper:
    def __init__(self, config, session):
        if config.get("authority_kind") == "controller" and "BIOME_SITE_ROLLBACK_JOURNAL" in os.environ:
            config = dict(config, site_rollback_journal=os.environ["BIOME_SITE_ROLLBACK_JOURNAL"] == "1")
        self.config,self.session = config,session
        self.transport = Transport(session,config)
        self.token = secret(config["helper_key_file"])
        self.store = CheckpointStore(
            config["checkpoint_db"],config["service_id"],scope_digest(config),
            secret(config["checkpoint_key_file"]).encode(),
            rollback_journal=config.get("site_rollback_journal") is True)
        self.archive = CheckpointArchive.configured(self)
        self.standby = None
        if config.get("authority_kind") == "controller" and config.get("controller_standby_root"):
            from .controller_standby import AutomaticStandby
            self.standby = AutomaticStandby(self)
        self.archive_recoverable = None
        self.archive_gc = None
        self.unsettled_root = False
        self.lock = asyncio.Lock()
        self.connection = None
        self.registered_epoch = None
        self.lan_peers = {}
        self.catching_up = set()
        self.push_bases = {}
        self.join_probes = {}
        self.catchup_progress = dict(phase="idle", completed=0, failures=0)
        self.membership_dirty = False
        self.publication_membership = None
        self.replication = "unobserved"
        self.health_proof = None
        self.receipt_delta_peers = {}
        self.replica_blocks = {}
        self.witness_reference_epoch = None
        self.catchup_reference_epoch = None
        self.confirmed_controller_checkpoint = None
        self.controller_checkpoint_refresh_at = 0
        if self.store.head() is None and config.get("bootstrap_packet"):
            packet=json.loads(pathlib.Path(config["bootstrap_packet"]).read_text())
            self.store.install(packet)

    async def validate(self,b):
        if (b["worker_id"] != self.config["worker_id"] or
                b["service_id"] != self.config["service_id"]):
            raise Fault("Adapter request belongs to another host or service",403)
        return await self.transport.validate(b)

    async def workers(self):
        status, available = await self.transport.candidates()
        workers = {}
        for worker in self.config["replica_workers"]:
            if worker in available:
                row = available[worker]
                workers[worker] = {k: row[k] for k in ("worker_id", "worker_incarnation")}
                if row.get("checkpoint_lan"):
                    self.lan_peers[(worker, row["worker_incarnation"])] = row["checkpoint_lan"]
        return status, workers

    async def status(self, observation=None, *, membership_only=False):
        status, workers = observation if observation is not None else await self.workers()
        controller = self.config.get("authority_kind") == "controller"
        # An empty selection asks the coordinator to enumerate current links
        # for this service. Supervisor presence alone does not register a
        # checkpoint helper, even when a sibling service is connected.
        value = await self.transport.request("/api/service-checkpoints/status", {
            "service_id": self.config["service_id"],
            "workers": [] if controller else list(workers.values()),
            **({"membership_only": True} if membership_only else {})})
        if value["boot_epoch"] != status["boot_epoch"]:
            raise Fault("Witness restarted during checkpoint inspection", 503)
        if controller:
            linked, catching_up, push_bases = {}, set(), {}
            for row in value["workers"]:
                worker = row["worker_id"]
                if worker not in self.config["replica_workers"]:
                    continue
                expected = workers.get(worker)
                if not expected or row["worker_incarnation"] != expected["worker_incarnation"]:
                    raise Fault("Checkpoint helper incarnation changed during inspection", 503)
                if row.get("catching_up") is True:
                    identity = (worker, row["worker_incarnation"])
                    catching_up.add(identity)
                    base = row.get("push_base")
                    if row.get("eligible_for_push") is True and isinstance(base, dict) and base.get("service_id") == self.config["service_id"]:
                        push_bases[identity] = base
                # A registered helper remains in the replication set even
                # when its latest status RPC fails.
                linked[worker] = {k: expected[k] for k in ("worker_id", "worker_incarnation")}
                if row.get("checkpoint_lan"):
                    self.lan_peers[(worker, row["worker_incarnation"])] = row["checkpoint_lan"]
            workers = linked
            self.catching_up, self.push_bases = catching_up, push_bases
        return value, workers

    def replica_key(self, b, worker):
        return (worker["worker_id"], worker["worker_incarnation"],
                b["boot_epoch"], b["grant_token"])

    async def seed_verified_blocks(self, b, observed, workers):
        # A peer's authenticated current-root receipt can avoid a cold scan.
        # Retained roots without a current full proof are deliberately excluded.
        for row in observed.get("workers", []):
            worker = workers.get(row["worker_id"])
            if (not worker or worker["worker_id"] == self.config["worker_id"]
                    or worker["worker_incarnation"] != row["worker_incarnation"]
                    or observed["boot_epoch"] != b["boot_epoch"] or row.get("status") != 200
                    or (row.get("result") or {}).get("durable") is not True):
                continue
            key, ref = self.replica_key(b, worker), row.get("checkpoint")
            if key in self.replica_blocks or not ref:
                continue
            try:
                packet = await asyncio.to_thread(self.store.get, ref)
            except CheckpointError:
                # Old local manifests may have been pruned since a peer disconnected.
                try:
                    reply = await self.transport.request("/api/service-checkpoints/get", {
                        "service_id": self.config["service_id"], "worker": worker, "checkpoint": ref})
                except (Fault, OSError, asyncio.TimeoutError):
                    continue
                if reply.get("status") != 200 or not same_ref(reply.get("checkpoint"), ref):
                    continue
                packet = (reply.get("result") or {}).get("package")
            payload = await asyncio.to_thread(self.store.verify, packet)
            if same_ref(checkpoint_ref(packet), ref):
                refs = state_blocks(payload["state"])
                if refs is not None:
                    self.replica_blocks[key] = set(refs)

    async def publication_workers(self, b, *, refresh=False):
        observation = await self.workers()
        _, workers = observation
        peers = [row for worker, row in workers.items() if worker != self.config["worker_id"]]
        if self.config.get("authority_kind") != "controller" or not peers:
            return workers
        identities = frozenset(self.replica_key(b, peer) for peer in peers)
        cached = getattr(self, "publication_membership", None)
        if (not refresh and not getattr(self, "membership_dirty", False) and cached and cached[0] == identities
                and time.monotonic() < cached[1]):
            return cached[2]
        # A successful commit still needs every candidate's exact durable ACK.
        # A stale warm identity therefore fails closed into fresh link discovery.
        if (not refresh and not getattr(self, "membership_dirty", False)
                and all(self.replica_key(b, peer) in self.replica_blocks for peer in peers)):
            return workers
        self.membership_dirty = False
        observed, linked = await self.status(observation, membership_only=True)
        live_keys = {self.replica_key(b, target) for target in linked.values()}
        self.replica_blocks = {key: blocks for key, blocks in self.replica_blocks.items() if key in live_keys}
        if self.catching_up:
            # A recently caught-up peer can receive the next delta even if its
            # reported root is now historical. Only an exact new ACK counts.
            for worker, target in linked.items():
                identity = (worker, target["worker_incarnation"])
                ref = self.push_bases.get(identity)
                if not ref:
                    continue
                key = self.replica_key(b, target)
                try:
                    self.replica_blocks[key] = await asyncio.to_thread(self.store.transfer_blocks, ref, b)
                except (CheckpointError, ChunkError):
                    # Recover correctly by asking for the actual missing digests.
                    self.replica_blocks.pop(key, None)
            linked = {worker: row for worker, row in linked.items()
                      if (worker, row["worker_incarnation"]) not in self.catching_up
                      or (worker, row["worker_incarnation"]) in self.push_bases}
        elif not refresh and any(self.replica_key(b, target) not in self.replica_blocks
                                 for worker, target in linked.items() if worker != self.config["worker_id"]):
            observed, linked = await self.status(observation)
            # Registration is not evidence of usable custody after the exact
            # helper's status probe failed. Its next contact can restore it.
            responsive = {row["worker_id"] for row in observed["workers"]
                          if row.get("status") == 200 and (row.get("result") or {}).get("durable") is True}
            linked = {worker: row for worker, row in linked.items()
                      if worker == self.config["worker_id"] or worker in responsive}
            await self.seed_verified_blocks(b, observed, linked)
        self.publication_membership = (identities, time.monotonic() + 10, linked)
        return linked

    async def _chunk_call(self, operation, *args):
        # Lazy initialization takes the checkpoint-store mutex. Keep both
        # that lookup and disk I/O off the event loop that serves health.
        return await asyncio.to_thread(
            lambda: getattr(self.store.chunks, operation)(*args))

    async def chunk_missing(self, body):
        b = binding(body.get("binding"))
        await self.validate(b)
        keys = body.get("digests")
        if not isinstance(keys, list) or len(keys) > 256:
            raise CheckpointError("At most 256 exact block digests required")
        for key in keys:
            valid_digest(key)
        missing = await self._chunk_call("missing", keys)
        await self.validate(b)
        return {"missing": missing}

    async def chunk_put(self, body):
        b = binding(body.get("binding"))
        await self.validate(b)
        result = await asyncio.to_thread(self.store_block, body.get("block"))
        await self.validate(b)
        return result

    def store_block(self, block, *, peer=False):
        if not isinstance(block, dict) or not isinstance(block.get("data"), str):
            raise CheckpointError("Encoded controller block required")
        if len(block["data"]) > ((BLOCK_BYTES + 2) // 3) * 4:
            raise CheckpointError("Controller block exceeds transfer limit")
        try:
            raw = base64.b64decode(block["data"], validate=True)
        except (ValueError, TypeError):
            raise CheckpointError("Invalid controller block encoding")
        put = self.store.stage_peer_block if peer else self.store.chunks.put
        return put(raw, valid_digest(block.get("digest")))

    async def chunk_put_many(self, body):
        b = binding(body.get("binding"))
        await self.validate(b)
        receipts = await self.store_batch(body.get("blocks"))
        await self.validate(b)
        return {"receipts": receipts}

    async def store_batch(self, blocks, *, peer=False, copy_binding=None):
        if not isinstance(blocks, list) or not 1 <= len(blocks) <= UPLOAD_BATCH_BLOCKS:
            raise CheckpointError("Bounded nonempty checkpoint block batch required")
        # Account for per-block base64 padding without decoding an oversized batch.
        size = 0
        seen = set()
        for block in blocks:
            if not isinstance(block, dict):
                raise CheckpointError("Encoded controller block required")
            digest = valid_digest(block.get("digest"))
            if peer and "copy_v1" in block:
                length = block.get("bytes")
                if type(length) is not int or not 0 < length <= BLOCK_BYTES:
                    raise CheckpointError("Invalid expanded checkpoint block size")
                size += length
            else:
                data = block.get("data")
                if (not isinstance(data, str) or not data or len(data) % 4 or
                        len(data) > ((BLOCK_BYTES + 2) // 3) * 4):
                    raise CheckpointError("Invalid checkpoint block size")
                padding = 2 if data.endswith("==") else int(data.endswith("="))
                size += len(data) // 4 * 3 - padding
            if digest in seen or size > UPLOAD_BATCH_BYTES:
                raise CheckpointError("Duplicate or oversized checkpoint block batch")
            seen.add(digest)
        def persist():
            decoded = {}
            base_keys = {}
            read_base = lru_cache(maxsize=8)(self.store.chunks.get)
            def expand_copy(block):
                base = block.get("basis")
                prefix = block.get("receipt_prefix")
                if not copy_binding or not isinstance(base, dict) or not isinstance(prefix, str):
                    raise CheckpointError("Receipt copy lacks a current signed basis")
                identity = (base.get("service_id"), base.get("sequence"), base.get("digest"), prefix)
                if identity not in base_keys:
                    buckets = self.store.receipt_buckets(base, copy_binding)
                    base_keys[identity] = {b["digest"] for b in buckets.get(prefix, {}).get("blocks", [])}
                permitted = base_keys[identity]
                def read(key):
                    if key not in permitted:
                        raise CheckpointError("Receipt copy basis has expired")
                    return read_base(key)
                return checkpoint_delta.expand(block, read)
            try:
                for block in blocks:
                    decoded[block["digest"]] = (expand_copy(block) if peer and "copy_v1" in block
                                                else base64.b64decode(block["data"], validate=True))
            except (CheckpointError, ChunkError):
                raise
            except (ValueError, TypeError):
                raise CheckpointError("Invalid controller block encoding")
            if peer:
                return self.store.stage_peer_blocks(decoded)
            with self.store.lock:
                return self.store.chunks.put_many(decoded)
        return await asyncio.to_thread(persist)

    async def replicate_chunks(self, b, packet, targets):
        refs = state_blocks(packet["payload"]["state"])
        if refs is not None:
            receipts = {s["prefix"]: s for s in packet["payload"]["state"]["shards"] if s["kind"] == "_receipt"}
            results = await asyncio.gather(*(checkpoint_peer.replicate(self, target, b, refs, metrics, receipts, checkpoint_ref(packet))
                                              for target in targets), return_exceptions=True)
            for result in results:
                if isinstance(result, BaseException):
                    raise result

    async def lan_blocks(self, request):
        worker, epoch = self.connection, self.registered_epoch
        if not worker or not epoch or not request.secure or request.headers.get("Origin"):
            raise web.HTTPForbidden()
        token = checkpoint_peer.peer_token(self, worker, epoch)
        if not hmac.compare_digest(request.headers.get("Authorization", ""), "Bearer " + token):
            raise web.HTTPUnauthorized()
        op = request.match_info["op"]
        if op not in {"get", "chunk-put-many", "chunk-missing", "chunk-get", "chunk-get-many"}:
            raise web.HTTPNotFound()
        body = await request.clone(client_max_size=2 * UPLOAD_BATCH_BYTES).json()
        if not isinstance(body, dict) or body.get("service_id") != self.config["service_id"] or body.get("worker") != worker or (body.get("binding") or {}).get("boot_epoch") != epoch:
            raise web.HTTPConflict()
        kind = "checkpoint.get" if op == "get" else "checkpoint.chunk." + op.removeprefix("chunk-").replace("-", "_")
        result = await self.worker_reply(dict(body, type=kind, boot_epoch=epoch, **worker), worker, epoch)
        response = web.json_response(result, status=result["status"])
        if op in ("get", "chunk-get", "chunk-get-many"):
            # Catch-up pulls return a full manifest and base64-encoded SQLite
            # shards. Negotiate compression with the peer on that direction too.
            response.enable_compression()
        return response

    async def fetch_chunks(self, b, packet, source):
        await checkpoint_peer.pull_blocks(self, b, packet, source, legacy_restore=True)
        await self.validate(b)

    async def ensure_remote_custody(self, b, packet, targets, reaffirm):
        if targets or self.config.get("authority_kind") != "controller":
            return
        ref = checkpoint_ref(packet)
        if ref == reaffirm or getattr(self, "confirmed_controller_checkpoint", None) == (b, ref):
            return  # Re-attaching an independently confirmed immutable head.
        archive = getattr(self, "archive", None)
        if archive:
            archive.seed_candidate = None
            try:
                await archive.seal(b, packet)
            except (Fault, ClientError, OSError, ValueError, KeyError, asyncio.TimeoutError):
                self.replication = "degraded"
                raise CustodyPending() from None
            self.archive_recoverable = (b, ref)
        if not archive:
            self.replication = "degraded"
            raise CustodyPending()

    def defer_join_probe(self, binding, target, base, sizes):
        worker = target["worker_id"]
        key = self.replica_key(binding, target)
        previous, due, failed_sequence = self.join_probes.get(worker, (None, 0, None))
        now = time.monotonic()
        failed = previous == key and failed_sequence is not None
        if failed and now < due and base["sequence"] <= failed_sequence:
            # A newer owner root alone cannot establish peer progress.
            return True
        known = self.replica_blocks.get(key)
        # An unknown baseline still receives the normal discovery probe.
        changed = sizes.keys() - known if known is not None else ()
        if len(changed) <= UPLOAD_BATCH_BLOCKS and sum(sizes[k] for k in changed) <= UPLOAD_BATCH_BYTES:
            if failed:
                del self.join_probes[worker]
            return False
        # A newer verified peer base may still require many batches. The
        # independent pull stays active. Reassess certified one-batch deltas
        # immediately, without extending the existing periodic probe deadline.
        if previous == key and now < due:
            return True
        # Periodically check a large delta for blocks already staged by the
        # independent pull, even before the next complete root is acknowledged.
        self.join_probes[worker] = key, now + CATCHUP_LARGE_PROBE_S, None
        return previous != key

    async def custody_targets(self, b, packet, targets, joining, reaffirm):
        selected = targets
        if targets and joining and getattr(self, "archive", None):
            sizes = state_blocks(packet["payload"]["state"]) or {}
            selected = []
            for target in targets:
                base = joining.get((target["worker_id"], target["worker_incarnation"]))
                if base is None or not self.defer_join_probe(b, target, base, sizes):
                    selected.append(target)
        try:
            await self.ensure_remote_custody(b, packet, selected, reaffirm)
        except CustodyPending:
            if targets and not selected:
                # The archive is unavailable. Only a real peer ACK can admit
                # this root, with normal grant, transfer and witness checks.
                return targets
            raise
        return selected

    def witness_publication(self, body, packet, b, *, require_all):
        if (require_all or body["targets"] or self.config.get("authority_kind") != "controller"
                or self.witness_reference_epoch != b["boot_epoch"]):
            return body
        ref = checkpoint_ref(packet)
        lagging = getattr(self, "catching_up", ())
        if lagging and (getattr(self, "catchup_reference_epoch", None) != b["boot_epoch"]
                        or getattr(self, "archive_recoverable", None) != (b, ref)):
            return body
        payload = packet["payload"]
        publication = dict(body, checkpoint=ref, witness_reference={
            "scope_digest": payload["scope_digest"], "previous_digest": payload["previous_digest"]})
        if lagging:
            # Each peer independently fetches the signed packet and all of its
            # bytes. Only a sealed archive of this exact root can stand in now.
            publication["catchup_reference"] = dict(archived=ref, workers=[
                dict(worker_id=worker, worker_incarnation=incarnation) for worker, incarnation in sorted(lagging)])
        return publication

    async def publish_packet(self,b,packet,workers=None,require_all=False,*,reaffirm=None):
        await self.validate(b)
        controller = self.config.get("authority_kind") == "controller"
        if workers is None:
            if require_all and controller:
                _, workers = await self.status()
            else:
                workers = await self.publication_workers(b)
        joining = getattr(self, "push_bases", {}) if controller and not require_all else {}
        if controller and not require_all and getattr(self, "catching_up", ()):
            workers = {worker: row for worker, row in workers.items()
                       if (worker, row["worker_incarnation"]) not in self.catching_up
                       or (worker, row["worker_incarnation"]) in joining}
        targets=[row for worker,row in workers.items() if worker!=self.config["worker_id"]]
        if require_all and set(workers)!=set(self.config["replica_workers"]):
            raise Fault("Witness restart requires every configured replica",503)
        body={"binding":b,"local_durable":True,
              "checkpoint":dict(checkpoint_ref(packet),package=packet),"targets":targets}
        chunks_ready = False
        async def replicate(publication, recipients, *, transfer_budget=None):
            nonlocal chunks_ready
            if recipients:
                with metrics.checkpoint_stage("replicate_chunks"):
                    await asyncio.wait_for(self.replicate_chunks(b, packet, recipients), transfer_budget)
                chunks_ready = True
            with metrics.checkpoint_stage("replicate_request"):
                return await self.transport.request("/api/service-checkpoints/replicate", publication)

        acknowledged_targets = targets
        attempted_reference = False
        archive_probe = None
        transfer_budget = None
        # Capture the scheduled retry before custody_targets advances its
        # deadline. Fresh, unknown and normally responsive peers go first alone.
        due_peer = None
        if len(targets) == 1 and joining and getattr(self, "archive", None):
            peer = targets[0]
            probe = self.join_probes.get(peer["worker_id"])
            if ((peer["worker_id"], peer["worker_incarnation"]) in joining and probe
                    and probe[0] == self.replica_key(b, peer) and time.monotonic() >= probe[1]):
                due_peer = peer
        try:
            with metrics.checkpoint_stage("ensure_remote_custody"):
                targets = await self.custody_targets(b, packet, targets, joining, reaffirm)
            acknowledged_targets = targets
            body["targets"] = targets
            publication = self.witness_publication(body, packet, b, require_all=require_all)
            attempted_reference = "witness_reference" in publication
            joining_peer = any((t["worker_id"], t["worker_incarnation"]) in joining for t in targets)
            # Bound both the block transfer and the remote root receipt for a
            # speculative rejoin. A timeout alone never certifies byte custody.
            timeout = CATCHUP_PUSH_BUDGET_S if joining_peer else None
            if due_peer and targets == [due_peer]:
                # Keep one witness CAS. Stage the exact fallback in parallel with
                # this periodic rejoin attempt, which previously cost its entire
                # transfer budget before independent archive custody could start.
                archive_probe = asyncio.create_task(self.ensure_remote_custody(b, packet, [], reaffirm))
            # A registered replica can stall before it has received the bytes.
            # Bound only that transfer. Once the witness request starts it may
            # already have committed, even if its reply takes longer.
            if (controller and not require_all and len(targets) == 1 and not joining_peer
                    and getattr(self, "archive", None)
                    and self.config.get("replication_policy", "available-peers") == "available-peers"):
                transfer_budget = ACTIVE_PEER_TRANSFER_BUDGET_S
            reply = await asyncio.wait_for(replicate(publication, targets, transfer_budget=transfer_budget), timeout)
            self.replication="complete" if len(targets)+1==len(self.config["replica_workers"]) else "degraded"
        except CustodyPending:
            raise
        except (Fault,asyncio.TimeoutError,OSError) as failure:
            self.replica_blocks.clear()
            if require_all:
                raise
            if controller:
                if self.config.get("replication_policy", "available-peers") != "available-peers":
                    raise CheckpointError("Unsupported controller replication policy")
                # Refresh exact identities. Retry regular members. A peer that
                # is still catching up may use independent custody for this root.
                # Do not repeat a timed-out transfer to the same incarnation
                # before trying independent archive custody for this exact root.
                failed_peer = targets[0] if len(targets) == 1 and (
                        isinstance(failure, (OSError, asyncio.TimeoutError))
                        or getattr(failure, "status", 0) in (502, 503, 504, 507)) else None
                if failed_peer and not chunks_ready:
                    base = joining.get((failed_peer["worker_id"], failed_peer["worker_incarnation"]))
                    if base is not None:
                        self.join_probes[failed_peer["worker_id"]] = (
                            self.replica_key(b, failed_peer), time.monotonic() + CATCHUP_LARGE_PROBE_S, base["sequence"])
                current_workers = await self.publication_workers(b, refresh=True)
                acknowledged_targets = [row for worker,row in current_workers.items()
                                        if worker != self.config["worker_id"] and row != failed_peer and not (
                                            (worker, row["worker_incarnation"]) in joining and
                                            (worker, row["worker_incarnation"]) in self.catching_up)]
                try:
                    with metrics.checkpoint_stage("ensure_remote_custody"):
                        if archive_probe is not None and not acknowledged_targets:
                            await archive_probe
                        else:
                            await self.ensure_remote_custody(b, packet, acknowledged_targets, reaffirm)
                except CustodyPending:
                    if (transfer_budget is None or chunks_ready or acknowledged_targets
                            or not isinstance(failure, asyncio.TimeoutError)
                            or current_workers.get(failed_peer["worker_id"]) != failed_peer):
                        raise
                    # No archive proof. The same still-registered peer may be the
                    # only independent copy. Require its verified transfer and ACK.
                    await self.validate(b)
                    acknowledged_targets = [failed_peer]
                finally:
                    cached = getattr(self, "publication_membership", None)
                    if failed_peer and cached and failed_peer not in acknowledged_targets:
                        self.publication_membership = (cached[0], cached[1],
                            {worker: row for worker, row in cached[2].items() if row != failed_peer})
                publication = dict(body, targets=acknowledged_targets)
                if not attempted_reference and getattr(self, "catching_up", ()):
                    publication = self.witness_publication(publication, packet, b, require_all=False)
                # If metadata-only admission was rejected or its reply was lost,
                # use the same signed packet after refreshing membership. Never
                # advance locally on an ambiguous coordinator response.
                reply = await replicate(publication, acknowledged_targets)
                self.replication = ("complete" if len(acknowledged_targets) + 1 ==
                    len(self.config["replica_workers"]) else "degraded")
            else:
                # Retrying this immutable physical snapshot cannot replay a command.
                reply=await self.transport.request("/api/service-checkpoints/replicate",
                                                   dict(body,targets=[]))
                self.replication="degraded"
                acknowledged_targets = []
        finally:
            if archive_probe is not None:
                archive_probe.cancel()
                await asyncio.gather(archive_probe, return_exceptions=True)
        await self.validate(b)
        reference = checkpoint_ref(packet)
        if (reply.get("binding")!=b or not same_ref(reply.get("head"),reference)
                or not same_ref(reply.get("checkpoint"), reference)
                or reply["head"].get("boot_epoch")!=b["boot_epoch"]):
            raise Fault("Witness did not acknowledge this exact durable checkpoint",503)
        acknowledgements = reply.get("acknowledgements", [])
        expected = {(target["worker_id"], target["worker_incarnation"])
                    for target in acknowledged_targets}
        actual = set()
        for acknowledgement in acknowledgements:
            key = (acknowledgement.get("worker_id"), acknowledgement.get("worker_incarnation"))
            if (key in actual or acknowledgement.get("durable") is not True or
                    not same_ref(acknowledgement.get("checkpoint"), reference)):
                raise Fault("Witness returned an invalid durable replica acknowledgement", 503)
            actual.add(key)
        if actual != expected:
            raise Fault("Witness acknowledgement set differs from requested replicas", 503)
        if getattr(self, "catching_up", ()) and not require_all:
            self.catching_up.difference_update(actual)
            for identity in actual:
                self.push_bases.pop(identity, None)
            if self.catching_up:
                self.replication = "catching_up"
        if not acknowledged_targets and not getattr(self, "catching_up", ()):
            self.replica_blocks.clear()
        refs = state_blocks(packet["payload"]["state"]) if acknowledged_targets else None
        if refs is not None:
            self.replica_blocks = {self.replica_key(b, target): set(refs)
                                   for target in acknowledged_targets}
        archived = (not acknowledged_targets and getattr(self, "archive_recoverable", None)
                    == (b, reference))
        if archived and reply.get("owner_only_witness_reference") is not True:
            raise CustodyPending()
        if controller:
            await asyncio.to_thread(self.store.published, reference, transfer_binding=b,
                                    lagging=bool(getattr(self, "catching_up", ())))
        else:
            await asyncio.to_thread(self.store.published, reference)
        if controller:
            self.witness_reference_epoch = (b["boot_epoch"]
                if reply.get("owner_only_witness_reference") is True else None)
            self.catchup_reference_epoch = (b["boot_epoch"]
                if reply.get("archived_catchup_reference") is True else None)
            if archived:
                self.replication = "archived"
                if (self.archive_gc is None or self.archive_gc.done()) and time.monotonic() >= self.archive.collect_at:
                    async def collect():
                        with contextlib.suppress(Fault, ClientError, ValueError, OSError, asyncio.TimeoutError):
                            await self.archive.collect(b, reference)
                    self.archive_gc = asyncio.create_task(collect())
            self.confirmed_controller_checkpoint = (b, reference)
            if self.config.get("checkpoint_archive_seed") is True and self.archive:
                self.archive.seed_candidate = (b, packet) if acknowledged_targets else None
            # Recheck even an idle root so a returning helper can catch up.
            self.controller_checkpoint_refresh_at = time.monotonic() + 60
        return reply

    async def prepare(self, request):
        standby = getattr(self, 'standby', None)
        if standby:
            await self.validate(binding(request.get('binding')))
            async with standby.preparation():
                return await self._prepare(request, standby)
        if self.config.get("authority_kind") == "controller":
            await self.validate(binding(request.get("binding")))
            if await asyncio.to_thread(prepared_seed_marker, self.config["authority_home"]):
                return await self._prepare(request, None)
        return await self._prepare_without_standby(request)

    async def _prepare_without_standby(self, request):
        b = binding(request.get('binding'))
        await self.validate(b)
        async with self.lock:
            prior = await asyncio.to_thread(self.store.receipt, request)
            phase = await asyncio.to_thread(self.store.phase)
            if prior and phase and (phase['binding'] == b):
                await self.validate(b)
                return prior
            observed, workers = await self.status()
            head = observed.get('head')
            heads = {}
            for row in observed.get('workers', []):
                if row.get('status') != 200 or row.get('result', {}).get('durable') is not True:
                    continue
                ref = row.get('checkpoint')
                retained = row.get('result', {}).get('retained', [])
                if head:
                    ref = next((v for v in [ref] + retained if same_ref(v, head)), ref)
                if ref:
                    heads[row['worker_id']] = ref
            own = await asyncio.to_thread(self.store.head)
            if own:
                try:
                    local_packet = await asyncio.to_thread(self.store.packet)
                    await asyncio.to_thread(self.store.require_chunks, local_packet['payload']['state'])
                except CheckpointError:
                    own = None
            if own:
                if head:
                    local_refs = await asyncio.to_thread(self.store.retained)
                    own = next((v for v in local_refs if same_ref(v, head)), own)
                heads[self.config['worker_id']] = own
            if head and head.get('boot_epoch') == b['boot_epoch'] and self.archive and (not any((same_ref(ref, head) for ref in heads.values()))):
                heads[self.config['worker_id']] = await self.archive.restore(b, head)
            selected = select_current(self.config['service_id'], head, heads, self.config['replica_workers'], b['boot_epoch'])
            ref = selected['head']
            try:
                try:
                    packet = await asyncio.to_thread(self.store.get, ref)
                except CheckpointError:
                    source = workers.get(selected['source'])
                    if source is None:
                        raise Fault('Current checkpoint source is unavailable', 503)
                    reply = await self.transport.request('/api/service-checkpoints/get', {'service_id': self.config['service_id'], 'worker': source, 'checkpoint': ref})
                    if not same_ref(reply.get('checkpoint'), ref) or reply.get('status') != 200:
                        raise Fault('Checkpoint reply does not match selected witness', 503)
                    packet = reply['result']['package']
                await self.fetch_chunks(b, packet, workers.get(selected['source']))
                await asyncio.to_thread(self.store.retain, packet)
            except (Fault, CheckpointError, ChunkError, ClientError, OSError, asyncio.TimeoutError):
                if not self.archive or not head or (not same_ref(head, ref)):
                    raise
                await self.archive.restore(b, head)
                packet = await asyncio.to_thread(self.store.get, ref)
            await self.validate(b)
            await asyncio.to_thread(lambda: restore_state(self.config['authority_home'], self.config['private_dir'], packet, self.config, self.store.chunks.get))
            await self.validate(b)
            await asyncio.to_thread(self.store.select_witnessed, ref)
            if self.config.get('authority_kind') == 'controller':
                await self.seed_verified_blocks(b, observed, workers)
                if not selected['reestablish']:
                    responsive = {row['worker_id'] for row in observed['workers'] if row.get('status') == 200 and (row.get('result') or {}).get('durable') is True}
                    workers = {worker: target for worker, target in workers.items() if worker == self.config['worker_id'] or worker in responsive}
            await self.publish_packet(b, packet, workers, require_all=selected['reestablish'], reaffirm=ref if head and same_ref(head, ref) else None)
            await self.validate(b)
            return await asyncio.to_thread(self.store.prepare, request, ref)

    async def _prepare(self, request, standby):
        b = binding(request.get('binding'))
        async with self.lock:
            await self.validate(b)
            prior = await asyncio.to_thread(self.store.receipt, request)
            phase = await asyncio.to_thread(self.store.phase)
            if prior and phase and (phase['binding'] == b):
                if standby:
                    await prepare_disk(standby.replay, b, phase['checkpoint'])
                elif self.config.get('authority_kind') == 'controller':
                    await asyncio.to_thread(verify_replayed_prepare, self.config['authority_home'], b, phase['checkpoint'])
                await self.validate(b)
                return prior
            observed, workers = await self.status()
            head = observed.get('head')
            heads = {}
            for row in observed.get('workers', []):
                if row.get('status') != 200 or row.get('result', {}).get('durable') is not True:
                    continue
                ref = row.get('checkpoint')
                retained = row.get('result', {}).get('retained', [])
                if head:
                    ref = next((v for v in [ref] + retained if same_ref(v, head)), ref)
                if ref:
                    heads[row['worker_id']] = ref
            own = await asyncio.to_thread(self.store.head)
            if own:
                try:
                    local_packet = await asyncio.to_thread(self.store.packet)
                    await asyncio.to_thread(self.store.require_chunks, local_packet['payload']['state'])
                except CheckpointError:
                    own = None
            if own:
                if head:
                    local_refs = await asyncio.to_thread(self.store.retained)
                    own = next((v for v in local_refs if same_ref(v, head)), own)
                heads[self.config['worker_id']] = own
            if head and head.get('boot_epoch') == b['boot_epoch'] and self.archive and (not any((same_ref(ref, head) for ref in heads.values()))):
                heads[self.config['worker_id']] = await self.archive.restore(b, head)
            selected = select_current(self.config['service_id'], head, heads, self.config['replica_workers'], b['boot_epoch'])
            ref = selected['head']
            try:
                try:
                    packet = await asyncio.to_thread(self.store.get, ref)
                except CheckpointError:
                    source = workers.get(selected['source'])
                    if source is None:
                        raise Fault('Current checkpoint source is unavailable', 503)
                    reply = await self.transport.request('/api/service-checkpoints/get', {'service_id': self.config['service_id'], 'worker': source, 'checkpoint': ref})
                    if not same_ref(reply.get('checkpoint'), ref) or reply.get('status') != 200:
                        raise Fault('Checkpoint reply does not match selected witness', 503)
                    packet = reply['result']['package']
                await self.fetch_chunks(b, packet, workers.get(selected['source']))
                await asyncio.to_thread(self.store.retain, packet)
            except (Fault, CheckpointError, ChunkError, ClientError, OSError, asyncio.TimeoutError):
                if not self.archive or not head or (not same_ref(head, ref)):
                    raise
                await self.archive.restore(b, head)
                packet = await asyncio.to_thread(self.store.get, ref)
            await self.validate(b)
            target, routing = await asyncio.to_thread(standby.choose, b, ref, packet) if standby else (self.config, None)
            held = contextlib.ExitStack()
            home = target['authority_home']
            try:
                directory_fd = await prepare_disk(held.enter_context, preparing_home(home)) if standby else None
                seeded = target.get('authority_kind') == 'controller' and await prepare_disk(claim_seed, home, directory_fd)

                def open_sealed():
                    locked = open_handoff(target, packet, self.store.chunks.get)
                    if locked:
                        held.callback(locked.close)
                    return locked
                locked = await prepare_disk(open_sealed) if seeded else None
                if not locked:
                    await prepare_disk(lambda: restore_state(target['authority_home'], target['private_dir'], packet, target, self.store.chunks.get))
                await self.validate(b)
                await prepare_disk(self.store.select_witnessed, ref)
                if self.config.get('authority_kind') == 'controller':
                    await self.seed_verified_blocks(b, observed, workers)
                    if not selected['reestablish']:
                        responsive = {row['worker_id'] for row in observed['workers'] if row.get('status') == 200 and (row.get('result') or {}).get('durable') is True}
                        workers = {worker: target for worker, target in workers.items() if worker == self.config['worker_id'] or worker in responsive}
                if locked:
                    await prepare_disk(locked.check)
                await self.publish_packet(b, packet, workers, require_all=selected['reestablish'], reaffirm=ref if head and same_ref(head, ref) else None)
                await self.validate(b)
                if locked:
                    await prepare_disk(locked.check)
                if seeded:
                    await prepare_disk(record_validated_seed, target['authority_home'], b, ref['digest'], directory_fd)
                    await self.validate(b)
                if standby:
                    await prepare_disk(standby.intent, routing)
                response = await prepare_disk(self.store.prepare, request, ref)
                if standby:
                    await prepare_disk(standby.finish, routing)
                return response
            finally:
                await prepare_disk(held.close)

    async def confirm_read_baseline(self, body):
        b = binding(body.get("binding"))
        await self.validate(b)
        async with self.lock:
            phase = await asyncio.to_thread(self.store.phase)
            if (self.config.get("authority_kind") != "controller" or not phase or phase["binding"] != b
                    or phase["checkpoint"] != body.get("checkpoint")):
                raise Fault("Read activation lacks its exact prepared controller checkpoint", 409)
            observed, _ = await self.status()
            head = observed.get("head") or {}
            if head.get("binding") != b or head.get("boot_epoch") != b["boot_epoch"]:
                raise Fault("Read activation requires a current bound witness head", 409)

            def verify():
                packet = self.store.get(head)
                payload = self.store.verify(packet)
                def read_shard(shard):
                    return b"".join(self.store.chunks.get(block["digest"]) for block in shard["blocks"])
                if (not same_ref(checkpoint_ref(packet), head) or payload["state"].get("format") != STATE_FORMAT
                        or controller_read_state(payload["state"], read_shard) != body.get("read_state")):
                    raise Fault("Restored controller data differs from the witnessed state", 409)
                self.store.require_chunks(payload["state"])
                return checkpoint_ref(packet)

            ref = await asyncio.to_thread(verify)
            await self.validate(b)
            return {"checkpoint": ref, "binding": b}

    async def publish(self,body):
        b=binding(body.get("binding"))
        await self.validate(b)
        async with self.lock:
            phase=await asyncio.to_thread(self.store.phase)
            if not phase or phase["binding"]!=b:
                raise Fault("No exact prepared local authority",409)
            state=body.get("state")
            if (not isinstance(state,dict) or state.get("authority")!=self.config["authority_id"]
                    or state.get("site")!=self.config["site"]):
                raise Fault("Wrong logical service state",403)
            if self.config.get("authority_kind") == "controller" and state.get("format") != STATE_FORMAT:
                raise Fault("Controller authority requires a complete shard root", 409)
            if self.config.get("authority_kind") == "controller" and (
                    self.unsettled_root or self.confirmed_controller_checkpoint is None):
                # An earlier CAS may have succeeded despite a lost reply. Rebase
                # the snapshot on the exact witnessed root, never on a local draft.
                observation, current = await self.status()
                if (self.unsettled_root and not self.archive
                        and not set(current).difference((self.config["worker_id"],))):
                    raise CustodyPending()
                base = observation.get("head")
                if base:
                    draft = await asyncio.to_thread(self.store.packet)
                    payload = (draft or {}).get("payload", {})
                    if (payload.get("previous_digest") != base["digest"] or payload.get("state") != state
                            or payload.get("binding") != b):
                        await asyncio.to_thread(self.store.select_witnessed, base)
            with metrics.checkpoint_stage("local_checkpoint"):
                packet=await asyncio.to_thread(self.store.advance,state,b)
            ref = checkpoint_ref(packet)
            workers = None
            if self.confirmed_controller_checkpoint == (b, ref):
                if time.monotonic() < self.controller_checkpoint_refresh_at:
                    return {"checkpoint": ref, "replication": self.replication}
                # Verify that the witness and every current helper still have this
                # exact root. A reconnecting or lagging replica still receives it.
                status, workers = await self.status()
                head = status.get("head") or {}
                retained = {row["worker_id"] for row in status["workers"]
                            if row.get("status") == 200 and row.get("result", {}).get("durable") is True
                            and same_ref(row.get("checkpoint"), ref)}
                if (self.config["worker_id"] in workers and set(workers) <= retained
                        and head.get("binding") == b and head.get("boot_epoch") == b["boot_epoch"]
                        and same_ref(head, ref)):
                    await self.validate(b)
                    self.controller_checkpoint_refresh_at = time.monotonic() + 60
                    self.replication = ("complete" if set(workers) == set(self.config["replica_workers"])
                                        else "archived" if self.archive_recoverable == (b, ref) else "degraded")
                    return {"checkpoint": ref, "replication": self.replication}
                await self.seed_verified_blocks(b, status, workers)
            self.unsettled_root = True
            reply=await self.publish_packet(b,packet,workers)
            self.unsettled_root = False
            return {"checkpoint":reply["checkpoint"],"replication":self.replication}

    async def fence(self,body):
        b=binding(body)
        await self.validate(b)
        phase=await asyncio.to_thread(self.store.phase)
        proof=body.get("prepared_state",{})
        if (not phase or phase["binding"]!=b or proof.get("checkpoint")!=phase["checkpoint"]
                or proof.get("binding")!=b):
            raise Fault("Physical fence lacks exact prepared state",409)
        if phase.get("fence"):
            return phase["fence"]
        name=container_name({"id":b["service_id"],"revision":b["manifest_revision"]},
                            b["worker_id"],b["worker_incarnation"],b)
        url=self.config["child_url_template"].format(
            container_name=name,service_id=b["service_id"],
            incarnation=b["worker_incarnation"][:8],grant=b["grant_token"][:8])
        reply=await local_rpc(self.session,url+"/fence",self.token,{"binding":b},
                              self.config.get("request_timeout_s",15))
        await self.validate(b)
        if reply.get("binding")!=b or reply.get("checkpoint")!=phase["checkpoint"]:
            raise Fault("Child fence response is stale",409)
        return await asyncio.to_thread(self.store.record_fence,b,phase["checkpoint"],reply)

    async def activate(self,body):
        b=binding(body.get("binding"))
        await self.validate(b)
        # Coordinator effect readiness must already acknowledge the same fence.
        await self.transport.validate(b,preparing=False)
        return await asyncio.to_thread(self.store.activate,body)

    def verify_health_checkpoint(self):
        packet = self.store.packet()
        if packet is None:
            return None
        self.store.require_chunks(packet["payload"]["state"])
        return checkpoint_ref(packet)

    async def watch_checkpoint_health(self):
        # A supervisor heartbeat must not compete for the database and every
        # checkpoint block while the helper is preparing or publishing state.
        # A recording of verified durable bytes is bounded by the helper's
        # existing RPC budget. Operations still verify their exact root.
        timeout = self.config.get("request_timeout_s", 15)
        while True:
            try:
                head = await asyncio.to_thread(self.verify_health_checkpoint)
                self.health_proof = (head, time.monotonic() + timeout) if head else None
            except (CheckpointError, OSError, sqlite3.Error):
                self.health_proof = None
            await asyncio.sleep(timeout / 3)

    async def health(self, request):
        if self.config.get("authority_kind") == "controller":
            proof = self.health_proof
            head = proof[0] if proof and time.monotonic() < proof[1] else None
        else:
            try:
                head = await asyncio.to_thread(self.verify_health_checkpoint)
            except CheckpointError:
                head = None
        ready=bool(head and self.connection)
        return web.json_response({"ready":ready,"checkpoint":head,
                                  "replication":self.replication},status=200 if ready else 503)

    async def handle(self,request):
        if request.headers.get("Origin") or not hmac.compare_digest(
                request.headers.get("Authorization",""),"Bearer "+self.token):
            raise web.HTTPUnauthorized()
        try:
            body=await request.json()
            if request.path=="/fence":
                value=await self.fence(body)
            elif body.get("operation")=="prepare":
                value=await self.prepare(body)
            elif body.get("operation")=="activate":
                value=await self.activate(body)
            elif body.get("operation") == "confirm_read_baseline":
                value = await self.confirm_read_baseline(body)
            elif body.get("operation")=="publish":
                value=await self.publish(body)
            elif body.get("operation")=="chunk_missing":
                value=await self.chunk_missing(body)
            elif body.get("operation")=="chunk_put":
                value=await self.chunk_put(body)
            elif body.get("operation")=="chunk_put_many":
                value=await self.chunk_put_many(body)
            elif body.get("operation")=="status":
                b=binding(body.get("binding"))
                await self.validate(b)
                phase=await asyncio.to_thread(self.store.phase)
                if not phase or phase["binding"]!=b:
                    raise Fault("Superseded local service phase",409)
                value=dict(phase,generation_floors=await asyncio.to_thread(
                    self.store.generation_floors,self.config.get("resources", [])),
                    replication=self.replication)
                if self.config.get("authority_kind") == "controller":
                    from .provenance import component
                    value["checkpoint_helper"] = component()
                    value["chunk_put_many"] = True
                    value["recoverable_checkpoint"] = True
            else:
                raise Fault("Unknown service adapter operation",400)
            return web.json_response(value,headers={"Cache-Control":"no-store"})
        except CustodyPending as error:
            return web.json_response({"error": str(error), "code": "checkpoint_custody_pending"}, status=503)
        except (CheckpointError,ChunkError,Fault,KeyError,TypeError,ValueError) as error:
            return web.json_response({"error":str(error)},status=getattr(error,"status",409))
        except (asyncio.TimeoutError,OSError):
            return web.json_response({"error":"Service transport is unavailable"},status=503)

    async def worker_reply(self,message,worker,registered_epoch=None):
        b=message.get("binding")
        ref=message.get("checkpoint") or {}
        reply=dict(type="checkpoint_result",id=message.get("id"),
                   worker_id=worker["worker_id"],worker_incarnation=worker["worker_incarnation"],
                   boot_epoch=message.get("boot_epoch"),binding=b,
                   service_id=self.config["service_id"],
                   checkpoint=None,status=200,result={"durable":True})
        try:
            if (message.get("service_id") != self.config["service_id"] or
                    message.get("worker_id") != worker["worker_id"] or
                    message.get("worker_incarnation") != worker["worker_incarnation"] or
                    (b is not None and binding(b)["service_id"] != self.config["service_id"])):
                raise Fault("Helper RPC belongs to another service or supervisor",403)
            if registered_epoch is None:
                registered_epoch = (await self.transport.request("/api/service-coordinator/status"))["boot_epoch"]
            if registered_epoch != message.get("boot_epoch") or (b and b.get("boot_epoch") != registered_epoch):
                raise Fault("Stale helper RPC epoch",409)
            if message["type"] in ("checkpoint.chunk.put", "checkpoint.chunk.get",
                                     "checkpoint.chunk.missing", "checkpoint.chunk.put_many", "checkpoint.chunk.get_many"):
                await self.transport.validate(binding(b))
                if message["type"] == "checkpoint.chunk.put":
                    block = message.get("chunk")
                    if (not isinstance(block, dict) or not isinstance(block.get("data"), str) or
                            len(block["data"]) > ((BLOCK_BYTES + 2) // 3) * 4):
                        raise CheckpointError("Invalid bounded block upload")
                    reply["result"] = await asyncio.to_thread(self.store_block, block, peer=True)
                elif message["type"] == "checkpoint.chunk.put_many":
                    reply["result"] = {"receipts": await self.store_batch(message.get("blocks"), peer=True, copy_binding=b)}
                elif message["type"] == "checkpoint.chunk.get_many":
                    reply["result"] = {"blocks": await asyncio.to_thread(
                        checkpoint_peer.read_batch, self, message.get("blocks"),
                        binding=b if all(b.get(k) == v for k, v in worker.items()) else None,
                        reference=message.get("offered_checkpoint"), session=worker,
                        receipt_basis=message.get("receipt_basis"))}
                elif message["type"] == "checkpoint.chunk.get":
                    key = valid_digest(message.get("chunk", {}).get("digest"))
                    raw = await self._chunk_call("get", key)
                    reply["result"] = {"digest": key, "bytes": len(raw),
                        "data": base64.b64encode(raw).decode("ascii")}
                else:
                    keys = message.get("digests")
                    if not isinstance(keys, list) or len(keys) > 256:
                        raise CheckpointError("Bounded missing-block query required")
                    for key in keys:
                        valid_digest(key)
                    reply["result"] = {"missing": await self._chunk_call("missing", keys)}
            elif message["type"]=="checkpoint.published":
                await self.transport.validate(binding(b))
                await asyncio.to_thread(self.store.published, ref)
                reply["checkpoint"] = ref
            elif message["type"]=="checkpoint.put":
                await self.transport.validate(binding(b))
                packet=ref["package"]
                if not same_ref(ref,checkpoint_ref(packet)):
                    raise Fault("Checkpoint payload reference mismatch",409)
                await asyncio.to_thread(self.store.retain, packet,
                    peer=self.config.get("authority_kind") == "controller")
                await self.transport.validate(binding(b))
                reply["checkpoint"]=checkpoint_ref(packet)
            elif message["type"]=="checkpoint.get":
                if b is None:
                    packet=await asyncio.to_thread(self.store.get,ref)
                else:
                    if any(b.get(k) != v for k, v in worker.items()):
                        raise Fault("Transfer root must be served by the grant owner",403)
                    await self.transport.validate(binding(b))
                    packet=await asyncio.to_thread(self.store.transfer_packet,ref,b)
                    await self.transport.validate(binding(b))
                reply["checkpoint"]=checkpoint_ref(packet)
                reply["result"]["package"]=packet
            elif message["type"]=="checkpoint.status":
                packet = await asyncio.to_thread(self.store.packet)
                if packet:
                    await asyncio.to_thread(self.store.require_chunks, packet["payload"]["state"])
                reply["checkpoint"]=checkpoint_ref(packet) if packet else None
                reply["result"]["retained"]=await asyncio.to_thread(self.store.retained)
            else:
                raise Fault("Unknown helper operation",400)
            if message.get("receipt_copy_v1") is True and message["type"] in (
                    "checkpoint.get", "checkpoint.chunk.missing", "checkpoint.chunk.put_many"):
                reply["result"]["receipt_copy_v1"] = True
        except (CheckpointError,ChunkError,Fault,KeyError,TypeError,ValueError) as error:
            reply.update(status=getattr(error,"status",409),error=str(error),result={})
        except (asyncio.TimeoutError,OSError):
            reply.update(status=503,error="Helper validation unavailable",result={})
        return reply

    async def watch_incarnation(self,ws,worker):
        # The supervisor and state helper have independent lifetimes. No RPC
        # arrives on an obsolete registration, so inspect ownership separately.
        failures = 0
        while not ws.closed:
            interval = 10 if self.config.get("authority_kind") == "controller" else 1
            await asyncio.sleep(self.config.get("incarnation_check_s", interval))
            try:
                status, workers = await self.workers()
            except (Fault, ClientError, OSError, asyncio.TimeoutError, ValueError):
                failures += 1
                if failures < 3:
                    continue
            else:
                failures = 0
                if workers.get(worker["worker_id"]) == worker and status["boot_epoch"] == self.registered_epoch:
                    continue
            await ws.close()
            return

    async def worker_loop(self):
        while True:
            try:
                status,workers=await self.workers()
                worker=workers.get(self.config["worker_id"])
                if not worker:
                    await asyncio.sleep(1)
                    continue
                origin=self.transport.origin
                url="wss://"+urlsplit(origin).netloc+"/service-worker/"+worker["worker_id"]+"/connect"
                async with self.session.ws_connect(url,
                    headers={"Authorization":"Bearer "+self.transport.key},
                    heartbeat=15,compress=15,max_msg_size=MAX_BODY) as ws:
                    await ws.send_json(dict(type="register",
                        service_id=self.config["service_id"], **checkpoint_peer.advertisement(self.config),
                        **({"membership_updates": True, "pull_catchup": True} if self.config.get("authority_kind") == "controller"
                           else {"scoped_checkpoint_gc": True}), **worker))
                    registered=await ws.receive_json(timeout=self.config.get("request_timeout_s",15))
                    if (not isinstance(registered,dict) or registered.get("type")!="registered" or
                            registered.get("protocol")!=PROTOCOL or
                            registered.get("service_id")!=self.config["service_id"] or
                            registered.get("worker_id")!=worker["worker_id"] or
                            registered.get("worker_incarnation")!=worker["worker_incarnation"] or
                            registered.get("boot_epoch")!=status["boot_epoch"]):
                        raise Fault("Exact scoped helper registration required",503)
                    self.connection=worker
                    self.registered_epoch = registered["boot_epoch"]
                    running = set()
                    changed, latest = asyncio.Event(), {}
                    catchup = asyncio.create_task(checkpoint_peer.catch_up_loop(
                        self, ws, worker, registered["boot_epoch"], changed, latest))
                    async def respond(message):
                        reply = await self.worker_reply(message, worker, registered["boot_epoch"])
                        await ws.send_json(reply)
                    monitor=asyncio.create_task(self.watch_incarnation(ws,worker))
                    try:
                        async for event in ws:
                            if event.type!=WSMsgType.TEXT:
                                if event.type in (WSMsgType.CLOSE,WSMsgType.CLOSED,WSMsgType.ERROR):
                                    break
                                continue
                            message=json.loads(event.data)
                            if message.get("type")=="registered":
                                continue
                            if message.get("type") == "checkpoint.catch_up":
                                if self.config.get("authority_kind") == "controller":
                                    latest["head"] = message
                                    changed.set()
                                continue
                            if message.get("type") == "membership_changed":
                                self.transport.invalidate_membership()
                                self.membership_dirty = True
                                self.controller_checkpoint_refresh_at = 0
                                self.lan_peers.clear()
                                continue
                            if len(running) >= 4:
                                done, running = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
                                for task in done:
                                    task.result()
                            running.add(asyncio.create_task(respond(message)))
                    finally:
                        monitor.cancel()
                        catchup.cancel()
                        await asyncio.gather(catchup, return_exceptions=True)
                        for task in running:
                            task.cancel()
                        await asyncio.gather(*running, return_exceptions=True)
                        with contextlib.suppress(asyncio.CancelledError):
                            await monitor
            except asyncio.CancelledError:
                raise
            except Exception as error:
                LOG.warning("Checkpoint helper reconnect: %s",type(error).__name__)
            finally:
                self.connection=None
            await asyncio.sleep(1)


class ControllerAdmission:
    """Bound shared reader capacity and resource backlogs across local and cloud RPC."""
    def __init__(self, daemon):
        self.daemon = daemon
        self.outstanding = Counter()
        self.resources = Counter()
        self.semaphores = {}
        self.readers = asyncio.Semaphore(16)
        self.limit = 64

    def reserve(self, message, band, key):
        limit = min(self.limit, self.daemon.config.get("admission_band_limits", {}).get(band, 32))
        per_key = self.daemon.config.get('admission_resource_limit', 8)
        if band == 'fresh_consumer':
            per_key = self.daemon.config.get('fresh_subscribers_per_lease', 24)
        if self.outstanding[band] >= limit or key is not None and self.resources[key] >= per_key:
            reply = self.daemon.authority_response(message, self.daemon.binding)
            reply.update(status=429, error="Managed controller is busy", band=band, retry_after=1)
            return reply
        self.outstanding[band] += 1
        if key is not None:
            self.resources[key] += 1
        return None

    def release(self, band, key):
        self.outstanding[band] -= 1
        if key is not None:
            self.resources[key] -= 1
            if not self.resources[key]:
                del self.resources[key]

    async def dispatch(self, message, band, received, timeout):
        deadline = received + timeout
        reading = read_only(message)
        try:
            if band in ('fresh_consumer', 'fresh_provider_wait', 'fresh_provider_sample'):
                # Sleeping subscribers and provider waits never occupy SQLite read slots.
                semaphore = self.semaphores.setdefault(band, asyncio.Semaphore(32))
            elif reading:
                semaphore = self.readers
            else:
                semaphore = self.semaphores.setdefault(band, asyncio.Semaphore(
                    1 if band == "event_management" else 16))
            if semaphore.locked():
                await asyncio.wait_for(semaphore.acquire(), max(0, deadline - time.monotonic()))
            else:
                await semaphore.acquire()
            try:
                with metrics.dispatch(band, received, read_only=reading):
                    return await self.daemon.dispatch(message, deadline=deadline)
            finally:
                semaphore.release()
        except asyncio.TimeoutError:
            reply = self.daemon.authority_response(message, self.daemon.binding)
            reply.update(status=503, error="Managed controller request expired before dispatch")
            return reply
        except Exception:
            LOG.exception("Controller dispatch failed for band=%s", band)
            reply = self.daemon.authority_response(message, self.daemon.binding)
            reply.update(status=500, error="Controller request failed")
            return reply


class AuthorityDaemon:
    def __init__(self,config,session):
        self.config,self.session=config,session
        self.binding=env_binding()
        self.transport=Transport(session,config)
        self.token=secret(config["helper_key_file"])
        self.url=os.environ.get("BIOME_SERVICE_ADAPTER_URL") or config["adapter_url"]
        controller=config.get("authority_kind")=="controller"
        runtime = dict(config, site_rollback_journal=
            os.environ.get("BIOME_SITE_ROLLBACK_JOURNAL",
                           "1" if config.get("site_rollback_journal") else "0") == "1") if controller else None
        self.app=Application(config["authority_home"],controller_runtime=runtime)
        authority_type=ControllerAuthority if controller else ScopedAuthority
        self.authority=authority_type(self.app,config,self.binding)
        from .controller_stream_lifecycle import stream_publishers
        self.authority.stream_publishers = stream_publishers(self)
        self.lock=asyncio.Lock()
        self.event_lock=asyncio.Lock()
        self.connected=False
        self.events=None
        self.confirmed_controller_publication = None
        self.confirmed_scoped_publication = None
        self.read_only_checkpoint = None
        self.controller_publication_refresh_at = 0
        self.execution = ManagedExecution(self) if controller else None
        self.last_generation = None
        self.publication_session = None
        if controller and config.get("event_authorize_url"):
            from .controller_events import ManagedEvents
            self.events=ManagedEvents(self)
            self.authority.events=self.events

    async def helper(self,operation,**kw):
        publication = operation in ("publish", "chunk_missing", "chunk_put_many", "chunk_put")
        session = getattr(self, "publication_session", None) if publication else None
        return await local_rpc(session or self.session,self.url,self.token,
            dict(operation=operation,binding=self.binding,**kw),
            15 if publication else self.config.get("request_timeout_s",15),self.config.get("adapter_ca_file"))

    async def phase(self):
        phase = await self.helper("status")
        self.checkpoint_bulk_upload = phase.get("chunk_put_many") is True
        self.recoverable_checkpoint = phase.get("recoverable_checkpoint") is True
        if hasattr(self, "app"):
            self.app.checkpoint_helper_release = phase.get("checkpoint_helper")
        return phase

    async def publish(self):
        if self.config.get("authority_kind")=="controller":
            if getattr(self, "recoverable_checkpoint", None) is False:
                raise CustodyPending()  # Older helpers may commit an owner-only digest.
            from .controller_checkpoint import publish_controller
            if (self.confirmed_controller_publication is not None
                    and time.monotonic() < self.controller_publication_refresh_at
                    and not await asyncio.to_thread(self.authority.checkpoint_is_dirty)):
                return self.confirmed_controller_publication
            # A failed or uncertain publication must not reuse an earlier ACK,
            # even when snapshot construction already consumed the dirty list.
            self.confirmed_controller_publication = None
            metrics.publish_attempt()
            with metrics.checkpoint_stage("publish_controller"):
                result = await publish_controller(self)
            # This snapshot came from the exact transaction that constructed
            # the root. Tell the router only after its durable publication.
            for publisher in getattr(self.authority, "stream_publishers", {}).values():
                publisher.published(self.authority.checkpoint_streams)
            self.confirmed_controller_publication = result
            self.read_only_checkpoint = None
            self.controller_publication_refresh_at = time.monotonic() + 60
            return result
        state, streams = await asyncio.to_thread(self.authority.publication_snapshot)
        # Scoped snapshots are independent complete record sets. The signed
        # helper receipt is reusable only for that exact state and grant. A
        # periodic refresh still brings an idle, rejoining replica up to date.
        confirmed = self.confirmed_scoped_publication
        if (confirmed and confirmed["binding"] == self.binding and confirmed["state"] == state
                and time.monotonic() < confirmed["refresh_at"]):
            result = confirmed["receipt"]
        else:
            # A timed-out publish may have advanced the witness. Invalidate
            # before awaiting it, even if a later mutation restores old values.
            self.confirmed_scoped_publication = None
            result = await self.helper("publish", state=state)
            self.confirmed_scoped_publication = dict(binding=dict(self.binding), state=state,
                refresh_at=time.monotonic() + 60, receipt=result)
        for publisher in self.authority.stream_publishers.values():
            publisher.published(streams)
        return result

    async def publish_fence(self, checkpoint):
        try:
            await self.publish()
        except CustodyPending:
            if self.config.get("authority_kind") != "controller":
                raise
            def read_state():
                return controller_read_state(self.authority.snapshot(),
                                             lambda shard: self.authority.snapshot_chunk(shard["digest"]))
            fingerprint = await asyncio.get_running_loop().run_in_executor(self.execution.writer, read_state)
            proof = await self.helper("confirm_read_baseline", checkpoint=checkpoint, read_state=fingerprint)
            if proof.get("binding") != self.binding or not (proof.get("checkpoint") or {}).get("digest"):
                raise Fault("Controller read activation lacks a bound witness receipt", 409)
            self.read_only_checkpoint = proof["checkpoint"]
            self.execution.custody_unavailable = True
            self.execution.dirty(witnessed=True)

    async def start_fences(self):
        # Controller phase reads already validate this grant with the coordinator.
        if self.config.get("authority_kind") != "controller":
            await self.transport.validate(self.binding)
        phase=await self.phase()
        checkpoint=os.environ["BIOME_SERVICE_CHECKPOINT"]
        if phase["checkpoint"]!=checkpoint:
            raise Fault("Child checkpoint differs from prepared baseline",409)
        async with self.lock:
            await asyncio.to_thread(self.authority.prepare_fences,checkpoint,
                                    phase.get("generation_floors",{}))
            await self.publish_fence(checkpoint)

    def require_effect(self):
        if getattr(self, "read_only_checkpoint", None):
            raise Fault("Controller is serving its witnessed checkpoint read-only", 503)
        return self.transport.cached_grant(self.binding)

    async def renew_controller_grant(self):
        while True:
            delay = 1
            try:
                if self.execution.active_phase or (await self.phase())["phase"] == "active":
                    grant = await self.transport.check_grant(self.binding, refresh=True)
                    self.last_generation = grant.get("grant_generation")
                    self.execution.active_phase = True
                    delay = max(.1, grant["lease_ttl_s"] / 3)
            except (Fault, CheckpointError, ClientError, OSError, asyncio.TimeoutError):
                # Retry through check_grant. A transport failure grants no new lease.
                pass
            await asyncio.sleep(delay)

    @staticmethod
    def log_publication_failure(exc, delay):
        LOG.warning("Controller checkpoint retry in %.1fs after %s", delay, type(exc).__name__)

    def apply_controller_request(self, message):
        typ = message.get("type")
        if typ == "call":
            if message.get("worker_channel") is True:
                return self.authority.call(message["envelope"], False, require_machine=True)
            return self.authority.call(message["envelope"], False)
        if typ == "pair":
            return self.authority.pair(message.get("operation"), message.get("payload"), False)
        if typ == "capability_demand":
            return self.authority.capability_demand(message.get("scope"))
        if typ == "inspect":
            requested = message.get("authority")
            if requested not in [self.config["authority_id"], *self.config.get("controller_aliases", [])]:
                raise Fault("Wrong managed stream authority", 403)
            return self.authority.inspect(message["session"], requested)
        raise Fault("Unknown managed request type", 400)

    async def event_operation(self, fn, *, only_if_dirty=False):
        # The native event projection owns a separate connection and can wait for
        # an external callback. Preserve that connection's exclusive ownership.
        async with self.event_lock:
            self.require_effect()
            result = await asyncio.to_thread(fn)
            if not only_if_dirty or await self.execution.read(self.authority.checkpoint_is_dirty):
                self.execution.dirty()
            return result

    async def managed_result(self, message, reply, deadline):
        execution = self.execution
        if not message.get("preparation") and not execution.active_phase:
            async with execution.activation_lock:
                if not execution.active_phase and (await self.phase())["phase"] == "active":
                    grant = await self.transport.check_grant(self.binding)
                    self.last_generation = grant.get("grant_generation")
                    execution.active_phase = True
        if message.get("preparation") or not execution.active_phase:
            raise Fault("Service effect admission is unavailable during preparation", 503)
        envelope = message.get('envelope') or {}
        if message.get('type') == 'call' and envelope.get('operation') in fresh_reads.OPERATIONS:
            self.require_effect()
            if not hasattr(self, 'fresh_samples'):
                self.fresh_samples = fresh_reads.Rendezvous()
            reply['result'] = await self.fresh_samples.call(
                self, envelope, deadline or time.monotonic() + 10, channel=message.get('sensor_channel'))
            return
        passive = read_only(message) and not hands_out_work(message)
        if not passive:
            self.require_effect()
        field = "grant" if message.get("type") == "inspect" else "result"
        if read_only(message):
            # A provider cannot consume a grant or physical command still waiting
            # for its durability fence. Snapshot-only diagnostics stay available.
            if passive and message.get("type") == "call" and message["envelope"].get("operation") == "cap.status":
                result = await execution.status_read(message["envelope"])
            elif envelope.get("operation") == "cap.registrations":
                # Providers can persist these revisions as recovery evidence.
                result = await execution.handout(self.apply_controller_request, message, deadline)
            elif passive:
                result = await execution.read(self.apply_controller_request, message)
            else:
                result = await execution.handout(self.apply_controller_request, message, deadline)
        elif self.authority_request_band(message) == "event_management":
            result = await asyncio.shield(self.event_operation(lambda: self.apply_controller_request(message)))
        else:
            result, sequence, witnessed = await execution.write(resource_key(message),
                lambda: self.apply_controller_request(message), message=message, deadline=deadline)
            if hands_out_work(message):
                keys = (execution.action_keys(message, result) if envelope.get("operation") == "provider.claim"
                        and result.get("state") == "claimed" else execution.scope_keys(message, result))
                if not await execution.wait_for(execution.required_witness(keys)):
                    raise Fault("Witnessed work is pending", 503)
            elif witnessed and not terminal_outcome(result) and not await execution.wait_for(sequence):
                if envelope.get("operation") in REGISTRATION_WRITES:
                    # Native clients consume a successful result as a CAS receipt.
                    raise Fault("Offer registration is awaiting its durable checkpoint", 503)
                reply.update(status=202, durability="durability_pending")
        if terminal_outcome(result):
            await execution.confirm_completion(result["id"])
        if not passive:
            self.require_effect()
        reply[field] = result

    async def dispatch(self, message, deadline=None):
        stages = StageTimes()
        reply = self.authority_response(message, self.binding)
        try:
            if message.get("binding") != self.binding:
                raise Fault("RPC belongs to another service grant", 409)
            if self.config.get("authority_kind") == "controller":
                await self.managed_result(message, reply, deadline)
            else:
                await self.transport.validate(self.binding)
                preparing = (await self.phase())["phase"] != "active" or bool(message.get("preparation"))
                async with self.lock:
                    await self.publish()
                    if message.get("type") == "call":
                        reply["result"] = await asyncio.to_thread(
                            self.authority.call, message["envelope"], preparing)
                    elif message.get("type") == "inspect" and not preparing:
                        if message.get("authority") != self.config["authority_id"]:
                            raise Fault("Wrong logical stream authority", 403)
                        reply["grant"] = await asyncio.to_thread(self.authority.inspect, message["session"])
                    else:
                        raise Fault("Service effect admission is unavailable", 503)
                    await self.publish()
                    grant = await self.transport.validate(self.binding, preparing=preparing)
                    self.last_generation = grant.get("grant_generation")
            if self.last_generation is not None:
                reply["fence"] = {"boot_epoch": self.binding["boot_epoch"],
                                  "grant_generation": self.last_generation}
                operation = (message.get("envelope") or {}).get("operation")
                if operation in ("provider.poll", "provider.claim") and isinstance(reply.get("result"), dict):
                    reply["result"] = dict(reply["result"],
                        controller_fence=dict(reply["fence"], service_id=self.binding["service_id"]))
                    if operation == 'provider.poll' and self.config.get('authority_kind') == 'controller':
                        target = (message['envelope'].get('arguments') or {}).get('provider')
                        samples = getattr(self, 'fresh_samples', None)
                        if samples and (hints := samples.hints(target)):
                            reply['result']['fresh_sample_work'] = hints
                        endpoint = getattr(self.app, 'controller_read_endpoint', None)
                        if endpoint:
                            reply['result']['provider_worker_lan'] = dict(endpoint,
                                url=endpoint['url'].removesuffix('/v1/call') + '/v1/provider')
                            reply['result']['fresh_sensor_lan'] = dict(endpoint,
                                url=endpoint['url'].removesuffix('/v1/call') + '/v1/sensor')

        except (Fault, CheckpointError, KeyError, TypeError, ValueError) as error:
            reply.update(status=getattr(error, "status", 409), error=str(error))
            reply.pop("result", None)
            reply.pop("grant", None)
        except (OSError, asyncio.TimeoutError):
            reply.update(status=503, error="Service checkpoint transport unavailable")
            reply.pop("result", None)
            reply.pop("grant", None)
        stages.mark("operation")
        # An empty private sensor long poll completes at its normal idle timeout.
        if not (message.get('sensor_channel') and message.get('envelope', {}).get('operation') == 'provider.read.wait'
                and reply.get('status') == 200 and reply.get('result') == {}):
            stages.report(self.authority_request_band(message))
        return reply

    async def fence(self,request):
        if request.headers.get("Origin") or not hmac.compare_digest(
                request.headers.get("Authorization",""),"Bearer "+self.token):
            raise web.HTTPUnauthorized()
        try:
            body=await request.json()
            if body.get("binding")!=self.binding:
                raise Fault("Wrong child service binding",409)
            await self.transport.validate(self.binding)
            async with self.lock:
                evidence=await asyncio.to_thread(self.authority.finish_fences)
                await self.publish_fence(evidence["checkpoint"])
                await self.transport.validate(self.binding)
            return web.json_response(evidence)
        except (Fault,CheckpointError) as error:
            return web.json_response({"error":str(error)},status=getattr(error,"status",409))

    async def health(self,request):
        try:
            # In the managed controller, the private phase already validates
            # this exact binding. Its active phase and registered socket are
            # readiness evidence for the coordinator; requiring the final
            # coordinator effect grant here makes that report circular.
            if self.config.get("authority_kind") != "controller":
                await self.transport.validate(self.binding,preparing=False)
            phase=await self.phase()
            ready=self.connected and phase["phase"]=="active"
            return web.json_response({"ready":ready,"service_id":self.config["service_id"],
                "phase":phase["phase"],"replication":phase.get("replication")},
                status=200 if ready else 503)
        except Exception:
            return web.json_response({"ready":False},status=503)

    async def maintain_once(self):
        if self.config.get("authority_kind") == "controller":
            self.maintenance_stage = "authority_tick"
            if self.execution.active_phase:
                await self.execution.write(None, self.authority.maintain, check_dirty=True)
            return
        stages = StageTimes()
        self.maintenance_stage = "validate_binding"
        await self.transport.validate(self.binding,preparing=False)
        stages.mark("validate")
        self.maintenance_stage = "read_phase"
        phase=await self.phase()
        stages.mark("phase")
        if phase["phase"]!="active":
            return
        async with self.lock:
            stages.mark("lock_wait")
            self.maintenance_stage = "publish_before_tick"
            await self.publish()
            stages.mark("prior_publish")
            self.maintenance_stage = "authority_tick"
            await asyncio.to_thread(self.authority.maintain)
            stages.mark("maintenance")
            self.maintenance_stage = "publish_tick"
            await self.publish()
            stages.mark("result_publish")
            self.maintenance_stage = "validate_tick"
            await self.transport.validate(self.binding,preparing=False)
            stages.mark("validate_tick")
        stages.report("maintenance")

    async def maintain_events_once(self):
        self.event_stage = "event_delivery"
        if self.execution.active_phase:
            def deliver():
                if self.events.active():
                    return self.events.deliver()
            await self.event_operation(deliver, only_if_dirty=True)

    async def event_loop(self):
        interval = self.config.get("maintenance_interval_s", 1)
        while True:
            try:
                await self.maintain_events_once()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                status = getattr(error, "status", None)
                LOG.warning("Service event delivery retry: %s stage=%s status=%s", type(error).__name__,
                            self.event_stage, status if type(status) is int else None)
            await asyncio.sleep(interval)

    async def maintenance_loop(self):
        interval=self.config.get("maintenance_interval_s",1)
        if type(interval) not in (int,float) or interval<=0:
            raise CheckpointError("Positive service maintenance interval required")
        while True:
            try:
                await self.maintain_once()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                status = getattr(error, "status", None)
                LOG.warning("Service lifecycle retry: %s stage=%s status=%s", type(error).__name__,
                            self.maintenance_stage, status if type(status) is int else None)
            await asyncio.sleep(interval)

    async def reply_to_authority_request(self, ws, message):
        reply = await self.dispatch(message)
        if not ws.closed:
            await ws.send_json(reply)

    @staticmethod
    def authority_request_band(message):
        envelope = message.get("envelope") or {}
        operation = envelope.get("operation", "")
        if operation == 'cap.read':
            return 'fresh_consumer'
        if operation == 'provider.read.wait':
            return 'fresh_provider_wait'
        if operation == 'provider.read.sample':
            return 'fresh_provider_sample'
        if message.get("type") == "capability_demand":
            return "lease_demand"
        if message.get("type") == "inspect" or operation == "stream.inspect":
            return "inspection"
        if operation in ("system.health", "system.status", "system.info", "cluster.status", "system.progress"):
            return "diagnostic"
        if operation in ("system.discovery", "bus.discover", "cap.discover"):
            return "discovery"
        if operation in ("gateway.events.change", "gateway.events.grok"):
            return "event_management"
        if operation in ("cap.status", "cap.submission"):
            return "result_status"
        if operation == "provider.poll":
            return "read"
        if operation in ("cap.define", "cap.offer", "cap.withdraw", "cap.registrations", "cap.publish"):
            return "registry"
        if operation == "cap.submit":
            return "submission"
        if operation in ("provider.claim", "provider.result", "provider.reconcile",
                         "provider.custody", "cap.heartbeat", "agent.progress", "provider.stream_window.pulse"):
            return "provider_progress"
        if operation == "stream.open":
            return "stream_open"
        if operation in ("stream.attach", "stream.resume"):
            return "attachment"
        if operation == "cap.fenced":
            return "fence"
        if operation in ("cap.acquire", "cap.renew", "cap.release"):
            return "reservation"
        if operation in ("cap.lease", "cap.lease.list"):
            return "lease_status"
        if isinstance(operation, str) and operation.startswith("stream."):
            return "lifecycle"
        return "general"

    def authority_response(self, message, binding):
        typ = {"inspect": "inspect_result", "pair": "pair_result",
               "capability_demand": "capability_demand_result"}.get(
            message.get("type"), "call_result")
        response = dict(type=typ, id=message.get("id"), binding=binding, status=200)
        if getattr(self, "last_generation", None) is not None:
            response["fence"] = {"boot_epoch": binding["boot_epoch"],
                                 "grant_generation": self.last_generation}
        return response

    @property
    def admission(self):
        if not hasattr(self, "_admission"):
            self._admission = ControllerAdmission(self)
        return self._admission

    async def serve_controller_socket(self, ws):
        runs, publishers = set(), []
        admission = self.admission
        timeout = 20.0
        async def serve(message, band, received):
            reply = await admission.dispatch(message, band, received, timeout)
            if not ws.closed:
                await ws.send_json(reply)

        try:
            async for event in ws:
                if event.type != WSMsgType.TEXT:
                    continue
                message = json.loads(event.data)
                if message.get("type") == "registered":
                    negotiated = message.get("rpc_limit", 64)
                    if type(negotiated) is int and negotiated > 0:
                        admission.limit = negotiated
                    negotiated = message.get("rpc_timeout_s", 20)
                    if type(negotiated) in (int, float) and math.isfinite(negotiated) and negotiated > 0:
                        timeout = negotiated
                    self.connected = True
                    if not publishers:
                        publishers = [asyncio.create_task(link.run()) for link in
                                      self.authority.stream_publishers.values()]
                    continue
                if message.get("type") == "revoke":
                    if message.get("binding") == self.binding:
                        self.transport.revoke(self.binding)
                    continue
                band, key = self.authority_request_band(message), resource_key(message)
                busy = admission.reserve(message, band, key)
                if busy:
                    await ws.send_json(busy)
                    continue
                task = asyncio.create_task(serve(message, band, time.monotonic()))
                runs.add(task)
                def finished(task, band=band, key=key):
                    # This also runs if disconnection cancelled the task before
                    # its first instruction. The same capacity is reused on reconnect.
                    admission.release(band, key)
                    runs.discard(task)
                task.add_done_callback(finished)
        finally:
            # Unstarted transactions are cancelled. The daemon-owned writer
            # completes its current transaction and dirty mark across reconnects.
            remaining = [*runs, *publishers]
            for task in remaining:
                task.cancel()
            await asyncio.gather(*remaining, return_exceptions=True)

    async def serve_scoped_socket(self, ws):
        publishers = []
        try:
            async for event in ws:
                if event.type != WSMsgType.TEXT:
                    continue
                message = json.loads(event.data)
                if message.get("type") == "registered":
                    self.connected = True
                    if not publishers:
                        publishers = [asyncio.create_task(link.run()) for link in
                                      self.authority.stream_publishers.values()]
                    continue
                if message.get("type") == "revoke":
                    if message.get("binding") == self.binding:
                        self.transport.revoke(self.binding)
                    continue
                await self.reply_to_authority_request(ws, message)
        finally:
            for task in publishers:
                task.cancel()
            await asyncio.gather(*publishers, return_exceptions=True)

    async def authority_loop(self):
        while True:
            try:
                await self.start_fences()
                break
            except (Fault, CheckpointError, ClientError, OSError, asyncio.TimeoutError) as error:
                # A dropped helper reply is not a successful fence. Revalidate
                # the binding and checkpoint on the next preparation attempt.
                LOG.warning("Service fence preparation retry: %s status=%s",
                            type(error).__name__, getattr(error, "status", None))
                await asyncio.sleep(1)
        background = []
        if self.execution is not None:
            background = [asyncio.create_task(self.execution.publisher()),
                          asyncio.create_task(self.renew_controller_grant())]
        try:
            while True:
                try:
                    await self.transport.validate(self.binding)
                    url="wss://"+urlsplit(self.transport.origin).netloc+"/service-authority/"+self.binding["service_id"]+"/connect"
                    async with self.session.ws_connect(url,
                        headers={"Authorization":"Bearer "+self.transport.key},
                        heartbeat=15,max_msg_size=MAX_BODY) as ws:
                        await ws.send_json({"type":"register","binding":self.binding})
                        if self.config.get("authority_kind") == "controller":
                            await self.serve_controller_socket(ws)
                        else:
                            await self.serve_scoped_socket(ws)
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    LOG.warning("Service authority reconnect: %s",type(error).__name__)
                finally:
                    self.connected=False
                await asyncio.sleep(1)
        finally:
            for task in background:
                task.cancel()
            await asyncio.gather(*background, return_exceptions=True)


async def run(config,role):
    if role == "authority" and config.get("authority_kind") == "controller" and config.get("controller_standby_root"):
        from .controller_standby import hold_authority_home
        # Keep this slot unavailable to the passive builder until the daemon,
        # its thread pools and every SQLite connection are closed.
        with hold_authority_home(config, env_binding()) as home:
            return await serve(dict(config, authority_home=home), role)
    return await serve(config, role)


async def serve(config,role):
    async with ClientSession() as session, ClientSession() as publications:
        instance=CheckpointHelper(config,session) if role=="helper" else AuthorityDaemon(config,session)
        async def read_metrics(request):
            if request.headers.get("Origin") or not hmac.compare_digest(
                    request.headers.get("Authorization", ""), "Bearer " + instance.token):
                raise web.HTTPUnauthorized()
            values = metrics.snapshot()
            if role == "helper":
                values["checkpoint_catchup"] = dict(instance.catchup_progress)
                if instance.standby is not None:
                    values["checkpoint_standby"] = dict(instance.standby.status)
                values["checkpoint_storage"] = await asyncio.to_thread(instance.store.staging_status)
            return web.json_response(dict(role=role, **values),
                                     headers={"Cache-Control": "no-store"})

        app=web.Application(client_max_size=MAX_BODY)
        app.router.add_get("/metrics", read_metrics)
        if role=="helper":
            app.router.add_get("/health",instance.health)
            app.router.add_post("/adapter",instance.handle)
            app.router.add_post("/fence",instance.handle)
            loop=instance.worker_loop
        else:
            app.router.add_post("/fence",instance.fence)
            app.router.add_get("/health",instance.health)
            loop=instance.authority_loop
        port = config.get("helper_port", 8870) if role == "helper" else config.get("authority_port", 8871)
        lan_url = config.get("checkpoint_lan_url") if role == "helper" else None
        lan_port = None
        if lan_url:
            checkpoint_peer.advertisement(config)
            origin = urlsplit(checkpoint_peer.endpoint(lan_url))
            lan_port = origin.port or 443
            if lan_port == port:
                if urlsplit(config["adapter_url"]).scheme != "https":
                    raise CheckpointError("Shared TLS listener requires an HTTPS local adapter URL")
                app.router.add_post("/peer/blocks/{op}", instance.lan_blocks)
        runner=web.AppRunner(app,access_log=None)
        await runner.setup()
        tls=None
        cert,key=config.get("helper_tls_cert_file"),config.get("helper_tls_key_file")
        if role=="helper" and (cert or key):
            if not cert or not key:
                raise CheckpointError("Both private helper TLS certificate and key are required")
            tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(cert,key)
        lan_runner = None
        if lan_port is not None and lan_port != port:
            peer_app = web.Application(client_max_size=2 * UPLOAD_BATCH_BYTES)
            peer_app.router.add_post("/peer/blocks/{op}", instance.lan_blocks)
            lan_runner = web.AppRunner(peer_app, access_log=None)
            await lan_runner.setup()
            # Containers can publish their port on a selected host LAN interface.
            await web.TCPSite(lan_runner, config.get("checkpoint_lan_bind", origin.hostname),
                              lan_port, ssl_context=tls).start()
        adapter_tls = tls if not lan_port or urlsplit(config.get("adapter_url", "")).scheme == "https" else None
        await web.TCPSite(runner,"0.0.0.0",port,ssl_context=adapter_tls).start()
        read_runner = None
        tasks = []
        try:
            if role == "authority" and instance.execution is not None:
                from . import controller_lan
                read_runner = await controller_lan.start(instance)
                instance.publication_session = publications
            tasks.append(asyncio.create_task(loop()))
            if role=="authority":
                tasks.append(asyncio.create_task(instance.maintenance_loop()))
                if instance.events is not None:
                    tasks.append(asyncio.create_task(instance.event_loop()))
            elif config.get("authority_kind") == "controller":
                tasks.append(asyncio.create_task(instance.watch_checkpoint_health()))
                if instance.standby is not None:
                    tasks.append(asyncio.create_task(instance.standby.loop()))
                if instance.archive and config.get("checkpoint_archive_seed") is True:
                    tasks.append(asyncio.create_task(instance.archive.seed_loop()))
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            if read_runner is not None:
                await read_runner.cleanup()
            if role == "authority" and instance.execution is not None:
                await instance.execution.close()
            if role == "helper" and instance.archive_gc:
                instance.archive_gc.cancel()
                await asyncio.gather(instance.archive_gc, return_exceptions=True)
            if lan_runner:
                await lan_runner.cleanup()
            await runner.cleanup()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role",choices=("helper","authority"),required=True)
    parser.add_argument("--config",default="/config/service.json")
    args=parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    config=json.loads(pathlib.Path(args.config).read_text())
    asyncio.run(run(config,args.role))


async def prepare_disk(function, *args):
    """Finish an in-flight filesystem operation before releasing the preparation lock."""
    task = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not task.cancelled():
            task.exception()
        raise


def prepared_seed_marker(home):
    import stat
    try:
        record = (pathlib.Path(home) / "controller-standby.json").lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(record.st_mode) or record.st_nlink != 1:
        raise CheckpointError("Private standby marker must be a regular private file")
    return True


if __name__ == "__main__":
    main()
