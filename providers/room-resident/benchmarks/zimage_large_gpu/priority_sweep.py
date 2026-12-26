"""Priority handoff inside an existing neutral benchmark lease."""
import argparse,json,os,re,signal,subprocess,sys,time
from pathlib import Path
from probe import config_for

OOM=re.compile(r"out of memory|cuda_error_out_of_memory|CUDA error: 2\b|cudaMalloc.*allocat",re.I)
GRAPH_ABORT=re.compile(r"Cache thrashing is happening[^\n]*MLX_CUDA_GRAPH_CACHE_SIZE",re.I)
POLICY=dict(low_ram=False,cache_limit_gb=2,gradient_checkpointing=True,release_frozen_components=True)

def choose_followup(row, capacity):
    if row["status"]=="oom":return 8
    if row["status"]=="passed" and row.get("nvidiaPeakMiB") and row["nvidiaPeakMiB"]*2 < capacity*.95:return 32
    return None

def ws_power_ok(identity):
    name, memory, cap, default, maximum, sm, mem = identity
    return ("RTX PRO 6000" in name and "Workstation Edition" in name and "Max-Q" not in name
            and int(memory)>=95000 and 400 <= float(cap) <= float(maximum))

def ws_next(row, capacity):
    if row.get("status")!="passed":return None
    peak=row.get("nvidiaPeakMiB")
    if peak is None:return None
    # Conservative linear memory projection (no assumed fixed-memory offset).
    # Four times the observed B16 peak upper-bounds a simple batch-linear estimate.
    if 4*peak < .95*capacity:return 64
    if 2*peak < .95*capacity:return 32
    return None

def ws_hardware(root):
    fields="name,memory.total,power.limit,power.default_limit,power.max_limit,clocks.max.sm,clocks.max.memory"
    rows=subprocess.check_output(["nvidia-smi","--query-gpu="+fields,"--format=csv,noheader,nounits"],text=True).strip().splitlines()
    if len(rows)!=1:raise RuntimeError("Expected one qualified dedicated GPU")
    identity=[x.strip() for x in rows[0].split(",")]
    if len(identity)!=7:raise RuntimeError("incomplete GPU power receipt")
    keys=("name","memoryMiB","powerLimitW","defaultPowerW","maxPowerW","maxSmMHz","maxMemoryMHz")
    emit(root,dict(hardware=dict(zip(keys,identity)),started=time.time()))
    if not ws_power_ok(identity):
        emit(root,dict(status="hardware-rejected",reason="Not an RTX PRO 6000 WS with a demonstrated >=400W power cap",hardware=dict(zip(keys,identity))))
        return None
    return int(identity[1])

def proc_info(pid):
    p=Path("/proc")/str(pid)
    try:
        args=(p/"cmdline").read_bytes().rstrip(b"\0").decode().split("\0")
        state,parent=(p/"stat").read_text().rsplit(") ",1)[1].split()[:2]
        return args,state,int(parent)
    except (FileNotFoundError,ProcessLookupError,PermissionError):return [],"Z",0

def own_supervisor(root):
    hits=[]
    for p in Path("/proc").iterdir():
        if not p.name.isdigit():continue
        try:matches=(p/"cwd").resolve()==root
        except (FileNotFoundError,PermissionError,RuntimeError):continue
        if not matches:continue
        args,state,_=proc_info(int(p.name))
        if state!="Z" and args[-2:]==["-B","sweep.py"]:hits.append(int(p.name))
    if len(hits)!=1:raise RuntimeError("Existing sweep supervisor not uniquely identified")
    return hits[0]

def children(pid):
    p=Path(f"/proc/{pid}/task/{pid}/children")
    return [int(x) for x in p.read_text().split()]

