import json,os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
import remote_sensenova as remote
import vast_compute as vast
from mflux_jobs import atomic_json
class RemoteSenseNova(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.data=Path(self.tmp.name);self.key="a"*32
        self.path=remote.sessions(self.data)/self.key;self.path.mkdir(parents=True)
        atomic_json(self.path/"session.json",dict(id=self.key,status="ready",connection=dict(ssh_host="fixture",ssh_port=22)))
        atomic_json(self.path/"vast-lease.json",dict(label="fixture",state="active",id=10,deadline=time.time()+1000))
    def test_predict_uses_authenticated_loopback_only_and_no_action(self):
        p=remote.RemoteDecisionProvider(self.data,self.key)
        payload={"state":"neutral","questions":{"result":{"type":"choice","criteria":{"x":"test"}}}}
        with patch("remote_sensenova.local_ssh",return_value=["ssh-fixture"]),patch("remote_sensenova.send",return_value=b'{"answers":{"result":{"choice":"x","probabilities":{"x":1}}}}') as send:
            result=p.predict(payload)
        args=send.call_args
        self.assertEqual(args.args[0],["ssh-fixture"])
        self.assertIn("127.0.0.1:18777/v1/decisions",args.args[1])
        self.assertNotIn("neutral",args.args[1])
        self.assertEqual(json.loads(args.args[2]),payload)
        self.assertEqual(result["answers"]["result"]["choice"],"x")
    def test_floor_prevents_independent_shadow_without_connection(self):
        vast.latch_stop(vast.Settings(self.data),"floor",balance=1)
        with patch("remote_sensenova.send") as send:
            with self.assertRaises(vast.CloudUnavailable):remote.RemoteDecisionProvider(self.data,self.key).predict({})
            send.assert_not_called()
    def test_shadow_reuses_observed_views_and_compares_typed_local_result(self):
        from types import SimpleNamespace
        from test_sensenova_provider import observation,image_bytes
        import sensenova_provider
        obs=observation();img=image_bytes();images={"room":img,"android":img}
        def predict(payload):
            self.assertEqual(set(payload["state"]["observedViews"]),{"room","android"})
            ident=next(iter(payload["questions"]["choice_0"]["criteria"]))
            return dict(model=sensenova_provider.MODEL,answers={"choice_0":dict(choice=ident,probabilities={ident:1})})
        _,candidates=sensenova_provider.build_request(obs,"Choose next action",images=images)
        local=dict(operation=next(iter(candidates.values()))["operation"])
        with patch("sensenova_provider.capture_shadow_snapshot",return_value=(obs,images)),patch.object(remote.RemoteDecisionProvider,"predict",side_effect=predict):
            row=remote.shadow_from_service(SimpleNamespace(data=self.data),dict(sessionId=self.key,kind="choice",question="Choose next action",views=["room","android"],localAdvice=local))
        self.assertFalse(row["executed"]);self.assertTrue(row["comparison"]["sameOperation"])
        log=(self.path/"shadow-results.jsonl").read_text();self.assertNotIn("data_base64",log)
    def test_owner_routes_only(self):
        import lan
        self.assertEqual(lan.owner_route("POST","/api/sensenova/shadow"),"owner")
        self.assertIsNone(lan.owner_route("GET","/api/sensenova/shadow"))
        self.assertEqual(lan.owner_route("GET","/api/sensenova/rented"),"owner")
        self.assertIsNone(lan.owner_route("POST","/api/sensenova/rented"))
class SetupTransport(unittest.TestCase):
    def test_authenticated_shell_retries_transient_same_host_and_preserves_exit(self):
        from subprocess import CompletedProcess
        records=[]
        sequence=[CompletedProcess([],255,b"",b"Connection refused"),CompletedProcess([],0,b"sensenova-shell-ready",b"")]
        with patch("remote_sensenova.subprocess.run",side_effect=sequence) as process:
            remote.authenticated_shell(["ssh"],lambda:None,lambda delay:None,lambda phase,error:records.append((phase,error)))
        self.assertEqual(process.call_count,2);self.assertIn("exit 255: Connection refused",records[0][1])
    def test_real_auth_and_remote_setup_errors_are_not_transport_retries(self):
        from subprocess import CompletedProcess
        for code,stderr in [(255,b"Host key verification failed."),(255,b"Permission denied (publickey)."),(2,b"tar: cannot create file: No space left on device")]:
            with patch("remote_sensenova.subprocess.run",return_value=CompletedProcess([],code,b"",stderr)) as process:
                with self.assertRaises(vast.CloudUnavailable) as exc:
                    remote.public_setup(["ssh"],"public setup",lambda:None,lambda _:None,"public bootstrap",lambda *args:None)
                self.assertNotIsInstance(exc.exception,vast.TransientCloudUnavailable)
                self.assertIn("SSH exit "+str(code),str(exc.exception));process.assert_called_once()
    def test_inference_error_does_not_expose_stderr(self):
        from subprocess import CompletedProcess
        with patch("remote_sensenova.subprocess.run",return_value=CompletedProcess([],22,b"",b"private request text")):
            with self.assertRaises(vast.CloudUnavailable) as exc:remote.send(["ssh"],"inference")
        self.assertNotIn("private",str(exc.exception))

class BootstrapTransport(unittest.TestCase):
    def test_actual_background_shell_returns_promptly_and_launches_once(self):
        import subprocess,time
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory);(p/"sensenova_remote_bootstrap.sh").write_text("echo started >> runs\nsleep 3\necho 0 > done\n")
            command=remote.bootstrap_launch_command(str(p))
            subprocess.run(["bash","-c",command],capture_output=True,check=True,timeout=1)
            subprocess.run(["bash","-c",command],capture_output=True,check=True,timeout=1)
            end=time.monotonic()+8
            while not (p/"done").exists() and time.monotonic()<end:time.sleep(.1)
            self.assertTrue((p/"done").exists());self.assertEqual((p/"runs").read_text().splitlines(),["started"])
    def test_lost_launch_ack_and_status_read_do_not_abort_work(self):
        import subprocess
        ready=b'{"event":"ready","mode":"official-embedded-persistent"}'
        values=[subprocess.TimeoutExpired("launch",30),subprocess.TimeoutExpired("read",30),b"running",ready,b"public setup completed"]
        progress=[]
        with patch("remote_sensenova.send",side_effect=values) as send:
            result=remote.await_bootstrap(["ssh"],"/workspace/test",lambda:None,lambda _:None,progress.append)
        self.assertEqual(result["event"],"ready");self.assertEqual(send.call_count,5);self.assertEqual(progress[-1]["publicBootstrapLog"],"public setup completed")
        self.assertIn("connection-delayed",progress);self.assertIn("running",progress)
        self.assertEqual(sum("nohup" in c.args[1] for c in send.call_args_list),1)
    def test_actual_exit_collects_public_log_before_failure(self):
        progress=[]
        with patch("remote_sensenova.send",side_effect=[b"",b"failed 2",b"ninja stopped: compiler failure"]) as send:
            with self.assertRaisesRegex(vast.CloudUnavailable,"public bootstrap receipt"):
                remote.await_bootstrap(["ssh"],"/workspace/test",lambda:None,lambda _:None,progress.append)
        self.assertEqual(progress[-1]["exit"],"failed 2");self.assertIn("compiler failure",progress[-1]["publicBootstrapLog"])
        self.assertEqual(send.call_count,3)

