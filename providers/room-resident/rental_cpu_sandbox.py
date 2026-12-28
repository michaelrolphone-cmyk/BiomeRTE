"""Linux rental CPU sandbox. Runs only inside an existing paid instance.

The primary workload remains outside the delegated child cgroup. No controller
credentials, rental API key, GPU devices, host network, or model directories are
passed to the payload. Fail closed if the host cannot enforce this boundary.
"""
import argparse, json, math, resource, sys, os, pathlib, shutil, signal, subprocess, tempfile, time, hashlib, fcntl
from dataclasses import dataclass

class Unavailable(RuntimeError): pass

@dataclass(frozen=True)
class Sample:
    cpu_seconds: float
    aux_seconds: float
    at: float
    memory: int
    aux_memory: int
    limit: int
    pressure: bool=False

def budget(before, after, cpus, reserve=0, target=.8):
    elapsed=after.at-before.at
    if elapsed<=0 or not math.isfinite(cpus) or cpus<=0 or after.limit<=0:
        raise Unavailable("Unmeasured primary capacity")
    primary=max(0.,((after.cpu_seconds-before.cpu_seconds)-(after.aux_seconds-before.aux_seconds))/elapsed)
    used=max(0, after.memory-after.aux_memory)
    previous=max(0,before.memory-before.aux_memory)
    # Reserve actual current primary allocation, its observed growth, and any
    # upcoming primary demand explicitly announced by the owning workload.
    primary_memory=max(used,previous, reserve)+max(0,used-previous)
    spare=max(0,after.limit-primary_memory)
    return dict(cpu=max(0.,cpus-primary)*target, memory=spare,primary_cpu=primary,
                primary_memory=used,pressure=after.pressure)

def read(path):return pathlib.Path(path).read_text().strip()
def write(path,value):pathlib.Path(path).write_text(str(value))
def number(path):
    v=read(path)
    if v=="max":raise Unavailable("No finite rental memory ceiling")
    return int(v)
def stats(path):return {k:int(v) for k,v in (line.split() for line in read(path).splitlines())}
def cgroup_root(require_delegation=True):
    # Container-relative unified cgroup. Never move or modify primary tasks,
    # enable controllers on their parent, or mount a new control hierarchy.
    entry=next((line.split(":",2)[2] for line in read("/proc/self/cgroup").splitlines() if line.startswith("0::")),None)
    if entry is None:raise Unavailable("No cgroup v2 delegation")
    base=pathlib.Path("/sys/fs/cgroup")
    root=base/entry.lstrip("/")
    if not root.exists():root=base
    if require_delegation and not {"cpu","memory","pids"}.issubset(set(read(root/"cgroup.subtree_control").split())):
        raise Unavailable("Rental has no delegated CPU/memory/pid child controllers")
    return root

def sample(parent,pool):
    def current(p):return int(read(p/"memory.current"))
    pressure=stats(parent/"memory.events")
    # pressure is compared by the monitor to a previous observation.
    return Sample(stats(parent/"cpu.stat")["usage_usec"]/1e6,
                  stats(pool/"cpu.stat")["usage_usec"]/1e6,time.monotonic(),
                  current(parent),current(pool),number(parent/"memory.max")),pressure

def cpu_capacity(root):
    quota,period=read(root/"cpu.max").split()
    cpus=float(len(os.sched_getaffinity(0)))
    return min(cpus,int(quota)/int(period)) if quota!="max" else cpus

def sandbox_argv(work,program="/task/program.py"):
    executable=shutil.which("bwrap")
    if not executable:raise Unavailable("GPU-isolating bubblewrap sandbox unavailable")
    python=shutil.which("python3")
    if not python:raise Unavailable("CPU Python runtime unavailable")
    # Only system runtime, not /workspace, host root, host /dev, or networking.
    args=[executable,"--unshare-all","--die-with-parent","--new-session","--clearenv",
          "--setenv","PATH","/usr/bin:/usr/local/bin","--setenv","HOME","/task",
          "--setenv","CUDA_VISIBLE_DEVICES","","--setenv","NVIDIA_VISIBLE_DEVICES","void",
          "--setenv","OMP_NUM_THREADS",os.environ.get("BIOME_AUX_THREADS","1"),
          "--dev","/dev","--proc","/proc","--tmpfs","/tmp"]
    for path in ("/usr","/lib","/lib64","/bin","/sbin","/etc/ld.so.cache","/etc/ld.so.conf"):
        if os.path.exists(path):args.extend(("--ro-bind",path,path))
    args.extend(("--ro-bind",str(work),"/task","--chdir","/task","--",python,"-I",program))
    return args

