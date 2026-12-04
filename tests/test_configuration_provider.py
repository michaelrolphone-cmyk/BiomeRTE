import json
from pathlib import Path
import ssl
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from biomerte.app import Application, initialize
from biomerte.configuration_client import ConfigurationClient, ConfigurationError
from biomerte.configuration_envelope import EnvelopeError, open_response, seal_request
from biomerte.configuration_provider import CONTRACTS, enrollment, offers, read_settings, registration_query, sealed_read
from biomerte import configuration_provider
from biomerte.configuration_service import ConfigurationServer, ConfigurationStore
from biomerte.identity import fingerprint, generate
from biomerte.store import Fault, uid
from biomerte.web import server
from biomerte.worker import Remote, Worker


class SealedAdapterTests(unittest.TestCase):
    @patch('biomerte.configuration_provider.ConfigurationClient')
    def test_only_structurally_valid_ciphertext_can_leave_or_return_to_controller(self, client):
        cfg = dict(local_url='https://localhost')
        request, _ = seal_request('test-reader-' * 4, 'generic.demo', 'example')
        for bad in (dict(request, token='unsubmitted'), dict(request, envelope='Y2FuYXJ5'),
                    dict(request, envelope=request['envelope'] * 70)):
            self.assertEqual(sealed_read(cfg, bad), {'error': 'invalid_request'})
        client.assert_not_called()
        for reply in ({'envelope': request['envelope'], 'value': 'unsubmitted'},
                      {'envelope': 'Y2FuYXJ5'}, {'error': 'unsubmitted'}):
            client.return_value.sealed_read.return_value = reply
            self.assertEqual(sealed_read(cfg, request), {'error': 'invalid_response'})


