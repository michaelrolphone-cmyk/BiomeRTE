import contextlib
import json
import os
from pathlib import Path
import subprocess as sp
import tempfile
import unittest
from unittest.mock import patch

import sensenova_stage as stage
import sensenova_gguf_pack as gp

class StageRecovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        previous = Path.cwd(); os.chdir(self.root); self.addCleanup(os.chdir, previous)
        self.events = []
        self.output = lambda *a: { "nvidia-smi": "6.1", "nvcc":"12.8", "c++":"11" }[a[0]]
        for name in ["sensenova_verify.cmake","tests/sensenova_gguf_check.cpp","sensenova_gguf_pack.py",
                     "sensenova_qualify_worker.py","sensenova_resident_worker.py","tests/fixtures/sensenova_public_room_capacity.json"]:
            p=Path(name);p.parent.mkdir(parents=True,exist_ok=True);p.write_text("original")
        Path("session-config.json").write_text('{"qualifyPersistent":true}')
        self.stack=self.enterContext(contextlib.ExitStack()) if hasattr(self,"enterContext") else contextlib.ExitStack()
        if not hasattr(self,"enterContext"):self.addCleanup(self.stack.close)
        for target, replacement in [(stage,"run"),(stage,"run_transfer"),(stage,"output"),(stage,"get_source"),(stage,"fetch_one"),(gp,"pack")]:
            self.stack.enter_context(patch.object(target,replacement,getattr(self,"run_command" if replacement in ("run","run_transfer") else replacement)))
        self.break_verify=True
    def get_source(self):self.events.append("verify-source")
    def fetch_one(self,j,file,remote,expected):
        self.events.append("download:"+file.name);file.write_text(expected)
    def pack(self,l,p,o):self.events.append("pack");o.write_bytes(b"test pack");return {"test":True}
    def run_command(self,*args):
        command=str(args[0]); self.events.append(command)
        if command=="cmake" and args[1]=="--build":
            target=args[args.index("--target")+1];self.events.append("compile:"+target)
            dest=stage.NATIVE if target=="sensenova-decision-infer" else stage.VERIFY
            dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_text("native" if dest==stage.NATIVE else Path("tests/sensenova_gguf_check.cpp").read_text())
        elif command==str(stage.VERIFY) and self.break_verify:raise sp.CalledProcessError(17,args)
        elif len(args)>1 and args[1]=="sensenova_qualify_worker.py":
            self.events.append("qualify");Path("qualification.json").write_text("{}")
        elif len(args)>1 and args[1]=="sensenova_resident_worker.py":self.events.append("load")

    def test_same_lease_repair_only_rebuilds_changed_owned_target(self):
        j=stage.Journal(self.root,"1"*32)
        with self.assertRaises(sp.CalledProcessError) as e:stage.main(j)
        self.assertEqual(j.failure(e.exception),17)
        fault=json.loads(Path("repairable.json").read_text())
        self.assertEqual((fault["stage"],fault["attempt"],fault["exitCode"]),("native-byte-verification","1"*32,17))
        self.assertEqual(Path("done").read_text(),"17\n")
        self.assertFalse(Path("stages/native-byte-verification.ok.json").exists())
        # Simulate supervisor archiving the old attempt, then a verified bundle update.
        Path("repairable.json").rename("first.failure");Path("done").rename("first.done")
        Path("tests/sensenova_gguf_check.cpp").write_text("new native verifier source")
        self.break_verify=False
        stage.main(stage.Journal(self.root,"2"*32))
        self.assertEqual(self.events.count("compile:sensenova-decision-infer"),1)
        self.assertEqual(self.events.count("compile:biome-verify-gguf"),2)
        self.assertEqual(self.events.count("download:model.gguf"),1)
        self.assertEqual(self.events.count("download:projector.gguf"),1)
        self.assertEqual(self.events.count("pack"),1)
        self.assertEqual(self.events.count("qualify"),1)
        self.assertEqual(self.events.count("load"),1)
        self.assertEqual(Path("done").read_text(),"0\n")
        self.assertFalse(Path("repairable.json").exists())
        # Reopening only the live worker must not reuse a dead process or rerun qualification.
        stage.main(stage.Journal(self.root,"3"*32))
        self.assertEqual(self.events.count("qualify"),1)
        self.assertEqual(self.events.count("load"),2)

    def test_stale_files_or_input_invalidate_just_their_phase(self):
        out=Path("asset"); called=[]
        def work():called.append(True);out.write_text("good")
        j=stage.Journal(self.root,"a"*32)
        for _ in range(2): j.step("owned",{"version":1},[out],work)
        out.write_text("evil")
        j.step("owned",{"version":1},[out],work)
        j.step("owned",{"version":2},[out],work)
        out.unlink()
        j.step("owned",{"version":2},[out],work)
        self.assertEqual(len(called),4)
        self.assertEqual(out.read_text(),"good")

    def test_missing_host_dependency_is_not_verifier_repair(self):
        j=stage.Journal(self.root,"b"*32);j.stage="prerequisites"
        j.failure(sp.CalledProcessError(12,["apt"]))
        self.assertFalse(Path("repairable.json").exists())
        self.assertEqual(Path("done").read_text(),"12\n")

    def test_transport_evidence_is_repairable_but_auth_errors_are_not(self):
        j=stage.Journal(self.root,"c"*32);j.stage="pinned-model-fetch"
        self.assertTrue(stage.is_transfer_fault("curl",28,""))
        self.assertFalse(stage.is_transfer_fault("curl",22,"The requested URL returned error: 403"))
        self.assertTrue(stage.is_transfer_fault("git",128,"Could not resolve host: github.com"))
        self.assertFalse(stage.is_transfer_fault("git",128,"not our ref 01235"))
        j.failure(stage.InterruptedTransfer(28,["curl"]))
        self.assertEqual(json.loads(Path("repairable.json").read_text())["kind"],"transfer-interruption")

    def test_malformed_attempt_rejected(self):
        with self.assertRaises(ValueError):stage.Journal(self.root,"../../../untrusted")

class TransferBoundary(unittest.TestCase):
    def test_complete_partial_file_is_promoted_without_redownloading(self):
        import hashlib
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            good=root/"model.gguf"; part=root/"model.gguf.part";part.write_bytes(b"all published bytes")
            expected=hashlib.sha256(part.read_bytes()).hexdigest(); j=stage.Journal(root)
            with patch.object(stage,"run_transfer",side_effect=AssertionError("should not call network")):
                stage.fetch_one(j,good,"neutral.gguf",expected)
            self.assertEqual(good.read_bytes(),b"all published bytes")
            self.assertFalse(part.exists())

if __name__=="__main__":unittest.main()
