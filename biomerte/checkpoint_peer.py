"""Immutable block replication over a pinned peer connection or the coordinator."""
import asyncio
import base64
import hashlib
import hmac
import ipaddress
import pathlib
import sqlite3
import ssl
import threading
import time
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientTimeout, Fingerprint

from .checkpoint_chunks import (BLOCK_BYTES, ChunkError, UPLOAD_BATCH_BLOCKS, UPLOAD_BATCH_BYTES,
                                state_blocks, valid_digest)
from .controller_checkpoint import check_receipt
from .service_checkpoint import (CheckpointError, binding as exact_binding, canonical,
                                 checkpoint_ref, same_ref)
from .store import Fault


def endpoint(url):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        raise ValueError("Expected a private HTTPS helper origin")
    address = ipaddress.ip_address(parsed.hostname)
    if parsed.port == 0 or not address.is_private or address.is_unspecified or address.is_multicast:
        raise ValueError("Expected a private LAN address")
    return url.rstrip("/")


def advertisement(config):
    url = config.get("checkpoint_lan_url")
    if not url:
        return {}
    if not config.get("helper_tls_cert_file") or not config.get("helper_tls_key_file"):
        raise ValueError("Certificate and private key are required for checkpoint LAN")
    pem = pathlib.Path(config["helper_tls_cert_file"]).read_text()
    leaf = pem[:pem.index("-----END CERTIFICATE-----") + len("-----END CERTIFICATE-----")]
    pin = hashlib.sha256(ssl.PEM_cert_to_DER_cert(leaf)).hexdigest()
    return {"checkpoint_lan": {"url": endpoint(url), "cert_sha256": pin}}


def peer_token(helper, target, epoch):
    data = canonical(["checkpoint-peer/1", helper.config["service_id"], epoch,
                      target["worker_id"], target["worker_incarnation"]])
    return hmac.new(helper.store.key, data, hashlib.sha256).hexdigest()


def connection_origin(config, target, peer):
    origin = endpoint(peer["url"])
    routes = config.get("checkpoint_lan_routes", {})
    route = routes.get(target["worker_id"]) if isinstance(routes, dict) else None
    if (isinstance(route, dict) and isinstance(route.get("via"), str) and route.get("advertised_url") == origin
            and route.get("cert_sha256") == peer["cert_sha256"]):
        return endpoint(route["via"])
    return origin


async def call(helper, target, op, binding, **payload):
    body = dict(service_id=helper.config["service_id"], worker=target, binding=binding, **payload)
    peer = getattr(helper, "lan_peers", {}).get((target["worker_id"], target["worker_incarnation"]))
    if peer:
        try:
            url = connection_origin(helper.config, target, peer) + "/peer/blocks/" + op
            pin = Fingerprint(bytes.fromhex(peer["cert_sha256"]))
            auth = peer_token(helper, target, binding["boot_epoch"])
            async with helper.session.post(url, json=body, compress="gzip", ssl=pin,
                    headers={"Authorization": "Bearer " + auth}, allow_redirects=False,
                    timeout=ClientTimeout(total=min(5, helper.config.get("request_timeout_s", 15)),
                                          connect=2)) as response:
                if response.status in (200, 507):
                    value = await response.json()
                    if (value.get("binding") == binding and value.get("boot_epoch") == binding["boot_epoch"]
                            and value.get("service_id") == helper.config["service_id"]
                            and all(value.get(k) == v for k, v in target.items())):
                        return value
        except (ClientError, OSError, asyncio.TimeoutError, KeyError, ValueError):
            pass
    return await helper.transport.request("/api/service-checkpoints/" + op, body)


def batches(keys, sizes):
    batch = []
    size = 0
    for key in keys:
        if batch and (len(batch) >= UPLOAD_BATCH_BLOCKS or size + sizes[key] > UPLOAD_BATCH_BYTES):
            yield batch
            batch, size = [], 0
        batch.append(key)
        size += sizes[key]
    if batch:
        yield batch


