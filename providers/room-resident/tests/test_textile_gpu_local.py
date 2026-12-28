"""Admission, priority and inherited transport tests, with no physical devices."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from textile_gpu_local import MetalChannel, eligible, local_preferred
from textile_session import SessionUnavailable
from textile_session_placement import Placement

MEM = 4 * 1024 ** 3
ROOT = Path(__file__).resolve().parents[1]


def manifest(binary=b"test"):
    files = {"textile_gpu.mjs": "d"*64, "native/textile_gpu/candidates.cpp": "a"*64}
    kernel = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    sha = hashlib.sha256(binary).hexdigest()
    spec = dict(machine="Apple M2", source_sha256="a"*64, buffer_bytes=64 << 20, kernel=kernel, sha256=sha)
    spec["qualification"] = dict(kernel=kernel, sha256=sha, accepted_seconds=1, workload="folded",
                                 ordered_exact=True, cpu_wall_ms=1000, metal_wall_ms=600)
    return dict(kernel=kernel, files=files, metal=spec)


class MetalAdmission(unittest.TestCase):
    def test_binds_device_and_physics(self):
        m = manifest()
        self.assertEqual(eligible(m, MEM, "Apple M2"), m["metal"])
        self.assertIsNone(eligible(m, MEM, "Wrong"))
        for key, bad in [("kernel", "a"*64), ("sha256", "c"*64), ("ordered_exact", 1),
                         ("accepted_seconds", 0), ("metal_wall_ms", 1001), ("cpu_wall_ms", float("nan"))]:
            other = copy.deepcopy(m)
            other["metal"]["qualification"][key] = bad
            self.assertIsNone(eligible(other, MEM, "Apple M2"))
        m["files"].pop("textile_gpu.mjs")
        self.assertIsNone(eligible(m, MEM, "Apple M2"))

    def test_compare_only_equal_workloads_and_elapsed_time(self):
        spec = manifest()["metal"]
        r = dict(spec["qualification"], owner_wall_ms=400)
        self.assertFalse(local_preferred(spec, r))
        self.assertTrue(local_preferred(spec, dict(r, owner_wall_ms=601)))
        self.assertTrue(local_preferred(spec, dict(r, accepted_seconds=.5)))
        self.assertTrue(local_preferred(spec, dict(r, workload="different")))
        self.assertFalse(local_preferred(None, r))

    @unittest.skipUnless(shutil.which("node") and shutil.which("cat"), "Local Node and pipe stand-in")
    def test_demand_evicts_the_pinned_child(self):
        # A copied Apple platform binary is killed by AMFI on this Mac.
        # A fixed script stand-in still exercises exact digest, pipes and preemption.
        data = b"#!/bin/sh\nexec /bin/cat\n"
        spec = manifest(data)["metal"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"gpu"/spec["sha256"]
            path.parent.mkdir()
            path.write_bytes(data)
            path.chmod(0o700)
            free = True
            def new():
                return MetalChannel(ROOT, tmp, spec, lambda: free, memory_bytes=MEM, timeout=10)
            c = new()
            try:
                self.assertEqual(c.call(dict(kind="warm", nonce="r"))["nonce"], "r")
                free = False
                self.assertIsNotNone(c.device.wait(timeout=2))
                with self.assertRaises(SessionUnavailable):
                    c.call(dict(kind="warm", nonce="r"))
            finally:
                c.close()
            with self.assertRaises(SessionUnavailable):
                new()
            free = True
            path.write_bytes(b"other")
            with self.assertRaises(SessionUnavailable):
                new()

    def test_warm_route_affinity_and_absent_device(self):
        p = Placement.__new__(Placement)
        p.source = p.catalog = ROOT
        p.memory, p.timeout, p.release = MEM, 10, {}
        p.gpu_idle = lambda: True
        p._matches = lambda: True
        p.remote = lambda epoch: "standard"
        p.manifest = manifest()
        with patch("textile_gpu_local.machine_name", return_value="Apple M2"):
            with patch("textile_gpu_local.MetalChannel", return_value="local metal"):
                self.assertEqual(p._accelerated("epoch"), "local metal")
            with patch("textile_gpu_local.MetalChannel", side_effect=OSError):
                self.assertEqual(p._accelerated("epoch"), "standard")
            p.manifest = {}
            self.assertEqual(p._accelerated("epoch"), "standard")
