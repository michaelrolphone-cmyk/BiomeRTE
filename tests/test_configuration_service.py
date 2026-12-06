import concurrent.futures
import http.client
import json
import os
import stat
import tempfile
import threading
import unittest
from pathlib import Path

from biomerte.configuration_envelope import open_response, seal_request
from biomerte.configuration_service import ConfigError, ConfigurationServer, ConfigurationStore, MAX_VALUE


class ConfigurationServiceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.state = Path(self.directory.name)
        self.reader, self.writer, self.scoped = ("test-" + letter * 40 for letter in ("r", "w", "s"))
        self.store = self.open_store()
        self.server = ConfigurationServer(("127.0.0.1", 0), self.store)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        self.thread.start()
        self.addCleanup(self.stop_server)

    def open_store(self):
        return ConfigurationStore(self.state, self.reader, self.writer, {"vision:1": self.scoped})

    def stop_server(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def request(self, method, path, token=None, body=None, headers=None):
        request_headers = dict(headers or {})
        if token:
            request_headers["Authorization"] = "Bearer " + token
        if body is not None:
            body = json.dumps(body).encode()
            request_headers["Content-Type"] = "application/json"
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=3)
        try:
            conn.request(method, path, body, request_headers)
            response = conn.getresponse()
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def test_public_protected_and_namespace_scoped_readers(self):
        for ns, key, value in [("vision:1", "fps", 5), ("vision:1", "apiKey", "private"),
                               ("generic.vault", "settings", {"providerToken": "other"})]:
            status, metadata = self.request("PUT", f"/v1/config/{ns}/{key}", self.writer, {"value": value})
            self.assertEqual(status, 201)
            self.assertNotIn("value", metadata)
        self.assertEqual(self.request("GET", "/v1/config/vision%3A1/fps")[1]["value"], 5)
        absent = self.request("GET", "/v1/config/vision:1/missing")
        self.assertEqual(absent, (404, {"error": "not_found"}))
        self.assertEqual(self.request("GET", "/v1/config/vision:1/apiKey"), absent)
        self.assertEqual(self.request("GET", "/v1/config/generic.vault/settings", self.scoped), absent)
        self.assertEqual(self.request("GET", "/v1/config/vision:1/apiKey", self.scoped)[1]["value"], "private")
        self.assertEqual(self.request("GET", "/v1/config/generic.vault/settings", self.reader)[1]["visibility"], "protected")
        for token in (None, self.scoped):
            self.assertEqual(self.request("GET", "/v1/config", token)[1]["namespaces"], ["vision:1"])
        self.assertEqual(self.request("GET", "/v1/config", self.reader)[1]["namespaces"], ["generic.vault", "vision:1"])
        public = self.request("GET", "/v1/config/vision:1")[1]["entries"]
        self.assertEqual(public, [{"key": "fps", "visibility": "public"}])
        for token, status in ((None, 401), (self.reader, 403), (self.scoped, 403)):
            self.assertEqual(self.request("PUT", "/v1/config/vision:1/fps", token, {"value": 1})[0], status)
            self.assertEqual(self.request("DELETE", "/v1/config/vision:1/fps", token)[0], status)
        self.assertEqual(self.request("GET", "/v1/config/vision:1/fps", "wrong")[0], 401)
        self.assertEqual(self.request("DELETE", "/v1/config/vision:1/apiKey", self.writer),
                         (200, {"namespace": "vision:1", "key": "apiKey", "deleted": True}))

    def test_sealed_read_endpoint_accepts_only_an_envelope(self):
        self.store.put("vision:1", "token", "value-never-in-response-body", "protected", self.writer)
        wire, nonce = seal_request(self.scoped, "vision:1", "token")
        status, sealed = self.request("POST", "/v1/config/sealed-read", body=wire)
        self.assertEqual(status, 200)
        self.assertEqual(set(sealed), {"envelope"})
        self.assertEqual(open_response(self.scoped, sealed, "vision:1", "token", nonce)["value"],
                         "value-never-in-response-body")
        self.assertEqual(self.request("POST", "/v1/config/sealed-read", self.scoped, wire)[0], 400)
        self.assertEqual(self.request("POST", "/v1/config/sealed-read", body={"token": self.reader})[0], 401)
        self.assertEqual(self.request("POST", "/v1/config/sealed-read?key=extra", body=wire)[0], 404)
        self.assertEqual(self.request("POST", "/v1/config/vision:1/token", self.writer, {"value": 0})[0], 404)
        self.assertEqual(self.request("POST", "/v1/config/sealed-read", body={"envelope": "x" * 5000})[0], 413)

    def test_classification_and_explicit_downgrade(self):
        path = "/v1/config/generic.calendar/settings"
        self.assertEqual(self.request("PUT", path, self.writer, {"value": "v1", "visibility": "protected"})[0], 201)
        self.assertEqual(self.request("PUT", path, self.writer, {"value": "v2"})[1]["visibility"], "protected")
        self.assertEqual(self.request("PUT", path, self.writer, {"value": "v3", "visibility": "public"})[0], 409)
        self.assertEqual(self.request("GET", path, self.reader)[1]["value"], "v2")
        body = {"value": [{"client-secret": "test"}], "visibility": "public", "declassify": True}
        self.assertEqual(self.request("PUT", path, self.writer, body)[0], 400)
        body["value"] = []
        self.assertEqual(self.request("PUT", path, self.writer, body)[1]["visibility"], "public")
        self.assertEqual(self.request("GET", path)[1]["value"], [])

    def test_nested_keys_and_ordinary_model_limits(self):
        path = "/v1/config/lmstudio"
        body = {"value": {"api": {"key": "nested-credential"}}}
        self.assertEqual(self.request("PUT", path + "/connection", self.writer, body)[1]["visibility"], "protected")
        body = {"value": {"max_tokens": 128, "token_budget": "256", "tokens_per_second": 10.5}}
        self.assertEqual(self.request("PUT", path + "/inference", self.writer, body)[1]["visibility"], "public")
        self.assertEqual(self.request("GET", path + "/inference")[1]["value"], body["value"])

    def test_batch_import_rollback_snapshot_and_cursors(self):
        path = "/v1/config/router"
        entries = [{"key": "public", "value": {"peers": 1}}, {"key": "credentials", "value": {"token": "sentinel"}}]
        status, result = self.request("PUT", path, self.writer, {"entries": entries}, {"If-None-Match": "*"})
        self.assertEqual(status, 201)
        self.assertNotIn("sentinel", str(result))
        blocked = [{"key": "new", "value": "a"}, entries[1]]
        self.assertEqual(self.request("PUT", path, self.writer, {"entries": blocked}, {"If-None-Match": "*"})[0], 412)
        self.assertEqual(self.request("GET", path + "/new", self.reader)[0], 404)
        self.assertEqual(self.request("GET", path + "?key=public&key=credentials")[0], 404)
        status, result = self.request("GET", path + "?key=public&key=credentials", self.reader)
        self.assertEqual(status, 200)
        self.assertEqual([e["value"] for e in result["entries"]], [e["value"] for e in entries])
        self.assertEqual(self.request("GET", path + "?limit=1")[1]["next_after"], None)
        page = self.request("GET", path + "?limit=1", self.reader)[1]
        self.assertEqual(page["next_after"], "credentials")
        self.assertEqual(self.request("GET", path + "?after=credentials&limit=1", self.reader)[1]["entries"],
                         [{"key": "public", "visibility": "public"}])

    def test_create_only_concurrent_writers(self):
        def attempt(n):
            try:
                self.store.put_many("worker", [{"key": "interval", "value": n}], self.writer, create_only=True)
                return 201
            except ConfigError as error:
                return error.status
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(attempt, range(8)))
        self.assertCountEqual(results, [201] + [412] * 7)

    def test_encrypted_restart_and_key_independence(self):
        sentinel = "unique-value-in-rest-and-transport-regression"
        self.store.put("generic.demo", "secret", sentinel, "protected", self.writer)
        for f in self.state.iterdir():
            self.assertNotIn(sentinel.encode(), f.read_bytes())
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        # Replacing bootstrap credentials does not require re-encrypting the state.
        reopened = ConfigurationStore(self.state, "R" * 40, "W" * 40)
        self.assertEqual(reopened.get("generic.demo", "secret", "R" * 40)["value"], sentinel)
        with self.assertRaises(ConfigError):
            reopened.get("generic.demo", "secret", self.reader)
        key = self.state / "storage.key"
        key.write_bytes(os.urandom(32))
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.open_store()
        key.unlink()
        with self.assertRaisesRegex(ValueError, "original storage.key"):
            self.open_store()

    def test_rejects_malformed_paths_or_queries_and_oversized_values(self):
        for path in ("/v1/config/%2e%2e/name", "/v1/config/alpha%2fbeta/name", "/v1/config//name",
                     "/v1/config/test/bad%00", "/v1/config/test/n?access_token=hidden",
                     "/v1/config/test?after=x&after=y", "/v1/config/test?limit=101",
                     "/v1/config/test?key=a&key=a"):
            with self.subTest(path=path):
                self.assertEqual(self.request("GET", path)[0], 400)
        self.assertEqual(self.request("PUT", "/v1/config/test/size", self.writer, {"value": "x" * MAX_VALUE})[0], 413)

    def test_key_file_validation(self):
        for read, write, readers in (("", self.writer, {}), (self.reader, self.reader, {}),
                                     (self.reader, self.writer, {"a": self.reader})):
            with self.assertRaises(ValueError):
                ConfigurationStore(self.state, read, write, readers)


if __name__ == "__main__":
    unittest.main()
