"""Node-local key material. OpenSSL is used only for pairing and signed exchange."""
import binascii
import hashlib
from functools import lru_cache
import os
import subprocess
import tempfile
try:
    from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
except ImportError:  # Native installations may have only the OpenSSL executable.
    serialization = None

from .store import Fault, encode, b64, un64


def secret():
    return binascii.hexlify(os.urandom(32)).decode('ascii')


def write_private(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def openssl(argv, data=b''):
    p = subprocess.Popen(['openssl'] + argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE)
    out, err = p.communicate(data)
    if p.returncode:
        raise Fault('OpenSSL operation failed')
    return out


def generate(path):
    key = openssl(['genrsa', '2048'])
    write_private(path, key)
    return openssl(['rsa', '-pubout'], key).decode('ascii')


def fingerprint(pem):
    if not isinstance(pem, str) or len(pem) > 8192 or 'BEGIN PUBLIC KEY' not in pem:
        raise Fault('Expected PEM public key')
    der = openssl(['rsa', '-pubin', '-outform', 'DER', '-pubout'], pem.encode('ascii'))
    return hashlib.sha256(der).hexdigest()


def sign(key, payload):
    return b64(openssl(['dgst', '-sha256', '-sign', key], encode(payload).encode()))


@lru_cache(maxsize=128)
def _public_key(pem):
    try:
        key = serialization.load_pem_public_key(pem.encode('ascii'))
        if isinstance(key, rsa.RSAPublicKey):
            # Enrolled RSA identities use a canonical unrestricted SPKI. Leave
            # other accepted encodings and restricted PSS keys to their existing
            # verifier instead of dropping algorithm restrictions on conversion.
            plain = key.public_numbers().public_key()
            canonical = plain.public_bytes(serialization.Encoding.PEM,
                                           serialization.PublicFormat.SubjectPublicKeyInfo)
            if canonical == pem.encode('ascii'):
                return key
    except (ValueError, UnicodeError, UnsupportedAlgorithm):
        pass
    return None


def verify(pem, signature, payload):
    # Cache parsed public material only. The caller checks the current actor,
    # peer row and scopes for every request, including after revocation.
    if serialization is not None and isinstance(pem, str) and len(pem) <= 8192:
        key = _public_key(pem)
        if key is not None:
            value = un64(signature)
            try:
                key.verify(value, encode(payload).encode(), padding.PKCS1v15(), hashes.SHA256())
            except InvalidSignature:
                raise Fault('OpenSSL operation failed') from None
            return
    _verify_cli(pem, signature, payload)


def _verify_cli(pem, signature, payload):
    with tempfile.NamedTemporaryFile() as pub, tempfile.NamedTemporaryFile() as sig:
        pub.write(pem.encode('ascii'))
        pub.flush()
        sig.write(un64(signature))
        sig.flush()
        openssl(['dgst', '-sha256', '-verify', pub.name,
                '-signature', sig.name], encode(payload).encode())


def signed(key, payload):
    return {'payload': payload, 'signature': sign(key, payload)}
