"""Explicit, read-only SenseNova rental qualification. No resident action routing."""
import tempfile
import argparse,contextlib,fcntl,hashlib,io,json,os,shlex,signal,subprocess,tarfile,time,uuid
from pathlib import Path
import vast_compute as vast
from mflux_jobs import atomic_json,check_id
import sensenova_repair as repair

IMAGE="nvidia/cuda:12.8.1-devel-ubuntu24.04"
REMOTE="/workspace/sensenova-decision"
MODEL_REV="24011ff4d5b20d55bdca65e3febbade836070d24"
RUNTIME_REV="6320962c3725325120cf174a84d2b77f2eb7ddbe"
WEIGHT_BYTES=5174340224
PACKED_MODE="official-embedded-persistent"
PUBLIC_BUNDLE=("sensenova_remote_bootstrap.sh","sensenova_gguf_pack.py","sensenova_resident_worker.py",
               "sensenova_qualify_worker.py","tests/fixtures/sensenova_public_room_capacity.json",
               "tests/sensenova_gguf_check.cpp","sensenova_verify.cmake","sensenova_stage.py")
REPAIRABLE_STAGES={"native-cuda-build","native-verifier-build","pack-and-hash","native-byte-verification",
                   "public-split-vs-packed-qualification","persistent-worker-load"}
TRANSFER_STAGES={"prerequisites","source-checkout","pinned-model-fetch"}

class RepairableStageFailure(vast.CloudUnavailable):
    def __init__(self,receipt):self.receipt=receipt;super().__init__("Owned SenseNova stage failed: "+receipt["stage"])

class SSHHostFailure(vast.CloudUnavailable):pass
class RemoteSetupFailure(vast.CloudUnavailable):pass
PORT=18777

def sessions(data):return Path(data)/"sensenova-decision"/"runs"

def offer_policy(offer_id=None,rate=None):
    result=dict(minGpuRam=8000,minCuda=12.8,minCpuRam=8000,minComputeCap=610)
    if offer_id is not None:result.update(quoteId=int(offer_id),maxRate=float(rate))
    else:result.update(selection="lowest-rate")
    return result

def session_profile(offer_id,rate,seconds=None,disk=20,network=10):
    if seconds is not None and seconds<=0:raise ValueError("Explicit session duration must be positive")
    profile=dict(purpose="decision",networkGB=network,diskGB=disk,quotePolicy=offer_policy(offer_id,rate),
                 image=IMAGE,allowConcurrent=True,independentTarget=True)
    if seconds is not None:profile["sessionSeconds"]=seconds
    return profile

def local_ssh(inst,settings):
    args=vast.ssh_args(inst,settings)
    if socket:=inst.get("senseNovaSocket"):
        args=args[:-1]+["-o","ControlMaster=auto","-o","ControlPersist=yes","-S",socket,args[-1]]
    return args

def send(ssh,command,data=None,timeout=30,*,phase=None):
    """Diagnostics for public setup only; never include inference payload/error text."""
    try:r=subprocess.run(ssh+[command],input=data,capture_output=True,timeout=timeout)
    except (subprocess.TimeoutExpired,OSError) as exc:
        if phase:
            if isinstance(exc,(FileNotFoundError,PermissionError)):raise SSHHostFailure(f"{phase}: local SSH {type(exc).__name__}") from None
            raise vast.TransientCloudUnavailable(f"{phase}: transport {type(exc).__name__}") from None
        raise
    if r.returncode:
        if not phase:raise vast.CloudUnavailable(f"Authenticated SenseNova SSH command failed (exit {r.returncode})")
        import re
        diagnostic=r.stderr.decode(errors="replace").strip()
        diagnostic=re.sub(r"https?://[^\s]+?\?[^\s]+","[redacted public download query]",diagnostic)
        diagnostic=re.sub(r"(?i)(authorization|token|api[_-]?key|password|secret)\s*[:=]\s*[^\s]+",r"\1=[redacted]",diagnostic)
        message=f"{phase}: SSH exit {r.returncode}: {diagnostic or 'no stderr'}"
        # Exit 255 identifies SSH transport. Never weaken known-host checks,
        # retry a definitive authentication denial, or treat failure of a
        # successfully authenticated remote setup command as transport delay.
        definitive=("host key verification failed","remote host identification has changed","permission denied","no supported authentication methods","bad permissions","unprotected private key file")
        if r.returncode==255 and not any(x in diagnostic.casefold() for x in definitive):
            raise vast.TransientCloudUnavailable(message)
        if r.returncode==255:raise SSHHostFailure(message)
        raise RemoteSetupFailure(message)
    return r.stdout

