"""Provision a Spider C3 via USB or update its application over the LAN."""

import argparse
import hashlib
import json
import runpy
import secrets
import socket
import time
from pathlib import Path


def config_from(path):
    with path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    # Upper sizes match the NVS layout (UTF-8 bytes, excluding the terminator).
    fields = {"ssid": (1, 32), "wifi_password": (0, 64), "host": (1, 253),
              "receiver_id": (1, 95), "sensor_token": (32, 192), "ota_password": (32, 128)}
    result = {}
    for key, (minimum, maximum) in fields.items():
        value = data.get(key)
        if (not isinstance(value, str) or not minimum <= len(value.encode()) <= maximum or
                any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
            raise ValueError(f"Invalid {key} (expected {minimum}–{maximum} printable UTF-8 bytes)")
        result[key] = value
    if result["ota_password"] in (result["sensor_token"], result["wifi_password"]):
        raise ValueError("Use a separate random OTA password")
    port = data.get("port")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid sensor listener port")
    result["port"] = port
    return result


def provision(port, config):
    import serial

    wire = dict(config)
    wire["ota_md5"] = hashlib.md5(wire.pop("ota_password").encode()).hexdigest()
    payload = json.dumps(wire, ensure_ascii=False, separators=(",", ":")).encode()
    command = b"SPIDER-C3-PROVISION " + payload + b"\n"
    if len(command) > 2048:
        raise ValueError("Encoded provisioning command exceeds the C3 USB line buffer")
    nonce = secrets.token_hex(8).encode()
    with serial.Serial(port, baudrate=115200, timeout=0.3, write_timeout=3) as link:
        deadline = time.monotonic() + 15
        next_probe = 0
        while time.monotonic() < deadline:
            if time.monotonic() >= next_probe:
                link.write(b"SPIDER-C3-IDENTIFY " + nonce + b"\n")
                next_probe = time.monotonic() + 1
            if link.read_until(size=256).strip() == b"SPIDER-C3 READY " + nonce:
                break
        else:
            raise RuntimeError("Port did not identify as Spider C3. No credentials were sent.")
        link.write(command)
        link.flush()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            status = link.read_until(size=256).strip()
            if status == b"SPIDER-C3 SAVED":
                print("C3 saved the sensor profile and is restarting.")
                return
            if status == b"SPIDER-C3 REJECTED":
                raise RuntimeError("C3 rejected the profile or could not save it")
        raise RuntimeError("Save acknowledgement was not received. Reconnect and provision again.")


def upload(host, image, core, password):
    app = image.read_bytes()
    # ESP image chip ID (C3 = 5), application descriptor magic, and this target's USB identity.
    if (app[:1] != b"\xe9" or app[12:14] != b"\x05\x00" or
            app[32:36] != b"\x32\x54\xcd\xab" or b"SPIDER-C3 READY " not in app):
        raise ValueError("Select the Spider C3 application firmware.bin for OTA")
    espota = runpy.run_path(str(core / "tools" / "espota.py"), init_globals={"TIMEOUT": 10})
    with socket.socket() as probe:
        probe.bind(("", 0))
        return_port = probe.getsockname()[1]
    rc = espota["serve"](socket.gethostbyname(host), "0.0.0.0", 3232, return_port, password, str(image))
    if rc:
        raise RuntimeError("ESP OTA upload failed. Check the device release before retrying.")
    print("C3 accepted the application image. SHA-256", hashlib.sha256(app).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--port", help="C3 USB serial device")
    mode.add_argument("--ota", metavar="HOST", help="C3 host name or LAN address")
    parser.add_argument("--config", required=True, type=Path, help="private enrollment JSON file")
    parser.add_argument("--image", type=Path, help="C3 application firmware.bin for OTA")
    parser.add_argument("--core", type=Path,
                        default=Path.home() / ".platformio/packages/framework-arduinoespressif32",
                        help="installed PlatformIO Arduino-ESP32 framework directory")
    args = parser.parse_args()
    if bool(args.ota) != bool(args.image):
        parser.error("Supply --image together with --ota")
    try:
        config = config_from(args.config)
        if args.port:
            provision(args.port, config)
        else:
            upload(args.ota, args.image, args.core, config["ota_password"])
    except (ValueError, OSError, RuntimeError) as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
