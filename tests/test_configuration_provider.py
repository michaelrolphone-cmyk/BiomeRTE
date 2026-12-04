import json
from pathlib import Path
import ssl
import subprocess
import tempfile
import threading
import unittest

from biomerte.app import Application, initialize
from biomerte.configuration_provider import enrollment, offers, read_settings
from biomerte.configuration_service import ConfigurationServer, ConfigurationStore
from biomerte.identity import fingerprint, generate
from biomerte.store import Fault, uid
from biomerte.web import server
from biomerte.worker import Remote, Worker


class ConfigurationProviderTests(unittest.TestCase):
    def start(self, listener):
        thread = threading.Thread(target=listener.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(listener.server_close)
        self.addCleanup(listener.shutdown)
        return listener.server_address[1]

    def test_signed_provider_reads_only_public_configuration(self):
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
        store = ConfigurationStore(root / 'data', reader, writer)
        namespace = 'robot.vision.stream:1'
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

        for call in enrollment(cfg, file, public):
            app.call(call['operation'], call['arguments'], call['request_id'])
        remote = Remote(controller, site, provider, str(signing_key))
        self.assertEqual(remote.call('provider.auth_status', {})['authentication'], 'machine_key')
        worker = Worker(str(root / 'worker' / 'ledger.sqlite'), remote, offers(cfg, file))
        self.addCleanup(worker.db.close)
        worker.advertise()
        discovery = app.call('cap.discover', dict(contract='config.get:1'), uid())['offers'][0]
        self.assertEqual(discovery['configuration']['configuration_url'], origin + '/v1/config')
        self.assertNotIn('key_file', json.dumps(discovery))

        def invoke(contract, inputs, reject_bearer=False):
            lease = app.call('cap.acquire', dict(task=uid(), resource=resource, contract=contract), uid())
            worker.once()
            command = uid()
            if reject_bearer:
                with self.assertRaises(Fault):
                    app.call('cap.invoke', dict(lease=lease['id'], operation=command,
                                                inputs=dict(inputs, bearer=reader)), uid())
            app.call('cap.invoke', dict(lease=lease['id'], operation=command, inputs=inputs), uid())
            worker.once()
            action = app.call('cap.status', dict(operation=command), uid())
            self.assertEqual(action['state'], 'succeeded', action)
            return action['result']['result']

        self.assertEqual(invoke('config.list:1', {})['namespaces'], [namespace])
        page = invoke('config.list:1', dict(namespace=namespace))
        self.assertEqual(page['entries'], [dict(key='period', visibility='public')])
        self.assertEqual(invoke('config.get:1', dict(namespace=namespace, key='period'))['value'], 5)
        result = invoke('config.get:1', dict(namespace=namespace, key='api_key'), reject_bearer=True)
        self.assertEqual(result, dict(error='not_found'))
        for directory in (home, root / 'worker'):
            for path in directory.rglob('*'):
                if path.is_file():
                    data = path.read_bytes()
                    for canary in (secret, reader, writer):
                        self.assertNotIn(canary.encode(), data, path)


if __name__ == '__main__':
    unittest.main()
