"""Push committed lease changes over a separate, authority-authenticated socket."""
import asyncio
import base64
import hashlib
import hmac
import json
import math
import re
import secrets
import time

PROTOCOL = "biomerte.stream-lifecycle/1"


def lifecycle_path(authority):
    return "/" + hashlib.sha256(authority.encode()).hexdigest()[:32] + "/lease_events"


def _signature(secret, purpose, raw):
    return hmac.new(secret.encode(), PROTOCOL.encode() + b"\x00" + purpose + b"\x00" + raw,
                    hashlib.sha256).hexdigest()


def publisher_header(authority, secret):
    body = json.dumps({"protocol": PROTOCOL, "authority": authority, "issued_at": int(time.time())},
                      separators=(",", ":")).encode()
    encoded = base64.urlsafe_b64encode(body).decode().rstrip("=")
    return "Stream " + encoded + "." + _signature(secret, b"connect", body)


def challenge_proof(secret, authority, nonce):
    if not isinstance(nonce, str) or not re.fullmatch("[a-f0-9]{64}", nonce):
        raise ValueError("Invalid lifecycle challenge")
    return _signature(secret, b"challenge", (authority + ":" + nonce).encode())


def publisher_request(path, header):
    # The lane name is also legal for ordinary streams. Only the separate
    # lifecycle credential format selects this handler.
    if not path.endswith("/lease_events") or not isinstance(header, str) or len(header) > 600:
        return False
    try:
        encoded = header.removeprefix("Stream ").split(".", 1)[0]
        body = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        return isinstance(body, dict) and body.get("protocol") == PROTOCOL
    except (ValueError, TypeError):
        return False


def verified_publisher(header, path, keys):
    if not isinstance(header, str) or not re.fullmatch(r"Stream [a-zA-Z0-9_-]{1,512}\.[a-f0-9]{64}", header):
        raise ValueError("Invalid lifecycle credential")
    encoded, signature = header[7:].split(".")
    raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
    message = json.loads(raw)
    authority = message["authority"]
    if (message.get("protocol") != PROTOCOL or not isinstance(authority, str) or not re.fullmatch("[a-f0-9]{64}", authority)
            or path != lifecycle_path(authority) or type(message["issued_at"]) is not int
            or abs(time.time() - message["issued_at"]) > 30
            or not hmac.compare_digest(signature, _signature(keys[authority], b"connect", raw))):
        raise ValueError("Invalid lifecycle credential")
    return authority


def _message(frame):
    if not isinstance(frame, str) or len(frame) > 1048576:
        raise ValueError("Invalid lifecycle frame")
    value = json.loads(frame)
    if not isinstance(value, dict):
        raise ValueError("Invalid lifecycle frame")
    return value


def detach_consumers(session, allowed):
    released = []
    if allowed is None:
        return released
    for key, peer in list(session.peers.items()):
        if key[0] == "server" and peer.consumer and peer.consumer not in allowed:
            del session.peers[key]
            released.append(peer)
    return released


async def release_consumers(session, allowed):
    await asyncio.gather(*(peer.close(1008, "Subscription released")
                           for peer in detach_consumers(session, allowed)), return_exceptions=True)


