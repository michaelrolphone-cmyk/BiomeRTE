"""Owner-approved Android bootstrap packages. Only the bridge imports this module.

Pins come from https://f-droid.org/repo/index-v2.json (2026-12-19).
The F-Droid client provides ongoing app discovery and updates in the phone UI.
Refresh version code, byte count and sha256 together from the same index entry.
Never resolve URLs supplied by a model, message, page or downloaded manifest.
"""
import hashlib
import http.client
import os
import subprocess
import tempfile
import time
from pathlib import Path

# Each digest identifies the complete, signed, single APK for the package ID.
# '*' means architecture independent or a universal build. Fennec publishes
# separate standalone binaries for each CPU. No installer for APKS/XAPK bundles.
_RELEASES = {
    'de.baumann.browser': {
        '*': (162, 3625477, 'd21708690e2e3ccea584e64b628b8f0d162843089eba77b5980f4f1f289a9293')},
    'org.fdroid.fdroid': {
        '*': (2000053, 12774751, 'dac55a0d17b1edf7e7286b48cfbd70c7c52fbb32a00af062c68830a437c47959')},
    'org.fossify.math': {
        '*': (10, 7047681, '7c5443c22d6d62c67dfe80df33ea9161ff0fa440f92590bcb45d7008b57613ed')},
    'org.fossify.notes': {
        '*': (13, 9528948, '5a56e0e39cc488e1f3b947d3801006d3b7450ec73c67f03195c64c5fd3b6bced')},
    'org.mozilla.fennec_fdroid': {
        'arm64-v8a': (1620020, 133518220, '741ddd6ecf8487d9517b53dddbe7a86ceee6500f1ccf2234203ec68b00f4f9c3'),
        'x86_64': (1620010, 139666265, 'db36895287647b4cb5be10e6da534d47a82e42fabf251533a235ae19263632c4')},
}


def apps():
    return list(_RELEASES)


def _fetch(path, package, release):
    code, size, expected = release
    end = time.monotonic() + 90
    digest = hashlib.sha256()
    conn = http.client.HTTPSConnection('f-droid.org', timeout=12)
    try:
        conn.request('GET', f'/repo/{package}_{code}.apk', headers={'Connection': 'close'})
        with conn.getresponse() as response:
            # http.client never follows redirects. Never follow a different origin.
            if response.status != 200:
                raise RuntimeError('Pinned F-Droid release unavailable. Try the F-Droid app.')
            if response.getheader('Content-Length') not in (None, str(size)):
                raise RuntimeError('Incorrect APK size')
            total = 0
            with path.open('xb') as out:
                while True:
                    if time.monotonic() >= end:
                        raise RuntimeError('APK download timed out')
                    data = response.read1(min(131072, size + 1 - total))
                    if not data:
                        break
                    total += len(data)
                    if total > size:
                        raise RuntimeError('APK exceeds expected size')
                    out.write(data)
                    digest.update(data)
            if total != size or digest.hexdigest() != expected:
                raise RuntimeError('APK verification failed')
    except (OSError, http.client.HTTPException):
        raise RuntimeError('F-Droid HTTPS download failed') from None
    finally:
        conn.close()


def install(package, adb):
    """Run only for an authorized choice. Return the verified Android package ID."""
    if type(package) is not str or package not in _RELEASES:
        raise RuntimeError('Package unavailable in the approved catalog')
    releases = _RELEASES[package]
    release = releases.get('*')
    if not release:
        abi = adb('shell', 'getprop', 'ro.product.cpu.abi').strip().decode('ascii', 'replace')
        release = releases.get(abi)
        if not release:
            raise RuntimeError('No standalone APK for this CPU')
    try:
        with tempfile.TemporaryDirectory(prefix='room-apk-') as root:
            apk = Path(root) / 'download.apk'
            _fetch(apk, package, release)
            # Android independently checks APK signatures. No downgrade, test,
            # runtime permission grants, credential handling or package removal.
            result = adb('install', os.fspath(apk), timeout=65)
            if b'Success' not in (line.strip() for line in result.splitlines()):
                raise RuntimeError('Android declined the installation')
            paths = adb('shell', 'pm', 'path', package).splitlines()
            if not any(p.startswith(b'package:') and p.endswith(b'.apk') for p in paths):
                raise RuntimeError('Package not confirmed by Android')
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError('Installation unconfirmed. Check the app list.') from None
    return package