def public_setup(ssh,command,check,wait,phase,progress,data=None):
    """Idempotent public bootstrap inputs survive connection failure on the same lease."""
    last=None
    while True:
        check()
        try:return send(ssh,command,data,phase=phase)
        except vast.TransientCloudUnavailable as error:
            if str(error)!=last:progress(phase,str(error));last=str(error)
            wait(2)

def authenticated_shell(ssh,check,wait,progress):
    marker=b"sensenova-shell-ready"
    response=public_setup(ssh,"printf sensenova-shell-ready",check,wait,"authenticated shell readiness",progress)
    if response.strip()!=marker:raise vast.CloudUnavailable("Authenticated shell returned an unexpected readiness receipt")

def bootstrap_bundle():
    b=io.BytesIO()
    with tarfile.open(fileobj=b,mode="w") as tar:
        for name in PUBLIC_BUNDLE:
            tar.add(Path(__file__).parent/name,arcname=name,recursive=False)
    return b.getvalue()

def bootstrap_launch_command(remote,attempt=None):
    # Do not background "cd && nohup" as a compound command: that shell
    # retains the SSH channel's descriptors. Redirect the entire child.
    env=""
    if attempt is not None:
        if not repair.ATTEMPT.fullmatch(attempt):raise ValueError("Invalid bootstrap attempt")
        env="export BIOME_SENSENOVA_ATTEMPT="+shlex.quote(attempt)+"; "
    worker='if mkdir bootstrap-started 2>/dev/null; then '+env+'printf "%s\n" "$$" > bootstrap.pid; exec bash sensenova_remote_bootstrap.sh > bootstrap.log 2>&1; fi'
    return "cd "+shlex.quote(remote)+" && { nohup bash -c "+shlex.quote(worker)+" >/dev/null 2>&1 </dev/null & }"

def bootstrap_status_command(remote):
    return ("cd "+shlex.quote(remote)+" && if [ -f done ]; then if [ -f repairable.json ]; then cat repairable.json; else printf 'failed '; cat done; fi; "
            "elif [ -f ready.json ]; then cat ready.json; "
            'elif [ -s bootstrap.pid ]; then if kill -0 "$(cat bootstrap.pid)" 2>/dev/null; then printf running; else printf exited; fi; '
            "elif [ -d bootstrap-started ]; then printf launching; else printf not-started; fi")

def await_bootstrap(ssh,remote,check,wait,progress=lambda state:None,*,attempt=None):
    """One idempotent public setup job; lost SSH acknowledgement is not build failure."""
    transient=(subprocess.TimeoutExpired,OSError,vast.TransientCloudUnavailable)
    def launch():
        check()
        try:send(ssh,bootstrap_launch_command(remote,attempt),phase="public bootstrap launch")
        except transient:pass # inspect durable launch/exit/ready evidence
    def public_log():
        check()
        try:log=send(ssh,"cd "+shlex.quote(remote)+" && cat bootstrap.log",timeout=12,phase="public bootstrap diagnostics").decode(errors="replace")
        except (subprocess.TimeoutExpired,OSError,vast.CloudUnavailable):return ""
        import re
        return re.sub(r"https?://[^\s]+?\?[^\s]+","[redacted public download query]",log)
    launch()
    last=None
    while True:
        check()
        try:output=send(ssh,bootstrap_status_command(remote),phase="public bootstrap status").strip()
        except transient:
            if last!="connection-delayed":progress("connection-delayed");last="connection-delayed"
            wait(2);continue
        if output.startswith(b"{"):
            receipt=json.loads(output)
            if receipt.get("schema")==1 and "stage" in receipt:
                try:failure=repair.inspect_failure(receipt,attempt,REPAIRABLE_STAGES,TRANSFER_STAGES)
                except repair.RepairRejected as error:raise vast.CloudUnavailable(str(error)) from None
                progress(dict(state="failed",repairable=failure,publicBootstrapLog=public_log()))
                raise RepairableStageFailure(failure)
            if receipt.get("event")!="ready" or receipt.get("mode")!=PACKED_MODE:raise ValueError("Unexpected SenseNova readiness receipt")
            progress(dict(state="complete",publicBootstrapLog=public_log()))
            return receipt
        if output.startswith(b"failed ") or output==b"exited":
            # Only public installation/build logs, never inference input. Do
            # not delay an actual account-floor stop to collect diagnostics.
            progress(dict(state="failed",exit=output.decode(errors="replace"),publicBootstrapLog=public_log()))
            raise vast.CloudUnavailable("SenseNova setup process failed; public bootstrap receipt saved")
        state=output.decode(errors="replace")
        if state not in ("running","launching","not-started"):raise ValueError("Unexpected SenseNova bootstrap state")
        if state!=last:progress(state);last=state
        if state=="not-started":
            # A successful read proves the worker has not acquired its
            # launch marker. The worker's mkdir is atomic even if two SSH
            # requests overlap, so no duplicate build or model download.
            launch()
        wait(2)

