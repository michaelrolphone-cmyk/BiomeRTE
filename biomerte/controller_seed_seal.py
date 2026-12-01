"""Authenticate closed SQLite bytes after independent, complete offline verification."""
import collections
import concurrent.futures
import contextlib
import hashlib
import hmac
import json
import os
import pathlib
import sqlite3

from .checkpoint_chunks import canonical, canonical_shard_rows, valid_digest, verified_shard
from .controller_prestage import BOOTSTRAPPED, CLAIMED, MARKER, authority_files, check_database_files, durable_replace, exclusive, packet_for
from .controller_restore import _index_local_keys, _matches_local, reset_restore_projections
from .service_checkpoint import CheckpointError


def seal_directory(config, home):
    configured = config.get("controller_seed_seal_dir")
    if not configured:
        raise CheckpointError("Configure a private independent controller seed seal directory")
    folder = pathlib.Path(configured).resolve()
    if folder == home or folder in home.parents or home in folder.parents:
        raise CheckpointError("Seal storage must be separate from the private controller seed")
    if not folder.is_dir() or folder.stat().st_mode & 0o077 or home.exists() and folder.samefile(home):
        raise CheckpointError("Separate private controller seed seal directory required")
    return folder


def signature(config, record):
    from .service_daemon import secret
    return hmac.new(secret(config["checkpoint_key_file"]).encode(),
                    b"biomerte/controller-offline-sqlite/1\0" + canonical(record), hashlib.sha256).hexdigest()


def identity(path):
    stat = path.stat()
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def clean_sidecars(path):
    return all(not os.path.lexists(str(path) + suffix) for suffix in ("-journal", "-wal", "-shm"))


class SealedDatabase:
    """Hold the SQLite exclusive writer lock through the witness acknowledgment and receipt."""
    def __init__(self, home, config=None):
        self.config = config
        check_database_files(home)
        self.path = home / "site.sqlite"
        if not clean_sidecars(self.path):
            raise CheckpointError("Controller seed has a journal or WAL")
        self.source = None
        self.db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True,
                                  timeout=0, isolation_level=None, check_same_thread=False)
        try:
            if self.db.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
                raise CheckpointError("Controller seed is not in closed rollback-journal mode")
            self.db.execute("BEGIN EXCLUSIVE")
            self.stamp = identity(self.path)
            self.check()
        except BaseException:
            self.close()
            raise

    def check(self):
        if self.config is not None:
            authority_files(self.path.parent, self.config["private_dir"], self.config)
        if self.stamp != identity(self.path) or not clean_sidecars(self.path) or self.path.stat().st_nlink != 1:
            raise CheckpointError("Controller seed changed during its verified handoff")

    def hash(self):
        digest = hashlib.sha256(b"biomerte-sqlite-1MiB-tree/1")
        pending = collections.deque()
        def part(data):
            return hashlib.sha256(data).digest()
        # POSIX process locks on this inode would all drop if any independent
        # descriptor closed before SQLite released its lock.
        if self.source is None:
            self.source = self.path.open("rb")
        self.source.seek(0)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as workers:
            if (os.fstat(self.source.fileno()).st_dev, os.fstat(self.source.fileno()).st_ino) != self.stamp[:2]:
                raise CheckpointError("Controller standby database path changed")
            for block in iter(lambda: self.source.read(1024*1024), b""):
                pending.append(workers.submit(part, block))
                if len(pending) >= 6:
                    digest.update(pending.popleft().result())
            while pending:
                digest.update(pending.popleft().result())
        self.check()
        return digest.hexdigest()

    def close(self):
        self.db.close()
        if self.source is not None:
            self.source.close()


