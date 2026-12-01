"""One fenced logical owner for the complete canonical site controller state.

Physical provider generations and assistant ownership epochs belong to their
existing protocols. Moving this database never invents physical quiescence or
replays an uncertain command. Effect admission is fenced before dispatch. SQLite supplies transaction isolation
for concurrent signed reads and the controller writer.

Only changed hash buckets are read for checkpoints. The local bucket index and
dirty set are disposable projections, not a shared or historical journal.
"""
import hashlib
import json
import threading

from . import session_api
from .checkpoint_chunks import describe_shard
from .store import Fault, digest
from .service_checkpoint import binding, canonical

FORMAT = "biomerte-controller-state/1"


def bucket(key):
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:2]


class ControllerAuthority:
    def __init__(self, app, config, current_binding):
        self.app, self.config, self.binding = app, config, binding(current_binding)
        self.lock = threading.RLock()
        self.app.controller_binding = dict(self.binding)
        if config.get("authority_kind") != "controller" or not app.controller_runtime:
            raise Fault("Explicit managed controller runtime required", 403)
        if app.stores["site"].remote:
            raise Fault("Controller authority requires local durable SQLite")
        if app.node != config["authority_id"] or app.site != config["site"]:
            raise Fault("Controller private identity differs from logical authority", 403)
        if self.binding["service_id"] != config["service_id"]:
            raise Fault("Wrong controller service grant binding", 403)
        self.shards = {}
        self.snapshot_reads = 0
        self.events = None
        self.stream_publishers = {}
        self.checkpoint_streams = None
        self._initialize_checkpoint_index()
        from . import controller_events  # register exact native event operation schemas
        from .assistant_support import seed_controller_control
        self.app.stores["site"].execute(lambda tx: seed_controller_control(tx, self.app))

    def _initialize_checkpoint_index(self):
        # Triggers capture direct canonical SQL changes as well as Records.put,
        # including deletions and changes committed before a process crashes.
        with self.app.stores["site"].connection() as db:
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS controller_checkpoint_rows(
                    kind TEXT,id TEXT,prefix TEXT,PRIMARY KEY(kind,id));
                CREATE INDEX IF NOT EXISTS controller_checkpoint_prefix
                    ON controller_checkpoint_rows(kind,prefix,id);
                CREATE TABLE IF NOT EXISTS controller_checkpoint_dirty(
                    kind TEXT,id TEXT,PRIMARY KEY(kind,id));
                CREATE TRIGGER IF NOT EXISTS controller_checkpoint_insert
                    AFTER INSERT ON records BEGIN
                    INSERT OR REPLACE INTO controller_checkpoint_dirty VALUES(NEW.kind,NEW.id);
                    END;
                CREATE TRIGGER IF NOT EXISTS controller_checkpoint_update_old
                    AFTER UPDATE ON records BEGIN
                    INSERT OR REPLACE INTO controller_checkpoint_dirty VALUES(OLD.kind,OLD.id);
                    INSERT OR REPLACE INTO controller_checkpoint_dirty VALUES(NEW.kind,NEW.id);
                    END;
                CREATE TRIGGER IF NOT EXISTS controller_checkpoint_delete
                    AFTER DELETE ON records BEGIN
                    INSERT OR REPLACE INTO controller_checkpoint_dirty VALUES(OLD.kind,OLD.id);
                    END;
                CREATE TABLE IF NOT EXISTS controller_checkpoint_payloads(
                    kind TEXT,prefix TEXT,digest TEXT,payload BLOB,PRIMARY KEY(kind,prefix));
                CREATE INDEX IF NOT EXISTS controller_checkpoint_payload_digest
                    ON controller_checkpoint_payloads(digest);
                DELETE FROM controller_checkpoint_payloads;
                DELETE FROM controller_checkpoint_rows;
                INSERT OR REPLACE INTO controller_checkpoint_dirty SELECT kind,id FROM records;
                COMMIT;
            """)

    def _read_shard(self, tx, kind, prefix):
        rows = [[k, key, json.loads(raw)] for k, key, raw in tx.db.execute(
            "SELECT r.kind,r.id,r.value FROM controller_checkpoint_rows i "
            "JOIN records r ON r.kind=i.kind AND r.id=i.id "
            "WHERE i.kind=? AND i.prefix=? ORDER BY r.id", (kind, prefix))]
        self.snapshot_reads += 1
        return canonical(rows), len(rows)

    def checkpoint_is_dirty(self):
        # Canonical record triggers also cover writes made outside this object.
        return self.app.stores["site"].execute(
            lambda tx: tx.db.execute(
                "SELECT 1 FROM controller_checkpoint_dirty LIMIT 1").fetchone() is not None,
            read_only=True)

    def snapshot(self):
        with self.lock:
            updates = {}
            lifecycle = self.checkpoint_streams
            def read(tx):
                nonlocal lifecycle
                dirty = list(tx.db.execute(
                    "SELECT kind,id FROM controller_checkpoint_dirty ORDER BY kind,id"))
                affected = set()
                for kind, key in dirty:
                    prefix = bucket(key)
                    affected.add((kind, prefix))
                    tx.db.execute("DELETE FROM controller_checkpoint_rows WHERE kind=? AND id=?",
                                  (kind, key))
                    tx.db.execute("INSERT INTO controller_checkpoint_rows "
                                  "SELECT kind,id,? FROM records WHERE kind=? AND id=?",
                                  (prefix, kind, key))
                for kind, prefix in sorted(affected):
                    raw, count = self._read_shard(tx, kind, prefix)
                    entry = describe_shard(kind, prefix, raw) if count else None
                    updates[(kind, prefix)] = entry
                    if entry:
                        tx.db.execute("INSERT OR REPLACE INTO controller_checkpoint_payloads "
                                      "VALUES(?,?,?,?)", (kind, prefix, entry["digest"], raw))
                    else:
                        tx.db.execute("DELETE FROM controller_checkpoint_payloads "
                                      "WHERE kind=? AND prefix=?", (kind, prefix))
                if self.stream_publishers:
                    from .controller_stream_lifecycle import ADMISSION_RECORDS, snapshot_streams
                    if lifecycle is None or any(kind in ADMISSION_RECORDS for kind, _ in affected):
                        observed = snapshot_streams(tx, self.app)
                        if observed != lifecycle:
                            lifecycle = observed
                tx.db.execute("DELETE FROM controller_checkpoint_dirty")
            self.app.stores["site"].execute(read)
            self.checkpoint_streams = lifecycle
            for key, entry in updates.items():
                if entry is None:
                    self.shards.pop(key, None)
                else:
                    self.shards[key] = entry
            shards = [dict(shard, blocks=[dict(block) for block in shard["blocks"]])
                      for _, shard in sorted(self.shards.items())]
            return dict(format=FORMAT, authority=self.app.node, site=self.app.site,
                        shards=shards)

    def snapshot_chunk(self, shard_digest):
        """Read the captured root even while newer canonical transactions commit."""
        def read(tx):
            row = tx.db.execute("SELECT payload FROM controller_checkpoint_payloads "
                                "WHERE digest=?", (shard_digest,)).fetchone()
            if row is None:
                raise Fault("Checkpoint shard is not in the captured root", 409)
            return row[0]
        return self.app.stores["site"].execute(read, read_only=True)

    def maintain(self):
        return self.app.tick("site")

    def _check(self, envelope, preparing):
        if preparing:
            raise Fault("Controller effect admission is unavailable during preparation", 503)
        if not isinstance(envelope, dict):
            raise Fault("Signed envelope required", 403)
        auth, args = envelope.get("auth"), envelope.get("arguments")
        request = envelope.get("id")
        if (envelope.get("site") != self.app.site or envelope.get("realm") != "site"
                or not isinstance(args, dict) or not isinstance(auth, dict)
                or not isinstance(auth.get("actor"), str)
                or not isinstance(auth.get("signature"), str)
                or not (isinstance(request, str) and request or isinstance(request, dict))):
            raise Fault("Exact signed site envelope required", 403)
        if set(envelope) - {"site","realm","operation","arguments","id","auth","controller"}:
            raise Fault("Unexpected signed envelope fields", 403)
        if envelope.get("controller") not in (None, self.app.node) and \
                envelope.get("controller") not in self.app.controller_aliases:
            raise Fault("Request addressed to another controller authority", 403)
        if envelope.get("operation") in session_api.EXTERNAL:
            raise Fault("External ownership sessions cannot move a managed controller domain", 409)
        return envelope["operation"], args, auth

    def call(self, envelope, preparing):
        name, args, auth = self._check(envelope, preparing)
        if name in ("gateway.events.change","gateway.events.grok"):
            if self.events is None:
                raise Fault("Managed event delivery binding is unavailable",503)
            # The daemon serializes calls. Do not hold the snapshot lock during
            # a callback barrier that must publish committed event state.
            return self.events.call(envelope)
        return self.app.call(name, args, envelope["id"], "site", auth=auth,
                             controller=envelope.get("controller"))

    def fresh_authorize(self, groups):
        def check(tx):
            verified = {}
            replies = []
            for envelopes in groups:
                try:
                    values = []
                    for envelope in envelopes:
                        # The same signed provider observation can serve multiple
                        # subscribers within this committed snapshot.
                        key = id(envelope)
                        if key not in verified:
                            name, args, auth = self._check(envelope, False)
                            verified[key] = self.app.call(name, args, envelope["id"], "site", auth=auth,
                                controller=envelope.get("controller"), fresh_view=tx)
                        values.append(verified[key])
                    replies.append(values)
                except (Fault, ValueError, KeyError, TypeError) as error:
                    replies.append(error)
            return replies
        return self.app.stores["site"].execute(check, read_only=True)

    def call_status_group(self, envelopes):
        def read(tx):
            view = tx, {}
            replies = []
            for envelope in envelopes:
                try:
                    name, args, auth = self._check(envelope, False)
                    if name != "cap.status":
                        raise Fault("Expected a status read", 400)
                    replies.append(self.app.call(name, args, envelope["id"], "site", auth=auth,
                                                 controller=envelope.get("controller"), status_view=view))
                except (ValueError, Fault, TypeError, KeyError) as error:
                    replies.append(error)
            return replies
        return self.app.stores["site"].execute(read, read_only=True)

    def pair(self, operation, payload, preparing=False):
        if preparing:
            raise Fault("Controller pairing is unavailable during preparation", 503)
        if not isinstance(payload, dict):
            raise Fault("Exact pairing payload required")
        if operation == "begin" and set(payload) == {"public_key","label"}:
            if not all(isinstance(payload[k], str) for k in payload):
                raise Fault("Pairing public key and label must be strings")
            return self.app.begin_pair(payload["public_key"],payload["label"])
        if operation == "finish" and set(payload) == {"proof"}:
            proof = payload["proof"]
            if (not isinstance(proof, dict) or set(proof) != {"key","signature"}
                    or not all(isinstance(proof[k], str) for k in proof)):
                raise Fault("Exact signed pairing proof required")
            return self.app.finish_pair(proof)
        raise Fault("Only pairing begin and finish are public operations", 403)

    def inspect(self, session, authority=None):
        grant = self.app.call("stream.inspect", {"session": session},
                             "controller-inspect-" + session, "site")
        if authority is not None and grant["authority"] != authority:
            raise Fault("Stream grant belongs to another authority",403)
        from .controller_stream_lifecycle import advertised_grant
        return advertised_grant(grant, self.stream_publishers)

    def capability_demand(self, scope):
        """Snapshot one fenced capacity slot without refreshing its lease."""
        fields = {"provider", "resource", "contract"}
        if (not isinstance(scope, dict) or
                set(scope) not in (fields, fields | {"slot"}, fields | {"slots"}) or
                not all(isinstance(scope[k], str) and 0 < len(scope[k]) <= 192 for k in fields)):
            raise Fault("Exact capability lease scope required")
        slots = scope.get("slots", [scope.get("slot", 0)])
        if (not isinstance(slots, list) or not slots or
                any(type(index) is not int or index < 0 for index in slots) or
                len(set(slots)) != len(slots)):
            raise Fault("Distinct nonnegative slot numbers required")
        from .providers import admitted, capacity_of, slot_guard

        def inspect_slot(tx, index):
            key = slot_guard(scope["resource"], index)
            guard = tx.get("guards", key, {})
            lease = tx.get("leases", guard.get("holder", ""), {})
            if (lease.get("state") not in ("fencing", "bound") or lease.get("shared_parent") or
                    lease.get("guard") != key or lease.get("generation") != guard.get("generation") or
                    any(lease.get(k) != scope[k] for k in fields)):
                return None
            offer = tx.get("offers", lease["offer"])
            if not offer or not admitted(tx, offer):
                return None
            capacity = capacity_of(tx, offer)
            if index >= capacity or (set(scope) == fields and capacity != 1):
                return None
            return {"id": lease["id"], "generation": lease["generation"]}

        def read(tx):
            if "slots" in scope:
                return {"slots": {str(index): inspect_slot(tx, index) for index in slots}}
            return {"lease": inspect_slot(tx, slots[0])}

        return self.app.stores["site"].execute(read, read_only=True)

    def prepare_fences(self, prepared_checkpoint, retained_floors=None):
        # This is logical write ownership, not a physical resource-generation
        # fence. Existing action/lease/stream and assistant epoch rows are intact.
        def prepare(tx):
            old = tx.get("_controller_authority", "current")
            if old and old["binding"] == self.binding:
                if old["checkpoint"] != prepared_checkpoint:
                    raise Fault("Controller prepared checkpoint changed", 409)
                return old
            return tx.put("_controller_authority", "current",
                dict(binding=self.binding, checkpoint=prepared_checkpoint, phase="prepared"))
        return self.app.stores["site"].execute(prepare)

    def finish_fences(self):
        def finish(tx):
            row = tx.need("_controller_authority", "current")
            if row["binding"] != self.binding:
                raise Fault("Controller preparation belongs to another service grant", 409)
            evidence = dict(fenced=True, fence_kind="logical-controller",
                authority=self.app.node, resources={}, binding=self.binding,
                checkpoint=row["checkpoint"], boot_epoch=self.binding["boot_epoch"],
                grant_token=self.binding["grant_token"])
            if row["phase"] != "fenced":
                row.update(phase="fenced", evidence=evidence)
                tx.put("_controller_authority", "current", row)
            return evidence
        return self.app.stores["site"].execute(finish)
