"""Paired portable nonlinear-solve regression, including signer and scheduling variants."""
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def measure(binary, block, replay, *, trace=False):
    flags = dict(os.environ, TEXTILE_NATIVE_BLOCK_RETRY=str(int(block)),
                 TEXTILE_NATIVE_REPLAY_PREFIX=str(int(replay)),
                 TEXTILE_NATIVE_ENERGY_TRACE=str(int(trace)))
    if trace:
        flags["TEXTILE_NATIVE_HOST_PROFILE"] = "1"
    with tempfile.TemporaryFile() as diagnostic, subprocess.Popen(
            [binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=diagnostic,
            cwd=ROOT, env=flags) as worker:
        rd, wr = worker.stdout.fileno(), worker.stdin.fileno()
        env = dict(os.environ, TEXTILE_GPU_DEVICE="portable", TEXTILE_GPU_POLICY="benchmark",
                   TEXTILE_GPU_PROTOCOL="variational-v2", TEXTILE_GPU_READ_FD=str(rd),
                   TEXTILE_GPU_WRITE_FD=str(wr))
        try:
            output = subprocess.check_output(["node", "benchmarks/native-spatial-retry.mjs"],
                                            pass_fds=(rd, wr), cwd=ROOT, env=env, timeout=90)
        finally:
            worker.stdin.close()
        if worker.wait(timeout=5):
            raise RuntimeError("Native worker failed")
        diagnostic.seek(0)
        return json.loads(output), [json.loads(line) for line in diagnostic] if trace else []


@unittest.skipUnless(os.name == "posix" and shutil.which("c++") and shutil.which("node")
                     and (ROOT / "node_modules/three").is_dir(), "Requires Node, Three.js and C++17")
class SpatialRetry(unittest.TestCase):
    def test_strict_contact_release_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "solver"
            subprocess.run(["c++", "-std=c++17", "-O3", "-ffp-contract=off",
                            "native/textile_gpu/solver.cpp", "-o", binary],
                           cwd=ROOT, check=True, timeout=140)
            baseline, _ = measure(binary, False, True)
            candidate, _ = measure(binary, True, False)
            restarted, _ = measure(binary, True, True)
            logged, trace = measure(binary, True, False, trace=True)
        self.assertEqual(len(candidate["sequences"]), 4)
        for original, result, reference, diagnostic in zip(
                baseline["sequences"], candidate["sequences"], restarted["sequences"], logged["sequences"]):
            old = original["frames"]
            self.assertEqual([r["accepted"] for r in old], [True, False])
            self.assertGreater(old[1]["unresolvedJ"], 0)
            self.assertEqual(old[1]["raw"], 0)
            frames = result["frames"]
            self.assertEqual(len(frames), 3)
            self.assertEqual(old[0]["state"], frames[0]["state"])
            self.assertGreater(frames[0]["state"]["forceN"], 0)
            self.assertTrue(frames[0]["state"]["nodes"])
            self.assertEqual(frames[-1]["state"]["nodes"], [])
            self.assertEqual(frames[-1]["state"]["forceN"], 0)
            for frame, replay, log in zip(frames, reference["frames"], diagnostic["frames"]):
                self.assertTrue(frame["accepted"])
                self.assertEqual(frame["raw"], 0)
                self.assertEqual(frame["unresolvedJ"], 0)
                self.assertLessEqual(frame["netJ"], 1e-15)
                self.assertEqual(frame["state"], replay["state"])
                self.assertEqual(frame["state"], log["state"])
                self.assertEqual(frame["netJ"], replay["netJ"])
            self.assertLess(frames[1]["sweeps"], old[1]["sweeps"])
            saved = reference["frames"][-1]["sweeps"] - frames[-1]["sweeps"]
            self.assertGreater(saved, 0)  # no self impulse even on the midpoint-only schedule
        trials = [r for r in trace if r["energy"] == "trial"]
        profiles = [r for r in trace if r["energy"] == "host"]
        self.assertEqual([r["trial"] for r in profiles], [r["trial"] for r in trials])
        self.assertTrue(any(row["reused"] and row["hits"] for row in profiles))
        for row in profiles:
            self.assertGreater(row["stages"]["SolveSkin"][0], 0)
            self.assertGreaterEqual(row["queries"], row["hits"])
            self.assertGreaterEqual(row["pairs"], row["edges"] + row["reverse"])
            for calls, inclusive, exclusive in row["stages"].values():
                self.assertGreater(calls, 0)
                self.assertGreaterEqual(inclusive, exclusive)
                self.assertGreaterEqual(exclusive, -1e-8)
        self.assertTrue(any(r["prefix"] > 0 for r in trials))
        self.assertTrue(any(r["gainJ"] > 0 for r in trials))
        for row in trials:
            terms = math.fsum(article[t + "DeltaJ"] for article in row["articles"]
                              for t in ["membrane", "bend", "kinetic", "gravity"])
            self.assertAlmostEqual(terms + row["seamDeltaJ"] + row["handleDeltaJ"] - row["workJ"],
                                   row["gainJ"], delta=1e-15)
        print(json.dumps({"scope": "Synthetic moving tetrahedron and 32-face sewn chart at 1/240 s",
                          "control": baseline, "directional": candidate}, separators=(",", ":")))


if __name__ == "__main__":
    unittest.main()
