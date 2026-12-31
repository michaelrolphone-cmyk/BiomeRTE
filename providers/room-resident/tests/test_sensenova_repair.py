import io,json,os,subprocess,tempfile,threading,time,unittest,tarfile
from pathlib import Path
from unittest.mock import patch
import remote_sensenova as remote
import sensenova_repair as repair
import vast_compute as vast
from mflux_jobs import atomic_json

FILES=("owned.py","helper.sh")
OLD="a"*32
SESSION="b"*32
NEW="c"*32
INSTANCE=42

def failure(stage="native-verifier-build",kind=None,attempt=OLD):
    value=dict(schema=1,attempt=attempt,stage=stage,exitCode=2,failedAt=time.time())
    if kind:value["kind"]=kind
    return value

class RepairFixture(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        self.repo=self.root/"repository";self.repo.mkdir();self.bare=self.root/"remote.git"
        self.git("init","-q");self.git("config","user.email","fixture@example.invalid");self.git("config","user.name","Fixture")
        subprocess.run(["git","init","--bare","-q",str(self.bare)],check=True)
        self.git("remote","add","origin",str(self.bare))
        self.src=self.repo/"providers/room-resident";self.src.mkdir(parents=True)
        (self.src/"owned.py").write_text("old source")
        (self.src/"helper.sh").write_text("unchanged helper")
        self.git("add",".");self.git("commit","-qm","initial");self.old_commit=self.git("rev-parse","HEAD")
        self.git("push","-q","origin","HEAD:"+repair.GOLD_REF)
        self.old_source,self.old_contents=repair.verified_source(self.repo,self.old_commit,FILES)
        self.data=self.root/"data";self.session=remote.sessions(self.data)/SESSION;self.session.mkdir(parents=True)
        self.state=dict(id=SESSION,status="repair-needed",instanceId=INSTANCE,currentAttempt=OLD,
             repairableFailure=failure(),sourceManifest=self.old_source)
        atomic_json(self.session/"session.json",self.state)
        atomic_json(self.session/"vast-lease.json",dict(id=INSTANCE,state="active",deadline=time.time()+1000,label="fixture"))
    def git(self,*args):
        return subprocess.check_output(["git","-C",str(self.repo),*args],text=True).strip()
    def new_commit(self,*,push=True):
        (self.src/"owned.py").write_text("fixed committed source")
        self.git("add",".");self.git("commit","-qm","fix")
        commit=self.git("rev-parse","HEAD")
        if push:self.git("push","-q","origin","HEAD:"+repair.GOLD_REF)
        return commit
    def request(self):
        commit=self.new_commit();return repair.request_repair(self.data,SESSION,self.repo,commit,FILES)
    def directory(self,request):return self.session/"repair-requests"/request["requestId"]

    def test_request_transfers_only_exact_pushed_changed_bytes_and_not_worktree(self):
        commit=self.new_commit();(self.src/"owned.py").write_text("UNCOMMITTED unrelated bytes")
        request=repair.request_repair(self.data,SESSION,self.repo,commit,FILES)
        self.assertEqual(set(request["changedFiles"]),{"owned.py"})
        row,bundle=repair.verify_request(self.directory(request),self.state,FILES)
        self.assertEqual(row["source"]["commit"],commit)
        with tarfile.open(fileobj=io.BytesIO(bundle)) as tar:
            self.assertEqual(tar.getnames(),["owned.py"]);self.assertEqual(tar.extractfile("owned.py").read(),b"fixed committed source")
        self.assertNotIn(b"UNCOMMITTED",bundle)
        with self.assertRaisesRegex(repair.RepairRejected,"already pending"):
            repair.request_repair(self.data,SESSION,self.repo,commit,FILES)
    def test_unpushed_source_and_changed_archive_are_rejected(self):
        commit=self.new_commit(push=False)
        with self.assertRaises(repair.RepairRejected):repair.request_repair(self.data,SESSION,self.repo,commit,FILES)
        self.git("push","-q","origin","HEAD:"+repair.GOLD_REF);request=repair.request_repair(self.data,SESSION,self.repo,commit,FILES)
        directory=self.directory(request)
        (directory/"owned-repair.tar").write_bytes(b"tampered")
        with self.assertRaisesRegex(repair.RepairRejected,"archive hash"):
            repair.verify_request(directory,self.state,FILES)
    def test_stage_and_instance_binding_and_stop(self):
        request=self.request();directory=self.directory(request)
        for change in ({"instanceId":99},{"stage":"persistent-worker-load"},{"failedAttempt":"d"*32}):
            atomic_json(directory/"request.json",dict(request,**change))
            with self.assertRaisesRegex(repair.RepairRejected,"does not match"):
                repair.verify_request(directory,self.state,FILES)
        (self.session/"stop").touch()
        with self.assertRaisesRegex(repair.RepairRejected,"recorded stop"):
            repair.request_repair(self.data,SESSION,self.repo,request["source"]["commit"],FILES)
    def test_actual_remote_transaction_keeps_artifacts_and_is_idempotent(self):
        request=self.request();_,payload=repair.verify_request(self.directory(request),self.state,FILES)
        root=self.root/"rented-fixture";root.mkdir()
        for name,content in self.old_contents.items():(root/name).write_bytes(content)
        for folder in ("weights","upstream","stages","bootstrap-started"):(root/folder).mkdir()
        (root/"weights"/"packed.gguf").write_bytes(b"expensive fixture")
        (root/"upstream"/"compiled").write_bytes(b"compiled")
        (root/"stages"/"native-cuda-build.ok.json").write_text("verified-stage")
        (root/"done").write_text("2");atomic_json(root/"repairable.json",self.state["repairableFailure"])
        (root/"bootstrap.log").write_text("native verifier failed")
        (root/"ready.json").write_text("old readiness")
        (root/"bootstrap.pid").write_text("1")
        d=root/"repairs"/request["requestId"];d.mkdir(parents=True)
        manifest=repair.canon(repair.remote_manifest(request))
        (d/"manifest.json").write_bytes(manifest);(d/"owned-repair.tar").write_bytes(payload)
        args=["python3","-c",repair.REMOTE_APPLY,request["requestId"],repair.sha(manifest)]
        def apply():return json.loads(subprocess.check_output(args,cwd=root,text=True))
        # Two SSH acknowledgements may be lost concurrently: the remote
        # transaction lock must make duplicate delivery converge on one receipt.
        a=subprocess.Popen(args,cwd=root,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        b=subprocess.Popen(args,cwd=root,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        ao,ae=a.communicate(timeout=10);bo,be=b.communicate(timeout=10)
        self.assertEqual(a.returncode,0,ae);self.assertEqual(b.returncode,0,be)
        first=json.loads(ao);second=json.loads(bo);self.assertEqual(first,second);self.assertEqual(first,apply());self.assertTrue(first["sourceVerified"])
        self.assertEqual((root/"owned.py").read_text(),"fixed committed source")
        self.assertEqual((root/"helper.sh").read_text(),"unchanged helper")
        self.assertEqual((root/"weights"/"packed.gguf").read_bytes(),b"expensive fixture")
        self.assertEqual((root/"upstream"/"compiled").read_bytes(),b"compiled")
        self.assertEqual((root/"stages"/"native-cuda-build.ok.json").read_text(),"verified-stage")
        archived=root/"attempts"/OLD
        for name in ("repairable.json","done","ready.json","bootstrap.log","bootstrap.pid","bootstrap-started"):
            self.assertTrue((archived/name).exists());self.assertFalse((root/name).exists())
        self.assertEqual(first["newAttempt"],request["newAttempt"])
    def test_deployed_overlay_receipt_attests_running_bytes_not_old_git_head(self):
        # Both controller modules and public bundle are real pushed Git blobs.
        for name in repair.CONTROLLER_FILES:(self.src/name).write_text("controller fixture "+name)
        self.git("add",".");self.git("commit","-qm","controller modules")
        deployed_commit=self.git("rev-parse","HEAD")
        self.git("push","-q","origin","HEAD:"+repair.GOLD_REF)
        deployed=self.root/"deployed-overlay";deployed.mkdir()
        expected=(*FILES,*repair.CONTROLLER_FILES)
        for name in expected:(deployed/name).write_bytes((self.src/name).read_bytes())
        atomic_json(deployed/repair.RELEASE_RECEIPT,dict(schema=1,repo=str(self.repo.resolve()),commit=deployed_commit))
        # Simulate existing deployment overlay without resetting/updating it.
        self.git("checkout","--detach",self.old_commit)
        manifest,bundle=repair.source_bundle(deployed/"remote_sensenova.py",FILES)
        self.assertEqual(manifest["commit"],deployed_commit)
        self.assertEqual(set(manifest["controllerFiles"]),set(repair.CONTROLLER_FILES))
        with tarfile.open(fileobj=io.BytesIO(bundle)) as tar:self.assertEqual(set(tar.getnames()),set(FILES))
        (deployed/"owned.py").write_text("drift")
        with self.assertRaisesRegex(repair.RepairRejected,"differs from verified pushed release"):
            repair.source_bundle(deployed/"remote_sensenova.py",FILES)
        (deployed/"owned.py").write_bytes(repair.git(self.repo,"show",deployed_commit+":"+repair.PREFIX+"owned.py",binary=True))
        (deployed/"remote_sensenova.py").write_text("controller drift")
        with self.assertRaisesRegex(repair.RepairRejected,"remote_sensenova.py"):
            repair.source_bundle(deployed/"remote_sensenova.py",FILES)
    def test_clean_immutable_cli_still_attests_exact_source(self):
        for name in repair.CONTROLLER_FILES:(self.src/name).write_text("controller fixture "+name)
        self.git("add",".");self.git("commit","-qm","controller modules")
        commit=self.git("rev-parse","HEAD");self.git("push","-q","origin","HEAD:"+repair.GOLD_REF)
        manifest,_=repair.source_bundle(self.src/"remote_sensenova.py",FILES)
        self.assertEqual(manifest["commit"],commit)
        atomic_json(self.src/repair.RELEASE_RECEIPT,dict(schema=1,repo="relative",commit=commit))
        with self.assertRaisesRegex(repair.RepairRejected,"Invalid SenseNova source deployment receipt"):
            repair.source_bundle(self.src/"remote_sensenova.py",FILES)
    def test_empty_repair_is_explicit_same_source_resume(self):
        self.state["repairableFailure"]=failure("pinned-model-fetch","transfer-interruption");atomic_json(self.session/"session.json",self.state)
        request=repair.request_repair(self.data,SESSION,self.repo,self.old_commit,FILES)
        self.assertEqual(request["changedFiles"],{});self.assertEqual(request["kind"],"transfer-interruption")
        repair.verify_request(self.directory(request),self.state,FILES)

    def test_hold_processes_one_verified_request_on_existing_lease(self):
        request=self.request();events=[]
        def save(**fields):
            self.state.update(fields);atomic_json(self.session/"session.json",self.state);events.append(fields)
        receipt=dict(requestId=request["requestId"],newAttempt=request["newAttempt"],sourceCommit=request["source"]["commit"],sourceVerified=True)
        with patch.object(remote,"PUBLIC_BUNDLE",FILES),patch.object(remote,"apply_explicit_repair",return_value=receipt) as apply:
            attempt=remote.await_explicit_repair(["ssh"],"/workspace/fixture",self.session,lambda:None,lambda _:None,save,lambda *args:None)
        self.assertEqual(attempt,request["newAttempt"]);apply.assert_called_once()
        self.assertEqual(self.state["instanceId"],INSTANCE);self.assertEqual(self.state["sourceManifest"]["commit"],request["source"]["commit"])
        self.assertEqual(json.loads((self.directory(request)/"result.json").read_text())["status"],"applied")
        self.assertEqual([r["status"] for r in events],["repairing","installing"])

class Supervisor(unittest.TestCase):
    def test_attested_failure_validates_exact_stage_attempt_and_transfer_kind(self):
        self.assertEqual(repair.inspect_failure(failure(),OLD,remote.REPAIRABLE_STAGES,remote.TRANSFER_STAGES)["stage"],"native-verifier-build")
        self.assertEqual(repair.inspect_failure(failure("pinned-model-fetch","transfer-interruption"),OLD,remote.REPAIRABLE_STAGES,remote.TRANSFER_STAGES)["kind"],"transfer-interruption")
        for value in (failure("pinned-model-fetch"),failure("native-verifier-build","transfer-interruption"),failure(attempt=NEW),failure("unknown")):
            with self.assertRaises(repair.RepairRejected):repair.inspect_failure(value,OLD,remote.REPAIRABLE_STAGES,remote.TRANSFER_STAGES)
    def test_owned_bootstrap_and_ready_worker_failure_hold_only_attested(self):
        payload=json.dumps(failure()).encode();events=[]
        with patch.object(remote,"send",side_effect=[b"",payload,b"public native failure"]):
            with self.assertRaises(remote.RepairableStageFailure):remote.await_bootstrap([], "/workspace/fixture",lambda:None,lambda _:None,events.append,attempt=OLD)
        self.assertIn("repairable",events[-1])
        with patch.object(remote,"send",return_value=payload):
            with self.assertRaises(remote.RepairableStageFailure):remote.monitor_serving([], "/workspace/fixture",lambda:None,lambda _:None,lambda *args:None,attempt=OLD)
        with patch.object(remote,"send",return_value=payload):
            with self.assertRaises(vast.CloudUnavailable) as error:remote.monitor_serving([], "/workspace/fixture",lambda:None,lambda _:None,lambda *args:None,attempt=NEW)
            self.assertNotIsInstance(error.exception,remote.RepairableStageFailure)
    def test_single_supervisor_retains_failure_then_same_lease_repair_and_serving(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td);state={"id":SESSION,"instanceId":INSTANCE};atomic_json(path/"session.json",state)
            events=[]
            def save(**fields):state.update(fields);atomic_json(path/"session.json",state);events.append(fields)
            def hold(ssh,remote_path,path_arg,*args):
                self.assertEqual(state["status"],"repair-needed");self.assertEqual(state["instanceId"],INSTANCE)
                self.assertEqual(state["repairableFailure"]["attempt"],OLD)
                return NEW
            with patch.object(remote,"await_bootstrap",side_effect=[remote.RepairableStageFailure(failure()),{"event":"ready","mode":remote.PACKED_MODE}]) as boot,patch.object(remote,"await_explicit_repair",side_effect=hold) as waiting,patch.object(remote,"monitor_serving",side_effect=vast.CloudUnavailable("explicit stop")):
                with self.assertRaisesRegex(vast.CloudUnavailable,"explicit stop"):
                    remote.supervise(["ssh"],"/workspace/fixture",path,OLD,lambda:None,lambda _:None,save,lambda _:None,lambda *args:None)
            waiting.assert_called_once();self.assertEqual([c.kwargs["attempt"] for c in boot.call_args_list],[OLD,NEW])
            self.assertEqual(state["instanceId"],INSTANCE)
    def test_hold_obeys_shared_floor_stop_and_never_auto_retries(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td);path.mkdir(exist_ok=True);calls=[]
            def check():
                calls.append(1)
                if len(calls)>1:raise vast.CloudUnavailable("balance floor")
            with patch.object(remote,"apply_explicit_repair") as apply:
                with self.assertRaisesRegex(vast.CloudUnavailable,"balance floor"):
                    remote.await_explicit_repair([], "/fixture",path,check,lambda _:None,lambda **kwargs:None,lambda *args:None)
                apply.assert_not_called()
    def test_partial_upload_never_promotes_corrupt_repair_archive(self):
        import shutil
        if not shutil.which("sha256sum"):self.skipTest("sha256sum not available in fixture environment")
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);content=b"complete owned public repair"
            command=remote.repair_upload_command(str(p),"owned-repair.tar",repair.sha(content))
            bad=subprocess.run(["bash","-c",command],input=b"truncated",capture_output=True)
            self.assertNotEqual(bad.returncode,0);self.assertFalse((p/"owned-repair.tar").exists())
            subprocess.run(["bash","-c",command],input=content,capture_output=True,check=True)
            self.assertEqual((p/"owned-repair.tar").read_bytes(),content)
    def test_independent_production_and_explicit_duration_receipts(self):
        from test_vast_compute import FakeClient
        for seconds in (None,300):
            with self.subTest(seconds=seconds),tempfile.TemporaryDirectory() as td:
                data=Path(td);settings=vast.Settings(data);fake=FakeClient()
                # An independently admitted SenseNova worker may coexist with
                # an actual training lease without changing its target.
                peer=data/"mflux-jobs/jobs"/("d"*32);peer.mkdir(parents=True)
                original=dict(id=77,state="active",label="training",rate=.47,deadline=time.time()+1000)
                atomic_json(peer/"vast-lease.json",original);fake.rows=[dict(id=77,label="training")]
                path=data/"sensenova-decision/runs"/("e"*32);path.mkdir(parents=True)
                lease=vast.Lease(settings,path,fake)
                quote=dict(id=4,gpu_name="GTX 1080",gpu_ram=8192,compute_cap=610,cuda_max_good=13,cpu_ram=8000,
                    disk_space=30,num_gpus=1,direct_port_count=1,rentable=True,rented=False,dph_total=.045,
                    inet_up_cost=.004,inet_down_cost=.004,duration=999999)
                profile=remote.session_profile(None,None,seconds)
                with patch.object(fake,"profile_quotes",return_value=[quote],create=True),patch.object(lease,"start_guard"):
                    row=lease.create(dict(id="e"*32),profile)
                self.assertTrue(row["independentTarget"])
                if seconds is None:
                    self.assertNotIn("sessionSeconds",profile);self.assertNotIn("sessionDeadline",row)
                    self.assertGreater(row["deadline"]-row["created"],300)
                else:
                    self.assertEqual(profile["sessionSeconds"],seconds);self.assertEqual(row["sessionDeadline"]-row["created"],seconds)
                    self.assertLessEqual(row["deadline"]-row["created"],seconds)
                self.assertEqual(json.loads((peer/"vast-lease.json").read_text()),original)
                self.assertEqual(settings.read()["target"],"local")
    def test_unverified_source_prevents_rental_admission(self):
        with tempfile.TemporaryDirectory() as td,patch.object(remote.repair,"source_bundle",side_effect=repair.RepairRejected("unpushed")),patch.object(remote.vast,"Lease") as lease:
            with self.assertRaisesRegex(repair.RepairRejected,"unpushed"):remote.start(Path(td),None,None,60)
            lease.assert_not_called()

if __name__=="__main__":unittest.main()
