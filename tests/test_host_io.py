import io
import json
from pathlib import Path
import socket
import struct
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from biomerte.host_io import AnchorHub, HostIO, make_server
from biomerte.host_io_client import ClockBounds, HostIOClient, read_exact


class ClockTests(unittest.TestCase):
    def setUp(self):
        self.now = [100.]
        self.bound = ClockBounds("boot-a", 900., 900.02, 100.,
                                 clock=lambda: self.now[0], host_id="registered-host")

    def test_vm_epoch_bounds_and_preserved_source(self):
        low, high = self.bound.age(999.8, "boot-a")
        self.assertAlmostEqual(low, .2)
        self.assertAlmostEqual(high, .22)
        source = {"capture_host_monotonic_interval_s": [999.7, 999.8],
                  "lidar": {"received_monotonic": 999.75},
                  "sensor_packet": {"capture_monotonic_us": 4567},
                  "receive_decode_timestamp": "2026-11-19T22:00:00Z"}
        result = self.bound.metadata(source, "boot-a")
        self.assertEqual(source["lidar"]["received_monotonic"], 999.75)
        self.assertAlmostEqual(result["lidar"]["received_monotonic"], 99.73)
        self.assertEqual(result["sensor_packet"], source["sensor_packet"])
        self.assertEqual(result["receive_decode_timestamp"], source["receive_decode_timestamp"])
        self.assertEqual(result["_host_io_clock"]["source_fields"]["lidar.received_monotonic"], 999.75)
        interval = result["capture_host_monotonic_interval_s"]
        self.assertAlmostEqual(interval[0], 99.68)
        self.assertAlmostEqual(interval[1], 99.8)

    def test_reboot_expiry_uncertainty_and_wall_skew_fail_closed(self):
        with self.assertRaises(ValueError):
            self.bound.age(999., "boot-b")
        self.now[0] = 111.
        self.assertFalse(self.bound.valid)
        with self.assertRaises(ValueError):
            self.bound.age(999.)
        self.assertFalse(ClockBounds("a", 0., .3, 0., clock=lambda: 0.).valid)
        self.assertFalse(ClockBounds("a", 0., .01, 0., clock=lambda: 0.,
                                    wall_offset_low=2., wall_offset_high=2.01).valid)

    def test_partial_reads_are_assembled_and_truncation_rejected(self):
        class Partial(io.BytesIO):
            def read(self, n=-1):
                return super().read(min(n, 2))
        self.assertEqual(read_exact(Partial(b"abcdef"), 6), b"abcdef")
        with self.assertRaises(EOFError):
            read_exact(Partial(b"abc"), 4)


class Routes:
    def __init__(self, path):
        self.rows = {"camera": {"device_id": "camera", "host": "192.168.50.4",
                                "revision": 4, "identity": {"mac": "aa:bb:cc:dd:ee:ff"}}}
    def list(self):
        return list(self.rows.values())
    def get(self, device_id):
        return self.rows.get(device_id)
    def observe(self, device_id, host, identity):
        row = self.rows.get(device_id)
        if row and any(key in row["identity"] and row["identity"][key] != value
                       for key, value in identity.items()):
            raise ValueError("identity changed")
        value = dict(device_id=device_id, host=host, revision=(row["revision"] + 1) if row else 1,
                     identity=dict(identity))
        self.rows[device_id] = value
        return value


