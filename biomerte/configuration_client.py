"""TLS client for the standalone configuration service. Uses only the standard library."""

import http.client
import json
from pathlib import Path
import ssl
from urllib.parse import quote, urlencode, urlsplit


class ConfigurationError(RuntimeError):
    """Safe to report in provider receipts. Response bodies can contain secrets."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class ConfigurationClient:
    def __init__(self, origin, *, ca_file=None, key_file=None, timeout=5):
        try:
            url = urlsplit(origin)
            if (url.scheme != "https" or not url.hostname or url.username is not None
                    or url.password is not None or url.path not in ("", "/")
                    or url.query or url.fragment or any(c.isspace() for c in origin)):
                raise ValueError
            self.host = url.hostname
            self.port = url.port or 443
            self.context = ssl.create_default_context(cafile=ca_file)
        except (TypeError, ValueError, OSError):
            raise ConfigurationError("Expected an HTTPS configuration origin and a readable CA") from None
        self.key_file = key_file
        self.timeout = timeout

    def _request(self, method, namespace=None, key=None, *, data=None, query=None, create_only=False,
                 max_response=1024 * 1024):
        path = "/v1/config"
        for part in (namespace, key):
            if part is not None:
                if not isinstance(part, str) or not part or part in (".", "..") or "/" in part:
                    raise ConfigurationError("Invalid configuration address")
                path += "/" + quote(part, safe=":")
        if query:
            path += "?" + urlencode(query)
        headers = {"Accept": "application/json"}
        if self.key_file is not None:
            try:
                token = Path(self.key_file).read_text("ascii").strip()
                if not token or not all(33 <= ord(c) <= 126 for c in token):
                    raise ValueError
            except (ValueError, OSError):
                raise ConfigurationError("Could not load configuration access key") from None
            headers["Authorization"] = "Bearer " + token
        body = None
        if data is not None:
            try:
                body = json.dumps(data, allow_nan=False, ensure_ascii=False).encode("utf-8")
            except (TypeError, ValueError, RecursionError):
                raise ConfigurationError("Invalid configuration JSON") from None
            headers["Content-Type"] = "application/json"
        if create_only:
            headers["If-None-Match"] = "*"
        conn = http.client.HTTPSConnection(self.host, self.port, context=self.context, timeout=self.timeout)
        try:
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            if not 200 <= response.status < 300:
                raise ConfigurationError("Configuration service returned HTTP %d" % response.status, response.status)
            raw = response.read(max_response + 1)
            if len(raw) > max_response:
                raise ConfigurationError("Configuration response too large")
            record = json.loads(raw)
            if not isinstance(record, dict):
                raise ValueError
            return record
        except (http.client.HTTPException, OSError, ValueError, RecursionError):
            raise ConfigurationError("Could not read a valid configuration response over TLS") from None
        finally:
            conn.close()

    def get(self, namespace, key):
        return self._request("GET", namespace, key)

    def sealed_read(self, request):
        """Forward an encrypted read using the caller's self-authenticating envelope."""
        if self.key_file is not None:
            raise ConfigurationError("Sealed reads require a client without a bearer credential")
        return self._request("POST", "sealed-read", data=request, max_response=196608 + 1024)

    def get_many(self, namespace, keys):
        if not isinstance(keys, (tuple, list)) or not 1 <= len(keys) <= 100:
            raise ConfigurationError("Select between one and 100 configuration keys")
        # A 64 KiB UTF-8 value can triple in size when non-ASCII text is escaped.
        bound = len(keys) * (3 * 65536 + 1024) + 1024
        return self._request("GET", namespace, query=[("key", key) for key in keys], max_response=bound)

    def put_many(self, namespace, entries, *, create_only=False):
        return self._request("PUT", namespace, data={"entries": entries}, create_only=create_only)

    def list(self, namespace=None, *, after=None, limit=100):
        query = {"limit": limit}
        if after:
            query["after"] = after
        return self._request("GET", namespace, query=query)

    def put(self, namespace, key, value, *, visibility=None, create_only=False, declassify=False):
        data = {"value": value}
        if visibility is not None:
            data["visibility"] = visibility
        if declassify:
            data["declassify"] = True
        return self._request("PUT", namespace, key, data=data, create_only=create_only)

    def delete(self, namespace, key):
        return self._request("DELETE", namespace, key)
