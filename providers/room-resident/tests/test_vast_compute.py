import json, pathlib, tempfile, unittest, zipfile, os, time
from unittest.mock import patch
from vast_compute import Settings,Client,Lease,budget_seconds,rebase_checkpoint,FLOOR,MONTHLY_BUDGET,CloudUnavailable
from mflux_jobs import Jobs,atomic_json,execute_training,checkpoints
from pathlib import Path
class ProviderErrorFidelity(unittest.TestCase):
    def test_structured_provider_reason_is_preserved_and_secrets_removed(self):
        from vast_compute import redacted_provider_error
        body=json.dumps(dict(error_code="invalid_disk",message="Requested disk exceeds host capacity",api_key="not-for-logs",request=dict(token="secret"))).encode()
        self.assertEqual(redacted_provider_error(body),"invalid_disk; Requested disk exceeds host capacity")
        body=json.dumps(dict(error=dict(code="invalid",message="Bearer aaaa api_key=private_token https://example.com/?key=secret"))).encode()
        text=redacted_provider_error(body);self.assertIn("invalid",text);self.assertNotIn("private_token",text);self.assertNotIn("aaaa",text);self.assertNotIn("example.com",text)
        self.assertEqual(redacted_provider_error(b"private token"),"")

    def test_http400_keeps_provider_reason_and_never_retries_purchase(self):
        import io,urllib.error
        from vast_compute import ProviderRejected
        with tempfile.TemporaryDirectory() as d:
            s=Settings(Path(d));(s.root/"api-key").write_text("fixture")
            body=json.dumps(dict(error_code="invalid_disk",message="Requested disk exceeds host capacity",api_key="not-for-logs")).encode()
            def reject(req,**kw):raise urllib.error.HTTPError(req.full_url,400,"bad request",{},io.BytesIO(body))
            with patch("vast_compute.urllib.request.urlopen",side_effect=reject) as rpc:
                with self.assertRaisesRegex(ProviderRejected,"invalid_disk; Requested disk exceeds host capacity") as ctx:
                    Client(s).request("v0/asks/4/","PUT",{"label":"own"})
                rpc.assert_called_once();self.assertNotIn("not-for-logs",str(ctx.exception))


class FakeClient:
    def __init__(self):self.c=10.;self.releases=[];self.rows=[];self.calls=[]
    def account(self):return dict(credit=self.c,spent=10-self.c,canPay=True)
    def month_spend(self):return 10-self.c
    def instances(self,*,fresh=True):return list(self.rows)
    def quote(self,disk):return dict(id=4,dph_total=.47,gpu_name="RTX 5090",inet_up_cost=.005,inet_down_cost=.005,duration=999999)
    def quotes(self,disk):return [self.quote(disk)]
    def request(self,path,method="GET",data=None):
        self.calls.append((path,method,data))
        if method=="PUT":self.rows=[dict(id=99,label=data["label"])];return dict(new_contract=99)
    def destroy(self,i):self.releases.append(i);self.rows=[];return True
