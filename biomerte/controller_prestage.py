"""Build a private, unserved controller database for a later ordinary prepare."""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import pathlib
import shutil
import sqlite3
import stat
import tempfile
import time

from .checkpoint_chunks import STATE_FORMAT, canonical, canonical_shard_rows, valid_digest, verified_shard
from .service_checkpoint import CheckpointError, CheckpointStore

MARKER = "controller-standby.json"
CLAIMED = "controller-standby-claimed"
BOOTSTRAPPED = "controller-standby-bootstrap-complete"
MIB = 1024 * 1024


@contextlib.contextmanager
def exclusive(home):
    fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise CheckpointError("Controller standby is being updated or claimed") from exc
        yield fd
    finally:
        os.close(fd)


def durable_create(path, data, directory_fd):
    with path.open("xb") as out:
        os.fchmod(out.fileno(), 0o600)
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    os.fsync(directory_fd)


def durable_replace(path, data, directory_fd):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temporary = pathlib.Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
            os.replace(temporary, path)
            os.fsync(directory_fd)
        finally:
            temporary.unlink(missing_ok=True)


def authority_files(home, private_dir, config, *, create_links=False, require_marker=True):
    expected = dict(format=1, mode="managed-authority", site=config["site"],
                    service_id=config["service_id"], authority_id=config["authority_id"],
                    controller_aliases=config.get("controller_aliases", []))
    for name in ("node.json", "node.key"):
        target = home / name
        source = str(pathlib.Path(private_dir) / name)
        if target.is_symlink():
            if os.readlink(target) != source:
                raise CheckpointError("Unexpected service private material link")
        elif target.exists() or not create_links:
            raise CheckpointError("Service private material must use its read-only binding")
        else:
            target.symlink_to(source)
    marker = home / "controller-authority.json"
    if require_marker or os.path.lexists(marker):
        if marker.is_symlink() or not marker.is_file() or json.loads(marker.read_bytes()) != expected:
            raise CheckpointError("Controller authority marker differs from prepared identity")
    return expected


def check_database_files(home, live=None):
    for name in ("site.sqlite", "site.sqlite-journal", "site.sqlite-wal", "site.sqlite-shm"):
        path = home / name
        if not os.path.lexists(path):
            continue
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise CheckpointError("Separate private standby SQLite files required")
        if live is not None and (live / name).exists() and path.samefile(live / name):
            raise CheckpointError("Standby SQLite aliases a live controller file")


@contextlib.contextmanager
def preparing_home(home):
    home = pathlib.Path(home)
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    with exclusive(home) as fd:
        yield fd


def claim_seed(home, directory_fd=None):
    """Fence offline writers before the normal helper opens this mounted database."""
    home = pathlib.Path(home)
    with (preparing_home(home) if directory_fd is None else contextlib.nullcontext(directory_fd)) as fd:
        seed = (home / MARKER).is_file()
        if not seed and (home / "site.sqlite").is_file():
            return False
        if seed and not (home / BOOTSTRAPPED).is_file():
            raise CheckpointError("Private standby bootstrap has not completed")
        if not (home / CLAIMED).exists():
            durable_create(home / CLAIMED, b"claimed by controller preparation\n", fd)
        if seed:
            check_database_files(home)
            marker = home / "controller-authority.json"
            data = json.loads(marker.read_bytes())
            if data.get("mode") == "offline-standby":
                durable_replace(marker, canonical(dict(data, mode="managed-authority")), fd)
        return seed


def seed_proof(home, binding, digest):
    inode = (home / "site.sqlite").stat()
    return hashlib.sha256(canonical([binding, digest, inode.st_dev, inode.st_ino])).hexdigest().encode()


def verify_replayed_prepare(home, binding, digest):
    home = pathlib.Path(home)
    if not (home / "site.sqlite").is_file():
        raise CheckpointError("Cached prepare has no materialized controller database")
    if (home / MARKER).exists():
        proof = home / "controller-standby-prepared"
        if not proof.is_file() or proof.read_bytes() != seed_proof(home, binding, digest):
            raise CheckpointError("Newly mounted standby requires a new controller preparation grant")


def record_validated_seed(home, binding, digest, directory_fd=None):
    home = pathlib.Path(home)
    with (exclusive(home) if directory_fd is None else contextlib.nullcontext(directory_fd)) as fd:
        durable_replace(home / "controller-standby-prepared", seed_proof(home, binding, digest), fd)