def monitor_serving(ssh,remote,check,wait,progress,*,attempt=None):
    # SSH only, same lease. Confirm a terminal process state rather than discarding
    # a usable worker for a transient disconnected session. No provider API polling.
    cmd=("cd "+shlex.quote(remote)+" && if [ -f done ]; then if [ -f repairable.json ]; then cat repairable.json; else printf 'exited '; cat done; fi; "
         'elif ! kill -0 "$(cat bootstrap.pid)" 2>/dev/null; then printf exited; '
         "elif [ -f ready.json ]; then printf serving; else printf draining; fi")
    last=None
    while True:
        check()
        try:status=send(ssh,cmd,timeout=12,phase="persistent model supervision").decode().strip()
        except vast.TransientCloudUnavailable as error:
            status="transport-delayed"
            if last!=status:progress(status,str(error))
        else:
            if status.startswith("{"):
                try:failure=repair.inspect_failure(json.loads(status),attempt,REPAIRABLE_STAGES,TRANSFER_STAGES)
                except (ValueError,repair.RepairRejected) as error:raise vast.CloudUnavailable("Invalid owned worker failure receipt: "+str(error)) from None
                raise RepairableStageFailure(failure)
            if status.startswith("exited"):raise vast.CloudUnavailable("SenseNova persistent service stopped ("+status+"); no Room action was replayed")
            if status not in ("serving","draining"):raise ValueError("Invalid persistent service receipt")
            if status!=last:progress(status,None)
        last=status
        wait(10)

def repair_upload_command(directory,name,digest):
    if name not in ("owned-repair.tar","manifest.json") or not __import__("re").fullmatch(r"[a-f0-9]{64}",digest):raise ValueError("Invalid owned repair upload target")
    target=shlex.quote(directory+"/"+name)
    return ("mkdir -p "+shlex.quote(directory)+" && { p="+target+'; t="$p.$$.part"; '
            'umask 077; cat > "$t" && printf "%s  %s\n" '+digest+' "$t" | sha256sum -c - && mv "$t" "$p"; }')

def apply_explicit_repair(ssh,remote,request,payload,check,wait,progress):
    """Apply one immutable, attested repair transaction on this same rental."""
    rid=request["requestId"];directory=remote+"/repairs/"+rid
    manifest=repair.canon(repair.remote_manifest(request))
    public_setup(ssh,repair_upload_command(directory,"owned-repair.tar",request["archiveSha256"]),
                 check,wait,"verified repair archive",progress,payload)
    public_setup(ssh,repair_upload_command(directory,"manifest.json",repair.sha(manifest)),
                 check,wait,"verified repair manifest",progress,manifest)
    raw=public_setup(ssh,"cd "+shlex.quote(remote)+" && python3 -c "+shlex.quote(repair.REMOTE_APPLY)+" "+shlex.quote(rid)+" "+repair.sha(manifest),
                     check,wait,"verified owned repair application",progress)
    applied=json.loads(raw)
    if applied.get("requestId")!=rid or applied.get("newAttempt")!=request["newAttempt"] or applied.get("sourceCommit")!=request["source"]["commit"] or applied.get("sourceVerified") is not True:
        raise repair.RepairRejected("Remote repair application receipt does not match the explicit source")
    return applied