class VastTests(unittest.TestCase):
    def test_budget_and_local_default(self):
        with tempfile.TemporaryDirectory() as d:
            s=Settings(Path(d));self.assertEqual(s.read()["target"],"local")
            f=FakeClient()
            with patch("vast_compute.Client",return_value=f):
                self.assertEqual(s.select("rented")["target"],"rented")
                f.c=1;self.assertEqual(s.select("rented")["target"],"local")
                self.assertEqual(s.read()["balanceFloor"],1)
            q=f.quote(40)
            self.assertLess(budget_seconds({"credit":1},0,q,1),0)
            self.assertEqual(budget_seconds({"credit":10},30,q,1),budget_seconds({"credit":10},0,q,1))
            self.assertEqual(budget_seconds({"credit":10},90,q,1),budget_seconds({"credit":10},0,q,1))
            self.assertLess(budget_seconds({"credit":10},0,q,8),9*3600/.47)
    def test_compute_route_owner_only(self):
        import lan
        for method in ("GET","POST"):
            self.assertEqual(lan.owner_route(method,"/api/training/compute"),"owner")
        self.assertIsNone(lan.owner_route("POST","/api/training/compute/extra"))
    def test_guard_releases_at_exact_floor(self):
        from vast_compute import guardian
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);s=Settings(data);p=data/"mflux-jobs"/"jobs"/("a"*32);p.mkdir(parents=True);l=Lease(s,p);fake=FakeClient()
            fake.c=1;fake.rows=[dict(id=99,label="exact")]
            l.write(dict(label="exact",id=99,state="active",controllerPid=os.getpid(),monthlyStart=0,spendStart=0,deadline=time.time()+99,month=__import__('datetime').datetime.now(__import__('datetime').timezone.utc).strftime("%Y-%m")))
            with patch("vast_compute.Client",return_value=fake):guardian(data,p,"exact")
            self.assertEqual(fake.releases,[99]);self.assertEqual(s.read()["target"],"local");self.assertEqual(l.read()["state"],"released")
    def test_checkpoint_rebase_preserves_native_members(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);src=p/"a.zip";dst=p/"output-cloud/checkpoints/0000002_checkpoint.zip"
            files=dict(config="c.json",optimizer="o",iterator="i",loss="l",lora_adapter="a.safetensors")
            cfg=dict(data="/remote/dataset",model_path="/remote/model",model="z-image-turbo",checkpoint=dict(output_path="/remote/output",save_frequency=2),training_loop={"num_epochs":4})
            with zipfile.ZipFile(src,"w") as z:
                z.writestr("checkpoint.json",json.dumps({"files":files}));z.writestr("run.json",json.dumps({"data_root":"/remote/dataset","data_fingerprint":{"count":2}}));z.writestr("c.json",json.dumps(cfg))
                for n in ["o","i","l","a.safetensors"]:z.writestr(n,b"exact-"+n.encode())
            rebase_checkpoint(src,dst,dataset=p/"dataset",model=p/"model",output=p/"output")
            with zipfile.ZipFile(dst) as z:
                self.assertIsNone(z.testzip());c=json.loads(z.read("c.json"));self.assertEqual(c["data"],str(p/"dataset"))
                self.assertEqual(c["training_loop"],cfg["training_loop"])
                self.assertEqual(json.loads(z.read("run.json"))["data_fingerprint"],{"count":2})
                for n in ["o","i","l","a.safetensors"]:self.assertEqual(z.read(n),b"exact-"+n.encode())
    def test_fallback_does_not_start_second_rental(self):
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);jobs=Jobs(data);p=jobs.jobs/("b"*32);p.mkdir();j=dict(id=p.name,kind="train",status="queued",settings={"rank":16},totalSteps=20,stepsCompleted=0,created=1)
            atomic_json(p/"manifest.json",j);Settings(data).update(target="rented")
            with patch("vast_compute.guarded_remote",side_effect=CloudUnavailable("budget")) as rp:
                execute_training(jobs,j)
            self.assertEqual(Settings(data).read()["target"],"rented");self.assertEqual(jobs.read(j["id"])["status"],"queued");self.assertEqual(jobs.read(j["id"])["rentedFallback"]["reason"],"budget");rp.assert_called_once()
    def test_old_local_worker_handoff_preserves_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);jobs=Jobs(data);p=jobs.jobs/("c"*32);p.mkdir();j=dict(id=p.name,kind="train",status="running",settings={"rank":16,"checkpointEvery":5},totalSteps=10,stepsCompleted=5,created=1)
            atomic_json(p/"manifest.json",j);Settings(data).update(target="rented")
            with patch("mflux_jobs.latest_checkpoint",return_value=(5,p/"saved.zip","a")),patch("mflux_jobs.resume_checkpoint_valid",return_value=True):
                jobs.coordinate_compute()
            result=jobs.read(j["id"]);self.assertTrue(result["stopRequested"]);self.assertEqual(result["computeHandoff"]["target"],5)
            jobs.change(j["id"],status="stopped")
            with patch.object(jobs,"ensure_worker"):
                jobs.coordinate_compute()
            self.assertEqual(jobs.read(j["id"])["status"],"queued");self.assertFalse(jobs.read(j["id"])["stopRequested"])

    def test_remote_checkpoint_handoff_and_final_receipt(self):
        import threading, struct, shutil
        from vast_compute import guarded_remote,Handoff,REMOTE
        from mflux_jobs import config_for
        for finished in (False,True):
            with self.subTest(finished=finished), tempfile.TemporaryDirectory() as d:
                data=Path(d);jobs=Jobs(data);key="d"*32;path=jobs.jobs/key;path.mkdir();(path/"dataset").mkdir()
                j=dict(id=key,kind="train",status="queued",settings={"rank":1,"checkpointEvery":1,"epochs":2,"resolution":768,"learningRate":.0001},totalSteps=2,stepsCompleted=0,created=1)
                atomic_json(path/"manifest.json",j)
                cfg=config_for(path/"dataset",path/"output",j["settings"],path/"model");atomic_json(path/"train.json",cfg)
                Settings(data).update(target="rented")
                source=data/"remote.zip";remote=REMOTE+"/"+key;step=2 if finished else 1
                meta={"files":{"config":"cfg","optimizer":"opt","iterator":"it","loss":"loss","lora_adapter":"adapter.safetensors"}}
                tensor={"diffusion_model.x.lora_A.weight":{"dtype":"F32","shape":[1,1],"data_offsets":[0,4]}}
                header=json.dumps(tensor).encode()
                with zipfile.ZipFile(source,"w") as z:
                    z.writestr("checkpoint.json",json.dumps(meta));z.writestr("run.json",json.dumps({"data_root":remote+"/dataset","data_fingerprint":{"images":[]}}));z.writestr("cfg",json.dumps(cfg))
                    for n in ("opt","it","loss"):z.writestr(n,b"native")
                    z.writestr("adapter.safetensors",struct.pack("<Q",len(header))+header+b"\x00"*4)
                class MockLease:
                    def __init__(self,*args):self.stop=threading.Event();self.guardian=None;self.receipt=path/"lease";self.released=False
                    def read(self):return {"label":"fixture","gpu":"RTX 5090","id":22,"state":"active"}
                    def match(self,row):return [{"id":22}]
                    def start_guard(self):self.guardian=True
                    def wait_ready(self):return {"ssh_host":"fixture","ssh_port":22}
                    def finish(self):self.stop.set();self.released=True;released.append(self.released);return True
                released=[]
                def ssh(ssh,cmd,**kwargs):
                    if "test -f" in cmd:
                        if not finished:Settings(data).update(target="local")
                        return b"yes"
                    if "runtime-policy.json" in cmd:return b"{}"
                    if "ROOM_RECEIPTS" in cmd:
                        return b"1/2 [0:02]\nROOM_RECEIPTS\n"+json.dumps({"step":step,"file":remote+"/output/checkpoints/"+f"{step:07d}_checkpoint.zip"}).encode()+b"\nROOM_EXIT\n"+(b"0" if finished else b"75")
                    return b""
                def fetch(ssh,r,dest,lease):shutil.copyfile(source,dest)
                with patch("vast_compute.Lease",MockLease),patch("vast_compute.run_ssh",side_effect=ssh),patch("vast_compute.fetch_checkpoint",side_effect=fetch),patch("vast_compute.resume_checkpoint_valid",return_value=True):
                    if finished:
                        guarded_remote(jobs,j);self.assertEqual(jobs.read(key)["status"],"complete");self.assertTrue((path/"adapter.safetensors").exists())
                    else:
                        with self.assertRaises(Handoff):guarded_remote(jobs,j)
                        self.assertEqual(checkpoints(path)[-1][0],1)
                self.assertEqual(released,[True])


    def test_runtime_policy_change_reuses_verified_checkpoint_and_lease(self):
        import threading, struct, shutil
        from vast_compute import guarded_remote,REMOTE
        from mflux_jobs import config_for
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);jobs=Jobs(data);key="e"*32;path=jobs.jobs/key;path.mkdir();(path/"dataset").mkdir()
            j=dict(id=key,kind="train",status="queued",settings={"rank":1,"checkpointEvery":1,"epochs":2,"resolution":768,"learningRate":.0001},totalSteps=2,stepsCompleted=0,created=1,cudaRuntime={"cache_limit_gb":8})
            atomic_json(path/"manifest.json",j)
            cfg=config_for(path/"dataset",path/"output",j["settings"],path/"model");atomic_json(path/"train.json",cfg)
            Settings(data).update(target="rented")
            source=data/"remote.zip";remote=REMOTE+"/"+key
            meta={"files":{"config":"cfg","optimizer":"opt","iterator":"it","loss":"loss","lora_adapter":"adapter.safetensors"}}
            tensor={"diffusion_model.x.lora_A.weight":{"dtype":"F32","shape":[1,1],"data_offsets":[0,4]}}
            header=json.dumps(tensor).encode()
            with zipfile.ZipFile(source,"w") as z:
                z.writestr("checkpoint.json",json.dumps(meta));z.writestr("run.json",json.dumps({"data_root":remote+"/dataset","data_fingerprint":{"images":[]}}));z.writestr("cfg",json.dumps(cfg))
                for n in ("opt","it","loss"):z.writestr(n,b"native")
                z.writestr("adapter.safetensors",struct.pack("<Q",len(header))+header+b"\x00"*4)
            released=[];restarts=[];calls=[]
            class MockLease:
                def __init__(self,*args):self.stop=threading.Event();self.guardian=None;self.receipt=path/"lease"
                def read(self):return {"label":"fixture","gpu":"RTX 5090","id":22,"state":"active"}
                def match(self,row):return [{"id":22}]
                def start_guard(self):self.guardian=True
                def wait_ready(self):return {"ssh_host":"fixture","ssh_port":22}
                def finish(self):self.stop.set();released.append(True);return True
            def ssh(ssh,cmd,**kwargs):
                calls.append(cmd)
                if "launch.lock" in cmd:return b"yes"
                if "runtime-policy.json" in cmd:return b"{}"
                if "ROOM_RECEIPTS" in cmd:
                    step=2 if restarts else 1
                    return b"1/2 [0:02]\nROOM_RECEIPTS\n"+json.dumps({"step":step,"file":remote+"/output/checkpoints/"+f"{step:07d}_checkpoint.zip"}).encode()+b"\nROOM_EXIT\n"+(b"0" if restarts else b"75")
                return b""
            def fetch(ssh,r,dest,lease):shutil.copyfile(source,dest)
            def restart(ssh,r,c,p):
                self.assertEqual(released,[]);self.assertEqual(checkpoints(path)[-1][0],1)
                restarts.append((r,c,p))
            with patch("vast_compute.Lease",MockLease),patch("vast_compute.run_ssh",side_effect=ssh),patch("vast_compute.fetch_checkpoint",side_effect=fetch),patch("vast_compute.resume_checkpoint_valid",return_value=True),patch("vast_compute.restart_training_runtime",side_effect=restart):
                guarded_remote(jobs,j)
            self.assertEqual(restarts,[(remote,remote+"/output/checkpoints/0000001_checkpoint.zip",{"cache_limit_gb":8})])
            self.assertEqual(jobs.read(key)["status"],"complete")
            self.assertEqual(jobs.read(key)["cudaRuntimeApplied"],{"cache_limit_gb":8})
            self.assertEqual(released,[True]);self.assertEqual(sum("touch " in c for c in calls),1)

