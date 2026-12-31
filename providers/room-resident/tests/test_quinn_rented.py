import contextlib,copy,http.server,json,os,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import Mock,patch
import quinn_config as cfg
import quinn_benchmark as bench
import quinn_bootstrap as boot
import remote_quinn as remote
import vast_compute as vast

class ConfigTests(unittest.TestCase):
    def test_exact_native_partition_and_nominal_kv(self):
        c=cfg.default();c["servers"]["rented"].update(contextPerSlot=131072,slots=2)
        args=cfg.server_args(c,"rented","model","projector")
        self.assertEqual(args[args.index("--ctx-size")+1],"262144")
        self.assertEqual(args[args.index("--parallel")+1],"2")
        self.assertIn("--no-kv-unified",args);self.assertEqual(args[args.index("--fit")+1],"off")
        self.assertEqual(args[args.index("--mmproj")+1],"projector")
        self.assertEqual(args[args.index("--cache-type-k")+1],"f16")
        self.assertEqual(cfg.memory_estimate(c,"rented")["kvBytes"],8*1024**3)
        self.assertEqual(cfg.memory_estimate(c,"rented")["kvBytesPerToken"],32768)
    def test_transactional_generation_drain_and_arbitrary_lane_ids(self):
        with tempfile.TemporaryDirectory() as t:
            store=cfg.Store(t);initial=store.read();lanes=cfg.Lanes()
            receipt=lanes.reconcile(initial,backend="local",actual_slots=2,actual_context=32768)
            self.assertEqual(len(receipt["lanes"]),4)
            a=lanes.admit("quick","q1");b=lanes.admit("reflect","r1")
            self.assertEqual(a["lane"]["reasoningTokens"],0);self.assertEqual(len(lanes.available()),2)
            self.assertTrue(lanes.native_enter("quick","q1"));self.assertTrue(lanes.native_enter("reflect","r1"))
            c0=lanes.admit("critical","c1");self.assertFalse(lanes.native_enter("critical","c1"))
            lanes.settled("critical","c1",{"id":"queued-c1","status":"cancelled-before-dispatch"})
            two=cfg.default();two["lanes"]=[two["lanes"][0],two["lanes"][2]]
            saved=store.submit(two,0);receipt=lanes.reconcile(saved,backend="local",actual_slots=2,actual_context=32768)
            self.assertEqual(receipt["draining"],[{"id":"reflect","ticket":"r1"}])
            self.assertEqual(len(receipt["lanes"]),2)
            lanes.settled("reflect","r1",{"id":"durable-r1","status":"complete"})
            self.assertEqual([r["id"] for r in lanes.available()],["critical"])
            six=cfg.default()
            six["lanes"]+= [cfg.lane("creative-custom","imaginative","owner-custom-prompt",1024,effort="low"),
                            cfg.lane("planning-custom","planning","owner-plan",512,effort="minimal")]
            six["servers"]["local"].update(slots=3,contextPerSlot=65536)
            saved=store.submit(six,1);receipt=lanes.reconcile(saved,backend="local",actual_slots=2,actual_context=32768)
            self.assertEqual(len(receipt["lanes"]),6);self.assertEqual(set(receipt["restartRequired"]),{"slots","contextPerSlot"})
            self.assertEqual(lanes.last["reflect"]["receiptId"],"durable-r1")
            self.assertEqual(len(lanes.available()),5)
            store.publish(receipt);self.assertEqual(json.loads(store.applied.read_text())["appliedGeneration"],2)
            stale=copy.deepcopy(receipt);stale.update(appliedGeneration=1,desiredSHA256=cfg.digest(two))
            with self.assertRaises(ValueError):store.publish(stale)
            self.assertEqual(cfg.Lanes(receipt).last["reflect"]["receiptId"],"durable-r1")
            with self.assertRaises(ValueError):store.submit(two,1)
            invalid=copy.deepcopy(six);invalid["lanes"].append(invalid["lanes"][0])
            with self.assertRaises(ValueError):store.submit(invalid,2)
            self.assertEqual(store.read()["generation"],2)
    def test_lane_wire_preserves_existing_schema_roles_and_vision(self):
        lane=cfg.default()["lanes"][1];lane["outputTokens"]=1024
        body,wanted=bench.smoke_body(cfg.MODEL_ALIAS,True)
        changed=cfg.lane_wire(body,lane,prompt_tokens=100,actual_context=32768)
        self.assertEqual(changed["messages"],body["messages"])
        self.assertEqual(changed["response_format"],body["response_format"])
        self.assertEqual(changed["thinking_budget_tokens"],256)
        self.assertEqual(changed["max_tokens"],1024)
        with self.assertRaises(ValueError):cfg.lane_wire(body,lane,prompt_tokens=32768,actual_context=32768)
    def test_context_change_cannot_silently_shrink_lane(self):
        c=cfg.default();c["lanes"][0]["contextTokens"]=65536
        lanes=cfg.Lanes();row=dict(config=c,sha256=cfg.digest(c),generation=0)
        r=lanes.reconcile(row,backend="local",actual_slots=1,actual_context=32768)
        self.assertFalse(r["lanes"][0]["contextFits"]);self.assertNotIn("quick",[x["id"] for x in lanes.available()])
    def test_schedule_is_dormant_until_exact_time_chosen(self):
        r=cfg.default()["retention"];self.assertFalse(cfg.schedule_state(r)["enabled"])
        r["pauseStart"]="00:00"
        from datetime import datetime
        from zoneinfo import ZoneInfo
        stamp=datetime(2026,12,26,3,tzinfo=ZoneInfo("America/Boise")).timestamp()
        actual=cfg.schedule_state(r,stamp);self.assertTrue(actual["asleep"])
        self.assertEqual(actual["endAt"]-actual["startAt"],8*3600)
        self.assertFalse(cfg.schedule_state(r,actual["endAt"])["asleep"])
    def test_no_purchase_dry_run_and_matrix(self):
        c=cfg.default()
        with patch.object(vast.Lease,"create",side_effect=AssertionError("never payable dry run")):
            spec=remote.plan(c,gpu_names=["RTX 3090"],max_rate=.2)
            cases=bench.matrix(c)
            self.assertEqual(len(cases),6)
            self.assertEqual({(r["memory"]["contextPerSlot"],r["memory"]["slots"]) for r in cases},
                             {(32768,1),(32768,2),(65536,1),(65536,2),(131072,1),(131072,2)})
            self.assertFalse(spec["authorized"]);self.assertEqual(spec["budget"]["hardBalanceFloor"],1.)
            self.assertEqual(spec["profile"]["quotePolicy"]["gpuNames"],["RTX 3090"])
            with self.assertRaises(ValueError):remote.start("/tmp/unused-quinn",c)
    def test_same_lease_matrix_has_exact_cases_and_retains_failure_evidence(self):
        c=cfg.default();cases=bench.matrix(c,(32768,65536),(1,2))
        records=[]
        def fake_serve(case_path,cache,selected,**kwargs):
            records.append((selected["servers"]["rented"]["contextPerSlot"],selected["servers"]["rented"]["slots"],str(cache)))
            case_path.mkdir(parents=True)
            if len(records)==2:raise RuntimeError("fixture capacity failure")
            cfg.write_json(case_path/"benchmark.json",{"results":[]})
            cfg.write_json(case_path/"qualification.json",{"status":"ready"})
            return 0
        with tempfile.TemporaryDirectory() as t,patch.object(boot,"serve",side_effect=fake_serve):
            root=Path(t)/"matrix"
            self.assertEqual(boot.run_matrix(root,Path(t)/"single-cache",cases,hourly=.2),0)
            report=json.loads((root/"matrix.json").read_text())
            self.assertEqual(report["status"],"matrix-complete")
            self.assertEqual([x["status"] for x in report["cases"]],["complete","failed","complete","complete"])
            self.assertEqual(len(set(x[2] for x in records)),1)
            self.assertEqual([x[:2] for x in records],[(32768,1),(32768,2),(65536,1),(65536,2)])
            plan=remote.plan(c,matrix_contexts=[32768,65536],matrix_slots=[1,2])
            self.assertEqual(len(plan["matrix"]),4)
    def test_explicit_schedule_respects_manual_pause(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        with tempfile.TemporaryDirectory() as t:
            key="a"*32;path=remote.root(t)/key;path.mkdir(parents=True)
            cfg.write_json(path/"session.json",{"id":key,"instanceId":7,"status":"ready"})
            cfg.write_json(path/"vast-lease.json",{"id":7,"state":"active","retainDisk":True})
            r=cfg.default()["retention"];r["pauseStart"]="00:00"
            stamp=datetime(2026,12,26,3,tzinfo=ZoneInfo("America/Boise")).timestamp()
            first=remote.schedule_tick(t,key,r,stamp)["request"]
            self.assertIn("sleepWindow",first)
            again=remote.request_compute(t,key,"stopped")
            self.assertNotIn("sleepWindow",again);self.assertEqual(first["id"],again["id"])
            cfg.write_json(path/"session.json",{"id":key,"instanceId":7,"status":"paused"})
            self.assertNotIn("request",remote.schedule_tick(t,key,r,stamp+8*3600))
    def test_shared_floor_registry_contains_quinn(self):
        with tempfile.TemporaryDirectory() as t:
            d=Path(t);q=remote.root(d)/("a"*32);q.mkdir(parents=True)
            (q/"vast-lease.json").write_text("{}")
            self.assertIn(q/"vast-lease.json",list(vast.lease_paths(d)))

class MockNative(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def do_POST(self):
        data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path=="/apply-template":reply={"prompt":" ".join(m["content"] for m in data["messages"])}
        elif self.path=="/tokenize":reply={"tokens":list(range(len(data["content"].split())))}
        elif self.path=="/v1/chat/completions":
            self.server.seen.append(data)
            if data.get("stream"):
                value={"early":"A-test","late":"B-test","explanation":"A receipt is not an observation."}
                self.send_response(200);self.send_header("Content-Type","text/event-stream");self.end_headers()
                for row in [{"choices":[{"delta":{"content":json.dumps(value)},"finish_reason":None}]},
                            {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":100,"completion_tokens":12},
                             "timings":{"prompt_per_second":55,"predicted_per_second":17}}]:
                    self.wfile.write(("data: "+json.dumps(row)+"\n\n").encode());self.wfile.flush()
                self.wfile.write(b"data: [DONE]\n\n");return
            vision=isinstance(data["messages"][-1]["content"],list)
            value={"color":"blue"} if vision else {"identifier":"KESTREL-42"}
            reply={"choices":[{"message":{"content":json.dumps(value)},"finish_reason":"stop"}],"usage":{"prompt_tokens":50}}
        else:self.send_error(404);return
        body=json.dumps(reply).encode();self.send_response(200);self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)

class NativeContract(unittest.TestCase):
    def setUp(self):
        self.server=http.server.ThreadingHTTPServer(("127.0.0.1",0),MockNative);self.server.seen=[]
        self.worker=threading.Thread(target=self.server.serve_forever,daemon=True);self.worker.start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)
        self.endpoint="http://127.0.0.1:"+str(self.server.server_port)
    def test_real_http_structured_text_and_vision_contract(self):
        r=bench.warmup(self.endpoint,cfg.MODEL_ALIAS)
        self.assertTrue(r["correct"]);self.assertEqual(len(self.server.seen),2)
        for b in self.server.seen:
            self.assertEqual(b["thinking_budget_tokens"],0);self.assertEqual(b["reasoning_effort"],"none")
            self.assertEqual(b["response_format"]["type"],"json_schema")
        self.assertIn("data:image/png;base64,",self.server.seen[1]["messages"][1]["content"][1]["image_url"]["url"])
    def test_native_tokenizer_and_sse_metrics(self):
        msgs,expected,count=bench.near_context(self.endpoint,500,50,"neutral")
        self.assertLessEqual(count,450);self.assertGreater(count,400)
        body=dict(model=cfg.MODEL_ALIAS,messages=msgs,stream=True)
        r=bench.stream(self.endpoint,body,{"early":"A-test","late":"B-test"},count)
        self.assertTrue(r["correct"]);self.assertTrue(r["schemaValid"])
        self.assertIsNotNone(r["ttftSeconds"]);self.assertEqual(r["usage"]["prompt_tokens"],100)
        self.assertEqual(r["timings"]["predicted_per_second"],17)
    def test_local_provider_and_preflight_fallback_no_private_remote_call(self):
        local=remote.LocalProvider(self.endpoint+"/v1/chat/completions")
        body,_=bench.smoke_body(cfg.MODEL_ALIAS,False)
        self.assertEqual(local.complete(body)["choices"][0]["finish_reason"],"stop")
        with tempfile.TemporaryDirectory() as t,patch.object(remote.lifecycle,"send",side_effect=AssertionError("no remote session")):
            result=remote.RoutedProvider(t,local,"a"*32,backend="rented").complete(body)
            self.assertEqual(result["choices"][0]["finish_reason"],"stop")
    def test_verified_cached_artifact_never_downloads_again(self):
        import hashlib
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"fixture.gguf";p.write_bytes(b"neutral fixture")
            row=dict(name=p.name,bytes=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest())
            with patch.object(boot,"run",side_effect=AssertionError("cached data should not fetch")):
                self.assertEqual(boot.downloaded(t,row),p)

if __name__=="__main__":unittest.main()