def configure_pool(root):
    pool=root/"biome-rental-cpu"
    try:
        pool.mkdir(exist_ok=True)
        for name,val in (("cpu.weight",1),("memory.oom.group",1),("memory.swap.max",0)):
            write(pool/name,val)
        if not {"cpu","memory","pids"}.issubset(set(read(pool/"cgroup.subtree_control").split())):
            write(pool/"cgroup.subtree_control","+cpu +memory +pids")
    except OSError as exc:raise Unavailable("Rental cannot enforce child limits") from exc
    return pool

def apply_budget(pool,limits):
    if limits["cpu"]<=0 or limits["memory"]<=0 or limits["pressure"]:return False
    if int(read(pool/"memory.current"))>limits["memory"]:return False
    period=100000
    # Kernel minimum quota is 1000us; sub-minimum capacity remains pending.
    quota=int(limits["cpu"]*period)
    if quota<1000:return False
    write(pool/"cpu.max",f"{quota} {period}")
    write(pool/"memory.max",limits["memory"])
    write(pool/"memory.high",limits["memory"])
    return True

def kill_group(group,proc=None):
    try:write(group/"cgroup.kill",1)
    except OSError:
        # Never claim quiescence if a descendant escaped the enforceable group.
        if proc and proc.poll() is None:proc.kill()
        raise Unavailable("Cannot prove auxiliary process-group termination")
    if proc:proc.wait(timeout=10)
    if read(group/"cgroup.procs"):raise Unavailable("Auxiliary group not quiescent")

def lock(path):
    h=open(path,"a+");fcntl.flock(h,fcntl.LOCK_EX);return h

def marker_path(lease):
    marker=pathlib.Path("/tmp")/("biome-aux-"+hashlib.sha256(lease.encode()).hexdigest())
    marker.mkdir(mode=0o700,exist_ok=True)
    return marker

def epoch(marker):
    path=marker/"epoch"
    return int(path.read_text()) if path.exists() else 0

def advance_epoch(marker):
    value=epoch(marker)+1
    p=marker/"epoch.tmp";p.write_text(str(value));os.replace(p,marker/"epoch")
    (marker/"preempt").touch(mode=0o600)
    return value

def local_result(marker,attempt,generation,value):
    digest=hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
    record={"operation":attempt,"epoch":generation,"result_digest":digest}
    path=marker/("candidate-"+hashlib.sha256(attempt.encode()).hexdigest()+".json")
    with lock(marker/"admission.lock"):
        if epoch(marker)!=generation or (marker/"preempt").exists():
            return {"outcome":"preempted","reason":"primary_demand","quiescent":True}
        if path.exists() and json.loads(path.read_text())!=record:raise ValueError("Conflicting local attempt result")
        tmp=path.with_suffix(".tmp");tmp.write_text(json.dumps(record));os.replace(tmp,path)
    return {"outcome":"succeeded","result":value,"quiescent":True,"epoch":generation}

def commit_result(marker,request):
    attempt=request["operation"];digest=request["result_digest"];generation=request["epoch"]
    if type(generation) is not int or len(digest)!=64 or any(x not in "0123456789abcdef" for x in digest):raise ValueError("Exact attempt result identity required")
    path=marker/("result-"+hashlib.sha256(attempt.encode()).hexdigest()+".json")
    record={"operation":attempt,"epoch":generation,"result_digest":digest}
    with lock(marker/"admission.lock"):
        if path.exists():
            if json.loads(path.read_text())!=record:raise ValueError("Conflicting attempt result")
            return {"outcome":"committed",**record}
        if epoch(marker)!=generation or (marker/"preempt").exists():
            return {"outcome":"preempted","quiescent":True}
        candidate=marker/("candidate-"+hashlib.sha256(attempt.encode()).hexdigest()+".json")
        if not candidate.is_file() or json.loads(candidate.read_text())!=record:
            raise ValueError("No exact attempt-local result receipt")
        tmp=path.with_suffix(".tmp");tmp.write_text(json.dumps(record));os.replace(tmp,path)
        return {"outcome":"committed",**record}