class VastPacingTests(unittest.TestCase):
    def test_429_recovers_and_shared_status_cache_redacts_credentials(self):
        import io, urllib.error, contextlib
        with tempfile.TemporaryDirectory() as d:
            s=Settings(Path(d));(s.root/"api-key").write_text("fixture-secret")
            a,b=Client(s),Client(s);clock=[1000.];calls=[]
            def sleep(n):clock[0]+=n
            def transport(req,**kw):
                calls.append((req.method,req.full_url,clock[0]))
                if len(calls)==1:raise urllib.error.HTTPError(req.full_url,429,"rate limited",{},io.BytesIO(b"API requests too frequent: endpoint threshold=5"))
                value={"instances":[{"id":99,"label":"own","actual_status":"loading" if len(calls)==2 else "running","ssh_host":"host","ssh_port":22,"instance_api_key":"never-cache"}],"next_token":None}
                return io.BytesIO(json.dumps(value).encode())
            logs=io.StringIO()
            with patch("vast_compute.time.time",side_effect=lambda:clock[0]),patch("vast_compute.time.sleep",side_effect=sleep),patch("vast_compute.urllib.request.urlopen",side_effect=transport),contextlib.redirect_stderr(logs):
                self.assertEqual(a.instances()[0]["actual_status"],"loading")
                self.assertEqual(len(calls),2)
                self.assertGreaterEqual(calls[1][2]-calls[0][2],20)
                cached=b.instances(fresh=False)
                self.assertEqual(cached[0]["actual_status"],"loading");self.assertEqual(len(calls),2)
                self.assertNotIn("instance_api_key",cached[0])
                self.assertEqual(b.instances(fresh=True)[0]["actual_status"],"running")
                self.assertEqual(len(calls),3);self.assertGreaterEqual(calls[2][2]-calls[1][2],20)
            self.assertIn("GET v1/instances/",logs.getvalue());self.assertIn("threshold=5",logs.getvalue())
            for f in (s.root/"api-pacing").glob("*.json"):
                self.assertNotIn("fixture-secret",f.read_text());self.assertNotIn("never-cache",f.read_text())
    def test_creation_rate_limit_is_not_blindly_retried(self):
        import io,urllib.error
        with tempfile.TemporaryDirectory() as d:
            s=Settings(Path(d));(s.root/"api-key").write_text("fixture")
            def reject(req,**kw):raise urllib.error.HTTPError(req.full_url,429,"rate limited",{},io.BytesIO(b"API requests too frequent"))
            with patch("vast_compute.urllib.request.urlopen",side_effect=reject) as rpc:
                with self.assertRaisesRegex(CloudUnavailable,"HTTP 429 for PUT v0/asks/:id/"):
                    Client(s).request("v0/asks/4/","PUT",{"label":"own"})
                rpc.assert_called_once()
    def test_failed_read_does_not_reveal_query_credentials(self):
        import io,urllib.error
        with tempfile.TemporaryDirectory() as d:
            s=Settings(Path(d));(s.root/"api-key").write_text("fixture")
            def reject(req,**kw):raise urllib.error.HTTPError(req.full_url,403,"forbidden",{},io.BytesIO(b"private token"))
            with patch("vast_compute.urllib.request.urlopen",side_effect=reject):
                with self.assertRaisesRegex(CloudUnavailable,"HTTP 403 for GET v0/users/me/invoices") as ctx:
                    Client(s).request("v0/users/me/invoices?api_key=hidden")
                self.assertNotIn("hidden",str(ctx.exception));self.assertNotIn("private token",str(ctx.exception))
    def test_readiness_wait_recovers_existing_rental_from_429(self):
        import io,urllib.error
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);s=Settings(data);s.update(target="rented");(s.root/"api-key").write_text("fixture")
            p=data/"job";p.mkdir();lease=Lease(s,p);clock=[1000.];calls=[]
            lease.write(dict(label="own",id=99,state="active",deadline=2000))
            def sleep(n):clock[0]+=n
            def response(req,**kw):
                calls.append(req.method)
                if len(calls)==1:raise urllib.error.HTTPError(req.full_url,429,"limited",{},io.BytesIO(b"API requests too frequent"))
                return io.BytesIO(json.dumps({"instances":[{"id":99,"label":"own","actual_status":"loading" if len(calls)==2 else "running","ssh_host":"host","ssh_port":22}],"next_token":None}).encode())
            with patch("vast_compute.time.time",side_effect=lambda:clock[0]),patch("vast_compute.time.sleep",side_effect=sleep),patch.object(lease.stop,"wait",side_effect=lambda n:(sleep(n),False)[1]),patch("vast_compute.urllib.request.urlopen",side_effect=response):
                self.assertEqual(lease.wait_ready()["id"],99)
            self.assertEqual(calls,["GET","GET","GET"])
    def test_budget_deadline_still_releases_without_account_poll(self):
        from vast_compute import guardian
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);s=Settings(data);p=data/"job";p.mkdir();l=Lease(s,p)
            fake=FakeClient();fake.rows=[dict(id=99,label="own")]
            l.write(dict(label="own",id=99,state="active",controllerPid=os.getpid(),deadline=time.time()-1,monthlyStart=0,spendStart=0,creditStart=10,rate=.46))
            with patch("vast_compute.Client",return_value=fake),patch.object(fake,"account",side_effect=AssertionError("must not call account")):
                guardian(data,p,"own")
            self.assertEqual(fake.releases,[99]);self.assertEqual(l.read()["state"],"released")

