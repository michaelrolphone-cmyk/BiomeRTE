"""Measure native standby disk growth with an advancing witness, failed pulls and restarts."""
import argparse
import hashlib
import json
import pathlib
import tempfile
import time
from unittest.mock import patch

from biomerte.checkpoint_chunks import canonical, describe_shard, state_blocks, STATE_FORMAT
from biomerte.service_checkpoint import (CheckpointStore, ReplicaStorageFull, REPLICA_FREE_BYTES,
    REPLICA_STAGING_BYTES, checkpoint_ref)

BINDING = dict(service_id="controller", manifest_revision="d" * 64, worker_id="mac",
               worker_incarnation="isolated", boot_epoch="test", grant_token="test-grant")


def measure(directory, blocks, heads, changed, row_bytes):
    if min(blocks, heads, changed, row_bytes) < 1 or changed > blocks or row_bytes > 256000:
        raise ValueError("Positive counts, at most one block per row, and changes within the root required")
    db = directory / "replica.db"
    def connect():
        return CheckpointStore(str(db), "controller", "e" * 64, b"benchmark" * 8)
    store = connect()
    started = time.monotonic()
    keys = {}
    i = 0
    while len(keys) < min(256, blocks):
        key = str(i)
        keys.setdefault(hashlib.sha256(key.encode()).hexdigest()[:2], key)
        i += 1
    buckets = sorted(keys)
    versions, descriptions = [0] * blocks, []
    def record(index):
        prefix = buckets[index % len(buckets)]
        kind = "sensor-cache-" + str(index // len(buckets))
        data = canonical([[kind, keys[prefix], {"version": versions[index], "body": "x" * row_bytes}]])
        return data, describe_shard(kind, prefix, data)
    def state():
        return dict(format=STATE_FORMAT, authority="isolated-owner", site="isolated-house", shards=descriptions)
    def usage(step):
        packet = store.packet()
        durable = state_blocks(packet["payload"]["state"])
        store.require_chunks(packet["payload"]["state"])
        extra = total = files = 0
        for path in pathlib.Path(store.chunks.directory).iterdir():
            size = path.stat().st_blocks * 512
            files += 1
            total += size
            if path.name not in durable:
                extra += size
        return dict(step=step, retained_roots=len(store.retained()), head_sequence=packet["payload"]["sequence"],
                    files=files, allocated_bytes=total, extra_allocated_bytes=extra,
                    db_bytes=db.stat().st_size, elapsed_s=round(time.monotonic() - started, 3))
    samples = []
    try:
        for i in range(blocks):
            raw, shard = record(i)
            store.chunks.put(raw, shard["blocks"][0]["digest"])
            descriptions.append(shard)
        initial = store.bootstrap(state(), {"source_receipt": "disposable native store"})
        previous = initial["digest"]
        samples.append(usage("baseline"))
        restarts = 0
        failures = {n for n in (3, 4, 5, 10, 11) if n < heads}
        for n in range(1, heads + 1):
            for j in range(changed):
                index = ((n-1)*changed+j) % blocks
                versions[index] = n
                _, descriptions[index] = record(index)
            packet = store._sign(dict(initial["payload"], sequence=n, binding=BINDING,
                                      previous_digest=previous, state=state()))
            previous = packet["digest"]
            refs = store.begin_witnessed_pull(packet, checkpoint_ref(packet))
            missing = set(store.chunks.missing(refs))
            if n in failures:
                missing = set(sorted(missing)[::2])
            for i in range(blocks):
                digest = descriptions[i]["blocks"][0]["digest"]
                if digest in missing:
                    store.stage_peer_block(record(i)[0], digest)
            if n in failures:
                if n % 2 == 0:
                    # Stop without a failure callback, then enforce the budget
                    # again from durable files in a new helper process/store.
                    store.close()
                    store = connect()
                    restarts += 1
                store.prune_failed_pull()
                samples.append(usage("interrupted"))
            else:
                store.retain_witnessed_offer(packet)
                samples.append(usage("committed"))
            if samples[-1]["extra_allocated_bytes"] > REPLICA_STAGING_BYTES:
                raise AssertionError("Physical staging allocation exceeded bound")
        def flood():
            written = 0
            for j in range(REPLICA_STAGING_BYTES // 262144 + 2):
                raw = hashlib.sha256(str(j).encode()).digest() * 8192
                try:
                    store.stage_peer_block(raw, hashlib.sha256(raw).hexdigest())
                except ReplicaStorageFull:
                    return written
                written += len(raw)
            raise AssertionError("Peer staging did not stop")
        store.close()
        store = connect()
        with patch("biomerte.checkpoint_chunks.time.time", return_value=time.time()+601):
            store.prune_failed_pull()
        samples.append(usage("simulated_idle_grace_expired"))
        admitted = flood()
        if admitted != REPLICA_STAGING_BYTES:
            raise AssertionError("Fresh peer staging did not stop at the configured ceiling")
        saturated = usage("uncommitted_uploads_refused")
        store.close()
        store = connect()
        denied = hashlib.sha256(b"new peer block at saturation").digest() * 8192
        try:
            store.stage_peer_block(denied, hashlib.sha256(denied).hexdigest())
        except ReplicaStorageFull:
            pass
        else:
            raise AssertionError("Restart discarded the staging limit")
        samples.extend([saturated, usage("restart_while_saturated")])
        if max(row["extra_allocated_bytes"] for row in samples) > REPLICA_STAGING_BYTES:
            raise AssertionError("Uncommitted or restarted staging exceeded allowance")
        return dict(environment="isolated local native SQLite and fsynced content-addressed files",
                    blocks=blocks, changing_heads=heads, changed_blocks_per_head=changed, row_body_bytes=row_bytes,
                    filesystem_reserve_bytes=REPLICA_FREE_BYTES, staging_budget_bytes=REPLICA_STAGING_BYTES,
                    interruptions=len(failures), process_reopens=restarts+2, admission_at_saturation="507",
                    extra_peer_bytes_admitted_before_refusal=admitted, samples=samples,
                    max_extra_allocated_bytes=max(r["extra_allocated_bytes"] for r in samples),
                    elapsed_s=round(time.monotonic()-started, 3))
    finally:
        store.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blocks", type=int, default=4608)
    parser.add_argument("--heads", type=int, default=16)
    parser.add_argument("--changed", type=int, default=82)
    parser.add_argument("--row-bytes", type=int, default=59000)
    parser.add_argument("--report", type=pathlib.Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        report = measure(pathlib.Path(directory), args.blocks, args.heads, args.changed, args.row_bytes)
    args.report.write_text(json.dumps(report, indent=2) + "\n")
