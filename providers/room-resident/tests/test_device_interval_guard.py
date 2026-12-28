"""The supervisor and inherited descriptor trial run without a GPU."""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from benchmarks import device_interval_guard as trial



class FixtureSelection(unittest.TestCase):
    def test_exact_existing_case_and_fresh_order(self):
        self.assertEqual(trial.fixture_args({"fixture":"fresh-order"}),("fresh-order",12,None,[]))
        self.assertEqual(trial.fixture_args({"fixture":"quilt"}),("quilt",12,None,[]))
        self.assertEqual(trial.fixture_args({"fixture":"quilt","case":0}),("quilt",12,0,["--case","0"]))
        for case in (1, False, "0", "../snap"):
            with self.assertRaisesRegex(RuntimeError,"Invalid exact physical fixture case"):
                trial.fixture_args({"fixture":"quilt","case":case})
        for fixture in ("skin", "cut"):
            for n in range(6):
                self.assertEqual(trial.fixture_args({"fixture":fixture,"case":n}),(fixture,12,n,["--case",str(n)]))
        for case in (-1,6,True,1.0,None,"0"):
            with self.assertRaisesRegex(RuntimeError,"Invalid exact physical fixture case"):
                trial.fixture_args({"fixture":"skin","case":case})
        with self.assertRaisesRegex(RuntimeError,"Invalid exact physical fixture case"):
            trial.fixture_args({"fixture":"outer","case":0})
        with self.assertRaisesRegex(RuntimeError,"Unknown physical fixture"):
            trial.fixture_args({"fixture":"../owner-data"})