def await_explicit_repair(ssh,remote,path,check,wait,save,progress):
    """Billable hold only for an attested owned stage. A git push alone cannot restart it."""
    spool=path/"repair-requests";spool.mkdir(mode=0o700,exist_ok=True)
    while True:
        check()
        for file in sorted(spool.glob("*/request.json")):
            check();directory=file.parent;result=directory/"result.json"
            if result.exists():continue
            try:
                state=json.loads((path/"session.json").read_text())
                request,payload=repair.verify_request(directory,state,PUBLIC_BUNDLE)
            except (KeyError,ValueError,OSError,tarfile.TarError) as error:
                atomic_json(result,dict(status="rejected",reason=str(error),at=time.time()))
                save(repairNotice=str(error));continue
            atomic_json(result,dict(status="applying",requestId=request["requestId"],at=time.time()))
            save(status="repairing",repairRequestId=request["requestId"],repairNotice=None)
            try:
                applied=apply_explicit_repair(ssh,remote,request,payload,check,wait,progress)
            except SSHHostFailure:raise
            except (repair.RepairRejected,RemoteSetupFailure,ValueError) as error:
                check() # actual floor/stop always terminates, even during a repair
                atomic_json(result,dict(status="rejected",reason=str(error),at=time.time()))
                save(status="repair-needed",repairNotice=str(error));continue
            atomic_json(result,dict(status="applied",receipt=applied,at=time.time()))
            save(status="installing",sourceManifest=request["source"],currentAttempt=request["newAttempt"],
                 appliedRepair=applied,repairNotice=None)
            return request["newAttempt"]
        wait(2)

def supervise(ssh,remote,path,attempt,check,wait,save,progress,setup_progress):
    """One lease; successful stage artifacts survive explicitly authorized repairs."""
    while True:
        check()
        try:
            receipt=await_bootstrap(ssh,remote,check,wait,progress,attempt=attempt)
            save(status="ready",readiness=receipt,reason=None,repairableFailure=None)
            def serving(stage,detail):
                save(status="ready" if stage=="serving" else "connection-delayed",serviceState=stage,serviceNotice=detail)
            monitor_serving(ssh,remote,check,wait,serving,attempt=attempt)
        except RepairableStageFailure as error:
            check()
            state=json.loads((path/"session.json").read_text())
            history=list(state.get("repairHistory",[]))+[error.receipt]
            local_attempt=path/"attempts"/error.receipt["attempt"];local_attempt.mkdir(mode=0o700,parents=True,exist_ok=True)
            atomic_json(local_attempt/"failure.json",error.receipt)
            save(status="repair-needed",reason=str(error),repairableFailure=error.receipt,
                 repairHistory=history,repairNotice="Existing rented instance retained; awaiting explicit verified committed repair.")
            attempt=await_explicit_repair(ssh,remote,path,check,wait,save,setup_progress)