async def replicate(helper, target, binding, sizes, metrics):
    known = helper.replica_blocks.get(helper.replica_key(binding, target))
    keys = list(sizes) if known is None else [k for k in sizes if k not in known]

    async def probe(page):
        reply = await call(helper, target, "chunk-missing", binding, digests=page)
        missing = reply.get("result", {}).get("missing")
        if (reply.get("status") != 200 or not isinstance(missing, list)
                or any(type(k) is not str for k in missing)
                or len(missing) != len(set(missing)) or not set(missing).issubset(page)):
            raise Fault("Invalid replica missing-block receipt", 503)
        return missing

    async def upload(page):
        blocks = []
        for key in page:
            raw = await helper._chunk_call("get", key)
            blocks.append({"digest": key, "data": base64.b64encode(raw).decode("ascii")})
        reply = await call(helper, target, "chunk-put-many", binding, blocks=blocks)
        if reply.get("status") == 507:
            raise Fault("Replica has insufficient checkpoint staging space", 507)
        receipts = reply.get("result", {}).get("receipts")
        if reply.get("status") != 200 or not isinstance(receipts, list) or len(receipts) != len(page):
            raise CheckpointError("Incomplete replica batch acknowledgement")
        for key, receipt in zip(page, receipts):
            check_receipt({"digest": key, "bytes": sizes[key]}, receipt)
        metrics.replicated(len(receipts))

    async def pair(first, second):
        # Finish all started writes before retrying a window on partial failure.
        values = await asyncio.gather(first, second, return_exceptions=True)
        for value in values:
            if isinstance(value, BaseException):
                raise value
        return values

    # A verified baseline identifies a small delta without a second RPC.
    # The receiver deduplicates these immutable blocks and must still return
    # a durable receipt for every byte before it can acknowledge the root.
    if known is not None and len(keys) <= UPLOAD_BATCH_BLOCKS and sum(sizes[k] for k in keys) <= UPLOAD_BATCH_BYTES:
        if keys:
            await upload(keys)
        return

    missing = []
    for i in range(0, len(keys), 512):
        pages = [keys[j:j + 256] for j in range(i, min(i + 512, len(keys)), 256)]
        replies = await pair(*(probe(p) for p in pages)) if len(pages) == 2 else [await probe(pages[0])]
        for values in replies:
            missing.extend(values)
    pages = iter(batches(missing, sizes))
    for first in pages:
        second = next(pages, None)
        if second:
            await pair(upload(first), upload(second))
        else:
            await upload(first)


def read_batch(helper, descriptors, *, binding=None, reference=None, session=None):
    if not isinstance(descriptors, list) or not 1 <= len(descriptors) <= UPLOAD_BATCH_BLOCKS:
        raise CheckpointError("Bounded nonempty block read required")
    sizes = {}
    for block in descriptors:
        if not isinstance(block, dict):
            raise CheckpointError("Exact block descriptor required")
        key = valid_digest(block.get("digest"))
        size = block.get("bytes")
        if key in sizes or type(size) is not int or not 0 < size <= BLOCK_BYTES:
            raise CheckpointError("Distinct exact block descriptors required")
        sizes[key] = size
    if sum(sizes.values()) > UPLOAD_BATCH_BYTES:
        raise CheckpointError("Oversized block read")
    result = []
    for key, size in sizes.items():
        raw = helper.store.chunks.get(key)
        if len(raw) != size:
            raise CheckpointError("Wrong length for signed block")
        result.append(dict(digest=key, bytes=size, data=base64.b64encode(raw).decode("ascii")))
    if (binding is not None and session is not None and helper.connection is session
            and helper.registered_epoch == binding["boot_epoch"]):
        # The registered owner session still exists after the verified disk read.
        helper.store.note_transfer_progress(binding, reference, sizes)
    return result


async def pull_blocks(helper, b, packet, source, *, legacy_restore=False, progress=None, offered_ref=None,
                      cancelled=None):
    if progress is not None:
        # The helper authenticated the exact root before granting its referenced
        # bytes space beyond the uncommitted peer-upload allowance.
        refs = await asyncio.to_thread(helper.store.begin_witnessed_pull, packet, offered_ref, cancelled)
    else:
        refs = await asyncio.to_thread(lambda: state_blocks(helper.store.verify(packet)["state"]))
    if refs is None:
        return
    keys = await helper._chunk_call("missing", refs)
    if progress is not None:
        progress.update(phase="pull_blocks", missing_blocks=len(keys), missing_bytes=sum(refs[k] for k in keys))
    if keys and source is None:
        raise Fault("Current controller blocks are unavailable", 503)
    async def pull(page):
        descriptors = [dict(digest=k, bytes=refs[k]) for k in page]
        try:
            arguments = {"blocks": descriptors}
            if progress is not None:
                arguments["offered_checkpoint"] = offered_ref
            reply = await call(helper, source, "chunk-get-many", b, **arguments)
        except Fault as error:
            if not legacy_restore or error.status not in (400, 404):
                raise
            # An older gateway/owner may only implement single-block reads.
            # This compatibility path is restricted to placement restoration.
            blocks = []
            for key in page:
                reply = await call(helper, source, "chunk-get", b, chunk={"digest": key})
                if reply.get("status") != 200:
                    raise CheckpointError("Legacy source rejected a restore block")
                blocks.append(reply.get("result"))
            reply = {"status": 200, "result": {"blocks": blocks}}
        blocks = reply.get("result", {}).get("blocks")
        if (reply.get("status") != 200 or not isinstance(blocks, list) or len(blocks) != len(page)
                or not all(isinstance(block, dict) and block.get("digest") == key
                           and block.get("bytes") == refs[key] for block, key in zip(blocks, page))):
            raise CheckpointError("Invalid replica block batch")
        receipts = await helper.store_batch(blocks, peer=progress is not None)
        for descriptor, receipt in zip(descriptors, receipts, strict=True):
            check_receipt(descriptor, receipt)

    pages = iter(batches(keys, refs))
    for page in pages:
        second = next(pages, None)
        group = [pull(page)] + ([pull(second)] if second else [])
        results = await asyncio.gather(*group, return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException):
                raise result


