"""Priority handoff inside an existing neutral benchmark lease."""
import json,os,re,signal,subprocess,sys,time
from pathlib import Path
from probe import config_for

OOM=re.compile(r"out of memory|cuda_error_out_of_memory|CUDA error: 2\b|cudaMalloc.*allocat",re.I)
POLICY=dict(low_ram=False,cache_limit_gb=2,gradient_checkpointing=True,release_frozen_components=True)

def choose_followup(row, capacity):
    if row["status"]=="oom":return 8
    if row["status"]=="passed" and row.get("nvidiaPeakMiB") and row["nvidiaPeakMiB"]*2 < capacity*.95:return 32
    return None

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
    status="passed" if metrics and rc in (0,None) else "oom" if OOM.search(raw) else "failed" if rc is not None else "not-complete"
    out=dict(metrics,mode=mode,batch=batch,status=status,exitCode=rc,totalWallSeconds=elapsed,nvidiaPeakMiB=max(samples,default=None),gpuSamples=len(samples))
    for n,k in (("training-telemetry.json","runtimeTelemetry"),("updates.jsonl","updateReceipts")):
        p=x/n
        if p.exists():
            if n.endswith("jsonl"):out[k]=[json.loads(l) for l in p.read_text().splitlines()]
            else:out[k]=json.loads(p.read_text())
    if status!="passed":out["tail"]=raw[-1600:]
    return out

def emit(root,row):
    with (root/"summary.jsonl").open("a") as f:
        f.write(json.dumps(row)+"\n");f.flush();os.fsync(f.fileno())

def trial(root,b,beat=None):
    base=json.loads((root/"base.json").read_text()); x=root/f"optimized-{b}";x.mkdir()
    (x/"config.json").write_text(json.dumps(config_for(base,x,b)))
    (x/"policy.json").write_text(json.dumps(POLICY))
    argv=[sys.executable,"-B",str(root/"probe.py"),"trial",str(x),"--mode","optimized","--batch",str(b)]
    if beat is not None:argv.extend(["--beat",str(beat)])
    start=time.perf_counter()
    with (x/"gpu.csv").open("w") as gpu,(x/"run.log").open("wb") as log:
        smi=subprocess.Popen(["nvidia-smi","--query-gpu=timestamp,memory.used","--format=csv,noheader,nounits","--loop-ms=200"],stdout=gpu,stderr=log)
        try:rc=subprocess.run(argv,stdout=log,stderr=subprocess.STDOUT,check=False).returncode
        finally:smi.terminate();smi.wait(timeout=10)
    row=summarize(x,"optimized",b,rc,time.perf_counter()-start)
    emit(root,row);return row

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
            mode,nb=x.parent.name.rsplit("-",1)
            if (mode,int(nb)) not in keys:
                row=summarize(x.parent,mode,int(nb),None)
                emit(root,row);current.append(row)
        first=next((m for m in current if m.get("mode")=="optimized" and m.get("batch")==16 and m.get("status") in ("passed","oom")),None)
        if first is None:
            if (root/"optimized-16").exists():raise RuntimeError("Existing B16 point is unresolved; not safe to duplicate")
            best=min((m["secPerImage"] for m in current if m.get("status")=="passed"),default=None)
            emit(root,dict(handoff="batch16-start",at=time.time(),policy=POLICY))
            first=trial(root,16,best)
        cap=int(subprocess.check_output(["nvidia-smi","--query-gpu=memory.total","--format=csv,noheader,nounits"],text=True).strip())
        nxt=choose_followup(first,cap)
        if nxt is None:emit(root,dict(handoff="no-second-point",reason="No demonstrated B32 headroom or no valid B16 result",batch16Status=first["status"],capacityMiB=cap))
        final=first
        if nxt is not None:
            prior=next((m for m in current if m.get("mode")=="optimized" and m.get("batch")==nxt and m.get("status") in ("passed","oom")),None)
            final=prior or trial(root,nxt,first.get("secPerImage"))
        result=0 if first.get("status")=="passed" or final.get("status")=="passed" else 1
        temp=root/"priority-done.tmp";temp.write_text(str(result)+"\n");temp.replace(root/"done")
        completed=True
    finally:
        if not completed:
            for pid in reversed(suspended):
                try:os.kill(pid,signal.SIGCONT)
                except ProcessLookupError:pass

if __name__=="__main__":handoff(Path.cwd().resolve())