class NativeResumeTests(unittest.TestCase):
    def test_resume_same_job_preserves_native_state_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);jobs=Jobs(data);key="e"*32;p=jobs.jobs/key;p.mkdir()
            cfg=p/"train.json";cfg.write_bytes(b"frozen-config");checkpoint=p/"saved.zip";checkpoint.write_bytes(b"native optimizer/iterator/weights");dataset=p/"dataset";dataset.mkdir();(dataset/"sample.jpg").write_bytes(b"synthetic fixture")
            j=dict(id=key,kind="train",status="stopped",dataset="f"*32,modelId="a"*32,modelName="fixture",modelVersion=2,settings={"rank":16,"epochs":10,"checkpointEvery":19},totalSteps=190,stepsCompleted=171,created=1,stopRequested=True,executionBackend="local",error="stopped",parentRun="b"*32,parentCheckpoint=180)
            atomic_json(p/"manifest.json",j)
            saved=(171,checkpoint,"adapter.safetensors")
            with patch("mflux_jobs.latest_checkpoint",return_value=saved),patch("mflux_jobs.resume_checkpoint_valid",return_value=True) as validate,patch.object(jobs,"ensure_worker") as start:
                result=jobs.resume_job(key);retry=jobs.resume_job(key)
                validate.assert_not_called();start.assert_called_once()
            self.assertEqual(result["id"],key);self.assertEqual(result["status"],"queued");self.assertEqual(result["stepsCompleted"],171);self.assertFalse(result["stopRequested"]);self.assertTrue(result["resumeValidationPending"])
            self.assertEqual(result["settings"],j["settings"]);self.assertEqual(result["dataset"],j["dataset"]);self.assertEqual(result["modelVersion"],2);self.assertEqual(result["parentRun"],j["parentRun"]);self.assertEqual(retry,result)
            self.assertEqual(cfg.read_bytes(),b"frozen-config");self.assertEqual(checkpoint.read_bytes(),b"native optimizer/iterator/weights");self.assertEqual((dataset/"sample.jpg").read_bytes(),b"synthetic fixture");self.assertEqual(len(list(jobs.jobs.iterdir())),1)
    def test_resume_validation_runs_in_worker_before_rental(self):
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);jobs=Jobs(data);p=jobs.jobs/("e"*32);p.mkdir()
            j=dict(id=p.name,kind="train",status="stopped",settings={},totalSteps=190,stepsCompleted=171,created=1,stopRequested=True)
            atomic_json(p/"manifest.json",j)
            with patch("mflux_jobs.latest_checkpoint",return_value=None),patch.object(jobs,"ensure_worker") as start:
                with self.assertRaisesRegex(ValueError,"checkpoint"):jobs.resume_job(p.name)
                start.assert_not_called();self.assertEqual(jobs.read(p.name),j)
            saved=(171,p/"invalid.zip","adapter.safetensors")
            Settings(data).update(target="rented")
            with patch("mflux_jobs.latest_checkpoint",return_value=saved),patch("mflux_jobs.resume_checkpoint_valid",return_value=False) as validate,patch.object(jobs,"ensure_worker"),patch("mflux_jobs.executable",return_value="/fake/mflux-train"),patch("vast_compute.guarded_remote") as remote:
                result=jobs.resume_job(p.name);self.assertTrue(result["resumeValidationPending"]);validate.assert_not_called()
                with self.assertRaisesRegex(ValueError,"validation failed"):execute_training(jobs,result)
                validate.assert_called_once_with(saved,p);remote.assert_not_called()
                self.assertEqual(jobs.read(p.name)["stepsCompleted"],171)
    def test_final_native_checkpoint_exports_locally_without_rental(self):
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);jobs=Jobs(data);p=jobs.jobs/("e"*32);p.mkdir();j=dict(id=p.name,kind="train",status="queued",settings={},totalSteps=190,stepsCompleted=190,created=1)
            atomic_json(p/"manifest.json",j);Settings(data).update(target="rented")
            with patch("mflux_jobs.executable",return_value="/fake/mflux-train"),patch("mflux_jobs.latest_checkpoint",return_value=(190,p/"saved.zip","adapter.safetensors")),patch("mflux_jobs.export_adapter",return_value=190) as export,patch("vast_compute.guarded_remote") as remote:
                execute_training(jobs,j);remote.assert_not_called();export.assert_called_once_with(p,190)
            self.assertEqual(jobs.read(p.name)["status"],"complete")
    def test_resume_route_owner_only(self):
        import lan,importlib.util
        route="/api/training/run/"+("e"*32)+"/resume"
        self.assertEqual(lan.owner_route("POST",route),"owner");self.assertIsNone(lan.owner_route("GET",route));self.assertIsNone(lan.owner_route("POST",route+"/extra"))
        path=Path(lan.__file__).parent/"mac-away-support/lan.py"
        spec=importlib.util.spec_from_file_location("away_resume_route",path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        self.assertEqual(module.owner_route("POST",route),"owner");self.assertIsNone(module.owner_route("GET",route))

class GuardianResilienceTests(unittest.TestCase):
    def test_read_connection_interruption_retries_existing_endpoint(self):
        import io,urllib.error,socket
        with tempfile.TemporaryDirectory() as d:
            s=Settings(Path(d));(s.root/"api-key").write_text("fixture");clock=[1000.];calls=[]
            def transport(req,**kw):
                calls.append(req.method)
                if len(calls)==1:raise urllib.error.URLError(socket.timeout("temporary"))
                return io.BytesIO(b'{"credit":9.75,"balance":0,"total_spend":0.25,"can_pay":true}')
            with patch("vast_compute.time.time",side_effect=lambda:clock[0]),patch("vast_compute.time.sleep",side_effect=lambda n:clock.__setitem__(0,clock[0]+n)),patch("vast_compute.urllib.request.urlopen",side_effect=transport):
                self.assertEqual(Client(s).account()["credit"],9.75)
            self.assertEqual(calls,["GET","GET"]);self.assertGreater(clock[0],1000)
    def test_guard_retains_paid_instance_through_billing_outage(self):
        from vast_compute import guardian,TransientCloudUnavailable
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);s=Settings(data);s.update(target="rented",credit=10,monthlySpend=0);p=data/"job";p.mkdir();l=Lease(s,p)
            fake=FakeClient();fake.rows=[dict(id=99,label="own")];clock=[1000.];calls=[0]
            l.write(dict(label="own",id=99,state="active",controllerPid=os.getpid(),created=1000,deadline=10000,creditStart=10,monthlyStart=0,spendStart=0,rate=.46,networkReserve=.1,month=__import__('datetime').datetime.now(__import__('datetime').timezone.utc).strftime("%Y-%m")))
            def balance():
                calls[0]+=1
                if calls[0]==1:raise TransientCloudUnavailable("temporary connection")
                self.assertEqual(fake.releases,[]);self.assertEqual(s.read()["target"],"rented")
                if calls[0]==2:
                    self.assertTrue(s.read()["billingDelayed"]);return dict(credit=9.8,spent=.2,canPay=True)
                self.assertFalse(s.read()["billingDelayed"]);return dict(credit=1,spent=9,canPay=True)
            with patch("vast_compute.Client",return_value=fake),patch.object(fake,"account",side_effect=balance),patch("vast_compute.time.time",side_effect=lambda:clock[0]),patch("vast_compute.time.sleep",side_effect=lambda n:clock.__setitem__(0,clock[0]+n)):
                guardian(data,p,"own")
            self.assertEqual(calls[0],3);self.assertEqual(fake.releases,[99]);self.assertEqual(l.read()["state"],"released")
    def test_guard_projects_spend_during_extended_billing_outage(self):
        from vast_compute import guardian,TransientCloudUnavailable,estimated_budget
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);s=Settings(data);s.update(target="rented",credit=1.3,monthlySpend=0);p=data/"job";p.mkdir();l=Lease(s,p)
            fake=FakeClient();fake.rows=[dict(id=99,label="own")];clock=[1000.];calls=[0]
            row=dict(label="own",id=99,state="active",controllerPid=os.getpid(),created=1000,deadline=10000,creditStart=1.3,monthlyStart=0,spendStart=0,rate=1,networkReserve=.1,month=__import__('datetime').datetime.now(__import__('datetime').timezone.utc).strftime("%Y-%m"))
            l.write(row)
            def balance():
                calls[0]+=1;self.assertEqual(fake.releases,[]);raise TransientCloudUnavailable("temporary connection")
            with patch("vast_compute.Client",return_value=fake),patch.object(fake,"account",side_effect=balance),patch("vast_compute.time.time",side_effect=lambda:clock[0]),patch("vast_compute.time.sleep",side_effect=lambda n:clock.__setitem__(0,clock[0]+60)):
                guardian(data,p,"own")
            self.assertGreater(calls[0],1);self.assertEqual(fake.releases,[99])
            self.assertIn("Estimated Vast spend",json.loads(l.marker.read_text())["reason"])
            self.assertFalse(estimated_budget(row,dict(at=1000,credit=1.3,monthly=0),clock[0])["safe"])


class ComputeAdmissionTests(unittest.TestCase):
    def test_validation_and_remote_admission_are_not_local_compute_handoffs(self):
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);jobs=Jobs(data);p=jobs.jobs/("e"*32);p.mkdir()
            j=dict(id=p.name,kind="train",status="stopped",settings={"rank":16,"checkpointEvery":19},totalSteps=190,stepsCompleted=171,created=1,stopRequested=True)
            atomic_json(p/"manifest.json",j);Settings(data).update(target="rented")
            saved=(171,p/"saved.zip","adapter.safetensors")
            def validate(*args):
                jobs.coordinate_compute()
                actual=jobs.read(p.name);self.assertEqual(actual["status"],"waiting");self.assertTrue(actual["resumeValidationPending"]);self.assertFalse(actual["stopRequested"]);self.assertIsNone(actual.get("computeHandoff"))
                return True
            def remote(jobs,job):
                jobs.coordinate_compute();actual=jobs.read(p.name)
                self.assertEqual(actual["executionBackend"],"rented");self.assertFalse(actual["resumeValidationPending"]);self.assertFalse(actual["stopRequested"]);self.assertIsNone(actual.get("computeHandoff"))
                jobs.change(p.name,status="complete",stepsCompleted=190)
            with patch("mflux_jobs.latest_checkpoint",return_value=saved),patch("mflux_jobs.resume_checkpoint_valid",side_effect=validate),patch.object(jobs,"ensure_worker"),patch("mflux_jobs.executable",return_value="/fake/mflux-train"),patch("vast_compute.guarded_remote",side_effect=remote) as rented:
                reply=jobs.resume_job(p.name);execute_training(jobs,reply);rented.assert_called_once()
            self.assertEqual(jobs.read(p.name)["status"],"complete")
    def test_unassigned_waiting_is_not_local_handoff_but_real_mac_waiting_is(self):
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);jobs=Jobs(data);p=jobs.jobs/("e"*32);p.mkdir()
            j=dict(id=p.name,kind="train",status="waiting",settings={"rank":16,"checkpointEvery":19},totalSteps=190,stepsCompleted=171,created=1,stopRequested=False,executionBackend=None)
            atomic_json(p/"manifest.json",j);Settings(data).update(target="rented")
            with patch("mflux_jobs.latest_checkpoint",return_value=(171,p/"saved.zip","adapter")),patch("mflux_jobs.resume_checkpoint_valid",return_value=True):
                jobs.coordinate_compute()
                self.assertFalse(jobs.read(p.name)["stopRequested"]);self.assertIsNone(jobs.read(p.name).get("computeHandoff"))
                jobs.change(p.name,executionBackend="local")
                jobs.coordinate_compute()
            self.assertTrue(jobs.read(p.name)["stopRequested"]);self.assertEqual(jobs.read(p.name)["computeHandoff"]["target"],171)

