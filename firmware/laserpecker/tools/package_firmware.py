#!/usr/bin/env python3
"""Package one built LP1 ESP32 target for USB installation and HTTP OTA.

Uses the esptool 4.5.1 supplied by the pinned PlatformIO platform. No device is
opened or flashed. Binary chip IDs, partition placement and merged bytes are
checked before the package is published.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile


PROJECT = Path(__file__).resolve().parents[1]
TARGETS = {
    "lp1-c3": {"chip": "esp32c3", "chip_id": 5, "board": "esp32-c3-devkitm-1", "boot_offset": 0},
    "lp1-s3": {"chip": "esp32s3", "chip_id": 9, "board": "esp32-s3-devkitc-1", "boot_offset": 0},
    "lp1-esp32": {"chip": "esp32", "chip_id": 0, "board": "esp32dev", "boot_offset": 0x1000},
}
FLASH_SIZE = 4 * 1024 * 1024
APP_SIZE = 0x170000
PARTITIONS = {
    "nvs": (0x9000, 0x5000),
    "otadata": (0xE000, 0x2000),
    "app0": (0x10000, APP_SIZE),
    "app1": (0x180000, APP_SIZE),
    "littlefs": (0x2F0000, 0x110000),
}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(command: list[str], **kwargs: object) -> str:
    result = subprocess.run(command, check=True, text=True, capture_output=True, **kwargs)
    return result.stdout.strip()


def validate_image(path: Path, chip_id: int, maximum: int) -> bytes:
    data = path.read_bytes()
    if len(data) < 24 or len(data) > maximum or data[0] != 0xE9:
        raise ValueError(f"Invalid ESP image size or magic: {path.name}")
    # esptool 4.5.1's ESP32 extended image header stores IMAGE_CHIP_ID at 12.
    actual = int.from_bytes(data[12:14], "little")
    if actual != chip_id:
        raise ValueError(f"{path.name} targets chip ID {actual}, expected {chip_id}; do not mix board builds")
    return data


def validate_partitions(path: Path) -> bytes:
    data = path.read_bytes()
    if not data or len(data) > 0x1000 or len(data) % 32:
        raise ValueError("Invalid partition image size")
    found = {}
    for offset in range(0, len(data), 32):
        magic, _kind, _subtype, start, length, label, _flags = struct.unpack(
            "<HBBLL16sL", data[offset:offset + 32]
        )
        if magic in (0xEBEB, 0xFFFF):
            break
        if magic != 0x50AA:
            raise ValueError("Invalid partition table entry")
        name = label.split(b"\0", 1)[0].decode("ascii")
        if name in found:
            raise ValueError(f"Duplicate partition: {name}")
        found[name] = (start, length)
    if found != PARTITIONS:
        raise ValueError(f"Built partition table does not match this project's 4 MiB OTA layout: {found}")
    return data


def source_snapshot() -> dict:
    root = Path(run(["git", "rev-parse", "--show-toplevel"], cwd=PROJECT))
    prefix = PROJECT.relative_to(root).as_posix()
    commit = run(["git", "rev-parse", "HEAD"], cwd=root)
    dirty = bool(run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=root))
    names = run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", prefix], cwd=root)
    files = {}
    for name in sorted(set(names.splitlines())):
        file = root / name
        if file.is_file():
            files[file.relative_to(PROJECT).as_posix()] = digest(file)
    content_hash = hashlib.sha256()
    for name, checksum in files.items():
        content_hash.update(name.encode() + b"\0" + checksum.encode() + b"\n")
    return {"commit": commit, "working_tree_dirty": dirty,
            "project_content_sha256": content_hash.hexdigest(), "files_sha256": files,
            "note": "Source snapshot at packaging; CI builds this checkout immediately before packaging."}


def package(args: argparse.Namespace) -> dict:
    target = TARGETS[args.environment]
    build = (args.build_dir or PROJECT / ".pio" / "build" / args.environment).resolve()
    output = (args.output_dir or PROJECT / ".pio" / "release" / args.environment).resolve()
    core = args.platformio_core_dir.resolve()
    esptool = args.esptool or core / "packages" / "tool-esptoolpy" / "esptool.py"
    boot_app = args.boot_app0 or core / "packages" / "framework-arduinoespressif32" / "tools" / "partitions" / "boot_app0.bin"
    required = [build / "firmware.bin", build / "bootloader.bin", build / "partitions.bin", esptool, boot_app]
    for file in required:
        if not file.is_file():
            raise ValueError(f"Missing build/tool file: {file}")
    if output == build or output in build.parents or output == PROJECT:
        raise ValueError("Package output must be separate from the build and source directories")
    existing = output / "manifest.json"
    if existing.is_file() and json.loads(existing.read_text())["environment"] != args.environment:
        raise ValueError("Output directory already contains a different board target")
    version = run([sys.executable, str(esptool), "version"])
    if "4.5.1" not in version.splitlines():
        raise ValueError(f"Expected pinned esptool 4.5.1, got {version!r}")
    validate_image(build / "firmware.bin", target["chip_id"], APP_SIZE)
    validate_image(build / "bootloader.bin", target["chip_id"], 0x8000 - target["boot_offset"])
    validate_partitions(build / "partitions.bin")
    if boot_app.stat().st_size != 0x2000:
        raise ValueError("boot_app0.bin must fill the 8 KiB OTA data partition")
    snapshot = source_snapshot()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".lp1-package-", dir=output.parent) as temporary:
        stage = Path(temporary)
        for name in ("firmware.bin", "bootloader.bin", "partitions.bin"):
            shutil.copyfile(build / name, stage / name)
        shutil.copyfile(boot_app, stage / "boot_app0.bin")
        shutil.copyfile(build / "firmware.bin", stage / "firmware-ota.bin")
        for name in ("README.md", "PROTOCOL.md"):
            shutil.copyfile(PROJECT / name, stage / name)
        (stage / "SOURCE.txt").write_text(snapshot["commit"] + "\n")
        segments = [(target["boot_offset"], "bootloader.bin"), (0x8000, "partitions.bin"),
                    (0xE000, "boot_app0.bin"), (0x10000, "firmware.bin")]
        command = [sys.executable, str(esptool), "--chip", target["chip"], "merge_bin",
                   "--target-offset", "0x0", "--flash_mode", "keep", "--flash_freq", "keep",
                   "--flash_size", "keep", "--output", str(stage / "firmware-usb.bin")]
        for offset, name in segments:
            command += [hex(offset), str(stage / name)]
        run(command)
        merged = (stage / "firmware-usb.bin").read_bytes()
        if len(merged) > FLASH_SIZE:
            raise ValueError("Combined image exceeds 4 MiB flash")
        end = 0
        for offset, name in segments:
            data = (stage / name).read_bytes()
            if offset < end or merged[offset:offset + len(data)] != data:
                raise ValueError(f"Combined image does not contain exact {name} bytes at {hex(offset)}")
            if any(byte != 0xFF for byte in merged[end:offset]):
                raise ValueError(f"Unexpected data before segment {name}")
            end = offset + len(data)
        if len(merged) != end:
            raise ValueError("Unexpected trailing data in merged image")
        manifest = {
            "schema_version": 1, "environment": args.environment, "chip": target["chip"],
            "platformio_board": target["board"], "flash_size_bytes": FLASH_SIZE,
            "esptool_version": "4.5.1", "source": snapshot,
            "hardware_verified": False,
            "qualification": "Software package; no device was flashed or physical engraving verified by this script.",
            "usb": {"file": "firmware-usb.bin", "flash_offset": "0x0",
                    "note": "Initial/recovery image. Its filled gaps overwrite NVS, resetting saved Wi-Fi/password."},
            "ota": {"file": "firmware-ota.bin", "endpoint": "/api/update",
                    "note": "Application only; use the same ESP32 chip target as the installed controller."},
            "segments": [{"file": name, "offset": hex(offset)} for offset, name in segments],
            "files": {file.name: {"size_bytes": file.stat().st_size, "sha256": digest(file)}
                      for file in sorted(stage.iterdir()) if file.is_file()},
        }
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        output.mkdir(parents=True, exist_ok=True)
        for file in stage.iterdir():
            os.replace(file, output / file.name)
    return {"environment": args.environment, "output": str(output),
            "source_commit": snapshot["commit"], "working_tree_dirty": snapshot["working_tree_dirty"],
            "usb_bytes": manifest["files"]["firmware-usb.bin"]["size_bytes"],
            "ota_bytes": manifest["files"]["firmware-ota.bin"]["size_bytes"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment", choices=TARGETS, required=True)
    parser.add_argument("--build-dir", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--platformio-core-dir", type=Path,
                        default=Path(os.environ.get("PLATFORMIO_CORE_DIR", str(Path.home() / ".platformio"))))
    parser.add_argument("--esptool", type=Path, help="Path to pinned esptool.py")
    parser.add_argument("--boot-app0", type=Path, help="Path to Arduino boot_app0.bin")
    args = parser.parse_args()
    try:
        print(json.dumps(package(args), indent=2))
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f"Package failed: {error}", file=sys.stderr)
        if isinstance(error, subprocess.CalledProcessError):
            print(error.stderr or error.stdout, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