def run(request):
    operation=request["operation"];lease=request["lease"];marker=marker_path(lease)
    root=cgroup_root();pool=configure_pool(root)
    cpus=cpu_capacity(root)
    before,events=sample(root,pool);time.sleep(.25);after,current=sample(root,pool)
    reserve=int(request.get("primary_reserve_bytes",0))
    limits=budget(before,after,cpus,reserve)
    memory=int(request["memory_bytes"]);pids=int(request["pids"]);output_bytes=int(request["output_bytes"])
    if memory<=0 or pids<=0 or output_bytes<=0 or memory>limits["memory"]:return {"outcome":"preempted","reason":"no_measured_headroom","quiescent":True}
    name=hashlib.sha256(operation.encode()).hexdigest()
    group=pool/name
    with lock(marker/"admission.lock"):
        if (marker/"preempt").exists():return {"outcome":"preempted","reason":"primary_preempted","quiescent":True}
        generation=epoch(marker)
        if not apply_budget(pool,limits):return {"outcome":"preempted","reason":"no_measured_headroom","quiescent":True}
        # Existing requested resident memory is a commitment, not just its
        # instantaneous use. Aggregate admission accounts every active job.
        commitments=sum(x[1]["memory"] for x in portable_receipts(marker))
        for sibling in pool.iterdir():
            if sibling.is_dir():
                try:commitments+=number(sibling/"memory.max")
                except (OSError,Unavailable):raise Unavailable("Unreconciled auxiliary group")
        if commitments+memory>limits["memory"]:return {"outcome":"preempted","reason":"memory_reserved","quiescent":True}
        try:group.mkdir()
        except FileExistsError:raise Unavailable("Existing operation requires reconciliation")
        write(group/"memory.max",memory);write(group/"memory.swap.max",0);write(group/"memory.oom.group",1)
        write(group/"pids.max",pids)
        if not (group/"cgroup.kill").exists():
            group.rmdir();raise Unavailable("Kernel cannot atomically terminate auxiliary descendants")
    proc=None
    try:
        with tempfile.TemporaryDirectory(prefix="biome-cpu-task-") as directory:
            work=pathlib.Path(directory); program=request["program"]
            if hashlib.sha256(program.encode()).hexdigest()!=request["program_sha256"]:raise ValueError("Program digest mismatch")
            (work/"program.py").write_text(program)
            (work/"input.json").write_text(json.dumps(request["input"],allow_nan=False))
            # The child joins the dedicated cgroup before any sandbox or payload
            # code can execute. GPU devices and private host paths are absent.
            def enter():
                write(group/"cgroup.procs",os.getpid())
                write("/proc/self/oom_score_adj",1000)
                os.nice(19)
                resource.setrlimit(resource.RLIMIT_FSIZE,(output_bytes,output_bytes))
            os.environ["BIOME_AUX_THREADS"]=str(max(1,math.ceil(limits["cpu"])))
            argv=sandbox_argv(work)
            with open(work/"stdout","wb") as stdout,open(work/"stderr","wb") as stderr:
                proc=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=stdout,stderr=stderr,preexec_fn=enter)
                previous=after
                while proc.poll() is None:
                    time.sleep(.25)
                    now,latest=sample(root,pool)
                    pressure=any(latest.get(k,0)>current.get(k,0) for k in ("high","oom","oom_kill","max"))
                    now=Sample(**{**now.__dict__,"pressure":pressure})
                    limits=budget(previous,now,cpus,reserve)
                    with lock(marker/"admission.lock"):
                        if time.time()>=request["deadline"] or epoch(marker)!=generation or (marker/"preempt").exists() or limits["memory"]<int(read(pool/"memory.current")) or not apply_budget(pool,limits):
                            kill_group(group,proc)
                            return {"outcome":"preempted","reason":"primary_demand","quiescent":True}
                    previous,current=now,latest
            # Output is pure JSON; intermediate files have no durable effect.
            kill_group(group)
            if epoch(marker)!=generation or (marker/"preempt").exists() or time.time()>=request["deadline"]:
                return {"outcome":"preempted","reason":"primary_demand","quiescent":True}
            if proc.returncode:return {"outcome":"failed","reason":"payload_exit","exit_code":proc.returncode,"quiescent":True}
            result=json.loads((work/"stdout").read_text())
            return local_result(marker,operation,generation,result)
    finally:
        if group.exists():
            try:kill_group(group,proc);group.rmdir()
            except Exception:pass


