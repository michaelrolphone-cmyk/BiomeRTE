"""Fixed trusted data-plane child, using the ordinary rental CPU fence.

No caller program or shell text is executed. A verified deployment bundle
contains this adapter and the exact solver. The JS runtime is separately
pinned. Arbitrary capability jobs continue using the existing WASM sandbox.
"""
import hashlib,json,os,pathlib,resource,signal,subprocess,sys,threading,time
import rental_cpu_sandbox as fence

ROOT=pathlib.Path("/workspace/biome-rental-cpu-runtime")
NODE=ROOT/"node-v24.22.2-linux-x64"/"node"
def check(cond,msg):
    if not cond:raise RuntimeError(msg)
def sha(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda:f.read(1<<20),b""):h.update(b)
    return h.hexdigest()
def bundle(cfg):
    root=pathlib.Path(__file__).resolve().parent
    raw=(root/"manifest.json").read_bytes()
    check(hashlib.sha256(raw).hexdigest()==cfg["bundle"] and root.name==cfg["bundle"],"Bundle identity differs")
    manifest=json.loads(raw)
    check(manifest["kernel"]==cfg["kernel"],"Solver version differs")
    for name,digest in manifest["files"].items():
        p=(root/name).resolve();p.relative_to(root);check(sha(p)==digest,"Bundle source bytes differ")
    check(sha(NODE)==manifest["node_sha256"],"Pinned Node image differs")
    return root
def run(cfg):
    root=bundle(cfg);mem=int(cfg["memory_bytes"]);pids=int(cfg["pids"]);limit=mem//4
    check(mem>0 and pids>0 and time.time()<float(cfg["deadline"]),"Expired or invalid placement")
    marker=fence.marker_path(cfg["lease"]);cg=fence.cgroup_root(False)
    op=cfg["operation"];receipt=marker/("portable-"+hashlib.sha256(op.encode()).hexdigest()+".json")
    proc=None;row=None;done=threading.Event()
    def enter():
        os.nice(19)
        fence.write("/proc/self/oom_score_adj",1000)
        resource.setrlimit(resource.RLIMIT_AS,(mem,mem))
        resource.setrlimit(resource.RLIMIT_NPROC,(pids,pids))
        resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    def valid():
        return (not done.is_set() and fence.epoch(marker)==generation and not (marker/"preempt").exists() and
                time.time()<float(cfg["deadline"]) and proc.poll() is None)
    def monitor():
        before,_,events=fence.portable_sample(cg,marker)
        while not done.wait(.25):
            try:
                after,active,latest=fence.portable_sample(cg,marker)
                limits=fence.budget(before,after,fence.cpu_capacity(cg),int(cfg.get("primary_reserve_bytes",0)))
                pressure=any(latest.get(k,0)>events.get(k,0) for k in ("high","max","oom","oom_kill"))
                state=fence.proc_state(proc.pid)
                commitments=sum(x[1]["memory"] for x in active)
                if not valid() or pressure or limits["cpu"]<=0 or commitments>limits["memory"] or not state or state["threads"]>pids or state["rss"]>mem:
                    done.set();fence.portable_kill(row);return
                # Trusted JS solver uses one main thread. Account for its
                # measured process CPU rate too, including runtime threads.
                share=min(1.,limits["cpu"]/max(1,len(active)))
                if share<1:
                    os.killpg(proc.pid,signal.SIGSTOP)
                    done.wait(.25*(1-share))
                    if valid():os.killpg(proc.pid,signal.SIGCONT)
                before,events=after,latest
            except (OSError,ValueError,RuntimeError):
                done.set();fence.portable_kill(row);return
    try:
        with fence.lock(marker/"admission.lock"):
            check(not (marker/"preempt").exists() and not receipt.exists(),"Auxiliary admission fenced")
            generation=fence.epoch(marker)
            before,_,_=fence.portable_sample(cg,marker);time.sleep(.25);after,active,_=fence.portable_sample(cg,marker)
            limits=fence.budget(before,after,fence.cpu_capacity(cg),int(cfg.get("primary_reserve_bytes",0)))
            check(limits["cpu"]>0 and not limits["pressure"] and mem+sum(x[1]["memory"] for x in active)<=limits["memory"],"Measured primary headroom unavailable")
            # The permission model is a seat belt for this fixed audited
            # source, not a sandbox for untrusted JS. No caller code is accepted.
            proc=subprocess.Popen([str(NODE),"--permission","--allow-fs-read="+str(root),
                "--v8-pool-size=1","--max-old-space-size="+str(max(1,mem//(4*1024*1024))),
                str(root/"textile_session_worker.mjs")],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                cwd=root,env={"PATH":"/usr/bin:/bin","UV_THREADPOOL_SIZE":"1","HOME":str(root)},start_new_session=True,preexec_fn=enter)
            state=fence.proc_state(proc.pid);check(state is not None,"Cannot fence textile child")
            row=dict(pid=proc.pid,start=state["start"],memory=mem)
            tmp=receipt.with_suffix(".tmp");tmp.write_text(json.dumps(row));os.replace(tmp,receipt)
        thread=threading.Thread(target=monitor,daemon=True);thread.start()
        while valid():
            line=sys.stdin.buffer.readline(limit+1)
            if not line:break
            check(len(line)<=limit and line.endswith(b"\n"),"Declared frame allocation exceeded")
            q=json.loads(line)
            check(q.get("kind") in ("warm","init","propose","commit","view","batch","batchCommit") and q.get("kernel")==cfg["kernel"],"Untrusted session operation")
            with fence.lock(marker/"admission.lock"):check(valid(),"Primary demand fenced session")
            proc.stdin.write(line);proc.stdin.flush()
            out=proc.stdout.readline(limit+1)
            check(out and len(out)<=limit and out.endswith(b"\n"),"Textile child disconnected")
            # Commit acknowledgement and all outputs must pass the current
            # shared lease epoch under the same lock used by primary eviction.
            with fence.lock(marker/"admission.lock"):
                check(valid(),"Primary demand fenced result")
            # Do not hold primary admission lock during socket backpressure.
            sys.stdout.buffer.write(out);sys.stdout.buffer.flush()
    finally:
        done.set()
        if proc is not None:
            if row is not None:check(fence.portable_kill(row),"Unresolved textile child")
            elif proc.poll() is None:proc.kill()
            proc.wait(timeout=5)
        receipt.unlink(missing_ok=True)
if __name__=="__main__":
    try:run(json.loads(sys.argv[1]))
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as e:
        print(json.dumps({"kind":"error","reason":str(e)[:240]}),flush=True)
