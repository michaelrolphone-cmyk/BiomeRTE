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
    async def test_scoped_publisher_lifetime_follows_registered_owner_socket(self):
        import json
        from aiohttp import WSMsgType
        started, stopped = asyncio.Event(), asyncio.Event()
        async def run():
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()
        publisher = SimpleNamespace(run=AsyncMock(side_effect=run))
        daemon = AuthorityDaemon.__new__(AuthorityDaemon)
        daemon.authority = SimpleNamespace(stream_publishers={"relay":publisher})
        daemon.reply_to_authority_request = AsyncMock()
        class Socket:
            async def __aiter__(self):
                for message in ({"type":"registered"}, {"type":"registered"}, {"type":"inspect"}):
                    yield SimpleNamespace(type=WSMsgType.TEXT, data=json.dumps(message))
                    await asyncio.wait_for(started.wait(), 1)
        ws = Socket()
        await daemon.serve_scoped_socket(ws)
        self.assertTrue(stopped.is_set())
        publisher.run.assert_awaited_once()
        daemon.reply_to_authority_request.assert_awaited_once_with(ws, {"type":"inspect"})

    async def test_physical_relay_publishes_only_its_confirmed_fence_and_subscriptions(self):
        from biomerte.service_authority import ScopedAuthority
        with tempfile.TemporaryDirectory() as directory:
            identity = initialize(directory, "relay-lifecycle")
            app = Application(directory)
            self.addCleanup(lambda: [store.close() for store in app.stores.values()])
            app.config.update(stream_router_secret="test-relay-"*8, stream_gateway_url="wss://router.test")
            config = dict(site=app.site, authority_id=identity["node"], service_id=B["service_id"],
                          resources=["relay.board"], contracts=["device.outputs.stream:1"], providers=["relay"])
            authority = ScopedAuthority(app, config, B)
            daemon = AuthorityDaemon.__new__(AuthorityDaemon)
            daemon.app, daemon.config, daemon.authority, daemon.binding = app, config, authority, B
            daemon.confirmed_scoped_publication = None
            authority.stream_publishers = stream_publishers(daemon)
            publisher = authority.stream_publishers[app.node]
            daemon.helper = AsyncMock(return_value={"witness":"confirmed"})
            def call(operation, **args):
                return app.call(operation, args, uid())
            call("cap.define", name="device.outputs.stream", inputs={}, outputs={})
            def open_board(resource, task, offer=False):
                scope = {"contract":"device.outputs.stream:1", "resource":resource}
                if offer:
                    call("cap.offer", **scope, provider="relay", configuration={"lease_class":"persistent",
                        "stream":{"enabled":True, "lanes":["control"], "direction":"bidirectional"}})
                lease = call("cap.acquire", **scope, task=task)
                if lease["state"] == "fencing":
                    call("cap.fenced", provider="relay", lease=lease["id"], generation=lease["generation"])
                return lease["id"], call("stream.open", lease=lease["id"])["id"]
            first, sid = open_board("relay.board", "driver", True)
            second, shared = open_board("relay.board", "other-driver")
            self.assertEqual(sid, shared)
            _, outside = open_board("another.board", "external", True)
            await daemon.publish()
            self.assertNotIn((app.node, outside), publisher.states)
            self.assertEqual(set(publisher.states[(app.node, sid)]["consumers"]), {first, second})
            self.assertNotIn("lifecycle_push", authority.inspect(sid))
            publisher.attached = True
            self.assertEqual(authority.inspect(sid)["lifecycle_push"], "biomerte.stream-lifecycle/1")
            self.assertNotIn("lifecycle_push", call("stream.inspect", session=sid))
            call("cap.release", lease=first)
            daemon.helper.side_effect = OSError("replica unavailable")
            with self.assertRaises(OSError):
                await daemon.publish()
            self.assertEqual(set(publisher.states[(app.node, sid)]["consumers"]), {first, second})
            daemon.helper.side_effect = None
            await daemon.publish()
            self.assertEqual(publisher.states[(app.node, sid)]["consumers"], [second])
            call("cap.release", lease=second)
            await daemon.publish()
            self.assertNotIn((app.node, sid), publisher.states)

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
