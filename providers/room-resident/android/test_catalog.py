"""Pinned APK delivery tests. No actual network connection or device is used."""
import hashlib
import io
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import catalog


class Response(io.BytesIO):
    def __init__(self, data, status=200, length=None):
        super().__init__(data)
        self.status = status
        self.length = length

    def getheader(self, key):
        return self.length


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.apk = b'pinned standalone test bytes'
        self.pkg = 'org.example.fixture'
        pin = (15, len(self.apk), hashlib.sha256(self.apk).hexdigest())
        for mock in [patch.dict(catalog._RELEASES, {self.pkg: {'*': pin}}),
                     patch.object(catalog.http.client, 'HTTPSConnection')]:
            self.conn = mock.start()
            self.addCleanup(mock.stop)
        self.https = self.conn.return_value
        self.adb = Mock()

    def test_metadata_and_unsupported_package(self):
        self.assertIn('de.baumann.browser', catalog.apps())
        self.assertIn('org.fdroid.fdroid', catalog.apps())
        for package, builds in catalog._RELEASES.items():
            self.assertRegex(package, r'^[a-zA-Z0-9_.]+$')
            for code, length, digest in builds.values():
                self.assertGreater(code, 0)
                self.assertGreater(length, 0)
                self.assertRegex(digest, r'^[0-9a-f]{64}$')
        for bad in [None, [], 'https://invalid.example/app.apk', '../org.fdroid.fdroid',
                    'org.fdroid.fdroid;quit', 'com.zhiliaoapp.musically', 'unspecified']:
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                catalog.install(bad, self.adb)
        self.adb.assert_not_called()
        self.conn.assert_not_called()

    def test_success_requires_install_and_package_manager(self):
        self.https.getresponse.return_value = Response(self.apk, length=str(len(self.apk)))

        def adb(*args, **kwargs):
            if args[0] == 'install':
                self.assertEqual(len(args), 2)
                self.temp = Path(args[1])
                self.assertEqual(self.temp.read_bytes(), self.apk)
                return b'Performing Streamed Install\nSuccess\n'
            self.assertEqual(args, ('shell', 'pm', 'path', self.pkg))
            return b'package:/data/app/fixture/base.apk\n'

        self.assertEqual(catalog.install(self.pkg, adb), self.pkg)
        self.assertFalse(self.temp.exists())
        self.assertEqual(self.conn.call_args.args, ('f-droid.org',))
        self.assertEqual(self.https.request.call_args.args, ('GET', '/repo/org.example.fixture_15.apk'))
        self.https.close.assert_called_once()

    def test_corrupt_short_long_redirect_or_bundle_never_reach_android(self):
        for r in [Response(self.apk, status=302), Response(self.apk, length='1234'),
                  Response(self.apk[:-1]), Response(self.apk+b'!'), Response(b'x'*len(self.apk)),
                  Response(b'PK\x03\x04config.arm64_v8a.apk')]:
            self.https.getresponse.return_value = r
            with self.subTest(status=r.status), self.assertRaises(RuntimeError):
                catalog.install(self.pkg, self.adb)
        self.adb.assert_not_called()

    def test_android_failures_are_not_claimed_as_success(self):
        for output in [[b'Failure'], [b'Success', b''], [b'Success', b'failed']]:
            self.https.getresponse.return_value = Response(self.apk)
            self.adb.side_effect = output
            with self.subTest(output=output), self.assertRaises(RuntimeError):
                catalog.install(self.pkg, self.adb)
            self.assertFalse(Path(self.adb.call_args_list[0].args[1]).exists())
            self.adb.reset_mock()

    def test_cpu_selection(self):
        self.adb.return_value = b'armeabi-v7a\n'
        with self.assertRaisesRegex(RuntimeError, 'CPU'):
            catalog.install('org.mozilla.fennec_fdroid', self.adb)
        self.conn.assert_not_called()
        for abi, code in [('arm64-v8a', '1620020'), ('x86_64', '1620010')]:
            self.adb.return_value = abi.encode()
            self.https.getresponse.return_value = Response(b'', status=404)
            with self.assertRaisesRegex(RuntimeError, 'unavailable'):
                catalog.install('org.mozilla.fennec_fdroid', self.adb)
            self.assertEqual(self.https.request.call_args.args[1], f'/repo/org.mozilla.fennec_fdroid_{code}.apk')
