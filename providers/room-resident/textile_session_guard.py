"""Fixed trusted data-plane child, using the ordinary rental CPU fence.

No caller program or shell text is executed. A verified deployment bundle
contains this adapter and the exact solver. The JS runtime is separately
pinned. Arbitrary capability jobs continue using the existing WASM sandbox.
"""
import hashlib,json,math,os,pathlib,re,resource,signal,stat,subprocess,sys,threading,time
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
    return root,manifest

# The optional CUDA helper is a second trusted process, never a Node child.
# No helper, driver setting, executable path or resource limit is supplied
# in renderer packets. A CPU-only catalog never opens a GPU or probes it.
CUDA_SOURCE="native/textile_gpu/candidates.cpp"
SOLVER_SOURCE="native/textile_gpu/solver.cpp"
SOLVER_PROTOCOL="variational-v2"
CUDA_FAILURES=(OSError,ValueError,RuntimeError,KeyError,TypeError,OverflowError,subprocess.SubprocessError)

def cuda_release(manifest,mem,lease=None):
    candidate=manifest.get("cuda")
    if not isinstance(candidate,dict):return None
    try:
        q=candidate["qualification"]
        protocol=candidate.get("protocol","candidates-v1")
        check(protocol in ("candidates-v1",SOLVER_PROTOCOL) and
              protocol==q.get("protocol","candidates-v1"),"Mismatched CUDA protocol")
        variational=protocol==SOLVER_PROTOCOL
        source=SOLVER_SOURCE if variational else CUDA_SOURCE
        if variational:
            # A BVH benchmark, portable replay or fallback cannot qualify the
            # nonlinear worker. The owner signs measurements for this exact
            # source closure, driver and physical workload.
            check(all(name in manifest["files"] for name in (
                "textile_session_worker.mjs","web/textile_device_solver.js",
                "web/textile_shell.js","web/textile_physics.js",
                "web/room_fabric.js","web/textile_contact.js","web/textile_attachment_geometry.js","web/textile_kinematic_surface.js",
                "native/textile_gpu/ordered_contact.hpp", "native/textile_gpu/kinematic_contact.hpp","native/textile_gpu/capsule_parallel.hpp","native/textile_gpu/ordered_parallel.hpp","native/textile_gpu/skin_parallel.hpp","native/textile_gpu/energy_parallel.hpp", "native/textile_gpu/skin_contact.hpp", "native/textile_gpu/coupled_contact.hpp", "native/textile_gpu/coupled_worker.hpp","native/textile_gpu/fine_history.hpp","native/textile_gpu/legacy_shell.hpp","native/textile_gpu/rigid_scene.hpp","native/textile_gpu/outer_interval.hpp","native/textile_gpu/outer_contact.hpp","native/textile_gpu/skin_interval.hpp","native/textile_gpu/occupancy_contact.hpp","web/textile_occupancy.js")) and
                q["gpu_uuid"]==candidate["gpu_uuid"] and
                q["driver_version"]==candidate["driver_version"] and
                q["device"]=="cuda" and q["precision"]=="binary64" and
                isinstance(q["workload"],str) and q["workload"].strip() and
                re.fullmatch(r"[a-f0-9]{64}",q["asset_sha256"]) and
                q["accepted_work_exact"] is True and q["contact_receipts_exact"] is True and
                q["history_exact"] is True and
                type(q["fallbacks"]) is int and q["fallbacks"]==0 and
                type(q["device_intervals"]) is int and q["device_intervals"]>0 and
                "address_limit_bytes" in candidate and "host_reserve_bytes" in candidate,
                "Missing resident-solver qualification")
            # A CPU match alone can reproduce an invalid state. Compare
            # identical accepted time and require independent clearance and
            # dense-surface checks at every committed device boundary.
            check(type(q["reference_seconds"]) in (int,float) and
                  q["reference_seconds"]==q["accepted_seconds"] and
                  type(q["verified_intervals"]) is int and
                  q["verified_intervals"]==q["device_intervals"] and
                  all(type(q[field]) is int and q[field]==0 for field in (
                    "signed_deficits","swept_failures","dense_mismatches",
                    "material_address_mismatches","tactile_mismatches")),
                  "Incomplete or invalid physical boundary comparison")
        for field in ("sha256","kernel","source_sha256"):
            check(re.fullmatch(r"[0-9a-f]{64}",candidate[field]),"Invalid CUDA digest")
        kernel=hashlib.sha256(json.dumps(manifest["files"],sort_keys=True,separators=(",",":")).encode()).hexdigest()
        check(candidate["kernel"]==manifest["kernel"]==q["kernel"]==kernel and
              candidate["sha256"]==q["sha256"] and
              candidate["source_sha256"]==manifest["files"][source] and
              "textile_gpu.mjs" in manifest["files"],"CUDA qualification identity differs")
        for field in ("accepted_seconds","cpu_wall_ms","cuda_wall_ms"):
            value=q[field]
            check(type(value) in (float,int) and math.isfinite(value) and value>0,"Invalid measurement")
        # Virtual CUDA mappings are not committed host memory. Legacy
        # catalogs retain their original address-space ceiling. A separately
        # qualified helper declares a bounded virtual limit and a measured
        # host RSS reservation; the session's combined physical ceiling is
        # unchanged and VRAM is guarded independently.
        address=candidate.get("address_limit_bytes",mem)
        resident=candidate.get("host_reserve_bytes",candidate["buffer_bytes"])
        check(type(address) is int and type(resident) is int and
              0<resident<=mem and type(q["virtual_bytes"]) is int and
              0<q["virtual_bytes"]<=address and address<=2**47,
              "GPU helper exceeds qualified address or host budget")
        if "address_limit_bytes" in candidate or "host_reserve_bytes" in candidate:
            check(type(q.get("rss_bytes")) is int and 0<q["rss_bytes"]<=resident and
                  resident>=candidate["buffer_bytes"] and
                  type(q.get("vram_bytes")) is int and 0<q["vram_bytes"]<=candidate["vram_bytes"],
                  "GPU helper physical qualification differs")
        check(q["ordered_exact"] is True and q["cuda_wall_ms"]<q["cpu_wall_ms"],
              "No qualified same-physics wall-time benefit")
        check(re.fullmatch(r"GPU-[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}",candidate["gpu_uuid"]) and
              re.fullmatch(r"[0-9]+(?:\.[0-9]+)+",candidate["driver_version"]),"Invalid CUDA device identity")
        check(all(type(candidate[f]) is int and candidate[f]>0 for f in ("vram_bytes","reserve_bytes","buffer_bytes"))
              and candidate["buffer_bytes"]<=min(mem,candidate["vram_bytes"])
              and (variational or candidate["buffer_bytes"]<=64*1024**2),
              "Invalid CUDA budget")
        if "shared_primary" in candidate:
            # The owner may pin ONE known idle process in a qualified
            # catalog. Never discover a primary by accepting whatever GPU
            # task happens to be present. A reboot retires the binding.
            primary=candidate["shared_primary"]
            check(variational and isinstance(primary,dict) and primary==q["shared_primary"] and
                  isinstance(lease,str) and lease and
                  primary["lease_sha256"]==hashlib.sha256(lease.encode()).hexdigest() and
                  primary["boot_id"]==fence.read("/proc/sys/kernel/random/boot_id") and
                  type(primary["pid"]) is int and primary["pid"]>0 and
                  isinstance(primary["start"],str) and re.fullmatch("[0-9]+",primary["start"]) and
                  type(primary["vram_bytes"]) is int and primary["vram_bytes"]>0,
                  "Invalid primary process binding")
            for name in ("primary_alone_p95_ms","primary_shared_p95_ms"):
                check(type(q[name]) in (int,float) and math.isfinite(q[name]) and q[name]>0,
                      "Unmeasured primary interference")
            check(q["primary_shared_p95_ms"]<=q["primary_alone_p95_ms"],"Primary latency regressed")
            state=fence.proc_state(primary["pid"])
            check(state and state["start"]==primary["start"],"Primary process changed")
            # Cache the idle CPU counters in this session only. Any new
            # primary CPU work retires the GPU, even without VRAM growth.
            return dict(candidate,_idle_cpu=state["cpu"])
        return candidate
    except CUDA_FAILURES:return None

