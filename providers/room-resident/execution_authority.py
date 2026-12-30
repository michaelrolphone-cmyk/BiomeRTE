"""Mac-side ownership journal for one Room, independent of physicalEpoch.

The host applies the existing numerical acceptance rules *before* offering a
boundary. Only the union of snapshot and command receipts committed here can
survive loss of that host. Observing a frame never commits a boundary.

Use one long-lived instance for the Mac stream ingress. A replacement ingress
must acquire a fresh epoch. Readers can separately inspect status, boundaries
and action receipts, including after a checkpoint reply was lost.
"""
from contextlib import contextmanager
import hashlib
import json
import math
import os
import sqlite3
import sys
import threading
import time


class Fenced(RuntimeError):
    """The owner, predecessor, order or evidence does not match the journal."""


def _digest(data):
    if not isinstance(data, bytes) or not data:
        raise ValueError("Expected nonempty snapshot bytes")
    return hashlib.sha256(data).hexdigest()


def _name(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected nonblank identity")
    return value


def _seq(value):
    return type(value) is int and 0 <= value < 2**63


def _number(value):
    return type(value) in (float, int) and 0 <= value <= sys.float_info.max


def _json(value):
    if not isinstance(value, dict) or not all(isinstance(k, str) for k in value):
        raise ValueError("Expected JSON object")
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def verify_prior(path,source):
    """Inspect a consistent read transaction without renewing or acquiring ownership."""
    if not path.exists():
        return None
    from execution_host import unpack
    db = sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)
    try:
        row = db.execute('''SELECT b.sequence,b.clock,b.sha256,s.snapshot
                            FROM room_owner o JOIN room_boundaries b USING(sequence)
                            JOIN room_snapshot s ON s.singleton=o.singleton''').fetchone()
        if row is None:
            if db.execute('SELECT 1 FROM room_owner').fetchone():
                raise Fenced('Incomplete Room ownership journal')
            return None
        sequence,clock,digest,data = row
        if _digest(data)!=digest:
            raise Fenced('Corrupt earlier snapshot')
        boundary = unpack(data)
        if (boundary['source']!=source or boundary['sequence']!=sequence or
                boundary['state']['clock']!=clock):
            raise Fenced('The previous physical journal requires its matching release')
        return dict(sequence=sequence,clock=clock,sha256=digest)
    finally:
        db.close()


