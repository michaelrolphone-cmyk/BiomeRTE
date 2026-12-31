"""The placement watchdog must still receive real grants during a resolver interruption."""
import http.server
import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from biomerte.docker_services import CoordinatorClient


class HeartbeatConnectionTests(unittest.TestCase):
    def setUp(self):
        self.received = []
        test = self

        class Witness(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                test.received.append((self.client_address, self.path, body))
                if body.get("disconnect"):
                    self.close_connection = True
                    return
                raw = json.dumps({"round": body["round"]}).encode()
                self.send_response(200)
                if body.get("close"):
                    self.send_header("Connection", "close")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        key = Path(directory.name) / "credential"
        key.write_text("f" * 32)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Witness)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.client = CoordinatorClient("http://placement.test:%d/edge" % server.server_port,
                                        str(key), allow_http_for_testing=True)
        self.addCleanup(self.client.close)
        self.dns_up = True
        self.queries = []
        native_resolve = socket.getaddrinfo

        def resolve(host, *args, **kwargs):
            if host == "placement.test":
                self.queries.append(host)
                if not self.dns_up:
                    raise socket.gaierror(socket.EAI_AGAIN, "resolver temporarily unavailable")
                host = "127.0.0.1"
            return native_resolve(host, *args, **kwargs)

        for operation in (patch("biomerte.docker_services.getproxies", return_value={}),
                          patch.object(socket, "getaddrinfo", side_effect=resolve)):
            operation.start()
            self.addCleanup(operation.stop)

    def test_renewal_uses_live_socket_then_authenticated_peer_after_server_close(self):
        self.assertEqual({"round": 1}, self.client.call("heartbeat", {"round": 1}))
        self.dns_up = False
        self.assertEqual({"round": 2}, self.client.call("heartbeat", {"round": 2, "close": True}))
        self.assertEqual(1, len(self.queries))
        self.assertEqual({"round": 3}, self.client.call("heartbeat", {"round": 3}))
        self.assertEqual(2, len(self.queries))
        self.assertEqual(self.received[0][0], self.received[1][0])
        self.assertNotEqual(self.received[1][0], self.received[2][0])
        self.assertTrue(all(row[1] == "/edge/api/service-coordinator/heartbeat" for row in self.received))

    def test_lost_reply_is_not_replayed_and_expired_peer_is_not_reused(self):
        self.client.call("heartbeat", {"round": 1})
        with self.assertRaises(ConnectionError):
            self.client.call("heartbeat", {"round": 2, "disconnect": True})
        self.assertEqual([1, 2], [body["round"] for _, _, body in self.received])
        self.dns_up = False
        with patch("biomerte.docker_services.time.monotonic", return_value=time.monotonic() + 120):
            with self.assertRaises(socket.gaierror):
                self.client.call("heartbeat", {"round": 3})
        self.assertEqual(2, len(self.received))

    def test_dns_fallback_keeps_tls_identity_and_proxy_credentials_inside_their_scope(self):
        client = CoordinatorClient("https://placement.test:9443", self.client.key_file)
        direct = client._heartbeat_connection()
        self.assertEqual("placement.test", direct.host)
        self.assertTrue(direct._context.check_hostname)
        with patch("biomerte.docker_services.getproxies",
                   return_value={"https": "http://user:password@proxy.test:8080"}), \
                patch("biomerte.docker_services.proxy_bypass", return_value=False):
            conn = client._heartbeat_connection()
        self.assertEqual(("proxy.test", 8080), (conn.host, conn.port))
        self.assertEqual(("placement.test", 9443), (conn._tunnel_host, conn._tunnel_port))
        self.assertIn("Proxy-Authorization", conn._tunnel_headers)
        self.assertNotIn("Authorization", conn._tunnel_headers)
        self.assertTrue(conn._context.check_hostname)
        client.last_peer = (("placement.test", 9443), "127.0.0.1", time.monotonic() + 60)
        with patch("socket.create_connection", side_effect=socket.gaierror) as create:
            with self.assertRaises(socket.gaierror):
                client._dial_heartbeat(("proxy.test", 8080), 1, None)
            create.assert_called_once()