def start(data,offer_id,rate,seconds=None,context_tokens=None,*,disk=20,network=10,qualify_persistent=False):
    """Explicit CLI only; no automatic jobs or automatic rebids."""
    if context_tokens is not None and (type(context_tokens) is not int or context_tokens<1):raise ValueError("Explicit context size must be positive")
    data=Path(data);settings=vast.Settings(data);key=uuid.uuid4().hex
    source_manifest,bundle=repair.source_bundle(__file__,PUBLIC_BUNDLE) # committed/pushed bytes, before any rental
    attempt=uuid.uuid4().hex
    path=sessions(data)/key;path.mkdir(mode=0o700,parents=True)
    profile=session_profile(offer_id,rate,seconds,disk,network)
    state=dict(id=key,status="starting",profile=profile,contextTokens=context_tokens,modelRevision=MODEL_REV,runtimeRevision=RUNTIME_REV,created=time.time(),sourceManifest=source_manifest,currentAttempt=attempt)
    atomic_json(path/"session.json",state)
    lease=vast.Lease(settings,path)
    def check():
        if lease.stop.is_set() or (path/"stop").exists() or vast.shared_stop_fact(settings):raise vast.CloudUnavailable("SenseNova session stopped")
        row=lease.read()
        if row and state.get("instanceId") is not None and (row.get("state")!="active" or row.get("id")!=state["instanceId"]):raise vast.CloudUnavailable("SenseNova rental no longer active")
        if row and time.time()>=row["deadline"]:
            planned=row.get("sessionDeadline") is not None and row["sessionDeadline"]<=row["deadline"]
            raise vast.CloudUnavailable("Explicit SenseNova session duration ended" if planned else "Verified provider/financial rental deadline reached")
    def save(**fields):
        state.update(fields,updated=time.time());atomic_json(path/"session.json",state)
    control=ssh=None
    try:
        admitted=lease.create(dict(id=key),profile)
        save(status="leased",gpu=admitted["gpu"],rate=admitted["rate"],quoteId=admitted["quoteId"],quoteDetails=admitted.get("quoteDetails"))
        instance=lease.wait_ready(independent=True)
        control=tempfile.TemporaryDirectory(prefix="biome-sn-",dir="/tmp")
        conn=dict(ssh_host=instance["ssh_host"],ssh_port=instance["ssh_port"],senseNovaSocket=str(Path(control.name)/"s"))
        ssh=local_ssh(conn,settings)
        save(status="installing",gpu=lease.read()["gpu"],rate=lease.read()["rate"],instanceId=instance["id"],
             connection=conn)
        remote=REMOTE+"/"+key
        def setup_progress(phase,error):save(setupPhase=phase,setupTransportDelay=error)
        save(setupPhase="authenticated shell readiness")
        authenticated_shell(ssh,check,lease.stop.wait,setup_progress)
        save(setupPhase="public bootstrap bundle")
        public_setup(ssh,"mkdir -p "+remote+" && cd "+remote+" && tar -xf -",check,lease.stop.wait,
                     "public bootstrap bundle",setup_progress,bundle)
        checks="\n".join(source_manifest["files"][name]+"  "+name for name in PUBLIC_BUNDLE)+"\n"
        verified=public_setup(ssh,"cd "+shlex.quote(remote)+" && sha256sum -c -",check,lease.stop.wait,"public bootstrap source hashes",setup_progress,checks.encode())
        save(sourceVerifiedAt=time.time(),sourceVerification=verified.decode(errors="replace"))
        config=json.dumps(dict(contextTokens=context_tokens,qualifyPersistent=qualify_persistent)).encode()
        save(setupPhase="public session configuration")
        public_setup(ssh,"cd "+remote+" && cat > session-config.json",check,lease.stop.wait,
                     "public session configuration",setup_progress,config)
        save(setupPhase="public model and runtime bootstrap")
        def progress(value):
            if isinstance(value,dict):
                local_attempt=path/"attempts"/state["currentAttempt"];local_attempt.mkdir(mode=0o700,parents=True,exist_ok=True)
                atomic_json(local_attempt/("bootstrap-failure.json" if value["state"]=="failed" else "bootstrap-log.json"),value)
                if value["state"]=="failed":save(bootstrapFailure=value)
                else:save(bootstrapLog=value)
            else:save(bootstrapState=value)
        supervise(ssh,remote,path,attempt,check,lease.stop.wait,save,progress,setup_progress)
    except (KeyboardInterrupt,vast.CloudUnavailable) as exc:
        save(status="stopping",reason=str(exc) or "Owner stopped session")
    except BaseException:
        save(status="failed",reason="SenseNova qualification failed")
        raise
    finally:
        if ssh and control:
            with contextlib.suppress(OSError,subprocess.SubprocessError):
                subprocess.run(ssh[:-1]+["-O","exit",ssh[-1]],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=2)
        if control:
            with contextlib.suppress(OSError):control.cleanup()
        released=lease.finish()
        save(status="released" if released else "release-pending",released=released)
    return key