def gpu_idle(spec,pid=None):
    """Fail closed on unidentifiable or occupied devices, even on a warm lease."""
    def read(fields):
        raw=subprocess.check_output(["/usr/bin/nvidia-smi","--id="+spec["gpu_uuid"],
            "--query-"+fields,"--format=csv,noheader,nounits"],timeout=.75,stderr=subprocess.DEVNULL,
            env={"PATH":"/usr/bin:/bin","LC_ALL":"C"},text=True)
        return [line.strip() for line in raw.splitlines() if line.strip()]
    try:
        info,=read("gpu=uuid,driver_version,memory.free,utilization.gpu")
        uuid,driver,free,util=(s.strip() for s in info.split(","))
        if uuid!=spec["gpu_uuid"] or driver!=spec["driver_version"] or not 0<=int(util)<=100:return False
        apps={}
        for app in read("compute-apps=pid,used_memory"):
            owner,used=(int(x) for x in app.split(","))
            if owner<=0 or owner in apps or used<0:return False
            apps[owner]=used*1024**2
        primary=spec.get("shared_primary")
        if primary is not None:
            p=primary["pid"]
            if p==pid or apps.pop(p,None)!=primary["vram_bytes"]:return False
            state=fence.proc_state(p)
            if not state or state["start"]!=primary["start"] or state["cpu"]!=spec["_idle_cpu"]:
                return False
        # A different PID, invisible helper or unaccounted utilization
        # never gains permission through an apparent free-memory surplus.
        if (apps and set(apps)!={pid}) or (not apps and int(util)!=0):return False
        own=apps.get(pid,0)
        return (own<=spec["vram_bytes"] and
                int(free)*1024**2>=spec["reserve_bytes"]+spec["vram_bytes"]-own)
    except CUDA_FAILURES:return False