# Portable fallback for rentals that expose readable resource accounting but
# cannot delegate cgroups or run a host namespace sandbox. A WebAssembly module
# receives only JSON bytes through its own linear memory. No imports (not even
# WASI) means no host filesystem, GPU, network, process creation or system calls.
WASM_CHILD=r'''
import base64,json,sys
import wasmtime
q=json.load(sys.stdin)
config=wasmtime.Config()
if not all(hasattr(type(config),name) for name in ("wasm_threads","parallel_compilation","memory_reservation","memory_guard_size","memory_reservation_for_growth")):raise RuntimeError("Portable memory controls unavailable")
config.wasm_threads=False
config.parallel_compilation=False
# Bound virtual address space as well as linear memory. Unsupported versions
# fail closed rather than silently dropping the process memory ceiling.
config.memory_reservation=0
config.memory_guard_size=0
config.memory_reservation_for_growth=0
engine=wasmtime.Engine(config)
module=wasmtime.Module(engine,base64.b64decode(q["program"],validate=True))
if module.imports:raise ValueError("Portable CPU module must have no host imports")
store=wasmtime.Store(engine)
store.set_limits(memory_size=q["memory_bytes"],instances=1,memories=1)
instance=wasmtime.Instance(store,module,[])
exports=instance.exports(store)
memory=exports["memory"];allocate=exports["allocate"];run=exports["run"]
data=json.dumps(q["input"],separators=(",",":"),allow_nan=False).encode()
ptr=allocate(store,len(data))
if not isinstance(ptr,int) or ptr<0 or ptr+len(data)>memory.data_len(store):raise ValueError("Invalid input memory range")
memory.write(store,data,ptr)
packed=run(store,ptr,len(data))
if not isinstance(packed,int):raise ValueError("Invalid portable result pointer")
packed &= (1<<64)-1
start=packed>>32;size=packed&0xffffffff
if size>q["output_bytes"] or start+size>memory.data_len(store):raise ValueError("Result range exceeds declaration")
encoded=json.dumps(json.loads(bytes(memory.read(store,start,start+size))),allow_nan=False,separators=(",",":")).encode()
if len(encoded)>q["output_bytes"]:raise ValueError("Serialized result exceeds declaration")
sys.stdout.buffer.write(encoded)
'''

def proc_state(pid):
    try:
        fields=read("/proc/"+str(pid)+"/stat").rsplit(")",1)[1].split()
        return dict(start=fields[19],cpu=(int(fields[11])+int(fields[12]))/os.sysconf("SC_CLK_TCK"),
                    rss=int(fields[21])*os.sysconf("SC_PAGE_SIZE"),threads=int(fields[17]))
    except (OSError,ValueError,IndexError):return None

def portable_receipts(marker):
    # Older single-PID supervisors must never SIGKILL a Room subreaper.
    # Their shared preemption epoch still retires the whole tree.
    for path in (*marker.glob("portable-*.json"), *marker.glob("room-tree-*.json")):
        try:
            row=json.loads(path.read_text());state=proc_state(row["pid"])
            if state and state["start"]==row["start"]:yield path,row,state
            elif row.get("kind")=="room-process-tree" and path.exists():
                raise Unavailable("Room supervisor exited without descendant teardown")
            elif state is None or state["start"]!=row["start"]:path.unlink(missing_ok=True)
        except FileNotFoundError:continue  # A concurrently retired worker removed its own receipt.
        except (OSError,ValueError,KeyError):raise Unavailable("Unreconciled portable CPU receipt")

def portable_sample(root,marker):
    active=list(portable_receipts(marker))
    return Sample(stats(root/"cpu.stat")["usage_usec"]/1e6,sum(x[2]["cpu"] for x in active),time.monotonic(),
             int(read(root/"memory.current")),sum(x[2]["rss"] for x in active),number(root/"memory.max")),active,stats(root/"memory.events")

