"""Prepare and upload an enrolled LAFVIN actuator release from its LAN controller."""
import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import socket
import struct
import subprocess
import sys
import tempfile


def mac_address(value):
    if not re.fullmatch(r"[0-9a-fA-F]{1,2}(?::[0-9a-fA-F]{1,2}){5}", value):
        raise ValueError("expected a six-octet Ethernet address")
    return ":".join(part.lower().zfill(2) for part in value.split(":"))


def neighbor_addresses(expected_mac):
    if sys.platform == "darwin":
        table = subprocess.check_output(["/usr/sbin/arp", "-an"], text=True, timeout=3)
        pairs = re.findall(r"\(([0-9.]+)\) at ([\da-fA-F:]+) on ", table)
    else:
        rows = (line.split() for line in Path("/proc/net/arp").read_text().splitlines()[1:])
        pairs = [(row[0], row[3]) for row in rows if len(row) >= 6 and int(row[2], 16) & 2]
    return {address for address, mac in pairs if mac_address(mac) == expected_mac}


def locate_actuator(host, last_address, expected_mac):
    """Resolve the enrolled MAC, including when the host has no ARP entry yet."""
    expected_mac = mac_address(expected_mac)
    cached = neighbor_addresses(expected_mac)
    tried = set()
    still_cached = []

    def probe(addresses):
        for address in addresses:
            if not address or address in tried:
                continue
            tried.add(address)
            # The outbound packet triggers ARP even on devices that ignore ICMP.
            timeout = "650" if sys.platform == "darwin" else "1"
            try:
                result = subprocess.run(["ping", "-n", "-c", "1", "-W", timeout, address],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
                replied = result.returncode == 0
            except subprocess.TimeoutExpired:
                replied = False
            if address not in neighbor_addresses(expected_mac):
                continue
            if replied or address not in cached:
                return address
            still_cached.append(address)
        return None

    address = probe([str(ipaddress.IPv4Address(last_address))] if last_address else [])
    if address:
        return address
    try:
        advertised = socket.gethostbyname_ex(host)[2]
    except OSError:
        advertised = []
    # Keep a matching cached route for a caller with fresh application feedback.
    # Probe changed addresses first so a stale entry cannot hide a new DHCP lease.
    return probe([*advertised, *sorted(cached)]) or next(iter(still_cached), None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=Path.home()/".local/share/biome-spider-vision/actuator-ota")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("enroll", help="create persistent signing and upload credentials once")
    cfg = commands.add_parser("configure", help="generate the private build header with the enrolled identity")
    cfg.add_argument("--project", type=Path, required=True)
    cfg.add_argument("--release", required=True)
    up = commands.add_parser("upload", help="sign an enrolled firmware binary and upload it over the LAN")
    up.add_argument("image", type=Path)
    up.add_argument("--host", default="spider-actuator.local")
    up.add_argument("--core", type=Path,
                    default=Path.home()/".platformio/packages/framework-arduinoespressif8266")
    loc = commands.add_parser("locate", help="refresh the LAN neighbor entry and print the enrolled IPv4 address")
    loc.add_argument("--host", default="spider-actuator.local")
    loc.add_argument("--last-address", type=ipaddress.IPv4Address)
    loc.add_argument("--mac", type=mac_address, required=True)
    args = parser.parse_args()
    if args.command == "locate":
        address = locate_actuator(args.host, args.last_address, args.mac)
        if not address:
            raise SystemExit("Enrolled actuator has no matching LAN neighbor")
        print(address)
        return
    os.umask(0o077)
    state = args.state.expanduser()
    key, password_file = state/"signing.pem", state/"upload.password"
    if args.command == "enroll":
        state.parent.mkdir(parents=True, exist_ok=True)
        if state.exists():
            if key.is_file() and password_file.is_file():
                print("Using existing actuator OTA identity")
                return
            raise SystemExit("Incomplete existing enrollment. Recover the original credential directory.")
        with tempfile.TemporaryDirectory(dir=state.parent) as tmp:
            new = Path(tmp)/"identity"
            new.mkdir()
            subprocess.run(["openssl", "genrsa", "-out", str(new/key.name), "2048"], check=True)
            (new/password_file.name).write_text(secrets.token_urlsafe(36))
            new.rename(state)
        print("Enrolled actuator OTA identity")
        return
    password = password_file.read_text().strip()
    digest = hashlib.md5(password.encode()).hexdigest()  # ArduinoOTA challenge protocol
    public_key = subprocess.check_output(["openssl", "pkey", "-in", str(key), "-pubout"]).decode()
    if args.command == "configure":
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", args.release):
            raise SystemExit("Use a release ID of 1–64 letters, digits, dots, underscores or hyphens")
        header = args.project/"include/actuator_ota_config.h"
        header.write_text("#pragma once\n" + "\n".join(
            f"constexpr char {name}[] = {json.dumps(value)};" for name,value in
            (("otaPublicKey", public_key), ("otaPasswordHash", digest),
             ("otaHostname", "spider-actuator"), ("otaRelease", args.release))) + "\n")
        return
    image = args.image.read_bytes()
    if not image.startswith(b"\xe9") or public_key.encode() not in image or digest.encode() not in image:
        raise SystemExit("This image does not contain the enrolled actuator OTA identity.")
    signature = subprocess.check_output(["openssl","dgst","-sha256","-sign",str(key)],input=image)
    with tempfile.TemporaryDirectory() as tmp:
        signed = Path(tmp)/"actuator.signed.bin"
        signed.write_bytes(image + signature + struct.pack("<I",len(signature)))
        # espota needs the actual port in its invitation so the device can connect back.
        with socket.socket() as probe:
            probe.bind(("",0))
            port = probe.getsockname()[1]
        espota = runpy.run_path(str(args.core/"tools/espota.py"))
        rc = espota["serve"](socket.gethostbyname(args.host), "0.0.0.0", 8266, port,
                             password, str(signed))
        if rc:
            raise SystemExit("OTA transfer failed. Read the active release before retrying.")
    print("Device accepted signed firmware", hashlib.sha256(image).hexdigest())


if __name__ == "__main__":
    main()
