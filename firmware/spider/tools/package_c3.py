#!/usr/bin/env python3
"""Package a built ESP32-C3 application for initial USB installation and OTA."""

import argparse
import hashlib
import struct
from pathlib import Path

PARTITION_TABLE_OFFSET = 0x8000
PARTITION_TABLE_SECTOR = 0x1000
C3_CHIP_ID = 5
FLASH_SIZE = 4 * 1024 * 1024


def check_image(data, name):
    if len(data) < 56 or data[0] != 0xE9 or int.from_bytes(data[12:14], "little") != C3_CHIP_ID:
        raise ValueError(f"{name}: expected an ESP32-C3 image")
    if data[23] != 1 or hashlib.sha256(data[:-32]).digest() != data[-32:]:
        raise ValueError(f"{name}: missing or incorrect ESP image SHA-256")


def ota_layout(data):
    partitions = {}
    for pos in range(0, len(data), 32):
        entry = data[pos : pos + 32]
        if entry.startswith(b"\xeb\xeb"):
            if entry[16:] != hashlib.md5(data[:pos]).digest():
                raise ValueError("partition table checksum mismatch")
            break
        if entry == b"\xff" * 32:
            break
        magic, kind, subtype, start, length, _, _ = struct.unpack("<HBBII16sI", entry)
        if magic != 0x50AA or not length or start + length > FLASH_SIZE:
            raise ValueError("invalid partition in 4 MB ESP32-C3 layout")
        partitions[(kind, subtype)] = (start, length)

    if (0, 0) in partitions or (1, 0) not in partitions:
        raise ValueError("expected an OTA data partition and no factory app partition")
    first, second = partitions.get((0, 0x10)), partitions.get((0, 0x11))
    if not first or not second or first[0] < PARTITION_TABLE_OFFSET + PARTITION_TABLE_SECTOR:
        raise ValueError("expected two OTA app slots after the partition table")
    return first[0], min(first[1], second[1])


def package(build, output):
    boot = (build / "bootloader.bin").read_bytes()
    table = (build / "partitions.bin").read_bytes()
    app = (build / "firmware.bin").read_bytes()
    check_image(boot, "bootloader")
    check_image(app, "application")
    if len(boot) > PARTITION_TABLE_OFFSET or not 0 < len(table) <= PARTITION_TABLE_SECTOR:
        raise ValueError("bootloader or partition table exceeds its region")
    app_offset, slot_size = ota_layout(table)
    if len(app) > slot_size:
        raise ValueError("application exceeds an OTA slot")

    # Erased OTA data selects ota_0 on this layout. NVS starts unprovisioned.
    factory = bytearray(b"\xff") * (app_offset + len(app))
    factory[:len(boot)] = boot
    factory[PARTITION_TABLE_OFFSET : PARTITION_TABLE_OFFSET + len(table)] = table
    factory[app_offset:] = app

    output.mkdir(parents=True, exist_ok=True)
    checksums = []
    for name, data in (("spider-sensors-c3-factory.bin", factory), ("spider-sensors-c3-ota.bin", app)):
        (output / name).write_bytes(data)
        checksums.append(f"{hashlib.sha256(data).hexdigest()}  {name}")
    (output / "SHA256SUMS").write_text("\n".join(checksums) + "\n", encoding="ascii")
    print(f"ESP32-C3 USB image at 0x0; app offset {app_offset:#x}; OTA {len(app)} / {slot_size} bytes")
    print("\n".join(checksums))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-dir", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    package(args.build_dir, args.output_dir)