def portable_kill(row):
    state=proc_state(row["pid"])
    if not state or state["start"]!=row["start"]:return True
    # Exact process identity, never a broad process-name kill. WASM modules
    # cannot fork because there are no host imports.
    if not hasattr(os,"pidfd_open") or not hasattr(signal,"pidfd_send_signal"):
        raise Unavailable("Kernel cannot fence portable process identity")
    try:fd=os.pidfd_open(row["pid"])
    except ProcessLookupError:return True
    try:
        current=proc_state(row["pid"])
        if not current or current["start"]!=row["start"]:return True
        # A portable module has no process-creation imports. pidfd targets the
        # exact process even if its numeric PID is subsequently reused.
        signal.pidfd_send_signal(fd,signal.SIGKILL)
    except ProcessLookupError:return True
    finally:os.close(fd)
    for _ in range(40):
        state=proc_state(row["pid"])
        if not state or state["start"]!=row["start"]:return True
        # A zombie is terminated; its supervising parent reaps it.
        try:
            if read("/proc/"+str(row["pid"])+"/stat").rsplit(")",1)[1].split()[0]=="Z":return True
        except OSError:return True
        time.sleep(.05)
    return False

def kill_receipt(path,row):
    # A browser creates grandchildren and separate sessions. Killing its
    # subreaper first would orphan them and falsely certify quiescence.
    if row.get("kind")!="room-process-tree":return portable_kill(row)
    if not path.exists():return True
    try:
        fd=os.pidfd_open(row["pid"])
        try:
            state=proc_state(row["pid"])
            if not state or state["start"]!=row["start"]:return not path.exists()
            signal.pidfd_send_signal(fd,signal.SIGTERM)
        finally:os.close(fd)
    except ProcessLookupError:return not path.exists()
    until=time.monotonic()+8
    while path.exists() and time.monotonic()<until:time.sleep(.02)
    return not path.exists()

def portable_probe(root,marker):
    import importlib.util,importlib.metadata
    if importlib.util.find_spec("wasmtime") is None:raise Unavailable("Portable Wasmtime runtime not installed")
    if importlib.metadata.version("wasmtime")!="51.0.0":raise Unavailable("Portable runtime version not qualified")
    if not hasattr(os,"pidfd_open") or not hasattr(signal,"pidfd_send_signal"):raise Unavailable("Portable process identity fencing unavailable")
    # Verify the actual host API, not just package presence.
    check="import wasmtime; c=wasmtime.Config(); assert all(hasattr(type(c),n) for n in ('wasm_threads','parallel_compilation','memory_reservation','memory_guard_size','memory_reservation_for_growth')); c.wasm_threads=False; c.parallel_compilation=False; c.memory_reservation=0; c.memory_guard_size=0; c.memory_reservation_for_growth=0; e=wasmtime.Engine(c); s=wasmtime.Store(e); s.set_limits(memory_size=65536,instances=1,memories=1)"
    result=subprocess.run([sys.executable,"-B","-c",check],capture_output=True,timeout=10)
    if result.returncode:raise Unavailable("Portable runtime resource controls did not qualify")
    before,_,_=portable_sample(root,marker);time.sleep(.25);after,_,_=portable_sample(root,marker)
    return budget(before,after,cpu_capacity(root)),["wasm"]

