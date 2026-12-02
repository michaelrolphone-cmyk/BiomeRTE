"""Bounded immutable blocks for controller checkpoints.

Only the host helpers retain block bytes. A signed root names every shard and
block; an upload receipt alone never makes a root current or grants authority.
"""
import hashlib
import json
import os
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

BLOCK_BYTES = 256 * 1024
UPLOAD_BATCH_BYTES = 4 * BLOCK_BYTES
UPLOAD_BATCH_BLOCKS = 256
STATE_FORMAT = "biomerte-controller-state/1"
DIGEST = re.compile(r"[0-9a-f]{64}")
PREFIX = re.compile(r"[0-9a-f]{2}")


class ChunkError(ValueError):
    pass


def valid_digest(value):
    if not isinstance(value, str) or DIGEST.fullmatch(value) is None:
        raise ChunkError("Exact SHA256 block digest required")
    return value


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def describe_shard(kind, prefix, raw):
    if not isinstance(raw, bytes) or not raw:
        raise ChunkError("Nonempty canonical shard bytes required")
    return {"kind": kind, "prefix": prefix,
            "digest": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
            "blocks": [{"digest": hashlib.sha256(raw[pos:pos + BLOCK_BYTES]).hexdigest(),
                        "bytes": min(BLOCK_BYTES, len(raw) - pos)}
                       for pos in range(0, len(raw), BLOCK_BYTES)]}


def state_blocks(state):
    """Validate the complete signed descriptor, returning digest -> exact size."""
    if not isinstance(state, dict) or state.get("format") != STATE_FORMAT:
        return None
    if (not isinstance(state.get("authority"), str) or not state["authority"] or
            not isinstance(state.get("site"), str) or not state["site"] or
            not isinstance(state.get("shards"), list)):
        raise ChunkError("Complete controller state identity and shards required")
    refs, seen = {}, set()
    for shard in state["shards"]:
        if not isinstance(shard, dict):
            raise ChunkError("Controller shard descriptor required")
        kind, prefix = shard.get("kind"), shard.get("prefix")
        if (not isinstance(kind, str) or not kind or
                not isinstance(prefix, str) or PREFIX.fullmatch(prefix) is None or
                (kind, prefix) in seen):
            raise ChunkError("Distinct kind and hashed ID prefix required")
        seen.add((kind, prefix))
        valid_digest(shard.get("digest"))
        if (type(shard.get("bytes")) is not int or shard["bytes"] < 2 or
                not isinstance(shard.get("blocks"), list) or not shard["blocks"]):
            raise ChunkError("Exact shard byte count and block list required")
        total = 0
        for index, block in enumerate(shard["blocks"]):
            if not isinstance(block, dict):
                raise ChunkError("Block descriptor required")
            key = valid_digest(block.get("digest"))
            size = block.get("bytes")
            if (type(size) is not int or not 0 < size <= BLOCK_BYTES or
                    (index < len(shard["blocks"]) - 1 and size != BLOCK_BYTES)):
                raise ChunkError("Bounded canonical block sizes required")
            if key in refs and refs[key] != size:
                raise ChunkError("Conflicting block sizes")
            refs[key] = size
            total += size
        if total != shard["bytes"]:
            raise ChunkError("Shard block lengths do not match root")
    return refs


