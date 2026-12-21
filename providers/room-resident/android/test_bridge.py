"""Run with python3 -m unittest discover -s android. No device required."""
import http.client
import os
import socket
import shutil
import socketserver
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import bridge
import launch


class Echo(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def handle_body(self):
        self.server.participants.append(self.headers.get("X-Room-Participants"))
        self.server.requests.append((self.command, self.path, self.headers.get("X-Camera-Source"),
                                     self.rfile.read(int(self.headers.get("Content-Length", 0)))))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"delivered")

    do_GET = do_POST = do_PUT = handle_body


class PhoneTests(unittest.TestCase):
    token = "example-test-token"

    def test_no_public_ports_or_default_privilege(self):
        for mode in ("kvm", "tcg", "redroid"):
            command = launch.command(mode, "/dev/video42", "/test", "redroid-id" if mode == "redroid" else None)
            self.assertNotIn("--privileged", command)
            self.assertNotIn("-p", command)
            self.assertNotIn("--publish", command)
            self.assertEqual("/dev/kvm" in command, mode == "kvm")
            self.assertEqual("/dev/video42:/dev/video0" in command, mode != "redroid")
        android = launch.redroid_command()
        self.assertEqual(android[android.index("--network") + 1], "none")
        self.assertTrue(any(arg.startswith("redroid/redroid@sha256:") for arg in android))
        for node in ("binder", "hwbinder", "vndbinder"):
            self.assertIn(f"/dev/room-binderfs/{node}:/dev/{node}", android)

    def test_reject_invalid_token(self):
        self.assertTrue(any("PHONE_TOKEN" in p for p in launch.check("kvm", "/dev/video42", "bad; >&2")))

    def test_native_transport_via_unix_socket(self):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM):
                pass
        except PermissionError:
            self.skipTest("Unix sockets prohibited on this runner")
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "room.sock")
            with patch.object(bridge, "ENDPOINT", path):
                self.exercise(socketserver.ThreadingUnixStreamServer(path, launch.Relay))

    def test_native_transport_via_loopback(self):
        relay = socketserver.ThreadingTCPServer(("127.0.0.1", 0), launch.Relay)
        def tcp(conn):
            conn.sock = socket.create_connection(relay.server_address, conn.timeout)
        with patch.object(bridge.API, "connect", tcp):
            self.exercise(relay)

    def exercise(self, relay):
        with (ThreadingHTTPServer(("127.0.0.1", 0), Echo) as api,
              relay,
              ThreadingHTTPServer(("127.0.0.1", 0), bridge.PhoneAPI) as phone):
            api.requests = []
            api.participants = []
            relay.room_port = api.server_port
            phone.token, phone.camera = self.token, None
            for server in (api, relay, phone):
                threading.Thread(target=server.serve_forever, daemon=True).start()
                self.addCleanup(server.shutdown)
            def fetch(method, path, data=None, token=self.token, participants=None):
                c = http.client.HTTPConnection("127.0.0.1", phone.server_port, timeout=3)
                headers = {"Authorization": "Bearer " + token, "X-Camera-Source": "renderer"}
                if participants is not None:
                    headers["X-Room-Participants"] = participants
                c.request(method, path, data, headers)
                response = c.getresponse()
                response.read()
                c.close()
                return response.status

            self.assertEqual(fetch("GET", "/api/phone", token="bad"), 403)
            self.assertEqual(fetch("GET", "/api/image/../secret"), 404)
            self.assertEqual(fetch("PUT", "/api/screen.png", b"fake"), 404)
            self.assertEqual(fetch("GET", "/api/phone"), 200)
            self.assertEqual(fetch("PUT", "/api/capture/p1", b"image" * 70000, participants="1"), 200)
            self.assertEqual(fetch("POST", "/api/ack", b"{}", participants="1"), 200)
            self.assertEqual(fetch("GET", "/api/image/p1", participants="1"), 200)
            self.assertEqual(fetch("GET", "/api/phone", participants="0"), 200)
            self.assertEqual(fetch("GET", "/api/phone", participants="1"), 200)
            phone.camera = bridge.Camera(self.token)
            self.assertEqual(fetch("GET", "/api/camera.jpg"), 503)
            self.assertEqual(fetch("PUT", "/api/capture/p2", b"stale"), 503)
            self.assertEqual(api.participants, [None, None, None, None, None, "1"])
            self.assertEqual(api.requests[1], ("PUT", "/api/capture/p1", "renderer", b"image" * 70000))

    def test_truncated_screen_cannot_be_published(self):
        phone = bridge.Handset(self.token, "redroid")
        with (patch.object(phone, "adb", return_value=b"\x89PNG\r\n\x1a\n"),
              patch.object(bridge, "call") as publish, self.assertRaises(RuntimeError)):
            phone.screen()
        publish.assert_not_called()

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is unavailable")
    def test_portrait_to_landscape_yuyv(self):
        # Run the same FFmpeg input and pixel transforms, with memory as the sink.
        jpeg = subprocess.check_output([
            "ffmpeg", "-loglevel", "error", "-f", "lavfi",
            "-i", "color=black:s=360x640,drawbox=x=0:y=0:w=360:h=320:t=fill:c=white",
            "-frames:v", "1", "-threads", "1", "-f", "mjpeg", "-"])
        cmd = bridge.encoder()[:-2] + ["rawvideo", "pipe:1"]
        image = subprocess.check_output(cmd, input=jpeg * 3, timeout=10)
        self.assertEqual(len(image), 3 * 1280 * 720 * 2)
        self.assertGreater(image[160], 180)
        self.assertLess(image[2236], 60)


if __name__ == "__main__":
    unittest.main()
