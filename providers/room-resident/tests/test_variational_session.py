"""Native portable control, exact batch handoff and interrupted device replay."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


@unittest.skipUnless(shutil.which("c++") and shutil.which("node") and os.name == "posix", "native runner")
class VariationalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.helper = str(Path(tmp.name) / "worker")
        subprocess.run(["c++", "-O2", "-std=c++17", "-ffp-contract=off",
                        "native/textile_gpu/solver.cpp", "-o", cls.helper], cwd=ROOT, check=True)
        cls.asset = subprocess.check_output(["node", "--input-type=module", "-e", """
          import {assemblePattern} from './web/sewn-pattern.js';
          import {RemoteTextileDriver} from './web/textile_remote_client.js';
          import {PRESETS} from './web/textile_presets.js';
          import {softContacts} from './web/textile_contact.js';
          import {constraints} from './web/textile_physics.js';
          const panel={id:'x',p:[[0,.4,0],[.02,.4,0],[0,.4,.02],[.02,.4,.02]],
                uv:[[0,0],[.02,0],[0,.02],[.02,.02]],faces:[[0,1,2],[1,3,2]],material:'cotton'};
          const m=assemblePattern({panels:[panel],seams:[]},'piece',PRESETS.cotton);
          softContacts([m],constraints,1/240,null,{},null,true);
          const driver=new RemoteTextileDriver(async q=>{
             if(q.asset)process.stdout.write(JSON.stringify(q.asset));
             return {};
          },()=>{});
          await driver.proposeBatch([m],[{shapes:[]},{shapes:[]}],[],{physicalEpoch:1},0);
        """], text=True, cwd=ROOT)
        assert json.loads(cls.asset)["meshes"][0]["sewnChart"]["rows"]

    def replay(self, mode):
        env = {k:v for k,v in os.environ.items() if not k.startswith("TEXTILE_GPU_")}
        fds = ()
        if mode != "cpu":
            if mode == "exhausted":
                env["TEXTILE_GPU_BUFFER_BYTES"]="64"
            helper = subprocess.Popen([self.helper], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
            self.addCleanup(helper.communicate, timeout=5)
            fds = (helper.stdin.fileno(), helper.stdout.fileno())
            env.update(TEXTILE_GPU_WRITE_FD=str(fds[0]), TEXTILE_GPU_READ_FD=str(fds[1]),
                       TEXTILE_GPU_DEVICE="portable", TEXTILE_GPU_PROTOCOL="variational-v2",
                       TEXTILE_GPU_POLICY="benchmark",
                       TEXTILE_GPU_ASSET="0"*64 if mode=="mismatch" else digest(self.asset))
        proc = subprocess.Popen(["node", "textile_session_worker.mjs"], env=env, cwd=ROOT,
                                pass_fds=fds, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(proc.communicate, timeout=5)
        identity = dict(epoch="9", protocol="textile-session/2", assetHash=digest(self.asset),kernel="trial")
        def send(kind, **kv):
            print(json.dumps(dict(identity,kind=kind,**kv)),file=proc.stdin,flush=True)
            row=json.loads(proc.stdout.readline())
            self.assertNotEqual(row["kind"],"error",row)
            return row
        ready=send("init",asset=self.asset,bodyFrame="0")
        history=[]
        for i in [1,3]:
            if mode=="preempt" and i==3:
                helper.terminate()
                helper.wait(timeout=5)
            inputs=json.dumps([json.dumps(dict(dt=1/240, shapes=[], bodyFrame=str(j),
                                                previousBodyFrame=str(j-1),checkpoint=True))
                               for j in [i,i+1]])
            row=send("batch",seq=i,previousHash=ready["stateHash"],inputs=inputs,inputsHash=digest(inputs))
            self.assertIsNone(row["rejected"])
            self.assertEqual(len(row["frames"]),2)
            for frame in row["frames"]:
                self.assertTrue(frame["report"]["checked"])
                self.assertEqual(frame["report"]["unresolvedJ"],0)
                history.append((frame["stateHash"], frame["sensory"], frame["report"]))
            ready=send("batchCommit",**{k:row[k] for k in
                     ("inputsHash","fromSeq","initialHash","seq","stateHash","bodyFrame")})
        proc.communicate(timeout=5)
        self.assertEqual(proc.returncode,0)
        return history,row.get("accelerator")

    def test_wrong_workload_cannot_reuse_qualification(self):
        reference,_=self.replay("cpu")
        actual,stats=self.replay("mismatch")
        self.assertEqual(actual,reference)
        self.assertEqual(stats["attempts"],0)
        self.assertEqual(stats["uploads"],0)
        self.assertIn("asset differs",stats["excluded"])

    def test_persistent_worker(self):
        reference,_=self.replay("cpu")
        for mode,count in [("normal",4),("preempt",2),("exhausted",0)]:
            with self.subTest(mode=mode):
                rows,stats=self.replay(mode)
                self.assertEqual(reference,rows)
                self.assertEqual(stats["deviceIntervals"],0)
                self.assertEqual(stats["portableIntervals"],count)
                self.assertEqual(stats["fallbacks"],4-count)
                self.assertEqual(stats["faults"],int(mode!="normal"))
                if count:self.assertEqual(stats["uploads"],1)
