"""Maintain one privately authorized Grok stream window from a supervised Mac terminal."""

import ipaddress
import json
from pathlib import Path
import sys
import time
import hashlib
from urllib.parse import urlsplit

ROOT = Path.home() / '.local/share/biome-mac-terminal'
sys.path[:0] = [str(ROOT), str(ROOT / 'runtime')]
import mac_provider
from biomerte.identity import sign
from worker_transport import post


def pinned_route(value):
    address = urlsplit(value['url'])
    pin = bytes.fromhex(value['cert_sha256'])
    ip = ipaddress.ip_address(address.hostname)
    if (
        address.scheme != 'https'
        or address.path != '/v1/provider'
        or not ip.is_private
        or ip.is_unspecified
        or ip.is_multicast
        or address.username
        or address.password
        or address.query
        or address.fragment
        or len(pin) != 32
    ):
        raise ValueError('Expected the enrolled controller private TLS provider endpoint')
    return address, pin


def main(wait_id, operation):
    manifest = json.loads((ROOT / 'terminal-manifest.json').read_text())
    remote = mac_provider.Remote(manifest)
    identity = mac_provider.machine_identity(remote.node)
    if not identity:
        raise RuntimeError('A scoped provider signing key is required')
    site, actor, private_key = identity
    args = dict(provider=remote.node, id=wait_id, operation=operation)
    name = 'provider.stream_window.pulse'
    started = time.monotonic()
    last_report = None
    target = None
    sequence = 1
    while time.monotonic() - started < 43 * 60:
        before = time.monotonic()
        args['sequence'] = sequence
        request_id = (
            'window-' + hashlib.sha256(('%s:%s:%s' % (wait_id, operation, sequence)).encode()).hexdigest()
        )
        if target is None:
            result = remote.call(name, args, request_id)
            if result.get('provider_worker_lan'):
                target = pinned_route(result['provider_worker_lan'])
        else:
            envelope = dict(site=site, realm='site', id=request_id, operation=name, arguments=args)
            envelope['auth'] = dict(actor=actor, signature=sign(str(private_key), envelope))
            try:
                status, body = post(target, envelope)
            except OSError:
                time.sleep(0.2)
                continue
            if status not in (200, 202) or 'result' not in body:
                raise RuntimeError('Scoped stream pulse rejected: HTTP %s' % status)
            result = body['result']
        state = result.get('state')
        report = state, result.get('claim_updates', 0)
        if report != last_report:
            print(json.dumps(result, sort_keys=True), flush=True)
            last_report = report
        if state not in ('awaiting_authorization', 'active'):
            return 0 if state == 'succeeded' else 1
        if state == 'awaiting_authorization' and before - started > 180:
            raise RuntimeError('The original claimant did not authorize this command')
        if result.get('last_sequence') != sequence:
            raise RuntimeError('Another runner advanced the authorized observation sequence')
        sequence += 1
        time.sleep(max(0, 5 - (time.monotonic() - before)))
    raise RuntimeError('Bounded runner duration exceeded')


if __name__ == '__main__':
    raise SystemExit(main(*sys.argv[1:]))
