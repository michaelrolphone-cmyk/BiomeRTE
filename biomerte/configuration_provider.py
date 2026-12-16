"""Signed Biome capability provider for public and encrypted reads from the configuration service."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from .api import ident
from .configuration_client import ConfigurationClient, ConfigurationError
from .identity import fingerprint
from .store import digest
from .worker import Remote, run_worker


CONTRACTS = {
    'config.get:1': {
        'name': 'config.get',
        'inputs': {'namespace': 'str', 'key': 'str'},
        'outputs': {'result': 'obj'},
        'description': 'Read a public configuration value by namespace and key.',
        'usage': {'example_inputs': {'namespace': 'generic.site', 'key': 'display_name'},
                  'read_result': 'Read result.result.value. An absent or protected entry returns error=not_found.'},
    },
    'config.list:1': {
        'name': 'config.list',
        'inputs': {'namespace': 'str?', 'after': 'str?', 'limit': 'int?'},
        'outputs': {'result': 'obj'},
        'description': 'List public configuration namespaces or the public keys in one namespace.',
        'usage': {'example_inputs': {},
                  'read_result': 'Read result.result.namespaces or entries. Pass next_after as after for the next page.'},
    },
    'config.protected.get:1': {
        'name': 'config.protected.get',
        'inputs': {'kid': 'str', 'envelope': 'str'},
        'outputs': {'result': 'obj'},
        'description': 'Read configuration with an authenticated encrypted request and response.',
        'usage': {'parameters': {'kid': 'Key identifier returned by seal_request.',
                                 'envelope': 'Encrypted Fernet request returned by seal_request.'},
                  'before': 'Create inputs locally with biomerte.configuration_envelope.seal_request '
                            'using the provisioned reader credential. Retain its request nonce locally.',
                  'read_result': 'Open result.result.envelope locally with open_response using the original '
                                 'credential, namespace, key and nonce. Only ciphertext crosses the controller.'},
    },
}


def base_url(value, controller=False):
    """Only advertise a credential-free origin. Allow the signed managed route for RPC."""
    parts = urlsplit(value)
    managed = controller and re.fullmatch('/api/controller-runtimes/[0-9a-f]{64}/call', parts.path)
    loopback = parts.hostname in ('127.0.0.1', 'localhost', '::1')
    if (not parts.hostname or parts.username is not None or parts.password is not None
            or parts.query or parts.fragment or (parts.path not in ('', '/') and not managed)
            or (parts.scheme != 'https' and not (controller and parts.scheme == 'http' and loopback))
            or not value.isascii() or any(c.isspace() or c in '\\?#' for c in value)):
        raise ValueError('Expected a credential-free TLS origin (controller also accepts loopback HTTP)')
    return value.rstrip('/')


def read_settings(path):
    cfg = json.loads(Path(path).read_text())
    if not all(re.fullmatch('[a-f0-9]{64}', identity) for identity in (cfg['provider'], cfg.get('actor', cfg['provider']))):
        raise ValueError('Expected valid provider and signer fingerprints')
    ident(cfg['site'])
    ident(cfg['resource'])
    cfg['url'] = base_url(cfg['url'], controller=True)
    for name in ('local_url', 'public_url'):
        cfg[name] = base_url(cfg[name])
    return cfg


def offers(cfg, path):
    guide = ('Use the public capability for anonymous configuration. For protected reads and updates, '
             'send the bearer credential directly to ' + cfg['public_url'] +
             '/v1/config/{namespace}/{key} using the service HTTP API. '
             'Never include credentials or protected values in capability inputs.')
    return [dict(contract=name, service='configuration', resource=cfg['resource'], capacity=4,
                 configuration={'effect_class': 'read', 'configuration_url': cfg['public_url'] + '/v1/config'},
                 usage={'before': CONTRACTS[name]['usage'].get('before', guide)},
                 argv=[sys.executable, '-m', 'biomerte.configuration_provider', 'execute',
                       '--config', str(Path(path).resolve()), '--contract', name])
            for name in CONTRACTS]


def registration_query(cfg):
    return dict(operation='cap.registrations',
                arguments=dict(provider=cfg['provider'], resource=cfg['resource'],
                               service='configuration', contracts=list(CONTRACTS)))


def enrollment(cfg, path, public_key, current=None):
    if fingerprint(public_key) != cfg.get('actor', cfg['provider']):
        raise ValueError('Signer does not match the public key fingerprint')
    missing = set(CONTRACTS)
    if current is not None:
        rows = current['registrations']
        if (len(rows) != len(CONTRACTS) or {row['contract'] for row in rows} != set(CONTRACTS)
                or any(row['status'] not in ('found', 'missing') for row in rows)):
            raise ValueError('Expected exact current configuration registrations for this provider and resource')
        missing = {row['contract'] for row in rows if row['status'] == 'missing'}
    calls = [('cap.define', definition) for definition in CONTRACTS.values()]
    for offer in offers(cfg, path):
        if offer['contract'] not in missing:
            continue
        fields = {key: value for key, value in offer.items() if key != 'argv'}
        calls.append(('cap.offer', dict(fields, provider=cfg['provider'], state='offline',
                                        expected_absent=True)))
    calls.append(('peer.bind_provider_key', dict(public_key=public_key, provider=cfg['provider'],
                                                 resources=[cfg['resource']], contracts=list(CONTRACTS))))
    return [dict(operation=name, arguments=args,
                 request_id='config-enroll-' + digest([cfg['site'], name, args])) for name, args in calls]


def sealed_read(cfg, inputs):
    from .configuration_envelope import HEX_ID, MAX_REQUEST_ENVELOPE, MAX_RESPONSE_ENVELOPE, valid_envelope
    if (set(inputs) != {'kid', 'envelope'} or not isinstance(inputs['kid'], str)
            or not HEX_ID.fullmatch(inputs['kid'])
            or not valid_envelope(inputs['envelope'], MAX_REQUEST_ENVELOPE)):
        return {'error': 'invalid_request'}
    try:
        client = ConfigurationClient(cfg['local_url'], ca_file=cfg.get('local_ca_file'))
        reply = client.sealed_read(inputs)
    except ConfigurationError as error:
        return {'error': {400: 'invalid_request', 401: 'access_denied', 403: 'access_denied',
                          404: 'not_found'}.get(error.status, 'service_unavailable')}
    if set(reply) != {'envelope'} or not valid_envelope(reply['envelope'], MAX_RESPONSE_ENVELOPE):
        return {'error': 'invalid_response'}
    return {'envelope': reply['envelope']}


def public_read(cfg, contract, inputs):
    """The adapter never loads a bearer key. Only its public projection can enter a receipt."""
    try:
        client = ConfigurationClient(cfg['local_url'], ca_file=cfg.get('local_ca_file'))
        if contract == 'config.get:1':
            data = client.get(inputs['namespace'], inputs['key'])
        else:
            data = client.list(inputs.get('namespace'), after=inputs.get('after'), limit=inputs.get('limit', 100))
    except ConfigurationError as error:
        return {'error': {400: 'invalid_request', 404: 'not_found'}.get(error.status, 'service_unavailable')}

    # Only values explicitly marked public can enter controller receipts. Lists contain metadata.
    if not isinstance(data, dict):
        return {'error': 'invalid_response'}
    if contract == 'config.get:1':
        if data.get('visibility') != 'public':
            return {'error': 'not_found'}
        if ('value' not in data or data.get('namespace') != inputs['namespace']
                or data.get('key') != inputs['key']):
            return {'error': 'invalid_response'}
        return {k: data[k] for k in ('namespace', 'key', 'visibility', 'value')}
    cursor = data.get('next_after')
    if cursor is not None and not isinstance(cursor, str):
        return {'error': 'invalid_response'}
    if 'namespace' in inputs:
        entries = data.get('entries')
        if (data.get('namespace') != inputs['namespace'] or not isinstance(entries, list)
                or not all(isinstance(row, dict) and row.get('visibility') == 'public'
                           and isinstance(row.get('key'), str) for row in entries)):
            return {'error': 'invalid_response'}
        return dict(namespace=inputs['namespace'],
                    entries=[dict(key=row['key'], visibility='public') for row in entries], next_after=cursor)
    names = data.get('namespaces')
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        return {'error': 'invalid_response'}
    return dict(namespaces=names, next_after=cursor)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    for mode in ('serve', 'execute', 'enrollment', 'registrations', 'auth-status'):
        sub = modes.add_parser(mode)
        sub.add_argument('--config', required=True)
        if mode == 'execute':
            sub.add_argument('--contract', choices=CONTRACTS, required=True)
        if mode == 'enrollment':
            sub.add_argument('--public-key-file', required=True)
            sub.add_argument('--registrations', help='Exact result from the cap.registrations query')
    args = parser.parse_args()
    cfg = read_settings(args.config)
    if args.mode == 'execute':
        inputs = json.load(sys.stdin)['inputs']
        result = (sealed_read(cfg, inputs) if args.contract == 'config.protected.get:1'
                  else public_read(cfg, args.contract, inputs))
        print(json.dumps({'result': result}, allow_nan=False))
    elif args.mode == 'enrollment':
        current = json.loads(Path(args.registrations).read_text()) if args.registrations else None
        print(json.dumps(enrollment(cfg, args.config, Path(args.public_key_file).read_text(), current), indent=2))
    elif args.mode == 'registrations':
        print(json.dumps(registration_query(cfg), indent=2))
    else:
        remote = Remote(cfg['url'], cfg['site'], cfg['provider'], cfg['key_file'],
                        ca=cfg.get('ca_file'), controller=cfg.get('controller'), actor=cfg.get('actor'))
        if args.mode == 'auth-status':
            reply = remote.call('provider.auth_status', {})
            if reply != dict(actor=remote.actor, provider=remote.node, authentication='machine_key'):
                raise ValueError('Controller did not confirm the staged signer and provider')
            print(json.dumps(reply))
            return
        state = Path(cfg['state_dir'])
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        run_worker(str(state), remote, dict(offers=offers(cfg, args.config), poll_seconds=1, parallelism=4), False)


if __name__ == '__main__':
    os.umask(0o077)
    main()
