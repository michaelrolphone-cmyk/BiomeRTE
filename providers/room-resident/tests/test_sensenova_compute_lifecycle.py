import json,tempfile,time,unittest,subprocess,sys
from pathlib import Path
from unittest.mock import MagicMock,patch
import remote_sensenova as remote
import vast_compute as vast
from mflux_jobs import atomic_json

class RetainedCompute(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data=Path(self.temp.name)
        self.key="a"*32
        self.path=remote.sessions(self.data)/self.key
        self.path.mkdir(parents=True)
        self.settings=vast.Settings(self.data)
        self.client=MagicMock()
        self.client.account.return_value=dict(credit=4,canPay=True,spent=0)
        self.client.request.return_value={"success":True}
        self.lease=vast.Lease(self.settings,self.path,self.client)
        self.lease.write(dict(id=42,label="exact",state="active",retainDisk=True,computeState="running",rate=.05,deadline=time.time()+3600,networkReserve=.01,diskGB=20,quotedStorageCost=.1))
        atomic_json(self.path/"session.json",dict(id=self.key,instanceId=42,status="ready",retainDiskControl=True,readiness={"event":"ready"}))
    def test_replaced_controller_enters_paused_wait_without_ssh_or_provision(self):
        with patch.object(remote,"wait_retained_compute",side_effect=vast.CloudUnavailable("fixture stop")) as wait, patch.object(remote,"supervise") as supervise:
            with self.assertRaisesRegex(vast.CloudUnavailable,"fixture stop"):
                remote.run_lifecycle(self.lease,self.settings,self.path,{},"a"*32,"/neutral",None,{},
                                     lambda:None,lambda:None,lambda **_:None,lambda *_:None,initially_paused=True)
            wait.assert_called_once()
            supervise.assert_not_called()
        self.client.request.assert_not_called();self.client.destroy.assert_not_called()
    def test_actual_vast_exited_stop_retains_disk_and_resumes_same_contract(self):
        request=remote.request_compute(self.data,self.key,"stopped")
        actual=dict(id=42,actual_status="exited",cur_state="stopped",intended_status="stopped",storage_total_cost=.003)
        self.assertTrue(vast.retained_compute_stopped(actual))
        for other in (dict(actual_status="exited"),dict(actual,cur_state="scheduling"),dict(actual,intended_status="running"),
                      dict(actual,actual_status="offline"),dict(actual,cur_state="running")):
            self.assertFalse(vast.retained_compute_stopped(other))
        # The prior stop request already succeeded; reconciliation must send
        # no stop again and later send just one start on the same exact ID.
        atomic_json(self.path/"compute-operation.json",dict(id=request["id"],instanceId=42,desired="stopped",outcome="accepted"))
        states=[]
        def save(**fields):
            states.append(fields);st=json.loads((self.path/"session.json").read_text());st.update(fields)
            atomic_json(self.path/"session.json",st)
        def wait(_):
            if states[-1].get("status")=="paused":remote.request_compute(self.data,self.key,"running")
        receipts=[actual,actual,dict(actual,intended_status="running",cur_state="scheduling"),
                  dict(id=42,actual_status="running",ssh_host="fixture",ssh_port=22)]
        with patch.object(remote,"exact_instance",side_effect=receipts):
            inst=remote.wait_retained_compute(self.lease,self.path,lambda:None,wait,save)
        self.assertEqual(inst["id"],42)
        self.assertTrue(any(s.get("status")=="paused" and s.get("providerState")=="stopped" and s.get("providerActualStatus")=="exited" for s in states))
        self.client.request.assert_called_once_with("v0/instances/42/","PUT",{"state":"running"})
        self.client.destroy.assert_not_called()
    def test_canonical_receipt_reconciliation_from_fresh_provider_stop(self):
        req=remote.request_compute(self.data,self.key,"stopped")
        remote.save_compute_state(self.lease,dict(id=42,storage_total_cost=.003),"stopped")
        atomic_json(self.path/"session.json",dict(id=self.key,instanceId=42,status="paused",providerState="exited",retainDiskControl=True,readiness={"event":"ready"}))
        with patch.object(vast,"Lease",return_value=self.lease),patch.object(remote,"exact_instance",return_value=dict(id=42,actual_status="exited",cur_state="stopped",intended_status="stopped")):
            result=remote.reconcile_stopped_receipt(self.data,self.key)
        self.assertEqual(result["providerState"],"stopped");self.assertEqual(result["providerActualStatus"],"exited")
        self.assertEqual(remote.control_request(self.path),req)
        self.client.request.assert_not_called();self.client.destroy.assert_not_called()
    def test_exited_stopped_peer_does_not_need_ssh(self):
        row=remote.save_compute_state(self.lease,dict(id=42,storage_total_cost=.003),"stopped")
        self.client.instances.return_value=[dict(id=42,actual_status="exited",cur_state="stopped",intended_status="stopped")]
        with patch.object(vast,"arm_instance_cutoff") as arm:
            deadline=time.time()+60
            vast.protect_peers(self.settings,self.client,[(self.lease.receipt,row)],deadline)
            arm.assert_not_called()
        self.assertEqual(self.lease.read()["deadline"],deadline)
    def test_explicit_stop_drains_predict_and_does_not_release(self):
        a=remote.request_compute(self.data,self.key,"stopped")
        self.assertEqual(a,remote.request_compute(self.data,self.key,"stopped"))
        with patch.object(remote,"send") as sender:
            with self.assertRaises(vast.CloudUnavailable):remote.RemoteDecisionProvider(self.data,self.key).predict({})
            sender.assert_not_called()
        remote.change_compute(self.lease,self.path,a,dict(id=42,actual_status="running"),lambda:None)
        remote.change_compute(self.lease,self.path,a,dict(id=42,actual_status="running"),lambda:None)
        self.client.request.assert_called_once_with("v0/instances/42/","PUT",{"state":"stopped"})
        row=remote.save_compute_state(self.lease,dict(id=42,storage_total_cost=.003),"stopped")
        self.assertEqual(row["state"],"active")
        self.assertEqual(vast.billing_rate(row),.003)
        self.assertEqual(self.lease.read()["id"],42)
        self.client.destroy.assert_not_called()
    def test_resume_same_contract_scheduling_and_no_duplicate_after_ambiguous_ack(self):
        remote.save_compute_state(self.lease,dict(id=42,storage_total_cost=.003),"stopped")
        atomic_json(self.path/"session.json",dict(id=self.key,instanceId=42,status="paused",retainDiskControl=True,readiness={"event":"ready"}))
        req=remote.request_compute(self.data,self.key,"running")
        self.client.request.side_effect=vast.CloudUnavailable("lost acknowledgement")
        remote.change_compute(self.lease,self.path,req,dict(id=42,actual_status="stopped"),lambda:None)
        remote.change_compute(self.lease,self.path,req,dict(id=42,actual_status="stopped"),lambda:None)
        remote.change_compute(self.lease,self.path,req,dict(id=42,actual_status="stopped",intended_status="running",cur_state="scheduling"),lambda:None)
        self.client.request.assert_called_once_with("v0/instances/42/","PUT",{"state":"running"})
        self.assertEqual(vast.billing_rate(self.lease.read()),.05)
    def test_full_pause_resume_controller_poll_exact_identity(self):
        request=remote.request_compute(self.data,self.key,"stopped")
        receipts=[dict(id=42,actual_status="running"),dict(id=42,actual_status="stopped",storage_total_cost=.003),
                  dict(id=42,actual_status="stopped",storage_total_cost=.003),
                  dict(id=42,actual_status="stopped",intended_status="running",cur_state="scheduling"),dict(id=42,actual_status="running",ssh_host="fixture2",ssh_port=22)]
        states=[]
        def save(**fields):
            states.append(fields)
            st=json.loads((self.path/"session.json").read_text());st.update(fields)
            atomic_json(self.path/"session.json",st)
        def wait(_):
            if states[-1].get("status")=="paused":
                remote.request_compute(self.data,self.key,"running")
        with patch.object(remote,"exact_instance",side_effect=receipts):
            inst=remote.wait_retained_compute(self.lease,self.path,lambda:None,wait,save)
        self.assertEqual(inst["id"],42)
        self.assertEqual(inst["ssh_host"],"fixture2")
        self.assertTrue(any(s.get("status")=="paused" for s in states))
        self.assertEqual([c.args[2]["state"] for c in self.client.request.call_args_list],["stopped","running"])
        self.assertEqual(self.lease.read()["state"],"active")
        self.client.destroy.assert_not_called()
    def test_floor_blocks_resume_and_stop_all_releases_disk(self):
        remote.save_compute_state(self.lease,dict(id=42,storage_total_cost=.003),"stopped")
        self.client.account.return_value=dict(credit=1,canPay=True,spent=0)
        req=dict(id="b"*32,instanceId=42,desired="running")
        with self.assertRaises(vast.CloudUnavailable):
            remote.change_compute(self.lease,self.path,req,dict(id=42,actual_status="stopped"),lambda:None)
        self.client.request.assert_not_called()
        self.assertIsNotNone(vast.shared_stop_fact(self.settings))
        self.client.instances.return_value=[dict(id=42,label="exact")]
        self.client.destroy.return_value=True
        fact=vast.stop_all_rentals(self.settings,self.client,"floor",balance=1)
        self.assertEqual(fact["releaseStatus"],"released")
        self.client.destroy.assert_called_once_with(42)
    def test_missing_storage_rate_is_not_free(self):
        row=remote.save_compute_state(self.lease,dict(id=42),"stopped")
        self.assertIsNone(row["storageHourly"])
        self.assertAlmostEqual(row["storageEstimate"],.1*20/720)
        self.assertEqual(vast.billing_rate(row),.05)
    def test_remote_archive_is_idempotent_preserves_assets(self):
        d=self.path/"remote";d.mkdir()
        for n in ("ready.json","bootstrap.pid","bootstrap.log","done","repairable.json"):
            (d/n).write_text("old-"+n)
        (d/"bootstrap-started").mkdir()
        (d/"weights").mkdir();(d/"weights/model").write_bytes(b"expensive")
        (d/"stages").mkdir();(d/"stages/native.ok.json").write_bytes(b"receipt")
        # macOS has no flock; emulate only the command transport, retaining exact
        # script behavior and all artifact moves without invoking real GPU.
        bindir=d/"bin";bindir.mkdir();fixture=bindir/"flock";fixture.write_text("#!/bin/sh\nexit 0\n");fixture.chmod(0o755)
        import os
        env=dict(os.environ,PATH=str(bindir)+":"+os.environ["PATH"])
        cmd=remote.restart_marker_command(str(d),"c"*32)
        for _ in range(2):self.assertEqual(subprocess.check_output(["bash","-c",cmd],env=env),b"resumed")
        self.assertFalse((d/"ready.json").exists())
        self.assertEqual((d/"resume-archives"/("c"*32)/"ready.json").read_text(),"old-ready.json")
        self.assertEqual((d/"weights/model").read_bytes(),b"expensive")
        self.assertEqual((d/"stages/native.ok.json").read_bytes(),b"receipt")
    def test_stopped_peer_can_coexist_without_ssh(self):
        row=remote.save_compute_state(self.lease,dict(id=42,storage_total_cost=.003),"stopped")
        self.client.instances.return_value=[dict(id=42,actual_status="stopped")]
        with patch.object(vast,"arm_instance_cutoff") as arm:
            deadline=time.time()+60
            vast.protect_peers(self.settings,self.client,[(self.lease.receipt,row)],deadline)
            arm.assert_not_called()
        self.assertEqual(self.lease.read()["deadline"],deadline)
        other=dict(label="other",state="active",rate=.2,deadline=time.time()+3600,networkReserve=.01)
        self.assertAlmostEqual(vast.combined_budget(self.settings,other,{})["rate"],.203)

class GuardianProof(unittest.TestCase):
    def test_guardian_writes_fresh_exact_proof_then_floor_releases_stopped_disk(self):
        import datetime,os
        from test_vast_compute import FakeClient
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);settings=vast.Settings(data);path=remote.sessions(data)/("f"*32);path.mkdir(parents=True)
            lease=vast.Lease(settings,path)
            lease.write(dict(label="guard",id=42,state="active",retainDisk=True,controllerPid=os.getpid(),monthlyStart=0,spendStart=0,
                             deadline=time.time()+999,rate=.05,creditStart=5,month=datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m"),
                             computeState="stopped",storageHourly=.003))
            fake=FakeClient();fake.rows=[dict(id=42,label="guard",actual_status="stopped")]
            calls=[]
            def balance():
                calls.append(True)
                if len(calls)==1:return dict(credit=4,spent=1,canPay=True)
                h=json.loads((path/"guardian-ready.json").read_text())
                self.assertEqual((h["guardianPid"],h["controllerPid"],h["instanceId"],h["label"],h["credit"]),(os.getpid(),os.getpid(),42,"guard",4))
                self.assertEqual(h["deadline"],lease.read()["deadline"])
                return dict(credit=1,spent=4,canPay=True)
            with patch("vast_compute.Client",return_value=fake),patch.object(fake,"account",side_effect=balance),patch("vast_compute.time.sleep",return_value=None):
                vast.guardian(data,path,"guard")
            self.assertEqual(fake.releases,[42]);self.assertEqual(vast.shared_stop_fact(settings)["balance"],1)

