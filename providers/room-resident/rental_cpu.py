"""Native BiomeRTE CPU-only capability backed by already active rental leases.

No auxiliary request can rent, extend, start, or fund an instance. The controller
owns the action and result; the Mac adapter owns recoverable placement attempts.
"""
from __future__ import annotations
import argparse, fcntl, hashlib, json, os, pathlib, shlex, socket, subprocess, sys, time, uuid
from dataclasses import dataclass
import vast_compute as vast

CONTRACT="host.rental.cpu.run:1"
SOURCE=pathlib.Path(__file__).with_name("rental_cpu_sandbox.py")
def canonical(x):return json.dumps(x,sort_keys=True,separators=(",",":"),allow_nan=False)
def identity(x):return hashlib.sha256(canonical(x).encode()).hexdigest()

def definition():
    return dict(name=CONTRACT.rsplit(":",1)[0],version=1,
        description="Execute a pure CPU Python job in measured spare capacity of an existing GPU rental; primary work may evict and restart it.",
        inputs={"program":"str","program_sha256":"str","input":"obj","memory_bytes":"int","pids":"int","output_bytes":"int","runtime":"str?"},
        outputs={"outcome":"str","result":"obj","evidence":"obj"})

def validate_inputs(inputs):
    if set(inputs)-set(definition()["inputs"]) or set(definition()["inputs"])-{"runtime"}-set(inputs):raise ValueError("Exact CPU task definition required")
    if inputs.get("runtime","python") not in ("python","wasm"):raise ValueError("Unknown portable CPU runtime")
    if not isinstance(inputs["program"],str) or hashlib.sha256(inputs["program"].encode()).hexdigest()!=inputs["program_sha256"]:raise ValueError("Program digest mismatch")
    if not isinstance(inputs["input"],dict):raise ValueError("Input must be a JSON object")
    canonical(inputs)
    for k in ("memory_bytes","pids","output_bytes"):
        if type(inputs[k]) is not int or inputs[k]<=0:raise ValueError("Positive declared "+k+" required")
    return inputs

@dataclass(frozen=True)
class Host:
    receipt:pathlib.Path
    row:dict
    instance:dict
    @property
    def key(self):return str(self.row["id"])+":"+self.row["label"]

def current(settings,host):
    if vast.shared_stop_fact(settings):return False
    try:
        row=json.loads(host.receipt.read_text())
        if (row.get("state")!="active" or row.get("id")!=host.row["id"] or row.get("label")!=host.row["label"]
                or row.get("computeState") in ("starting","stopped","sleeping","exited") or float(row["deadline"])<=time.time()
                or (host.receipt.parent/"vast-budget-stop.json").exists()):return False
        os.kill(int(row["controllerPid"]),0)
        return float(settings.read().get("credit") or vast.FLOOR)>vast.FLOOR
    except (OSError,ValueError,KeyError,TypeError):return False

def inventory(settings,client=None):
    if vast.shared_stop_fact(settings) or float(settings.read().get("credit") or vast.FLOOR)<=vast.FLOOR:return []
    rows=[]
    for receipt in vast.lease_paths(settings.data):
        try:
            row=json.loads(receipt.read_text())
            if row.get("state")=="active" and row.get("id") and row.get("label"):rows.append((receipt,row))
        except (OSError,ValueError):continue
    if not rows:return []
    # Shared read-only provider pacing/cache; never account mutation or rental.
    instances=(client or vast.Client(settings)).instances(fresh=False)
    by_id={str(x["id"]):x for x in instances}
    hosts=[]
    for receipt,row in rows:
        inst=by_id.get(str(row["id"]))
        if not inst or inst.get("label")!=row["label"] or inst.get("actual_status")!="running" or not inst.get("ssh_host") or not inst.get("ssh_port"):continue
        h=Host(receipt,row,inst)
        if current(settings,h):hosts.append(h)
    return hosts


