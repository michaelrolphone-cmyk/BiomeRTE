"""End-to-end authenticated configuration reads carried in durable capability receipts."""
import base64
import json
import re
import secrets

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

TTL_SECONDS = 300
MAX_REQUEST_ENVELOPE = 4096
MAX_RESPONSE_ENVELOPE = 192 * 1024
HEX_ID = re.compile(r"[0-9a-f]{64}")
FERNET_TOKEN = re.compile(r"[A-Za-z0-9_-]+={0,2}")
SALT = b"BiomeRTE/config.protected.get:1/envelope/v1"


class EnvelopeError(ValueError):
    """Safe to report without disclosing request coordinates, credentials, or values."""


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def _token(value, limit):
    if (not isinstance(value, str) or not 1 <= len(value) <= limit
            or not FERNET_TOKEN.fullmatch(value)):
        raise EnvelopeError("Invalid configuration envelope")
    # Fernet's decoder accepts noncanonical padding. Permit one canonical wire
    # representation per authenticated token so a changed token is always rejected.
    data = value.encode("ascii")
    try:
        raw = base64.b64decode(data, altchars=b"-_", validate=True)
        # Fernet v0x80: version, timestamp, IV, one or more AES-CBC blocks, HMAC.
        if (base64.urlsafe_b64encode(raw) != data or len(raw) < 73 or raw[0] != 0x80
                or (len(raw) - 57) % 16):
            raise ValueError
    except ValueError:
        raise EnvelopeError("Invalid configuration envelope") from None
    return data


def valid_envelope(value, maximum):
    """Check the public framing and resource bounds before forwarding ciphertext."""
    try:
        _token(value, maximum)
    except EnvelopeError:
        return False
    return True


def _decrypt(cipher, token):
    try:
        result = json.loads(cipher.decrypt(token, ttl=TTL_SECONDS))
        if not isinstance(result, dict):
            raise ValueError
        return result
    except (InvalidToken, ValueError, RecursionError):
        raise EnvelopeError("Invalid or expired configuration envelope") from None


class EnvelopeKeys:
    def __init__(self, bearer):
        if not isinstance(bearer, str) or not re.fullmatch(r"[!-~]{32,512}", bearer):
            raise EnvelopeError("Invalid configuration access key")

        def derive(purpose):
            return HKDF(algorithm=hashes.SHA256(), length=32, salt=SALT,
                        info=purpose).derive(bearer.encode("ascii"))

        self.kid = derive(b"lookup-id").hex()
        self.request = Fernet(base64.urlsafe_b64encode(derive(b"read-request")))
        self.response = Fernet(base64.urlsafe_b64encode(derive(b"read-response")))

    def open_request(self, envelope):
        wire = _token(envelope, MAX_REQUEST_ENVELOPE)
        request = _decrypt(self.request, wire)
        if (set(request) != {"namespace", "key", "nonce"}
                or not all(isinstance(v, str) for v in request.values())
                or not HEX_ID.fullmatch(request["nonce"])):
            raise EnvelopeError("Invalid configuration request")
        return request, self.request.extract_timestamp(wire)

    def seal_response(self, request, issued_at, record):
        # Re-reading with the same captured request cannot renew its expiry.
        data = _json(dict(request=request, record=record))
        envelope = self.response.encrypt_at_time(data, current_time=issued_at).decode("ascii")
        if len(envelope) > MAX_RESPONSE_ENVELOPE:
            raise EnvelopeError("Configuration response exceeds envelope limit")
        return {"envelope": envelope}


def seal_request(token, namespace, key):
    """Return the only fields to send to cap.invoke, and the nonce to retain locally."""
    if not all(isinstance(v, str) and 1 <= len(v) <= 192 and v.isascii() for v in (namespace, key)):
        raise EnvelopeError("Invalid configuration address")
    keys = EnvelopeKeys(token)
    nonce = secrets.token_hex(32)
    request = dict(namespace=namespace, key=key, nonce=nonce)
    envelope = keys.request.encrypt(_json(request)).decode("ascii")
    return {"kid": keys.kid, "envelope": envelope}, nonce


def open_response(token, response, namespace, key, nonce):
    """Authenticate and correlate a capability receipt before returning its plaintext."""
    if not isinstance(response, dict) or set(response) != {"envelope"}:
        raise EnvelopeError("Invalid configuration response")
    wire = _token(response["envelope"], MAX_RESPONSE_ENVELOPE)
    decoded = _decrypt(EnvelopeKeys(token).response, wire)
    if (set(decoded) != {"request", "record"}
            or decoded["request"] != dict(namespace=namespace, key=key, nonce=nonce)):
        raise EnvelopeError("Configuration response does not match the request")
    record = decoded["record"]
    if record == {"error": "not_found"}:
        return record
    if (not isinstance(record, dict) or set(record) != {"namespace", "key", "value", "visibility"}
            or record["namespace"] != namespace or record["key"] != key
            or record["visibility"] not in ("protected", "public")):
        raise EnvelopeError("Invalid configuration record")
    return record
