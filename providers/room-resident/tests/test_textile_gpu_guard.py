"""CUDA admission and inherited pipes, without a GPU or a rental."""
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch

import textile_session_guard as guard


UUID = "GPU-12345678-1234-4567-8910-111213141516"
MEM = 4 * 1024**3
MIB = 1024**2


def release(binary="b"*64):
    files = {"textile_gpu.mjs": "d"*64, guard.CUDA_SOURCE: "c"*64}
    kernel = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    q = dict(sha256=binary, kernel=kernel, ordered_exact=True, cpu_wall_ms=2,
             cuda_wall_ms=1, accepted_seconds=0.25, virtual_bytes=2*1024**3)
    spec = dict(sha256=binary, kernel=q["kernel"], source_sha256="c"*64,
                gpu_uuid=UUID, driver_version="123.45", buffer_bytes=64*MIB,
                vram_bytes=512*MIB, reserve_bytes=256*MIB, qualification=q)
    return dict(files=files, kernel=q["kernel"], cuda=spec)

def solver_release(binary="b"*64):
    m=release(binary)
    files=m["files"]
    del files[guard.CUDA_SOURCE]
    for name in (guard.SOLVER_SOURCE,"web/textile_device_solver.js","web/textile_shell.js",
                 "native/textile_gpu/ordered_contact.hpp", "native/textile_gpu/kinematic_contact.hpp","native/textile_gpu/capsule_parallel.hpp","native/textile_gpu/ordered_parallel.hpp","native/textile_gpu/skin_parallel.hpp","native/textile_gpu/energy_parallel.hpp", "native/textile_gpu/skin_contact.hpp", "native/textile_gpu/coupled_contact.hpp", "native/textile_gpu/coupled_worker.hpp","native/textile_gpu/fine_history.hpp","native/textile_gpu/legacy_shell.hpp","native/textile_gpu/rigid_scene.hpp","native/textile_gpu/outer_interval.hpp","native/textile_gpu/outer_contact.hpp","native/textile_gpu/skin_interval.hpp","native/textile_gpu/occupancy_contact.hpp","web/textile_occupancy.js","textile_session_worker.mjs","web/textile_physics.js",
                 "web/room_fabric.js","web/textile_contact.js","web/textile_attachment_geometry.js","web/textile_kinematic_surface.js"):
        files[name]=hashlib.sha256(name.encode()).hexdigest()
    kernel=hashlib.sha256(json.dumps(files,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    m["kernel"]=kernel
    spec=m["cuda"]
    spec.update(kernel=kernel,protocol=guard.SOLVER_PROTOCOL,source_sha256=files[guard.SOLVER_SOURCE],
                address_limit_bytes=8*1024**3,host_reserve_bytes=256*MIB,buffer_bytes=128*MIB)
    spec["qualification"].update(kernel=kernel,protocol=guard.SOLVER_PROTOCOL,device="cuda",
        precision="binary64",workload="loaded",device_intervals=3,fallbacks=0,
        reference_seconds=.25,verified_intervals=3,signed_deficits=0,swept_failures=0,
        dense_mismatches=0,material_address_mismatches=0,tactile_mismatches=0,
        asset_sha256="8"*64,accepted_work_exact=True,contact_receipts_exact=True,history_exact=True,
        virtual_bytes=6*1024**3,rss_bytes=175*MIB,vram_bytes=290*MIB,
        gpu_uuid=UUID,driver_version="123.45")
    return m


class Eligibility(unittest.TestCase):
    def test_sharing_requires_measured_primary_and_retires_on_new_demand(self):
        manifest=solver_release()
        spec=manifest["cuda"]
        primary=dict(lease_sha256=hashlib.sha256(b"active").hexdigest(),pid=44,start="331",
                     boot_id="boot",vram_bytes=5248*MIB)
        spec["shared_primary"]=primary
        q=spec["qualification"]
        q.update(shared_primary=primary.copy(),primary_alone_p95_ms=40,primary_shared_p95_ms=40)
        state=dict(start="331",cpu=4.2)
        with patch.object(guard.fence,"read",return_value="boot"), \
             patch.object(guard.fence,"proc_state",return_value=state):
            self.assertIsNone(guard.cuda_release(manifest,MEM,"different"))
            q["primary_shared_p95_ms"]=41
            self.assertIsNone(guard.cuda_release(manifest,MEM,"active"))
            q["primary_shared_p95_ms"]=40
            released=guard.cuda_release(manifest,MEM,"active")
            self.assertIsNotNone(released)
            self.assertNotIn("_idle_cpu",spec)
            def sample(rows="44,5248",pid=None,util=0):
                with patch.object(subprocess,"check_output",side_effect=[
                        f"{UUID}, 123.45, 16750, {util}\n",rows]):
                    return guard.gpu_idle(released,pid)
            self.assertTrue(sample())
            self.assertFalse(sample(util=1))
            self.assertTrue(sample("44,5248\n83,160",83,100))
            for rows in ("44,5250","44,5248\n19,1","44,5248\n44,5248","19,5248",""):
                self.assertFalse(sample(rows))
            state["cpu"]+=.01
            self.assertFalse(sample("44,5248\n83,160",83,100))
            state.update(cpu=4.2,start="332")
            self.assertFalse(sample())
            self.assertIsNone(guard.cuda_release(manifest,MEM,"active"))
        with patch.object(guard.fence,"read",return_value="new boot"):
            self.assertIsNone(guard.cuda_release(manifest,MEM,"active"))

    def test_solver_identity_cannot_reuse_candidates_or_cpu_measurements(self):
        m=solver_release()
        self.assertEqual(guard.cuda_release(m,MEM),m["cuda"])
        for key,value in (("protocol","candidates-v1"),("device","portable"),
                          ("precision","float32"),("workload",""),("fallbacks",1),
                          ("asset_sha256","unsigned"),("accepted_work_exact",False),
                          ("contact_receipts_exact",False),("history_exact",False),("device_intervals",0),("gpu_uuid","other"),("driver_version","other")):
            bad=copy.deepcopy(m)
            bad["cuda"]["qualification"][key]=value
            with self.subTest(key=key):
                self.assertIsNone(guard.cuda_release(bad,MEM))
        for field in (guard.SOLVER_SOURCE,"web/textile_device_solver.js","textile_gpu.mjs"):
            bad=copy.deepcopy(m)
            bad["files"][field]="0"*64
            self.assertIsNone(guard.cuda_release(bad,MEM))

    def test_accepted_work_is_not_independent_geometry_or_sensor_proof(self):
        for key,value in (("reference_seconds",.2),("verified_intervals",2),
                          ("signed_deficits",7),("swept_failures",1),
                          ("dense_mismatches",1),("material_address_mismatches",1),
                          ("tactile_mismatches",1),("signed_deficits",False)):
            m=solver_release()
            q=m["cuda"]["qualification"]
            with self.subTest(key=key,value=value):
                q[key]=value
                self.assertIsNone(guard.cuda_release(m,MEM))
                del q[key]
                self.assertIsNone(guard.cuda_release(m,MEM))

    def test_exact_source_binary_and_measured_benefit(self):
        m = release()
        self.assertEqual(guard.cuda_release(m, MEM), m["cuda"])
        self.assertIsNone(guard.cuda_release({}, MEM))
        for section, key, value in [
                ("files", guard.CUDA_SOURCE, "d"*64),
                ("cuda", "sha256", "../unapproved"),
                ("cuda", "kernel", "c"*64),
                ("cuda", "gpu_uuid", "GPU-partial"),
                ("cuda", "buffer_bytes", MEM),
                ("cuda", "reserve_bytes", -1),
                ("qualification", "sha256", "a"*64),
                ("qualification", "kernel", "c"*64),
                ("qualification", "ordered_exact", 1),
                ("qualification", "virtual_bytes", MEM+1),
                ("qualification", "accepted_seconds", 0),
                ("qualification", "cpu_wall_ms", float("inf")),
                ("qualification", "cuda_wall_ms", 2)]:
            case = copy.deepcopy(m)
            (case["cuda"] if section == "qualification" else case)[section][key] = value
            with self.subTest(section=section, key=key):
                self.assertIsNone(guard.cuda_release(case, MEM))

    def test_virtual_driver_mapping_does_not_expand_physical_reservation(self):
        m=release()
        spec=m["cuda"]; q=spec["qualification"]
        spec.update(address_limit_bytes=8*1024**3,host_reserve_bytes=256*MIB)
        q.update(virtual_bytes=6*1024**3,rss_bytes=128*MIB,vram_bytes=160*MIB)
        self.assertEqual(guard.cuda_release(m,MEM),spec)
        for key,value in (("rss_bytes",257*MIB),("vram_bytes",513*MIB),("virtual_bytes",9*1024**3)):
            bad=copy.deepcopy(m);bad["cuda"]["qualification"][key]=value
            self.assertIsNone(guard.cuda_release(bad,MEM))
        bad=copy.deepcopy(m);bad["cuda"]["host_reserve_bytes"]=MEM+1
        self.assertIsNone(guard.cuda_release(bad,MEM))

    def test_fails_closed_on_primary_demand_or_unknown_hardware(self):
        spec = release()["cuda"]

        def idle(apps="", pid=None, free=1024, util=0, driver="123.45", uuid=UUID):
            with patch.object(subprocess, "check_output", side_effect=[
                    f"{uuid}, {driver}, {free}, {util}\n", apps]):
                return guard.gpu_idle(spec, pid)

        self.assertTrue(idle())
        self.assertTrue(idle("18, 410", 18, 400, 100))
        self.assertFalse(idle("18, 410", 18, 300))
        self.assertFalse(idle("18, 550", 18))
        self.assertFalse(idle("18, 10\n19, 12", 18))
        self.assertFalse(idle("19, 10", 18))
        self.assertFalse(idle("18, 0"))
        self.assertFalse(idle(util=1))
        self.assertFalse(idle(free=767))
        self.assertFalse(idle(uuid="GPU-other"))
        self.assertFalse(idle(driver="111.10"))
        self.assertFalse(idle(free="[N/A]"))
        with patch.object(subprocess, "check_output", side_effect=FileNotFoundError()):
            self.assertFalse(guard.gpu_idle(spec))


@unittest.skipUnless(sys.platform == "linux" and shutil.which("node"), "Linux guard")
class GuardedPipe(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        # A test-only byte echo executable exercises descriptor lifetime.
        # The solver's native v1 identity rejection is covered separately.
        binary = Path(shutil.which("cat")).read_bytes()
        sha = hashlib.sha256(binary).hexdigest()
        self.manifest = release(sha)
        self.path = self.root/"gpu"/sha
        self.path.parent.mkdir()
        self.path.write_bytes(binary)
        self.path.chmod(0o700)
        self.marker = self.root/"receipts"
        self.marker.mkdir()
        root = patch.object(guard, "ROOT", self.root)
        self.addCleanup(root.stop)
        root.start()

    def test_symlink_or_different_bytes_never_executed(self):
        child = guard.CudaChild(self.manifest["cuda"], self.marker, "test")
        self.path.write_bytes(b"unapproved")
        with self.assertRaisesRegex(RuntimeError, "helper differs"):
            child.start(None, self.root)
        self.path.unlink()
        self.path.symlink_to(shutil.which("cat"))
        with self.assertRaises(OSError):
            child.start(None, self.root)
        self.assertIsNone(child.proc)

    def run_guard(self, ready):
        # Simulate only the admission telemetry and the pinned JS program.
        # Actual subprocesses, blocking pipes, PID receipts and Node permission
        # restrictions exercise the same Linux process boundary as production.
        (self.root/"textile_session_worker.mjs").write_text("""
import {readSync,writeSync} from 'node:fs';
import {createInterface} from 'node:readline';
for await (const line of createInterface({input:process.stdin})) {
    const r={child:process.permission.has('child'),gpu:process.env.TEXTILE_GPU_DEVICE};
    if (r.gpu) {
        const buf=Buffer.alloc(3);
        writeSync(Number(process.env.TEXTILE_GPU_WRITE_FD), Buffer.from('abc'));
        readSync(Number(process.env.TEXTILE_GPU_READ_FD), buf, 0, 3, null);
        r.echo=buf.toString();
        r.policy=process.env.TEXTILE_GPU_POLICY;
        r.protocol=process.env.TEXTILE_GPU_PROTOCOL;
    }
    console.log(JSON.stringify(r));
}
""")
        cfg = dict(lease="example", operation="neutral", deadline=time.time()+20,
                   memory_bytes=MEM, pids=16, kernel=self.manifest["kernel"])
        incoming = json.dumps(dict(kind="warm", kernel=cfg["kernel"],
                                   TEXTILE_GPU_POLICY="benchmark", cuda={"binary": "ignored"}))
        inp, out = io.BytesIO((incoming+"\n").encode()), io.BytesIO()
        fence = guard.fence

        def sample(cg, marker):
            value = fence.Sample(0, 0, time.monotonic(), 0, 0, 2*MEM)
            return value, list(fence.portable_receipts(marker)), {}

        with (patch.object(guard, "bundle", return_value=(self.root, self.manifest)),
              patch.object(guard, "gpu_idle", return_value=ready),
              patch.object(guard, "NODE", Path(shutil.which("node"))),
              patch.object(fence, "marker_path", return_value=self.marker),
              patch.object(fence, "cgroup_root", return_value=self.root),
              patch.object(fence, "cpu_capacity", return_value=4),
              patch.object(fence, "portable_sample", side_effect=sample),
              patch.object(fence, "write"), patch.object(sys, "stdin", types.SimpleNamespace(buffer=inp)),
              patch.object(sys, "stdout", types.SimpleNamespace(buffer=out))):
            guard.run(cfg)
        self.assertEqual(list(self.marker.glob("portable-*.json")), [])
        return json.loads(out.getvalue())

    def test_preempt_and_unexpected_primary_are_fenced(self):
        for cause in ("unexpected demand", "preempt"):
            with self.subTest(cause=cause):
                gpu = guard.CudaChild(self.manifest["cuda"], self.marker, cause)
                inherited = []
                try:
                    _, fds = gpu.start(None, self.root)
                    # The production Node worker holds both inherited pipes
                    # after the guard detaches. Without the second writer the
                    # echo fixture may exit on EOF before the preemption signal.
                    for fd in fds:
                        inherited.append(os.dup(fd))
                    gpu.detach()
                    self.assertEqual(json.loads(gpu.receipt.read_text())["pid"], gpu.proc.pid)
                    if cause == "preempt":
                        with (patch.object(guard.fence, "marker_path", return_value=self.marker),
                              patch.object(guard.fence, "cgroup_root", return_value=self.root)):
                            r = guard.fence.control(dict(mode="preempt", lease="test"))
                        self.assertTrue(r["quiescent"])
                        self.assertEqual(r["terminated"], 1)
                        self.assertTrue((self.marker/"preempt").exists())
                    else:
                        with patch.object(guard, "gpu_idle", return_value=False):
                            gpu.monitor(types.SimpleNamespace(wait=lambda _: False))
                    self.assertLess(gpu.proc.wait(timeout=2), 0)
                finally:
                    for fd in inherited:
                        os.close(fd)
                    gpu.close()
                self.assertFalse(gpu.receipt.exists())

    def test_helper_overrun_retires_only_the_device(self):
        spec=dict(self.manifest["cuda"],host_reserve_bytes=1)
        gpu=guard.CudaChild(spec,self.marker,"overrun")
        state=dict(threads=1,rss=100)
        try:
            gpu.start(None,self.root)
            with patch.object(guard.fence,"proc_state",return_value=dict(
                    start=gpu.row["start"],rss=2,threads=2)),patch.object(gpu,"close") as close:
                gpu.account(state)
                close.assert_called_once()
        finally:
            gpu.close()
        gpu.account(state)
        self.assertEqual(state,dict(threads=1,rss=100))

    def test_only_autoselected_fds_reach_permission_restricted_worker(self):
        self.assertEqual(self.run_guard(True),
                         dict(child=False, gpu="cuda", policy="auto", echo="abc",protocol="candidates-v1"))
        self.manifest=solver_release(self.manifest["cuda"]["sha256"])
        self.assertEqual(self.run_guard(True),
                         dict(child=False, gpu="cuda", policy="auto", echo="abc",protocol="variational-v2"))

    def test_unavailable_helper_does_not_change_cpu_execution(self):
        self.assertEqual(self.run_guard(False), dict(child=False))
        self.path.unlink()
        self.assertEqual(self.run_guard(True), dict(child=False))


if __name__ == "__main__":
    unittest.main()