class BatchedTransportTests(unittest.TestCase):
    def test_entire_frozen_job_transfers_over_one_channel_and_verifies(self):
        import threading,tarfile,hashlib,subprocess
        from vast_compute import build_training_bundle,upload_training_bundle
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);job=p/"job";job.mkdir();dataset=job/"dataset";dataset.mkdir()
            remote=p/"remote";remote.mkdir()
            files={("a"*32+"_1.jpg"):b"synthetic image",("a"*32+"_1.txt"):b"synthetic caption",("b"*32+"_2.jpg"):b"another image",("b"*32+"_2.txt"):b"another caption"}
            for name,content in files.items():(dataset/name).write_bytes(content)
            (job/"private-unrelated").write_bytes(b"must not transfer")
            (job/"parent-adapter.safetensors").write_bytes(b"synthetic weights")
            atomic_json(job/"train.json",{"data":"local","model_path":"local","checkpoint":{"output_path":"local"}})
            archive=p/"bundle.tar"
            count,total,digest=build_training_bundle(job,str(remote),archive,lambda:None)
            self.assertEqual(count,4);self.assertEqual(total,archive.stat().st_size)
            self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(),digest)
            with tarfile.open(archive) as tar:
                self.assertNotIn("private-unrelated",tar.getnames())
                self.assertEqual(len([n for n in tar.getnames() if n.startswith("dataset/")]),4)
            receipts=[];calls=[];real_popen=subprocess.Popen
            def start(*a,**kw):calls.append(a[0]);return real_popen(*a,**kw)
            lease=SimpleNamespace(stop=threading.Event())
            with patch("vast_compute.subprocess.Popen",side_effect=start):
                upload_training_bundle(["/bin/sh","-c"],archive,str(remote),lease,lambda:None,lambda *a:receipts.append(a),digest)
            self.assertEqual(len(calls),1)
            for name,content in files.items():self.assertEqual((remote/"dataset"/name).read_bytes(),content)
            self.assertEqual((remote/"parent-adapter.safetensors").read_bytes(),b"synthetic weights")
            self.assertEqual(json.loads((remote/"train.json").read_text())["data"],str(remote/"dataset"))
            self.assertEqual(receipts[-1],(total,total,True))
            self.assertFalse((remote/"training-bundle.tar.part").exists())
            wrong=p/"wrong";wrong.mkdir()
            with self.assertRaises(CloudUnavailable):
                upload_training_bundle(["/bin/sh","-c"],archive,str(wrong),lease,lambda:None,lambda *a:None,"0"*64)
            self.assertFalse((wrong/"dataset").exists())
    def test_cancel_during_transport_does_not_trigger_fallback_or_restart(self):
        from mflux_jobs import Stopped
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);jobs=Jobs(data);key="e"*32;p=jobs.jobs/key;p.mkdir()
            j=dict(id=key,kind="train",status="queued",settings={},totalSteps=12,stepsCompleted=0,created=1)
            atomic_json(p/"manifest.json",j);Settings(data).update(target="rented")
            def remote(*args):
                jobs.stop_job(key)
                raise RuntimeError("remote worker stop")
            with patch("mflux_jobs.executable",return_value="/fake/mflux-train"),patch("vast_compute.guarded_remote",side_effect=remote):
                with self.assertRaises(Stopped):execute_training(jobs,j)
            self.assertEqual(Settings(data).read()["target"],"rented")
            jobs.change(key,status="stopped")
            with patch.object(jobs,"ensure_worker") as start:result=jobs.resume_job(key)
            self.assertEqual(result["id"],key);self.assertEqual(result["status"],"queued");self.assertEqual(result["stepsCompleted"],0);start.assert_called_once()

class NativeBatchSizeTests(unittest.TestCase):
    def test_zero_step_retry_changes_native_batch_and_epoch_boundary(self):
        from mflux_jobs import config_for
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);jobs=Jobs(data);key="c"*32;p=jobs.jobs/key;p.mkdir()
            settings=dict(epochs=10,rank=16,resolution=768,learningRate=.0001,checkpointEvery=311)
            j=dict(id=key,kind="train",status="stopped",settings=settings,images=311,totalSteps=3110,stepsCompleted=0,remoteStepsCompleted=0,created=1)
            atomic_json(p/"manifest.json",j)
            cfg=config_for(p/"dataset",p/"output",settings,p/"model");atomic_json(p/"train.json",cfg)
            with patch.object(jobs,"ensure_worker") as launch:
                result=jobs.resume_job(key,2);launch.assert_called_once()
            self.assertEqual(result["settings"]["batchSize"],2);self.assertEqual(result["settings"]["checkpointEvery"],156);self.assertEqual(result["totalSteps"],1560)
            actual=json.loads((p/"train.json").read_text());self.assertEqual(actual["training_loop"]["batch_size"],2);self.assertEqual(actual["checkpoint"]["save_frequency"],156)
            self.assertEqual(actual["training_loop"]["num_epochs"],10)
            self.assertEqual(actual["optimizer"],cfg["optimizer"])
            jobs.change(key,status="stopped",stepsCompleted=1)
            with self.assertRaises(ValueError):jobs.resume_job(key,3)
            self.assertEqual(json.loads((p/"train.json").read_text()),actual)

class CreationReceiptTests(unittest.TestCase):
    def test_explicit_offer_rejection_uses_next_ranked_offer_without_repeating(self):
        from vast_compute import ProviderRejected,Lease
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);settings=Settings(data);settings.update(target="rented");p=data/"mflux-jobs"/"jobs"/("d"*32);p.mkdir(parents=True);(p/"dataset").mkdir()
            fake=FakeClient()
            def quotes(disk):
                first=fake.quote(disk);return [first,dict(first,id=5,dph_total=.48)]
            fake.quotes=quotes;request_paths=[]
            def request(path,method="GET",data=None):
                request_paths.append(path)
                if len(request_paths)==1:raise ProviderRejected("Vast API HTTP 404 for PUT v0/asks/:id/",404)
                fake.rows=[dict(id=99,label=data["label"])];return {"success":True,"new_contract":99}
            fake.request=request
            with patch("vast_compute.Client",return_value=fake):
                lease=Lease(settings,p)
                def start():lease.guardian=True
                with patch.object(lease,"start_guard",side_effect=start):
                    result=lease.create({"id":p.name,"settings":{"rank":16,"checkpointEvery":1},"totalSteps":10})
            self.assertEqual(request_paths,["v0/asks/4/","v0/asks/5/"]);self.assertEqual(result["id"],99)
            self.assertEqual(result["state"],"active");self.assertEqual(result["previousRejected"][0]["status"],404)
    def test_ambiguous_transport_failure_keeps_original_error_and_no_second_offer(self):
        from vast_compute import Lease
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);settings=Settings(data);settings.update(target="rented");p=data/"mflux-jobs"/"jobs"/("e"*32);p.mkdir(parents=True);(p/"dataset").mkdir()
            fake=FakeClient();fake.quotes=lambda disk:[fake.quote(disk),dict(fake.quote(disk),id=8)]
            requests=[]
            def request(path,method="GET",data=None):
                requests.append(path);raise CloudUnavailable("Vast API connection or response failed (URLError)")
            fake.request=request
            with patch("vast_compute.Client",return_value=fake):
                lease=Lease(settings,p)
                with patch.object(lease,"start_guard"):
                    with self.assertRaisesRegex(CloudUnavailable,"connection or response failed"):lease.create({"id":p.name,"settings":{"rank":16,"checkpointEvery":1},"totalSteps":10})
                row=lease.read();self.assertEqual(row["state"],"uncertain");self.assertIn("URLError",row["creationError"]);self.assertFalse(lease.release())
            self.assertEqual(requests,["v0/asks/4/"])
    def test_owner_retry_reconciles_no_matching_contract_and_unchanged_billing(self):
        from vast_compute import reconcile_unconfirmed
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);settings=Settings(data);p=data/"mflux-jobs"/"jobs"/("a"*32);p.mkdir(parents=True)
            row=dict(label="own",state="uncertain",id=None,created=100,deadline=9999999999,spendStart=0,creditStart=10)
            atomic_json(p/"vast-lease.json",row);fake=FakeClient()
            fake.rows=[{"id":99,"label":"own"}]
            with self.assertRaisesRegex(CloudUnavailable,"provider contract"):reconcile_unconfirmed(settings,fake,fake.account())
            self.assertEqual(json.loads((p/"vast-lease.json").read_text())["state"],"uncertain")
            fake.rows=[];fake.c=9
            with self.assertRaisesRegex(CloudUnavailable,"billing changed"):reconcile_unconfirmed(settings,fake,fake.account())
            fake.c=10
            reconcile_unconfirmed(settings,fake,fake.account());result=json.loads((p/"vast-lease.json").read_text())
            self.assertEqual(result["state"],"released");self.assertIn("original create response remains unknown",result["reconciliation"]);self.assertTrue((p/"vast-create-events.jsonl").is_file())

