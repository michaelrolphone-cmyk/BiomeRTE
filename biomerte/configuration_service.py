"""Serve durable namespaced configuration with public, reader and writer access."""
import argparse
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import sqlite3
import ssl
import tempfile
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .configuration_envelope import EnvelopeError, EnvelopeKeys, HEX_ID, MAX_REQUEST_ENVELOPE

MAX_VALUE = 64 * 1024
MAX_BODY = 512 * 1024
MAX_ENTRIES = 100
_NAME = r"[A-Za-z0-9][A-Za-z0-9_-]*(?:\.[A-Za-z0-9][A-Za-z0-9_-]*)*"
NAMESPACE = re.compile(_NAME + r"(?::[0-9]+)?")
KEY = re.compile(_NAME)
CREDENTIAL = re.compile(
    r"(?:^|_)(?:secrets?|passwords?|passphrases?|passwd|credentials?|tokens?|"
    r"api_?keys?|access_?keys?|private_?keys?|signing_?keys?|authorization|"
    r"auth_?keys?|bearer_?keys?|provider_?keys?|controller_?keys?|shared_?keys?)(?:_|$)"
)


class ConfigError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


def name(value, pattern):
    if not isinstance(value, str) or len(value) > 192 or not pattern.fullmatch(value):
        raise ConfigError(400, "invalid_name")
    return value


def valid_token(token):
    return isinstance(token, str) and re.fullmatch(r"[!-~]{32,512}", token) is not None


def sensitive_name(field, value):
    snake = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", field)
    normalized = re.sub(r"[^a-z0-9]+", "_", snake.lower())
    if normalized in ("max_tokens", "max_output_tokens", "max_input_tokens", "token_budget",
                      "tokens_per_second", "tokens_per_minute", "token_limit", "context_tokens"):
        if type(value) in (int, float) or (isinstance(value, str) and value.isdecimal()):
            return False
    return normalized == "key" or bool(CREDENTIAL.search(normalized))


def sensitive_fields(field, value):
    if sensitive_name(field, value):
        return True
    if isinstance(value, dict):
        return any(sensitive_fields(k, v) for k, v in value.items())
    if isinstance(value, list):
        return any(sensitive_fields("", item) for item in value)
    return False