class ExecutionAuthority:
    """Serialize grants and commits on local storage, never across a WAN."""

    def __init__(self, path, *, now=time.time):
        self._now = now
        self._lock = threading.RLock()
        self._ingress = None
        self._streams = {}
        if str(path) != ":memory:":
            # The file contains private physical state. Create it before
            # enabling WAL so SQLite also uses private sidecar permissions.
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(fd)
        db = self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        db.row_factory = sqlite3.Row
        db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=FULL;
            PRAGMA fullfsync=ON;
            CREATE TABLE IF NOT EXISTS room_owner(
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                host_id TEXT, epoch INTEGER NOT NULL, expires REAL NOT NULL,
                sequence INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS room_boundaries(
                sequence INTEGER PRIMARY KEY, clock REAL NOT NULL, epoch INTEGER NOT NULL,
                sha256 TEXT NOT NULL, parent_sha256 TEXT, outcomes_sha256 TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS room_snapshot(
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), snapshot BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS room_commands(
                ordinal INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, payload TEXT NOT NULL,
                source TEXT, revision INTEGER,
                state TEXT NOT NULL, epoch INTEGER, sequence INTEGER, receipt TEXT, evidence TEXT);
            CREATE TABLE IF NOT EXISTS room_effects(
                command TEXT PRIMARY KEY, action TEXT NOT NULL UNIQUE, epoch INTEGER NOT NULL,
                sequence INTEGER NOT NULL, outcome TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS room_host_sources(
                source TEXT PRIMARY KEY, host_id TEXT NOT NULL, epoch INTEGER NOT NULL,
                physical_sequence INTEGER NOT NULL, receipt TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS room_host_source_deliveries(
                ordinal INTEGER PRIMARY KEY AUTOINCREMENT, viewer TEXT NOT NULL,
                source TEXT NOT NULL, UNIQUE(viewer,source));
            CREATE INDEX IF NOT EXISTS room_command_queue ON room_commands(state, ordinal);
            CREATE UNIQUE INDEX IF NOT EXISTS room_input_order ON room_commands(source, revision);
        """)

    def close(self):
        with self._lock:
            self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @contextmanager
    def _transaction(self, *, read=False):
        with self._lock, self._db as db:
            db.execute("BEGIN" if read else "BEGIN IMMEDIATE")
            yield db

    def _head(self, db):
        row = db.execute("""
            SELECT o.host_id,o.epoch,o.expires,o.sequence,b.clock,b.sha256
            FROM room_owner o JOIN room_boundaries b USING(sequence)
        """).fetchone()
        if row is None:
            return dict(seeded=False, active=False, host_id=None, epoch=0, expires=0,
                        sequence=None, clock=None, sha256=None)
        now = self._now()
        if not _number(now):
            raise Fenced("Invalid authority clock")
        return dict(row, seeded=True, active=row["host_id"] is not None and now < row["expires"])

    def _require(self, db, host_id, epoch):
        head = self._head(db)
        if not (head["active"] and _seq(epoch) and epoch == head["epoch"]
                and host_id == head["host_id"]):
            raise Fenced("Expired or different Room owner")
        return head

    def status(self):
        with self._transaction(read=True) as db:
            return self._head(db)

    def boundary(self, sequence):
        """Read small, durable commit evidence even after a newer snapshot."""
        if not _seq(sequence):
            raise ValueError("Invalid sequence")
        with self._transaction(read=True) as db:
            row = db.execute("SELECT * FROM room_boundaries WHERE sequence=?", (sequence,)).fetchone()
            return dict(row) if row else None

    def seed(self, snapshot, *, sequence=0, clock=0.0):
        digest = _digest(snapshot)
        if not _seq(sequence) or not _number(clock):
            raise ValueError("Invalid initial boundary")
        with self._transaction() as db:
            if db.execute("SELECT 1 FROM room_owner").fetchone():
                raise Fenced("Room already initialized")
            db.execute("INSERT INTO room_owner VALUES(1,NULL,0,0,?)", (sequence,))
            db.execute("INSERT INTO room_boundaries VALUES(?,?,0,?,NULL,?)",
                       (sequence, clock, digest, _digest(b"{}")))
            db.execute("INSERT INTO room_snapshot VALUES(1,?)", (snapshot,))
        return digest

    def _deadline(self, ttl, previous=None):
        now = self._now()
        if not _number(now) or not _number(ttl) or not now < now + ttl < math.inf:
            raise ValueError("Expected finite positive lease duration")
        if previous is not None and now >= previous:
            raise Fenced("Lease expired while renewing")
        return now + ttl

    def acquire(self, host_id, *, ttl):
        """Grant exclusively, after the old host drained or its lease expired."""
        _name(host_id)
        with self._transaction() as db:
            head = self._head(db)
            if not head["seeded"] or head["active"]:
                raise Fenced("Room not initialized or owner still active")
            epoch = head["epoch"] + 1
            db.execute("UPDATE room_commands SET state='uncertain' WHERE state='dispatched'")
            db.execute("UPDATE room_owner SET host_id=?, epoch=?, expires=?",
                       (host_id, epoch, self._deadline(ttl)))
            self._streams.clear()
            self._ingress = (host_id, epoch)
        return epoch

    def renew(self, host_id, epoch, *, ttl):
        with self._transaction() as db:
            head = self._require(db, host_id, epoch)
            expires = self._deadline(ttl, head["expires"])
            db.execute("UPDATE room_owner SET expires=?", (expires,))
        return expires

    def release(self, host_id, epoch):
        """Fence a stopped owner. Mark any delivery lacking a commit uncertain."""
        with self._transaction() as db:
            self._require(db, host_id, epoch)
            db.execute("UPDATE room_commands SET state='uncertain' WHERE state='dispatched'")
            db.execute("UPDATE room_owner SET host_id=NULL, expires=0")
            self._ingress = None
            self._streams.clear()

    def restore(self, host_id, epoch):
        with self._transaction(read=True) as db:
            head = self._require(db, host_id, epoch)
            row = db.execute("SELECT snapshot FROM room_snapshot").fetchone()
            if not row or not row[0] or _digest(row[0]) != head["sha256"]:
                raise Fenced("Physical snapshot missing or damaged")
            return dict(snapshot=row[0], sequence=head["sequence"], clock=head["clock"],
                        sha256=head["sha256"])

    def enqueue(self, action_id, payload, *, source=None, revision=None, host_id=None, epoch=None):
        """The stable action ID is an idempotency key, never a mutable slot.

        For sequenced controls, supply a stable source and increasing counter
        so a delayed input cannot reverse a newer one. Inputs from execution
        hosts must also present the grant. Owner intentions can queue offline.
        """
        _name(action_id)
        data = _json(payload)
        if source is not None or revision is not None:
            _name(source)
            if not _seq(revision):
                raise ValueError("Expected source revision")
        with self._transaction() as db:
            if host_id is not None or epoch is not None:
                self._require(db, host_id, epoch)
            row = db.execute("SELECT ordinal,payload,source,revision FROM room_commands WHERE id=?",
                             (action_id,)).fetchone()
            if row:
                if (data, source, revision) != (row["payload"], row["source"], row["revision"]):
                    raise Fenced("Action ID reused with changed intent")
                return row["ordinal"]
            if source is not None and db.execute(
                "SELECT 1 FROM room_commands WHERE source=? AND revision>=? LIMIT 1",
                (source, revision)
            ).fetchone():
                raise Fenced("Duplicate or stale source revision")
            return db.execute("""INSERT INTO room_commands(id,payload,source,revision,state)
                                 VALUES(?,?,?,?,'pending')""",
                              (action_id, data, source, revision)).lastrowid

    def command(self, action_id):
        with self._transaction(read=True) as db:
            row = db.execute("SELECT * FROM room_commands WHERE id=?", (_name(action_id),)).fetchone()
            if not row:
                return None
            state = row["state"]
            if state == "dispatched" and not self._head(db)["active"]:
                state = "uncertain"
            return dict(id=row["id"], order=row["ordinal"], payload=json.loads(row["payload"]),
                        source=row["source"], revision=row["revision"],
                        epoch=row["epoch"], sequence=row["sequence"], state=state,
                        receipt=json.loads(row["receipt"]) if row["receipt"] else None,
                        evidence=row["evidence"])

    def effect(self, command):
        """Return only a durable native outcome. Admission alone is insufficient."""
        with self._transaction(read=True) as db:
            row = db.execute("SELECT * FROM room_effects WHERE command=?", (_name(command),)).fetchone()
            return (dict(command=command,epoch=row["epoch"],sequence=row["sequence"],
                         outcome=json.loads(row["outcome"])) if row else None)

    def unresolved(self):
        """Return IDs in original delivery order for post-crash reconciliation."""
        with self._transaction(read=True) as db:
            return [r[0] for r in db.execute(
                """SELECT id FROM room_commands
                   WHERE state='uncertain' OR (state='dispatched' AND ?)
                   ORDER BY ordinal""", (not self._head(db)["active"],))]

    def dispatch(self, host_id, epoch, limit=1):
        """Reserve an ordered prefix before transmission. No automatic replay."""
        if not _seq(limit) or limit == 0:
            raise ValueError("Expected positive batch size")
        with self._transaction() as db:
            self._require(db, host_id, epoch)
            if db.execute("SELECT 1 FROM room_commands WHERE state IN ('uncertain','dispatched') LIMIT 1").fetchone():
                return []
            actions = [dict(id=row["id"], order=row["ordinal"], payload=json.loads(row["payload"]))
                       for row in db.execute("""SELECT * FROM room_commands WHERE state='pending'
                                                ORDER BY ordinal LIMIT ?""", (limit,))]
            db.executemany("UPDATE room_commands SET state='dispatched',epoch=? WHERE id=?",
                           [(epoch, a["id"]) for a in actions])
            if actions:
                self._require(db, host_id, epoch)
            return actions

    def parked(self, host_id, epoch, sequence, queued):
        """A drained host has locked out writers before reporting its queue.

        Requeue only the exact unconsumed entries from that epoch. No inference
        about nonexecution can be drawn from missing or delayed receipts.
        """
        with self._transaction() as db:
            head = self._require(db, host_id, epoch)
            if head["sequence"] != sequence:
                raise Fenced("Stale drain proof")
            for command in queued:
                if not _seq(command["order"]):
                    raise Fenced("Invalid pending command")
                changed = db.execute("""UPDATE room_commands SET state='pending',epoch=NULL
                        WHERE id=? AND ordinal=? AND state='dispatched' AND epoch=?""",
                        (_name(command["id"]), command["order"], epoch))
                if changed.rowcount != 1:
                    raise Fenced("Wrong parked command")

    def resolve(self, host_id, epoch, action_id, *, decision, evidence):
        """Only explicit proof of nonexecution permits requeue. Retire keeps
        the uncertain history without claiming success or retrying the action.
        """
        _name(evidence)
        if decision not in ("retire", "not_executed"):
            raise ValueError("Expected retire or not_executed")
        new_state = "retired" if decision == "retire" else "pending"
        with self._transaction() as db:
            self._require(db, host_id, epoch)
            changed = db.execute("""UPDATE room_commands SET state=?, evidence=?
                                    WHERE id=? AND state='uncertain'""",
                                 (new_state, evidence, _name(action_id)))
            if changed.rowcount != 1:
                raise Fenced("No matching uncertain delivery")

    def checkpoint(self, host_id, epoch, sequence, clock, snapshot, *,
                   outcomes=None, effects=None, parent_sha256=None):
        """Atomically adopt an accepted boundary and a prefix of action results.

        Sequence counts accepted *boundaries*, not frames or attempted steps.
        A rejected attempt may have a receipt but earns no physical time.
        The caller must pass the previously accepted material state in that case.
        """
        if not _seq(sequence) or not _number(clock):
            raise ValueError("Invalid checkpoint sequence or clock")
        digest = _digest(snapshot)
        outcomes = {} if outcomes is None else outcomes
        effects = {} if effects is None else effects
        outcome_hash = _digest(_json(dict(admissions=outcomes,effects=effects) if effects else outcomes).encode())
        receipts = {_name(key): _json(value) for key, value in outcomes.items()}
        with self._transaction() as db:
            head = self._require(db, host_id, epoch)
            if sequence <= head["sequence"]:
                old = db.execute("SELECT * FROM room_boundaries WHERE sequence=?", (sequence,)).fetchone()
                if (old and old["epoch"] == epoch and old["clock"] == clock
                        and old["sha256"] == digest and old["outcomes_sha256"] == outcome_hash
                        and (parent_sha256 is None or old["parent_sha256"] == parent_sha256)):
                    return digest  # Lost acknowledgement. Do not rewind the head.
                raise Fenced("Conflicting or stale checkpoint")
            if clock < head["clock"] or (parent_sha256 is not None and parent_sha256 != head["sha256"]):
                raise Fenced("Clock regression or wrong physical predecessor")
            if receipts:
                pending = db.execute("""SELECT id FROM room_commands
                    WHERE state='dispatched' AND epoch=? ORDER BY ordinal LIMIT ?""",
                                     (epoch, len(receipts)))
                if {row["id"] for row in pending} != set(receipts):
                    raise Fenced("Wrong action, epoch or receipt order")
                db.executemany("UPDATE room_commands SET state='settled',sequence=?,receipt=? WHERE id=?",
                               [(sequence, receipt, key) for key, receipt in receipts.items()])
            for command,result in effects.items():
                row = db.execute("SELECT receipt FROM room_commands WHERE id=? AND state='settled'",
                                 (_name(command),)).fetchone()
                action = _name(result["id"])
                if not row or json.loads(row[0]).get("actionId") != action or type(result["ok"]) is not bool:
                    raise Fenced("Native outcome does not match admitted action")
                old = db.execute("SELECT outcome,epoch FROM room_effects WHERE command=?", (command,)).fetchone()
                outcome = _json(result)
                if old and (old[0]!=outcome or old[1]!=epoch):
                    raise Fenced("Conflicting native effect")
                if not old:
                    db.execute("INSERT INTO room_effects VALUES(?,?,?,?,?)",(command,action,epoch,sequence,outcome))
            db.execute("INSERT INTO room_boundaries VALUES(?,?,?,?,?,?)",
                       (sequence, clock, epoch, digest, head["sha256"], outcome_hash))
            if db.execute("UPDATE room_snapshot SET snapshot=?", (snapshot,)).rowcount != 1:
                raise Fenced("No durable snapshot slot")
            self._require(db, host_id, epoch)  # A large local write can outlast the grant.
            db.execute("UPDATE room_owner SET sequence=?", (sequence,))
        return digest

    def pin_source(self,host_id,epoch,physical_sequence,receipt,viewer):
        """Record an immutable host-validated archive before publishing its pixels.
        Small receipt only, not a new body checkpoint or per-step mesh transfer.
        """
        import re
        source=receipt.get('id') if isinstance(receipt,dict) else None
        if (not isinstance(source,str) or not re.fullmatch('[a-f0-9]{32}',source)
                or not isinstance(receipt.get('digest'),str) or not re.fullmatch('[a-f0-9]{64}',receipt['digest'])
                or not _number(receipt.get('clock')) or not _seq(physical_sequence)
                or not isinstance(viewer,str) or not viewer):
            raise ValueError('Invalid hosted source receipt')
        encoded=_json(receipt)
        with self._transaction() as db:
            self._require(db,host_id,epoch)
            old=db.execute('SELECT host_id,epoch,receipt FROM room_host_sources WHERE source=?',(source,)).fetchone()
            if old and tuple(old)!=(host_id,epoch,encoded):
                raise Fenced('Changed hosted source identity')
            db.execute('INSERT OR IGNORE INTO room_host_sources VALUES(?,?,?,?,?)',(source,host_id,epoch,physical_sequence,encoded))
            db.execute('INSERT OR IGNORE INTO room_host_source_deliveries(viewer,source) VALUES(?,?)',(viewer,source))
        return source

    def source(self,source):
        with self._transaction(read=True) as db:
            row=db.execute('SELECT * FROM room_host_sources WHERE source=?',(source,)).fetchone()
            return dict(row,receipt=json.loads(row['receipt'])) if row else None

    def acknowledge_source(self,viewer,source,pending):
        with self._transaction() as db:
            row=db.execute('SELECT ordinal FROM room_host_source_deliveries WHERE viewer=? AND source=?',(viewer,source)).fetchone()
            if not row:return
            for old in db.execute('SELECT ordinal,source FROM room_host_source_deliveries WHERE viewer=? AND ordinal<?',(viewer,row[0])).fetchall():
                if old['source'] not in pending:db.execute('DELETE FROM room_host_source_deliveries WHERE ordinal=?',(old['ordinal'],))

    def source_deliveries(self,host_id,epoch):
        with self._transaction(read=True) as db:
            return [dict(row,receipt=json.loads(row['receipt'])) for row in db.execute(
                'SELECT s.*,d.viewer FROM room_host_sources s JOIN room_host_source_deliveries d USING(source) WHERE s.host_id=? AND s.epoch=?',
                (host_id,epoch))]

    def admit(self, host_id, epoch, stream, sequence, physical_sequence):
        """Filter delayed samples before publication, independently per stream.

        Several camera frames can describe one accepted state. A frame may
        precede the next durable checkpoint, but can never advance it. This
        guard is additional to the native sensor's freshness and identity tests.
        """
        if not (_seq(sequence) and _seq(physical_sequence) and _seq(epoch)
                and isinstance(stream, str) and stream.strip()):
            return False
        with self._transaction(read=True) as db:
            if self._ingress != (host_id, epoch):
                return False
            try:
                head = self._require(db, host_id, epoch)
            except Fenced:
                return False
            last, physical = self._streams.get(stream, (-1, 0))
            if sequence <= last or physical_sequence < max(head["sequence"], physical):
                return False
            self._streams[stream] = sequence, physical_sequence
            return True