def packet_for(config, digest):
    from .service_daemon import scope_digest, secret
    path = pathlib.Path(config["checkpoint_db"]).resolve()
    with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT packet FROM archive WHERE digest=?", (valid_digest(digest),)).fetchone()
    if not row:
        raise CheckpointError("Requested immutable controller checkpoint is absent")
    packet = json.loads(row[0])
    # Verification needs only these three fields. Opening a writable CheckpointStore
    # would initialize the live replica, including its journal and chunk directories.
    trust = CheckpointStore.__new__(CheckpointStore)
    trust.service_id, trust.scope_digest = config["service_id"], scope_digest(config)
    trust.key = secret(config["checkpoint_key_file"]).encode()
    payload = trust.verify(packet)
    state = payload["state"]
    if (packet["digest"] != digest or state.get("format") != STATE_FORMAT
            or (state.get("authority"), state.get("site")) != (config["authority_id"], config["site"])):
        raise CheckpointError("Controller standby identity differs from the selected checkpoint")
    return packet


def check_free(home, reserve, planned=0):
    if shutil.disk_usage(home).free < reserve + planned:
        raise CheckpointError("Controller standby filesystem reserve would be exceeded")


def save_requested(db, packet):
    db.execute("INSERT OR REPLACE INTO standby_target VALUES(1,?,?)",
               (packet["payload"]["sequence"], packet["digest"]))


def stage_delta(db, packet, read, home, reserve, byte_limit, shard_limit, *, verified_descriptors=None):
    current = db.execute("SELECT sequence,digest FROM standby_target WHERE singleton=1").fetchone()
    target = (packet["payload"]["sequence"], packet["digest"])
    if current and (target[0] < current[0] or target[0] == current[0] and target != current):
        raise CheckpointError("Private standby target would regress or fork")
    previous = {(k, p): (d, n) for k, p, d, n in db.execute("SELECT * FROM standby_shards")}
    desired = {(s["kind"], s["prefix"]): s for s in packet["payload"]["state"]["shards"]}
    if verified_descriptors is None:
        changes = sorted(key for key in previous.keys() | desired.keys()
                         if previous.get(key, (None, 0))[0] != desired.get(key, {}).get("digest"))
    else:
        hashes = {key: hashlib.sha256(canonical(shard)).hexdigest() for key,shard in desired.items()}
        changes = sorted(key for key in verified_descriptors.keys() | hashes.keys()
                         if verified_descriptors.get(key) != hashes.get(key))

    selected = []
    cost = 0
    for key in changes:
        charge = previous.get(key, (None, 0))[1] + desired.get(key, {}).get("bytes", 0)
        if charge > byte_limit and not selected:
            raise CheckpointError("One standby shard exceeds the configured batch byte limit")
        if len(selected) == shard_limit or cost + charge > byte_limit:
            break
        selected.append(key)
        cost += charge
    if verified_descriptors is not None and len(selected) != len(changes):
        raise CheckpointError("Moving witness exceeds the bounded controller handoff batch")
    check_free(home, reserve, 3 * cost)
    if not selected and current == target:
        return dict(applied_shards=0, remaining_shards=0, charged_bytes=0)
    # Compare identities only in touched kinds. Payload bodies are read only
    # for selected signed shards, with deletions covered by their old byte charge.
    db.create_function("standby_bucket", 1, lambda raw: hashlib.sha256(raw).hexdigest()[:2])
    db.execute("CREATE TEMP TABLE touched(kind,prefix,PRIMARY KEY(kind,prefix)) WITHOUT ROWID")
    db.executemany("INSERT INTO touched VALUES(?,?)", selected)
    db.execute("CREATE TEMP TABLE obsolete(row_id INTEGER PRIMARY KEY,kind,id,UNIQUE(kind,id))")
    db.execute("INSERT INTO obsolete SELECT rowid,kind,id FROM records WHERE kind IN "
               "(SELECT DISTINCT kind FROM touched) AND EXISTS(SELECT 1 FROM touched AS t "
               "WHERE t.kind=records.kind AND t.prefix=standby_bucket(CAST(records.id AS BLOB)))")
    for kind, prefix in selected:
        check_free(home, reserve)
        shard = desired.get((kind, prefix))
        if shard:
            raw = verified_shard(shard, read)
            for (_, key, _), encoded in canonical_shard_rows(shard, raw):
                if len(key) > 512:
                    raise CheckpointError("Invalid canonical controller record ID")
                db.execute("DELETE FROM obsolete WHERE kind=? AND id=?", (kind, key))
                value = encoded.decode()
                row = db.execute("SELECT typeof(value)='text' AND value IS ? FROM records WHERE kind=? AND id=?",
                                 (value, kind, key)).fetchone()
                if row is None:
                    db.execute("INSERT INTO records VALUES(?,?,?)", (kind, key, value))
                elif not row[0]:
                    db.execute("UPDATE records SET value=? WHERE kind=? AND id=?", (value, kind, key))
            db.execute("INSERT OR REPLACE INTO standby_shards VALUES(?,?,?,?)",
                       (kind, prefix, shard["digest"], shard["bytes"]))
        else:
            db.execute("DELETE FROM standby_shards WHERE kind=? AND prefix=?", (kind, prefix))
    db.execute("DELETE FROM records WHERE rowid IN (SELECT row_id FROM obsolete)")
    save_requested(db, packet)
    return dict(applied_shards=len(selected), remaining_shards=len(changes)-len(selected), charged_bytes=cost)