class RouteModule:
    DeviceRoutes = Routes
    @staticmethod
    def refresh_neighbors(registry, neighbors):
        return []
    @staticmethod
    def provision_routes(registry, config):
        return []


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.token = self.path / "token"
        self.token.write_text("test-only-credential-" * 4)
        self.token.chmod(0o600)
        (self.path / "routes.sqlite3").touch()
        self.settings = dict(host_id="registered-host", token_file=str(self.token),
                             device_routes=str(self.path / "routes.sqlite3"),
                             vision_directory=str(self.path), listen="127.0.0.1", port=0)
        self.backend = HostIO(self.settings, routes_module=RouteModule,
                              neighbors=lambda: [], clock_id="registered-host:boot-one")
        self.server = make_server(self.settings, self.backend)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:" + str(self.server.server_port)
        self.client = HostIOClient(dict(url=self.url, token_file=str(self.token),
                                       allow_local_http=True, host_id="registered-host"))

    def test_local_map_page_is_read_only_scoped_and_bounded(self):
        page = {"world_id": "bedroom.default", "map_id": "local-001", "revision": 24,
                "cursor": "24/1000"}
        with patch.object(self.backend, "_rover_vision_query", return_value={"complete": True}) as query:
            self.assertEqual(self.client.local_map(page), {"complete": True})
            query.assert_called_once_with("robot.map.obstacles", {**page, "limit": 1000})
            for changes in (
                {"limit": 25000}, {"operation": "robot.motion.command"}, {"robot_id": "spider"},
                {"socket": "/tmp/other.sock"}, {"map_id": "../x"}, {"world_id": ""},
                {"revision": True}, {"revision": -1}, {"revision": 1 << 63},
                {"cursor": "25/0"}, {"cursor": "24/-1"}, {"cursor": "24/0/1"},
                {"cursor": "24/٢"}, {"cursor": "24/9223372036854775808"},
            ):
                with self.subTest(changes=changes), self.assertRaises(HTTPError):
                    self.client.local_map({**page, **changes})
            for missing in ("world_id", "map_id"):
                with self.assertRaises(HTTPError):
                    self.client.local_map({key: value for key, value in page.items() if key != missing})
            query.assert_called_once()
        # The host's configured state must also belong to the driving rover.
        (self.path / "provider-manifest.json").write_text(json.dumps({"robot_id": "spider"}))
        with self.assertRaises(HTTPError):
            self.client.local_map(page)

    def test_gimbal_client_is_bound_to_named_rover_operations_and_host_effects(self):
        calls = []
        def query(operation, inputs):
            calls.append((operation, inputs))
            return {"availability": "available", "gimbal": {"pan_deg": 4, "tilt_deg": 0, "scanning": False}}
        self.backend._rover_vision_query = query
        self.assertEqual(self.client.gimbal("status", {})["gimbal"]["pan_deg"], 4)
        with self.assertRaises(HTTPError):
            self.client.gimbal("scan", {"enabled": True})
        with self.assertRaises(HTTPError):
            self.client.gimbal("another.operation", {})
        self.backend.settings["enable_effects"] = True
        self.client.gimbal("set", {"pan_deg": 0, "tilt_deg": 0})
        self.assertEqual(calls, [("robot.gimbal.status", {}), ("robot.gimbal.set", {"pan_deg": 0, "tilt_deg": 0})])

    def test_scan_deadlines_and_receipt_correlation_across_transports(self):
        request_id = "0123456789abcdef" * 2
        cases = (
            ("scan", {"enabled": True, "request_id": request_id}, 18, 20),
            ("scan", {"enabled": False}, 18, 20),
            ("status", {"scan_request_id": request_id}, 6, 8),
            ("status", {}, 5, 1.25),
            ("set", {"pan_deg": 0, "tilt_deg": 0}, 5, 1.25),
        )
        self.client.timeout = 1.25
        self.backend.settings["enable_effects"] = True
        (self.path / "provider-manifest.json").write_text(json.dumps({"robot_id": "rover"}))
        for action, inputs, native_timeout, http_timeout in cases:
            operation = "robot.gimbal." + action
            with self.subTest(action=action, inputs=inputs):
                with patch.object(self.client, "_opener", wraps=self.client._opener) as opener, \
                     patch.object(self.backend, "_rover_vision_query", return_value={"ok": True}) as query:
                    self.assertEqual(self.client.gimbal(action, inputs), {"ok": True})
                    self.assertEqual(opener.call_args.kwargs["timeout"], http_timeout)
                    query.assert_called_once_with(operation, inputs)
                with patch("biomerte.host_io.socket.socket") as socket_factory, \
                     patch("biomerte.host_io.http.client.HTTPConnection") as connection:
                    response = connection.return_value.getresponse.return_value.__enter__.return_value
                    response.status, response.read.return_value = 200, b'{"ok":true}'
                    self.assertEqual(self.backend.gimbal(action, inputs), {"ok": True})
                    socket_factory.return_value.__enter__.return_value.settimeout.assert_called_once_with(native_timeout)
                    body = json.loads(connection.return_value.request.call_args.args[2])
                    self.assertEqual(body, {"operation": operation, "inputs": inputs})
        self.backend.settings["enable_effects"] = False
        with patch.object(self.backend, "_rover_vision_query", return_value={"ok": True}) as query:
            self.client.gimbal("status", {"scan_request_id": request_id})
            with self.assertRaises(HTTPError) as error:
                self.client.gimbal("scan", {"enabled": True, "request_id": request_id})
            self.assertEqual(error.exception.code, 403)
            query.assert_called_once_with("robot.gimbal.status", {"scan_request_id": request_id})
        self.backend.settings["enable_effects"] = True
        for action, inputs in (("status", {"scan_request_id": request_id.upper()}),
                               ("status", {"request_id": request_id}),
                               ("scan", {"enabled": 1, "request_id": request_id}),
                               ("scan", {"enabled": True, "request_id": None})):
            with self.subTest(action=action, invalid=inputs), self.assertRaises(HTTPError) as error:
                self.client._call("rover.gimbal", action=action, inputs=inputs)
            self.assertEqual(error.exception.code, 400)

    def tearDown(self):
        self.backend.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def test_authenticated_route_clock_and_dynamic_resolution(self):
        bounds = self.client.clock()
        self.assertTrue(bounds.valid)
        self.assertEqual(bounds.host_id, "registered-host")
        self.assertEqual(bounds.clock_id, "registered-host:boot-one")
        self.assertEqual(self.client.origin("http://old.invalid:80/path", "camera"),
                         "http://192.168.50.4:80/path")
        self.backend.routes.rows["camera"]["host"] = "192.168.50.9"
        self.assertEqual(self.client.route("camera")["host"], "192.168.50.9")
        with self.assertRaises(OSError):
            self.client.origin("http://old.invalid", "unknown")

    def test_auth_effect_gate_host_binding_and_endpoint_allowlist(self):
        with self.assertRaises(HTTPError) as error:
            urlopen(self.url + "/v1/host-io/anchors", timeout=2)
        self.assertEqual(error.exception.code, 401)
        with self.assertRaises(HTTPError) as error:
            self.client.observe_anchor("aa:bb:cc:dd:ee:ff", "192.168.50.7")
        self.assertEqual(error.exception.code, 403)
        with self.assertRaises(HTTPError) as error:
            self.client._call("shell", argv=["false"])
        self.assertEqual(error.exception.code, 400)
        wrong = HostIOClient(dict(url=self.url, token_file=str(self.token),
                                 allow_local_http=True, host_id="wrong-host"))
        with self.assertRaises(ValueError):
            wrong.clock()

    def test_named_observation_stream_checks_robot_and_omits_camera_payload(self):
        directory = self.path / "spider"
        directory.mkdir()
        (directory / "provider-manifest.json").write_text(json.dumps({"robot_id": "spider"}))
        self.settings["robot_vision_directories"] = {"spider": str(directory)}
        self.backend.settings["robot_vision_directories"] = self.settings["robot_vision_directories"]
        capture = time.monotonic()
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(directory / "vision.sock"))
            sock.listen(1)
            def serve():
                peer, _ = sock.accept()
                with peer, peer.makefile("rb") as requests:
                    while requests.readline().strip():
                        pass
                    peer.sendall(b"HTTP/1.0 200 OK\r\nContent-Type: application/octet-stream\r\n\r\n")
                    for robot in ("rover", "spider"):
                        raw = json.dumps(dict(robot_id=robot,
                            capture_host_monotonic_interval_s=[capture, capture])).encode()
                        peer.sendall(struct.pack("!II", len(raw)+8, len(raw)) + raw + b"JPEG")
            worker = threading.Thread(target=serve, daemon=True)
            worker.start()
            stream = self.client.vision_frames(observation_robot="spider")
            try:
                meta, image = next(stream)
            finally:
                stream.close()
            worker.join(2)
        self.assertEqual(meta["robot_id"], "spider")
        self.assertTrue(meta["image_available"])
        self.assertEqual(image, b"")
        self.assertIn("_host_io_clock", meta)
        with self.assertRaises(HTTPError) as error:
            next(self.client.vision_frames(observation_robot="unregistered"))
        self.assertEqual(error.exception.code, 404)

    def test_every_reply_pins_host_and_invalidates_old_boot_bounds(self):
        bounds = self.client.clock()
        self.backend.host_id = "other-host"
        with self.assertRaises(ValueError):
            self.client.list_routes()
        self.backend.host_id = "registered-host"
        self.backend.clock_id = "registered-host:boot-two"
        self.client.list_routes()
        self.assertFalse(bounds.valid)
        fresh = self.client.clock()
        self.assertEqual(fresh.clock_id, "registered-host:boot-two")
        self.assertTrue(fresh.valid)

    def test_redirects_do_not_forward_credentials(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        destination = self.url + "/v1/host-io/call"
        class Redirect(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_POST(self):
                self.send_response(302)
                self.send_header("Location", destination)
                self.send_header("Content-Length", "0")
                self.end_headers()
        redirect = ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
        worker = threading.Thread(target=redirect.serve_forever, daemon=True)
        worker.start()
        try:
            client = HostIOClient(dict(url="http://127.0.0.1:" + str(redirect.server_port),
                token_file=str(self.token), allow_local_http=True, host_id="registered-host"))
            with self.assertRaises(HTTPError) as error:
                client.clock()
            self.assertEqual(error.exception.code, 302)
        finally:
            redirect.shutdown()
            redirect.server_close()
            worker.join(timeout=2)

    def test_provisioning_has_separate_truthful_health_gate(self):
        self.backend.settings.update(route_refresh_interval_s=5,
                                     device_provisioning={"camera": "/fixture-only.json"})
        health = self.client.health()
        self.assertTrue(health["provisioning_active"])
        self.assertTrue(health["effects_active"])
        self.assertFalse(health["device_commands_active"])
        self.assertFalse(health["anchors_active"])

    def test_anchor_candidates_retain_native_station_variants(self):
        self.backend.neighbors = lambda: [
            ("192.168.50.10", "a2:bb:cc:dd:ee:10"),
            ("192.168.50.11", "a2:bb:cc:dd:ee:f"),
            ("192.168.50.12", "a0:bb:cc:dd:ee:10"),
            ("192.168.50.13", "a2:bb:cc:dd:ee:11")]
        self.assertEqual(self.client.candidates("a2:bb:cc:dd:ee:10"),
                         ["192.168.50.10", "192.168.50.11", "192.168.50.12"])
        self.backend.settings["enable_effects"] = True
        row = self.client.observe_anchor("a2:bb:cc:dd:ee:10", "192.168.50.10")
        self.assertEqual(row["identity"], {"kind": "ftm_anchor", "bssid": "a2:bb:cc:dd:ee:10"})

    def test_existing_survey_protocol_is_forwarded_with_same_request_id(self):
        path = self.path / "survey-pose.sock"
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(path))
            sock.listen(1)
            seen = []
            def serve():
                peer, _ = sock.accept()
                with peer, peer.makefile("rb") as source:
                    body = json.loads(source.readline(2048))
                    seen.append(body)
                    peer.sendall(json.dumps(dict(ok=True, reset_id=body["request_id"])).encode() + b"\n")
            worker = threading.Thread(target=serve, daemon=True)
            worker.start()
            self.backend.settings["enable_effects"] = True
            request_id = "12345678-1234-1234-1234-123456789abc"
            result = self.client.survey_zero("world-one", request_id)
            worker.join(timeout=2)
            self.assertEqual(result["reset_id"], request_id)
            self.assertEqual(seen, [dict(type="request", world_id="world-one", request_id=request_id)])

    def test_native_vision_metadata_jpeg_and_clock_are_preserved(self):
        path = self.path / "vision.sock"
        metadata = dict(sensor_tick=True, capture_host_monotonic_interval_s=[
                        time.monotonic() - .1, time.monotonic() - .09],
                        sensor_packet={"capture_monotonic_us": 1234})
        import struct
        encoded = json.dumps(metadata).encode()
        jpeg = b"\xff\xd8fixture\xff\xd9"
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(path))
            sock.listen(1)
            def serve():
                peer, _ = sock.accept()
                with peer:
                    request = b""
                    while b"\r\n\r\n" not in request:
                        request += peer.recv(1024)
                    peer.sendall(b"HTTP/1.0 200 OK\r\nContent-Type: application/octet-stream\r\n\r\n")
                    peer.sendall(struct.pack("!II", 4+len(encoded)+len(jpeg), len(encoded)) + encoded + jpeg)
            worker = threading.Thread(target=serve, daemon=True)
            worker.start()
            stream = self.client.vision_frames()
            value, image = next(stream)
            stream.close()
            worker.join(timeout=2)
            self.assertEqual(image, jpeg)
            self.assertEqual(value["sensor_packet"], metadata["sensor_packet"])
            self.assertEqual(value["_host_io_clock"]["source_fields"][
                "capture_host_monotonic_interval_s"], metadata["capture_host_monotonic_interval_s"])