def summarize(x,mode,batch,rc,elapsed=None):
    log=x/"run.log";raw=log.read_text(errors="replace") if log.exists() else ""
    f=x/"metrics.json";metrics=json.loads(f.read_text()) if f.exists() else {}
    samples=[]
    if (x/"gpu.csv").exists():
        samples=[int(m[1]) for z in (x/"gpu.csv").read_text().splitlines() if (m:=re.search(r",\s*(\d+)\s*$",z))]
    status="passed" if metrics and rc in (0,None) else "oom" if OOM.search(raw) else "graph-cache" if GRAPH_ABORT.search(raw) else "failed" if rc is not None else "not-complete"
    out=dict(metrics,mode=mode,batch=batch,status=status,exitCode=rc,totalWallSeconds=elapsed,nvidiaPeakMiB=max(samples,default=None),gpuSamples=len(samples))
    for n,k in (("training-telemetry.json","runtimeTelemetry"),("updates.jsonl","updateReceipts")):
        p=x/n
        if p.exists():
            if n.endswith("jsonl"):out[k]=[json.loads(l) for l in p.read_text().splitlines()]
            else:out[k]=json.loads(p.read_text())
    if status!="passed":out["tail"]=raw[-1600:]
    d=x/"device.csv"
    if d.exists():
        rows=[z.split(",") for z in d.read_text().splitlines() if len(z.split(","))==10]
        if rows:
            import statistics
            def values(i):
                out=[]
                for r in rows:
                    try:out.append(float(r[i]))
                    except ValueError:pass
                return dict(mean=statistics.mean(out),min=min(out),max=max(out)) if out else None
            out["deviceSamples"]={k:values(i) for i,k in enumerate(("timestamp","gpuPercent","memoryBusyPercent","watts","capWatts","smMHz","memoryMHz","memoryMiB"),0) if i}
            out["deviceSampleCount"]=len(rows)
            out["deviceWindow"]="entire trial incl preparation and warmup"
    return out

def emit(root,row):
    with (root/"summary.jsonl").open("a") as f:
        f.write(json.dumps(row)+"\n");f.flush();os.fsync(f.fileno())

def capture_environment(graph_capture):
    env=dict(os.environ)
    env["MLX_USE_CUDA_GRAPHS"]="1" if graph_capture else "0"
    return env

def trial(root,b,beat=None,graph_capture=True):
    base=json.loads((root/"base.json").read_text()); suffix="" if graph_capture else "-graphs-off"
    x=root/f"optimized-{b}{suffix}";x.mkdir()
    (x/"config.json").write_text(json.dumps(config_for(base,x,b)))
    (x/"policy.json").write_text(json.dumps(POLICY))
    argv=[sys.executable,"-B",str(root/"probe.py"),"trial",str(x),"--mode","optimized","--batch",str(b)]
    if beat is not None:argv.extend(["--beat",str(beat)])
    start=time.perf_counter()
    with (x/"gpu.csv").open("w") as gpu,(x/"run.log").open("wb") as log:
        smi=subprocess.Popen(["nvidia-smi","--query-gpu=timestamp,memory.used","--format=csv,noheader,nounits","--loop-ms=200"],stdout=gpu,stderr=log)
        with (x/"device.csv").open("w") as dev:
            mon=subprocess.Popen(["nvidia-smi","--query-gpu=timestamp,utilization.gpu,utilization.memory,power.draw,power.limit,clocks.sm,clocks.mem,memory.used,pcie.link.gen.current,pcie.link.width.current","--format=csv,noheader,nounits","--loop-ms=1000"],stdout=dev,stderr=log)
            try:rc=subprocess.run(argv,stdout=log,stderr=subprocess.STDOUT,check=False,env=capture_environment(graph_capture)).returncode
            finally:
                for monitor in (smi,mon):
                    monitor.terminate();monitor.wait(timeout=10)
    row=summarize(x,"optimized",b,rc,time.perf_counter()-start)
    row["cudaGraphCapture"]=graph_capture;emit(root,row);return row

def run_with_recovery(root,b,beat=None,*,graph_capture=True,run_trial=trial):
    first=run_trial(root,b,beat,graph_capture=graph_capture)
    if first.get("status")=="graph-cache" and graph_capture:
        emit(root,dict(handoff="retry-native-graph-cache",batch=b,at=time.time(),changedOnly="MLX_USE_CUDA_GRAPHS=0"))
        return run_trial(root,b,beat,graph_capture=False)
    return first

def direct(root,graph_off_first=False,batch16_only=False,full_power_ws=False):
    cap=ws_hardware(root) if full_power_ws else None
    if full_power_ws and cap is None:return 1
    plan=dict(handoff="batch16-start",at=time.time(),policy=POLICY,cudaGraphCapture=not graph_off_first)
    emit(root,plan)
    first=run_with_recovery(root,16,graph_capture=not graph_off_first)
    if batch16_only:return 0 if first["status"]=="passed" else 1
    if cap is None:cap=int(subprocess.check_output(["nvidia-smi","--query-gpu=memory.total","--format=csv,noheader,nounits"],text=True).strip())
    nxt=ws_next(first,cap) if full_power_ws else choose_followup(first,cap)
    emit(root,dict(handoff="next-high-batch",selected=nxt,observedPeakMiB=first.get("nvidiaPeakMiB"),capacityMiB=cap))
    if nxt is None:return 0 if first["status"]=="passed" else 1
    final=run_with_recovery(root,nxt,None if nxt==64 else first.get("secPerImage"),graph_capture=first["cudaGraphCapture"])
    return 0 if first["status"]=="passed" or final["status"]=="passed" else 1

