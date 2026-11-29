import asyncio
import importlib.util
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from biomerte.app import Application, initialize
from biomerte.controller_authority import ControllerAuthority
from biomerte.controller_stream_lifecycle import StreamPublisher, stream_publishers
from biomerte.service_daemon import AuthorityDaemon
from biomerte.store import uid
from tests.test_controller_daemon import B


class ControllerStreamPublicationTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(importlib.util.find_spec("websockets"), "WebSocket router transport unavailable")
    async def test_real_publisher_and_router_exchange_initial_state_and_revocation(self):
        from aiohttp import ClientSession
        from websockets.asyncio.server import serve
        from biomerte.stream_router import Router
        key, node, sid = "key" * 16, "a" * 64, "1" * 32
        router = Router({node: key}, {})
        seen = asyncio.Queue()
        async def observe(authority, record):
            self.assertEqual(node, authority)
            await seen.put(record)
        router.lifecycle.apply = observe
        router.sessions[sid] = SimpleNamespace(grant={"authority": node}, lifecycle_push=True, closed=False)

        async def connection(ws):
            await router.attach(ws, ws.request.path, ws.request.headers["Authorization"])

        async with serve(connection, "127.0.0.1", 0) as server, ClientSession() as client:
            daemon = SimpleNamespace(session=client, binding=B, transport=SimpleNamespace(validate=AsyncMock()))
            origin = "ws://127.0.0.1:%d" % server.sockets[0].getsockname()[1]
            publisher = StreamPublisher(daemon, node, key, origin)
            opened = dict(type="state", session=sid, generation=1, epoch="2" * 32,
                          expires_at=time.time() + 60, consumers=["reader"])
            publisher.published({(node, sid): opened})
            running = asyncio.create_task(publisher.run_once())
            try:
                self.assertEqual(await asyncio.wait_for(seen.get(), 2), opened)
                self.assertTrue(publisher.attached)
                publisher.published({})
                self.assertEqual(await asyncio.wait_for(seen.get(), 2), dict(type="closed", session=sid))
            finally:
                running.cancel()
                await asyncio.gather(running, return_exceptions=True)
            self.assertFalse(publisher.attached)

    async def test_watcher_receives_only_durably_published_changes(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        node = initialize(directory.name, "stream-lifecycle")
        config = dict(authority_kind="controller", service_id=B["service_id"],
                      authority_id=node["node"], site=node["site"], controller_aliases=[])
        app = Application(directory.name, controller_runtime=config)
        app.config.update(stream_router_secret="s" * 64, stream_gateway_url="wss://gateway")
        authority = ControllerAuthority(app, config, B)
        daemon = AuthorityDaemon.__new__(AuthorityDaemon)
        daemon.app, daemon.authority, daemon.config, daemon.binding = app, authority, config, B
        daemon.transport = SimpleNamespace(validate=AsyncMock())
        daemon.confirmed_controller_publication = None
        daemon.controller_publication_refresh_at = 0
        authority.stream_publishers = stream_publishers(daemon)
        publisher = authority.stream_publishers[app.node]
        self.assertIsInstance(publisher, StreamPublisher)

        def call(op, **args):
            return app.call(op, args, uid())

        call("cap.define", name="duplex", inputs={}, outputs={})
        call("cap.offer", provider="test", contract="duplex:1", resource="test-socket",
             configuration={"lease_class": "persistent", "stream": {"enabled": True,
                            "lanes": ["data"], "direction": "bidirectional"}})
        lease = call("cap.acquire", task="first", contract="duplex:1", resource="test-socket")
        call("cap.fenced", provider="test", lease=lease["id"], generation=lease["generation"])
        grant = call("stream.open", lease=lease["id"])
        sid = grant["id"]
        failed = False

        async def settle(instance):
            instance.authority.snapshot()
            if failed:
                raise OSError("witness unavailable")
            return {"checkpoint": "confirmed"}

        sent = asyncio.Queue()
        sender = asyncio.create_task(publisher.send_changes(SimpleNamespace(send_json=sent.put), {sid}))
        try:
            with patch("biomerte.controller_checkpoint.publish_controller", settle):
                await daemon.publish()
                opened = await asyncio.wait_for(sent.get(), 1)
                self.assertEqual((opened["type"], opened["consumers"]), ("state", [lease["id"]]))
                publisher.attached = True
                self.assertEqual(authority.inspect(sid)["lifecycle_push"], "biomerte.stream-lifecycle/1")
                self.assertNotIn("lifecycle_push", call("stream.inspect", session=sid))
                call("stream.revoke", session=sid)
                failed = True
                with self.assertRaises(OSError):
                    await daemon.publish()
                await asyncio.sleep(0)
                self.assertTrue(sent.empty())
                failed = False
                await daemon.publish()
                self.assertEqual(await asyncio.wait_for(sent.get(), 1), {"type": "closed", "session": sid})
                await daemon.publish()
                await asyncio.sleep(0)
                self.assertTrue(sent.empty())
                self.assertEqual(2, daemon.transport.validate.await_count)
        finally:
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)
