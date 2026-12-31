"""Exercise the optional LAN interface over TLS against a real managed site DB."""
import asyncio
import importlib.util
import json
import pathlib
import socket
import subprocess
import tempfile
import threading
import types
import unittest
from unittest.mock import AsyncMock

from aiohttp import ClientSession, Fingerprint, ServerFingerprintMismatch, WSMsgType

from biomerte import controller_lan
from biomerte.app import Application, initialize
from biomerte.controller_authority import ControllerAuthority
from biomerte.identity import fingerprint, generate, sign
from biomerte.managed_execution import ManagedExecution
from biomerte.service_daemon import AuthorityDaemon, Transport
from biomerte.store import Fault


class ControllerLanTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.files.cleanup)
        folder = pathlib.Path(cls.files.name)
        cls.key = str(folder / "caller.key")
        cls.public = generate(cls.key)
        cls.actor = fingerprint(cls.public)
        cls.cert, cls.tls_key = str(folder / "tls.pem"), str(folder / "tls.key")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                        "-days", "1", "-subj", "/CN=127.0.0.1", "-out", cls.cert,
                        "-keyout", cls.tls_key], check=True, capture_output=True)
        cls.transport_key = folder / "coordinator.key"
        cls.transport_key.write_text("x" * 40)

    async def asyncSetUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        identity = initialize(home.name, "local-controller")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.settings = dict(url=f"https://127.0.0.1:{port}", cert_file=self.cert, key_file=self.tls_key)
        self.config = dict(authority_kind="controller", service_id="site-controller", site=identity["site"],
                           authority_id=identity["node"], controller_aliases=[], operator_actors=[self.actor],
                           controller_read_lan=self.settings, coordinator_origin="https://coordinator.invalid",
                           coordinator_key_file=str(self.transport_key))
        self.binding = dict(service_id="site-controller", manifest_revision="fixture", worker_id="local",
                            worker_incarnation="local-1", boot_epoch="epoch-2", grant_token="private-grant-token")
        self.daemon = daemon = AuthorityDaemon.__new__(AuthorityDaemon)
        daemon.binding, daemon.config = self.binding, self.config
        daemon.app = Application(home.name, controller_runtime=self.config)
        for store in daemon.app.stores.values():
            self.addCleanup(store.close)
        daemon.authority = ControllerAuthority(daemon.app, self.config, self.binding)
        self.set_peer(True)
        daemon.execution = ManagedExecution(daemon)
        self.addAsyncCleanup(daemon.execution.close)
        daemon.execution.active_phase = True
        daemon.last_generation = 5
        daemon.transport = Transport(None, self.config)
        self.valid = dict(valid=True, boot_epoch="epoch-2", lease_ttl_s=60, grant_generation=5)
        daemon.transport.request = AsyncMock(return_value=self.valid)
        await daemon.transport.check_grant(self.binding)
        daemon.transport.request.reset_mock()
        daemon.publish = AsyncMock(side_effect=AssertionError("Snapshot reads cannot publish"))
        self.client = ClientSession()
        self.addAsyncCleanup(self.client.close)
        runner = await controller_lan.start(daemon)
        self.addAsyncCleanup(runner.cleanup)
        self.endpoint = daemon.app.controller_read_endpoint
        self.pin = Fingerprint(bytes.fromhex(self.endpoint["cert_sha256"]))

    def set_peer(self, enabled):
        self.daemon.app.stores["site"].execute(lambda tx: tx.put("peers", self.actor,
            dict(id=self.actor, key=self.public, enabled=enabled, scopes=[])))

    def envelope(self, operation="system.info", **changes):
        body = dict(site=self.config["site"], realm="site", operation=operation, arguments={}, id="signed-read")
        body.update(changes)
        return dict(body, auth=dict(actor=self.actor, signature=sign(self.key, body)))

    async def post(self, envelope):
        async with self.client.post(self.endpoint["url"], json=envelope, ssl=self.pin,
                                    allow_redirects=False) as response:
            self.assertEqual(response.headers.get("Cache-Control"), "no-store")
            return response.status, await response.json()

    async def test_machine_worker_uses_normal_fence_claim_result_and_revocation(self):
        app = self.daemon.app
        with tempfile.TemporaryDirectory() as directory:
            key = str(pathlib.Path(directory) / "machine.pem")
            public = generate(key)
            provider = "a" * 64
            scope = dict(provider=provider, contract="sensor.example:1", resource="robot")
            app.call("cap.define", dict(name="sensor.example", inputs={}, outputs={}), "define")
            app.call("cap.offer", scope, "offer")
            app.call("peer.bind_provider_key", dict(public_key=public, provider=provider,
                     resources=["robot"], contracts=["sensor.example:1"]), "enroll")
            url = self.endpoint["url"].removesuffix("/v1/call") + "/v1/provider"
            def envelope(op, args, rid):
                body = dict(site=self.config["site"], realm="site", operation=op, arguments=args, id=rid)
                return dict(body, auth=dict(actor=fingerprint(public), signature=sign(key, body)))
            async def send(signed):
                async with self.client.post(url, json=signed, ssl=self.pin) as response:
                    return response.status, await response.json()
            args = {"provider":provider}
            self.assertEqual((await send(self.envelope("provider.poll", arguments=args)))[0], 403)
            self.assertEqual((await send(envelope("system.info", {}, "outside")))[0], 403)
            self.assertEqual((await send(envelope("provider.poll", {"provider":"b"*64}, "other")))[0], 403)
            lease = app.call("cap.acquire", dict(task="test", contract=scope["contract"], resource="robot"), "acquire")
            status, first = await send(envelope("provider.poll", args, "poll-1"))
            self.assertEqual(status, 200)
            self.assertEqual(first["result"]["provider_worker_lan"]["url"], url)
            self.assertEqual(first["result"]["fences"][0]["id"], lease["id"])
            module_path = pathlib.Path(__file__).resolve().parents[1] / "providers/robot-vision/worker_transport.py"
            spec = importlib.util.spec_from_file_location("fixture_worker_transport", module_path)
            transport = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(transport)
            pathlib.Path(directory, "provider").mkdir()
            identity = (self.config["site"], fingerprint(public), key)
            relayed = []
            def relay(node, operation, arguments, rid, captured):
                self.assertEqual((provider, identity), (node, captured))
                relayed.append((operation, rid))
                return self.daemon.authority.call(envelope(operation, arguments, rid), False)
            gateway = types.SimpleNamespace(machine_identity=lambda node:identity, invoke_machine=relay)
            cfg = dict(site=self.config["site"], provider=provider, state=directory)
            worker = transport.WorkerTransport(gateway, cfg)
            worker.observe(first["result"])
            restored = transport.WorkerTransport(gateway, cfg)
            live = await asyncio.to_thread(restored.call, "provider.poll", args, "client-read")
            self.assertEqual(live["fences"][0]["id"], lease["id"])
            self.assertEqual(relayed, [])
            restored.observe(dict(provider_worker_lan={"url":url, "cert_sha256":"00"*32}))
            await asyncio.to_thread(restored.call, "provider.poll", args, "same-signed-id")
            self.assertEqual(relayed, [("provider.poll","same-signed-id")])
            generation = lease["generation"]
            fence = envelope("cap.fenced", dict(args, lease=lease["id"], generation=generation), "fence")
            self.daemon.execution.wait_for = AsyncMock(return_value=False)
            status, pending = await send(fence)
            self.assertEqual((status, pending["durability"], pending["request_id"]), (202, "durability_pending", "fence"))
            async def acknowledge(sequence):
                self.daemon.execution.published = max(self.daemon.execution.published, sequence)
                return True
            self.daemon.execution.wait_for = acknowledge
            self.assertEqual((await send(fence))[0], 200)
            app.call("cap.invoke", dict(lease=lease["id"], inputs={}, operation="observation"), "issue")
            status, poll = await send(envelope("provider.poll", args, "poll-2"))
            self.assertEqual(poll["result"]["actions"][0]["id"], "observation")
            claim = envelope("provider.claim", dict(args, operation="observation", generation=generation), "claim")
            status, claimed = await send(claim)
            self.assertEqual((status, claimed["result"]["state"]), (200, "claimed"))
            result = envelope("provider.result", dict(args, operation="observation", generation=generation,
                              result={}, state="succeeded"), "finish")
            self.assertEqual((await send(result))[0], 200)
            app.call("peer.revoke_provider_key", {"actor":fingerprint(public)}, "revoke")
            self.assertEqual((await send(envelope("provider.poll", args, "poll-3")))[0], 403)

    async def test_certificate_discovery_snapshot_admission_and_local_peer_revocation(self):
        signed = self.envelope()
        status, value = await self.post(signed)
        self.assertEqual(status, 200)
        self.assertEqual(value["freshness"], "current")
        self.assertEqual(value["result"]["controller_read_lan"], self.endpoint)
        self.assertEqual(value["fence"], {"boot_epoch": "epoch-2", "grant_generation": 5})
        status, aggregate = await self.post(self.envelope("system.status"))
        self.assertEqual(status, 200)
        self.assertEqual(aggregate["result"]["controller"]["controller_read_lan"], self.endpoint)
        self.assertNotIn(self.binding["grant_token"], json.dumps(aggregate))
        with self.assertRaises(ServerFingerprintMismatch):
            await self.client.post(self.endpoint["url"], json=signed, ssl=Fingerprint(bytes(32)))
        unsigned = {k:v for k,v in signed.items() if k != "auth"}
        for bad in (unsigned, dict(signed, id="tampered"), self.envelope(realm="local"),
                    self.envelope(controller="foreign"), self.envelope("knowledge.put"),
                    self.envelope("provider.poll"), self.envelope("stream.attach")):
            with self.subTest(operation=bad["operation"], realm=bad["realm"]):
                status, reply = await self.post(bad)
                self.assertIn(status, (400, 403))
                self.assertNotIn("result", reply)
        self.daemon.transport.grants.clear()
        self.assertEqual((await self.post(signed))[1]["freshness"], "degraded_snapshot")
        self.set_peer(False)
        self.assertEqual((await self.post(signed))[0], 403)
        self.daemon.transport.request.assert_not_awaited()
        self.daemon.publish.assert_not_awaited()

    async def test_coordinator_denial_revalidation_push_and_preparation(self):
        signed = self.envelope()
        self.daemon.execution.active_phase = False
        self.daemon.phase = AsyncMock(return_value={"phase": "prepared"})
        self.assertEqual((await self.post(signed))[0], 503)
        self.daemon.execution.active_phase = True
        self.daemon.transport.request.return_value = dict(valid=False, reason="stale_or_revoked_grant",
                                                         boot_epoch="epoch-2")
        with self.assertRaises(Fault):
            await self.daemon.transport.check_grant(self.binding, refresh=True)
        self.assertEqual((await self.post(signed))[0], 503)
        self.daemon.transport.request.return_value = self.valid
        await self.daemon.transport.check_grant(self.binding, refresh=True)
        self.assertEqual((await self.post(signed))[0], 200)
        self.daemon.transport.revoke(self.binding)
        self.assertEqual((await self.post(signed))[0], 503)

    async def test_tls_read_shares_cloud_socket_admission(self):
        self.config["admission_band_limits"] = {"diagnostic": 1}
        entered, proceed = threading.Event(), threading.Event()
        original = self.daemon.authority.call
        def slow(envelope, preparing):
            entered.set()
            proceed.wait(4)
            return original(envelope, preparing)
        self.daemon.authority.call = slow
        messages, replies = asyncio.Queue(), asyncio.Queue()
        class Socket:
            closed = False
            async def __aiter__(self):
                while (value := await messages.get()) is not None:
                    yield types.SimpleNamespace(type=WSMsgType.TEXT, data=json.dumps(value))
            async def send_json(self, value):
                await replies.put(value)
        cloud = asyncio.create_task(self.daemon.serve_controller_socket(Socket()))
        signed = self.envelope()
        try:
            await messages.put(dict(type="call", id="cloud", binding=self.binding, envelope=signed))
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            code, busy = await self.post(signed)
            self.assertEqual((code, busy["band"]), (429, "diagnostic"))
            proceed.set()
            self.assertEqual((await asyncio.wait_for(replies.get(), 2))["status"], 200)
        finally:
            proceed.set()
            await messages.put(None)
            await cloud
        self.assertEqual((await self.post(signed))[0], 200)

    async def test_disabled_and_invalid_configuration(self):
        self.assertIsNone(controller_lan.listener({}))
        for settings in (dict(self.settings, url="http://127.0.0.1:8873"),
                         dict(self.settings, url="https://0.0.0.0:8873"),
                         dict(self.settings, url="https://8.8.8.8:8873"),
                         dict(self.settings, bind="8.8.8.8"),
                         dict(self.settings, key_file="")):
            with self.assertRaises(ValueError):
                controller_lan.listener(dict(self.config, controller_read_lan=settings))