PORTABLE_ROOT="/workspace/biome-rental-cpu-runtime/wasmtime-51.0.0"
PORTABLE_WHEEL="wasmtime-51.0.0-py3-none-manylinux1_x86_64.whl"
PORTABLE_SHA="cb4a48bae3de3c0ca99a67e05debbe4bfe48bea7f25ac71ee42fb3fd681ef93c"
INSTALL_PORTABLE=r'''
import hashlib,io,json,os,pathlib,platform,resource,shutil,sys,tempfile,zipfile
root=pathlib.Path("/workspace/biome-rental-cpu-runtime/wasmtime-51.0.0")
expected="cb4a48bae3de3c0ca99a67e05debbe4bfe48bea7f25ac71ee42fb3fd681ef93c"
receipt=root/"biome-runtime-receipt.json"
if platform.machine()!="x86_64":raise RuntimeError("Portable wheel architecture not qualified")
if receipt.is_file() and json.loads(receipt.read_text()).get("wheel_sha256")==expected:
 print(json.dumps({"installed":True,"reused":True,"wheel_sha256":expected}));sys.exit(0)
if root.exists():raise RuntimeError("Existing portable runtime requires reconciliation")
raw=sys.stdin.buffer.read()
if hashlib.sha256(raw).hexdigest()!=expected:raise ValueError("Portable runtime wheel digest mismatch")
os.nice(19)
cg=pathlib.Path("/sys/fs/cgroup")
maximum=int((cg/"memory.max").read_text());used=int((cg/"memory.current").read_text())
with zipfile.ZipFile(io.BytesIO(raw)) as archive:
 size=sum(x.file_size for x in archive.infolist())
 # Exact archive expansion, current process virtual size and measured spare
 # determine the extraction budget; no modification to primary environment.
 vm=int(next(l.split()[1] for l in pathlib.Path("/proc/self/status").read_text().splitlines() if l.startswith("VmSize:")))*1024
 required=vm+size+len(raw)
 if maximum-used<required:raise RuntimeError("Primary memory reserve leaves no runtime setup budget")
 resource.setrlimit(resource.RLIMIT_AS,(required,required))
 root.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
 stage=pathlib.Path(tempfile.mkdtemp(prefix=".wasmtime-stage-",dir=root.parent))
 try:
  for member in archive.infolist():
   target=(stage/member.filename).resolve();target.relative_to(stage.resolve())
   if member.external_attr>>16 & 0o170000 == 0o120000:raise ValueError("Unexpected wheel symlink")
  archive.extractall(stage)
  (stage/"biome-runtime-receipt.json").write_text(json.dumps({"wheel_sha256":expected,"version":"51.0.0"}))
  os.rename(stage,root)
 except BaseException:
  shutil.rmtree(stage,ignore_errors=True);raise
print(json.dumps({"installed":True,"reused":False,"wheel_sha256":expected}))
'''

def install_portable(settings,host,wheel):
    wheel=pathlib.Path(wheel)
    if wheel.name!=PORTABLE_WHEEL:raise ValueError("Exact qualified portable wheel required")
    data=wheel.read_bytes()
    if hashlib.sha256(data).hexdigest()!=PORTABLE_SHA:raise ValueError("Portable wheel digest mismatch")
    if not current(settings,host):raise vast.CloudUnavailable("Rental ended before portable setup")
    result=json.loads(vast.run_ssh(vast.ssh_args(host.instance,settings),"python3 -B -c "+shlex.quote(INSTALL_PORTABLE),data=data,timeout=60))
    if result.get("installed") is not True or result.get("wheel_sha256")!=PORTABLE_SHA:raise ValueError("Portable runtime receipt mismatch")
    return result

def remote_python():
    # This affects only the auxiliary process; never the main rental workload.
    return "PYTHONPATH="+shlex.quote(PORTABLE_ROOT)+" python3 -B -c "

def remote_command(settings,host,request,timeout=20):
    code=SOURCE.read_text()
    command=remote_python()+shlex.quote(code)
    payload=dict(request,lease=host.key)
    return json.loads(vast.run_ssh(vast.ssh_args(host.instance,settings),command,data=canonical(payload).encode(),timeout=timeout))

def primary_reserve(host):
    try:
        value=json.loads((host.receipt.parent/"vast-aux-primary.json").read_text())
        if str(value["id"])==str(host.row["id"]) and value["label"]==host.row["label"]:
            return max(0,int(value["memory_bytes"]))
    except (OSError,ValueError,KeyError,TypeError):pass
    return 0

def probe(settings,host):
    try:
        if not current(settings,host):return None
        result=remote_command(settings,host,{"mode":"probe","primary_reserve_bytes":primary_reserve(host)})
        if result.get("outcome")=="ready":return result
    except (OSError,ValueError,subprocess.SubprocessError):pass
    return None

def measure(settings,host,runtimes):
    try:
        if not current(settings,host):return None
        result=remote_command(settings,host,{"mode":"measure","runtimes":runtimes,
            "primary_reserve_bytes":primary_reserve(host)},timeout=8)
        if result.get("outcome")=="ready":return result
    except (OSError,ValueError,subprocess.SubprocessError):pass
    return None

def primary_preempt(settings,host,*,resume=False,reserve_bytes=None):
    """Called by the owner primary workload before an immediate demand."""
    def record():
        if reserve_bytes is not None:
            if type(reserve_bytes) is not int or reserve_bytes<0:raise ValueError("Nonnegative primary reserve required")
            vast.atomic_json(host.receipt.parent/"vast-aux-primary.json",{"id":host.row["id"],"label":host.row["label"],"memory_bytes":reserve_bytes})
    if resume:record()
    result=remote_command(settings,host,{"mode":"resume" if resume else "preempt"})
    if not resume:
        if result.get("quiescent") is not True:raise RuntimeError("Auxiliary custody unresolved")
        record()
    return result