class CudaChild:
    def __init__(self,spec,marker,operation):
        self.spec=spec
        self.proc=self.row=None
        self.closed=False
        self.lock=threading.Lock()
        key=hashlib.sha256((operation+"/cuda").encode()).hexdigest()
        self.receipt=marker/("portable-"+key+".json")

    def start(self,enter,root,*,installation=None,diagnostic_stderr=None):
        # Resolve only beneath the separate trusted installation. Hash the
        # very descriptor passed to exec, preventing a path swap after check.
        spec=self.spec
        check(not self.receipt.exists(),"Prior accelerator is unreconciled")
        directory=os.open((ROOT if installation is None else installation)/"gpu",
                          os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY)
        try:fd=os.open(spec["sha256"],os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW,dir_fd=directory)
        finally:os.close(directory)
        with os.fdopen(fd,"rb") as f:
            mode=os.fstat(fd).st_mode
            check(stat.S_ISREG(mode) and mode&0o111 and not mode&0o022,"Unsafe installed CUDA artifact")
            digest=hashlib.sha256()
            for block in iter(lambda:f.read(1<<20),b""):digest.update(block)
            check(digest.hexdigest()==spec["sha256"],"Installed CUDA helper differs")
            self.proc=subprocess.Popen(["/proc/self/fd/"+str(fd)],pass_fds=(fd,),cwd=root,
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=diagnostic_stderr if diagnostic_stderr is not None else subprocess.DEVNULL,
                start_new_session=True,preexec_fn=enter,bufsize=0,
                env={"PATH":"/usr/bin:/bin","CUDA_VISIBLE_DEVICES":spec["gpu_uuid"],
                     "CUDA_CACHE_DISABLE":"1",**({"TEXTILE_GPU_TRACE":"1","CUDA_LAUNCH_BLOCKING":"1"} if spec.get("trace") is True and diagnostic_stderr is not None else {}),"TEXTILE_GPU_BUFFER_BYTES":str(spec["buffer_bytes"]),
                     **({"TEXTILE_NATIVE_HOST_PROFILE":"1"} if spec.get("host_profile") is True and diagnostic_stderr is not None else {}),
                     **({"TEXTILE_GPU_PROFILE":"1"} if spec.get("profile") is True else {})})
        state=fence.proc_state(self.proc.pid)
        check(state is not None,"Cannot fence CUDA helper")
        self.row=dict(pid=self.proc.pid,start=state["start"],memory=spec.get("host_reserve_bytes",spec["buffer_bytes"]),gpu=spec["gpu_uuid"])
        tmp=self.receipt.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.row))
        os.replace(tmp,self.receipt)
        read,write=self.proc.stdout.fileno(),self.proc.stdin.fileno()
        return {"TEXTILE_GPU_DEVICE":"cuda","TEXTILE_GPU_POLICY":"auto",
                "TEXTILE_GPU_PROTOCOL":spec.get("protocol","candidates-v1"),
                "TEXTILE_GPU_ASSET":spec.get("qualification",{}).get("asset_sha256",""),
                "TEXTILE_GPU_READ_FD":str(read),"TEXTILE_GPU_WRITE_FD":str(write)},(read,write)

    def detach(self):
        # Leave only Node's descriptors open. EOF on eviction must reach
        # the live solver even if the guard is waiting for a batch result.
        if self.proc:
            self.proc.stdin.close()
            self.proc.stdout.close()

    def close(self):
        with self.lock:
            if not self.proc or self.closed:return
            self.detach()
            if self.row is not None:
                check(fence.portable_kill(self.row),"Unresolved accelerator process")
            elif self.proc.poll() is None:self.proc.kill()
            self.proc.wait(timeout=5)
            self.receipt.unlink(missing_ok=True)
            self.closed=True

    def monitor(self,done):
        while not done.wait(.25) and self.proc.poll() is None:
            if not gpu_idle(self.spec,self.proc.pid):
                self.close()
                return

    def account(self,state):
        # Serialize helper retirement with the session monitor. A lost
        # pipe triggers CPU replay without discarding the Node checkpoint.
        with self.lock:
            if self.closed or self.proc.poll() is not None:return
            helper=fence.proc_state(self.proc.pid)
            if not helper and self.proc.poll() is not None:return
            check(helper and helper["start"]==self.row["start"],"CUDA helper identity changed")
            if "host_reserve_bytes" not in self.spec or helper["rss"]<=self.row["memory"]:
                for name in ("threads","rss"):state[name]+=helper[name]
                return
        self.close()

