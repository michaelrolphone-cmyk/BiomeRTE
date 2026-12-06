"""Prepare a MAC-bound OTA enrollment handoff. Image inputs contain no secrets."""
import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import tempfile

from c3_provision import config_from


def bindings(mac, previous):
    if not re.fullmatch(r'(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}', mac):
        raise ValueError('Expected a six-byte MAC address')
    if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,95}', previous):
        raise ValueError('Invalid previous receiver identity')
    raw = bytes.fromhex(mac.replace(':', ''))
    return raw, 'spider-c3-' + raw.hex()


def next_profile(profile, previous, receiver):
    if profile['receiver_id'] != previous or previous == receiver:
        raise ValueError('Expected the previous enrollment')
    key = hashlib.md5(profile['ota_password'].encode()).hexdigest().encode('ascii')
    context = f'biome/spider-c3/sensor-handoff/v1|{previous}|{receiver}'.encode('ascii')
    return {**profile, 'receiver_id': receiver, 'sensor_token': hmac.new(key, context, 'sha256').hexdigest()}


def write_private(path, profile):
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False, encoding='utf-8') as handle:
        tmp = Path(handle.name)
        try:
            json.dump(profile, handle)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
            os.link(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=('binding', 'profile'))
    p.add_argument('--mac', required=True)
    p.add_argument('--from-id', required=True)
    p.add_argument('--config', type=Path)
    p.add_argument('--out', type=Path)
    a = p.parse_args()
    mac, receiver = bindings(a.mac, a.from_id)
    if a.action == 'binding':
        if a.config or a.out:
            p.error('binding writes its public header to stdout')
        print('#pragma once')
        print('constexpr uint8_t c3TargetMac[6] = {' + ', '.join(hex(b) for b in mac) + '};')
        print('constexpr char c3PreviousReceiver[] = ' + json.dumps(a.from_id) + ';')
    else:
        if not (a.config and a.out):
            p.error('profile requires --config and a new --out path')
        write_private(a.out, next_profile(config_from(a.config), a.from_id, receiver))
        print('Prepared private profile for', receiver)


if __name__ == '__main__':
    main()