def lease_gone(host):
    try:
        row=json.loads(host.receipt.read_text())
        return (row.get("state")=="released" or row.get("id")!=host.row["id"] or row.get("label")!=host.row["label"]
                or row.get("retainDisk") is True and row.get("computeState")=="stopped" and float(row.get("computeVerifiedAt",0))>0)
    except (OSError,ValueError):return False

def stop_requested(progress):return progress and pathlib.Path(str(progress)+".stop").exists()

def run_attempt(settings,host,operation,inputs,progress):
    payload=dict(inputs,mode="run",operation=operation,lease=host.key,deadline=host.row["deadline"],
                 primary_reserve_bytes=primary_reserve(host))
    command=remote_python()+shlex.quote(SOURCE.read_text())
    proc=subprocess.Popen(vast.ssh_args(host.instance,settings)+[command],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    first=True
    while True:
        try:
            stdout,stderr=proc.communicate(canonical(payload).encode() if first else None,timeout=.5)
            if proc.returncode:
                return {"outcome":"uncertain","reason":"ssh_lost"}
            return json.loads(stdout)
        except subprocess.TimeoutExpired:
            first=False
            if stop_requested(progress) or not current(settings,host):
                try:remote_command(settings,host,{"mode":"cancel","operation":operation})
                except (OSError,ValueError,subprocess.SubprocessError):pass
                proc.terminate()
                try:proc.communicate(timeout=3)
                except subprocess.TimeoutExpired:proc.kill();proc.communicate()
                return {"outcome":"uncertain","reason":"cancel_or_lease_change"}

def reconcile(settings,host,operation):
    if lease_gone(host):return True
    try:return remote_command(settings,host,{"mode":"cancel","operation":operation}).get("quiescent") is True
    except (OSError,ValueError,subprocess.SubprocessError):return False

def commit_attempt(settings,host,attempt,result):
    if lease_gone(host):return "preempted"
    if not current(settings,host):return "unknown"
    digest=identity(result["result"])
    try:
        receipt=remote_command(settings,host,{"mode":"result-commit","operation":attempt,
            "epoch":result["epoch"],"result_digest":digest})
        if (receipt.get("outcome"),receipt.get("operation"),receipt.get("epoch"),receipt.get("result_digest"))==("committed",attempt,result["epoch"],digest):return "committed"
        if receipt.get("outcome")=="preempted":return "preempted"
        return "unknown"
    except (OSError,ValueError,KeyError,subprocess.SubprocessError):return "unknown"

def progress_write(path,value):
    if path:vast.atomic_json(pathlib.Path(path),value)

def execute(settings,request,*,inventory_fn=inventory,probe_fn=probe,attempt_fn=run_attempt,reconcile_fn=reconcile,commit_fn=commit_attempt,sleep=time.sleep,custody=None):
    operation=request["operation"];inputs=validate_inputs(request["inputs"]);progress=request.get("progress_path")
    attempts=0;uncertain=None;qualified={};candidate=None
    if custody and custody.exists():
        prior=json.loads(custody.read_text());attempts=int(prior["attempts"])
        if prior.get("host"):
            h=prior["host"];uncertain=Host(pathlib.Path(h["receipt"]),h["row"],h["instance"])
            candidate=prior.get("candidate")
    def save_attempt(host=None,candidate=None):
        if custody:
            detail=None if host is None else {"receipt":str(host.receipt),"row":{k:host.row[k] for k in ("id","label","deadline")},"instance":{k:host.instance[k] for k in ("id","label","ssh_host","ssh_port")}}
            vast.atomic_json(custody,{"attempts":attempts,"host":detail,"candidate":candidate})
    # The native supervised runner persists this request before execution.
    # No external side effects are allowed: an evicted attempt is discardable.
    while True:
        if uncertain is not None and candidate is not None:
            if stop_requested(progress):
                candidate=None;save_attempt(uncertain)
            else:
                verdict=commit_fn(settings,uncertain,identity([operation,attempts]),candidate)
                if verdict in (True,"committed"):
                    return dict(outcome="succeeded",result={"value":candidate["result"]},evidence={"quiescent":True,"attempts":attempts,"lease":uncertain.key})
                if verdict=="unknown" and not lease_gone(uncertain):
                    progress_write(progress,{"phase":"awaiting_exact_result_commit","attempt":attempts})
                    sleep(5);continue
                # Definitively preempted or the exact rental was released.
                candidate=None;uncertain=None;save_attempt()
        if uncertain is not None:
            if not reconcile_fn(settings,uncertain,identity([operation,attempts])):
                progress_write(progress,{"phase":"reconciling_evicted_attempt","attempt":attempts})
                sleep(5);continue
            uncertain=None;save_attempt()
        if stop_requested(progress):return dict(outcome="cancelled",result={},evidence={"reason":"stop_requested","quiescent":True,"attempts":attempts})
        try:hosts=inventory_fn(settings)
        except (OSError,ValueError,subprocess.SubprocessError):hosts=[]
        if not hosts:
            progress_write(progress,{"phase":"waiting_for_existing_rental","attempt":attempts})
            sleep(5);continue
        eligible=[]
        for h in hosts:
            # Production probes are cached by exact lease identity; each
            # attempt still requires a fresh measured headroom observation.
            prior=qualified.get(h.key)
            limits=measure(settings,h,prior) if prior and probe_fn is probe else probe_fn(settings,h)
            if limits:qualified[h.key]=limits.get("runtimes",["python"])
            if limits and limits["cpu"]>0 and inputs.get("runtime","python") in limits.get("runtimes",["python"]) and limits["memory"]>=inputs["memory_bytes"]:eligible.append((limits["cpu"],limits["memory"],h))
        if not eligible:
            progress_write(progress,{"phase":"waiting_for_measured_spare_capacity","attempt":attempts})
            sleep(5);continue
        for _,_,host in sorted(eligible,key=lambda x:(x[0],x[1]),reverse=True):
            if stop_requested(progress):break
            if not current(settings,host):continue
            attempts+=1;attempt_id=identity([operation,attempts]);save_attempt(host)
            progress_write(progress,{"phase":"running_cpu_task","attempt":attempts,"lease":host.key})
            try:result=attempt_fn(settings,host,attempt_id,inputs,progress)
            except (OSError,ValueError,subprocess.SubprocessError):result={"outcome":"uncertain"}
            outcome=result.get("outcome")
            if outcome=="succeeded" and result.get("quiescent") is True:
                # Persist the exact local result before asking the remote
                # epoch fence to commit. An ambiguous ACK is retried with the
                # same attempt/digest, never substituted by another output.
                candidate=result;uncertain=host;save_attempt(host,candidate);break
            if outcome=="failed" and result.get("quiescent") is True:
                return dict(outcome="failed",result={},evidence={"quiescent":True,"attempts":attempts,"reason":result.get("reason","payload_exit"),"exit_code":result.get("exit_code")})
            if result.get("quiescent") is not True:
                uncertain=host;break
            save_attempt()
        sleep(1)

def offer(provider,adapter,data,hosts,limits):
    available=[(h,limits.get(h.key)) for h in hosts if limits.get(h.key) and limits[h.key]["cpu"]>0 and limits[h.key]["memory"]>0]
    # Stable native resource identity; exact host membership is dynamic. A
    # claimed action retains its native lease generation while placements move.
    slots=sum(max(1,int(v["cpu"])) for _,v in available)
    return dict(contract=CONTRACT,resource="rental.cpu."+provider[:20],service="rental-cpu",
        state="ready" if slots else "offline",capacity=max(1,slots),
        lease_class="long_command",configuration={"execution_custody":True,"execution_host":socket.gethostname(),
          "reservation_policy":{"release_after_result":True},"hosts":[{"lease":h.key,"purpose":h.row.get("purpose"),"cpu":v["cpu"],"memory_bytes":v["memory"],"runtimes":v.get("runtimes",["python"])} for h,v in available]},
        argv=[sys.executable,"-B",str(adapter),"execute",str(data)])

def custody_execute(settings,request):
    progress=request.get("progress_path")
    if not progress:raise ValueError("Native supervised runner custody is required")
    directory=pathlib.Path(progress).parent
    signature=identity([request["operation"],request["inputs"]])
    with (directory/"rental-cpu-custody.lock").open("a+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        result_path=directory/"rental-cpu-result.json"
        if result_path.exists():
            record=json.loads(result_path.read_text())
            if record["signature"]!=signature:raise ValueError("CPU operation identity conflict")
            return record["result"]
        result=execute(settings,request,custody=directory/"rental-cpu-attempt.json")
        vast.atomic_json(result_path,{"signature":signature,"result":result})
        return result

def main():
    parser=argparse.ArgumentParser();parser.add_argument("action",choices=("execute","definition"));parser.add_argument("data",nargs="?")
    args=parser.parse_args()
    if args.action=="definition":print(canonical(definition()));return
    settings=vast.Settings(args.data)
    print(canonical(custody_execute(settings,json.load(sys.stdin))))
if __name__=="__main__":main()
