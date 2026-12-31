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

    def test_complete_variational_qualification_and_speed_policy(self):
        m=manifest()
        paths=("textile_session_worker.mjs","web/textile_device_solver.js","web/textile_shell.js","web/textile_physics.js","web/room_fabric.js","web/textile_contact.js","web/textile_attachment_geometry.js","web/textile_kinematic_surface.js","web/textile_occupancy.js",
               "native/textile_gpu/solver.cpp","native/textile_gpu/solver_metal.mm","native/textile_gpu/metal_runtime.hpp","native/textile_gpu/metal_binary64.hpp","native/textile_gpu/ordered_contact.hpp","native/textile_gpu/kinematic_contact.hpp","native/textile_gpu/capsule_parallel.hpp","native/textile_gpu/ordered_parallel.hpp","native/textile_gpu/skin_parallel.hpp","native/textile_gpu/energy_parallel.hpp","native/textile_gpu/skin_contact.hpp","native/textile_gpu/coupled_contact.hpp","native/textile_gpu/coupled_worker.hpp","native/textile_gpu/fine_history.hpp","native/textile_gpu/legacy_shell.hpp","native/textile_gpu/rigid_scene.hpp","native/textile_gpu/outer_interval.hpp","native/textile_gpu/outer_contact.hpp","native/textile_gpu/skin_interval.hpp","native/textile_gpu/occupancy_contact.hpp","benchmarks/metal_shell_source.py","benchmarks/metal_precision.py")
        m["files"].update({name:"b"*64 for name in paths})
        kernel=hashlib.sha256(json.dumps(m["files"],sort_keys=True,separators=(",",":")).encode()).hexdigest()
        m["kernel"]=kernel
        spec=m["metal"];spec.update(protocol="variational-v2",kernel=kernel,source_sha256="b"*64,host_reserve_bytes=512<<20)
        q=spec["qualification"];q.update(protocol="variational-v2",kernel=kernel,device="metal",precision="binary64",machine="Apple M2",asset_sha256="1"*64,accepted_work_exact=True,contact_receipts_exact=True,history_exact=True,
            fallbacks=0,metal_full_intervals=5,verified_intervals=5,reference_seconds=1,signed_deficits=0,swept_failures=0,dense_mismatches=0,material_address_mismatches=0,tactile_mismatches=0,rss_bytes=256<<20)
        self.assertEqual(eligible(m,MEM,"Apple M2"),spec)
        for key,bad in [("metal_full_intervals",0),("verified_intervals",4),("signed_deficits",1),("contact_receipts_exact",False),("asset_sha256",""),("rss_bytes",MEM),("reference_seconds",True)]:
            other=copy.deepcopy(m);other["metal"]["qualification"][key]=bad
            self.assertIsNone(eligible(other,MEM,"Apple M2"),key)
        other=copy.deepcopy(m);other["files"].pop("native/textile_gpu/outer_contact.hpp")
        self.assertIsNone(eligible(other,MEM,"Apple M2"))
        q["metal_wall_ms"]=2000
        self.assertEqual(eligible(m,MEM,"Apple M2"),spec) # correctness still qualifies
        self.assertFalse(local_preferred(spec,None))      # never silently slow owner auto route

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
