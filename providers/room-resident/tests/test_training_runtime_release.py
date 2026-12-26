import json,subprocess,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from training_runtime_release import FILES,REMOTE_STAGE,release_bundle,digest
import vast_compute

class RuntimeReleaseTests(unittest.TestCase):
    def stage(self,root,identity,bundle,rollback=False):
        return subprocess.run([sys.executable,"-B","-c",REMOTE_STAGE,str(root),identity,digest(bundle),"rollback" if rollback else "stage"],input=bundle,capture_output=True)
    def test_legacy_controller_normal_restart_loads_future_release_and_can_rollback(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d);remote=base/"remote";remote.mkdir();source=base/"source";source.mkdir()
            legacy=remote/"mflux_checkpoint_runner.py"
            legacy.write_text("import sys,time;print('legacy-start',flush=True);time.sleep(.4);print('legacy-end')")
            (remote/"launch.lock").touch();(remote/"mflux_training_runtime.py").write_text("# old code")
            data=remote/"dataset";data.mkdir();(data/"sentinel").write_bytes(b"private fixture unchanged")
            cache=remote/"encoded-cache-v1";cache.mkdir();(cache/"sentinel").write_bytes(b"cached fixture")
            for f in FILES:(source/f).write_text("# fixture")
            (source/"mflux_checkpoint_runner.py").write_text("import os,sys,json;from pathlib import Path;Path('new-entry.json').write_text(json.dumps({'argv':sys.argv,'release':os.environ['ROOM_TRAINING_RUNTIME_RELEASE'],'policy':json.loads(Path('runtime-policy.json').read_text())}))")
            old=subprocess.Popen([sys.executable,str(legacy)],stdout=subprocess.PIPE,text=True)
            self.assertEqual(old.stdout.readline().strip(),"legacy-start")
            identity,bundle=release_bundle(source)
            result=self.stage(remote,identity,bundle);self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)["release"],identity)
            self.assertEqual(old.communicate(timeout=5)[0].strip(),"legacy-end")
            self.assertEqual((remote/"mflux_training_runtime.py").read_text(),"# old code")
            self.assertEqual((data/"sentinel").read_bytes(),b"private fixture unchanged")
            # Old controller uses the exact same normal restart command and
            # existing checkpoint/cache directories, never bootstrap/rent.
            checkpoint=remote/"output/checkpoints/0000848_checkpoint.zip";checkpoint.parent.mkdir(parents=True);checkpoint.write_bytes(b"native checkpoint fixture")
            (remote/"done").write_text("75");(remote/"yield").touch()
            env=remote/"env/bin";env.mkdir(parents=True);(env/"python").symlink_to(sys.executable)
            def ssh(args,cmd,**kw):
                run=subprocess.run(cmd,shell=True,input=kw.get("data"),capture_output=True)
                if run.returncode:raise RuntimeError(run.stderr)
                return run.stdout
            policy={"low_ram":False,"cache_limit_gb":2,"gradient_checkpointing":True}
            with patch.object(vast_compute,"run_ssh",side_effect=ssh):
                vast_compute.restart_training_runtime([],str(remote),str(checkpoint),policy)
            for _ in range(100):
                if (remote/"new-entry.json").exists():break
                time.sleep(.02)
            result=json.loads((remote/"new-entry.json").read_text())
            self.assertEqual(result["release"],identity);self.assertEqual(result["policy"],policy)
            self.assertIn(str(checkpoint),result["argv"]);self.assertIn(str(cache),result["argv"])
            self.assertEqual((cache/"sentinel").read_bytes(),b"cached fixture")
            self.assertEqual((checkpoint).read_bytes(),b"native checkpoint fixture")
            self.assertEqual(self.stage(remote,identity,bundle).returncode,0)
            # Corrupt expected SHA must be rejected before any pointer change.
            wrong=subprocess.run([sys.executable,"-B","-c",REMOTE_STAGE,str(remote),identity,"0"*64,"stage"],input=bundle,capture_output=True)
            self.assertNotEqual(wrong.returncode,0)
            rollback=self.stage(remote,"",b"",rollback=True);self.assertEqual(rollback.returncode,0,rollback.stderr)
            self.assertEqual(json.loads(rollback.stdout)["release"],"legacy")
            old_again=subprocess.run([sys.executable,str(legacy)],capture_output=True,text=True)
            self.assertIn("legacy-end",old_again.stdout)