def run_portable(request):
    root=cgroup_root(False);marker=marker_path(request["lease"])
    if hashlib.sha256(request["program"].encode()).hexdigest()!=request["program_sha256"]:raise ValueError("Program digest mismatch")
    limits,_=portable_probe(root,marker)
    memory=int(request["memory_bytes"]);output=int(request["output_bytes"])
    operation=request["operation"];path=marker/("portable-"+hashlib.sha256(operation.encode()).hexdigest()+".json")
    with tempfile.TemporaryDirectory(prefix="biome-portable-cpu-") as directory:
        work=pathlib.Path(directory)
        with open(work/"stdout","wb") as stdout,open(work/"stderr","wb") as stderr:
            with lock(marker/"admission.lock"):
                if (marker/"preempt").exists():return {"outcome":"preempted","reason":"primary_preempted","quiescent":True}
                generation=epoch(marker)
                if path.exists():
                    # An original attempt must be cancelled/reconciled first.
                    raise Unavailable("Existing portable operation requires reconciliation")
                active=list(portable_receipts(marker))
                committed=sum(x[1]["memory"] for x in active)
                native=root/"biome-rental-cpu"
                if native.exists():
                    committed+=sum(number(x/"memory.max") for x in native.iterdir() if x.is_dir())
                reserve=int(request.get("primary_reserve_bytes",0))
                if limits["cpu"]<=0 or memory+committed>max(0,limits["memory"]-max(0,reserve-limits["primary_memory"])):
                    return {"outcome":"preempted","reason":"no_measured_headroom","quiescent":True}
                def enter():
                    os.nice(19);write("/proc/self/oom_score_adj",1000)
                    resource.setrlimit(resource.RLIMIT_AS,(memory,memory))
                    resource.setrlimit(resource.RLIMIT_NPROC,(request["pids"],request["pids"]))
                proc=subprocess.Popen([sys.executable,"-B","-c",WASM_CHILD],stdin=subprocess.PIPE,
                    stdout=stdout,stderr=subprocess.DEVNULL,start_new_session=True,preexec_fn=enter)
                state=proc_state(proc.pid)
                if not state:proc.kill();proc.wait();raise Unavailable("Portable process identity unavailable")
                row=dict(pid=proc.pid,start=state["start"],memory=memory)
                temporary=path.with_suffix(".tmp")
                temporary.write_text(json.dumps(row));os.replace(temporary,path)
                # No caller module starts before its exact attempt receipt.
                proc.stdin.write(json.dumps(request,allow_nan=False).encode());proc.stdin.close()
            try:
                before,_,events=portable_sample(root,marker)
                share=1.
                while proc.poll() is None:
                    time.sleep(.25*share)
                    if share<1 and proc.poll() is None:
                        os.killpg(proc.pid,signal.SIGSTOP)
                        time.sleep(.25*(1-share))
                        if proc.poll() is None:os.killpg(proc.pid,signal.SIGCONT)
                    after,active,latest=portable_sample(root,marker)
                    pressure=any(latest.get(k,0)>events.get(k,0) for k in ("high","max","oom","oom_kill"))
                    after=Sample(**{**after.__dict__,"pressure":pressure})
                    limits=budget(before,after,cpu_capacity(root),reserve)
                    commitments=sum(x[1]["memory"] for x in active)
                    threads=proc_state(proc.pid)
                    if epoch(marker)!=generation or (marker/"preempt").exists() or time.time()>=request["deadline"] or pressure or limits["cpu"]<=0 or commitments>limits["memory"] or (threads and threads["threads"]>request["pids"]):
                        if not portable_kill(row):raise Unavailable("Portable process termination unconfirmed")
                        proc.wait(timeout=5)
                        return {"outcome":"preempted","reason":"primary_demand","quiescent":True}
                    # One portable module is single-threaded; divide the actual
                    # measured CPU target across active modules. Low nice weight
                    # gives the primary immediate scheduler precedence.
                    share=min(1.,limits["cpu"]/max(1,len(active)))
                    before,events=after,latest
                if epoch(marker)!=generation or (marker/"preempt").exists() or time.time()>=request["deadline"]:
                    return {"outcome":"preempted","reason":"primary_demand","quiescent":True}
                if proc.returncode:return {"outcome":"failed","reason":"portable_runtime_exit","exit_code":proc.returncode,"quiescent":True}
                return local_result(marker,operation,generation,json.loads((work/"stdout").read_text()))
            finally:
                if proc.poll() is None:
                    if not portable_kill(row):raise Unavailable("Portable process termination unconfirmed")
                    proc.wait(timeout=5)
                path.unlink(missing_ok=True)

