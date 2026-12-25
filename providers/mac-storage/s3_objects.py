"""The S3 object view over Biome's existing namespace nodes and 64 KiB blocks."""

import hashlib
import json
import os
import volumes
import re
import time
import uuid

from s3_signature import S3Error
from workspace_db import storage

SCHEMA = """
CREATE TABLE IF NOT EXISTS s3_info(node INTEGER PRIMARY KEY REFERENCES nodes ON DELETE CASCADE,
    etag TEXT, modified INTEGER NOT NULL, headers TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS s3_flat(key TEXT PRIMARY KEY, node INTEGER UNIQUE NOT NULL REFERENCES nodes ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS s3_uploads(id TEXT PRIMARY KEY, key TEXT NOT NULL, headers TEXT NOT NULL, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS s3_parts(upload TEXT REFERENCES s3_uploads ON DELETE CASCADE, number INTEGER,
    node INTEGER UNIQUE REFERENCES nodes ON DELETE CASCADE, etag TEXT NOT NULL, size INTEGER NOT NULL,
    PRIMARY KEY(upload,number));
CREATE TRIGGER IF NOT EXISTS s3_file_changed AFTER UPDATE OF size,gen ON nodes WHEN NEW.kind='file'
BEGIN INSERT INTO s3_info(node,modified) VALUES(NEW.id,strftime('%s','now'))
ON CONFLICT(node) DO UPDATE SET etag=NULL,modified=excluded.modified; END;
CREATE TABLE IF NOT EXISTS s3_dirs(node INTEGER PRIMARY KEY REFERENCES nodes ON DELETE CASCADE);
"""
KEYS = """
WITH RECURSIVE paths(id,path,kind) AS (
 SELECT id,name,kind FROM nodes WHERE parent=1
 UNION ALL SELECT n.id,p.path||'/'||n.name,n.kind FROM paths p JOIN nodes n ON n.parent=p.id
) SELECT path,id FROM paths WHERE kind='file' UNION ALL SELECT key,node FROM s3_flat
"""


def initialize(db):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='s3_dirs'"
    ).fetchone():
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)


def bucket_name(name):
    if (
        not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", name)
        or ".." in name
        or re.fullmatch(r"\d+\.\d+\.\d+\.\d+", name)
    ):
        raise S3Error("InvalidBucketName")
    return name


def key_parts(key):
    if not key or len(key.encode()) > 1024 or "\0" in key:
        raise S3Error("InvalidObjectName")
    parts = key.split("/")
    return (
        parts if all(p and p not in (".", "..") and len(p.encode()) <= 255 for p in parts) else None
    )


def locate(db, key):
    parts = key_parts(key)
    row = db.execute("SELECT node FROM s3_flat WHERE key=?", (key,)).fetchone()
    if row:
        return row[0]
    if parts:
        try:
            node, kind, _ = storage.lookup(db, parts)
            if kind == "file":
                return node
        except storage.FileError:
            pass
    raise S3Error("NoSuchKey", 404)


def hide(db):
    return db.execute(
        "INSERT INTO nodes(parent,name,kind) VALUES(NULL,?,'file')", (uuid.uuid4().hex,)
    ).lastrowid


def put_blocks(db, node, chunks):
    digest = hashlib.md5()
    tail = bytearray()
    size = index = 0
    check_at = 0
    for piece in chunks:
        if size >= check_at:
            fs = os.statvfs(volumes.MOUNT)
            if fs.f_bavail * fs.f_frsize < 16 * 1024**2:
                raise S3Error("InsufficientStorage", 507)
            check_at = size + 4 * 1024**2
        digest.update(piece)
        size += len(piece)
        tail.extend(piece)
        while len(tail) >= storage.BLOCK:
            db.execute(
                "INSERT INTO blocks VALUES(?,0,?,?)", (node, index, bytes(tail[: storage.BLOCK]))
            )
            del tail[: storage.BLOCK]
            index += 1
    if tail:
        db.execute("INSERT INTO blocks VALUES(?,0,?,?)", (node, index, bytes(tail)))
    db.execute("UPDATE nodes SET size=? WHERE id=?", (size, node))
    return digest.hexdigest(), size