def handoff(root):
    if (root/"done").exists():raise RuntimeError("Existing lease is already finishing")
    sup=own_supervisor(root); suspended=[]; completed=False
    def suspend(pid):
        os.kill(pid, signal.SIGSTOP);suspended.append(pid)
    suspend(sup)
    try:
        while proc_info(sup)[1] not in ("T","t"):
            if proc_info(sup)[1]=="Z":raise RuntimeError("Sweep supervisor exited before handoff")
            time.sleep(.1)
        loaders=[]; samplers=[]
        for pid in children(sup):
            a,st,parent=proc_info(pid)
            if st=="Z":continue
            if parent!=sup:raise RuntimeError("Child relationship changed")
            if any(Path(v).name=="probe.py" for v in a) and "trial" in a:loaders.append(pid)
            elif a and Path(a[0]).name=="nvidia-smi":samplers.append(pid)
            else:raise RuntimeError("Unrecognized child of benchmark supervisor")
        emit(root,dict(handoff="supervisor-paused",supervisor=sup,trainerPids=loaders,at=time.time()))
        while any(proc_info(pid)[1]!="Z" for pid in loaders):time.sleep(.6)
        for pid in samplers:
            if proc_info(pid)[2]==sup and proc_info(pid)[1]!="Z":suspend(pid)
        current=[json.loads(line) for line in (root/"summary.jsonl").read_text().splitlines()]
        keys={(m.get("mode"),m.get("batch")) for m in current}
        for x in sorted(root.glob("*/metrics.json")):
            m=re.fullmatch(r"(.+)-(\d+)(?:-graphs-off)?",x.parent.name)
            if m is None:continue
            mode,nb=m.groups()
            if (mode,int(nb)) not in keys:
                row=summarize(x.parent,mode,int(nb),None)
                emit(root,row);current.append(row)
        first=next((m for m in current if m.get("mode")=="optimized" and m.get("batch")==16 and m.get("status") in ("passed","oom")),None)
        if first is None:
            if (root/"optimized-16").exists():raise RuntimeError("Existing B16 point is unresolved; not safe to duplicate")
            best=min((m["secPerImage"] for m in current if m.get("status")=="passed"),default=None)
            emit(root,dict(handoff="batch16-start",at=time.time(),policy=POLICY))
            first=run_with_recovery(root,16,best)
        cap=int(subprocess.check_output(["nvidia-smi","--query-gpu=memory.total","--format=csv,noheader,nounits"],text=True).strip())
        nxt=choose_followup(first,cap)
        if nxt is None:emit(root,dict(handoff="no-second-point",reason="No demonstrated B32 headroom or no valid B16 result",batch16Status=first["status"],capacityMiB=cap))
        final=first
        if nxt is not None:
            prior=next((m for m in current if m.get("mode")=="optimized" and m.get("batch")==nxt and m.get("status") in ("passed","oom")),None)
            final=prior or run_with_recovery(root,nxt,first.get("secPerImage"),graph_capture=first.get("cudaGraphCapture",True))
        result=0 if first.get("status")=="passed" or final.get("status")=="passed" else 1
        temp=root/"priority-done.tmp";temp.write_text(str(result)+"\n");temp.replace(root/"done")
        completed=True
    finally:
        if not completed:
            for pid in reversed(suspended):
                try:os.kill(pid,signal.SIGCONT)
                except ProcessLookupError:pass

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--direct",action="store_true");p.add_argument("--graph-off-first",action="store_true");p.add_argument("--batch16-only",action="store_true");p.add_argument("--full-power-ws",action="store_true");a=p.parse_args()
    if a.direct:raise SystemExit(direct(Path.cwd().resolve(),a.graph_off_first,a.batch16_only,a.full_power_ws))
    if a.graph_off_first or a.batch16_only or a.full_power_ws:p.error("These settings require direct mode")
    handoff(Path.cwd().resolve())
