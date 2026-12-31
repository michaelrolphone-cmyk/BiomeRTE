import json,os,re,signal,subprocess,sys,time
from pathlib import Path
from probe import RUNS,config_for
root=Path.cwd(); out=root/"summary.jsonl"
P=Path(sys.executable)
base=json.loads((root/"base.json").read_text())
def emit(data):
    with out.open("a") as f:
        f.write(json.dumps(data)+"\n");f.flush();os.fsync(f.fileno())
gpu=subprocess.check_output(["nvidia-smi","--query-gpu=name,memory.total,compute_cap,driver_version","--format=csv,noheader,nounits"],text=True).strip().splitlines()
if len(gpu)!=1:raise RuntimeError("Expected exactly one GPU")
identity=[v.strip() for v in gpu[0].split(",")]
if len(identity)!=4 or int(identity[1])<95000 or not re.match(r"^(?:NVIDIA )?(?:RTX PRO 6000\b|H200\b|B200\b|B300\b)",identity[0]):raise RuntimeError("Actual GPU does not match qualified dedicated-memory offer: "+str(identity))
emit({"hardware":identity,"started":time.time()})
oom=False
optimized_peak=None
best=None
for mode,b in RUNS:
    if oom and mode=="optimized" and b>1:
        emit(dict(mode=mode,batch=b,status="skipped-after-oom"));continue
    if mode=="checkpoint-off" and (optimized_peak is None or optimized_peak>35000):
        emit(dict(mode=mode,batch=b,status="skipped-headroom-unverified"));continue
    if (root/"stop").exists():break
    x=root/f"{mode}-{b}";x.mkdir()
    (x/"config.json").write_text(json.dumps(config_for(base,x,b)))
    policy=dict(low_ram=mode=="baseline",cache_limit_gb=2,gradient_checkpointing=mode!="checkpoint-off",release_frozen_components=mode in ("optimized","checkpoint-off"))
    (x/"policy.json").write_text(json.dumps(policy))
    started=time.time()
    with (x/"gpu.csv").open("w") as gpuout,(x/"run.log").open("wb") as log:
        smi=subprocess.Popen(["nvidia-smi","--query-gpu=timestamp,memory.used","--format=csv,noheader,nounits","--loop-ms=200"],stdout=gpuout,stderr=log)
        try:
            argv=[str(P),"-B",str(root/"probe.py"),"trial",str(x),"--mode",mode,"--batch",str(b)]
            if best is not None:argv+=["--beat",str(best)]
            with subprocess.Popen(argv,stdout=log,stderr=subprocess.STDOUT,start_new_session=True) as trainer:
                try:rc=trainer.wait()
                except BaseException:
                    os.killpg(trainer.pid,signal.SIGTERM);raise
        finally:
            smi.terminate();smi.wait(timeout=10)
    raw=(x/"run.log").read_text(errors="replace")
    metrics=x/"metrics.json";receipt=x/"training-telemetry.json"
    samples=[int(m[1]) for z in (x/"gpu.csv").read_text().splitlines() if (m:=re.search(r",\s*(\d+)\s*$",z))]
    state="passed" if rc==0 and metrics.is_file() else "oom" if re.search(r"out of memory|cuda_error_out_of_memory|CUDA error: 2\b|cudaMalloc.*allocat",raw,re.I) else "failed"
    r=dict(mode=mode,batch=b,status=state,exitCode=rc,totalWallSeconds=time.time()-started,nvidiaPeakMiB=max(samples,default=None),gpuSamples=len(samples))
    if metrics.is_file():r.update(json.loads(metrics.read_text()))
    if (x/"updates.jsonl").is_file():r["updateReceipts"]=[json.loads(l) for l in (x/"updates.jsonl").read_text().splitlines()]
    if receipt.is_file():r["runtimeTelemetry"]=json.loads(receipt.read_text())
    if state!="passed":r["tail"]=raw[-1800:]
    emit(r)
    if mode=="optimized" and b==1 and state=="passed":optimized_peak=r["nvidiaPeakMiB"]
    if state=="passed":best=min(best or float("inf"),r["secPerImage"])
    if mode=="checkpoint-off" and state=="oom":continue
    if state=="failed" or (state=="oom" and b==1):break
    if state=="oom":oom=True
