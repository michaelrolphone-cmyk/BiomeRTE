"""Pack a full set of overrides into MB01 and prepare Biome motion commands."""
import argparse
import json
from pathlib import Path
import re
import struct
import zlib

WALKS = {"forward", "backward", "shift_left", "shift_right", "turn_left", "turn_right"}
RESERVED = {"none", "stop", "finish", "custom", "origin", "save", "calibration", "wave"}
LOW = (30, 39, 45, 45, 34, 45, 45, 30)
HIGH = (135, 135, 141, 150, 150, 135, 135, 135)


def pack(programs):
    if not isinstance(programs, dict) or not 1 <= len(programs) <= 16:
        raise ValueError("a bank contains 1..16 named actions")
    header = bytearray(b"MB01" + bytes(16 * 18))
    frames = bytearray()
    for i, (name, program) in enumerate(sorted(programs.items())):
        if not re.fullmatch("[a-z][a-z0-9_]{0,14}", name) or name in RESERVED:
            raise ValueError(f"invalid or reserved name {name}")
        rows, loop = program["frames"], program.get("loop", 0)
        if (not 1 <= len(rows) <= 255 or type(loop) is not int or
                not 0 <= loop < len(rows) or (loop and name not in WALKS)):
            raise ValueError(f"invalid length or loop for {name}")
        struct.pack_into("<16sBB", header, 4 + 18*i, name.encode(), len(rows), loop)
        duration = 0
        for row in rows:
            if (len(row) != 9 or any(type(x) is not int for x in row)
                    or not 20 <= row[8] <= 5000
                    or any(not lo <= x <= hi for lo, x, hi in zip(LOW, row, HIGH))):
                raise ValueError(f"invalid GPIO target or time for {name}: {row}")
            duration += row[8]
            frames.extend(struct.pack("<8BH", *row))
        if duration > (5000 if name in WALKS else 30000):
            raise ValueError(f"program too long: {name}")
    if len(frames) > 5120:
        raise ValueError("bank exceeds 512 total keyframes")
    return bytes(header + frames)


def commands(data):
    crc = f"{zlib.crc32(data):08x}"
    def intent(action):
        return dict(robot_id="spider", mode="motion_bank", action=action)
    yield intent("b." + crc)
    for offset in range(0, len(data), 320):
        yield intent(f"d.{crc}.{offset:08x}." + data[offset:offset+320].hex())
    yield intent("c." + crc)


def install(programs, send, status, timeout=2):
    """Adapters must hold one managed Biome session. Never retry a lost receipt."""
    import time
    data = pack(programs)
    before = status()
    session = before["session"]
    if before["state"] != 0 or "motion_bank_v1" not in before:
        raise RuntimeError("idle bank-capable actuator required")
    for msg in commands(data):
        reply = send(msg)
        if reply.get("delivery") != "queued" or reply.get("session") != session:
            raise RuntimeError("actuator session or delivery changed")
        deadline = time.monotonic() + timeout
        while True:
            observed = status()
            seq = observed["last_acknowledged_sequence"]
            if observed["session"] != session or seq > reply["sequence"] or observed["state"] != 0:
                raise RuntimeError("interrupted transfer, inspect live bank")
            if seq == reply["sequence"]:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("unconfirmed bank operation, inspect live bank")
            time.sleep(.025)
    if (observed["motion_bank_v1"] != zlib.crc32(data)
            or sorted(observed.get("motion_names", [])) != sorted(programs)):
        raise RuntimeError("activation readback mismatch")
    return observed["motion_bank_v1"]


def save(programs, path):
    data = pack(programs)
    path.write_bytes(data)
    request = dict(robot_id="spider", mode="motion_bank", action="install." + data.hex())
    path.with_suffix(".request.json").write_text(json.dumps(request) + "\n")
    path.with_suffix(".jsonl").write_text("".join(json.dumps(m) + "\n" for m in commands(data)))
    print(path.name, len(data), f"crc={zlib.crc32(data):08x}", sorted(programs))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    save(json.loads(args.manifest.read_text()), args.output)
