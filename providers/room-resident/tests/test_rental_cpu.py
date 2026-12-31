import hashlib,json,os,pathlib,tempfile,time,unittest
from unittest.mock import patch
import sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import rental_cpu as cpu
import rental_cpu_sandbox as sandbox
import vast_compute as vast

class RentalCPU(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.data=pathlib.Path(self.tmp.name);self.settings=vast.Settings(self.data)
        self.settings.update(credit=20)
    def host(self,name,purpose):
        path=self.data/"future-rental-purpose"/name;path.mkdir(parents=True)
        lease=vast.Lease(self.settings,path)
        row={"id":name,"label":"room-"+name,"state":"active","purpose":purpose,"deadline":time.time()+300,"controllerPid":os.getpid()}
        lease.write(row)
        inst={"id":name,"label":row["label"],"actual_status":"running","ssh_host":"neutral.invalid","ssh_port":22}
        return cpu.Host(lease.receipt,row,inst)
    def inputs(self):
        program="import json;print(json.dumps({'answer':42}))"
        return dict(program=program,program_sha256=hashlib.sha256(program.encode()).hexdigest(),input={},memory_bytes=1024,pids=2,output_bytes=1024)
    def test_measured_budget(self):
        before=sandbox.Sample(10,2,1,500,100,1000)
        after=sandbox.Sample(14,3,2,550,100,1000)
        limits=sandbox.budget(before,after,8)
        self.assertAlmostEqual(limits["cpu"],4)
        self.assertEqual(limits["memory"],500)
        self.assertEqual(sandbox.budget(before,after,8,reserve=900)["memory"],50)
    def test_shared_index_and_no_rental(self):
        hosts=[self.host("1","training"),self.host("2","video"),self.host("3","sensenova")]
        class Client:
            def instances(self,*,fresh):assert not fresh;return [h.instance for h in hosts]
        self.assertEqual({h.key for h in cpu.inventory(self.settings,Client())},{h.key for h in hosts})
        self.assertEqual(len(list(vast.lease_paths(self.data))),3)
        self.settings.update(credit=1)
        self.assertEqual(cpu.inventory(self.settings,Client()),[])
    def test_preemption_restart_and_exact_result(self):
        a,b=self.host("1","training"),self.host("2","video")
        calls=[];reconciled=[]
        measurements={a.key:{"cpu":5,"memory":100000},b.key:{"cpu":3,"memory":100000}}
        def attempt(settings,host,operation,inputs,progress):
            calls.append(host.key)
            if len(calls)==1:return {"outcome":"uncertain","reason":"lost ssh"}
            if len(calls)==2:return {"outcome":"preempted","quiescent":True}
            return {"outcome":"succeeded","quiescent":True,"result":{"answer":42}}
        def reconcile(settings,host,op):reconciled.append(host.key);return True
        result=cpu.execute(self.settings,{"operation":"same-native-operation","inputs":self.inputs()},
            inventory_fn=lambda s:[a,b],probe_fn=lambda s,h:measurements[h.key],attempt_fn=attempt,
            reconcile_fn=reconcile,commit_fn=lambda *a:True,sleep=lambda n:None)
        self.assertEqual(result["outcome"],"succeeded")
        self.assertEqual(result["result"],{"value":{"answer":42}})
        self.assertEqual(reconciled,[a.key])
        self.assertEqual(len(calls),3)
    def test_offer_tracks_exact_host_membership_and_no_credit(self):
        a,b=self.host("1","training"),self.host("2","video")
        limits={a.key:{"cpu":2.1,"memory":1000},b.key:{"cpu":3.3,"memory":2000}}
        o=cpu.offer("a"*64,pathlib.Path(cpu.__file__),self.data,[a,b],limits)
        self.assertEqual(o["state"],"ready");self.assertEqual(o["capacity"],5)
        self.assertEqual({h["lease"] for h in o["configuration"]["hosts"]},{a.key,b.key})
        offline=cpu.offer("a"*64,pathlib.Path(cpu.__file__),self.data,[],{})
        self.assertEqual(offline["state"],"offline");self.assertEqual(offline["resource"],o["resource"])
    def test_program_digest_and_resource_declarations(self):
        bad=self.inputs();bad["program"]+="\n"
        with self.assertRaises(ValueError):cpu.validate_inputs(bad)
        bad=self.inputs();bad["memory_bytes"]=0
        with self.assertRaises(ValueError):cpu.validate_inputs(bad)
    def test_late_attempt_cannot_commit_after_primary_preemption(self):
        marker=self.data/"epoch";marker.mkdir()
        old=sandbox.local_result(marker,"old",0,{"value":1})
        self.assertEqual(old["outcome"],"succeeded")
        with sandbox.lock(marker/"admission.lock"):sandbox.advance_epoch(marker)
        stale={"operation":"old","epoch":0,"result_digest":cpu.identity(old["result"])}
        self.assertEqual(sandbox.commit_result(marker,stale)["outcome"],"preempted")
        (marker/"preempt").unlink()
        new=sandbox.local_result(marker,"new",1,{"value":2})
        current={"operation":"new","epoch":1,"result_digest":cpu.identity(new["result"])}
        self.assertEqual(sandbox.commit_result(marker,current)["outcome"],"committed")
        self.assertEqual(sandbox.commit_result(marker,current)["outcome"],"committed")
        self.assertEqual(sandbox.commit_result(marker,stale)["outcome"],"preempted")
    def test_no_gpu_mounts(self):
        with patch.object(sandbox.shutil,"which",side_effect=lambda x:"/usr/bin/"+x):
            argv=sandbox.sandbox_argv(self.data)
        self.assertIn("--unshare-all",argv);self.assertIn("--clearenv",argv)
        self.assertNotIn("/workspace",argv);self.assertNotIn("/dev/nvidia0",argv)
        self.assertNotIn("--bind",argv)
        self.assertIn("--ro-bind",argv)

if __name__=="__main__":unittest.main()