class ConfigurationProviderTests(unittest.TestCase):
    def start(self, listener):
        thread = threading.Thread(target=listener.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(listener.server_close)
        self.addCleanup(listener.shutdown)
        return listener.server_address[1]

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        cert, key = root / 'tls.pem', root / 'tls.key'
        openssl_config = root / 'tls.cnf'
        openssl_config.write_text('[req]\ndistinguished_name=dn\nx509_extensions=san\n[dn]\n'
                                  '[san]\nsubjectAltName=IP:127.0.0.1\n')
        subprocess.run(['openssl', 'req', '-newkey', 'rsa:2048', '-x509', '-nodes', '-days', '1',
                        '-subj', '/CN=localhost', '-keyout', str(key), '-out', str(cert),
                        '-config', str(openssl_config)], check=True, capture_output=True)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert, key)
        reader, writer = 'test-reader-' * 4, 'test-writer-' * 4
        secret = 'protected-test-value-never-in-a-receipt'
        namespace = 'robot.vision.stream:1'
        self.scoped_key = 'test-namespace-reader-' * 3
        store = ConfigurationStore(root / 'data', reader, writer, {namespace: self.scoped_key})
        store.put(namespace, 'period', 5, 'public', writer)
        store.put(namespace, 'api_key', secret, 'protected', writer)
        store.put('generic.private', 'api_key', secret, 'protected', writer)
        port = self.start(ConfigurationServer(('127.0.0.1', 0), store, tls=tls))
        origin = 'https://127.0.0.1:%s' % port
        home = root / 'controller'
        site = initialize(str(home))['site']
        app = Application(str(home))
        controller = 'http://127.0.0.1:%s' % self.start(server(app, '127.0.0.1', 0))
        signing_key = root / 'provider.key'
        public = generate(str(signing_key))
        provider = fingerprint(public)
        resource = 'configuration.site'
        file = root / 'provider.json'
        file.write_text(json.dumps(dict(local_url=origin, public_url=origin, local_ca_file=str(cert),
                                        site=site, provider=provider, resource=resource, url=controller,
                                        key_file=str(signing_key), state_dir=str(root / 'worker'))))
        cfg = read_settings(file)

        self.app, self.cfg, self.file = app, cfg, file
        self.site, self.provider, self.public = site, provider, public
        self.origin, self.controller, self.signing_key = origin, controller, signing_key
        self.reader, self.writer, self.namespace, self.secret = reader, writer, namespace, secret
        self.store, self.root, self.home = store, root, home

    def register(self, cfg, public, current=None):
        for call in enrollment(cfg, self.file, public, current):
            self.app.call(call['operation'], call['arguments'], call['request_id'])

    def new_worker(self, cfg):
        remote = Remote(self.controller, self.site, cfg['provider'], cfg['key_file'], actor=cfg.get('actor'))
        self.assertEqual(remote.call('provider.auth_status', {})['authentication'], 'machine_key')
        worker = Worker(str(self.root / 'worker' / 'ledger.sqlite'), remote, offers(cfg, self.file))
        self.addCleanup(worker.db.close)
        worker.advertise()
        return worker

    def invoke(self, worker, contract, inputs, reject_bearer=False):
        app = self.app
        lease = app.call('cap.acquire', dict(task=uid(), resource=self.cfg['resource'], contract=contract), uid())
        worker.once()
        command = uid()
        if reject_bearer:
            with self.assertRaises(Fault):
                app.call('cap.invoke', dict(lease=lease['id'], operation=command,
                                            inputs=dict(inputs, bearer=self.reader)), uid())
        app.call('cap.invoke', dict(lease=lease['id'], operation=command, inputs=inputs), uid())
        worker.once()
        action = app.call('cap.status', dict(operation=command), uid())
        self.assertEqual(action['state'], 'succeeded')
        return action['result']['result']

    def assert_private(self, *canaries):
        for directory in (self.home, self.root / 'worker'):
            for path in directory.rglob('*'):
                if path.is_file():
                    data = path.read_bytes()
                    for canary in canaries:
                        self.assertFalse(canary.encode() in data, path)

    def test_signed_public_provider(self):
        self.register(self.cfg, self.public)
        worker = self.new_worker(self.cfg)
        discovery = self.app.call('cap.discover', dict(contract='config.get:1'), uid())['offers'][0]
        self.assertEqual(discovery['configuration']['configuration_url'], self.origin + '/v1/config')
        self.assertNotIn('key_file', json.dumps(discovery))
        unprivileged = ConfigurationClient(self.origin, ca_file=self.cfg['local_ca_file'])
        with self.assertRaises(ConfigurationError) as error:
            unprivileged.put(self.namespace, 'period', 42)
        self.assertEqual(error.exception.status, 401)
        self.assertEqual(self.invoke(worker, 'config.list:1', {})['namespaces'], [self.namespace])
        page = self.invoke(worker, 'config.list:1', dict(namespace=self.namespace))
        self.assertEqual(page['entries'], [dict(key='period', visibility='public')])
        self.assertEqual(self.invoke(worker, 'config.get:1', dict(namespace=self.namespace, key='period'))['value'], 5)
        result = self.invoke(worker, 'config.get:1', dict(namespace=self.namespace, key='api_key'), reject_bearer=True)
        self.assertEqual(result, dict(error='not_found'))
        self.assert_private(self.secret, self.reader, self.writer)

    def test_scoped_protected_reads_through_upgraded_live_registration(self):
        # Start with the prior two-contract machine key and ready offers.
        original = {k: v for k, v in CONTRACTS.items() if k != 'config.protected.get:1'}
        with patch.object(configuration_provider, 'CONTRACTS', original):
            self.register(self.cfg, self.public)
            old = self.new_worker(self.cfg)
        query = registration_query(self.cfg)

        def current():
            return self.app.call(query['operation'], query['arguments'], uid())

        before = current()
        self.assertEqual([r['status'] for r in before['registrations']], ['found', 'found', 'missing'])
        signer = self.root / 'new-signer.key'
        pub = generate(str(signer))
        cfg = dict(self.cfg, actor=fingerprint(pub), key_file=str(signer))
        self.file.write_text(json.dumps(cfg))
        self.assertEqual([c['arguments']['contract'] for c in enrollment(cfg, self.file, pub, before)
                          if c['operation'] == 'cap.offer'], ['config.protected.get:1'])
        self.register(cfg, pub, before)
        after = current()
        self.assertEqual(before['registrations'][:2], after['registrations'][:2])
        # A fresh snapshot after a partial or completed enrollment can be replayed.
        self.register(cfg, pub, after)
        self.assertEqual(current(), after)
        new = self.new_worker(cfg)
        self.assertEqual(new.remote.call('provider.auth_status', {}),
                         dict(actor=cfg['actor'], provider=self.provider, authentication='machine_key'))
        self.assertEqual(self.invoke(new, 'config.get:1', dict(namespace=self.namespace, key='period'))['value'], 5)

        protected_key = 'sealed_test_coordinate'
        secret = (self.secret + 'x' * 65534)[:65534]  # Including the JSON string quotes, exactly 64 KiB.
        self.store.put(self.namespace, protected_key, secret, 'protected', self.writer)
        request, nonce = seal_request(self.scoped_key, self.namespace, protected_key)
        reply = self.invoke(new, 'config.protected.get:1', request)
        self.assertEqual(set(reply), {'envelope'})
        self.assertTrue(open_response(self.scoped_key, reply, self.namespace, protected_key, nonce)['value'] == secret)
        with self.assertRaises(EnvelopeError):
            open_response(self.reader, reply, self.namespace, protected_key, nonce)

        foreign = 'generic.private'
        denied, denied_nonce = seal_request(self.scoped_key, foreign, 'api_key')
        reply = self.invoke(new, 'config.protected.get:1', denied)
        self.assertEqual(open_response(self.scoped_key, reply, foreign, 'api_key', denied_nonce), {'error': 'not_found'})
        unregistered, _ = seal_request('unregistered-test-key-' * 3, foreign, 'api_key')
        self.assertEqual(self.invoke(new, 'config.protected.get:1', unregistered), {'error': 'access_denied'})

        self.app.call('peer.revoke_provider_key', {'actor': self.provider}, uid())
        with self.assertRaises(HTTPError) as revoked:
            old.remote.call('provider.auth_status', {})
        self.assertEqual(revoked.exception.code, 403)
        revoked.exception.close()
        self.assertEqual(new.remote.call('provider.auth_status', {})['provider'], self.provider)
        self.assert_private(self.secret, self.scoped_key, self.reader, self.writer, protected_key, foreign, nonce)


if __name__ == '__main__':
    unittest.main()
