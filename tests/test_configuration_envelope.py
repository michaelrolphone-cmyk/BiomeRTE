import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from cryptography.fernet import InvalidToken
from biomerte.configuration_envelope import (EnvelopeError, EnvelopeKeys, MAX_RESPONSE_ENVELOPE,
                                            TTL_SECONDS, open_response, seal_request, valid_envelope)
from biomerte.configuration_service import ConfigError, ConfigurationStore, MAX_VALUE


class ConfigurationEnvelopeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.reader = "fake-global-reader-" * 3
        self.writer = "fake-global-writer-" * 3
        self.scoped = "fake-namespace-reader-" * 3
        self.ns = "git.mcp.call:1"
        self.key = "personal-access-token"
        self.secret = "fake-integration-canary-" * 3
        self.store = ConfigurationStore(Path(self.temp.name), self.reader, self.writer, {self.ns: self.scoped})
        for namespace in (self.ns, "camera"):
            self.store.put(namespace, self.key, self.secret, "protected", self.writer)

    def read(self, bearer, namespace, key):
        wire, nonce = seal_request(bearer, namespace, key)
        packet = self.store.sealed_read(wire)
        for visible in (wire, packet):
            text = json.dumps(visible)
            for private in (self.reader, self.writer, self.scoped, self.secret, namespace, key, nonce):
                self.assertNotIn(private, text)
        return open_response(bearer, packet, namespace, key, nonce)

    def test_scopes_and_absence(self):
        for bearer in (self.reader, self.writer, self.scoped):
            self.assertEqual(self.read(bearer, self.ns, self.key)["value"], self.secret)
        self.assertEqual(self.read(self.reader, "camera", self.key)["value"], self.secret)
        absent = self.read(self.scoped, self.ns, "missing")
        self.assertEqual(absent, {"error": "not_found"})
        self.assertEqual(self.read(self.scoped, "camera", self.key), absent)

    def test_tampering_framing_and_unknown_credentials(self):
        request, nonce = seal_request(self.reader, self.ns, self.key)
        reply = self.store.sealed_read(request)
        replacement = list(request["envelope"])
        replacement[27] = "a" if replacement[27] != "a" else "b"
        corrupted = "".join(replacement)
        other, _ = seal_request("unregistered-key-" * 3, self.ns, self.key)
        for packet in (other, dict(request, envelope=corrupted), dict(request, envelope=request["envelope"] + "="),
                       dict(request, kid="0" * 64), dict(request, envelope=self.reader),
                       dict(request, envelope="A" * 4097), dict(request, extra="forbidden")):
            with self.assertRaises(ConfigError) as error:
                self.store.sealed_read(packet)
            self.assertEqual((error.exception.status, error.exception.code), (401, "invalid_envelope"))
        for packet in ({"envelope": corrupted}, {"envelope": reply["envelope"] + "="}, dict(reply, value=self.secret)):
            with self.assertRaises(EnvelopeError):
                open_response(self.reader, packet, self.ns, self.key, nonce)

    def test_binding_and_distinct_derived_keys(self):
        request, nonce = seal_request(self.reader, self.ns, self.key)
        response = self.store.sealed_read(request)
        _, other_nonce = seal_request(self.reader, self.ns, self.key)
        for bearer, ns, k, n in ((self.reader, self.ns, self.key, other_nonce),
                                  (self.reader, "camera", self.key, nonce), (self.reader, self.ns, "other", nonce),
                                  (self.writer, self.ns, self.key, nonce), (request["kid"], self.ns, self.key, nonce)):
            with self.assertRaises(EnvelopeError):
                open_response(bearer, response, ns, k, n)
        keys = EnvelopeKeys(self.reader)
        with self.assertRaises(InvalidToken):
            keys.request.decrypt(response["envelope"].encode())
        with self.assertRaises(InvalidToken):
            keys.response.decrypt(request["envelope"].encode())

    def test_replay_does_not_refresh_authentication(self):
        now = int(time.time())
        with patch("time.time", return_value=now):
            request, nonce = seal_request(self.reader, self.ns, self.key)
        with patch("time.time", return_value=now + TTL_SECONDS - 1):
            response = self.store.sealed_read(request)
            replay = self.store.sealed_read(request)
            self.assertNotEqual(response, replay)
            self.assertEqual(open_response(self.reader, replay, self.ns, self.key, nonce)["value"], self.secret)
        for current in (now + TTL_SECONDS + 1, now - 61):
            with patch("time.time", return_value=current):
                with self.assertRaises(ConfigError):
                    self.store.sealed_read(request)
                with self.assertRaises(EnvelopeError):
                    open_response(self.reader, replay, self.ns, self.key, nonce)

    def test_full_unicode_value(self):
        unicode_value = "\U0001F4E1" * ((MAX_VALUE - 2) // 4) + "ab"
        self.assertEqual(len(json.dumps(unicode_value, ensure_ascii=False).encode()), MAX_VALUE)
        self.store.put(self.ns, "unicode", unicode_value, "protected", self.writer)
        wire, nonce = seal_request(self.scoped, self.ns, "unicode")
        reply = self.store.sealed_read(wire)
        self.assertTrue(valid_envelope(reply["envelope"], MAX_RESPONSE_ENVELOPE))
        self.assertEqual(open_response(self.scoped, reply, self.ns, "unicode", nonce)["value"], unicode_value)


if __name__ == "__main__":
    unittest.main()