class RemoteDecisionProvider:
    """The same predict(payload) contract as LocalDecisionProvider, through SSH only."""
    def __init__(self,data,session_id):
        self.data=Path(data);self.id=check_id(session_id);self.path=sessions(data)/self.id
    def state(self):
        return json.loads((self.path/"session.json").read_text())
    def predict(self,payload):
        settings=vast.Settings(self.data);state=self.state();lease=json.loads((self.path/"vast-lease.json").read_text())
        if state.get("status")!="ready" or lease.get("state")!="active" or time.time()>=lease["deadline"] or vast.shared_stop_fact(settings) or (self.path/"stop").exists():
            raise vast.CloudUnavailable("No active authorized SenseNova shadow session")
        ssh=local_ssh(state["connection"],settings)
        # The payload enters curl on stdin and never appears in a command line,
        # environment, remote file or public HTTP route.
        data=json.dumps(payload,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()
        cmd="curl -fsS -H 'Content-Type: application/json' -H 'SenseNova-Danger-Zone-Images: true' -H 'TypeSafe-Danger-Zone-Images: true' --data-binary @- http://127.0.0.1:18777/v1/decisions"
        start=time.monotonic()
        result=json.loads(send(ssh,cmd,data,timeout=max(1,lease["deadline"]-time.time())))
        result.setdefault("transportMetrics",{})["wallSeconds"]=time.monotonic()-start
        if "answers" not in result:raise ValueError("Unexpected SenseNova structured result")
        return result

def shadow_from_service(service,spec):
    """Owner explicitly chooses observations. This function cannot execute actions."""
    from sensenova_provider import capture_shadow_snapshot,build_request,interpret_response
    session=RemoteDecisionProvider(service.data,spec["sessionId"])
    if session.state().get("status")!="ready":raise vast.CloudUnavailable("SenseNova shadow session is not ready")
    observation,images=capture_shadow_snapshot(service)
    views=spec.get("views",[])
    if not isinstance(views,list) or not views or any(v not in ("room","android") for v in views):raise ValueError("Choose the observed viewport(s) for this shadow test")
    selected={v:images[v] for v in views if v in images}
    if set(selected)!=set(views):raise ValueError("Requested viewport is unavailable")
    kind=spec.get("kind","choice");question=spec["question"]
    payload,candidates=build_request(observation,question,kind=kind,images=selected)
    result=session.predict(payload);advisory=interpret_response(result,kind,candidates)
    local=spec.get("localAdvice")
    chosen=(advisory.get("selected") or {}).get("operation") if kind=="choice" else None
    local_operation=(local.get("operation") or (local.get("selected") or {}).get("operation")) if isinstance(local,dict) else None
    comparison=dict(available=chosen is not None and local_operation is not None)
    if comparison["available"]:comparison["sameOperation"]=chosen==local_operation
    row=dict(at=time.time(),kind=kind,views=views,requestSha256=hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest(),
             advisory=advisory,localAdvice=local,comparison=comparison,providerMetrics=result.get("providerMetrics"),transportMetrics=result.get("transportMetrics"),executed=False)
    # Owner-local typed observation only; no media or original payload is logged.
    with (session.path/"shadow-results.jsonl").open("a") as file:
        fcntl.flock(file,fcntl.LOCK_EX);file.write(json.dumps(row,ensure_ascii=False)+"\n")
    return row

def status(data):
    rows=[]
    for f in sessions(data).glob("*/session.json"):
        try:
            j=json.loads(f.read_text())
            row={k:j[k] for k in ("id","status","gpu","rate","created","updated","readiness","reason","released","currentAttempt","repairableFailure","repairNotice","repairRequestId","serviceState","setupPhase") if k in j}
            receipt=f.parent/"vast-lease.json"
            if receipt.exists():
                live=json.loads(receipt.read_text())
                for k in ("deadline","sessionDeadline"):
                    if k in live:row[k]=live[k]
            rows.append(row)
        except (OSError,ValueError):continue
    return sorted(rows,key=lambda x:x.get("created",0),reverse=True)

def main():
    parser=argparse.ArgumentParser();parser.add_argument("data",type=Path)
    selection=parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--offer-id",type=int);selection.add_argument("--cheapest",action="store_true")
    parser.add_argument("--rate",type=float);parser.add_argument("--seconds",type=float,help="Optional explicit owner session duration; otherwise use the provider/financial deadline");parser.add_argument("--context-tokens",type=int,help="Optional explicit cap; native engine otherwise sizes itself to the actual input")
    parser.add_argument("--qualify-persistent",action="store_true",help="Run split/packed text, eye, and full synthetic Room parity before serving")
    args=parser.parse_args()
    if (args.offer_id is None)!=(args.rate is None):parser.error("--offer-id and --rate must be specified together")
    signal.signal(signal.SIGTERM,lambda *a:(_ for _ in ()).throw(KeyboardInterrupt()))
    print(start(args.data,args.offer_id,args.rate,args.seconds,args.context_tokens,qualify_persistent=args.qualify_persistent))
if __name__=="__main__":main()
