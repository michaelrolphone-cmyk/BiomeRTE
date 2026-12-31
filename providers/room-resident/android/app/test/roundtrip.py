"""Real JVM transport, private HTTP relay and room service. No running phone required."""
import http.client
import json
from pathlib import Path
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
from unittest.mock import patch

android = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(android.parent), str(android)]
import bridge
import launch
import server


def run(root, classes):
    app = server.Resident(root)
    world = app.world
    with ExitStack() as stack:
        stack.callback(world.db.close)
        api = stack.enter_context(server.Server(app, 0))
        phone = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), bridge.PhoneAPI))
        phone.token, phone.camera = app.keys["phone"], None
        try:
            socket_path = str(root / "phone.sock")
            relay = stack.enter_context(socketserver.ThreadingUnixStreamServer(socket_path, launch.Relay))
            stack.enter_context(patch.object(bridge, "ENDPOINT", socket_path))
            mode = "Unix socket"
        except PermissionError:
            relay = stack.enter_context(socketserver.ThreadingTCPServer(("127.0.0.1", 0), launch.Relay))

            def connect(connection):
                connection.sock = socket.create_connection(relay.server_address, connection.timeout)

            stack.enter_context(patch.object(bridge.API, "connect", connect))
            mode = "loopback socket"
        relay.room_port = api.server_port
        for service in (api, relay, phone):
            threading.Thread(target=service.serve_forever, daemon=True).start()
            stack.callback(service.shutdown)

        def probe(*args, body=""):
            return subprocess.check_output([
                "java", "-Djava.awt.headless=true", "-cp", classes, "org.biomerte.room.Probe",
                str(phone.server_port), str(root), *args],
                input=(phone.token + "\n" + body + "\n").encode(), timeout=10)

        def call(key, verb, path, body=None, **headers):
            c = http.client.HTTPConnection("127.0.0.1", api.server_port, timeout=3)
            c.request(verb, "/api/" + path, body, {"Authorization": "Bearer " + app.keys[key], **headers})
            response = c.getresponse()
            obj = json.loads(response.read())
            c.close()
            assert response.status == 200, (response.status, obj)
            return obj

        def begin(action, **options):
            # Advance the deterministic motion clock to its endpoint, avoiding sleeps in this test.
            now = time.time()
            uid = world.begin(dict(action=action, **options), now)
            a = world.s["activity"]
            a["start"] -= a["duration"] + .05
            world.tick(now)
            return uid

        def command(action, **options):
            uid = begin(action, **options)
            if action == "photo":
                call("renderer", "PUT", "lens", frame, **{"X-Action": uid})
            cmd = json.loads(probe("poll"))["command"]
            assert cmd["id"] == uid and cmd["action"] == action
            return cmd

        begin("walk", target="vanity")
        begin("pick_up")
        call("owner", "POST", "thread", json.dumps({"id": "roundtrip-01", "text": "A picture?"}))
        assert json.loads(probe("poll"))["messages"][0]["text"] == "A picture?"
        assert world.thread(True) == []
        first = command("read")["id"]
        probe("ack", first, body=json.dumps({"id": first, "ok": True}))
        assert world.thread(True)[0]["text"] == "A picture?"
        frame = probe("fixture")
        call("renderer", "PUT", "lens", frame)
        photo = command("photo")["id"]
        probe("capture", photo)
        probe("replay", photo)
        assert world.s["photoSource"] == "renderer"
        assert len(call("owner", "GET", "thread")) == 1
        message = "Here it is 🌱"
        send = command("text", text=message, attach=True)
        assert send["attach"] and send["photoId"] == photo
        probe("ack", send["id"], body=json.dumps({"id": send["id"], "ok": True, "text": message}, ensure_ascii=False))
        probe("replay", send["id"])
        thread = call("owner", "GET", "thread")
        assert len(thread) == 2 and thread[1]["text"] == message and thread[1]["photo"]
        probe("attachment", str(thread[1]["id"]))
        print("PASS: JVM → relay (" + mode + ") → room API. Read, capture, attach and replay.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory), sys.argv[1])
