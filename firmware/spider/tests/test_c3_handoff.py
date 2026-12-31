import hashlib
import hmac
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from c3_handoff import bindings, next_profile, write_private
from c3_provision import config_from


class HandoffTests(unittest.TestCase):
    def test_mac_bound_private_profile(self):
        mac, receiver = bindings('02:00:00:00:00:07', 'old-sensor')
        self.assertEqual(mac.hex(), '020000000007')
        profile = dict(receiver_id='old-sensor', ota_password='i' * 48, sensor_token='s' * 48,
                       ssid='sample', wifi_password='dummy', host='localhost', port=9879)
        new = next_profile(profile, 'old-sensor', receiver)
        self.assertEqual(new['receiver_id'], 'spider-c3-020000000007')
        self.assertEqual(new['sensor_token'], hmac.new(hashlib.md5(b'i' * 48).hexdigest().encode(),
            b'biome/spider-c3/sensor-handoff/v1|old-sensor|spider-c3-020000000007', 'sha256').hexdigest())
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'next.json'
            write_private(dest, new)
            self.assertEqual(config_from(dest), new)
            self.assertEqual(dest.stat().st_mode & 0o077, 0)
            with self.assertRaises(FileExistsError):
                write_private(dest, profile)
        with self.assertRaises(ValueError):
            next_profile(new, 'old-sensor', receiver)
