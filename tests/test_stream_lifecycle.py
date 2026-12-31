import asyncio
import base64
import hashlib
import hmac
import importlib.util
import json
import time
import unittest
from contextlib import AsyncExitStack
from unittest.mock import AsyncMock

from biomerte.store import Fault
from biomerte.stream_lifecycle import (PROTOCOL, challenge_proof, lifecycle_path,
                                       publisher_header, verified_publisher)
from biomerte.stream_router import Router, Session


class StreamLifecycle(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.authority = "a" * 64
        self.secret = "test-only" * 8
        self.grant = dict(id="1" * 32, authority=self.authority, epoch="2" * 32, generation=1,
            contract="robot.motion.stream:1", resource="legs", lease="anchor", provider="device",
            server="owner", realm="site", site="home", state="open", lanes=["control"],
            direction="server_to_provider", delivery="supersedable", expires_at=time.time() + 30,
            limits={"max_message_bytes":2048, "buffer_depth":1, "messages_per_second":60},
            consumers=["one", "two"])

    def credential(self, role, consumer):
        raw = json.dumps(dict(self.grant, role=role, consumer=consumer,
                              credential_expires_at=time.time()+20)).encode()
        signature = hmac.new(self.secret.encode(), raw, hashlib.sha256).hexdigest()
        return "Stream " + base64.urlsafe_b64encode(raw).decode().rstrip("=") + "." + signature

    def change(self, **fields):
        return {**{k:self.grant[k] for k in ("epoch", "generation", "expires_at", "consumers")},
                "type":"state", "session":self.grant["id"], **fields}

    def test_lifecycle_credential_cannot_be_substituted_with_a_payload_credential(self):
        keys = {self.authority:self.secret}
        path = lifecycle_path(self.authority)
        self.assertEqual(verified_publisher(publisher_header(self.authority, self.secret), path, keys),
                         self.authority)
        with self.assertRaises((ValueError, KeyError)):
            verified_publisher(self.credential("provider", ""), path, keys)
        with self.assertRaises(ValueError):
            verified_publisher(publisher_header(self.authority, self.secret), lifecycle_path("f"*64), keys)

    @unittest.skipUnless(importlib.util.find_spec("websockets"), "WebSocket transport unavailable")
    async def test_motion_continues_during_management_outage_and_only_revoked_consumers_disconnect(self):
        from websockets.asyncio.client import connect
        from websockets.asyncio.server import serve
        calls = []
        online = True
        def validate(sid):
            calls.append(sid)
            if not online:
                raise TimeoutError
            return dict(self.grant, lifecycle_push=PROTOCOL)
        router = Router({self.authority:self.secret}, {self.authority:validate})
        async def handle(ws):
            try:
                await router.attach(ws, ws.request.path, ws.request.headers["Authorization"])
            finally:
                await ws.close()
        async with serve(handle, "127.0.0.1", 0) as server, AsyncExitStack() as clients:
            base = "ws://127.0.0.1:" + str(server.sockets[0].getsockname()[1])
            async def open_publisher():
                link = await clients.enter_async_context(connect(base + lifecycle_path(self.authority),
                    additional_headers={"Authorization":publisher_header(self.authority, self.secret)}))
                challenge = json.loads(await link.recv())
                await link.send(json.dumps({"type":"proof", "proof":challenge_proof(
                    self.secret, self.authority, challenge["nonce"])}))
                return link
            link = await open_publisher()
            self.assertEqual(json.loads(await link.recv())["sessions"], [])
            async def attach(role, consumer):
                return await clients.enter_async_context(connect(base+"/"+self.grant["id"]+"/control",
                    additional_headers={"Authorization":self.credential(role, consumer)}))
            device = await attach("provider", "")
            self.assertEqual(json.loads(await link.recv())["sessions"], [self.grant["id"]])
            one = await attach("server", "one")
            two = await attach("server", "two")
            async def wait_for_peers():
                while len(router.sessions[self.grant["id"]].peers) != 3:
                    await asyncio.sleep(.005)
            await asyncio.wait_for(wait_for_peers(), 1)
            admitted = len(calls)
            online = False
            await link.close()
            # Longer than the legacy watch period. An established grant can
            # deliver commands without a management endpoint or lifecycle link.
            await asyncio.sleep(1.05)
            async def send_desired(client, sequence):
                now = time.time()
                await client.send(json.dumps(dict(authority=self.authority, generation=1,
                    epoch=self.grant["epoch"], type="desired", lane="control", sequence=sequence,
                    issued_at=now-.01, expires_at=now+.5, outputs={"walk":0})))
                return json.loads(await asyncio.wait_for(device.recv(), 1))
            self.assertEqual((await send_desired(two, 1))["sequence"], 1)
            restored = await open_publisher()
            self.assertEqual(json.loads(await restored.recv())["sessions"], [self.grant["id"]])
            await restored.send(json.dumps(self.change(consumers=["two"])))
            await asyncio.wait_for(one.wait_closed(), 1)
            self.assertEqual(one.close_code, 1008)
            self.assertEqual((await send_desired(two, 2))["sequence"], 2)
            await restored.send(json.dumps({"type":"closed", "session":self.grant["id"]}))
            await asyncio.wait_for(asyncio.gather(two.wait_closed(), device.wait_closed()), 1)
            self.assertEqual(len(calls), admitted)

    async def test_renewal_requires_exact_authority_and_never_restores_a_removed_member(self):
        router = Router({self.authority:self.secret}, {})
        session = Session(self.grant)
        session.lifecycle_push = True
        router.sessions[self.grant["id"]] = session
        initial = session.validated_until
        confirmed = {**self.grant, "expires_at":initial + 20}
        entered, release = asyncio.Event(), asyncio.Event()
        async def validate(grant):
            entered.set()
            await release.wait()
            return confirmed
        router.validate = validate
        watcher = asyncio.create_task(router.watch(session))
        try:
            await router.lifecycle.apply(self.authority, self.change(expires_at=confirmed["expires_at"]))
            await asyncio.wait_for(entered.wait(), 1)
            self.assertEqual(session.validated_until, initial)
            # Another pushed state supersedes the pending extension.
            await router.lifecycle.apply(self.authority, self.change(consumers=["two"]))
            release.set()
            await asyncio.sleep(.02)
            self.assertEqual(session.validated_until, initial)
            self.assertEqual(session.allowed_consumers, {"two"})
            await router.lifecycle.apply(self.authority, self.change(
                expires_at=confirmed["expires_at"], consumers=["two"]))
            async def acknowledged():
                while session.validated_until == initial:
                    await asyncio.sleep(.001)
            await asyncio.wait_for(acknowledged(), 1)
            self.assertEqual(session.validated_until, confirmed["expires_at"])
            self.assertEqual(session.allowed_consumers, {"two"})
        finally:
            release.set()
            await session.close()
            await watcher

    async def test_only_actual_renewal_checks_authority_and_unconfirmed_expiry_still_closes(self):
        router = Router({self.authority:self.secret}, {})
        session = Session(self.grant)
        session.lifecycle_push = True
        router.sessions[self.grant["id"]] = session
        session.validated_until = time.time()+.15
        router.validate = AsyncMock(side_effect=TimeoutError)
        await router.lifecycle.apply(self.authority, self.change(expires_at=time.time()+10))
        await asyncio.wait_for(router.watch(session), 1)
        self.assertTrue(session.closed)
        self.assertEqual(router.validate.await_count, 1)
        with self.assertRaises(Fault):
            session.check("server", "control", "{}")