class TrainingGpuSelectionTests(unittest.TestCase):
    def test_resume_persists_gpu_choice_without_changing_training(self):
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);jobs=Jobs(data);key="e"*32;p=jobs.jobs/key;p.mkdir()
            checkpoint=p/"saved.zip";checkpoint.write_bytes(b"native optimizer/iterator/weights")
            cfg=p/"train.json";cfg.write_bytes(b"frozen-config")
            job=dict(id=key,kind="train",status="stopped",settings={"rank":16,"epochs":10,"checkpointEvery":848},totalSteps=8480,stepsCompleted=848,created=1,stopRequested=True)
            atomic_json(p/"manifest.json",job)
            with patch("mflux_jobs.latest_checkpoint",return_value=(848,checkpoint,"adapter.safetensors")),patch.object(jobs,"ensure_worker") as start:
                with self.assertRaises(ValueError):jobs.resume_job(key,gpu_name="RTX 5090",allow_concurrent="yes")
                self.assertEqual(jobs.read(key),job)
                result=jobs.resume_job(key,gpu_name="RTX 5090",allow_concurrent=True)
                retry=jobs.resume_job(key,gpu_name="RTX 5090",allow_concurrent=True)
            self.assertEqual(result,retry);start.assert_called_once()
            self.assertEqual(result["rentalProfile"],{"gpuName":"RTX 5090","allowConcurrent":True})
            self.assertEqual(result["settings"],job["settings"]);self.assertEqual(result["stepsCompleted"],848)
            self.assertEqual(checkpoint.read_bytes(),b"native optimizer/iterator/weights")
            self.assertEqual(cfg.read_bytes(),b"frozen-config")

    def test_native_training_sizing_and_exact_live_gpu_admission(self):
        from vast_compute import training_rental_profile
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);settings=Settings(data);settings.update(target="rented")
            p=data/"mflux-jobs"/"jobs"/("d"*32);p.mkdir(parents=True);(p/"dataset").mkdir()
            (p/"dataset"/"fixture").write_bytes(b"123")
            j=dict(id=p.name,kind="train",settings={"rank":16,"checkpointEvery":848},totalSteps=8480,rentalProfile={"gpuName":"RTX 5090","allowConcurrent":True})
            self.assertIsNone(training_rental_profile({"id":p.name}))
            fake=FakeClient()
            chosen=dict(id=4,dph_total=.47,gpu_name="RTX 5090",gpu_ram=32000,cuda_max_good=13.0,cpu_ram=32000,compute_cap=1200,disk_space=99,num_gpus=1,direct_port_count=1,rentable=True,rented=False,duration=999999,inet_up_cost=.005,inet_down_cost=.005)
            peer=p.parent/("e"*32);peer.mkdir();atomic_json(peer/"vast-lease.json",dict(id=88,label="peer",state="active",rate=.1,deadline=time.time()+1000,networkReserve=.01))
            fake.rows=[dict(id=88,label="peer")]
            def quote(disk,policy):
                self.assertEqual(disk,39)
                self.assertEqual(policy["gpuNames"],["RTX 5090"])
                return [dict(chosen,id=2,gpu_name="wrong GPU",dph_total=.1),chosen]
            fake.profile_quotes=quote
            lease=Lease(settings,p,client=fake)
            with patch.object(lease,"start_guard"),patch("vast_compute.protect_peers") as protect:
                row=lease.create(j,training_rental_profile(j))
            protect.assert_called_once()
            self.assertEqual(row["gpu"],"RTX 5090");self.assertEqual(row["quoteId"],4)
            self.assertEqual(sum(method=="PUT" for _,method,_ in fake.calls),1)

class TrainingFailureRecoveryTests(unittest.TestCase):
    def test_checkpoint_transfer_resumes_exact_bytes_after_interruption(self):
        from vast_compute import fetch_checkpoint
        from types import SimpleNamespace
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);source=p/"source.zip";dest=p/"local.zip"
            with zipfile.ZipFile(source,"w") as z:z.writestr("native",b"fixture-checkpoint-data")
            raw=source.read_bytes();digest=hashlib.sha256(raw).hexdigest();split=len(raw)//2
            stop=SimpleNamespace(is_set=lambda:False,wait=lambda seconds:False)
            lease=SimpleNamespace(stop=stop)
            calls=[]
            def child(cmd,stdout,stderr):
                calls.append(cmd[-1])
                if len(calls)==1:
                    stdout.write(raw[:split]);return SimpleNamespace(returncode=1,poll=lambda:1)
                stdout.write(raw[split:]);return SimpleNamespace(returncode=0,poll=lambda:0)
            with patch("vast_compute.run_ssh",side_effect=[CloudUnavailable("temporary network"),f"{len(raw)}\n{digest}  -\n".encode()]),patch("vast_compute.subprocess.Popen",side_effect=child):
                fetch_checkpoint(["ssh"],"/fixture/checkpoint.zip",dest,lease)
            self.assertEqual(dest.read_bytes(),raw);self.assertIn("tail -c +1 ",calls[0]);self.assertIn("tail -c +"+str(split+1)+" ",calls[1])
            self.assertFalse(dest.with_suffix(".partial").exists())

    def test_terminal_recovery_accepts_only_new_native_paths(self):
        from vast_compute import terminal_checkpoint_candidates
        from types import SimpleNamespace
        root="/workspace/fixture"
        listing=(root+"/output/checkpoints/0005088_checkpoint.zip\n"+root+"/output2/checkpoints/0004240_checkpoint.zip\n"+root+"/dataset/checkpoints/0006000_checkpoint.zip\n"+root+"/output/checkpoints/0009999_checkpoint.zip\n").encode()
        stop=SimpleNamespace(is_set=lambda:False,wait=lambda _:False)
        with patch("vast_compute.run_ssh",return_value=listing):
            self.assertEqual(terminal_checkpoint_candidates(["ssh"],root,SimpleNamespace(stop=stop),4240,8480),[(5088,root+"/output/checkpoints/0005088_checkpoint.zip")])

    def test_job_local_fallback_does_not_migrate_independent_work(self):
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);jobs=Jobs(data);p=jobs.jobs/("f"*32);p.mkdir()
            j=dict(id=p.name,kind="train",status="queued",settings={"rank":16,"checkpointEvery":848},totalSteps=8480,stepsCompleted=4240,remoteStepsCompleted=5088,created=1,trainingTelemetry={"nativeStep":5088})
            atomic_json(p/"manifest.json",j);Settings(data).update(target="rented")
            checkpoint=(4240,p/"saved.zip","adapter")
            def failure(*args):
                jobs.change(j["id"],remoteStepsCompleted=5088)
                raise CloudUnavailable("native cache failed")
            with patch("mflux_jobs.latest_checkpoint",return_value=checkpoint),patch("vast_compute.guarded_remote",side_effect=failure):
                execute_training(jobs,j)
            actual=jobs.read(p.name)
            self.assertEqual(actual["rentedFallback"]["attemptedStep"],5088)
            self.assertEqual(actual["rentedFallback"]["savedStep"],4240)
            self.assertEqual(Settings(data).read()["target"],"rented")
            jobs.change(p.name,status="running",executionBackend="local")
            with patch("mflux_jobs.latest_checkpoint",return_value=checkpoint),patch("mflux_jobs.resume_checkpoint_valid",return_value=True):
                jobs.coordinate_compute()
            self.assertFalse(jobs.read(p.name).get("computeHandoff"))
            jobs.change(p.name,status="stopped")
            with patch("mflux_jobs.latest_checkpoint",return_value=checkpoint),patch.object(jobs,"ensure_worker"):
                retry=jobs.resume_job(p.name)
            self.assertNotIn("rentedFallback",retry)

    def test_terminal_failure_recovers_complete_unreceipted_native_zip(self):
        from vast_compute import guarded_remote,REMOTE
        import threading
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);jobs=Jobs(data);key="a"*32;path=jobs.jobs/key;path.mkdir()
            j=dict(id=key,kind="train",status="queued",settings={"rank":16,"checkpointEvery":848},totalSteps=8480,stepsCompleted=4240,created=1)
            atomic_json(path/"manifest.json",j);Settings(data).update(target="rented")
            remote=REMOTE+"/"+key
            released=[]
            class MockLease:
                def __init__(self,*args):self.stop=threading.Event();self.guardian=None;self.receipt=path/"lease"
                def read(self):return {"label":"fixture","gpu":"RTX 5090","id":22,"state":"active"}
                def match(self,row):return [{"id":22}]
                def start_guard(self):self.guardian=True
                def wait_ready(self):return {"ssh_host":"fixture","ssh_port":22}
                def finish(self):self.stop.set();released.append(True);return True
            def ssh(args,cmd,**kw):
                if "launch.lock" in cmd:return b"yes"
                if "runtime-policy.json" in cmd:return b"{}"
                if "ROOM_RECEIPTS" in cmd:return b"5088/8480 [10:01]\nRuntimeError: Cache thrashing is happening\nROOM_RECEIPTS\n\nROOM_EXIT\n1"
                if "for f in " in cmd:return (remote+"/output/checkpoints/0005088_checkpoint.zip\n"+remote+"/output/checkpoints/0004240_checkpoint.zip\n").encode()
                return b""
            def store(jobs,k,p,args,rp,step,lease):
                self.assertEqual(step,5088);self.assertFalse(released);jobs.change(k,stepsCompleted=step)
            with patch("vast_compute.Lease",MockLease),patch("vast_compute.run_ssh",side_effect=ssh),patch("vast_compute.latest_checkpoint",return_value=(4240,path/"saved.zip","adapter")),patch("vast_compute.store_remote_checkpoint",side_effect=store) as save:
                with self.assertRaisesRegex(CloudUnavailable,"Cache thrashing"):guarded_remote(jobs,j)
            save.assert_called_once();self.assertEqual(released,[True]);actual=jobs.read(key)
            self.assertEqual(actual["stepsCompleted"],5088)
            self.assertEqual(actual["remoteTrainingFailure"]["savedStep"],5088)
            self.assertEqual(actual["remoteCheckpointRecovery"],[{"step":5088,"verified":True}])
            self.assertEqual(Settings(data).read()["target"],"rented")

