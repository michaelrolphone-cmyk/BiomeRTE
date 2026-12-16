import contextlib
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from biomerte.configuration_cli import main
from biomerte.configuration_client import ConfigurationClient, ConfigurationError


class ConfigurationClientTests(unittest.TestCase):
    def test_tls_origins_and_no_redirects_or_error_body_disclosure(self):
        for bad in ('http://localhost', 'https://user:password@site',
                    'https://site/path', 'https://site?auth=secret', 'https://site/#token'):
            with self.subTest(bad=bad), self.assertRaises(ConfigurationError):
                ConfigurationClient(bad)
        client = ConfigurationClient('https://site')
        with patch('http.client.HTTPSConnection') as connect:
            response = connect.return_value.getresponse.return_value
            response.status = 307
            with self.assertRaises(ConfigurationError) as caught:
                client.get('config.service', 'sample')
            self.assertEqual(caught.exception.status, 307)
            connect.assert_called_once()
            response.read.assert_not_called()

    def test_create_only_atomic_update_and_key_rotation(self):
        with tempfile.TemporaryDirectory() as tmp, patch('http.client.HTTPSConnection') as connect:
            reader = Path(tmp) / 'reader'
            reader.write_text('fake-old')
            client = ConfigurationClient('https://localhost:8788', key_file=reader)
            connection = connect.return_value
            response = connection.getresponse.return_value
            response.status, response.read.return_value = 200, b'{}'
            entries = [{'key': 'one', 'value': 1}]
            client.put_many('generic.lab', entries, create_only=True)
            self.assertEqual(connection.request.call_args.args, ('PUT', '/v1/config/generic.lab'))
            kwargs = connection.request.call_args.kwargs
            self.assertEqual(json.loads(kwargs['body']), {'entries': entries})
            self.assertEqual(kwargs['headers']['If-None-Match'], '*')
            self.assertEqual(kwargs['headers']['Authorization'], 'Bearer fake-old')
            reader.write_text('fake-new')
            client.get_many('robot.vision.stream:1', ['one', 'two'])
            self.assertEqual(connection.request.call_args.args,
                             ('GET', '/v1/config/robot.vision.stream:1?key=one&key=two'))
            self.assertEqual(connection.request.call_args.kwargs['headers']['Authorization'], 'Bearer fake-new')

    def test_cli_protected_reads_require_private_new_output(self):
        args = ['--url', 'https://config.example', 'get', 'generic.lab', 'secret']
        with tempfile.TemporaryDirectory() as tmp, patch('biomerte.configuration_cli.ConfigurationClient') as client:
            client.return_value.get.return_value = {'visibility': 'protected', 'value': 'test-string'}
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit):
                    main(args)
                path = Path(tmp) / 'new.json'
                self.assertEqual(main(args + ['--output', str(path)]), 0)
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
                self.assertEqual(json.loads(path.read_text()), 'test-string')
                with self.assertRaises(SystemExit):
                    main(args + ['--output', str(path)])
            self.assertNotIn('test-string', out.getvalue() + err.getvalue())

    def test_offline_capability_client_from_request_to_private_output(self):
        from biomerte.configuration_service import ConfigurationStore
        from secrets import token_urlsafe
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            token, writer = token_urlsafe(48), token_urlsafe(48)
            namespace = 'generic.private'
            server = ConfigurationStore(root / 'state', token_urlsafe(48), writer, {namespace: token})
            server.put(namespace, 'api_key', 'fixture-secret', 'protected', writer)
            reader = root / 'reader'
            reader.write_text(token)
            base = ['--key-file', str(reader)]
            context, status, value = (root / name for name in ('context', 'status.json', 'value.json'))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                main(base + ['seal-request', namespace, 'api_key', '--context', str(context)])
            inputs = json.loads(out.getvalue())
            self.assertEqual(set(inputs), {'kid', 'envelope'})
            reply = server.sealed_read(inputs)
            status.write_text(json.dumps({'state': 'succeeded', 'result': {'result': reply}}))
            self.assertEqual(main(base + ['open-response', '--context', str(context), '--file', str(status),
                                          '--output', str(value)]), 0)
            self.assertEqual(json.loads(value.read_text()), 'fixture-secret')
            self.assertEqual(stat.S_IMODE(value.stat().st_mode), 0o600)
            for private in (token, 'fixture-secret', namespace, 'api_key'):
                self.assertNotIn(private, out.getvalue() + status.read_text())
