#!/usr/bin/env python3
"""Connect an explicitly selected authorized USB phone instead of the Docker phone."""
import argparse
import contextlib
import http.client
import json
import os
import re
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

import bridge
import owner_display
import live_capture
import headless_display
import raw_touch
from types import SimpleNamespace


def secret(data, role):
    key = (data / (role + ".token")).read_text().strip()
    if not re.fullmatch("[A-Za-z0-9_-]{16,512}", key):
        raise RuntimeError("Invalid room credential")
    return key


def idle(data):
    # A KeepAlive agent could reconnect between heartbeats. Require the actual
    # supervisor to be stopped as well as an idle resident API.
    if sys.platform == "darwin":
        check = subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/org.biomerte.room.phone"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        if not check.returncode:
            raise RuntimeError("Stop the Docker phone LaunchAgent before connecting USB")
    code, _, raw = bridge.call(secret(data, "owner"), "GET", "/api/state")
    if code != 200:
        raise RuntimeError("The local room must be reachable with these credentials")
    state = json.loads(raw)
    if state.get("online") is not False or state.get("handset") or state.get("screen"):
        raise RuntimeError("Another phone is connected or still draining. Wait for it to go offline.")


class USB(bridge.Handset):
    def check_usb(self):
        if self.adb("get-state").strip() != b"device":
            raise RuntimeError("The selected phone is not authorized")
        if not self.adb("get-devpath").strip().startswith(b"usb:"):
            # Some libusb backends do not report a devpath. In that case
            # require that ADB's sole USB device has the explicit serial.
            check = subprocess.run(["adb", "-d", "get-serialno"], capture_output=True, timeout=5)
            if check.returncode or check.stdout.strip() != self.serial.encode():
                raise RuntimeError("Select an authorized USB device, not a network or emulator endpoint")
        if not self.ready():
            raise RuntimeError("Android has not finished booting")

    def locked(self):
        policy = self.adb("shell", "dumpsys", "window", "policy")
        return bool(re.search(rb"\b(?:mKeyguardShowing|isStatusBarKeyguard|mShowingLockscreen|showing)=true\b", policy))

    def reverse_ports(self):
        return [line.split()[-2:] for line in self.adb("reverse", "--list").splitlines()]

    def owns_tunnel(self):
        return [b"tcp:8765", self.destination.encode()] in self.reverse_ports()

    def connect(self):
        if any(pair and pair[0] == b"tcp:8765" for pair in self.reverse_ports()):
            raise RuntimeError("Device port 8765 already has a reverse tunnel. It was left intact.")
        self.adb("reverse", "--no-rebind", "tcp:8765", self.destination)
        if not self.owns_tunnel():
            raise RuntimeError("Could not verify the USB tunnel")

    @contextlib.contextmanager
    def tunnel(self, port):
        self.destination = f"tcp:{port}"
        self.connect()
        try:
            yield
        finally:
            # A disconnected USB transport drops its reverse rules. Never clear
            # unrelated rules or a replacement with a different destination.
            with contextlib.suppress(RuntimeError, OSError, subprocess.TimeoutExpired):
                if self.owns_tunnel():
                    self.adb("reverse", "--remove", "tcp:8765")


def run(args):
    if not 1 <= args.port <= 65535:
        raise ValueError("Invalid room port")
    bridge.HOST_PORT = args.port
    os.environ["ANDROID_SDK_ROOT"] = str(args.sdk)
    os.environ["ANDROID_HOME"] = str(args.sdk)
    os.environ["ROOM_INTERNET"] = "1" if args.internet else "0"
    phone = USB(secret(args.data, "phone"), "physical", args.serial)
    idle(args.data)
    phone.check_usb()
    if phone.locked():
        raise RuntimeError("Unlock the phone before connecting")
    if b"package:" not in phone.adb("shell", "pm", "path", bridge.APP):
        raise RuntimeError("Install your trusted Room APK first")
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    with bridge.ThreadingHTTPServer(("127.0.0.1", 0), bridge.PhoneAPI) as relay:
        relay.token, relay.camera = phone.token, None
        threading.Thread(target=relay.serve_forever, daemon=True).start()
        try:
            with phone.tunnel(relay.server_port), bridge.HandsetSession(phone.token,'physical') as lifecycle, headless_display.panel(phone,args.headless_server) as panel_off, live_capture.session(phone,SimpleNamespace(sdk=args.sdk,root=args.root)) as ensure_stream, owner_display.session(phone,args), raw_touch.Worker(phone,lifecycle,raw_touch.build(args.sdk,args.root/'touch')) as touch_worker:
                idle(args.data)
                phone.lifecycle=lifecycle
                phone.raw_worker=touch_worker
                lifecycle.ensure()
                if args.mute:headless_display.mute(phone)
                if panel_off:panel_off()
                print("USB Room connected. Press Ctrl-C to disconnect.", flush=True)
                check = time.monotonic()
                while not stop.wait(.001 if phone.capture_stream else .5):
                    if time.monotonic() >= check:
                        if not phone.owns_tunnel():
                            raise RuntimeError("USB tunnel changed, disconnecting")
                        if args.mute:headless_display.mute(phone)
                        if panel_off:panel_off()
                        check = time.monotonic() + 5
                    lifecycle.ensure()
                    ensure_stream()
                    if phone.capture_stream or not phone.locked():
                        phone.poll()
        finally:
            relay.shutdown()
            phone.app_identity_inventory.close()
            phone.worker.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", required=True, help="Exact USB serial from adb devices -l")
    parser.add_argument("--port", type=int, default=18765, help="Resident API port on localhost")
    parser.add_argument("--sdk", type=Path, default=Path.home()/".local/share/biome-room/play-phone/sdk")
    parser.add_argument("--root", type=Path, default=Path.home()/".local/share/biome-room/play-phone")
    parser.add_argument("--data", type=Path, default=Path.home()/".local/share/biome-room/data")
    parser.add_argument("--headless-server", type=Path, help="Pinned scrcpy 5.2 server jar for panel off")
    parser.add_argument("--mute", action="store_true", help="Maintain ordinary audio streams at zero")
    parser.add_argument("--internet", action="store_true", help="Advertise this phone's existing connectivity")
    try:
        run(parser.parse_args())
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired, http.client.HTTPException) as exc:
        sys.exit(str(exc) if isinstance(exc, RuntimeError) else "USB setup failed. Check ADB and local room access.")


if __name__ == "__main__":
    main()