class PerJobTrainingBackendTests(unittest.TestCase):
    def test_owner_resume_rented_with_global_local_preserves_native_state(self):
        from mflux_jobs import training_backend
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);jobs=Jobs(data);p=jobs.jobs/("a"*32);p.mkdir()
            checkpoint=p/"saved.zip";checkpoint.write_bytes(b"native optimizer/iterator/weights")
            cfg=p/"train.json";cfg.write_bytes(b"frozen")
            j=dict(id=p.name,kind="train",status="stopped",settings={"rank":16,"checkpointEvery":848},totalSteps=8480,stepsCompleted=4240,created=1,stopRequested=True,rentalProfile={"gpuName":"RTX 5090"})
            atomic_json(p/"manifest.json",j);Settings(data).update(target="local")
            saved=(4240,checkpoint,"adapter")
            with patch("mflux_jobs.latest_checkpoint",return_value=saved),patch("mflux_jobs.resume_checkpoint_valid",return_value=True),patch.object(jobs,"ensure_worker") as start,patch("vast_compute.guarded_remote") as remote:
                result=jobs.resume_job(p.name,backend="rented")
                self.assertEqual(jobs.resume_job(p.name,backend="rented"),result);start.assert_called_once()
                with self.assertRaises(ValueError):jobs.resume_job(p.name,backend="local")
                execute_training(jobs,result)
            remote.assert_called_once()
            self.assertEqual(result["preferredBackend"],"rented")
            self.assertEqual(training_backend(result,"local"),"rented")
            self.assertEqual(result["settings"],j["settings"]);self.assertEqual(result["stepsCompleted"],4240)
            self.assertEqual(result["rentalProfile"],j["rentalProfile"])
            self.assertEqual(checkpoint.read_bytes(),b"native optimizer/iterator/weights");self.assertEqual(cfg.read_bytes(),b"frozen")
            self.assertEqual(Settings(data).read()["target"],"local")

    def test_local_preference_and_explicit_shared_default(self):
        from mflux_jobs import training_backend
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);jobs=Jobs(data);p=jobs.jobs/("b"*32);p.mkdir()
            j=dict(id=p.name,kind="train",status="stopped",settings={"rank":16,"checkpointEvery":848},totalSteps=8480,stepsCompleted=4240,created=1,stopRequested=True,preferredBackend="rented")
            atomic_json(p/"manifest.json",j);Settings(data).update(target="rented")
            saved=(4240,p/"saved.zip","adapter")
            with patch("mflux_jobs.latest_checkpoint",return_value=saved),patch.object(jobs,"ensure_worker"):
                local=jobs.resume_job(p.name,backend="local")
                self.assertEqual(training_backend(local,"rented"),"local")
                jobs.change(p.name,status="running",executionBackend="local")
                jobs.coordinate_compute();self.assertFalse(jobs.read(p.name).get("computeHandoff"))
                jobs.change(p.name,status="stopped",stopRequested=True)
                default=jobs.resume_job(p.name,backend="default")
            self.assertNotIn("preferredBackend",default);self.assertEqual(training_backend(default,"rented"),"rented")
            self.assertEqual(Settings(data).read()["target"],"rented")

    def test_independent_live_admission_with_video_and_sensenova_peers(self):
        from vast_compute import training_rental_profile
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);settings=Settings(data);settings.update(target="local")
            p=data/"mflux-jobs"/"jobs"/("d"*32);p.mkdir(parents=True);(p/"dataset").mkdir()
            j=dict(id=p.name,kind="train",settings={"rank":16,"checkpointEvery":848},totalSteps=8480,preferredBackend="rented",rentalProfile={"gpuName":"RTX 5090"})
            fake=FakeClient()
            chosen=dict(id=4,dph_total=.47,gpu_name="RTX 5090",gpu_ram=32000,cuda_max_good=13.0,cpu_ram=32000,compute_cap=1200,disk_space=99,num_gpus=1,direct_port_count=1,rentable=True,rented=False,duration=999999,inet_up_cost=.005,inet_down_cost=.005)
            fake.profile_quotes=lambda disk,policy:[chosen]
            for path,num,purpose in ((data/"Gallery"/".mflux-transforms"/"jobs"/("e"*32),88,"video"),(data/"sensenova-decision"/"runs"/("f"*32),89,"decision")):
                path.mkdir(parents=True);atomic_json(path/"vast-lease.json",dict(id=num,label="peer"+str(num),purpose=purpose,state="active",rate=.1,deadline=time.time()+1000,networkReserve=.01))
                fake.rows.append(dict(id=num,label="peer"+str(num)))
            lease=Lease(settings,p,client=fake)
            with patch.object(lease,"start_guard"),patch("vast_compute.protect_peers") as protect:
                row=lease.create(j,training_rental_profile(j))
            self.assertTrue(row["independentTarget"]);self.assertEqual(row["gpu"],"RTX 5090")
            self.assertEqual(len(protect.call_args.args[2]),2)
            self.assertEqual(sum(method=="PUT" for _,method,_ in fake.calls),1)
            self.assertEqual(settings.read()["target"],"local")
            self.assertTrue(all(json.loads(x.read_text())["state"]=="active" for x in (data/"Gallery").glob(".mflux-transforms/jobs/*/vast-lease.json")))

    def test_real_controller_independent_launch_and_native_failure_local_fallback(self):
        from vast_compute import guarded_remote,NativeTrainerFailed,REMOTE
        from mflux_jobs import training_backend
        import threading
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);jobs=Jobs(data);key="a"*32;path=jobs.jobs/key;path.mkdir()
            j=dict(id=key,kind="train",status="queued",settings={"rank":16,"checkpointEvery":848},totalSteps=8480,stepsCompleted=4240,created=1,preferredBackend="rented",rentalProfile={"gpuName":"RTX 5090"})
            atomic_json(path/"manifest.json",j);Settings(data).update(target="local")
            remote=REMOTE+"/"+key;events=[]
            class MockLease:
                def __init__(self,*args):self.stop=threading.Event();self.guardian=None;self.receipt=path/"lease"
                def read(self):return None
                def create(self,job,profile):events.append(("create",profile["independentTarget"]));return {"label":"fixture","gpu":"RTX 5090","id":22,"state":"active","independentTarget":True}
                def start_guard(self):self.guardian=True
                def wait_ready(self,independent=False):events.append(("wait",independent));return {"ssh_host":"fixture","ssh_port":22}
                def finish(self):self.stop.set();events.append(("release",True));return True
            def ssh(args,cmd,**kw):
                if "launch.lock" in cmd and cmd.startswith("test -f"):return b""
                if "ROOM_RECEIPTS" in cmd:return b"5088/8480 [10:01]\nRuntimeError: native failure\nROOM_RECEIPTS\n\nROOM_EXIT\n1"
                if "for f in " in cmd:return b""
                return b""
            def build(path,remote,archive,check,runtime_policy=None):check();return (1,100,"fixture")
            saved=(4240,path/"saved.zip","adapter")
            with patch("vast_compute.Lease",MockLease),patch("vast_compute.run_ssh",side_effect=ssh),patch("vast_compute.latest_checkpoint",return_value=saved),patch("vast_compute.build_training_bundle",side_effect=build),patch("vast_compute.upload_training_bundle"),patch("mflux_jobs.latest_checkpoint",return_value=saved):
                execute_training(jobs,j)
            self.assertEqual(events,[("create",True),("wait",True),("release",True)])
            actual=jobs.read(key);self.assertEqual(actual["preferredBackend"],"rented");self.assertEqual(actual["status"],"queued")
            self.assertEqual(actual["rentedFallback"]["savedStep"],4240);self.assertEqual(actual["rentedFallback"]["attemptedStep"],5088)
            self.assertEqual(training_backend(actual,"rented"),"local");self.assertEqual(Settings(data).read()["target"],"local")
            jobs.change(key,status="running",executionBackend="local")
            Settings(data).update(target="rented");jobs.coordinate_compute()
            self.assertFalse(jobs.read(key).get("computeHandoff"))

    def test_independent_preference_cannot_bypass_shared_floor(self):
        from vast_compute import training_rental_profile,shared_stop_fact
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);settings=Settings(data);p=data/"mflux-jobs"/"jobs"/("d"*32);p.mkdir(parents=True)
            j=dict(id=p.name,kind="train",settings={"rank":16,"checkpointEvery":848},totalSteps=8480,preferredBackend="rented")
            fake=FakeClient();fake.c=1
            lease=Lease(settings,p,client=fake)
            with self.assertRaises(CloudUnavailable):lease.create(j,training_rental_profile(j))
            self.assertIsNotNone(shared_stop_fact(settings));self.assertEqual(settings.read()["target"],"local")
            self.assertFalse(any(method=="PUT" for _,method,_ in fake.calls))
            fake.c=10
            with self.assertRaises(CloudUnavailable):lease.create(j,training_rental_profile(j))
            self.assertFalse(any(method=="PUT" for _,method,_ in fake.calls))