def copy_offline_database(source, target, live, reserve, max_bytes):
    source = pathlib.Path(source)
    if source.is_symlink() or not source.is_file() or source.stat().st_nlink != 1:
        raise CheckpointError("A private, regular offline SQLite database is required")
    if (live / "site.sqlite").exists() and source.samefile(live / "site.sqlite"):
        raise CheckpointError("The bootstrap source aliases the configured live database")
    source = source.resolve()
    if target.exists() or source.stat().st_size > max_bytes:
        raise CheckpointError("Offline source exceeds its bootstrap budget or target exists")
    check_free(target.parent, reserve, source.stat().st_size)
    fd, temporary_name = tempfile.mkstemp(prefix=".standby-import-", dir=target.parent)
    os.close(fd)
    temporary = pathlib.Path(temporary_name)
    try:
        with source.open("rb") as original, contextlib.closing(sqlite3.connect(source.as_uri()+"?mode=ro", uri=True)) as src:
            src.execute("PRAGMA query_only=ON")
            src.execute("BEGIN")
            src.execute("SELECT rootpage FROM sqlite_master LIMIT 1").fetchone()
            def stamp():
                info = source.stat()
                return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns
            def tails():
                return any(p.exists() and p.stat().st_size for p in (
                    pathlib.Path(str(source)+"-wal"),pathlib.Path(str(source)+"-journal")))
            before = stamp()
            if not tails():
                # A closed, stable image can be copied sequentially on an SD card.
                # Hold the raw descriptor until the source SQLite transaction closes.
                with temporary.open("wb") as out:
                    for block in iter(lambda: original.read(MIB), b""):
                        check_free(target.parent,reserve)
                        out.write(block)
                    out.flush()
                    os.fsync(out.fileno())
                if stamp()!=before or tails() or temporary.stat().st_size!=before[2]:
                    raise CheckpointError("Offline SQLite source changed during its image copy")
            else:
                # A live WAL needs SQLite's pinned read snapshot. Abort a repeatedly
                # restarted or locked backup instead of spinning on the same pages.
                progress_time, best_remaining = time.monotonic(), None
                def progress(status, remaining, _total):
                    nonlocal progress_time, best_remaining
                    check_free(target.parent,reserve)
                    if status not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and (best_remaining is None or remaining < best_remaining):
                        best_remaining, progress_time = remaining, time.monotonic()
                    if time.monotonic()-progress_time > 15:
                        raise CheckpointError("Offline SQLite backup made no progress")
                with contextlib.closing(sqlite3.connect(temporary)) as dst:
                    src.backup(dst,pages=256,progress=progress)
        os.replace(temporary,target)
    finally:
        temporary.unlink(missing_ok=True)