def read_storage_key(state, database):
    path = state / "storage.key"
    if not path.exists():
        if database.exists() and not path.exists():
            raise ValueError("Existing configuration database requires its original storage.key")
        # Publish the *complete* key before any process can create the database.
        with tempfile.NamedTemporaryFile(dir=state) as tmp:
            tmp.write(os.urandom(32))
            tmp.flush()
            os.fsync(tmp.fileno())
            try:
                os.link(tmp.name, path)
            except FileExistsError:
                pass
            else:
                directory = os.open(state, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
    key = path.read_bytes()
    if len(key) != 32:
        raise ValueError("Invalid configuration storage key")
    return key


class ConfigurationStore:
    def __init__(self, path, read_key, write_key, readers=None):
        """Keep the database and its AES key together on the private state volume."""
        self.readers = dict(readers or {})
        for namespace in self.readers:
            name(namespace, NAMESPACE)
        keys = [read_key, write_key, *self.readers.values()]
        if not all(valid_token(k) for k in keys) or len(set(keys)) != len(keys):
            raise ValueError("Distinct printable bootstrap keys of at least 32 characters are required")
        # Store only digests in the lookup table and drop the plaintext bindings.
        self.readers = {self._digest(token): ns for ns, token in self.readers.items()}
        self.read_key = self._digest(read_key)
        self.write_key = self._digest(write_key)
        self.sealed_readers = {}
        for bearer in keys:
            envelope_keys = EnvelopeKeys(bearer)
            self.sealed_readers[envelope_keys.kid] = (envelope_keys, self._access(bearer))
        state = Path(path)
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.database = state / "config.sqlite3"
        key = read_storage_key(state, self.database)
        self.cipher = AESGCM(key)
        fd = os.open(self.database, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        os.chmod(self.database, 0o600)
        with closing(self._open()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS storage_identity (id INTEGER PRIMARY KEY CHECK (id=1), digest BLOB NOT NULL)")
            digest = hmac.digest(key, b"biomerte-config-store/1", "sha256")
            db.execute("INSERT OR IGNORE INTO storage_identity VALUES(1,?)", (digest,))
            if db.execute("SELECT digest FROM storage_identity WHERE id=1").fetchone()[0] != digest:
                raise ValueError("Configuration storage key does not match the database")
            db.execute("""CREATE TABLE IF NOT EXISTS settings (
                namespace TEXT NOT NULL, key TEXT NOT NULL, visibility TEXT NOT NULL,
                value BLOB NOT NULL, PRIMARY KEY (namespace, key)) WITHOUT ROWID""")

    def _open(self):
        return sqlite3.connect(self.database, timeout=10)

    @staticmethod
    def _digest(token):
        return hashlib.sha256(token.encode("ascii")).digest()

    def _access(self, token):
        if token is None:
            return None
        if valid_token(token):
            digest = self._digest(token)
            if hmac.compare_digest(digest, self.write_key) or hmac.compare_digest(digest, self.read_key):
                return "*"  # A literal '*' cannot be a namespace.
            if digest in self.readers:
                return self.readers[digest]
        raise ConfigError(401, "invalid_credentials")

    def require_writer(self, token):
        if token is None:
            raise ConfigError(401, "writer_required")
        self._access(token)
        if not hmac.compare_digest(self._digest(token), self.write_key):
            raise ConfigError(403, "writer_required")

    @staticmethod
    def _aad(namespace, key, visibility):
        return "\0".join(("biomerte-config/1", namespace, key, visibility)).encode("ascii")

    def _read(self, db, namespace, key, access):
        name(key, KEY)
        row = db.execute("SELECT visibility,value FROM settings WHERE namespace=? AND key=?",
                         (namespace, key)).fetchone()
        if row is None or (row[0] != "public" and access not in ("*", namespace)):
            raise ConfigError(404, "not_found")
        visibility, blob = row
        value = self.cipher.decrypt(blob[:12], blob[12:], self._aad(namespace, key, visibility))
        return dict(namespace=namespace, key=key, value=json.loads(value), visibility=visibility)

    def sealed_read(self, packet):
        if (not isinstance(packet, dict) or set(packet) != {"kid", "envelope"}
                or not isinstance(packet["kid"], str) or not HEX_ID.fullmatch(packet["kid"])):
            raise ConfigError(401, "invalid_envelope")
        grant = self.sealed_readers.get(packet["kid"])
        if grant is None:
            raise ConfigError(401, "invalid_envelope")
        envelope_keys, access = grant
        try:
            request, issued_at = envelope_keys.open_request(packet["envelope"])
            namespace = name(request["namespace"], NAMESPACE)
            key = name(request["key"], KEY)
        except (EnvelopeError, ConfigError):
            raise ConfigError(401, "invalid_envelope") from None
        try:
            with closing(self._open()) as db:
                record = self._read(db, namespace, key, access)
        except ConfigError as error:
            if error.status != 404:
                raise
            record = {"error": "not_found"}
        return envelope_keys.seal_response(request, issued_at, record)

    def get_many(self, namespace, keys, token=None):
        name(namespace, NAMESPACE)
        access = self._access(token)
        if not 1 <= len(keys) <= MAX_ENTRIES or len(set(keys)) != len(keys):
            raise ConfigError(400, "invalid_entries")
        with closing(self._open()) as db:
            db.execute("BEGIN")  # One read snapshot even as a writer rotates related values.
            entries = [self._read(db, namespace, k, access) for k in keys]
        return dict(namespace=namespace, entries=entries)

    def get(self, namespace, key, token=None):
        return self.get_many(namespace, [key], token)["entries"][0]

    def list(self, namespace=None, token=None, after="", limit=100):
        access = self._access(token)
        if type(limit) is not int or not 1 <= limit <= MAX_ENTRIES:
            raise ConfigError(400, "invalid_limit")
        if namespace is not None:
            name(namespace, NAMESPACE)
        if after:
            name(after, KEY if namespace is not None else NAMESPACE)
        where = "(visibility='public' OR ?='*' OR namespace=?)"
        args = (access, access)
        if namespace is None:
            sql = "SELECT DISTINCT namespace FROM settings WHERE " + where + " AND namespace>? ORDER BY namespace LIMIT ?"
        else:
            sql = "SELECT key,visibility FROM settings WHERE " + where + " AND namespace=? AND key>? ORDER BY key LIMIT ?"
            args += (namespace,)
        with closing(self._open()) as db:
            rows = db.execute(sql, args + (after, limit + 1)).fetchall()
        cursor = rows[limit-1][0] if len(rows) > limit else None
        if namespace is None:
            return dict(namespaces=[r[0] for r in rows[:limit]], next_after=cursor)
        return dict(namespace=namespace, entries=[dict(key=k, visibility=v) for k, v in rows[:limit]], next_after=cursor)

    def _put_entry(self, db, namespace, entry, create_only):
        if (not isinstance(entry, dict) or "value" not in entry or
                entry.keys() - {"key", "value", "visibility", "declassify"}):
            raise ConfigError(400, "invalid_entry")
        key = name(entry.get("key"), KEY)
        value = entry["value"]
        old = db.execute("SELECT visibility FROM settings WHERE namespace=? AND key=?", (namespace, key)).fetchone()
        if old is not None and create_only:
            raise ConfigError(412, "already_exists")
        try:
            wire = json.dumps(value, allow_nan=False, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(wire) > MAX_VALUE:
                raise ConfigError(413, "value_too_large")
            sensitive = sensitive_fields(key, value)
        except (RecursionError, ValueError, TypeError, AttributeError):
            raise ConfigError(400, "invalid_value") from None
        visibility = entry.get("visibility", old[0] if old else ("protected" if sensitive else "public"))
        if visibility not in ("public", "protected") or type(entry.get("declassify", False)) is not bool:
            raise ConfigError(400, "invalid_visibility")
        if sensitive and visibility == "public":
            raise ConfigError(400, "protected_visibility_required")
        if old and old[0] == "protected" and visibility == "public" and not entry.get("declassify"):
            raise ConfigError(409, "explicit_declassification_required")
        nonce = os.urandom(12)
        blob = nonce + self.cipher.encrypt(nonce, wire, self._aad(namespace, key, visibility))
        db.execute("INSERT OR REPLACE INTO settings VALUES(?,?,?,?)", (namespace, key, visibility, blob))
        return dict(namespace=namespace, key=key, visibility=visibility), old is None

    def put_many(self, namespace, entries, token, create_only=False):
        self.require_writer(token)
        name(namespace, NAMESPACE)
        if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_ENTRIES:
            raise ConfigError(400, "invalid_entries")
        seen = set()
        result = []
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            created_all = True
            for entry in entries:
                metadata, created = self._put_entry(db, namespace, entry, create_only)
                if metadata["key"] in seen:
                    raise ConfigError(400, "duplicate_key")
                seen.add(metadata["key"])
                result.append(metadata)
                created_all = created_all and created
        return dict(namespace=namespace, entries=result), created_all

    def put(self, namespace, key, value, visibility, token):
        entries = [dict(key=key, value=value, visibility=visibility)]
        return self.put_many(namespace, entries, token)[0]["entries"][0]

    def delete(self, namespace, key, token):
        self.require_writer(token)
        name(namespace, NAMESPACE)
        name(key, KEY)
        with closing(self._open()) as db, db:
            removed = db.execute("DELETE FROM settings WHERE namespace=? AND key=?", (namespace, key)).rowcount
            if not removed:
                raise ConfigError(404, "not_found")
        return dict(namespace=namespace, key=key, deleted=True)


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate JSON property")
        obj[key] = value
    return obj


class ConfigurationHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        # The request line can contain private names or an accidentally supplied key.
        pass

    def _send(self, status, body):
        data = json.dumps(body, separators=(",", ":"), ensure_ascii=True).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _token(self):
        headers = self.headers.get_all("Authorization") or []
        if not headers:
            return None
        if not isinstance(self.connection, ssl.SSLSocket) and not ipaddress.ip_address(self.client_address[0]).is_loopback:
            raise ConfigError(403, "secure_transport_required")
        if len(headers) != 1:
            raise ConfigError(401, "invalid_credentials")
        scheme, _, token = headers[0].partition(" ")
        if scheme.lower() != "bearer" or not valid_token(token):
            raise ConfigError(401, "invalid_credentials")
        return token

    def _body(self, max_bytes=MAX_BODY):
        if self.headers.get_content_type() != "application/json":
            raise ConfigError(415, "json_required")
        lengths = self.headers.get_all("Content-Length") or []
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,12}", lengths[0]):
            raise ConfigError(400, "invalid_length")
        length = int(lengths[0])
        if length > max_bytes:
            raise ConfigError(413, "request_too_large")
        try:
            doc = json.loads(self.rfile.read(length).decode("utf-8"), object_pairs_hook=unique_object)
        except (ValueError, RecursionError):
            raise ConfigError(400, "invalid_json") from None
        if not isinstance(doc, dict):
            raise ConfigError(400, "invalid_entry")
        return doc

    def _dispatch(self):
        try:
            parts = urlsplit(self.path)
        except ValueError:
            raise ConfigError(400, "invalid_path") from None
        if parts.scheme or parts.netloc or parts.fragment:
            raise ConfigError(400, "invalid_path")
        if self.command == "GET" and self.path == "/healthz":
            return 200, {"ok": True}
        if self.command == "POST":
            if self.path != "/v1/config/sealed-read":
                raise ConfigError(404, "not_found")
            if self.headers.get_all("Authorization"):
                raise ConfigError(400, "sealed_authentication_required")
            return 200, self.server.store.sealed_read(self._body(MAX_REQUEST_ENVELOPE + 256))
        segments = parts.path.split("/")
        if segments[:3] != ["", "v1", "config"] or len(segments) > 5:
            raise ConfigError(404, "not_found")
        namespace = name(unquote(segments[3]), NAMESPACE) if len(segments) > 3 else None
        key = name(unquote(segments[4]), KEY) if len(segments) > 4 else None
        token = self._token()
        store = self.server.store
        if self.command == "GET":
            if key is not None:
                if parts.query:
                    raise ConfigError(400, "invalid_query")
                return 200, store.get(namespace, key, token)
            try:
                args = parse_qs(parts.query, keep_blank_values=True, strict_parsing=True, max_num_fields=MAX_ENTRIES)
                if set(args) == {"key"} and namespace is not None:
                    return 200, store.get_many(namespace, args["key"], token)
                if args.keys() - {"after", "limit"} or any(len(v) != 1 for v in args.values()):
                    raise ValueError
                limit = int(args.get("limit", ["100"])[0])
            except ValueError:
                raise ConfigError(400, "invalid_query") from None
            return 200, store.list(namespace, token, args.get("after", [""])[0], limit)
        if parts.query or namespace is None:
            raise ConfigError(400, "invalid_path")
        store.require_writer(token)
        if self.command == "DELETE":
            return 200, store.delete(namespace, key, token)
        condition = self.headers.get_all("If-None-Match") or []
        if condition and condition != ["*"]:
            raise ConfigError(400, "invalid_precondition")
        doc = self._body()
        if key is None:
            if set(doc) != {"entries"}:
                raise ConfigError(400, "invalid_entries")
            entries = doc["entries"]
        else:
            if "key" in doc:
                raise ConfigError(400, "invalid_entry")
            entries = [dict(doc, key=key)]
        result, created = store.put_many(namespace, entries, token, bool(condition))
        return (201 if created else 200), (result if key is None else result["entries"][0])

    def _handle(self):
        try:
            status, body = self._dispatch()
        except ConfigError as error:
            status, body = error.status, {"error": error.code}
        except (OSError, sqlite3.OperationalError):
            status, body = 503, {"error": "storage_unavailable"}
        except Exception as error:
            logging.error("Configuration request failed (%s)", type(error).__name__)
            status, body = 500, {"error": "internal_error"}
        self._send(status, body)

    do_GET = do_PUT = do_DELETE = do_POST = _handle


class ConfigurationServer(ThreadingHTTPServer):
    def __init__(self, address, store, tls=None):
        self.store = store
        self.tls = tls
        super().__init__(address, ConfigurationHandler)

    def finish_request(self, request, client_address):
        request.settimeout(15)
        if self.tls is None:
            super().finish_request(request, client_address)
            return
        # Perform the TLS handshake in the request thread, away from the accept loop.
        try:
            with self.tls.wrap_socket(request, server_side=True) as secured:
                super().finish_request(secured, client_address)
                # Send TLS close_notify before closing the TCP connection. In particular,
                # an early HTTP denial may coincide with the client's final upload record.
                secured.settimeout(1)
                secured.unwrap().close()
        except (ssl.SSLError, OSError):
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8788)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--read-key-file", type=Path, required=True)
    parser.add_argument("--write-key-file", type=Path, required=True)
    parser.add_argument("--reader-keys-file", type=Path)
    parser.add_argument("--tls-cert", type=Path)
    parser.add_argument("--tls-key", type=Path)
    args = parser.parse_args()
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("Supply both --tls-cert and --tls-key")
    tls = None
    if args.tls_cert:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(args.tls_cert, args.tls_key)
    readers = {}
    if args.reader_keys_file:
        readers = json.loads(args.reader_keys_file.read_bytes(), object_pairs_hook=unique_object)
        if not isinstance(readers, dict):
            parser.error("Namespace readers must be a JSON object")
    store = ConfigurationStore(args.state, args.read_key_file.read_text().strip(),
                               args.write_key_file.read_text().strip(), readers)
    with ConfigurationServer((args.host, args.port), store, tls) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
