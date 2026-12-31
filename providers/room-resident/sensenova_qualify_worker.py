"""One explicit, public-fixture split vs packed CUDA qualification (no resident data).

Run BEFORE starting the HTTP service, so the split and persistent engines never
occupy the GPU together. Production service startup does not rerun this benchmark.
"""
import argparse
import base64
import hashlib
import json
import math
import statistics
import struct
import subprocess
import sys
import time
import threading
import zlib
from pathlib import Path

from sensenova_resident_worker import NativeWorker, gpu_snapshot


def image(left):
    w,h=256,128
    colors=[b"\xf8\x0b\x15",b"\x0c\x13\xf2"]
    if not left:colors.reverse()
    scan=b"\0"+colors[0]*(w//2)+colors[1]*(w//2)
    def chunk(k,data):
        return struct.pack(">I",len(data))+k+data+struct.pack(">I",zlib.crc32(k+data)&0xffffffff)
    png=b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",w,h,8,2,0,0,0))+chunk(b"IDAT",zlib.compress(scan*h))+chunk(b"IEND",b"")
    return {"state":{"eyeView":"frame"},"assets":{"frame":{"type":"image","format":"png",
            "data_base64":base64.b64encode(png).decode()}},
            "questions":{"side":{"type":"choice","instructions":"Which side of frame is red?",
                                 "criteria":{"left":"The left side is red.","right":"The right side is red."}}}}


def answer_diff(a,b):
    if isinstance(a, bool) or isinstance(b,bool):
        return (a==b and type(a) is type(b)),0.
    if type(a) in (int,float) and type(b) in (int,float):
        return math.isfinite(a) and math.isfinite(b),abs(a-b)
    if isinstance(a,dict) and isinstance(b,dict) and a.keys()==b.keys():
        items=[answer_diff(a[k],b[k]) for k in a]
    elif isinstance(a,list) and isinstance(b,list) and len(a)==len(b):
        items=[answer_diff(x,y) for x,y in zip(a,b)]
    else:return a==b and type(a) is type(b),0.
    return all(i[0] for i in items),max((i[1] for i in items),default=0.)


def kernel_trace_csv(raw, tool):
    import csv, io
    rows=list(csv.reader(io.StringIO(raw)))
    header=None; kernels=[]
    for row in rows:
        values=[v.strip() for v in row]
        lower=[v.lower() for v in values]
        if "name" in lower and ("calls" in lower or "instances" in lower):
            header=lower;continue
        if not header or len(values)!=len(header):continue
        o=dict(zip(header,values));name=o.get("name","")
        if tool=="nvprof" and o.get("type","").lower()!="gpu activities":continue
        if not name or name.startswith("[") or name.lower().startswith(("memcpy","memset")):continue
        count=o.get("calls",o.get("instances",""))
        duration_key=next((k for k in header if k in {"time","time (ms)","total time (ns)","total time (ms)"}),None)
        if not duration_key:continue
        try:
            n=int(count.replace(",",""));dt=float(o[duration_key].replace(",",""))
        except ValueError:continue
        if n>0 and dt>0:kernels.append((n,dt,name))
    return {"kernelCalls":sum(n for n,_,_ in kernels),"kernelKinds":len(kernels),
            "examples":[v[2][:180] for v in kernels[:3]]}

def trace_public_cuda(binary,packed,request,key,expected):
    """Separate diagnostic run, never counted as warm latency or process VRAM."""
    import os, shutil, tempfile
    names=[t for t in ("nsys","nvprof") if shutil.which(t)]
    reasons=[]
    for tool in names:
        with tempfile.TemporaryDirectory(prefix="public-cuda-proof-") as tmp:
            root=Path(tmp);binary=Path(binary).resolve();packed=Path(packed).resolve()
            if tool=="nvprof":
                report=root/"kernels.csv"
                argv=[tool,"--csv","--normalized-time-unit","ms","--print-gpu-summary","--log-file",str(report)]
            else:
                report=root/"worker-trace"
                argv=[tool,"profile","--trace=cuda","--sample=none","--cpuctxsw=none","--force-overwrite=true","-o",str(report)]
            wire=json.dumps(request,ensure_ascii=False).encode()+b"\n"
            # One known packed binary and one public request. Require that actual
            # inference succeeded AND that the profiler observed device kernels.
            proc=subprocess.run([*argv,str(binary),str(packed),"--worker"],input=wire,capture_output=True)
            records=[]
            for line in proc.stdout.splitlines():
                try:val=json.loads(line)
                except (ValueError,UnicodeError):continue
                if isinstance(val,dict):records.append(val)
            answer_ok=any(v.get("answers",{}).get(key,{}).get("choice")==expected for v in records)
            ready=any(v.get("ready") is True for v in records)
            raw=""
            if tool=="nvprof" and report.exists():raw=report.read_text(errors="replace")
            elif tool=="nsys" and proc.returncode==0:
                rep=report.with_suffix(".nsys-rep")
                if rep.is_file():
                    q=subprocess.run([tool,"stats","--report","cuda_gpu_kern_sum","--format","csv","--output","-",str(rep)],capture_output=True,text=True)
                    if q.returncode==0:raw=q.stdout
            facts=kernel_trace_csv(raw,tool)
            if proc.returncode==0 and answer_ok and ready and facts["kernelCalls"]:
                return {"verified":True,"method":"process-scoped-"+tool+"-cuda-kernel-activity",
                        "binary":binary.name,"mode":"packed --worker","fixtureSHA256":hashlib.sha256(wire.rstrip(b"\n")).hexdigest(),
                        "expected":expected,**facts}
            diag=(proc.stderr.decode("utf-8","replace")+"\n"+raw)
            evidence=[x for x in diag.splitlines() if any(s in x.lower() for s in ("warning","error","permission","support","profiling result"))]
            reasons.append({"tool":tool,"returnCode":proc.returncode,"answerConfirmed":answer_ok,"ready":ready,
                            "kernelCalls":facts["kernelCalls"],"diagnostics":evidence[-4:]})
    return {"verified":False,"method":"process-scoped-kernel-trace","attempts":reasons,
            "reason":"No process-attributed GPU kernels measured" if names else "No NVIDIA kernel profiler available"}


def qualify(binary,language,projector,packed,route,room=None):
    inputs=[("route",route,"review"),("side",image(True),"left"),("side",image(False),"right")]
    capacity=[]
    if room is not None:
        if room["kind"]!="synthetic-room-capacity-v1" or set(room["payload"]["state"]["observedViews"])!={"room"}:
            raise ValueError("expected the bundled synthetic Room-only capacity fixture")
        capacity.append((len(inputs),room))
        inputs.append((room["question"],room["payload"],room["expected"]))
        if full:=room.get("fullArticulation"):
            for fixture in [full,*full.get("additionalStages",[])]:
                if (fixture["kind"] not in ("synthetic-room-articulation-capacity-v2","synthetic-room-articulation-axis-capacity-v2")
                    or set(fixture["payload"]["state"]["observedViews"])!={"room"}):
                    raise ValueError("expected bundled synthetic full-articulation Room-only capacity fixture")
                state=fixture["payload"]["state"];reading=state["appearance"]["articulation"]
                if (len(state["objects"])!=fixture["objectCount"] or len(reading["jointRanges"])!=fixture["jointCount"]
                    or sum(len(v) for v in reading["jointRanges"].values())!=fixture["jointAxisCount"]
                    or len(reading["measuredFaceMilliUnits"])!=fixture["faceChannelCount"]
                    or sum(len(v["probePositions"]) for v in reading["tactile"]["hands"].values())!=fixture["tactileProbeCount"]):
                    raise ValueError("public synthetic fixture has incomplete sensor capacity")
                capacity.append((len(inputs),fixture))
                inputs.append((fixture["question"],fixture["payload"],fixture["expected"]))
    before=gpu_snapshot(-1)
    split=[];timings=[];digests=[];split_usage=[]
    for key,req,expected in inputs:
        wire=json.dumps(req,ensure_ascii=False).encode();digests.append(hashlib.sha256(wire).hexdigest())
        start=time.monotonic()
        out=subprocess.run([str(binary),str(language),str(projector)],input=wire,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        timings.append(time.monotonic()-start)
        # Only the bundled PUBLIC synthetic qualification runs here. Never use the
        # live Room request for this diagnostic; native errors need their cause.
        if out.returncode:
            tail=out.stderr.decode("utf-8","replace")[-3000:].strip()
            raise RuntimeError(f"official split public fixture {len(split)+1} failed with native exit {out.returncode}: {tail or '(no stderr)'}")
        try:
            reply=json.loads(out.stdout)
            if not isinstance(reply.get("answers"),dict):
                raise ValueError("missing answers: "+str(reply.get("error") or "no native error object")[:600])
        except (ValueError,AttributeError) as exc:
            raise RuntimeError(f"invalid official split response to public fixture {len(split)+1}: {exc}") from exc
        split.append(reply["answers"]);split_usage.append(reply.get("usage",{}))
    worker=NativeWorker([binary,packed,"--worker"])
    try:
        loaded=gpu_snapshot(worker.process.pid)
        rows=[]
        for i in [*range(len(inputs)),1]:
            k,req,expected=inputs[i]
            monitor_stop=threading.Event(); mem=[]
            def monitor():
                while not monitor_stop.is_set():
                    mem.append(gpu_snapshot(worker.process.pid))
                    monitor_stop.wait(.5)
            probe=threading.Thread(target=monitor,daemon=True);probe.start()
            try:result=worker.infer(req)
            finally:monitor_stop.set();probe.join()
            a=result["answers"]
            shape,max_diff=answer_diff(split[i],a)
            rows.append({"fixtureSha256":digests[i],"expected":expected,
                         "split":split[i][k]["choice"],"packed":a[k]["choice"],
                         "decisionMatch":split[i][k]["choice"]==a[k]["choice"],
                         "expectedMatch":a[k]["choice"]==expected,
                         "sameStructureAndLabels":shape,"maxAbsNumericDiff":max_diff,
                         "sampledProcessPeakMiB":max((p["usedMiB"] for snap in mem for p in snap["workerAllocations"]),default=None),
                         "sampledDevicePeakMiB":max((p["deviceUsedMiB"] for snap in mem for p in snap["devices"]),default=None),
                         "inputTokens":result.get("usage",{}).get("input_tokens"),"splitInputTokens":split_usage[i].get("input_tokens"),
                         "identicalAnswers":split[i]==a,"splitSecondsIncludingLoad":timings[i],
                         **result["providerMetrics"]})
        final=gpu_snapshot(worker.process.pid)
        # The Room fixture checks capacity and parity. Whether the model chose the
        # intended physical decision is a separate quality result, not a hidden gate.
        capacity_digests={digests[i] for i,_ in capacity}
        match=all(r["decisionMatch"] and r["sameStructureAndLabels"] for r in rows) and all(
            r["expectedMatch"] for r in rows if r["fixtureSha256"] not in capacity_digests)
        full_capacity=[{**{k:fixture[k] for k in ("kind","objectCount","physicalActionCount","imageDimensions",
                         "jointCount","jointAxisCount","faceChannelCount","tactileProbeCount","serializedStateBytes","choiceCount") if k in fixture},
                       "nativeInputTokens":rows[i]["inputTokens"],"splitInputTokens":rows[i]["splitInputTokens"],
                       "sampledDevicePeakMiB":rows[i]["sampledDevicePeakMiB"],"sampledProcessPeakMiB":rows[i]["sampledProcessPeakMiB"],
                       "wallSeconds":rows[i]["wallSeconds"],"expectedOperationMatched":rows[i]["expectedMatch"],
                       "fixtureSha256":rows[i]["fixtureSha256"]} for i,fixture in capacity if i!=3]
        paidGPU=any(a["usedMiB"]>0 for snapshot in [loaded,final] for a in snapshot["workerAllocations"])
        proof={"verified":paidGPU,"method":"nvml-worker-pid"} if paidGPU else None
        if not paidGPU:
            # Never start a second model while the measured persistent process
            # holds its weights. A device-wide usage delta is NOT attribution.
            worker.close()
            proof=trace_public_cuda(binary,packed,inputs[1][1],inputs[1][0],inputs[1][2])
        return {"mode":"split-vs-embedded","fixturePass":match,"gpuAttributionConfirmed":proof["verified"],"gpuProof":proof,
                "loadSeconds":worker.load_seconds,
                "medianPackedWarmSeconds":statistics.median(r["wallSeconds"] for r in rows[1:]),
                "sameWorkerAllCalls":len(set(r["workerInstance"] for r in rows))==1,
                "allAnswersIdentical":all(r["identicalAnswers"] for r in rows),
                "roomCapacity":({**{k:room[k] for k in ("kind","objectCount","physicalActionCount","imageDimensions")},
                                 "expectedOperationMatched":rows[3]["expectedMatch"],"nativeInputTokens":rows[3]["inputTokens"]} if room else None),
                "fullArticulationCapacity":full_capacity,
                "gpuBefore":before,"gpuLoaded":loaded,"gpuAfter":final,"results":rows}
    finally:worker.close()


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("upstream","language","projector","packed","receipt"):p.add_argument(key,type=Path)
    p.add_argument("--room-fixture",type=Path,default=Path(__file__).parent/"tests/fixtures/sensenova_public_room_capacity.json")
    args=p.parse_args()
    sys.path.insert(0,str(args.upstream.resolve()))
    from serve_sensenova_decision import ROUTING_EXAMPLE
    r=qualify(args.upstream/"build/cuda/bin/sensenova-decision-infer",args.language,args.projector,args.packed,ROUTING_EXAMPLE,json.loads(args.room_fixture.read_text()))
    temp=args.receipt.with_suffix(".tmp")
    temp.write_text(json.dumps(r,sort_keys=True));temp.replace(args.receipt)
    print(json.dumps({"fixturePass":r["fixturePass"],"gpuAttributionConfirmed":r["gpuAttributionConfirmed"],
                      "sameWorkerAllCalls":r["sameWorkerAllCalls"],"loadSeconds":r["loadSeconds"],
                      "medianPackedWarmSeconds":r["medianPackedWarmSeconds"]}))
    sys.exit(0 if r["fixturePass"] and r["gpuAttributionConfirmed"] and r["sameWorkerAllCalls"] else 1)
