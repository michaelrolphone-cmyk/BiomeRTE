"""Independent encrypted custody for an exact witnessed controller checkpoint."""
import asyncio
import base64
import gzip
import hashlib
import hmac
import json
import logging
import os
import time
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientTimeout

from .checkpoint_chunks import UPLOAD_BATCH_BLOCKS, state_blocks
from .checkpoint_peer import batches
from .runtime_metrics import metrics
from .service_checkpoint import CheckpointError, canonical, checkpoint_ref, same_ref
from .store import Fault

# The deployed witness already trusts this Site with its coordinator credential.
PRODUCTION_WITNESS = "https://biomerte-controller.cantikash.chatgpt.site"
PENDING = "Checkpoint payload awaiting independent durable custody"


class CustodyPending(Fault):
    def __init__(self):
        super().__init__(PENDING, 503)


class CheckpointArchive:
    def __init__(self, helper, origin):
        parts = urlsplit(origin)
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                or parts.password is not None or parts.query or parts.fragment or parts.path not in ("", "/")):
            raise CheckpointError("Private HTTPS checkpoint archive origin required")
        self.url = origin.rstrip("/") + "/internal/controller-checkpoint/v1/"
        self.helper = helper
        self.sparse_seal = False
        self.two_pack_seal = False
        self.gzip_three_pack = False
        self.paged_seal = False
        self.legacy_seal_bytes = None
        self.pending_paged = None
        self.sealed_blocks = set()
        self.sealed_reference = None
        self.seed_candidate = None
        self.seed_known = set()
        self.seed_reference = None
        self.seed_retry_at = self.collect_at = 0
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        self.cipher = AESGCM(hmac.digest(helper.store.key, b"biomerte/checkpoint-archive/v1", "sha256"))

    @classmethod
    def configured(cls, helper):
        if helper.config.get("authority_kind") != "controller":
            return None
        origin = helper.config.get("checkpoint_archive_origin")
        if origin is None:
            event = urlsplit(helper.config.get("event_authorize_url") or "")
            if event.geturl() == PRODUCTION_WITNESS + "/internal/controller-events/authorize":
                origin = PRODUCTION_WITNESS
        return cls(helper, origin) if origin else None

    def aad(self, kind, digest):
        return canonical(["biomerte-checkpoint-archive/1", self.helper.store.service_id,
                          self.helper.store.scope_digest, kind, digest])

    def encrypt(self, kind, digest, data):
        nonce = os.urandom(12)
        return base64.b64encode(nonce + self.cipher.encrypt(nonce, data, self.aad(kind, digest))).decode("ascii")

    def decrypt(self, kind, digest, encoded):
        from cryptography.exceptions import InvalidTag
        try:
            data = base64.b64decode(encoded, validate=True)
            return self.cipher.decrypt(data[:12], data[12:], self.aad(kind, digest))
        except (InvalidTag, ValueError, TypeError) as error:
            raise CheckpointError("Invalid encrypted checkpoint archive object") from error

    async def request(self, op, binding, checkpoint, **kwargs):
        body = dict(binding=binding, checkpoint=checkpoint, scope_digest=self.helper.store.scope_digest, **kwargs)
        if self.gzip_three_pack and op in ("put", "seal", "seal-delta"):
            # Only the HTTPS envelope is compressed. R2 still stores the exact
            # v1 AES-GCM ciphertext that an old helper can restore on its own.
            def compress():
                wire = json.dumps(body, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
                return gzip.compress(wire, compresslevel=1, mtime=0)
            encoded = await asyncio.to_thread(compress)
            try:
                return await self._post(op, "gzip-" + op, data=encoded, content_type="application/gzip")
            except Fault as error:
                if error.status not in (404, 405, 415):
                    raise
                # The Worker may have rolled back following its last receipt.
                self.gzip_three_pack = False
        return await self._post(op, op, json=body)

    async def _post(self, op, route, *, content_type=None, **payload):
        headers = {"Authorization": "Bearer " + self.helper.transport.key}
        if content_type:
            headers["Content-Type"] = content_type
        started_at = time.monotonic()
        outcome = 'transport'
        try:
            async with self.helper.session.post(self.url + route, **payload,
                    headers=headers, allow_redirects=False,
                    timeout=ClientTimeout(total=self.helper.config.get("request_timeout_s", 15))) as response:
                if response.status != 200:
                    outcome = str(response.status)
                    raise Fault("Checkpoint archive returned HTTP" + outcome, response.status)
                outcome = 'invalid_response'
                result = await response.json()
                outcome = 'ok'
                return result
        except asyncio.TimeoutError:
            outcome = 'timeout'
            raise
        except asyncio.CancelledError:
            outcome = 'cancelled'
            raise
        finally:
            if metrics.archive_request(op, outcome, started_at):
                logging.getLogger(__name__).warning("Checkpoint archive %s failed (%s) after %.3fs",
                                                     op, outcome, time.monotonic() - started_at)

    def encode_blocks(self, refs, group):
        blocks = []
        for key in group:
            raw = self.helper.store.chunks.get(key)
            if len(raw) != refs[key] or hashlib.sha256(raw).hexdigest() != key:
                raise CheckpointError("Local bytes differ from signed root")
            blocks.append(dict(digest=key, bytes=len(raw), data=self.encrypt("block", key, raw)))
        return blocks

    async def stage_page(self, binding, ref, refs, page, *, warm_delta=False):
        missing = page
        if not warm_delta:
            reply = await self.request("missing", binding, ref, digests=page)
            missing = reply.get("missing")
            if (not isinstance(missing, list) or not all(isinstance(key, str) for key in missing)
                    or len(missing) != len(set(missing)) or not set(missing).issubset(page)):
                raise CheckpointError("Invalid archive missing-block receipt")
        async def upload(group):
            blocks = await asyncio.to_thread(self.encode_blocks, refs, group)
            ack = await self.request("put", binding, ref, blocks=blocks)
            if ack.get("durable") is not True or ack.get("digests") != group:
                raise CheckpointError("Partial archive block acknowledgement")
        groups = iter(batches(missing, refs))
        for first in groups:
            second = next(groups, None)
            if second is None:
                await upload(first)
            else:
                # Immutable, idempotent packs are independent. Settle both
                # requests before sealing, even after an ambiguous failure.
                results = await asyncio.gather(upload(first), upload(second), return_exceptions=True)
                for result in results:
                    if isinstance(result, BaseException):
                        raise result

    @staticmethod
    def _page_hash(value):
        return hashlib.sha256(canonical(value)).hexdigest()

    async def seal_paged(self, binding, ref, root, refs):
        # The exact encrypted root and staged page identities are retained across
        # retries of the same checkpoint and grant, including lost replies.
        key = (canonical(binding), canonical(ref))
        pending = self.pending_paged
        if pending is None or pending["key"] != key:
            members = sorted([k, n] for k, n in refs.items())
            membership = [members[i:i + 512] for i in range(0, len(members), 512)]
            ciphertext = [root[i:i + 512 * 1024] for i in range(0, len(root), 512 * 1024)]
            stage = dict(members_count=len(members), members_hash=self._page_hash(members),
                         members_pages=len(membership), root_bytes=len(root),
                         root_hash=self._page_hash(root), root_pages=len(ciphertext),
                         members_hashes=[self._page_hash(p) for p in membership],
                         root_hashes=[self._page_hash(p) for p in ciphertext])
            pages = [[kind, i, p, stage[kind + "_hashes"][i]]
                     for kind, group in (("members", membership), ("root", ciphertext))
                     for i, p in enumerate(group)]
            # Bound the actual JSON wire request, including the page-manifest
            # overhead. Reserve one potential pack hash per page, then greedily
            # group pages; the final stage has no more hashes than reserved.
            worst = dict(stage, pack_hashes=["0"*64] * len(pages))
            envelope = dict(binding=binding, checkpoint=ref,
                            scope_digest=self.helper.store.scope_digest, stage=worst,
                            index=len(pages), parts=[], hash="0"*64)
            available = 4*1024*1024 - len(json.dumps(envelope).encode())
            packs, current, used = [], [], 0
            for page in pages:
                size = len(json.dumps(page).encode())
                if size > available:
                    raise CheckpointError("Archive page manifest exceeds transport envelope")
                extra = size + (2 if current else 0)
                if current and used + extra > available:
                    packs.append(current)
                    current, used, extra = [], 0, size
                current.append(page)
                used += extra
            if current:
                packs.append(current)
            stage["pack_hashes"] = [self._page_hash(pack) for pack in packs]
            pending = self.pending_paged = dict(key=key, stage=stage,
                packs=list(enumerate(packs)), acknowledged=set())
        stage = pending["stage"]
        async def upload(pack):
            index, parts = pack
            digest = stage["pack_hashes"][index]
            reply = await self.request("seal-page", binding, ref, stage=stage,
                                       index=index, parts=parts, hash=digest)
            if (reply.get("staged") is not True or reply.get("index") != index
                    or reply.get("hash") != digest):
                raise CheckpointError("Invalid paged archive acknowledgement")
            pending["acknowledged"].add(index)
        outstanding = [p for p in pending["packs"] if p[0] not in pending["acknowledged"]]
        try:
            for i in range(0, len(outstanding), 2):
                results = await asyncio.gather(*(upload(p) for p in outstanding[i:i+2]), return_exceptions=True)
                for result in results:
                    if isinstance(result, BaseException):
                        raise result
            reply = await self.request("seal-paged", binding, ref, stage=stage)
        except Fault as error:
            if error.status == 409:
                # A stage may have aged out. Never treat incomplete pages as a
                # seal. The next native publication re-proves all pages.
                pending["acknowledged"].clear()
            raise
        if reply.get("durable") is not True or reply.get("checkpoint") != ref:
            raise CheckpointError("Archive did not seal the exact recoverable root")
        if self.pending_paged is pending:
            self.pending_paged = None
        return reply

    async def root_paged(self, binding, ref):
        info = await self.request("root-info", binding, ref)
        size, count, expected = (info.get(k) for k in ("root_bytes", "root_pages", "root_hash"))
        if (type(size) is not int or size < 28 or type(count) is not int
                or count != (size + 512*1024 - 1)//(512*1024) or not isinstance(expected, str)):
            raise CheckpointError("Invalid paged archive root metadata")
        parts = []
        async def fetch(index):
            reply = await self.request("root-page", binding, ref, index=index)
            data = reply.get("data")
            if (reply.get("index") != index or not isinstance(data, str)
                    or len(data) != min(512*1024,size-index*512*1024)
                    or self._page_hash(data) != reply.get("hash")):
                raise CheckpointError("Invalid paged archive root receipt")
            return data
        for i in range(0, count, 4):
            parts.extend(await asyncio.gather(*(fetch(j) for j in range(i,min(count,i+4)))))
        root = "".join(parts)
        if len(root) != size or self._page_hash(root) != expected:
            raise CheckpointError("Encrypted root digest mismatch")
        return {"root": root}

    async def seal_root(self, binding, packet, refs, delta=()):
        ref = checkpoint_ref(packet)
        root = await asyncio.to_thread(lambda: self.encrypt("root", ref["digest"], canonical(packet)))
        try:
            manifest = [dict(digest=k, bytes=n) for k, n in refs.items()]
            # Keep negotiated compact/sparse seals as the low-latency path.
            # Paging has no member-count cap and is used when the legacy
            # envelope cannot fit or an exact staged retry is outstanding.
            too_large = False
            if self.paged_seal and self.legacy_seal_bytes:
                envelope = dict(binding=binding, checkpoint=ref, scope_digest=self.helper.store.scope_digest, root=root, blocks=manifest)
                too_large = len(json.dumps(envelope).encode()) > self.legacy_seal_bytes
            direct_paged = too_large or len(refs) > 24000 or (self.pending_paged is not None
                and self.pending_paged["key"] == (canonical(binding), canonical(ref)))
            if direct_paged:
                if delta:
                    await self.stage_page(binding, ref, refs, delta, warm_delta=True)
                reply = await self.seal_paged(binding, ref, root, refs)
            else:
                try:
                    if delta:
                        blocks = await asyncio.to_thread(self.encode_blocks, refs, delta)
                        try:
                            reply = await self.request("seal-delta", binding, ref, root=root,
                                                       blocks=manifest, delta=blocks)
                        except Fault as error:
                            if error.status not in (404, 405, 413):
                                raise
                            # Rollback of the archive Worker, or a combined body over
                            # its request limit. Each separate request remains bounded.
                            if error.status != 413:
                                self.sparse_seal = False
                            await self.stage_page(binding, ref, refs, delta, warm_delta=True)
                            reply = await self.request("seal", binding, ref, root=root, blocks=manifest)
                    else:
                        reply = await self.request("seal", binding, ref, root=root, blocks=manifest)
                except Fault as error:
                    if error.status != 413:
                        raise
                    # Cold and warm legacy seals use the same authenticated
                    # exact paged recovery. Unknown old gateways remain a
                    # visible capacity failure rather than weakening custody.
                    if delta:
                        await self.stage_page(binding, ref, refs, delta, warm_delta=True)
                    reply = await self.seal_paged(binding, ref, root, refs)
            if reply.get("durable") is not True or reply.get("checkpoint") != ref:
                raise CheckpointError("Archive did not seal the exact recoverable root")
        except Fault as error:
            # A transport or overload retry cannot invalidate a prior independent
            # seal. Only an actual conflict requires reproving block presence.
            if error.status == 409:
                self.sealed_blocks.clear()
                self.sealed_reference = None
            raise
        self.sparse_seal = reply.get("sparse_seal") is True
        self.two_pack_seal = reply.get("two_pack_seal") is True
        self.gzip_three_pack = reply.get("gzip_three_pack") is True
        self.paged_seal = reply.get("paged_seal") is True
        limit = reply.get("legacy_seal_bytes")
        self.legacy_seal_bytes = limit if type(limit) is int and limit > 0 else None
        if self.pending_paged is not None and self.pending_paged["key"] == (canonical(binding), canonical(ref)):
            self.pending_paged = None
        self.sealed_blocks = set(refs)
        self.sealed_reference = ref

    async def seal(self, binding, packet):
        ref = checkpoint_ref(packet)
        refs = state_blocks(packet["payload"]["state"])
        if refs is None:
            raise CheckpointError("Complete controller shard root required")
        keys = [key for key in refs if key not in self.sealed_blocks]
        delta = []
        if self.sparse_seal and self.sealed_reference and keys:
            # Older archives accept one pack with the root. A negotiated second
            # pack can be committed in the same request and membership check.
            packs = list(batches(keys, refs))
            delta = packs[-1]
            limit = 3 if self.gzip_three_pack else (2 if self.two_pack_seal else 1)
            for group in reversed(packs[-limit:-1]):
                if len(group) + len(delta) > UPLOAD_BATCH_BLOCKS:
                    break
                delta = group + delta
            keys = keys[:-len(delta)]
        for start in range(0, len(keys), 256):
            page = keys[start:start + 256]
            # A warm small delta normally consists entirely of newly written
            # shards. PUT already checks exact sizes and deduplicates at the
            # archive. Keep the missing probe on cold or large windows.
            warm_delta = self.sealed_reference is not None and sum(refs[k] for k in page) <= 2 * 1024 * 1024
            await self.stage_page(binding, ref, refs, page, warm_delta=warm_delta)
        await self.seal_root(binding, packet, refs, delta)

    async def collect(self, binding, ref):
        now = time.monotonic()
        if now < self.collect_at:
            return False
        # Move the deadline before the await so peer seeding and foreground
        # publication cannot each start a sweep of the same namespace.
        self.collect_at = now + 60
        result = await self.request("collect", binding, ref)
        if result.get("more") is True:
            self.collect_at = time.monotonic() + 2
        return True

    async def seed_step(self):
        candidate = self.seed_candidate
        if not candidate:
            return
        binding, packet = candidate
        ref = checkpoint_ref(packet)
        now = time.monotonic()
        if now < self.seed_retry_at:
            return
        if await self.collect(binding, ref):
            return
        if self.sealed_reference == ref:
            return
        if self.seed_reference != ref:
            refs = state_blocks(packet["payload"]["state"])
            if refs is None:
                raise CheckpointError("Complete controller shard root required")
            self.seed_reference, self.seed_refs = ref, refs
            self.seed_known.intersection_update(refs)
        refs = self.seed_refs
        outstanding = (k for k in refs if k not in self.seed_known and k not in self.sealed_blocks)
        group = next(batches(outstanding, refs), None)
        if group:
            await self.stage_page(binding, ref, refs, group)
            self.seed_known.update(group)
            return
        # Sealing independently checks all referenced objects at the Site. A
        # receipt from a superseded head never advances the coordinator witness.
        try:
            await self.seal_root(binding, packet, refs)
        except Exception:
            self.seed_known.clear()
            raise
        self.seed_retry_at = now + 300
        self.seed_known.clear()

    async def seed_loop(self):
        while True:
            await asyncio.sleep(1)
            try:
                await self.seed_step()
            except (Fault, CheckpointError, ClientError, OSError, ValueError, KeyError, asyncio.TimeoutError):
                # The live witness may advance during a batch. The next confirmed
                # packet reuses all immutable blocks that were already staged.
                await asyncio.sleep(2)

    async def restore(self, binding, head):
        ref = {k: head[k] for k in ("service_id", "sequence", "digest")}
        try:
            result = await self.request("root", binding, ref)
        except Fault as error:
            if error.status != 413:
                raise
            result = await self.root_paged(binding, ref)
        def verify():
            packet = json.loads(self.decrypt("root", ref["digest"], result["root"]))
            payload = self.helper.store.verify(packet)
            if not same_ref(checkpoint_ref(packet), ref):
                raise CheckpointError("Archive returned another signed root")
            refs = state_blocks(payload["state"])
            if refs is None:
                raise CheckpointError("Archive did not return a controller root")
            return packet, refs
        packet, refs = await asyncio.to_thread(verify)
        missing = await self.helper._chunk_call("missing", refs)
        for page in batches(missing, refs):
            reply = await self.request("blocks", binding, ref, digests=page)
            blocks = reply.get("blocks")
            if not isinstance(blocks, list) or len(blocks) != len(page):
                raise CheckpointError("Incomplete checkpoint archive recovery")
            def install_page():
                decoded = {}
                for key, block in zip(page, blocks):
                    if block.get("digest") != key or block.get("bytes") != refs[key]:
                        raise CheckpointError("Archive block differs from signed root")
                    raw = self.decrypt("block", key, block["data"])
                    if len(raw) != refs[key]:
                        raise CheckpointError("Incorrect archive block size")
                    decoded[key] = raw
                self.helper.store.chunks.put_many(decoded)
            await asyncio.to_thread(install_page)
        await self.helper.transport.validate(binding)
        await asyncio.to_thread(self.helper.store.retain, packet)
        return ref