class Lifecycle:
    def __init__(self, router):
        self.router = router
        self.links = {}
        self.closing = set()

    def disconnect(self, peers, reason):
        # Membership is already removed. A slow WebSocket close handshake on
        # one peer must not delay the next revocation on this authority link.
        if peers:
            task = asyncio.gather(*(peer.close(1008, reason) for peer in peers), return_exceptions=True)
            self.closing.add(task)
            task.add_done_callback(self.closing.discard)

    def subscriptions_changed(self, authority):
        link = self.links.get(authority)
        if link:
            link.set()

    async def serve(self, socket, path, header):
        authority = verified_publisher(header, path, self.router.secrets)
        nonce = secrets.token_hex(32)
        await socket.send(json.dumps({"type":"challenge", "nonce":nonce}))
        frames = socket.__aiter__()
        proof = _message(await asyncio.wait_for(frames.__anext__(), 5))
        if (proof.get("type") != "proof" or not isinstance(proof.get("proof"), str)
                or not hmac.compare_digest(proof["proof"],
                                           challenge_proof(self.router.secrets[authority], authority, nonce))):
            raise ValueError("Invalid lifecycle challenge proof")
        if authority in self.links:
            raise ValueError("Lifecycle publisher already connected")
        changed = self.links[authority] = asyncio.Event()
        changed.set()

        async def subscriptions():
            while True:
                await changed.wait()
                changed.clear()
                sessions = [sid for sid, s in list(self.router.sessions.items())
                            if s.grant["authority"] == authority and not s.closed and s.lifecycle_push]
                await socket.send(json.dumps({"type":"watch", "sessions":sessions}))

        async def receive():
            async for frame in frames:
                await self.apply(authority, _message(frame))

        tasks = (asyncio.create_task(subscriptions()), asyncio.create_task(receive()))
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            self.links.pop(authority, None)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def apply(self, authority, message):
        sid = message.get("session")
        if not isinstance(sid, str):
            raise ValueError("Invalid lifecycle session")
        session = self.router.sessions.get(sid)
        if session is None or session.closed or session.grant["authority"] != authority or not session.lifecycle_push:
            return
        kind = message.get("type")
        if kind == "closed":
            self.disconnect(session.detach_all(), "Stream revoked")
            return
        expiry, allowed = message.get("expires_at"), message.get("consumers")
        if (kind != "state" or type(message.get("generation")) is not int
                or not isinstance(message.get("epoch"), str)
                or type(expiry) not in (int, float) or not math.isfinite(expiry)
                or not isinstance(allowed, list) or any(not isinstance(x, str) for x in allowed)):
            raise ValueError("Invalid lifecycle state")
        if ((message["epoch"], message["generation"]) !=
                (session.grant["epoch"], session.grant["generation"]) or expiry <= time.time()):
            self.disconnect(session.detach_all(), "Stream revoked")
            return
        # Push can only restrict existing access. Extending the committed
        # expiry needs a fresh canonical check on the actual renewal.
        session.lifecycle_revision += 1
        session.allowed_consumers = set(allowed)
        session.renewal = expiry if expiry > session.validated_until else None
        session.validated_until = min(session.validated_until, expiry)
        session.lifecycle_changed.set()
        self.disconnect(detach_consumers(session, session.allowed_consumers), "Subscription released")

    async def watch(self, session):
        retry = 0
        while not session.closed:
            session.lifecycle_changed.clear()
            remaining = session.validated_until - time.time()
            if remaining <= 0:
                await session.close("Stream lease expired")
                return
            if session.renewal is not None and time.monotonic() >= retry:
                revision = session.lifecycle_revision
                try:
                    current = await asyncio.wait_for(self.router.validate(session.grant), remaining)
                except Exception as error:
                    self.router.report("lease_renewal", session.grant, error)
                    if getattr(error, "status", getattr(error, "code", None)) in (401, 403, 404, 409, 410):
                        await session.close()
                        return
                else:
                    if session.closed or revision != session.lifecycle_revision:
                        continue
                    expiry = current["expires_at"]
                    if type(expiry) not in (int, float) or not math.isfinite(expiry):
                        await session.close("Invalid stream lease expiry")
                        return
                    session.validated_until = expiry
                    session.renewal = None
                    await release_consumers(session, current.get("consumers"))
                retry = time.monotonic() + 1
                continue
            timeout = remaining
            if session.renewal is not None:
                timeout = min(timeout, max(0, retry-time.monotonic()))
            try:
                await asyncio.wait_for(session.lifecycle_changed.wait(), timeout)
            except asyncio.TimeoutError:
                pass
