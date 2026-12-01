"""Independent encrypted custody for an exact witnessed controller checkpoint."""
import asyncio
import base64
import hashlib
import hmac
import json
import os
from urllib.parse import urlsplit

from aiohttp import ClientTimeout

from .checkpoint_chunks import state_blocks
from .checkpoint_peer import batches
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
        self.sealed_blocks = set()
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
        async with self.helper.session.post(self.url + op, json=body,
                headers={"Authorization": "Bearer " + self.helper.transport.key},
                allow_redirects=False, timeout=ClientTimeout(total=self.helper.config.get("request_timeout_s", 15))) as response:
            if response.status != 200:
                raise Fault("Checkpoint archive returned HTTP" + str(response.status), response.status)
            return await response.json()

    async def seal(self, binding, packet):
        ref = checkpoint_ref(packet)
        refs = state_blocks(packet["payload"]["state"])
        if refs is None:
            raise CheckpointError("Complete controller shard root required")
        keys = [key for key in refs if key not in self.sealed_blocks]
        async def stage(page):
            reply = await self.request("missing", binding, ref, digests=page)
            missing = reply.get("missing")
            if (not isinstance(missing, list) or not all(isinstance(key, str) for key in missing)
                    or len(missing) != len(set(missing)) or not set(missing).issubset(page)):
                raise CheckpointError("Invalid archive missing-block receipt")
            def encode(group):
                blocks = []
                for key in group:
                    raw = self.helper.store.chunks.get(key)
                    if len(raw) != refs[key] or hashlib.sha256(raw).hexdigest() != key:
                        raise CheckpointError("Local bytes differ from signed root")
                    blocks.append(dict(digest=key, bytes=len(raw), data=self.encrypt("block", key, raw)))
                return blocks
            for group in batches(missing, refs):
                blocks = await asyncio.to_thread(encode, group)
                ack = await self.request("put", binding, ref, blocks=blocks)
                if ack.get("durable") is not True or ack.get("digests") != group:
                    raise CheckpointError("Partial archive block acknowledgement")
        for start in range(0, len(keys), 256):
            await stage(keys[start:start + 256])
        root = await asyncio.to_thread(lambda: self.encrypt("root", ref["digest"], canonical(packet)))
        try:
            reply = await self.request("seal", binding, ref, root=root,
                                       blocks=[dict(digest=k, bytes=n) for k, n in refs.items()])
            if reply.get("durable") is not True or reply.get("checkpoint") != ref:
                raise CheckpointError("Archive did not seal the exact recoverable root")
        except BaseException:
            self.sealed_blocks.clear()
            raise
        self.sealed_blocks = set(refs)

    async def restore(self, binding, head):
        ref = {k: head[k] for k in ("service_id", "sequence", "digest")}
        result = await self.request("root", binding, ref)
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
                for key, block in zip(page, blocks):
                    if block.get("digest") != key or block.get("bytes") != refs[key]:
                        raise CheckpointError("Archive block differs from signed root")
                    raw = self.decrypt("block", key, block["data"])
                    if len(raw) != refs[key]:
                        raise CheckpointError("Incorrect archive block size")
                    self.helper.store.chunks.put(raw, key)
            await asyncio.to_thread(install_page)
        await self.helper.transport.validate(binding)
        await asyncio.to_thread(self.helper.store.retain, packet)
        return ref