def stage(config, home, digest, *, initialize=False, source_database=None,
          reserve=256*MIB, byte_limit=8*MIB, shard_limit=128):
    from .service_daemon import restore_state, scope_digest
    if source_database is not None and not initialize:
        raise CheckpointError("An offline SQLite source applies only during explicit bootstrap")
    if config.get("authority_kind") != "controller" or min(reserve, byte_limit, shard_limit) <= 0:
        raise CheckpointError("Invalid controller standby configuration or batch limits")
    home = pathlib.Path(home).resolve()
    live = pathlib.Path(config["authority_home"]).resolve()
    if (home == live or live in home.parents or home in live.parents
            or home.exists() and live.exists() and home.samefile(live)):
        raise CheckpointError("Standby must be separate from the configured live authority home")
    packet = packet_for(config, digest)
    state = packet["payload"]["state"]
    identity = canonical({"format": 1, "scope_digest": scope_digest(config), "service_id": config["service_id"]})
    if not home.exists():
        if not initialize:
            raise CheckpointError("Explicit bootstrap is required for a new private standby")
        home.mkdir(mode=0o700)
        created = True
    else:
        created = False
    if home.stat().st_mode & 0o077:
        raise CheckpointError("Private controller standby directory permissions required")
    with exclusive(home) as fd:
        marker = home / MARKER
        if created or initialize and not marker.exists() and not any(home.iterdir()):
            durable_create(marker, identity, fd)
            parent = os.open(home.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
        if not marker.is_file() or marker.is_symlink() or marker.read_bytes() != identity or (home / CLAIMED).exists():
            raise CheckpointError("Standby is unowned, belongs to another scope, or was claimed for service")
        path = home / "site.sqlite"
        chunks = pathlib.Path(str(pathlib.Path(config["checkpoint_db"]).resolve()) + ".chunks")
        def read(d):
            check_free(home, reserve)
            return (chunks / valid_digest(d)).read_bytes()
        check_database_files(home, live)
        initialized = False
        if path.exists() and (home / BOOTSTRAPPED).is_file():
            with contextlib.closing(sqlite3.connect(path)) as db:
                initialized = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='standby_target'").fetchone() is not None
        if not initialized:
            if not initialize:
                raise CheckpointError("Private standby initialization is incomplete")
            source_bytes = sum(shard["bytes"] for shard in state["shards"])
            if path.is_file() and path.stat().st_size:
                # An existing allocated image needs a rollback/WAL allowance
                # and the disk-backed key index. Every incoming block still
                # checks the actual free-space reserve while reconciling it.
                planned = max(path.stat().st_size, source_bytes) + max(32*MIB, source_bytes//4)
            else:
                planned = 3 * source_bytes
            check_free(home, reserve, planned)
            if source_database is not None and not path.exists():
                copy_offline_database(source_database, path, live, reserve, max(64*MIB, 3*source_bytes))
            # A crash after disabling the offline marker is recovered by the next
            # explicit bootstrap. This private directory is never mounted while built.
            marker = home / "controller-authority.json"
            if marker.exists():
                data = json.loads(marker.read_bytes())
                if data.get("mode") == "offline-standby":
                    durable_replace(marker, canonical(dict(data, mode="managed-authority")), fd)
            restore_state(str(home), config["private_dir"], packet, config, read)
            data = json.loads(marker.read_bytes())
            durable_replace(marker, canonical(dict(data, mode="offline-standby")), fd)
        with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            try:
                if initialized:
                    result = stage_delta(db, packet, read, home, reserve, byte_limit, shard_limit)
                else:
                    db.execute("DROP TABLE IF EXISTS standby_target")
                    db.execute("DROP TABLE IF EXISTS standby_shards")
                    db.execute("CREATE TABLE standby_target(singleton INTEGER PRIMARY KEY,sequence INTEGER,digest TEXT)")
                    db.execute("CREATE TABLE standby_shards(kind TEXT,prefix TEXT,digest TEXT,bytes INTEGER,"
                               "PRIMARY KEY(kind,prefix)) WITHOUT ROWID")
                    db.executemany("INSERT INTO standby_shards VALUES(?,?,?,?)",
                                   ((s["kind"],s["prefix"],s["digest"],s["bytes"]) for s in state["shards"]))
                    save_requested(db, packet)
                    result = dict(applied_shards=len(state["shards"]), remaining_shards=0,
                                  charged_bytes=sum(s["bytes"] for s in state["shards"]))
                db.commit()
            except BaseException:
                db.rollback()
                raise
        if not initialized and not (home / BOOTSTRAPPED).exists():
            durable_create(home / BOOTSTRAPPED, b"materialized private standby database\n", fd)
        return dict(state="private_seed", requested_digest=digest, **result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--standby-home", required=True)
    parser.add_argument("--checkpoint-digest", required=True)
    parser.add_argument("--initialize", action="store_true")
    parser.add_argument("--seal", action="store_true", help="Fully verify and seal this private database for an exact-root handoff")
    parser.add_argument("--source-database", help="Read-only offline SQLite copy to accelerate initial materialization")
    parser.add_argument("--reserve-mib", type=int, default=256)
    parser.add_argument("--batch-mib", type=int, default=8)
    parser.add_argument("--batch-shards", type=int, default=128)
    args = parser.parse_args()
    config = json.loads(pathlib.Path(args.config).read_bytes())
    if "BIOME_SITE_ROLLBACK_JOURNAL" in os.environ:
        config["site_rollback_journal"] = os.environ["BIOME_SITE_ROLLBACK_JOURNAL"] == "1"
    if args.seal:
        from .controller_seed_seal import seal
        print(json.dumps(seal(config, args.standby_home, args.checkpoint_digest), sort_keys=True))
        return
    result = stage(config, args.standby_home, args.checkpoint_digest, initialize=args.initialize,
                   source_database=args.source_database,
                   reserve=args.reserve_mib*MIB, byte_limit=args.batch_mib*MIB, shard_limit=args.batch_shards)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