class UDPTests(unittest.TestCase):
    def test_host_endpoint_keeps_peer_and_rejects_unauthorized_destinations(self):
        hub = AnchorHub(dict(listen="127.0.0.1", port=0), "boot-native")
        hub.start()
        try:
            port = hub.sock.getsockname()[1]
            # Runtime config uses a fixed port. Test assigns the ephemeral bound port.
            hub.settings["port"] = port
            with hub.subscribe() as inbox, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as peer:
                peer.bind(("127.0.0.1", 0))
                peer.sendto(b"packet fragment", ("127.0.0.1", port))
                row = inbox.get(timeout=2)
                import base64
                self.assertEqual(base64.b64decode(row["payload"]), b"packet fragment")
                self.assertEqual(row["peer"], list(peer.getsockname()))
                self.assertEqual(row["clock_id"], "boot-native")
            record = dict(schema="rover.tof.responder/1", bssid="aa:bb:cc:dd:ee:ff",
                          ssid="C3-TOF-test", channel=6, ftm_responder=True)
            with self.assertRaises(ValueError):
                hub.send(record, "192.0.2.99", port)
            with self.assertRaises(ValueError):
                hub.send(dict(record, command="other"), "127.0.0.1", port)
        finally:
            hub.close()

if __name__ == "__main__":
    unittest.main()
