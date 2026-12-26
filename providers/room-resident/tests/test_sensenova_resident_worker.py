import concurrent.futures
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import sensenova_resident_worker as w
import sensenova_qualify_worker as q


FAKE = """#!/usr/bin/env python3
import base64,json,os,struct,sys,zlib
def answer(req):
    if "wrong" in req: return {"error":"private input details","status":400}
    if "fail" in req:
        print("CUDA out of memory private_input_marker",file=sys.stderr,flush=True)
        sys.exit(17)
    if "invalid" in req:return None
    if "choice_0" in req.get("questions",{}):
        row=req["questions"]["choice_0"]
        ident=next(k for k,v in row["criteria"].items() if v.startswith(("No applicable","No direct joint adjustment")))
        return {"answers":{"choice_0":{"choice":ident,"probabilities":{ident:1.0}}},"usage":{"input_tokens":4096}}
    if "side" in req.get("questions",{}):
        data=base64.b64decode(req["assets"]["frame"]["data_base64"])
        start=data.index(b"IDAT")
        size=int.from_bytes(data[start-4:start],"big")
        raw=zlib.decompress(data[start+4:start+4+size])
        name="left" if raw[1]>raw[3] else "right"
        return {"answers":{"side":{"choice":name,"probabilities":{"left":float(name=="left"),"right":float(name=="right")}}}}
    return {"answers":{"route":{"choice":"review","correlation":req.get("id",0)}}}
if sys.argv[-1]=="--worker":
    print(json.dumps({"ready":True}),flush=True)
    for line in sys.stdin:
        obj=answer(json.loads(line))
        print(json.dumps(obj),flush=True)
else:print(json.dumps(answer(json.load(sys.stdin))))
"""