async def catch_up(helper, head, worker, epoch, cancelled):
    b = exact_binding(head.get("binding"))
    service = helper.config["service_id"]
    source = {k: b[k] for k in ("worker_id", "worker_incarnation")}
    ref = head["checkpoint"]
    if (head.get("service_id") != service or b["service_id"] != service or ref.get("service_id") != service
            or head.get("boot_epoch") != epoch or b["boot_epoch"] != epoch or source == worker
            or source["worker_id"] not in helper.config["replica_workers"]):
        raise CheckpointError("Mismatched replica catch-up offer")
    await helper.transport.validate(b)
    progress = helper.catchup_progress
    progress["phase"] = "fetch_root"
    if head.get("checkpoint_lan"):
        helper.lan_peers[tuple(source.values())] = head["checkpoint_lan"]
    try:
        packet = await asyncio.to_thread(helper.store.get, ref)
    except CheckpointError:
        response = await call(helper, source, "get", b, checkpoint=ref)
        if (response.get("status") != 200 or response.get("boot_epoch") != epoch
                or not same_ref(response.get("checkpoint"), ref)):
            raise CheckpointError("Checkpoint owner returned a different root")
        packet = response["result"]["package"]
    if not same_ref(checkpoint_ref(packet), ref):
        raise CheckpointError("Signed root differs from witness offer")
    progress["phase"] = "verify_and_diff"
    await pull_blocks(helper, b, packet, source, progress=progress, offered_ref=ref, cancelled=cancelled)
    progress["phase"] = "retain"
    await helper.transport.validate(b)
    # The coordinator offered this already-witnessed exact root. Its bytes are
    # now durable locally, so prune superseded roots even if newer offers arrive.
    await asyncio.to_thread(helper.store.retain_witnessed_offer, packet)
    progress["verified_sequence"] = ref["sequence"]
    return dict(type="checkpoint.caught_up", service_id=service, checkpoint=ref, binding=b)


def catchup_failure_reason(error):
    # Never expose request data, remote response bodies, local paths or grants.
    reasons = {"Checkpoint pull ended before staging", "Signed root differs from witnessed offer",
               "Current controller blocks are unavailable", "Invalid replica block batch",
               "Checkpoint owner returned a different root", "Replica filesystem reserve reached",
               "Replica staging budget reached", "Replica has recent unfinished uploads",
               "Referenced controller block unavailable", "Service placement grant_expired"}
    message = str(error)
    if message in reasons:
        return message
    if isinstance(error, Fault) and message == "Service coordinator returned HTTP" + str(error.status):
        return "coordinator_http_response"
    return None


async def catch_up_loop(helper, ws, worker, epoch, changed, latest):
    while True:
        await changed.wait()
        delay = 1
        while True:
            changed.clear()
            head = latest["head"]
            helper.replication = "catching_up"
            started = time.monotonic()
            progress = helper.catchup_progress
            progress.update(phase="validate", missing_blocks=None, missing_bytes=None)
            cancelled = threading.Event()
            try:
                progress["offered_sequence"] = head["checkpoint"]["sequence"]
                await ws.send_json(dict(type="checkpoint.pulling", service_id=head["service_id"],
                                        binding=head["binding"], checkpoint=head["checkpoint"]))
                receipt = await catch_up(helper, head, worker, epoch, cancelled)
                progress["phase"] = "acknowledge"
                await ws.send_json(receipt)
            except (CheckpointError, ChunkError, Fault, ClientError, KeyError, TypeError, ValueError,
                    OSError, sqlite3.Error, asyncio.TimeoutError) as error:
                helper.replication = "degraded"
                progress.update(failures=progress["failures"] + 1, last_error=type(error).__name__,
                                last_failure_phase=progress["phase"], last_failure_status=getattr(error, "status", None),
                                last_failure_reason=catchup_failure_reason(error),
                                last_attempt_ms=round(1000 * (time.monotonic() - started)))
                try:
                    await asyncio.to_thread(helper.store.prune_failed_pull)
                except (CheckpointError, ChunkError, OSError, sqlite3.Error):
                    pass  # A new offer or retry can recover even if cleanup failed.
                try:
                    await asyncio.wait_for(changed.wait(), delay)
                except asyncio.TimeoutError:
                    pass
                delay = min(30, 2 * delay)
                continue
            finally:
                # A dropped socket can reconnect without waiting for filesystem
                # GC; the next inbound block invalidates the abandoned pull budget.
                cancelled.set()
            progress.update(phase="acknowledged", completed=progress["completed"] + 1, last_error=None,
                            last_attempt_ms=round(1000 * (time.monotonic() - started)))
            if not changed.is_set():
                helper.replication = "complete"
                break
