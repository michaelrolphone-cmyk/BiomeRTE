"""Host-side tests for the C3 USB enrollment and OTA entry points."""
import hashlib
import io
import itertools
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tools import c3_provision


class SerialPeer:
    def __init__(self, ready=True):
        self.ready = ready
        self.writes = []
        self.replies = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def write(self, data):
        self.writes.append(data)
        if data.startswith(b"SPIDER-C3-IDENTIFY "):
            nonce = data.split()[1] if self.ready else b"stale-challenge"
            self.replies.append(b"SPIDER-C3 READY " + nonce + b"\n")
        elif data.startswith(b"SPIDER-C3-PROVISION "):
            # A second READY response or a boot log can arrive before SAVED.
            self.replies.extend([b"SPIDER-C3 READY stale\n", b"SPIDER-C3 SAVED\r\n"])

    def flush(self):
        pass

    def read_until(self, size):
        return self.replies.pop(0) if self.replies else b""


class C3ProvisionTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.profile = {"ssid": "bench", "wifi_password": "local-test-key", "host": "sink.local",
                        "port": 9877, "receiver_id": "c3-test", "sensor_token": "T" * 48,
                        "ota_password": "A" * 48}

    def read_profile(self, **changes):
        path = self.work / "profile.json"
        path.write_text(json.dumps(dict(self.profile, **changes)), encoding="utf-8")
        return c3_provision.config_from(path)

    def test_invalid_profile_rejected_before_transport(self):
        self.assertEqual(self.read_profile(), self.profile)
        for changes in ({"sensor_token": "short"}, {"ssid": "é" * 17}, {"port": 0},
                        {"port": True}, {"receiver_id": "bad\nvalue"},
                        {"ota_password": self.profile["sensor_token"]}):
            with self.subTest(fields=list(changes)), self.assertRaises(ValueError):
                self.read_profile(**changes)

    def test_only_provisions_peer_that_answers_current_nonce(self):
        peer = SerialPeer(ready=False)
        serial = SimpleNamespace(Serial=lambda *args, **kwargs: peer)
        with patch.dict("sys.modules", serial=serial), \
                patch.object(c3_provision.time, "monotonic", side_effect=itertools.count()), \
                self.assertRaisesRegex(RuntimeError, "No credentials were sent"):
            c3_provision.provision("wrong_port", self.profile)
        self.assertTrue(peer.writes)
        self.assertTrue(all(frame.startswith(b"SPIDER-C3-IDENTIFY ") for frame in peer.writes))

    def test_profiles_save_without_echo_or_plaintext_ota_password(self):
        peer = SerialPeer()
        serial = SimpleNamespace(Serial=lambda *args, **kwargs: peer)
        output = io.StringIO()
        with patch.dict("sys.modules", serial=serial), redirect_stdout(output):
            c3_provision.provision("c3_port", self.profile)
        self.assertEqual(len(peer.writes), 2)
        cmd, encoded = peer.writes[1].split(b" ", 1)
        self.assertEqual(cmd, b"SPIDER-C3-PROVISION")
        fields = json.loads(encoded)
        expected = dict(self.profile)
        expected["ota_md5"] = hashlib.md5(expected.pop("ota_password").encode()).hexdigest()
        self.assertEqual(fields, expected)
        for secret in ("wifi_password", "sensor_token", "ota_password"):
            self.assertNotIn(self.profile[secret], output.getvalue())

    def test_rejects_wrong_chip_or_factory_image_before_contacting_device(self):
        image = self.work / "firmware.bin"
        target = bytearray(128)
        target[0] = 0xe9
        target[12] = 5
        target[32:36] = bytes.fromhex("3254cdab")
        target[64:80] = b"SPIDER-C3 READY "
        for start, replacement in [(12, b"\x09"), (32, b"\x00"), (64, b"\x00")]:
            image.write_bytes(target[:start] + replacement + target[start+1:])
            with self.subTest(offset=start), patch.object(c3_provision.runpy, "run_path") as uploader, \
                    self.assertRaisesRegex(ValueError, "C3 application"):
                c3_provision.upload("unused", image, self.work, self.profile["ota_password"])
            uploader.assert_not_called()


if __name__ == "__main__":
    unittest.main()