def control(request):
    mode=request.get("mode","run")
    if mode=="run":
        return run_portable(request) if request.get("runtime")=="wasm" else run(request)
    marker=marker_path(request["lease"])
    control_started=time.monotonic();terminated=0
    if mode=="result-commit":return commit_result(marker,request)
    if mode in ("preempt","resume","cancel"):
        root=cgroup_root(False);pool=root/"biome-rental-cpu"
        if mode=="preempt":
            with lock(marker/"admission.lock"):
                advance_epoch(marker)
                for path,row,state in portable_receipts(marker):
                    if not kill_receipt(path,row):raise Unavailable("Portable CPU termination unconfirmed")
                    terminated+=1
        if mode=="cancel":
            suffix=hashlib.sha256(request["operation"].encode()).hexdigest()+".json"
            with lock(marker/"admission.lock"):
                for prefix in ("portable-","room-tree-"):
                    path=marker/(prefix+suffix)
                    if path.exists():
                        row=json.loads(path.read_text())
                        if not kill_receipt(path,row):raise Unavailable("Portable CPU termination unconfirmed")
        if mode=="resume":
            with lock(marker/"admission.lock"):(marker/"preempt").unlink(missing_ok=True)
            return {"outcome":"ready"}
        if not pool.exists():return {"outcome":mode+"ed","quiescent":True,"terminated":terminated,"seconds":time.monotonic()-control_started}
    elif mode=="measure":
        root=cgroup_root(False);pool=root/"biome-rental-cpu"
        runtimes=request.get("runtimes",[])
        if "python" in runtimes and pool.exists():
            before,_=sample(root,pool);time.sleep(.25);after,_=sample(root,pool)
        elif "wasm" in runtimes:
            before,_,_=portable_sample(root,marker);time.sleep(.25);after,_,_=portable_sample(root,marker)
        else:raise Unavailable("No previously qualified CPU runtime")
        limits=budget(before,after,cpu_capacity(root),int(request.get("primary_reserve_bytes",0)))
        return {"outcome":"ready",**limits,"runtimes":runtimes}
    elif mode=="probe":
        native=None;portable=None
        try:
            root=cgroup_root();pool=configure_pool(root)
            native=True
        except (Unavailable,OSError):pass
        try:portable=portable_probe(cgroup_root(False),marker)
        except (Unavailable,OSError,ValueError,subprocess.SubprocessError):pass
        if not native:
            if portable:return {"outcome":"ready",**portable[0],"runtimes":portable[1]}
            raise Unavailable("No enforceable native namespace or portable WASM runtime")
        # Prove real sandbox startup and absence of GPU device nodes; do not
        # execute any caller program just to advertise capacity.
        with tempfile.TemporaryDirectory(prefix="biome-cpu-probe-") as d:
            work=pathlib.Path(d)
            (work/"program.py").write_text("import os,json;print(json.dumps({'gpu':any(x.startswith(('nvidia','dri')) for x in os.listdir('/dev'))}))")
            try:
                q=subprocess.run(sandbox_argv(work),capture_output=True,text=True,timeout=10)
                if q.returncode or json.loads(q.stdout).get("gpu") is not False:raise Unavailable("GPU-isolating sandbox did not qualify")
            except (Unavailable,OSError,ValueError,subprocess.SubprocessError):
                if portable:return {"outcome":"ready",**portable[0],"runtimes":portable[1]}
                raise
        before,_=sample(root,pool);time.sleep(.25);after,_=sample(root,pool)
        limits=budget(before,after,cpu_capacity(root),int(request.get("primary_reserve_bytes",0)))
        return {"outcome":"ready",**limits,"runtimes":["python"]+(portable[1] if portable else [])}
    if mode=="preempt":
        # Every auxiliary descendant is stopped before returning to a primary
        # caller that explicitly demands immediate resource priority.
        with lock(marker/"admission.lock"):
            for child in pool.iterdir():
                if child.is_dir():kill_group(child);terminated+=1
        return {"outcome":"preempted","quiescent":True,"terminated":terminated,"seconds":time.monotonic()-control_started}
    if mode=="resume":
        (marker/"preempt").unlink(missing_ok=True)
        return {"outcome":"ready"}
    if mode=="cancel":
        group=pool/hashlib.sha256(request["operation"].encode()).hexdigest()
        with lock(marker/"admission.lock"):
            if group.exists():
                kill_group(group)
                try:group.rmdir()
                except OSError:pass
        return {"outcome":"cancelled","quiescent":True}
    raise ValueError("Unknown auxiliary operation")

def main():
    import sys
    try:print(json.dumps(control(json.load(sys.stdin)),allow_nan=False))
    except (Unavailable,OSError,ValueError,subprocess.SubprocessError) as exc:
        print(json.dumps({"outcome":"unavailable","reason":type(exc).__name__+": "+str(exc)[:200]}))
if __name__=="__main__":main()
