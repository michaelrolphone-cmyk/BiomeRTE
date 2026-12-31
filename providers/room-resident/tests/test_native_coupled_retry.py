"""Compare continuation with exact replay. These are proposals, not accepted room time."""
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def measure(binary, block, replay, strict=False):
    flags = dict(os.environ, TEXTILE_NATIVE_BLOCK_RETRY=str(int(block)),
                 TEXTILE_NATIVE_REPLAY_PREFIX=str(int(replay)), TEXTILE_NATIVE_ENERGY_TRACE="1")
    with tempfile.TemporaryFile() as log, subprocess.Popen(
            [binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
            cwd=ROOT, env=flags) as worker:
        rd, wr = worker.stdout.fileno(), worker.stdin.fileno()
        env = dict(os.environ, STRICT_LOCAL_WORK=str(int(strict)), TEXTILE_GPU_DEVICE="portable", TEXTILE_GPU_POLICY="benchmark",
                   TEXTILE_GPU_PROTOCOL="variational-v2", TEXTILE_GPU_READ_FD=str(rd),
                   TEXTILE_GPU_WRITE_FD=str(wr))
        try:
            output = subprocess.check_output(["node", "tests/native_coupled_retry.mjs"],
                                             pass_fds=(rd, wr), cwd=ROOT, env=env, timeout=90)
        finally:
            worker.stdin.close()
        if worker.wait(timeout=5):
            raise RuntimeError("Native worker failed")
        log.seek(0)
        trials = [row for row in map(json.loads, log) if row.get("energy") == "trial"]
        return json.loads(output), trials


@unittest.skipUnless(os.name == "posix" and shutil.which("c++") and shutil.which("node")
                     and (ROOT / "node_modules/three").is_dir(), "Requires Node, Three.js and C++17")
class CoupledRetry(unittest.TestCase):
    def test_exact_replay_of_layers_seams_grip_and_contact(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "solver"
            subprocess.run(["c++", "-std=c++17", "-O3", "-ffp-contract=off",
                            "native/textile_gpu/solver.cpp", "-o", binary],
                           cwd=ROOT, check=True, timeout=140)
            for block in (False, True):
                with self.subTest(directional=block):
                    self.compare(binary, block)

            control, _ = measure(binary, True, False)
            strict = self.compare(binary, True, strict=True)
            self.assertTrue(any(r["report"]["unresolvedJ"] > 0 for r in control))
            self.assertTrue(all(r["report"]["unresolvedJ"] == 0 for r in strict))
            self.assertLess(sum(r["trials"] for r in strict), sum(r["trials"] for r in control))

    def compare(self, binary, block, strict=False):
        original, reference = measure(binary, block, True, strict)
        continued, trace = measure(binary, block, False, strict)
        self.assertEqual(len(continued), 14)
        initial = sum(row.pop("sweeps") for row in original)
        final = sum(row.pop("sweeps") for row in continued)
        self.assertEqual(original, continued)
        self.assertLess(final, initial)
        self.assertEqual(initial - final, sum(row.pop("prefix") for row in trace))
        self.assertTrue(all(row.pop("prefix") == 0 for row in reference))
        self.assertEqual(reference, trace)
        self.assertTrue(any(row["seamDeltaJ"] and row["handleWorkJ"] for row in trace))
        self.assertGreater(len(trace), 14)
        contacts = {name for case in continued for layer in case["state"]
                    for name, ids in layer["nodes"] if ids}
        self.assertTrue({"handR", "skin"} <= contacts and {"lower", "upper"} & contacts)
        errors = []
        for row in trace:
            self.assertEqual(len(row["articles"]), 2)
            internal = math.fsum(a[t + "DeltaJ"] for a in row["articles"]
                                 for t in ("membrane", "bend", "kinetic", "gravity"))
            errors.append(abs(internal + row["seamDeltaJ"] + row["handleDeltaJ"]
                              - row["workJ"] - row["gainJ"]))
        self.assertLess(max(errors), 1e-15)
        unresolved = sum(row["report"]["unresolvedJ"] > 0 for row in continued)
        print(json.dumps(dict(directional=block, strict=strict, trials=len(trace), replaySweeps=initial,
                              continuedSweeps=final, unresolvedCases=unresolved, peakErrorJ=max(errors))))
        return continued


if __name__ == "__main__":
    unittest.main()