@unittest.skipUnless(sys.platform=="linux" and shutil.which("node") and shutil.which("cat"),"Linux guard")
class Trial(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        node=Path(shutil.which("node"))
        binary=Path(shutil.which("cat")).read_bytes()
        digest=hashlib.sha256(binary).hexdigest()
        helper=self.root/"gpu"/digest
        helper.parent.mkdir()
        helper.write_bytes(binary)
        helper.chmod(0o700)
        self.marker=self.root/"marker"
        self.marker.mkdir()
        code="""
import {readSync,writeSync} from "node:fs";
const b=Buffer.alloc(3);
writeSync(+process.env.TEXTILE_GPU_WRITE_FD,Buffer.from('xyz'));
readSync(+process.env.TEXTILE_GPU_READ_FD,b,0,b.length);
console.log(JSON.stringify({policy:process.env.TEXTILE_GPU_POLICY,
   protocol:process.env.TEXTILE_GPU_PROTOCOL,child:process.permission.has('child'),received:b.toString()}));
"""
        files={}
        for name in ("benchmarks/device-interval.mjs","native/textile_gpu/solver.cpp",
                     "native/textile_gpu/ordered_contact.hpp", "native/textile_gpu/kinematic_contact.hpp","native/textile_gpu/capsule_parallel.hpp","native/textile_gpu/ordered_parallel.hpp","native/textile_gpu/skin_parallel.hpp","native/textile_gpu/energy_parallel.hpp", "native/textile_gpu/skin_contact.hpp", "native/textile_gpu/coupled_contact.hpp", "native/textile_gpu/coupled_worker.hpp","native/textile_gpu/fine_history.hpp","native/textile_gpu/legacy_shell.hpp","native/textile_gpu/rigid_scene.hpp","native/textile_gpu/outer_interval.hpp","native/textile_gpu/outer_contact.hpp","native/textile_gpu/skin_interval.hpp","native/textile_gpu/occupancy_contact.hpp","web/textile_occupancy.js","web/textile_device_solver.js",
                     "textile_gpu.mjs","web/textile_physics.js","web/textile_shell.js","web/textile_kinematic_surface.js",
                     "node_modules/three/build/three.module.js"):
            path=self.root/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(code if name.startswith("benchmarks/") else "")
            files[name]=trial.sha(path)
        self.cfg=dict(lease="trial",operation="example",deadline=time.time()+15,
            uuid="test",driver="driver",primary={},sha256=digest,files=files,
            host_bytes=256<<20,node_bytes=4<<30,vram_bytes=512<<20,
            address_bytes=6<<30,buffer_bytes=64<<20,pids=32,
            primary_gpu_reserve_bytes=512<<20,primary_reserve_bytes=0)
        def sample(root,marker):
            return trial.fence.Sample(0,0,time.monotonic(),0,0,8<<30), list(trial.fence.portable_receipts(marker)), {}
        for op in (patch.object(trial,"NODE",node),patch.object(trial,"NODE_BINARY",trial.sha(node)),
                   patch.object(trial,"__file__",str(self.root/"benchmarks/device_interval_guard.py")),
                   patch.object(trial.fence,"write"),patch.object(trial.fence,"marker_path",return_value=self.marker),
                   patch.object(trial.fence,"portable_sample",side_effect=sample),
                   patch.object(trial.fence,"cpu_capacity",return_value=4),
                   patch.object(trial.fence,"cgroup_root",return_value=self.root),
                   patch.object(trial,"gpu",return_value=dict(driver="driver",apps={},free=2<<30,util=0))):
            op.start()
            self.addCleanup(op.stop)
    def test_inherited_descriptors_and_teardown(self):
        result=trial.run(self.cfg)
        self.assertEqual(result["report"],dict(policy="benchmark",protocol="variational-v2",child=False,received="xyz"))
        self.assertEqual(list(self.marker.glob("portable-*.json")),[])
    def test_no_new_work_after_preemption_or_drift(self):
        (self.marker/"preempt").touch()
        with self.assertRaisesRegex(RuntimeError,"preempted"):
            trial.run(self.cfg)
        self.assertFalse(list(self.marker.glob("portable-*.json")))
        (self.root/"web/textile_physics.js").write_text("changed")
        with self.assertRaisesRegex(RuntimeError,"source changed"):
            trial.run(self.cfg)
    def test_persisted_quilt_profile_requires_exact_physical_snapshot(self):
        cfg = dict(self.cfg, fixture="quilt", profile=True)
        with self.assertRaisesRegex(RuntimeError, "Profiling requires"):
            trial.run(cfg)
        cfg["case"] = 0
        with self.assertRaisesRegex(RuntimeError, "Incomplete persisted quilt packet"):
            trial.run(cfg)
        frame = "benchmarks/qualified-private/folded-quilt.json"
        for name in ("benchmarks/device-quilt.mjs", "web/room_fabric.js", "web/objects.json",
                     "web/textile_contact.js", frame):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((self.root / "benchmarks/device-interval.mjs").read_bytes())
            cfg["files"][name] = trial.sha(path)
        result = trial.run(cfg)
        self.assertEqual(result["case"], 0)
        self.assertEqual(result["fixture"], "quilt")
        (self.root / frame).write_text("changed")
        with self.assertRaisesRegex(RuntimeError, "Trial source changed"):
            trial.run(cfg)
    def test_busy_primary_or_device_growth(self):
        for obs in [dict(apps={},util=10),dict(apps={51:128<<20},util=0)]:
            with patch.object(trial,"gpu",return_value=dict(driver="driver",free=2<<30,**obs)):
                with self.assertRaises(RuntimeError):
                    trial.run(self.cfg)
            self.assertFalse(list(self.marker.glob("portable-*.json")))

    def test_only_pinned_fixture_and_integer_size(self):
        for update in ({"fixture":"../other"}, {"fixture":"box"}, {"grid":True},
                       {"fixture":"rollback","grid":12}, {"grid":0}):
            with self.subTest(update=update), self.assertRaises(RuntimeError):
                trial.run({**self.cfg,**update})
        r=trial.run({**self.cfg,"fixture":"interval","grid":100})
        self.assertEqual(r["grid"],100)
        self.assertEqual(r["fixture_sha256"],self.cfg["files"]["benchmarks/device-interval.mjs"])

    def test_distinct_device_and_primary_pressure(self):
        for free,own,why in ((1<<30,513<<20,"Helper VRAM"),(700<<20,128<<20,"headroom")):
            with patch.object(trial,"gpu",return_value=dict(driver="driver",apps={17:own},free=free,util=0)):
                with self.assertRaisesRegex(RuntimeError,why):
                    trial.observe(self.cfg,{},17)

    def test_exiting_node_cannot_retire_helper_mid_sample(self):
        # The guard samples device totals and process attribution separately.
        # A helper losing its final writer between these queries used to exit.
        original = trial.observe
        observed = []
        def check_live(cfg, primary, pid=None):
            if pid is not None and pid > 0:
                time.sleep(.03)
                state = trial.fence.proc_state(pid)
                self.assertTrue(state and state.get("state") != "Z")
                observed.append(pid)
            return original(cfg, primary, pid)
        with patch.object(trial, "observe", side_effect=check_live):
            result = trial.run(self.cfg)
        self.assertGreaterEqual(len(observed), 1)
        self.assertEqual(result["peak"]["samples"], len(observed))
        self.assertIsNone(trial.fence.proc_state(observed[-1]))
        self.assertEqual(list(self.marker.glob("portable-*.json")), [])
