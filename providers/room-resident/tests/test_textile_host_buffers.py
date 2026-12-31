"""Local and WAN delta decoding must preserve the pre-existing byte stream."""
import base64
import json
import random
import unittest
import zlib
from textile_session import Coordinator, SessionUnavailable, digest, xor_bytes


class HostBuffers(unittest.TestCase):
    def test_unaligned_and_changed_lengths(self):
        rng = random.Random(362)
        for n in (0, 1, 7, 65535, 65536, 65537, 131078):
            for m in (0, max(0, n - 3), n, n + 5):
                a, b = rng.randbytes(n), rng.randbytes(m)
                expected = bytes(v ^ (b[i] if i < m else 0) for i, v in enumerate(a))
                self.assertEqual(xor_bytes(a, b), expected)
                self.assertEqual(xor_bytes(expected, b), a)


def b64(data):
    return base64.b64encode(data).decode()


class LocalPipe:
    """Exercise the real coordinator while controlling each incoming field."""
    limit = 1024
    sent = received = 0
    base = b'{"pose":1,"seed":"trusted"}'
    raw = b'{"pose":22,"seed":"trusted","force":3}'
    part = b'"seed":"trusted"'

    def __init__(self, legacy=False):
        self.legacy = legacy
        self.calls = []
        self.change = lambda r: None

    def call(self, q):
        self.calls.append(q)
        identity = {k: q[k] for k in ("protocol", "kernel", "assetHash")}

        def checkpoint(data, seq, frame):
            return dict(**identity, seq=seq, bodyFrame=frame, stateHash=digest(data), stateBytes=b64(data))

        r = dict(**identity, epoch=q["epoch"])
        if q["kind"] == "init":
            return dict(**r, kind="ready", stateHash=digest(self.base), checkpoint=checkpoint(self.base, 0, "initial"))
        if q["kind"] == "reject-local":
            return dict(**r, kind="rejected", seq=0, stateHash=digest(self.base), bodyFrame="initial")
        r.update(seq=q["seq"], inputHash=q["inputHash"], stateHash=digest(self.raw), bodyFrame="next")
        if q["kind"] == "commit":
            return dict(**r, kind="committed")
        delta = dict(length=len(self.raw), baseHash=digest(self.base))
        if self.legacy:
            delta.update(codec="xor-deflate-v1", data=b64(zlib.compress(xor_bytes(self.raw, self.base))))
            r["checkpoint"] = checkpoint(self.raw, 1, "next")
        else:
            delta.update(codec="local-splice-v1", offset=self.base.index(self.part), count=len(self.part),
                         at=self.raw.index(self.part), data=b64(self.raw.replace(self.part, b"", 1)))
        r.update(kind="candidate", previousHash=q["previousHash"], acceptedSeconds=1/45, localMaterial=[],
                 report={"checked": True}, stateDelta=delta)
        self.change(r)
        return r


class LocalSpliceTests(unittest.TestCase):
    def session(self, legacy=False):
        pipe = LocalPipe(legacy)
        session = Coordinator({"localPhysical": {"version": 1}}, "solver", lambda epoch: pipe,
                              body_frame="initial", checkpoint_frames=1)
        return session, pipe

    def test_negotiation_rejection_and_exact_replay(self):
        c, pipe = self.session()
        parent = c.checkpoint.copy()
        for accept in (False, True):
            pending = c.propose_local({"bodyFrame": "next"})
            q = pipe.calls[-1]
            self.assertEqual(q["localSplice"], 1)
            self.assertNotIn("localSplice", json.loads(q["input"]))
            self.assertEqual(digest(q["input"].encode()), q["inputHash"])
            self.assertEqual(c.checkpoint, parent)
            self.assertEqual(c.seq, 0)
            receipt = pending["receipt"]
            self.assertNotIn("checkpoint", receipt)
            self.assertEqual(pending["checkpoint"]["stateBytes"], b64(pipe.raw))
            self.assertEqual(c.last_local_profile["reusedCheckpointBytes"], len(pipe.part))
            c.finish_local(seq=1, state_hash=receipt["stateHash"], input_hash=q["inputHash"], accept=accept)
            self.assertEqual(c.checkpoint, pending["checkpoint"] if accept else parent)
            self.assertEqual(c.seq, int(accept))
        self.assertEqual([q["kind"] for q in pipe.calls], ["init","propose","reject-local","propose","commit"])
        self.assertTrue(all("localSplice" not in q for q in pipe.calls if q["kind"] != "propose"))

    def test_legacy_checkpoint_and_default_requests(self):
        c, pipe = self.session(legacy=True)
        c._candidate('{"bodyFrame":"next"}', 1, c.state_hash)
        self.assertNotIn("localSplice", pipe.calls[-1])
        row = c.propose_local({"bodyFrame": "next"})
        self.assertEqual(row["checkpoint"], row["receipt"]["checkpoint"])
        self.assertEqual(row["checkpoint"]["stateBytes"], b64(pipe.raw))
        self.assertEqual(c.last_local_profile["reusedCheckpointBytes"], 0)

    def test_boundary_slices(self):
        for part in (b"", LocalPipe.base, LocalPipe.base[:1], LocalPipe.base[-1:]):
            with self.subTest(count=len(part)):
                c, pipe = self.session()
                pipe.part = part
                pipe.raw = pipe.base
                row = c.propose_local({"bodyFrame": "next"})
                self.assertEqual(row["checkpoint"]["stateBytes"], b64(pipe.raw))

    def assert_invalid(self, change, *, legacy=False):
        c, pipe = self.session(legacy=legacy)
        parent = c.checkpoint.copy()
        pipe.change = change
        with self.assertRaises(SessionUnavailable):
            c.propose_local({"bodyFrame": "next"})
        self.assertEqual(c.checkpoint, parent)
        self.assertEqual(c.seq, 0)
        self.assertIsNone(c.local_pending)
        self.assertEqual([q["kind"] for q in pipe.calls], ["init", "propose"])

    def test_bad_ranges_lengths_and_encodings(self):
        for key in ("offset", "count", "at", "length"):
            for value in (-1, True, False, None, 0.0, "0", 1025):
                with self.subTest(key=key, value=value):
                    self.assert_invalid(lambda r: r["stateDelta"].update({key: value}))
        for key, value in (("codec", "unknown"), ("data", None), ("data", ""), ("length", 0),
                           ("baseHash", "stale"), ("offset", 0), ("at", 0), ("count", 0)):
            with self.subTest(key=key, value=value):
                self.assert_invalid(lambda r: r["stateDelta"].update({key: value}))
        self.assert_invalid(lambda r: r["stateDelta"].update(data="!"+r["stateDelta"]["data"][1:]))
        self.assert_invalid(lambda r: r.update(stateDelta=None))
        self.assert_invalid(lambda r: r.update(seq=True))
        self.assert_invalid(lambda r: r.update(stateHash="stale"))
        self.assert_invalid(lambda r: r.update(checkpoint=None))
        self.assert_invalid(lambda r: r.pop("checkpoint"), legacy=True)
        self.assert_invalid(lambda r: r["checkpoint"].update(stateBytes=b64(b"wrong")), legacy=True)
        self.assert_invalid(lambda r: r["stateDelta"].update(data=b64(b"corrupt")), legacy=True)

    def test_parent_bytes_are_verified(self):
        c, _ = self.session()
        c.checkpoint["stateBytes"] = b64(b"corrupted parent")
        with self.assertRaises(SessionUnavailable):
            c.propose_local({"bodyFrame": "next"})
        self.assertIsNone(c.local_pending)
