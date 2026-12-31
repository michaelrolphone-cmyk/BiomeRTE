"""Exact local parent reuse across independent endpoint approval."""
import base64
import json
from pathlib import Path
import struct
import subprocess
import unittest

from textile_session import Channel, Coordinator, SessionUnavailable, _renderer_state, digest

ROOT = Path(__file__).resolve().parents[1]


class WarmParent(unittest.TestCase):
    def test_checked_projection_rejection_replay_and_restart(self):
        packet = json.loads(subprocess.check_output(
            ["node", "benchmarks/device-local-callback.mjs"], cwd=ROOT))
        # Preserve the moving body and its order while keeping the cloth
        # clear of the one-off impact in this protocol regression.
        skin = packet["input"]["localPhysical"]["skin"]
        for key in ("p", "prev"):
            points = base64.b64decode(skin[key])
            moved = b"".join(struct.pack("<ddd", x, y+1, z)
                             for x,y,z in struct.iter_unpack("<ddd", points))
            skin[key] = base64.b64encode(moved).decode()

        def local(epoch):
            return Channel(["node", str(ROOT / "textile_session_worker.mjs")],
                           memory_bytes=512 << 20, timeout=120,
                           device_env={"TEXTILE_PHYSICAL_LOCAL": "1"})

        session = Coordinator(packet["asset"], "local-fixture", local,
                              body_frame="initial", checkpoint_frames=1)
        self.addCleanup(session.close)

        def propose(frame, warm):
            value = dict(packet["input"], bodyFrame=frame)
            if warm:
                value["localPhysical"] = dict(value["localPhysical"], skin={})
            return session.propose_local(value, renderer_projection=True)

        def finish(row, accept):
            r = row["receipt"]
            raw = base64.b64decode(row["checkpoint"]["stateBytes"], validate=True)
            self.assertEqual(digest(raw), r["stateHash"])
            full = json.loads(raw)
            self.assertEqual(row["renderState"], {k: full[k] for k in ("fine", "meshes")})
            self.assertIn("🧵", json.loads(full["seedInput"])["bodyFrame"])
            session.finish_local(seq=r["seq"], state_hash=r["stateHash"],
                                 input_hash=r["inputHash"], accept=accept)
            return r["stateHash"]

        parent = finish(propose("🧵", False), True)
        self.assertFalse(session.last_local_profile["reusedVerifiedParent"])
        refused = finish(propose("second", True), False)
        self.assertEqual(parent, session.state_hash)
        self.assertTrue(session.last_local_profile["reusedVerifiedParent"])
        self.assertGreater(session.last_local_profile["reusedCheckpointBytes"], 0)
        self.assertEqual(refused, finish(propose("second", True), True))
        session.park_local_physical()
        session.resume_local_physical()
        self.assertEqual(refused, session.state_hash)
        finish(propose("third", False), True)
        self.assertFalse(session.last_local_profile["reusedVerifiedParent"])
        session.checkpoint["stateBytes"] = base64.b64encode(b"changed parent").decode()
        with self.assertRaisesRegex(SessionUnavailable, "base differs"):
            propose("fourth", True)
        self.assertIsNone(session.local_pending)

    def test_shifted_seed_and_ambiguous_nested_names(self):
        seed = json.dumps('{"data":"🧵","shapes":[]}', ensure_ascii=False).encode()

        def state(size, extra=b""):
            head = b'{"fine":[],"meshes":[{"p":"' + b'A'*size + b'"}]' + extra + b',"seedInput":'
            return head + seed + b',"shapes":[]}', len(head)

        first, offset = state(10)
        second, at = state(3)
        _, parent = _renderer_state(first, {"codec": "xor-deflate-v1"}, None)
        self.assertEqual(parent, (offset, len(seed)))
        delta = dict(codec="local-splice-v1", offset=offset, count=len(seed), at=at)
        fields, window = _renderer_state(second, delta, parent)
        self.assertEqual(fields, {"fine": [], "meshes": [{"p": "AAA"}]})
        self.assertEqual(window, (at, len(seed)))
        nested, _ = state(3, b',"context":{"id":0,"seedInput":1}')
        fields2, window = _renderer_state(nested, delta, parent)
        self.assertEqual(fields, fields2)
        self.assertIsNone(window)
        # A reference to the same bytes in a mesh is not a reference to
        # the parent seed member. Never replace the mesh's data with null.
        nested = b'{"fine":[],"meshes":[{"id":0,"seedInput":'+seed+b',"shapes":[]}],"seedInput":"new","shapes":[]}'
        fields3, window = _renderer_state(nested, dict(delta, at=nested.index(seed)), parent)
        self.assertEqual(fields3["meshes"], json.loads(nested)["meshes"])
        self.assertIsNone(window)
