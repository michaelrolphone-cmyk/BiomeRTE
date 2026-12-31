"""Exercise the actual JS session receiver over blocking pipes, without a GPU."""
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = os.environ.get("NODE", "node")
BOX = struct.Struct("<8d")
HEADER = struct.Struct("<4I")
REPLY = struct.Struct("<4I2d")


def inject(fault):
    """One correct scan, then damage the same-size warm interlayer scan."""
    source, sink = sys.stdin.buffer, sys.stdout.buffer
    index = 0
    while header := source.read(HEADER.size):
        magic, q, n, stride = HEADER.unpack(header)
        data = list(BOX.iter_unpack(source.read((q+n)*BOX.size)))
        nodes = data[q:]
        index += 1
        change = fault if index == 2 else None
        if change == "disconnect":
            return
        if change == "identity":
            magic ^= 1
        duration = float("nan") if change == "timing" else 0.1
        sink.write(REPLY.pack(magic, 0, 0, q, duration, 0.2))
        if change in ("identity", "timing"):
            return
        rows = []
        for query in data[:q]:
            root = int(query[7])
            ids = [i for i in range(root, int(nodes[root][7]))
                   if nodes[i][7] == i+1 and nodes[i][6] > query[6]
                   and all(query[j] <= nodes[i][j+1] and nodes[i][j] <= query[j+1]
                           for j in (0, 2, 4))]
            rows.append(ids)
        if change == "omitted-all":
            rows = [[] for _ in rows]
        # Corrupt a late row to catch accidental mutation before full validation.
        if change in ("omitted", "reordered", "invalid"):
            row = next(r for r in reversed(rows) if 3 <= len(r) < stride)
            if change == "omitted":
                del row[len(row)//2]
            elif change == "reordered":
                row[-1], row[-2] = row[-2], row[-1]
            else:
                row[-1] = n
        for i, row in enumerate(rows):
            if change == "truncated" and i == q-1:
                return
            count = min(len(row), stride)
            if i == 0 and change in ("overflow", "bad-count"):
                count = stride + int(change == "bad-count")
            if count >= stride:
                row = []
            sink.write(struct.pack(f"<{stride}I", count, *row, *([0]*(stride-1-len(row)))))
        sink.flush()


def wire(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False)


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def replay(commands, fault=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("TEXTILE_GPU_")}
    helper, fds = None, ()
    try:
        if fault:
            helper = subprocess.Popen([sys.executable, __file__, "--inject", fault],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            fds = helper.stdout.fileno(), helper.stdin.fileno()
            env.update(TEXTILE_GPU_DEVICE="portable", TEXTILE_GPU_POLICY="benchmark",
                       TEXTILE_GPU_READ_FD=str(fds[0]), TEXTILE_GPU_WRITE_FD=str(fds[1]))
        packet = "".join(wire(x)+"\n" for x in commands)
        data = subprocess.check_output([NODE, "textile_session_worker.mjs"], input=packet,
                                       text=True, cwd=ROOT, timeout=15, env=env, pass_fds=fds)
        return [json.loads(line) for line in data.splitlines()]
    finally:
        if helper:
            helper.stdin.close()
            helper.stdout.close()
            try:
                code = helper.wait(timeout=2)
            except subprocess.TimeoutExpired:
                helper.kill()
                helper.wait()
                raise
            if code:
                raise RuntimeError(f"Fault helper exited {code}")


def physical(rows):
    batch = rows[1]
    stats = batch.pop("accelerator", None)
    for frame in batch["frames"]:
        del frame["computeMs"]
    # Includes every lossless checkpoint and delta, tactile, energy,
    # accepted sequence, contacts, geometry, commit acknowledgement and view.
    return rows, stats


@unittest.skipUnless(os.name == "posix" and sys.byteorder == "little", "native pipe ABI")
class AcceleratorFallback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = """
        import {panel,pack} from './web/textile_mesh.js';
        import {PRESETS} from './web/textile_presets.js';
        const meshes=['inner','outer'].map((id,i)=>pack(panel({id,width:.08,length:.08,
          pitch:.03,center:[.006*i,.4+i*.00055,.005*i],material:PRESETS.jersey})));
        console.log(JSON.stringify({meshes,seams:[]}));
        """
        asset = subprocess.check_output([NODE, "--input-type=module", "-e", js],
                                        text=True, cwd=ROOT, timeout=10).strip()
        owner = dict(protocol="textile-session/2", epoch="e", kernel="test", assetHash=sha(asset))
        initial = dict(owner, kind="init", asset=asset, bodyFrame="0")
        start = replay([initial])[0]
        inputs = wire([wire(dict(dt=1/45, handles=[], shapes=[], geometry=True, checkpoint=True,
                                 previousBodyFrame=str(i), bodyFrame=str(i+1))) for i in range(2)])
        solve = dict(owner, kind="batch", seq=1, previousHash=start["stateHash"],
                     inputs=inputs, inputsHash=sha(inputs))
        batch = replay([initial, solve])[1]
        commit = dict(owner, kind="batchCommit", **{k: batch[k] for k in (
            "inputsHash", "fromSeq", "initialHash", "seq", "stateHash", "bodyFrame")})
        view = dict(owner, kind="view", seq=batch["seq"], stateHash=batch["stateHash"])
        cls.commands = [initial, solve, commit, view]
        cls.reference, _ = physical(replay(cls.commands))
        if (len(batch["frames"]) != 2 or cls.reference[-1]["kind"] != "geometry"
                or not batch["frames"][0]["sensory"][0]["contacts"]):
            raise AssertionError("Fixture must accept both frames and exercise physical contact")

    def test_warm_receiver_faults_preserve_all_committed_material(self):
        for fault, reason in (("omitted", "Incomplete ordered candidates"),
                              ("omitted-all", "Incomplete ordered candidates"),
                              ("reordered", "Invalid ordered candidate"),
                              ("invalid", "Invalid ordered candidate"),
                              ("disconnect", "Disconnected accelerator"),
                              ("truncated", "Disconnected accelerator"),
                              ("identity", "identity"),
                              ("timing", "duration"),
                              ("bad-count", "overflow count")):
            with self.subTest(fault=fault):
                result, stats = physical(replay(self.commands, fault))
                self.assertEqual((stats["calls"], stats["errors"]), (1, 1), stats)
                self.assertIn(reason, stats["failure"])
                self.assertEqual(result, self.reference)

    def test_valid_overflow_uses_exact_row_then_keeps_device(self):
        result, stats = physical(replay(self.commands, "overflow"))
        self.assertEqual(stats["errors"], 0)
        self.assertGreater(stats["overflow"], 0)
        self.assertGreater(stats["calls"], 2)
        self.assertEqual(stats["verifiedQueries"], stats["queries"])
        self.assertEqual(result, self.reference)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--inject"]:
        inject(sys.argv[2])
    else:
        unittest.main()