class LegacyAdoption(unittest.TestCase):
    def setUp(self):
        import os
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.data=Path(self.temp.name);self.key="d"*32;self.path=remote.sessions(self.data)/self.key;self.path.mkdir(parents=True)
        self.settings=vast.Settings(self.data);self.lease=vast.Lease(self.settings,self.path,MagicMock())
        self.state=dict(id=self.key,instanceId=42,status="ready",profile={"diskGB":20})
        # Real neutral local child processes only. Their exact argv roles and
        # real SIGSTOP/SIGCONT/SIGKILL exercise the custody boundary.
        self.children=[]
        for args in (["remote_sensenova.py",str(self.data),"--cheapest"],["vast_compute.py","guardian",str(self.data),str(self.path),"legacy"]):
            q=subprocess.Popen([sys.executable,"-c","import time; time.sleep(300)",*args])
            self.children.append(q)
        self.addCleanup(self.clean)
        self.lease.write(dict(id=42,label="legacy",state="active",controllerPid=self.children[0].pid,deadline=time.time()+1000,rate=.05))
    def clean(self):
        for q in self.children:
            if q.poll() is None:q.kill()
            q.wait()
    def fake_guard(self,*,fail=False):
        import os
        self.assertIsNone(self.children[0].poll());self.assertIn("T",remote.process_record(self.children[0].pid)["status"])
        self.assertIsNone(self.children[1].poll());self.assertNotIn("T",remote.process_record(self.children[1].pid)["status"])
        self.assertEqual(self.lease.read()["controllerPid"],os.getpid())
        self.lease.guardian=MagicMock(pid=76543)
        self.lease.guardian.poll.return_value=1 if fail else None
        if not fail:atomic_json(self.path/"guardian-ready.json",dict(guardianPid=76543,controllerPid=os.getpid(),instanceId=42,label="legacy",credit=4,
                                                              deadline=self.lease.read()["deadline"],verifiedAt=time.time()))
    def test_replace_stopped_controller_preserves_contract_watchdog_and_guard(self):
        self.state.update(retainDiskControl=True,status="pausing")
        row=self.lease.read();row.update(retainDisk=True,computeState="running",watchdogVersion=2,watchdogDeadline=12345,diskGB=20)
        self.lease.write(row)
        inst=dict(id=42,actual_status="exited",cur_state="stopped",intended_status="stopped",storage_total_cost=.003)
        previous={"status":"committed","newController":self.children[0].pid,"instanceId":42}
        atomic_json(self.path/"adoption.json",previous)
        with patch.object(self.lease,"start_guard",side_effect=lambda **_:self.fake_guard()):
            result=remote.takeover_legacy(self.lease,self.path,self.state,self.children[0].pid,self.children[1].pid,lambda:None,retained_instance=inst)
        self.assertEqual(result["status"],"committed")
        self.assertEqual([json.loads(f.read_text()) for f in (self.path/"adoptions").glob("*.json")],[previous])
        remote.save_compute_state(self.lease,inst,"stopped")
        self.assertEqual(self.lease.read()["watchdogDeadline"],12345)
        self.assertEqual(self.lease.read()["computeState"],"stopped")
        for q in self.children:self.assertEqual(q.wait(timeout=2),-9)
        self.lease.client.request.assert_not_called();self.lease.client.destroy.assert_not_called()
    def test_real_local_handover_retains_exact_contract_and_proves_new_guard_first(self):
        with patch.object(self.lease,"start_guard",side_effect=lambda **_:self.fake_guard()):
            row=remote.takeover_legacy(self.lease,self.path,self.state,self.children[0].pid,self.children[1].pid,lambda:None)
        self.assertEqual(row["status"],"committed");self.assertEqual(row["instanceId"],42)
        for q in self.children:self.assertEqual(q.wait(timeout=2),-9)
        self.assertEqual(self.lease.read()["state"],"active");self.assertEqual(self.lease.read()["id"],42)
        self.lease.client.request.assert_not_called();self.lease.client.destroy.assert_not_called()
    def test_failed_replacement_rolls_back_real_legacy_process_and_receipt(self):
        with patch.object(self.lease,"start_guard",side_effect=lambda **_:self.fake_guard(fail=True)):
            with self.assertRaisesRegex(RuntimeError,"Replacement guardian exited"):
                remote.takeover_legacy(self.lease,self.path,self.state,self.children[0].pid,self.children[1].pid,lambda:None)
        for q in self.children:
            self.assertIsNone(q.poll())
            self.assertNotIn("T",remote.process_record(q.pid)["status"])
        self.assertEqual(self.lease.read()["controllerPid"],self.children[0].pid)
        self.assertEqual(json.loads((self.path/"adoption.json").read_text())["status"],"rolled-back")
        self.lease.client.request.assert_not_called();self.lease.client.destroy.assert_not_called()
    def test_legacy_source_attestation_uses_exact_pushed_git_bytes(self):
        import subprocess
        import sensenova_repair as repair
        root=self.data/"repo";origin=self.data/"origin.git"
        subprocess.run(["git","init","--bare",str(origin)],check=True,capture_output=True)
        subprocess.run(["git","init",str(root)],check=True,capture_output=True)
        def git(*args):return subprocess.check_output(["git","-C",str(root),*args],stderr=subprocess.STDOUT).decode().strip()
        git("config","user.email","fixture@example.invalid");git("config","user.name","Fixture")
        git("remote","add","origin",str(origin))
        d=root/"providers/room-resident";d.mkdir(parents=True)
        for n in ("remote_sensenova.py","vast_compute.py"):(d/n).write_text("# committed neutral "+n)
        git("add",".");git("commit","-m","fixture");git("push","origin","HEAD:refs/heads/feature/room-resident-v2")
        commit=git("rev-parse","HEAD")
        source,_=repair.verified_source(root,commit,("remote_sensenova.py","vast_compute.py"))
        c={"command":"python3 -B remote_sensenova.py DATA --cheapest","cwd":str(d)}
        g={"command":"python3 -B "+str(d/"vast_compute.py")+" guardian DATA PATH LABEL","cwd":str(d)}
        verified=remote.verified_legacy_scripts(c,g,source)
        self.assertEqual(verified["commit"],commit)
        (d/"vast_compute.py").write_text("# drift")
        with self.assertRaisesRegex(ValueError,"exact pushed source"):remote.verified_legacy_scripts(c,g,source)

    def test_wrong_guardian_rejected_before_signal(self):
        with patch.object(self.lease,"start_guard") as launch:
            with self.assertRaises(ValueError):remote.takeover_legacy(self.lease,self.path,self.state,self.children[0].pid,self.children[0].pid,lambda:None)
            launch.assert_not_called()
        self.assertNotIn("T",remote.process_record(self.children[0].pid)["status"])


class ExportedControllerProof(unittest.TestCase):
    def test_explicit_reachable_old_commit_matches_exported_script_bytes(self):
        with tempfile.TemporaryDirectory() as name:
            d=Path(name);c=d/"remote_sensenova.py";g=d/"vast_compute.py"
            c.write_bytes(b"old controller");g.write_bytes(b"old guardian")
            records=[{"command":"python3 -B "+str(c)+" DATA --cheapest","cwd":name},
                     {"command":"python3 -B "+str(g)+" guardian DATA PATH LABEL","cwd":name}]
            manifest={"commit":"a"*40,"originSha256":"repo"}
            contents={c.name:c.read_bytes(),g.name:g.read_bytes()}
            with patch.object(remote.repair,"verified_source",return_value=(manifest,contents)) as verify:
                self.assertEqual(remote.verified_legacy_scripts(*records,manifest,previous_commit="a"*40),manifest)
                self.assertEqual(verify.call_args.args[1],"a"*40)
                g.write_bytes(b"unexpected")
                with self.assertRaisesRegex(ValueError,"exact pushed source"):
                    remote.verified_legacy_scripts(*records,manifest,previous_commit="a"*40)

if __name__=="__main__":unittest.main()