class Durable(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.fake=Path(self.temp.name)/"fake"
        self.fake.write_text(FAKE)
        self.fake.chmod(0o700)

    def worker(self):
        obj=w.NativeWorker([self.fake,"neutral","--worker"])
        self.addCleanup(obj.close)
        return obj

    def test_concurrent_requests_share_one_process_and_match_their_own_response(self):
        worker=self.worker()
        self.assertTrue(worker.available())
        def send(n):
            r=worker.infer({"id":n,"padding":"é"*180000})
            return n,r
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            rows=list(ex.map(send,range(12)))
        self.assertTrue(all(r["answers"]["route"]["correlation"]==i for i,r in rows))
        self.assertEqual({r["providerMetrics"]["sequence"] for _,r in rows},set(range(1,13)))
        self.assertEqual({r["providerMetrics"]["workerInstance"] for _,r in rows},{worker.instance})
        self.assertEqual({r["providerMetrics"]["workerPid"] for _,r in rows},{worker.process.pid})

    def test_invalid_request_keeps_stream_synced_native_crash_does_not_retry(self):
        worker=self.worker()
        with self.assertRaises(w.WorkerInputError):worker.infer({"wrong":True})
        self.assertEqual(worker.infer({})["providerMetrics"]["sequence"],2)
        with self.assertRaises(w.WorkerFailure) as raised:worker.infer({"fail":True})
        msg=str(raised.exception)
        self.assertIn("request 3",msg)
        self.assertIn("17",msg)
        self.assertIn("out_of_memory",msg)
        self.assertNotIn("private_input_marker",msg)
        self.assertFalse(worker.available())
        with self.assertRaises(w.WorkerFailure):worker.infer({})

    def test_invalid_reply_disables_process(self):
        worker=self.worker()
        with self.assertRaises(w.WorkerFailure):worker.infer({"invalid":True})
        self.assertFalse(worker.available())

    def test_public_qualification_correlates_real_changing_pixel_fixtures(self):
        def gpu(pid):
            return {"devices":[],"workerAllocations":[{"gpuUUID":"neutral","usedMiB":16}] if pid>0 else []}
        with patch.object(q,"gpu_snapshot",side_effect=gpu):
            out=q.qualify(self.fake,"neutral","neutral","neutral",{"questions":{"route":{}}})
        self.assertTrue(out["fixturePass"])
        self.assertTrue(out["gpuAttributionConfirmed"])
        self.assertTrue(out["sameWorkerAllCalls"])
        self.assertEqual([row["packed"] for row in out["results"]],["review","left","right","left"])
        self.assertTrue(all(r["identicalAnswers"] for r in out["results"]))
        self.assertEqual(len({row["fixtureSha256"] for row in out["results"]}),3)

    def test_full_public_room_fixture_runs_as_an_independent_qualification_item(self):
        f=Path(__file__).parent/"fixtures/sensenova_public_room_capacity.json"
        room=json.loads(f.read_text())
        with patch.object(q,"gpu_snapshot",return_value={"devices":[],"workerAllocations":[]}):
            out=q.qualify(self.fake,"neutral","neutral","neutral",{"questions":{"route":{}}},room)
        self.assertEqual(out["roomCapacity"]["objectCount"],75)
        self.assertEqual(out["roomCapacity"]["physicalActionCount"],18)
        self.assertEqual(out["results"][3]["inputTokens"],4096)  # stub protocol, not a model measurement
        self.assertEqual(out["results"][3]["packed"],room["expected"])
        self.assertEqual(len(out["results"]),7)
        self.assertEqual(len(out["fullArticulationCapacity"]),2)
        self.assertEqual(out["fullArticulationCapacity"][0]["tactileProbeCount"],58)
        self.assertEqual(out["fullArticulationCapacity"][1]["choiceCount"],82)
        self.assertTrue(out["fixturePass"])

    def test_public_split_failure_reports_real_native_error(self):
        self.fake.write_text("#!/bin/sh\necho 'neutral CUDA allocation failed allocating 512 MiB' >&2\nexit 13\n")
        with patch.object(q,"gpu_snapshot",return_value={"devices":[],"workerAllocations":[]}):
            with self.assertRaisesRegex(RuntimeError,"native exit 13: neutral CUDA allocation failed allocating 512 MiB"):
                q.qualify(self.fake,"unused","unused","unused",{"questions":{"route":{}}})

    def test_process_scoped_trace_rejects_allocations_transfers_and_api_calls(self):
        sample='''"Type","Time(%)","Time","Calls","Avg","Min","Max","Name"
"","%","ms","","ms","ms","ms",""
"GPU activities","50","18.2","8","1.0","0.1","2.0","void ggml_cuda_op_mul_mat_kernel(...)"
"GPU activities","20","4.2","4","1.0","0.1","2.0","[CUDA memcpy HtoD]"
"API calls","30","4.2","4","1.0","0.1","2.0","cudaLaunchKernel"
'''
        self.assertEqual(q.kernel_trace_csv(sample,"nvprof")["kernelCalls"],8)
        self.assertEqual(q.kernel_trace_csv(sample.replace("GPU activities","API calls"),"nvprof")["kernelCalls"],0)
        nsys='Time (%),Total Time (ns),Instances,Avg (ns),Name\n100,888,4,222,my_kernel\n'
        self.assertEqual(q.kernel_trace_csv(nsys,"nsys")["kernelCalls"],4)

    def test_fallback_requires_real_inference_and_process_kernel_evidence(self):
        def native(args,input,capture_output):
            Path(args[args.index("--log-file")+1]).write_text('Type,Time,Calls,Name\nGPU activities,42,3,ggml_quantized_matmul\n')
            return type("P",(),{"returncode":0,"stderr":b"","stdout":b'{"ready":true}\n{"answers":{"side":{"choice":"left"}}}\n'})()
        with patch("shutil.which",side_effect=lambda name:"/usr/bin/nvprof" if name=="nvprof" else None),patch.object(q.subprocess,"run",side_effect=native):
            proof=q.trace_public_cuda(self.fake,"neutral",q.image(True),"side","left")
            self.assertTrue(proof["verified"])
            self.assertEqual(proof["kernelCalls"],3)
            self.assertFalse(q.trace_public_cuda(self.fake,"neutral",q.image(True),"side","right")["verified"])

    def test_cannot_claim_cuda_without_process_attributed_memory(self):
        with patch.object(q,"gpu_snapshot",return_value={"devices":[{"deviceUsedMiB":800}],"workerAllocations":[]}):
            out=q.qualify(self.fake,"neutral","neutral","neutral",{"questions":{"route":{}}})
        self.assertTrue(out["fixturePass"])
        self.assertFalse(out["gpuAttributionConfirmed"])


if __name__=="__main__":unittest.main()