class RemoteSenseNovaOwnerBoundary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_lan import ProxyTests
        for name in ("setUpClass", "call", "local_request"):
            if name!="setUpClass":setattr(cls,name,getattr(ProxyTests,name))
        ProxyTests.setUpClass.__func__(cls)
    def test_shadow_owner_only_end_to_end(self):
        for verb,route in (("GET","/api/sensenova/rented"),("POST","/api/sensenova/shadow")):
            body='{}' if verb=="POST" else None
            for role in (None,"phone","renderer"):
                self.assertEqual(self.call(route,role,body,verb)[0],401)
            for role in ("phone","renderer"):
                self.assertEqual(self.local_request(verb,route,role,body)[0],403)
        with patch("remote_sensenova.shadow_from_service",return_value={"executed":False}) as shadow:
            # Exercise both sides independent of the Boise test run time.
            with patch("resident_sleep.asleep",return_value=True):
                self.assertEqual(self.call("/api/sensenova/shadow",body='{}')[0],409)
                shadow.assert_not_called()
            with patch("resident_sleep.asleep",return_value=False):
                self.assertEqual(self.call("/api/sensenova/shadow",body='{}')[0],200)
            shadow.assert_called_once()
        self.assertEqual(self.call("/api/sensenova/rented")[0],200)
        self.assertEqual(self.call("/api/sensenova/shadow",body='{}',Origin="https://foreign.invalid")[0],403)


