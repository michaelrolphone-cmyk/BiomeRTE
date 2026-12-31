"""Portable differential test. Run an isolated native build with
python3 -B tests/test_textile_gpu_native.py check metal ./metal
or substitute cuda and the corresponding executable.
"""
import json
import math
import os
from pathlib import Path
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest


MAGIC = 0x31564754
REPLY = struct.Struct("<4I2d")
BOX = struct.Struct("<8d")


def encode(q, n, stride):
    return (struct.pack("<4I", MAGIC, len(q), len(n), stride)
            + b"".join(BOX.pack(*v) for v in q + n))


def intervals(seed, counts, queries):
    rng = random.Random(seed)
    nodes, roots = [], []

    def box():
        return [v for _ in range(3) for v in sorted((rng.uniform(-1, 1), rng.uniform(-1, 1)))]

    def tree(a, b):
        i = len(nodes)
        nodes.append(None)
        if b-a == 1:
            bounds = box()
        else:
            left, right = tree(a, (a+b)//2), tree((a+b)//2, b)
            bounds = [(min if k % 2 == 0 else max)(left[k], right[k]) for k in range(6)]
        nodes[i] = bounds + [b-1, len(nodes)]
        return bounds

    for count in counts:
        roots.append(len(nodes))
        tree(0, count)
    q = []
    for i in range(queries):
        j = i % len(roots)
        q.append(box() + [rng.randrange(-1, counts[j]), roots[j]])
    return q, nodes


def fixtures():
    # Both signed zeros must compare equal. Disjoint numbers in one
    # integer bin may produce extras, removed by exact verification.
    values = (-sys.float_info.max, -1, -1e-42, -5e-324, -0., 0., 5e-324,
              1e-42, 1., 1. + sys.float_info.epsilon, sys.float_info.max)
    points = [[x]*6 for x in values]
    yield ([p + [-1, i] for p in points for i in range(len(points))],
           [p + [0, i+1] for i, p in enumerate(points)], 3)
    for seed, sizes, n, stride in [(11, [7, 9], 49, 11), (8, [3, 61, 1], 80, 2),
                                    (14, [301, 80], 513, 33), (7, [1], 1, 2)]:
        yield (*intervals(seed, sizes, n), stride)
    # Second command with identical dimensions but fresh geometry.
    for seed in [22, 33]:
        yield (*intervals(seed, [18, 21], 90), 25)


def overlap(a, b):
    return all(a[i] <= b[i+1] and b[i] <= a[i+1] for i in (0, 2, 4))


def check(executable, backend):
    """The oracle exhaustively visits leaves without BVH pruning."""
    expected = ("cpu", "metal", "cuda").index(backend)
    batches = list(fixtures())
    proc = subprocess.run([str(Path(executable).resolve())], check=True, timeout=60,
                          input=b"".join(encode(*b) for b in batches), stdout=subprocess.PIPE)
    data = proc.stdout
    pos = fallback = hits = extra = queries = 0
    timings = []
    for q, nodes, stride in batches:
        tag, status, device, count, gpu_ms, native_ms = REPLY.unpack_from(data, pos)
        if (tag, status, device, count) != (MAGIC, 0, expected, len(q)):
            raise ValueError("Unexpected BVH response header")
        if not all(math.isfinite(t) and t >= 0 for t in (gpu_ms, native_ms)):
            raise ValueError("Invalid native timing")
        pos += REPLY.size
        timings.append([gpu_ms, native_ms])
        for a in q:
            row = struct.unpack_from("<%dI" % stride, data, pos)
            pos += 4*stride
            queries += 1
            if row[0] == stride:
                fallback += 1
                continue
            ids = list(row[1:row[0]+1])
            start = a[7]
            stop = nodes[start][7]
            if (len(ids) != row[0] or ids != sorted(set(ids)) or any(row[1+row[0]:])
                    or any(i < start or i >= stop or nodes[i][7] != i+1
                           or nodes[i][6] <= a[6] for i in ids)):
                raise ValueError("Invalid or out-of-order leaf index")
            exact = [i for i in range(start, stop)
                     if nodes[i][7] == i+1 and nodes[i][6] > a[6] and overlap(a, nodes[i])]
            if [i for i in ids if overlap(a, nodes[i])] != exact:
                raise ValueError("Missed an exact intersection")
            hits += len(exact)
            extra += len(ids) - len(exact)
    if pos != len(data) or not (fallback and extra and hits):
        raise ValueError("Incomplete overflow, precision or ordered coverage")
    return dict(backend=backend, batches=len(batches), queries=queries,
                overflowRows=fallback, retainedExact=hits, conservativeExtras=extra,
                kernelAndNativeMs=timings)


@unittest.skipUnless(shutil.which("c++"), "Requires a C++17 compiler")
class NativeCandidates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.exe = Path(tmp.name) / "cpu"
        src = Path(__file__).resolve().parents[1] / "native/textile_gpu/candidates.cpp"
        subprocess.run(["c++", "-std=c++17", "-O3", str(src), "-o", str(cls.exe)],
                       check=True, timeout=60)

    def test_batched_order_and_overflow(self):
        check(self.exe, "cpu")

    def test_reject_without_rows(self):
        q, nodes = intervals(11, [3], 2)
        valid = encode(q, nodes, 4)
        malformed = [valid[:12], valid[:-1], struct.pack("<4I", MAGIC, 2**31, 1, 5)]
        for offset, value in [(0, math.nan), (5, math.inf), (6, -.1), (7, len(nodes)),
                              (7, -1), (8*len(q)+7, 0), (8*len(q)+7, 2)]:
            packet = bytearray(valid)
            struct.pack_into("<d", packet, 16+8*offset, value)
            malformed.append(packet)
        for raw in malformed + [valid]:
            env = dict(os.environ)
            if raw == valid:
                env["TEXTILE_GPU_BUFFER_BYTES"] = "64"
            proc = subprocess.run([str(self.exe)], input=raw, capture_output=True,
                                  timeout=5, env=env)
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(REPLY.unpack(proc.stdout)[:3], (MAGIC, 1, 0))


if __name__ == "__main__":
    if sys.argv[1:2] == ["check"]:
        print(json.dumps(check(sys.argv[3], sys.argv[2])))
    else:
        unittest.main()