def run(cfg):
    root,manifest=bundle(cfg);mem=int(cfg["memory_bytes"]);pids=int(cfg["pids"]);limit=mem//4
    check(mem>0 and pids>0 and time.time()<float(cfg["deadline"]),"Expired or invalid placement")
    marker=fence.marker_path(cfg["lease"]);cg=fence.cgroup_root(False)
    op=cfg["operation"];receipt=marker/("portable-"+hashlib.sha256(op.encode()).hexdigest()+".json")
    proc=None;row=None;done=threading.Event();gpu=None
    local_physical=cfg.get("local_physical") is True
    spec=cuda_release(manifest,mem,cfg["lease"])
    if spec and not gpu_idle(spec):spec=None
    if local_physical:
        check(spec and spec.get("protocol")==SOLVER_PROTOCOL and
              isinstance(cfg.get("asset_sha256"),str) and re.fullmatch(r"[a-f0-9]{64}",cfg["asset_sha256"]),
              "Exact qualified colocated GPU unavailable")
    def enter_with_address(address):
        os.nice(19)
        fence.write("/proc/self/oom_score_adj",1000)
        resource.setrlimit(resource.RLIMIT_AS,(address,address))
        resource.setrlimit(resource.RLIMIT_NPROC,(pids,pids))
        resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    def enter():enter_with_address(mem)
    def enter_cuda():enter_with_address(spec.get("address_limit_bytes",mem))
    def valid():
        return (not done.is_set() and fence.epoch(marker)==generation and not (marker/"preempt").exists() and
                time.time()<float(cfg["deadline"]) and proc.poll() is None)
    def evict():
        done.set()
        try:
            if gpu:gpu.close()
        finally:fence.portable_kill(row)
    def monitor():
        try:before,_,events=fence.portable_sample(cg,marker)
        except (OSError,ValueError,RuntimeError):
            evict();return
        while not done.wait(.25):
            try:
                after,active,latest=fence.portable_sample(cg,marker)
                limits=fence.budget(before,after,fence.cpu_capacity(cg),int(cfg.get("primary_reserve_bytes",0)))
                pressure=any(latest.get(k,0)>events.get(k,0) for k in ("high","max","oom","oom_kill"))
                state=fence.proc_state(proc.pid)
                if gpu and state:gpu.account(state)
                commitments=sum(x[1]["memory"] for x in active)
                if not valid() or pressure or limits["cpu"]<=0 or commitments>limits["memory"] or not state or state["threads"]>pids or state["rss"]>mem:
                    evict();return
                # Trusted JS solver uses one main thread. Account for its
                # measured process CPU rate too, including runtime threads.
                share=min(1.,limits["cpu"]/max(1,len(active)))
                if share<1:
                    os.killpg(proc.pid,signal.SIGSTOP)
                    done.wait(.25*(1-share))
                    if valid():os.killpg(proc.pid,signal.SIGCONT)
                before,events=after,latest
            except (OSError,ValueError,RuntimeError):
                evict();return
    try:
        with fence.lock(marker/"admission.lock"):
            check(not (marker/"preempt").exists() and not receipt.exists(),"Auxiliary admission fenced")
            generation=fence.epoch(marker)
            before,_,_=fence.portable_sample(cg,marker);time.sleep(.25);after,active,_=fence.portable_sample(cg,marker)
            limits=fence.budget(before,after,fence.cpu_capacity(cg),int(cfg.get("primary_reserve_bytes",0)))
            check(limits["cpu"]>0 and not limits["pressure"] and mem+sum(x[1]["memory"] for x in active)<=limits["memory"],"Measured primary headroom unavailable")
            env={"PATH":"/usr/bin:/bin","UV_THREADPOOL_SIZE":"1","HOME":str(root)}
            fds=()
            if (spec and ("shared_primary" not in spec or gpu_idle(spec))
                    and not any(x[1].get("gpu")==spec["gpu_uuid"] for x in active)
                    and mem+spec.get("host_reserve_bytes",spec["buffer_bytes"])+sum(x[1]["memory"] for x in active)<=limits["memory"]):
                gpu=CudaChild(spec,marker,op)
                try:
                    extra,fds=gpu.start(enter_cuda,root)
                    env.update(extra)
                except CUDA_FAILURES:
                    gpu.close()
                    gpu=None
            if local_physical:
                check(gpu is not None,"Colocated GPU admission unavailable")
                env["TEXTILE_PHYSICAL_LOCAL"]="1"
                env["TEXTILE_GPU_ASSET"]=cfg["asset_sha256"]
            check(time.time()<float(cfg["deadline"]),"Rental expired during placement")
            # The permission model is a seat belt for this fixed audited
            # source, not a sandbox for untrusted JS. No caller code is accepted.
            proc=subprocess.Popen([str(NODE),"--permission","--allow-fs-read="+str(root),
                "--v8-pool-size=1","--max-old-space-size="+str(max(1,mem//(4*1024*1024))),
                str(root/"textile_session_worker.mjs")],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                cwd=root,env=env,pass_fds=fds,start_new_session=True,preexec_fn=enter)
            if gpu:gpu.detach()
            state=fence.proc_state(proc.pid);check(state is not None,"Cannot fence textile child")
            row=dict(pid=proc.pid,start=state["start"],memory=mem)
            tmp=receipt.with_suffix(".tmp");tmp.write_text(json.dumps(row));os.replace(tmp,receipt)
        thread=threading.Thread(target=monitor,daemon=True);thread.start()
        if gpu:threading.Thread(target=gpu.monitor,args=(done,),daemon=True).start()
        while valid():
            line=sys.stdin.buffer.readline(limit+1)
            if not line:break
            check(len(line)<=limit and line.endswith(b"\n"),"Declared frame allocation exceeded")
            q=json.loads(line)
            allowed=("init","view","propose","commit","reject-local") if local_physical else ("warm","init","view","batch","batchCommit")
            check(q.get("kind") in allowed and q.get("kernel")==cfg["kernel"],"Untrusted session operation")
            if local_physical:
                check(q.get("assetHash")==cfg["asset_sha256"],"Colocated physical asset differs")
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
        try:
            if gpu:gpu.close()
        finally:
            if proc is not None:
                if row is not None:check(fence.portable_kill(row),"Unresolved textile child")
                elif proc.poll() is None:proc.kill()
                proc.wait(timeout=5)
                for pipe in (proc.stdin,proc.stdout):
                    try:pipe.close()
                    except BrokenPipeError:pass
                receipt.unlink(missing_ok=True)
if __name__=="__main__":
    try:run(json.loads(sys.argv[1]))
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as e:
        print(json.dumps({"kind":"error","reason":str(e)[:240]}),flush=True)
