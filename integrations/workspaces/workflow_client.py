"""Scoped Biome peer for the coding facade and for workspace lifecycle reads."""
import base64
import hashlib
import json
import os
from pathlib import Path
import uuid


SCOPES = ['process.get', 'process.list', 'process.waits', 'artifact.put',
          'cap.acquire', 'cap.lease', 'cap.invoke', 'cap.status', 'cap.release']
ROOT = Path(os.environ.get('BIOME_WORKSPACE_HOME', Path.home() / '.local/share/biome-workspaces'))
GIT_OPERATIONS = ('cli', 'clone', 'fetch', 'pull', 'push', 'status', 'diff', 'log', 'commit', 'checkout', 'branch', 'merge', 'add', 'init', 'mcp.call', 'mcp.tools')
GIT_CONTRACTS = ['git.' + op + ':1' for op in GIT_OPERATIONS]


def invoke(operation, arguments, rid=None):
    import manager
    terminal = manager.gateway()
    config = ROOT / 'workflow-peer.json'
    if not config.exists():
        return terminal.invoke(operation, arguments, rid)
    if operation not in SCOPES:
        raise ValueError('Operation outside the coding peer scope')
    peer = manager.read(config)
    identity = peer['site'], peer['actor'], Path(peer['key_path'])
    return terminal.invoke_machine(peer['actor'], operation, arguments, rid or uuid.uuid4().hex, identity)


def start(family, args):
    import manager
    from provider import OPERATIONS
    allowed = GIT_CONTRACTS if family == 'git' else ['workspace.' + op + ':1' for op in OPERATIONS]
    if args.get('contract') not in allowed:
        raise ValueError('Unknown coding capability')
    if family == 'git':
        manifest = manager.read(manager.GITROOT / 'manifest.json')
        resource = next(o['resource'] for o in manifest['offers'] if o['contract'] == args['contract'])
    else:
        resource = manager.read(manager.ROOT / 'provider.json')['resource']
    op = 'coding-' + family + '-' + uuid.uuid4().hex
    manager.save(ROOT / 'coding-commands' / (op + '.json'),
                 {'contract': args['contract'], 'resource': resource, 'arguments': args['arguments'], 'stage': 'acquiring'})
    return status(family, op)


def status(family, op):
    import manager
    if not isinstance(op, str) or not op.startswith('coding-' + family + '-'):
        raise ValueError('Invalid coding operation')
    p = ROOT / 'coding-commands' / (manager.identifier(op) + '.json')
    with manager.lock(op):
        s = manager.read(p)
        if s['stage'] == 'acquiring':
            lease = invoke('cap.acquire', {'contract': s['contract'], 'resource': s['resource'], 'task': op}, op + '-acquire')
            s.update(lease=lease['id'], stage='binding')
            manager.save(p, s)
        if s['stage'] == 'binding':
            lease = invoke('cap.lease', {'lease': s['lease']})
            if lease['state'] != 'bound':
                return {'operation': op, 'id': op, 'state': lease['state']}
            invoke('cap.invoke', {'lease': s['lease'], 'operation': op, 'inputs': {'arguments': s['arguments']}}, op + '-invoke')
            s['stage'] = 'submitted'
            manager.save(p, s)
        result = invoke('cap.status', {'operation': op})
        if result['state'] in ('succeeded', 'failed', 'cancelled') and s['stage'] != 'released':
            invoke('cap.release', {'lease': s['lease']}, op + '-release')
            s['stage'] = 'released'
            manager.save(p, s)
        return dict(result, operation=op, id=op)

def compact(out):
    raw = json.dumps(out['result'], ensure_ascii=False).encode()
    if len(raw) <= 48000:
        return out
    chunks = []
    for offset in range(0, len(raw), 32768):
        part = raw[offset:offset + 32768]
        receipt = invoke('artifact.put', {'data': base64.b64encode(part).decode()})
        chunks.append({'sha256': receipt['sha256'], 'size': len(part)})
    return {'ok': out['ok'], 'result': {'artifact': {'sha256': hashlib.sha256(raw).hexdigest(), 'size': len(raw), 'chunks': chunks}, 'encoding': 'json'}}
