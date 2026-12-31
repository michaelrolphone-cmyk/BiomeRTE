"""Durable scoped checkpoints and grant-bound service preparation.

Only the two hosts store payloads. The external witness retains transient
high-water metadata. A missing witness head requires all configured replicas;
a cached snapshot alone is never a freshness proof.
"""
import hashlib
import hmac
import json
import os
import sqlite3
import threading
import time

from .checkpoint_chunks import ChunkStore, ChunkError, STATE_FORMAT, state_blocks

PROTOCOL = "biomerte-service-checkpoint/1"
TRANSFER_SECONDS = 90
TRANSFER_PROGRESS_LIMIT_SECONDS = 600
TRANSFER_ROOTS = 64
TRANSFER_MANIFEST_BYTES = 16 * 1024 * 1024
TRANSFER_EXTRA_BLOCK_BYTES = 64 * 1024 * 1024
REPLICA_STAGING_BYTES = 64 * 1024 * 1024
REPLICA_FREE_BYTES = 64 * 1024 * 1024
REPLICA_PENDING_ROOTS = 4
PEER_WAL_START_BYTES = 512 * 1024
PEER_WAL_MANIFEST_BYTES = 2 * 1024 * 1024
SCOPED_COLLECTION_BATCH = 4

ADAPTER_PROTOCOL = "biomerte-service-adapter/1"
BINDING_FIELDS = ("service_id", "manifest_revision", "worker_id",
                  "worker_incarnation", "boot_epoch", "grant_token")


class CheckpointError(ValueError):
    pass


class ReplicaStorageFull(CheckpointError):
    status = 507


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def binding(value):
    if not isinstance(value, dict) or any(
            not isinstance(value.get(k), str) or not value[k]
            for k in BINDING_FIELDS):
        raise CheckpointError("Complete service grant binding required")
    return {k: value[k] for k in BINDING_FIELDS}


def checkpoint_ref(packet):
    body = packet["payload"]
    return {"service_id": body["service_id"], "sequence": body["sequence"],
            "digest": packet["digest"]}


def same_ref(left, right):
    return isinstance(left, dict) and isinstance(right, dict) and all(
        left.get(k) == right.get(k) for k in ("service_id", "sequence", "digest"))


def select_current(service_id, witness, heads, replicas, boot_epoch):
    """Select evidence, never infer freshness from a timestamp or availability.

    heads maps stable worker IDs to authenticated durable checkpoint references.
    An existing witnessed head is decisive. Without it every configured replica
    must be present, and the maximum signed sequence must be unambiguous.
    """
    if not replicas or len(set(replicas)) != len(replicas):
        raise CheckpointError("Explicit distinct replica identities required")
    def valid_ref(value):
        return (isinstance(value, dict) and value.get("service_id") == service_id
                and type(value.get("sequence")) is int and value["sequence"] >= 0
                and isinstance(value.get("digest"), str)
                and len(value["digest"]) == 64
                and all(c in "0123456789abcdef" for c in value["digest"]))
    if witness is not None:
        if witness.get("boot_epoch") != boot_epoch or not valid_ref(witness):
            raise CheckpointError("Invalid current witness head")
        matches = [host for host in replicas
                   if valid_ref(heads.get(host)) and same_ref(heads[host], witness)]
        if not matches:
            raise CheckpointError("Current checkpoint is unavailable")
        return {"head": {k: witness[k] for k in ("service_id", "sequence", "digest")},
                "source": matches[0], "reestablish": False}
    if any(not valid_ref(heads.get(host)) for host in replicas):
        raise CheckpointError("Witness restart requires every configured replica")
    maximum = max(heads[host]["sequence"] for host in replicas)
    latest = [(host, heads[host]) for host in replicas
              if heads[host]["sequence"] == maximum]
    if len({head["digest"] for _, head in latest}) != 1:
        raise CheckpointError("Conflicting durable checkpoint lineage")
    return {"head": {k: latest[0][1][k]
                     for k in ("service_id", "sequence", "digest")},
            "source": latest[0][0], "reestablish": True}