def read_blocks(db, node, start=0, stop=None):
    gen, size = db.execute("SELECT gen,size FROM nodes WHERE id=?", (node,)).fetchone()
    end = size if stop is None else min(stop, size)
    if end <= start:
        return
    rows = db.execute(
        "SELECT idx,data FROM blocks WHERE node=? AND gen=? AND idx BETWEEN ? AND ? ORDER BY idx",
        (node, gen, start // storage.BLOCK, (end - 1) // storage.BLOCK),
    )
    for index, data in rows:
        offset = index * storage.BLOCK
        yield data[max(0, start - offset) : end - offset]


def info(db, node, fallback):
    size = db.execute("SELECT size FROM nodes WHERE id=?", (node,)).fetchone()[0]
    meta = db.execute("SELECT etag,modified,headers FROM s3_info WHERE node=?", (node,)).fetchone()
    etag, changed, headers = meta or (None, fallback, "{}")
    if etag is None:
        digest = hashlib.md5()
        for block in read_blocks(db, node):
            digest.update(block)
        etag = digest.hexdigest()
    return etag, int(changed), size, json.loads(headers)


def discard(db, node):
    if db.execute("SELECT 1 FROM handles WHERE node=?", (node,)).fetchone():
        raise S3Error("OperationAborted", 409, "File has an open native handle")
    db.execute("DELETE FROM blocks WHERE node=?", (node,))
    db.execute("DELETE FROM garbage WHERE node=?", (node,))
    db.execute("DELETE FROM nodes WHERE id=?", (node,))


def delete(db, key):
    try:
        node = locate(db, key)
    except S3Error as e:
        if e.code == "NoSuchKey":
            return
        raise
    parent = db.execute("SELECT parent FROM nodes WHERE id=?", (node,)).fetchone()[0]
    discard(db, node)
    # Only folders made implicitly by S3 may disappear with their last object.
    while parent and db.execute("SELECT 1 FROM s3_dirs WHERE node=?", (parent,)).fetchone():
        if db.execute("SELECT 1 FROM nodes WHERE parent=?", (parent,)).fetchone():
            break
        above = db.execute("SELECT parent FROM nodes WHERE id=?", (parent,)).fetchone()[0]
        db.execute("DELETE FROM nodes WHERE id=?", (parent,))
        parent = above


def publish(db, key, node, etag, headers):
    delete(db, key)
    parts = key_parts(key)
    parent = 1
    if parts:
        for part in parts[:-1]:
            child = db.execute(
                "SELECT id,kind FROM nodes WHERE parent=? AND name=?", (parent, part)
            ).fetchone()
            if child and child[1] != "directory":
                parent = None
                break
            if child:
                parent = child[0]
            else:
                parent = db.execute(
                    "INSERT INTO nodes(parent,name,kind) VALUES(?,?,'directory')", (parent, part)
                ).lastrowid
                db.execute("INSERT INTO s3_dirs VALUES(?)", (parent,))
    if (
        parts
        and parent
        and not db.execute(
            "SELECT 1 FROM nodes WHERE parent=? AND name=?", (parent, parts[-1])
        ).fetchone()
    ):
        db.execute("UPDATE nodes SET parent=?,name=? WHERE id=?", (parent, parts[-1], node))
    else:
        db.execute("INSERT INTO s3_flat VALUES(?,?)", (key, node))
    db.execute(
        "INSERT OR REPLACE INTO s3_info VALUES(?,?,?,?)",
        (node, etag, int(time.time()), json.dumps(headers)),
    )


def upload(db, key, upload_id):
    row = db.execute(
        "SELECT headers FROM s3_uploads WHERE id=? AND key=?", (upload_id, key)
    ).fetchone()
    if not row:
        raise S3Error("NoSuchUpload", 404)
    return json.loads(row[0])


def abort(db, upload_id):
    nodes = db.execute("SELECT node FROM s3_parts WHERE upload=?", (upload_id,)).fetchall()
    for (node,) in nodes:
        discard(db, node)
    db.execute("DELETE FROM s3_uploads WHERE id=?", (upload_id,))


def complete(db, key, upload_id, requested):
    headers = upload(db, key, upload_id)
    if not 1 <= len(requested) <= 10000:
        raise S3Error("InvalidPart")
    result = hide(db)
    digest = hashlib.md5()
    last = 0

    def content():
        nonlocal last
        for i, (number, etag) in enumerate(requested):
            if number <= last:
                raise S3Error("InvalidPartOrder")
            row = db.execute(
                "SELECT node,etag,size FROM s3_parts WHERE upload=? AND number=?",
                (upload_id, number),
            ).fetchone()
            if not row or row[1] != etag:
                raise S3Error("InvalidPart")
            if i < len(requested) - 1 and row[2] < 5 * 1024**2:
                raise S3Error("EntityTooSmall")
            last = number
            digest.update(bytes.fromhex(etag))
            yield from read_blocks(db, row[0])
            discard(db, row[0])

    put_blocks(db, result, content())
    etag = f"{digest.hexdigest()}-{len(requested)}"
    publish(db, key, result, etag, headers)
    abort(db, upload_id)
    return etag