class PackedIntegration(unittest.TestCase):
    def test_shared_connection_keeps_honest_auth_and_destination(self):
        row={"ssh_host":"fixture","ssh_port":22,"senseNovaSocket":"/tmp/owned-lease/s"}
        with patch.object(vast,"ssh_args",return_value=["ssh","-o","StrictHostKeyChecking=accept-new","root@fixture"]):
            args=remote.local_ssh(row,None)
        self.assertEqual(args[-1],"root@fixture")
        self.assertIn("StrictHostKeyChecking=accept-new",args)
        self.assertIn("ControlMaster=auto",args)
        self.assertEqual(args[args.index("-S")+1],row["senseNovaSocket"])

    def test_transient_monitor_disconnect_is_not_exit_but_worker_exit_stops(self):
        events=[]
        seq=[vast.TransientCloudUnavailable("temporary"),b"serving",b"exited 17"]
        with patch.object(remote,"send",side_effect=seq):
            with self.assertRaisesRegex(vast.CloudUnavailable,"exited 17"):
                remote.monitor_serving([], "/workspace/fixture",lambda:None,lambda _:None,lambda *args:events.append(args))
        self.assertEqual([x[0] for x in events],["transport-delayed","serving"])

    def test_bundle_has_native_byte_oracle_full_neutral_fixture_and_verified_worker(self):
        import io,tarfile
        with tarfile.open(fileobj=io.BytesIO(remote.bootstrap_bundle())) as archive:
            names=set(archive.getnames())
            self.assertEqual(names,set(remote.PUBLIC_BUNDLE))
            fixture=json.load(archive.extractfile("tests/fixtures/sensenova_public_room_capacity.json"))
            self.assertEqual(fixture["imageDimensions"],[360,640])
            self.assertEqual(fixture["objectCount"],len(fixture["payload"]["state"]["objects"]))
            self.assertEqual((fixture["objectCount"],fixture["physicalActionCount"]),(75,18))
            self.assertNotIn("android",fixture["payload"]["state"])
            self.assertEqual(set(fixture["payload"]["state"]["observedViews"]),{"room"})
            boot=archive.extractfile("sensenova_remote_bootstrap.sh").read().decode()
            stage=archive.extractfile("sensenova_stage.py").read().decode()
            self.assertIn("sensenova_stage.py",boot)
            self.assertLess(stage.index('j.step("native-byte-verification"'),stage.index('j.event("persistent-worker-load"'))
            self.assertRegex(stage,r"pop\(.*SENSENOVA_DECISION_MAX_CTX")
            self.assertIn("qualifyPersistent",stage)
            self.assertIn("sensenova_verify.cmake",names)

    def test_reject_one_shot_readiness_and_synthetic_ssh_status(self):
        old=b'{"event":"ready","mode":"official-split-one-shot"}'
        with patch.object(remote,"send",side_effect=[b"",old]):
            with self.assertRaises(ValueError):remote.await_bootstrap([], "/workspace/test",lambda:None,lambda _:None)

if __name__=="__main__":unittest.main()