class ChunkStore:
    """Immutable content-addressed files, fsynced before acknowledgement.

    Cache only verified file identities, never payload bodies. A modified file
    is rehashed; after a restart each referenced file is verified once.
    """
    def __init__(self, directory):
        self.directory = os.path.abspath(directory)
        os.makedirs(self.directory, mode=0o700, exist_ok=True)
        os.chmod(self.directory, 0o700)
        self.lock = threading.RLock()
        self.verified = {}
        self.durable_names = {}
        self.durable_directory = None
        self.latest_ctime_ns = {}
        self.inventories = {}

    def _path(self, key):
        return os.path.join(self.directory, valid_digest(key))

    def _sync_directory(self):
        fd = os.open(self.directory, os.O_RDONLY)
        try:
            os.fsync(fd)
            return self._identity(os.fstat(fd))
        finally:
            os.close(fd)

    @staticmethod
    def _identity(st):
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)

    def _forget(self, key):
        self.verified.pop(key, None)
        self.durable_names.pop(key, None)

    def _confirm_names(self, keys):
        """Under the chunk lock, prove these exact verified names survived a directory barrier."""
        before = self._identity(os.stat(self.directory))
        if before == self.durable_directory and all(
                key in self.verified and self.durable_names.get(key) == self.verified[key] for key in keys):
            return
        self.durable_directory = None  # A failed barrier cannot enable a retry to skip it.
        synced = self._sync_directory()
        if synced != before or self._identity(os.stat(self.directory)) != before:
            raise ChunkError("Chunk directory changed during durability barrier")
        for key in keys:
            identity = self.verified.get(key)
            if identity is not None and self.durable_names.get(key) != identity:
                if self._identity(os.stat(self._path(key), follow_symlinks=False)) != identity:
                    raise ChunkError("Verified block changed during durability barrier")
                self.durable_names[key] = identity
        self.durable_directory = before

    def has(self, key, size=None):
        with self.lock:
            path = self._path(key)
            try:
                st = os.stat(path, follow_symlinks=False)
                if not __import__("stat").S_ISREG(st.st_mode):
                    self._forget(key)
                    return False
                if not 0 < st.st_size <= BLOCK_BYTES or (size is not None and st.st_size != size):
                    self._forget(key)
                    return False
                identity = self._identity(st)
                latest = max(st.st_ctime_ns, self.latest_ctime_ns.get(st.st_dev, st.st_ctime_ns))
                self.latest_ctime_ns[st.st_dev] = latest
                if self.verified.get(key) == identity:
                    return True
                self._forget(key)
                with open(path, "rb") as source:
                    raw = source.read(BLOCK_BYTES + 1)
                if len(raw) != st.st_size or hashlib.sha256(raw).hexdigest() != key:
                    return False
                # A concurrent external rewrite is not a verification receipt.
                if self._identity(os.stat(path, follow_symlinks=False)) != identity:
                    return False
                # Within a filesystem clock tick a same-size in-place write
                # can have identical metadata. Cache only after observing a
                # later ctime on this device and verifying the bytes again.
                if st.st_ctime_ns < latest:
                    self.verified[key] = identity
                return True
            except FileNotFoundError:
                self._forget(key)
                return False

    def put(self, raw, expected_digest=None):
        if not isinstance(raw, bytes) or not 0 < len(raw) <= BLOCK_BYTES:
            raise ChunkError("Block must contain 1..262144 bytes")
        key = expected_digest if expected_digest is not None else hashlib.sha256(raw).hexdigest()
        return self.put_many({key: raw})[0]

    def put_many(self, blocks, *, reserve=None):
        """Flush all new file contents before publishing any name in this bounded batch."""
        if not 0 < len(blocks) <= UPLOAD_BATCH_BLOCKS:
            raise ChunkError("Bounded nonempty checkpoint block batch required")
        size = 0
        for key, raw in blocks.items():
            if not isinstance(raw, bytes) or not 0 < len(raw) <= BLOCK_BYTES:
                raise ChunkError("Block must contain 1..262144 bytes")
            if hashlib.sha256(raw).hexdigest() != valid_digest(key):
                raise ChunkError("Block digest mismatch")
            size += len(raw)
        if size > UPLOAD_BATCH_BYTES:
            raise ChunkError("Oversized checkpoint block batch")

        with self.lock, ExitStack() as cleanup:
            if reserve is not None:
                reserve(blocks)
            staged = {}
            with ExitStack() as files:
                descriptors = []
                for key, raw in blocks.items():
                    if self.has(key, len(raw)):
                        continue
                    fd, name = tempfile.mkstemp(prefix=".upload-", dir=self.directory)
                    staged[key] = name
                    cleanup.callback(Path(name).unlink, missing_ok=True)
                    output = files.enter_context(os.fdopen(fd, "wb"))
                    output.write(raw)
                    output.flush()
                    descriptors.append(output.fileno())
                if len(descriptors) == 1:
                    os.fsync(descriptors[0])
                elif descriptors:
                    # Keep the original writing descriptors open until every
                    # fsync finishes, including on the first writeback error.
                    with ThreadPoolExecutor(max_workers=4) as pool:
                        list(pool.map(os.fsync, descriptors))
            if staged:
                self.durable_directory = None
            for key, name in staged.items():
                self._forget(key)
                os.replace(name, self._path(key))
            for key, raw in blocks.items():
                if not self.has(key, len(raw)):
                    raise ChunkError("Stored block did not verify")
            self._confirm_names(blocks)
        return [{"digest": key, "bytes": len(raw), "durable": True} for key, raw in blocks.items()]

    def get(self, key):
        with self.lock:
            if not self.has(key):
                raise ChunkError("Referenced controller block unavailable")
            with open(self._path(key), "rb") as source:
                raw = source.read(BLOCK_BYTES + 1)
            if len(raw) > BLOCK_BYTES or hashlib.sha256(raw).hexdigest() != key:
                self._forget(key)
                raise ChunkError("Controller block corruption")
            return raw

    def missing(self, digests):
        if not isinstance(digests, (list, tuple, dict)):
            raise ChunkError("Explicit block digest list required")
        sizes = digests if isinstance(digests, dict) else dict.fromkeys(digests)
        removed = set()
        scan = object()
        with self.lock:
            self.inventories[scan] = sizes, removed
        try:
            # Each verified file holds the lock separately so an unrelated
            # peer read can finish during a full historical inventory.
            absent = {key for key, size in sizes.items() if not self.has(key, size)}
            with self.lock:
                for key in removed:
                    if self.has(key, sizes[key]):
                        absent.discard(key)
                    else:
                        absent.add(key)
                if len(absent) < len(sizes):
                    self._confirm_names(sizes.keys() - absent)
                return [key for key in sizes if key in absent]
        finally:
            with self.lock:
                del self.inventories[scan]

    def require(self, state):
        refs = state_blocks(state)
        if refs is not None and self.missing(refs):
            raise ChunkError("Controller root has missing or corrupt blocks")
        return refs

    def write_shard(self, kind, prefix, raw):
        descriptor = describe_shard(kind, prefix, raw)
        for index, block in enumerate(descriptor["blocks"]):
            self.put(raw[index * BLOCK_BYTES:(index + 1) * BLOCK_BYTES], block["digest"])
        return descriptor

    def prune(self, keep, grace_s=600, *, staging_budget=None):
        """Published roots protect their blocks; recent partial uploads get grace."""
        keep = set(keep)
        def unlink(path, name):
            os.unlink(path)
            self._forget(name)
            for wanted, removed in self.inventories.values():
                if name in wanted:
                    removed.add(name)
        with self.lock:
            removed, cutoff, recent = 0, time.time() - grace_s, []
            for name in os.listdir(self.directory):
                partial = name.startswith(".upload-")
                if name in keep or (not partial and DIGEST.fullmatch(name) is None):
                    continue
                path = os.path.join(self.directory, name)
                try:
                    status = os.stat(path, follow_symlinks=False)
                    if status.st_mtime >= cutoff:
                        recent.append((status.st_mtime, name, status.st_blocks * 512, partial))
                        continue
                    unlink(path, name)
                    removed += 1
                except FileNotFoundError:
                    pass
            self.staged_bytes = sum(row[2] for row in recent)
            self.staged_temporary_bytes = sum(row[2] for row in recent if row[3])
            if staging_budget is not None:
                for _, name, size, partial in sorted(recent):
                    if self.staged_bytes <= staging_budget:
                        break
                    if partial:
                        continue  # A live writer may have this temporary file open.
                    try:
                        unlink(self._path(name), name)
                        removed += 1
                    except FileNotFoundError:
                        pass
                    self.staged_bytes -= size
            if removed:
                self._sync_directory()
            return removed


