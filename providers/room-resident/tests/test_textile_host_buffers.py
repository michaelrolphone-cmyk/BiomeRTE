"""Local and WAN delta decoding must preserve the pre-existing byte stream."""
import random
import unittest
from textile_session import xor_bytes


class HostBuffers(unittest.TestCase):
    def test_unaligned_and_changed_lengths(self):
        rng = random.Random(362)
        for n in (0, 1, 7, 65535, 65536, 65537, 131078):
            for m in (0, max(0, n - 3), n, n + 5):
                a, b = rng.randbytes(n), rng.randbytes(m)
                expected = bytes(v ^ (b[i] if i < m else 0) for i, v in enumerate(a))
                self.assertEqual(xor_bytes(a, b), expected)
                self.assertEqual(xor_bytes(expected, b), a)