class PeerAdmissionRaceTests(unittest.TestCase):
    def peer(self,data,key,id,purpose,rate=.1):
        p=data/"mflux-jobs"/"jobs"/key;p.mkdir(parents=True)
        row=dict(id=id,label="peer"+str(id),purpose=purpose,state="active",rate=rate,deadline=time.time()+99999,networkReserve=.01)
        atomic_json(p/"vast-lease.json",row);return p/"vast-lease.json",row

    def test_peer_released_during_quote_is_not_in_budget_deadline(self):
        from vast_compute import budget_seconds
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);s=Settings(data)
            gone,wan=self.peer(data,"a"*32,11,"video",.47)
            stay,sense=self.peer(data,"b"*32,12,"decision",.05)
            job=data/"mflux-jobs"/"jobs"/("c"*32);job.mkdir()
            fake=FakeClient()
            def quotes(disk):
                atomic_json(gone,dict(wan,state="released"))
                return [fake.quote(disk)]
            fake.quotes=quotes;lease=Lease(s,job,client=fake)
            with patch.object(lease,"start_guard"),patch("vast_compute.protect_peers") as protect:
                row=lease.create(dict(id=job.name),dict(purpose="decision",independentTarget=True,networkGB=1,diskGB=20))
            expected=budget_seconds(fake.account(),0,fake.quote(20),1,other_rate=sense["rate"],other_network=sense["networkReserve"])
            self.assertAlmostEqual(row["deadline"]-row["created"],expected,places=4)
            self.assertEqual([p for p,_ in protect.call_args.args[2]],[stay])
            self.assertEqual(sum(method=="PUT" for _,method,_ in fake.calls),1)

    def test_release_during_provider_inventory_reprices_before_any_timer(self):
        from vast_compute import protect_peers,RentalBusy
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);s=Settings(data)
            stay,sense=self.peer(data,"a"*32,11,"decision",.05)
            gone,wan=self.peer(data,"b"*32,12,"video",.47)
            fake=FakeClient()
            def instances(**kw):
                atomic_json(gone,dict(wan,state="released"))
                return [dict(id=11,ssh_host="fixture",ssh_port=22)]
            fake.instances=instances
            with patch("vast_compute.arm_instance_cutoff") as arm:
                with self.assertRaisesRegex(RentalBusy,"recalculating"):
                    protect_peers(s,fake,[(stay,sense),(gone,wan)],time.time()+1000)
            arm.assert_not_called();self.assertEqual(json.loads(stay.read_text())["deadline"],sense["deadline"])

    def test_cohort_change_after_protection_does_not_purchase_stale_quote(self):
        from vast_compute import RentalBusy
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);s=Settings(data);gone,wan=self.peer(data,"a"*32,11,"video",.47)
            job=data/"mflux-jobs"/"jobs"/("c"*32);job.mkdir();fake=FakeClient();lease=Lease(s,job,client=fake)
            def release(*args):atomic_json(gone,dict(wan,state="released"))
            with patch("vast_compute.protect_peers",side_effect=release),patch.object(lease,"start_guard"):
                with self.assertRaisesRegex(RentalBusy,"cohort changed"):
                    lease.create(dict(id=job.name),dict(purpose="decision",independentTarget=True,networkGB=1,diskGB=20))
            self.assertFalse(any(method=="PUT" for _,method,_ in fake.calls));self.assertFalse(lease.receipt.exists())

    def test_release_publication_serialized_but_provider_destroy_not_delayed(self):
        import fcntl,threading
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);s=Settings(data);f,row=self.peer(data,"a"*32,11,"video")
            fake=FakeClient();fake.rows=[dict(id=11,label=row["label"])]
            destroyed=threading.Event();original=fake.destroy
            def destroy(id):
                result=original(id);destroyed.set();return result
            fake.destroy=destroy;lease=Lease(s,f.parent,client=fake);results=[]
            with (s.root/"rental-admission.lock").open("a+") as lock:
                fcntl.flock(lock,fcntl.LOCK_EX)
                thread=threading.Thread(target=lambda:results.append(lease.release()),daemon=True);thread.start()
                self.assertTrue(destroyed.wait(2))
                self.assertEqual(lease.read()["state"],"active")
                self.assertFalse(results)
            thread.join(2);self.assertEqual(results,[True]);self.assertEqual(lease.read()["state"],"released")

class RentalWaitStatusTests(unittest.TestCase):
    def test_existing_peer_wait_is_truthful_and_durable_without_create(self):
        from unittest.mock import Mock
        from vast_compute import RentalBusy,guarded_remote
        from mflux_jobs import Stopped
        with tempfile.TemporaryDirectory() as d:
            data=Path(d);jobs=Jobs(data);key="a"*32;path=jobs.jobs/key;path.mkdir()
            job=dict(id=key,status="queued",kind="train",settings={"rank":16},totalSteps=100,stepCompleted=0,stopRequested=False)
            atomic_json(path/"manifest.json",job);Settings(data).update(target="rented")
            lease=Mock();lease.read.return_value=None;lease.create.side_effect=RentalBusy("Cannot confirm peer rental");lease.finish.return_value=True
            lease.stop.wait.side_effect=lambda _:jobs.change(key,stopRequested=True)
            with patch("vast_compute.Lease",return_value=lease):
                with self.assertRaises(Stopped):guarded_remote(jobs,job)
            saved=jobs.read(key);self.assertEqual(saved["status"],"waiting")
            self.assertEqual(saved["stage"],"Waiting to confirm an existing rental’s budget; no new rental started")
            self.assertEqual(saved["lastRentalAdmissionWait"]["reason"],"Cannot confirm peer rental")
            self.assertFalse(saved["lastRentalAdmissionWait"]["newRentalStarted"])
            self.assertGreater(saved["lastRentalAdmissionWait"]["at"],0)
            self.assertFalse((path/"vast-lease.json").exists())
            lease.create.assert_called_once()
            lease.wait_ready.assert_not_called()
