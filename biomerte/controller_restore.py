"""Materialize an authenticated controller checkpoint in the caller's SQLite transaction."""
import hashlib
import json
import sqlite3

from .checkpoint_chunks import canonical, canonical_shard_rows, verified_shard
from .service_checkpoint import CheckpointError


def _verified_manifest(db, scope):
    db.execute("CREATE TABLE IF NOT EXISTS controller_restore_base("
               "singleton INTEGER PRIMARY KEY CHECK(singleton=1),scope TEXT,manifest TEXT,manifest_digest TEXT)")
    base = db.execute("SELECT scope,manifest,manifest_digest FROM controller_restore_base WHERE singleton=1").fetchone()
    if not base or base[0] != scope or not isinstance(base[1], str):
        return {}
    if hashlib.sha256(base[1].encode()).hexdigest() != base[2]:
        return {}
    try:
        return {(kind, prefix): digest for kind, prefix, digest in json.loads(base[1])}
    except (TypeError, ValueError):
        return {}


def _index_local_keys(db):
    # Only identities go into SQLite's disk-backed temp index. Canonical payloads
    # are read on demand from their original rows, including large historical values.
    db.execute("CREATE TEMP TABLE controller_restore_local(record_rowid INTEGER PRIMARY KEY,"
               "kind TEXT,prefix TEXT,id TEXT,UNIQUE(kind,prefix,id))")
    db.create_function("controller_restore_bucket", 1, lambda raw: hashlib.sha256(raw).hexdigest()[:2])
    db.execute("INSERT INTO temp.controller_restore_local "
               "SELECT rowid,kind,CASE WHEN typeof(kind)='text' AND typeof(id)='text' "
               "THEN controller_restore_bucket(CAST(id AS BLOB)) END,id FROM records")


def _matches_local(db, shard, raw):
    # Compare actual bytes every time. SQL triggers do not observe incremental
    # blob writes and can miss partial statements using SQLite's FAIL policy.
    rows = db.execute("SELECT CAST(l.id AS BLOB),CAST(r.value AS BLOB),typeof(r.value) FROM "
                      "temp.controller_restore_local l JOIN records r ON r.rowid=l.record_rowid "
                      "WHERE l.kind=? AND l.prefix=? ORDER BY l.id", (shard["kind"], shard["prefix"]))
    offset = 1
    kind = b"[" + json.encoder.encode_basestring(shard["kind"]).encode("utf-8") + b","
    if not raw.startswith(b"[") or not raw.endswith(b"]"):
        return False
    for key, value, storage_type in rows:
        if storage_type != "text":
            return False
        try:
            quoted_key = json.encoder.encode_basestring(key.decode("utf-8")).encode("utf-8")
        except UnicodeError:
            return False
        header = (b"," if offset != 1 else b"") + kind + quoted_key + b","
        for part in (header, value, b"]"):
            if not raw.startswith(part, offset):
                return False
            offset += len(part)
    return offset == len(raw) - 1


def _rows(shard, raw):
    for (_, key, _), value in canonical_shard_rows(shard, raw):
        if len(key) > 512:
            raise CheckpointError("Invalid canonical controller record ID")
        yield key, value



def protect_canonical_writes(db):
    # Imported schemas may have legacy triggers. Restore alone may change
    # canonical records, including while derived projections are refreshed.
    writes = {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE}
    def authorize(action, table, column, database, origin):
        if origin and database == "main" and action in writes and table.lower() == "records":
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    db.set_authorizer(authorize)


def restore_record(db, kind, key, encoded, *, empty=False):
    value = encoded.decode("utf-8")
    check = "SELECT typeof(value)='text' AND CAST(value AS BLOB)=? FROM records WHERE kind=? AND id=?"
    exists = None if empty else db.execute(check, (encoded, kind, key)).fetchone()
    if exists == (1,):
        return
    if exists is None:
        db.execute("INSERT INTO records VALUES(?,?,?)", (kind, key, value))
    else:
        db.execute("UPDATE records SET value=? WHERE kind=? AND id=?", (value, kind, key))
    if db.execute(check, (encoded, kind, key)).fetchone() != (1,):
        raise CheckpointError("Controller database did not materialize its signed row")


def delete_obsolete(db, count_sql, delete_sql):
    expected = db.execute(count_sql).fetchone()[0]
    if db.execute(delete_sql).rowcount != expected:
        raise CheckpointError("Controller database retained an obsolete canonical row")


def reset_restore_projections(db, populated):
    if populated:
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


def materialize(db, state, read_chunk, scope, empty):
    """Only skip row reconstruction if both the verified shard and SQL bytes match."""
    protect_canonical_writes(db)
    verified = _verified_manifest(db, scope)
    if not empty:
        _index_local_keys(db)
    manifest = []
    for shard in state["shards"]:
        kind, prefix, digest = shard["kind"], shard["prefix"], shard["digest"]
        manifest.append([kind, prefix, digest])
        raw = verified_shard(shard, read_chunk)
        if not empty and _matches_local(db, shard, raw):
            if verified.get((kind, prefix)) != digest:
                # Legacy databases have no proof that these signed bytes passed
                # JSON canonicality, key length, ordering and hash-bucket checks.
                for _ in _rows(shard, raw):
                    pass
            db.execute("DELETE FROM temp.controller_restore_local WHERE kind=? AND prefix=?", (kind, prefix))
            continue
        for key, value in _rows(shard, raw):
            if not empty:
                db.execute("DELETE FROM temp.controller_restore_local WHERE kind=? AND prefix=? AND id=?", (kind, prefix, key))
            restore_record(db, kind, key, value, empty=empty)
    if not empty:
        # Remaining identities include absent kinds, removed keys, and invalid legacy NULL keys.
        delete_obsolete(db, "SELECT COUNT(*) FROM temp.controller_restore_local",
                        "DELETE FROM records WHERE rowid IN (SELECT record_rowid FROM temp.controller_restore_local)")
    encoded = canonical(sorted(manifest)).decode()
    db.execute("INSERT OR REPLACE INTO controller_restore_base VALUES(1,?,?,?)",
               (scope, encoded, hashlib.sha256(encoded.encode()).hexdigest()))