class CheckpointStore:
    """Local SQLite is the durable authority for packets and adapter receipts."""

    def __init__(self, path, service_id, scope_digest, key, *, rollback_journal=False):
        if not isinstance(key, bytes) or len(key) < 32:
            raise CheckpointError("Private checkpoint key must contain at least32 bytes")
        self.path, self.service_id = path, service_id
        self.scope_digest, self.key = scope_digest, key
        self.lock = threading.RLock()
        self._chunks = None
        # Transfer history is disposable. It is never a custody receipt or a failover head.
        self._transfer_roots = {}
        self._receipt_bases = {}
        self._orphan_scan_after = 0
        self._pull_blocks = set()
        self._pull_cancelled = None
        self._staged_bytes = None
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, mode=0o700, exist_ok=True)
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        os.chmod(path, 0o600)
        if rollback_journal:
            self.db.execute("PRAGMA mmap_size=0")
            if self.db.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                self.db.close()
                raise CheckpointError("Local checkpoint rollback journal unavailable")
        else:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA wal_autocheckpoint=128")
            self.db.execute("PRAGMA journal_size_limit=1048576")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS packets (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                sequence INTEGER NOT NULL, digest TEXT NOT NULL, packet TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS lineage (
                sequence INTEGER NOT NULL, digest TEXT PRIMARY KEY,
                previous_digest TEXT NOT NULL, binding TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS floors (resource TEXT PRIMARY KEY,generation INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS archive (
                digest TEXT PRIMARY KEY, sequence INTEGER NOT NULL, packet TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS adapter (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS receipts (
                id TEXT PRIMARY KEY, request_digest TEXT NOT NULL, reply TEXT NOT NULL);
        """)

    @property
    def chunks(self):
        if self._chunks is None:
            with self.lock:
                if self._chunks is None:
                    self._chunks = ChunkStore(self.path + ".chunks")
        return self._chunks

    def require_chunks(self, state):
        try:
            refs = state_blocks(state)
            if refs is not None and self.chunks.missing(refs):
                raise ChunkError("Controller root has missing or corrupt blocks")
            return refs
        except ChunkError as error:
            raise CheckpointError(str(error))

    def close(self):
        with self.lock:
            self.db.close()

    def _sign(self, payload):
        raw = canonical(payload)
        return {"payload": payload, "digest": hashlib.sha256(raw).hexdigest(),
                "signature": hmac.new(self.key, raw, hashlib.sha256).hexdigest()}

    def verify(self, packet):
        if not isinstance(packet, dict) or not isinstance(packet.get("payload"), dict):
            raise CheckpointError("Invalid checkpoint packet")
        payload = packet["payload"]
        raw = canonical(payload)
        if (payload.get("protocol") != PROTOCOL
                or payload.get("service_id") != self.service_id
                or payload.get("scope_digest") != self.scope_digest
                or type(payload.get("sequence")) is not int
                or payload["sequence"] < 0
                or packet.get("digest") != hashlib.sha256(raw).hexdigest()
                or not hmac.compare_digest(
                    str(packet.get("signature", "")),
                    hmac.new(self.key, raw, hashlib.sha256).hexdigest())):
            raise CheckpointError("Checkpoint scope, digest or signature mismatch")
        if payload.get("binding") is not None:
            if binding(payload["binding"])["service_id"] != self.service_id:
                raise CheckpointError("Checkpoint belongs to another service")
        if not isinstance(payload.get("state"), dict):
            raise CheckpointError("Scoped checkpoint state required")
        try:
            state_blocks(payload["state"])
        except ChunkError as error:
            raise CheckpointError(str(error))
        return payload

    def packet(self):
        with self.lock:
            row = self.db.execute("SELECT packet FROM packets WHERE singleton=1").fetchone()
            return json.loads(row[0]) if row else None

    def head(self):
        with self.lock:
            row = self.db.execute("SELECT sequence,digest FROM packets WHERE singleton=1").fetchone()
            return dict(service_id=self.service_id, sequence=row[0], digest=row[1]) if row else None

    def install(self, packet):
        """Commit before acknowledging. Same packet is idempotent; rollback is refused."""
        payload = self.verify(packet)
        self.require_chunks(payload["state"])
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                old = self.db.execute("SELECT sequence,digest FROM packets WHERE singleton=1").fetchone()
                if old:
                    if payload["sequence"] < old[0]:
                        raise CheckpointError("Checkpoint rollback rejected")
                    if payload["sequence"] == old[0]:
                        if packet["digest"] != old[1]:
                            raise CheckpointError("Conflicting checkpoint at retained sequence")
                        self.db.execute("COMMIT")
                        return checkpoint_ref(packet)
                known = self.db.execute("SELECT digest FROM lineage WHERE sequence=?",
                                        (payload["sequence"],)).fetchone()
                if known and known[0] != packet["digest"]:
                    raise CheckpointError("Checkpoint conflicts with retained lineage")
                encoded = canonical(packet).decode()
                self.db.execute("INSERT OR IGNORE INTO archive VALUES(?,?,?)",
                                (packet["digest"],payload["sequence"],encoded))
                self.db.execute("INSERT OR REPLACE INTO packets VALUES(1,?,?,?)",
                                (payload["sequence"], packet["digest"], encoded))
                self.db.execute("INSERT OR IGNORE INTO lineage VALUES(?,?,?,?)",
                                (payload["sequence"], packet["digest"],
                                 payload.get("previous_digest", ""),
                                 canonical(payload.get("binding")).decode()))
                self._observe_floors(packet)
                self.db.execute("COMMIT")
            except BaseException:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise
        return checkpoint_ref(packet)

    def retained(self):
        with self.lock:
            return [{"service_id":self.service_id,"sequence":row[0],"digest":row[1]}
                    for row in self.db.execute(
                        "SELECT sequence,digest FROM archive ORDER BY sequence DESC,digest")]

    def get(self, reference):
        if reference.get("service_id") != self.service_id:
            raise CheckpointError("Wrong checkpoint service")
        with self.lock:
            row=self.db.execute("SELECT packet FROM archive WHERE digest=? AND sequence=?",
                                (reference.get("digest"),reference.get("sequence"))).fetchone()
            if not row:
                raise CheckpointError("Requested retained checkpoint is unavailable")
            return json.loads(row[0])

    def receipt_buckets(self, reference, current_binding, *, offered=False):
        """Read only retained signed receipts of this placement. Never extend an offer pin."""
        if not isinstance(reference, dict) or reference.get("service_id") != self.service_id:
            return {}
        key = reference.get("digest")
        if not isinstance(key, str) or type(reference.get("sequence")) is not int:
            return {}
        with self.lock:
            entry = self._transfer_roots.get(key)
            pinned = (entry and entry["binding"] == current_binding and same_ref(entry["ref"], reference)
                      and entry["until"] > time.monotonic())
            if offered and not (pinned and entry["requested"]):
                return {}
            retained = self.db.execute("SELECT 1 FROM archive WHERE digest=? AND sequence=?",
                                       (key, reference["sequence"])).fetchone()
            if not retained and not pinned:
                return {}
            cached = self._receipt_bases.get(key)
            if cached is None:
                packet = json.loads(entry["raw"]) if pinned else self.get(reference)
                payload = self.verify(packet)
                if not same_ref(checkpoint_ref(packet), reference) or payload["state"].get("format") != STATE_FORMAT:
                    return {}
                buckets = {s["prefix"]: s for s in payload["state"]["shards"] if s["kind"] == "_receipt"}
                cached = payload.get("binding"), buckets
                if len(self._receipt_bases) >= 4:
                    self._receipt_bases.pop(next(iter(self._receipt_bases)))
                self._receipt_bases[key] = cached
            return cached[1] if cached[0] == current_binding else {}

    def _offered(self, reference, current_binding):
        entry = self._transfer_roots.get(reference.get("digest"))
        now = time.monotonic()
        if (entry and entry["binding"] == current_binding and entry["until"] > now
                and same_ref(reference, entry["ref"])):
            entry["served"] = now
            return entry

    def transfer_packet(self, reference, current_binding):
        """Serve the exact offer within the authenticated owner's bounded transfer window."""
        with self.lock:
            entry = self._offered(reference, current_binding)
            if entry:
                entry["requested"] = True
                return json.loads(entry["raw"])
            return self.get(reference)

    def note_transfer_progress(self, current_binding, reference, sizes):
        """Extend only a requested offer whose verified content is still advancing."""
        with self.lock:
            now = time.monotonic()
            candidates = [entry for entry in self._transfer_roots.values()
                          if entry["binding"] == current_binding and entry["until"] > now
                          and (entry["requested"] if reference is None else same_ref(entry["ref"], reference))
                          and all(entry["sizes"].get(key) == size for key, size in sizes.items())]
            # Earlier coordinators forward only the verified block descriptors.
            # An ambiguous page cannot renew an unrelated requested root.
            if len(candidates) != 1:
                return
            entry = candidates[0]
            fresh = sizes.keys() - entry["delivered"]
            if fresh:
                entry["requested"] = True
                entry["delivered"].update(fresh)
                entry["served"] = now
                entry["until"] = min(entry["deadline"], now + TRANSFER_SECONDS)

    def transfer_blocks(self, reference, current_binding):
        with self.lock:
            entry = self._offered(reference, current_binding)
            if entry:
                return set(entry["sizes"])
            packet = self.get(reference)
            if not same_ref(checkpoint_ref(packet), reference):
                raise CheckpointError("Transfer base mismatch")
            return set(state_blocks(packet["payload"]["state"]))

    def _protect_transfers(self, reference, current_binding, sizes, live_blocks, lagging):
        now = time.monotonic()
        key = reference["digest"]
        if not lagging:
            self._transfer_roots.clear()
        cached = self._transfer_roots.get(key)
        if current_binding is not None and (not cached or cached["binding"] != current_binding or cached["until"] <= now):
            row = self.db.execute("SELECT packet FROM archive WHERE digest=? AND sequence=?",
                                  (key, reference["sequence"])).fetchone()
            if row:
                raw = row[0].encode()
                if len(raw) <= TRANSFER_MANIFEST_BYTES:
                    self._transfer_roots[key] = dict(ref=reference, binding=dict(current_binding), raw=raw,
                        sizes=sizes, until=now+TRANSFER_SECONDS, served=0, requested=False,
                        deadline=now+TRANSFER_PROGRESS_LIMIT_SECONDS, delivered=set())
        # Recently requested roots get priority over unrequested offers. Bound
        # both manifest RAM and the extra immutable block bytes retained on disk.
        extras = set()
        extra_bytes = metadata = 0
        kept = {}
        for digest, entry in sorted(self._transfer_roots.items(),
                key=lambda item: (item[0] == key, item[1]["served"], item[1]["ref"]["sequence"]), reverse=True):
            if (entry["binding"] != current_binding or entry["until"] <= now or len(kept) >= TRANSFER_ROOTS
                    or metadata + len(entry["raw"]) > TRANSFER_MANIFEST_BYTES):
                continue
            new = entry["sizes"].keys() - live_blocks - extras
            cost = sum(entry["sizes"][d] for d in new)
            if extra_bytes + cost > TRANSFER_EXTRA_BLOCK_BYTES:
                continue
            kept[digest] = entry
            extras.update(new)
            extra_bytes += cost
            metadata += len(entry["raw"])
        self._transfer_roots = kept
        return extras

    def _archive_blocks(self, other_than=""):
        blocks = set()
        for (raw,) in self.db.execute("SELECT packet FROM archive WHERE digest!=?", (other_than,)):
            blocks.update(state_blocks(json.loads(raw)["payload"]["state"]) or ())
        return blocks

    def _collect_staging(self, *, budget=None):
        keep = self._archive_blocks() | self._pull_blocks
        now = time.monotonic()
        for entry in self._transfer_roots.values():
            if entry["until"] > now:
                keep.update(entry["sizes"])
        self.chunks.prune(keep, staging_budget=budget)
        self._staged_bytes = self.chunks.staged_bytes

    def prune_failed_pull(self):
        """Reclaim expired partial uploads without treating a failed offer as a witness."""
        with self.lock:
            now = time.monotonic()
            previous, self._pull_blocks = self._pull_blocks, set()
            self._pull_cancelled = None
            if not previous and self._orphan_scan_after > now:
                return
            self._orphan_scan_after = now + 60
            self._collect_staging(budget=REPLICA_STAGING_BYTES)

    def staging_status(self):
        with self.lock:
            fs = os.statvfs(self.chunks.directory)
            return dict(staging_budget_bytes=REPLICA_STAGING_BYTES, reserve_bytes=REPLICA_FREE_BYTES,
                        free_bytes=fs.f_bavail * fs.f_frsize, last_accounted_staging_bytes=self._staged_bytes,
                        protected_pull_blocks=len(self._pull_blocks))

    def _room_for(self, size, *, manifest=False):
        directory = os.path.dirname(os.path.abspath(self.path)) if manifest else self.chunks.directory
        fs = os.statvfs(directory)
        allocated = ((size + fs.f_frsize - 1) // fs.f_frsize) * fs.f_frsize
        free = fs.f_bavail * fs.f_frsize
        if free - allocated < REPLICA_FREE_BYTES and self._pull_blocks and self._staged_bytes:
            # An authenticated in-flight pull pins every required digest.
            # Reclaim only excess uncommitted data outside this exact root.
            budget = max(0, self._staged_bytes - (REPLICA_FREE_BYTES + allocated - free))
            self._collect_staging(budget=budget)
            fs = os.statvfs(directory)
        if fs.f_bavail * fs.f_frsize - allocated < REPLICA_FREE_BYTES:
            raise ReplicaStorageFull("Replica filesystem reserve reached")
        return allocated

    def _reserve_peer_batch(self, blocks):
        """Reserve rounded per-file space for the whole batch before opening files."""
        chunks = self.chunks
        if self._staged_bytes is None:
            if all(chunks.has(key, len(raw)) for key, raw in blocks.items()):
                return
            self._collect_staging(budget=REPLICA_STAGING_BYTES)
        for allow_reclaim in (True, False):
            fs = os.statvfs(chunks.directory)
            unit = fs.f_frsize
            allocations = {key: ((len(raw) + unit - 1) // unit) * unit for key, raw in blocks.items()
                           if not chunks.has(key, len(raw))}
            total = sum(allocations.values())
            if not total:
                return
            charged = sum(n for key, n in allocations.items() if key not in self._pull_blocks)
            shortfall = REPLICA_FREE_BYTES + total - fs.f_bavail * unit
            staged = self._staged_bytes
            budget = None
            if shortfall > 0 and self._pull_blocks and staged:
                budget = max(0, staged - shortfall)
            elif charged and staged + charged > REPLICA_STAGING_BYTES and time.monotonic() >= self._orphan_scan_after:
                self._orphan_scan_after = time.monotonic() + 60
                budget = REPLICA_STAGING_BYTES
            if allow_reclaim and budget is not None:
                self._collect_staging(budget=budget)
                # Reclamation can remove an earlier orphan named in this batch.
                continue
            if shortfall > 0:
                raise ReplicaStorageFull("Replica filesystem reserve reached")
            if charged and staged + charged > REPLICA_STAGING_BYTES:
                raise ReplicaStorageFull("Replica staging budget reached")
            if chunks.staged_temporary_bytes + total > REPLICA_STAGING_BYTES:
                raise ReplicaStorageFull("Replica has recent unfinished uploads")
            self._staged_bytes += charged
            return

    def stage_peer_block(self, raw, key):
        return self.stage_peer_blocks({key: raw})[0]

    def stage_peer_blocks(self, blocks):
        """Only digests from the verified pull may exceed the uncommitted quota."""
        with self.lock:
            if self._pull_cancelled is not None and self._pull_cancelled.is_set():
                self.prune_failed_pull()
            try:
                return self.chunks.put_many(blocks, reserve=self._reserve_peer_batch)
            except ReplicaStorageFull:
                raise  # Admission failed before changing the reserved byte count.
            except BaseException:
                # Some already-fsynced files may have been renamed. Recount
                # actual staging before the next reservation, including retry.
                self._staged_bytes = None
                raise

    def begin_witnessed_pull(self, packet, reference, cancelled=None):
        """Keep a verified local fallback while making space for this witnessed root."""
        payload = self.verify(packet)
        if not same_ref(checkpoint_ref(packet), reference):
            raise CheckpointError("Signed root differs from witnessed offer")
        blocks = state_blocks(payload["state"])
        if blocks is None:
            return None
        with self.lock:
            if cancelled is not None and cancelled.is_set():
                raise CheckpointError("Checkpoint pull ended before staging")
            old = self.db.execute("SELECT sequence,digest,packet FROM archive WHERE sequence<? "
                                  "ORDER BY sequence DESC LIMIT 1", (reference["sequence"],)).fetchone()
            if old:
                selected = self.db.execute("SELECT digest FROM packets WHERE singleton=1").fetchone()
                phase = self.phase() or {}
                protect = (old[1], selected[0] if selected else "", phase.get("checkpoint", ""))
                rows = self.db.execute("SELECT digest FROM archive WHERE sequence<? AND digest NOT IN (?,?,?)",
                                       (old[0], *protect)).fetchall()
                if rows:
                    try:
                        candidate = json.loads(old[2])
                        self.verify(candidate)
                        self.require_chunks(candidate["payload"]["state"])
                    except (CheckpointError, ValueError):
                        # A damaged fallback must not erase other recovery copies.
                        rows = []
                # Delete one old root at a time to bound SQLite WAL on an almost-full Pi.
                for (digest,) in rows:
                    self.db.execute("DELETE FROM archive WHERE digest=?", (digest,))
                    self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                if rows:
                    self.db.execute("DELETE FROM lineage WHERE sequence<? AND digest NOT IN "
                                    "(SELECT digest FROM archive)", (old[0] - 1,))
            self._pull_blocks = set(blocks)
            self._pull_cancelled = cancelled
            self._collect_staging(budget=REPLICA_STAGING_BYTES)
            return blocks

    def _peer_checkpoint_pages(self, manifest_bytes):
        # A FULL WAL commit syncs the root before its receipt. The subsequent
        # published() notice checkpoints it to the main file. Leave SQLite's
        # default scheduling in place if an earlier WAL is still substantial.
        if (manifest_bytes > PEER_WAL_MANIFEST_BYTES
                or self.db.execute("PRAGMA journal_mode").fetchone()[0] != "wal"
                or self.db.execute("PRAGMA synchronous").fetchone()[0] < 2):
            return 0
        try:
            if os.stat(self.path + "-wal").st_size > PEER_WAL_START_BYTES:
                return 0
        except FileNotFoundError:
            pass
        except OSError:
            return 0
        return self.db.execute("PRAGMA wal_autocheckpoint").fetchone()[0]

    def retain(self, packet, *, peer=False, witnessed=False):
        """A replica ack certifies durable bytes, never publication or freshness."""
        payload=self.verify(packet)
        self.require_chunks(payload["state"])
        raw = canonical(packet)
        encoded = raw.decode()
        with self.lock:
            checkpoint_pages = 0
            if (peer or witnessed) and not self.db.execute(
                    "SELECT 1 FROM archive WHERE digest=?", (packet["digest"],)).fetchone():
                if peer and self.db.execute("SELECT count(*) FROM archive").fetchone()[0] >= REPLICA_PENDING_ROOTS:
                    raise ReplicaStorageFull("Replica is waiting for outstanding root publication")
                # SQLite writes both the archive and head rows through the journal.
                self._room_for(6 * len(raw) + 256 * 1024, manifest=True)
                if peer and payload["state"].get("format") == STATE_FORMAT:
                    checkpoint_pages = self._peer_checkpoint_pages(len(raw))
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self.db.execute("INSERT OR IGNORE INTO archive VALUES(?,?,?)",
                    (packet["digest"],payload["sequence"],encoded))
                self.db.execute("INSERT OR IGNORE INTO lineage VALUES(?,?,?,?)",
                    (payload["sequence"],packet["digest"],payload.get("previous_digest",""),
                     canonical(payload.get("binding")).decode()))
                old=self.db.execute("SELECT sequence FROM packets WHERE singleton=1").fetchone()
                if old is None or payload["sequence"] > old[0]:
                    self.db.execute("INSERT OR REPLACE INTO packets VALUES(1,?,?,?)",
                        (payload["sequence"],packet["digest"],encoded))
                self._observe_floors(packet)
                if checkpoint_pages:
                    self.db.execute("PRAGMA wal_autocheckpoint=0")
                self.db.execute("COMMIT")
            except BaseException:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise
            finally:
                if checkpoint_pages:
                    self.db.execute(f"PRAGMA wal_autocheckpoint={checkpoint_pages}")
        return checkpoint_ref(packet)

    def retain_witnessed_offer(self, packet):
        with self.lock:
            reference = self.retain(packet, witnessed=True)
            self._pull_blocks.clear()
            self._pull_cancelled = None
            self.published(reference)

    def select_witnessed(self, reference):
        """Select an independently validated witness head, retaining newer drafts.

        Callers must validate the current grant and witness epoch before and after
        this operation. It does not certify freshness by itself. New checkpoints
        use a sequence above every observed draft, including a discarded branch.
        """
        with self.lock:
            packet=self.get(reference)
            self.db.execute("INSERT OR REPLACE INTO packets VALUES(1,?,?,?)",
                (reference["sequence"],reference["digest"],canonical(packet).decode()))
            return packet

    def _observe_floors(self, packet):
        found={}
        for row in packet["payload"]["state"].get("records",[]):
            if not isinstance(row,list) or len(row)!=3:
                continue
            kind,key,value=row
            resource,generation=None,None
            if kind=="_fence_generations":
                resource,generation=key,value
            elif kind in ("guards","leases") and isinstance(value,dict):
                resource=value.get("resource",key if kind=="guards" else None)
                generation=value.get("generation")
            if isinstance(resource,str) and type(generation) is int and generation>=0:
                found[resource]=max(found.get(resource,0),generation)
        for resource,generation in found.items():
            old=self.db.execute("SELECT generation FROM floors WHERE resource=?",
                                (resource,)).fetchone()
            self.db.execute("INSERT OR REPLACE INTO floors VALUES(?,?)",
                            (resource,max(generation,old[0] if old else 0)))

    def published(self, reference, *, transfer_binding=None, lagging=False):
        """Bound payload storage after independently observed witness publication."""
        with self.lock:
            packet = self.get(reference)
            phase=self.phase()
            keep=phase["checkpoint"] if phase else ""
            controller = packet["payload"]["state"].get("format") == STATE_FORMAT
            if controller:
                # The witness has advanced. Old root payloads are not replay
                # authority; preserve only the witnessed root and newer drafts.
                self.db.execute("DELETE FROM archive WHERE sequence<? AND digest!=?",
                                (reference["sequence"], reference["digest"]))
                self.db.execute("DELETE FROM lineage WHERE sequence<? AND digest NOT IN "
                                "(SELECT digest FROM archive)", (reference["sequence"] - 1,))
                sizes = state_blocks(packet["payload"]["state"])
                references = self._archive_blocks(reference["digest"])
                references.update(sizes)
                references.update(self._protect_transfers(reference, transfer_binding, sizes, references, lagging))
                references.update(self._pull_blocks)
                self.chunks.prune(references, staging_budget=REPLICA_STAGING_BYTES if transfer_binding is None else None)
                self._staged_bytes = self.chunks.staged_bytes
                self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            else:
                # Earlier scoped standbys never received publication notices.
                # Avoid a single WAL transaction proportional to their history.
                protected = {reference["digest"], packet["payload"].get("previous_digest", ""), keep}
                head = self.head()
                if head:
                    protected.add(head["digest"])
                protected.update(self._transfer_roots)
                params = ",".join("?" for _ in protected)
                self.db.execute(
                    "DELETE FROM archive WHERE rowid IN (SELECT rowid FROM archive "
                    f"WHERE sequence < ? AND digest NOT IN ({params}) LIMIT ?)",
                    (reference["sequence"] - 1, *protected, SCOPED_COLLECTION_BATCH))

    def generation_floors(self, resources):
        floors={resource:0 for resource in resources}
        if not floors:
            return floors
        with self.lock:
            for resource,generation in self.db.execute("SELECT resource,generation FROM floors"):
                if resource in floors:
                    floors[resource]=max(floors[resource],generation)
            for (raw,) in self.db.execute("SELECT packet FROM archive"):
                state=json.loads(raw)["payload"]["state"]
                for row in state.get("records",[]):
                    if not isinstance(row,list) or len(row)!=3:
                        continue
                    kind,key,value=row
                    if kind=="_fence_generations" and key in floors and type(value) is int:
                        floors[key]=max(floors[key],value)
                    elif kind in ("guards","leases") and isinstance(value,dict):
                        resource=value.get("resource",key if kind=="guards" else None)
                        generation=value.get("generation")
                        if resource in floors and type(generation) is int:
                            floors[resource]=max(floors[resource],generation)
        return floors

    def bootstrap(self, state, authorization):
        """One-time scoped migration receipt, never implicit empty-state adoption."""
        if not isinstance(authorization, dict) or not authorization.get("source_receipt"):
            raise CheckpointError("Explicit initial custody receipt required")
        with self.lock:
            if self.head() is not None:
                raise CheckpointError("Checkpoint already initialized")
            packet = self._sign({
                "protocol": PROTOCOL, "service_id": self.service_id,
                "scope_digest": self.scope_digest, "sequence": 0,
                "previous_digest": "", "binding": None,
                "authorization": authorization, "state": state})
            self.install(packet)
            return packet

    def advance(self, state, current_binding):
        current_binding = binding(current_binding)
        if current_binding["service_id"] != self.service_id:
            raise CheckpointError("Wrong checkpoint service")
        with self.lock:
            old = self.packet()
            if old is None:
                raise CheckpointError("Initial custody is missing")
            if old["payload"]["state"] == state and old["payload"]["binding"] == current_binding:
                return old
            packet = self._sign({
                "protocol": PROTOCOL, "service_id": self.service_id,
                "scope_digest": self.scope_digest,
                "sequence": self.db.execute("SELECT COALESCE(MAX(sequence),-1)+1 FROM lineage").fetchone()[0],
                "previous_digest": old["digest"], "binding": current_binding,
                "state": state})
            self.install(packet)
            return packet

    def phase(self):
        with self.lock:
            row = self.db.execute("SELECT value FROM adapter WHERE singleton=1").fetchone()
            return json.loads(row[0]) if row else None

    def _phase_write(self, value):
        self.db.execute("INSERT OR REPLACE INTO adapter VALUES(1,?)",
                        (canonical(value).decode(),))

    def receipt(self, request):
        key = request.get("id")
        if not isinstance(key, str) or not key:
            raise CheckpointError("Stable adapter request ID required")
        with self.lock:
            row = self.db.execute("SELECT request_digest,reply FROM receipts WHERE id=?",
                                  (key,)).fetchone()
            if row:
                if row[0] != digest(request):
                    raise CheckpointError("Adapter request identity reused with different payload")
                return json.loads(row[1])

    def prepare(self, request, witness_head):
        b = binding(request.get("binding"))
        if request.get("protocol") != ADAPTER_PROTOCOL or request.get("operation") != "prepare":
            raise CheckpointError("Invalid preparation request")
        with self.lock:
            head = self.head()
            if b["service_id"] != self.service_id or not same_ref(head, witness_head):
                raise CheckpointError("Prepared state does not match current witnessed checkpoint")
            prior = self.receipt(request)
            phase = self.phase()
            if prior:
                if not phase or phase["binding"] != b:
                    raise CheckpointError("Preparation receipt has been superseded")
                return prior
            proof = {"checkpoint": head["digest"], "fresh": True,
                     "custody_complete": True, "ready": True}
            response = {"protocol": ADAPTER_PROTOCOL, "id": request["id"],
                        "binding": b, "phase": "prepared", "state": proof}
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self._phase_write({"binding": b, "phase": "prepared",
                                   "checkpoint": head["digest"], "fence": None})
                self.db.execute("INSERT INTO receipts VALUES(?,?,?)",
                                (request["id"], digest(request), canonical(response).decode()))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            return response

    def record_fence(self, current_binding, checkpoint, evidence):
        b = binding(current_binding)
        if not isinstance(evidence, dict) or evidence.get("fenced") is not True:
            raise CheckpointError("Observed physical fence evidence required")
        with self.lock:
            phase = self.phase()
            if not phase or phase["binding"] != b or phase["checkpoint"] != checkpoint:
                raise CheckpointError("Fence belongs to superseded preparation")
            acknowledgement = dict(evidence, binding=b, checkpoint=checkpoint,
                                   boot_epoch=b["boot_epoch"], grant_token=b["grant_token"])
            phase["fence"] = acknowledgement
            self._phase_write(phase)
            return acknowledgement

    def activate(self, request):
        b = binding(request.get("binding"))
        if request.get("protocol") != ADAPTER_PROTOCOL or request.get("operation") != "activate":
            raise CheckpointError("Invalid activation request")
        with self.lock:
            phase = self.phase()
            if (not phase or phase["binding"] != b
                    or phase["checkpoint"] != request.get("checkpoint")
                    or not phase.get("fence")
                    or phase["fence"] != request.get("fence_ack")):
                raise CheckpointError("Activation lacks the retained exact physical fence")
            prior = self.receipt(request)
            if prior:
                return prior
            response = {"protocol": ADAPTER_PROTOCOL, "id": request["id"],
                        "binding": b, "phase": "active", "checkpoint": phase["checkpoint"]}
            self.db.execute("BEGIN IMMEDIATE")
            try:
                phase["phase"] = "active"
                self._phase_write(phase)
                self.db.execute("INSERT INTO receipts VALUES(?,?,?)",
                                (request["id"], digest(request), canonical(response).decode()))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            return response
