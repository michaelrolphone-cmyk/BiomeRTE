import tempfile
import unittest
from unittest.mock import patch

from biomerte import identity
from biomerte.store import Fault


class VerifierTests(unittest.TestCase):
    def test_native_and_cli_share_envelope_and_failure_semantics(self):
        if identity.serialization is None:
            self.skipTest('in-process verifier unavailable')
        with tempfile.TemporaryDirectory() as tmp:
            path = tmp + '/key'
            pem = identity.generate(path)
            payload = {'site': 'local', 'id': 'a', 'arguments': {'value': 'café'}}
            sig = identity.sign(path, payload)
            with patch.object(identity, '_verify_cli', side_effect=AssertionError('unexpected subprocess')):
                identity.verify(pem, sig, payload)
                with self.assertRaisesRegex(Fault, 'OpenSSL operation failed'):
                    identity.verify(pem, sig, dict(payload, id='b'))
            with patch.object(identity, 'serialization', None):
                identity.verify(pem, sig, payload)
                with self.assertRaisesRegex(Fault, 'OpenSSL operation failed'):
                    identity.verify(pem, sig, dict(payload, id='b'))

    def test_legacy_pem_encoding_uses_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = tmp + '/key'
            pem = identity.generate(path).replace('\n','\r\n')
            payload = {'action': 'read'}
            identity.verify(pem, identity.sign(path, payload), payload)
