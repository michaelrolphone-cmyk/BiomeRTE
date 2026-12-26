"""Continue the WS benchmark in the existing paid lease using measured marginal VRAM."""
import json,os,re,signal,subprocess,time
from pathlib import Path
from priority_sweep import proc_info,children,emit,summarize,run_with_recovery

def project_batch64(b16,b32,capacity):
    if any(r.get("status")!="passed" or not r.get("nvidiaPeakMiB") for r in (b16,b32)):
        return None
    p16,p32=(r["nvidiaPeakMiB"] for r in (b16,b32))
    incremental=max(0.,(p32-p16)/16.)
    base=max(0.,p32-incremental*32.)
    projection=max(p32,p32+32.*incremental)
    return dict(peak16MiB=p16,peak32MiB=p32,incrementMiBPerImage=incremental,estimatedBaseMiB=base,
                projected64MiB=projection,capacityMiB=capacity,try64=projection<capacity)

def owner(root):
    expected=["priority_sweep.py","--direct","--graph-off-first","--full-power-ws"]
    hits=[]
    for p in Path("/proc").iterdir():
        if not p.name.isdigit():continue
        try:matches=(p/"cwd").resolve()==root
        except (FileNotFoundError,PermissionError,RuntimeError):continue
        if not matches:continue
        args,state,_=proc_info(int(p.name))
        if state!="Z" and args[-4:]==expected:hits.append(int(p.name))
    if len(hits)!=1:raise RuntimeError("WS direct supervisor not uniquely identified")
    return hits[0]

def rows(root):
    batch_rows={}
    for line in (root/"summary.jsonl").read_text().splitlines():
        try:r=json.loads(line)
        except ValueError:continue
        if r.get("mode")=="optimized" and r.get("batch") in (16,32,64) and r.get("cudaGraphCapture") is False:
            batch_rows[r["batch"]]=r
    return batch_rows

def preserve(root):
    done=rows(root)
    for b in (16,32,64):
        if b in done:continue
        p=root/f"optimized-{b}-graphs-off"
        if not (p/"run.log").is_file():continue
        r=summarize(p,"optimized",b,None)
        if r["status"]=="not-complete" and not (p/"metrics.json").is_file():continue
        r["cudaGraphCapture"]=False;emit(root,r);done[b]=r
    return done

def main(root):
    if (root/"done").exists():raise RuntimeError("WS benchmark already finishing")
    supervisor=owner(root);suspended=[];complete=False
    def pause(pid):
        os.kill(pid,signal.SIGSTOP);suspended.append(pid)
    pause(supervisor)
    try:
        while proc_info(supervisor)[1] not in ("T","t"):
            if proc_info(supervisor)[1]=="Z":raise RuntimeError("Direct supervisor exited")
            time.sleep(.1)
        trainers=[];monitors=[]
        for pid in children(supervisor):
            args,state,parent=proc_info(pid)
            if state=="Z":continue
            if parent!=supervisor:raise RuntimeError("Supervisor child relationship changed")
            if any(Path(v).name=="probe.py" for v in args) and "trial" in args:trainers.append(pid)
            elif args and Path(args[0]).name=="nvidia-smi":monitors.append(pid)
            else:raise RuntimeError("Unrecognized direct supervisor child")
        emit(root,dict(handoff="ws-incremental-supervisor-paused",supervisor=supervisor,trainerPids=trainers,at=time.time()))
        while any(proc_info(pid)[1]!="Z" for pid in trainers):time.sleep(.5)
        for pid in monitors:
            if proc_info(pid)[2]==supervisor and proc_info(pid)[1]!="Z":pause(pid)
        saved=preserve(root)
        first=saved.get(16)
        if first is None or first.get("status")!="passed":
            emit(root,dict(handoff="ws-incremental-no-B16",reason="No completed B16 point to compare"));result=1
        else:
            second=saved.get(32)
            if second is None:
                if (root/"optimized-32-graphs-off").exists():raise RuntimeError("B32 partial unresolved; will not duplicate")
                emit(root,dict(handoff="ws-incremental-B32",at=time.time()))
                second=run_with_recovery(root,32,first["secPerImage"],graph_capture=False)
            cap=int(subprocess.check_output(["nvidia-smi","--query-gpu=memory.total","--format=csv,noheader,nounits"],text=True).strip())
            projection=project_batch64(first,second,cap)
            emit(root,dict(handoff="ws-incremental-projection",projection=projection))
            if projection and projection["try64"]:
                if 64 not in saved:
                    if (root/"optimized-64-graphs-off").exists():raise RuntimeError("B64 partial unresolved; will not duplicate")
                    emit(root,dict(handoff="ws-incremental-B64",at=time.time()))
                    run_with_recovery(root,64,None,graph_capture=False)
            result=0
        tmp=root/"ws-incremental-done.tmp";tmp.write_text(str(result)+"\n");tmp.replace(root/"done")
        complete=True
    finally:
        if not complete:
            for pid in reversed(suspended):
                try:os.kill(pid,signal.SIGCONT)
                except ProcessLookupError:pass

if __name__=="__main__":main(Path.cwd().resolve())