def seal(config, home, digest):
    from .service_daemon import scope_digest
    home = pathlib.Path(home).resolve()
    if (not (home / MARKER).is_file() or not (home / BOOTSTRAPPED).is_file()
            or (home / CLAIMED).exists()):
        raise CheckpointError("Only a completed, unclaimed private standby can be sealed")
    folder = seal_directory(config, home)
    packet = packet_for(config, digest)
    shards = packet["payload"]["state"]["shards"]
    chunks = pathlib.Path(str(pathlib.Path(config["checkpoint_db"]).resolve()) + ".chunks")
    with exclusive(home):
        if (home / CLAIMED).exists():
            raise CheckpointError("Controller standby was already claimed")
        check_database_files(home, pathlib.Path(config["authority_home"]).resolve())
        path = home / "site.sqlite"
        with contextlib.closing(sqlite3.connect(path, isolation_level=None, timeout=0)) as db:
            if db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
                raise CheckpointError("Standby WAL is busy")
            if db.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                raise CheckpointError("Cannot close private controller standby WAL")
            db.execute("BEGIN IMMEDIATE")
            reset_restore_projections(db, True)
            db.commit()
        with contextlib.closing(SealedDatabase(home)) as locked:
            db = locked.db
            if db.execute("SELECT digest FROM standby_target WHERE singleton=1").fetchone() != (digest,):
                raise CheckpointError("Private standby has a different requested target")
            if db.execute("SELECT seq,hash FROM position WHERE id=1").fetchone() != (0, ""):
                raise CheckpointError("Private standby has an unreconciled controller position")
            db.execute("PRAGMA temp.cache_size=-2048")
            if db.execute("SELECT 1 FROM records r LEFT JOIN record_lifecycle m ON "
                          "r.kind=m.kind AND r.id=m.id WHERE m.kind IS NULL OR m.state IS NOT '@dirty' "
                          "OR m.lease IS NOT '' OR m.expires_at IS NOT NULL OR m.delivery IS NOT 0 LIMIT 1").fetchone():
                raise CheckpointError("Controller standby lifecycle projection is not reconciled")
            _index_local_keys(db)
            for shard in shards:
                raw = verified_shard(shard, lambda k: (chunks/valid_digest(k)).read_bytes())
                for (_, key, _), _ in canonical_shard_rows(shard, raw):
                    if len(key) > 512:
                        raise CheckpointError("Invalid canonical controller record ID")
                if not _matches_local(db, shard, raw):
                    raise CheckpointError("Private SQL rows differ from the signed checkpoint")
                db.execute("DELETE FROM temp.controller_restore_local WHERE kind=? AND prefix=?",
                           (shard["kind"],shard["prefix"]))
            if db.execute("SELECT 1 FROM temp.controller_restore_local LIMIT 1").fetchone():
                raise CheckpointError("Private standby contains unselected controller records")
            record = dict(format=1, algorithm="sha256-1MiB-tree/1", scope=scope_digest(config), checkpoint=digest,
                          bytes=locked.stamp[2], sha256=locked.hash())
            with exclusive(folder) as fd:
                durable_replace(folder/(digest+".json"), canonical({"record":record,"hmac":signature(config, record)}), fd)
            locked.check()
    return dict(state="sealed_private_seed", checkpoint=digest, sqlite_bytes=record["bytes"])


def open_verified(config, digest):
    """A missing seal, changed byte, busy database or fresh journal uses normal restore."""
    from .service_daemon import scope_digest
    if not config.get("controller_seed_seal_dir"):
        return None
    home = pathlib.Path(config["authority_home"]).resolve()
    locked = None
    try:
        folder = seal_directory(config, home)
        envelope = json.loads((folder/(valid_digest(digest)+".json")).read_bytes())
        record = envelope["record"]
        if (record.get("format") != 1 or record.get("algorithm") != "sha256-1MiB-tree/1"
                or record.get("scope") != scope_digest(config)
                or record.get("checkpoint") != digest
                or not hmac.compare_digest(signature(config, record), envelope["hmac"])):
            return None
        locked = SealedDatabase(home, config)
        if locked.stamp[2] == record["bytes"] and hmac.compare_digest(locked.hash(), record["sha256"]):
            return locked
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        pass
    if locked:
        locked.close()
    return None