def verified_shard(shard, read_chunk):
    """Verify every signed block and the complete shard, even for a warm restore."""
    raw = bytearray()
    digest = hashlib.sha256()
    total = 0
    for block in shard["blocks"]:
        value = read_chunk(block["digest"])
        if (not isinstance(value, bytes) or len(value) != block["bytes"] or
                hashlib.sha256(value).hexdigest() != block["digest"]):
            raise ChunkError("Checkpoint block does not match signed root")
        total += len(value)
        digest.update(value)
        raw.extend(value)
    if total != shard["bytes"] or digest.hexdigest() != shard["digest"]:
        raise ChunkError("Checkpoint shard digest mismatch")
    return raw


def canonical_shard_rows(shard, raw):
    """Yield parsed rows and exact canonical SQL values without encoding the body twice."""
    try:
        rows = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise ChunkError("Malformed canonical controller shard") from exc
    if not isinstance(rows, list) or not raw.startswith(b"[") or not raw.endswith(b"]"):
        raise ChunkError("Canonical controller record list required")
    offset = 1
    previous = None
    kind_header = b"[" + json.encoder.encode_basestring(shard["kind"]).encode("utf-8") + b","
    for row in rows:
        if (not isinstance(row, list) or len(row) != 3 or row[0] != shard["kind"] or
                not isinstance(row[1], str) or not row[1] or
                hashlib.sha256(row[1].encode("utf-8")).hexdigest()[:2] != shard["prefix"] or
                (previous is not None and row[1] <= previous)):
            raise ChunkError("Record identity, shard custody or ordering mismatch")
        key = json.encoder.encode_basestring(row[1]).encode("utf-8")
        header = (b"," if previous is not None else b"") + kind_header + key + b","
        try:
            value = canonical(row[2])
        except (ValueError, UnicodeError) as exc:
            raise ChunkError("Canonical controller record value required") from exc
        for part in (header, value, b"]"):
            if not raw.startswith(part, offset):
                raise ChunkError("Canonical controller record list required")
            offset += len(part)
        previous = row[1]
        yield row, value
    if offset != len(raw) - 1:
        raise ChunkError("Canonical controller record list required")


def iter_records(state, read_chunk):
    """Verify one shard at a time; never materialize a complete controller state."""
    if state_blocks(state) is None:
        raise ChunkError("Controller shard root required")
    for shard in state["shards"]:
        rows = [row for row, _ in canonical_shard_rows(shard, verified_shard(shard, read_chunk))]
        yield from rows
