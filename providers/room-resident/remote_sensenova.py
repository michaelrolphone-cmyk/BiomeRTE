"""Explicit, read-only SenseNova rental qualification. No resident action routing."""
import tempfile
import argparse,contextlib,fcntl,hashlib,io,json,os,shlex,signal,subprocess,tarfile,time,uuid
from pathlib import Path
import vast_compute as vast
import inference_observations
import vast_watchdog as watchdog
from mflux_jobs import atomic_json,check_id
import sensenova_repair as repair
from sensenova_resident_worker import request_shape, persist_receipt, usage_metadata

IMAGE="nvidia/cuda:12.8.1-devel-ubuntu24.04"
REMOTE="/workspace/sensenova-decision"
MODEL_REV="24011ff4d5b20d55bdca65e3febbade836070d24"
RUNTIME_REV="6320962c3725325120cf174a84d2b77f2eb7ddbe"
WEIGHT_BYTES=5174340224
PACKED_MODE="official-embedded-persistent"
PUBLIC_BUNDLE=("sensenova_remote_bootstrap.sh","sensenova_gguf_pack.py","sensenova_resident_worker.py",
               "sensenova_qualify_worker.py","tests/fixtures/sensenova_public_room_capacity.json",
               "tests/sensenova_gguf_check.cpp","sensenova_verify.cmake","sensenova_stage.py","sensenova_cache.py")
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
    profile=dict(purpose="decision",networkGB=network,diskGB=disk,quotePolicy=offer_policy(offer_id,rate),retainDisk=True,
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

def supervise(ssh,remote,path,attempt,check,wait,save,progress,setup_progress,*,ready=None,on_ready=None):
    """One lease; successful stage artifacts survive explicitly authorized repairs."""
    while True:
        check()
        try:
            receipt=ready if ready is not None else await_bootstrap(ssh,remote,check,wait,progress,attempt=attempt)
            ready=None
            if on_ready is not None:on_ready(ssh,receipt)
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

class ComputePause(Exception):pass


def control_request(path):
    file=Path(path)/"compute-control.json"
    return json.loads(file.read_text()) if file.exists() else None


@contextlib.contextmanager
def compute_control(data,key,*,blocking=True):
    """Inspect and publish one retained-disk request in the owner CLI's lock.

    The optional sleep receipt travels atomically with the command. An owner
    reaffirming a scheduled pause takes custody of the existing operation ID
    so wake cannot undo it or cause a second provider mutation.
    """
    path=sessions(data)/check_id(key);settings=vast.Settings(data)
    with (path/"compute-control.lock").open("a+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX if blocking else fcntl.LOCK_EX|fcntl.LOCK_NB)
        state=json.loads((path/"session.json").read_text());row=vast.Lease(settings,path).read()
        prior=control_request(path)
        def submit(desired,*,sleep_window=None,now=None):
            if desired not in ("stopped","running"):raise ValueError("Choose stopped or running")
            if not state.get("retainDiskControl") or not row or not row.get("retainDisk") or row.get("state")!="active":
                raise ValueError("Session is not supervised by the retained-disk controller")
            if state.get("instanceId")!=row.get("id") or vast.shared_stop_fact(settings) or (path/"stop").exists():
                raise ValueError("Session contract is no longer authorized")
            if not state.get("readiness") or state.get("repairableFailure"):
                raise ValueError("Finish initial qualification or explicit repair first")
            if desired=="running" and state.get("status") not in ("paused","resume-blocked","resuming","ready"):
                raise ValueError("Wait for the current provider stop transition to settle before resuming")
            if desired=="running" and state.get("status")=="ready" and (not prior or prior.get("desired")!="stopped"):
                return prior or dict(schema=1,desired="running",instanceId=row["id"],alreadyRunning=True)
            if desired=="running" and state.get("status")=="ready" and prior and prior.get("desired")=="stopped":
                raise ValueError("Provider stop transition has not settled yet")
            if prior and prior.get("desired")==desired and state.get("status") not in ("resume-blocked","pause-blocked"):
                if desired=="stopped" and prior.get("sleepWindow") and sleep_window is None:
                    prior.pop("sleepWindow")
                    atomic_json(path/"compute-control.json",prior)
                return prior
            result=dict(schema=1,id=uuid.uuid4().hex,desired=desired,instanceId=row["id"],requestedAt=time.time() if now is None else now)
            if sleep_window is not None:
                result.update(sleepWindow=sleep_window,sessionId=key)
                if desired=="running":result["sleepPauseId"]=prior["id"]
            elif desired=="running" and prior and prior.get("sleepWindow"):
                result["ownerResumedWindow"]=prior["sleepWindow"]
            atomic_json(path/"compute-control.json",result)
            return result
        yield state,row,prior,submit


def request_compute(data,key,desired):
    """Explicit owner-local request; never creates or destroys a rental."""
    with compute_control(data,key) as (_,_,_,submit):
        return submit(desired)


def save_compute_state(lease,inst,compute_state):
    # Serialize receipt writes with admission and shared floor sweeps.
    with (lease.settings.root/"rental-admission.lock").open("a+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        row=lease.read()
        if not row or row["state"]!="active" or row["id"]!=inst["id"] or vast.shared_stop_fact(lease.settings):
            raise vast.CloudUnavailable("Retained contract no longer authorized")
        row.update(computeState=compute_state,computeVerifiedAt=time.time())
        if compute_state=="stopped":
            # Provider hourly figure is authoritative where returned. Otherwise
            # expose the quote estimate and keep the conservative full active
            # rate in aggregate outage forecasts.
            rate=inst.get("storage_total_cost")
            try:
                import math
                rate=float(rate)
                row["storageHourly"]=rate if math.isfinite(rate) and rate>=0 else None
            except (TypeError,ValueError):row["storageHourly"]=None
            cost=inst.get("storage_cost",row.get("quotedStorageCost"))
            row["storageEstimate"]=float(cost or 0)*float(row.get("diskGB",0))/720
        else:
            row.pop("storageHourly",None);row.pop("storageEstimate",None)
        lease.write(row);return row


def exact_instance(lease):
    row=lease.read();found=lease.match(row)
    if len(found)!=1 or found[0].get("id")!=row["id"]:
        raise vast.CloudUnavailable("Retained SenseNova provider contract missing or ambiguous; no replacement rented")
    return found[0]


def change_compute(lease,path,request,inst,check):
    """Persist one PUT intent before sending; on lost acknowledgement reconcile
    the same known contract instead of blindly replaying a paid mutation."""
    file=Path(path)/"compute-operation.json"
    prior=json.loads(file.read_text()) if file.exists() else {}
    desired=request["desired"]
    if inst.get("id")!=request["instanceId"]:raise ValueError("Compute control identity mismatch")
    if inst.get("intended_status")==desired or (inst.get("actual_status")==desired and not inst.get("intended_status")):return
    if prior.get("id")==request["id"]:return
    check()
    with (lease.settings.root/"rental-admission.lock").open("a+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        check()
        # An owner may supersede a scheduled operation while the controller
        # is querying the provider or waiting for the admission lock.
        if request.get("sleepWindow") and control_request(path)!=request:return
        if desired=="running":
            acct=lease.client.account()
            if request.get("sleepWindow") and control_request(path)!=request:return
            if acct["credit"]<=vast.FLOOR:
                vast.latch_stop(lease.settings,"Vast balance at or below $1; all rentals stopped",balance=acct["credit"])
                raise vast.CloudUnavailable("Vast balance at or below $1; all rentals stopped")
            if not acct["canPay"]:
                atomic_json(file,dict(id=request["id"],instanceId=inst["id"],desired=desired,issuedAt=time.time(),outcome="rejected",reason="Vast funding unavailable"));return
            receipt=lease.read()
            if receipt.get("watchdogVersion")==watchdog.VERSION and receipt["watchdogDeadline"]<=time.time():
                atomic_json(file,dict(id=request["id"],instanceId=inst["id"],desired=desired,issuedAt=time.time(),outcome="rejected",reason="Installed remote watchdog expired while stopped; no destructive startup attempted"));return
            # Reserve as an active compute allocation before a start PUT so
            # all concurrent guardians/admissions include its full rate.
            row=lease.read();row["computeState"]="starting"
            if row.get("watchdogVersion")==watchdog.VERSION:
                raw,target=vast.renewable_forecast(lease.settings,row,acct["credit"],time.time())
                if target<=time.time():
                    atomic_json(file,dict(id=request["id"],instanceId=inst["id"],desired=desired,issuedAt=time.time(),outcome="rejected",reason="Current aggregate financial reserve cannot authorize compute"));return
                row.update(deadline=target,financialDeadline=raw)
            lease.write(row)
        check()
        row=dict(id=request["id"],instanceId=inst["id"],desired=desired,issuedAt=time.time(),outcome="unconfirmed")
        atomic_json(file,row)
        try:
            result=lease.client.request("v0/instances/"+str(inst["id"])+"/","PUT",dict(state=desired))
            row["outcome"]="accepted" if result.get("success") is True else "rejected"
            if row["outcome"]=="rejected":
                row["providerReason"]=vast.redacted_provider_error(json.dumps(result).encode()) or "provider success=false"
        except vast.ProviderRejected as error:
            row["outcome"]="rejected"
            row["providerStatus"]=error.status
            # Client already redacts provider response to non-secret diagnostic.
            row["providerReason"]=str(error)
        except vast.CloudUnavailable:
            pass # reconcile live state; no duplicate PUT
        atomic_json(file,row)


def restart_marker_command(remote,attempt):
    # The exact contract has already been observed stopped. Old PIDs/readiness
    # are invalid after container restart; preserve them as attempt diagnostics.
    # Repeated transport acknowledgement loss is idempotent.
    if not repair.ATTEMPT.fullmatch(attempt):raise ValueError("Invalid resume attempt")
    script="""set -eu
mkdir -p resume-archives
exec 9>resume-archives/lock
flock 9
archive=resume-archives/"""+attempt+"""
if [ ! -f "$archive/complete" ]; then
 mkdir -p "$archive"
 for f in done ready.json repairable.json bootstrap.log bootstrap.pid bootstrap-started; do
  if [ -e "$f" ]; then mv "$f" "$archive/$f"; fi
 done
 touch "$archive/complete"
fi
printf resumed"""
    return "cd "+shlex.quote(remote)+" && bash -c "+shlex.quote(script)


def wait_retained_compute(lease,path,check,wait,save,*,drained=lambda:None):
    """A single controller keeps the lease/guardian alive across a disk-only
    pause and an explicit same-contract resume. No scheduling policy here."""
    paused=False
    with (path/"inference.lock").open("a+") as lock:
        while True:
            check()
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);break
            except BlockingIOError:wait(.5)
        save(status="pausing",serviceState="draining")
        drained()
        while True:
            check();request=control_request(path)
            if not request:raise ValueError("Missing explicit compute control")
            try:inst=exact_instance(lease)
            except vast.TransientCloudUnavailable as error:
                save(status="connection-delayed",serviceNotice=str(error));wait(vast.Client.STATUS_INTERVAL);continue
            actual=inst.get("actual_status");desired=request["desired"]
            stopped=vast.retained_compute_stopped(inst)
            if stopped:
                # A sent but unconfirmed start can become billable at any
                # moment. Keep the full-rate forecast until settled.
                of=path/"compute-operation.json"
                old_op=json.loads(of.read_text()) if of.exists() else {}
                start_pending=desired=="running" and old_op.get("id")==request["id"] and old_op.get("outcome")!="rejected"
                if not start_pending:save_compute_state(lease,inst,"stopped")
                paused=True
                if desired=="stopped":
                    save(status="paused",serviceState="storage-only",connection=None,providerState="stopped",providerActualStatus=actual,serviceNotice="Previous resume failed; explicit resume required" if request.get("reason")=="resume-failed" else None)
                    # No expensive provider polling while a confirmed stopped
                    # disk waits overnight. The independent guardian keeps
                    # checking the actual account/floor/provider deadline.
                    while True:
                        check();fresh=control_request(path)
                        if fresh and fresh["desired"]!="stopped":break
                        wait(1)
                    continue
            if desired=="running" and paused and actual=="running" and inst.get("ssh_host") and inst.get("ssh_port"):
                save_compute_state(lease,inst,"running")
                save(status="resuming",providerState=actual,serviceState="authenticating")
                return inst
            if desired=="stopped" and actual=="running" and not paused:
                save(status="pausing",providerState=actual,serviceState="stopping-compute")
            if desired=="running":
                if not paused:raise ValueError("Resume requires verified stopped contract")
                save(status="resuming",providerState=actual,serviceState="waiting-for-same-gpu",serviceNotice=None)
            if actual in ("offline","unknown","exited") and not stopped and desired=="running":
                save(status="resume-blocked",providerState=actual,serviceNotice="Same contract host is unavailable; disk not replaced")
                wait(vast.Client.STATUS_INTERVAL);continue
            try:change_compute(lease,path,request,inst,check)
            except vast.TransientCloudUnavailable as error:
                save(status="connection-delayed",serviceNotice=str(error));wait(vast.Client.STATUS_INTERVAL);continue
            opfile=path/"compute-operation.json"
            op=json.loads(opfile.read_text()) if opfile.exists() else {}
            if op.get("id")==request["id"] and op.get("outcome") in ("rejected","unconfirmed") and inst.get("intended_status")!=desired:
                save(status="resume-blocked" if desired=="running" else "pause-blocked",providerState=actual,
                     serviceNotice="Provider transition rejected or unconfirmed; verifying same contract, explicit request can retry")
            wait(vast.Client.STATUS_INTERVAL)


def ensure_renewable_watchdog(lease,instance,ssh,check,wait,progress):
    row=lease.read()
    if row.get("watchdogVersion")!=watchdog.VERSION:return False
    # Owner's startup command is idempotent (process lock). Existing expired
    # terminal state is never overwritten, and no new provider contract.
    public_setup(ssh,"command -v flock >/dev/null && command -v awk >/dev/null && command -v nohup >/dev/null",check,wait,"renewable watchdog prerequisites",progress)
    public_setup(ssh,watchdog.onstart(row,authenticated=True),check,wait,"renewable watchdog launch",progress)
    while True:
        check();row=lease.read()
        actual=watchdog.parse_status(public_setup(ssh,watchdog.status_command(row),check,wait,"renewable watchdog receipt",progress),row)
        if actual=="terminal":raise vast.CloudUnavailable("Financial watchdog already terminal")
        if isinstance(actual,dict):
            with (lease.settings.root/"rental-admission.lock").open("a+") as lock:
                fcntl.flock(lock,fcntl.LOCK_EX)
                check();row=lease.read()
                vast.renewable_watchdog_update(lease,instance,row["deadline"])
            return True
        wait(2)


def run_lifecycle(lease,settings,path,state,attempt,remote,control,transport,base_check,check,save,setup_progress,*,ready=None,on_ready=None,initially_paused=False):
    ssh=transport.get("ssh")
    if ssh is None and not initially_paused:raise ValueError("Live transport missing")
    def progress(value):
        if isinstance(value,dict):
            local_attempt=path/"attempts"/state["currentAttempt"];local_attempt.mkdir(mode=0o700,parents=True,exist_ok=True)
            atomic_json(local_attempt/("bootstrap-failure.json" if value["state"]=="failed" else "bootstrap-log.json"),value)
            if value["state"]=="failed":save(bootstrapFailure=value)
            else:save(bootstrapLog=value)
        else:save(bootstrapState=value)
    while True:
        try:
            if initially_paused:
                initially_paused=False
                raise ComputePause()
            initial=ready;ready=None
            supervise(ssh,remote,path,attempt,check,lease.stop.wait,save,progress,setup_progress,ready=initial,**({"on_ready":on_ready} if on_ready is not None else {}))
        except ComputePause:
            # Drain existing requests before closing their shared transport.
            def drained():
                current=transport.get("ssh")
                if current is None:return
                with contextlib.suppress(OSError,subprocess.SubprocessError):
                    subprocess.run(current[:-1]+["-O","exit",current[-1]],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=2)
            while True:
                instance=wait_retained_compute(lease,path,base_check,lease.stop.wait,save,drained=drained)
                try:
                    conn=dict(ssh_host=instance["ssh_host"],ssh_port=instance["ssh_port"],senseNovaSocket=str(Path(control.name)/"s"))
                    ssh=local_ssh(conn,settings);transport["ssh"]=ssh
                    save(status="resuming",connection=conn)
                    authenticated_shell(ssh,base_check,lease.stop.wait,setup_progress)
                    # Re-arm the current shared financial deadline, which may
                    # have tightened while this disk was paused.
                    if not ensure_renewable_watchdog(lease,instance,ssh,base_check,lease.stop.wait,setup_progress):
                        vast.arm_instance_cutoff(settings,instance,lease.read()["deadline"])
                    checks="\n".join(state["sourceManifest"]["files"][name]+"  "+name for name in PUBLIC_BUNDLE)+"\n"
                    checks+=state["sessionConfigSHA256"]+"  session-config.json\n"
                    verified=public_setup(ssh,"cd "+shlex.quote(remote)+" && sha256sum -c -",base_check,lease.stop.wait,"retained source/config verification",setup_progress,checks.encode())
                    save(sourceVerifiedAt=time.time(),sourceVerification=verified.decode(errors="replace"))
                    attempt=uuid.uuid4().hex
                    marker=public_setup(ssh,restart_marker_command(remote,attempt),base_check,lease.stop.wait,"retained worker restart",setup_progress)
                    if marker.strip()!=b"resumed":raise vast.CloudUnavailable("Unexpected retained worker restart receipt")
                    save(status="installing",currentAttempt=attempt,serviceState="reloading-retained-model",readiness=None)

                    break
                except (SSHHostFailure,RemoteSetupFailure,ValueError) as error:
                    base_check()
                    save(status="resume-blocked",serviceNotice=str(error))
                    # A failed authenticated restart must not destroy qualified
                    # artifacts or keep idle compute billed. Stop this exact
                    # contract, then wait for a new explicit owner resume.
                    with (path/"compute-control.lock").open("a+") as lock:
                        fcntl.flock(lock,fcntl.LOCK_EX)
                        request=dict(schema=1,id=uuid.uuid4().hex,desired="stopped",instanceId=instance["id"],requestedAt=time.time(),reason="resume-failed")
                        atomic_json(path/"compute-control.json",request)
                    continue


def start(data,offer_id,rate,seconds=None,context_tokens=None,*,disk=20,network=10,qualify_persistent=False,migrate_from=None,migration_id=None,min_gpu_ram=None,gpu_names=None,max_rate=None,migration_direct_weights=False):
    """Explicit CLI only; no automatic jobs or automatic rebids."""
    if context_tokens is not None and (type(context_tokens) is not int or context_tokens<1):raise ValueError("Explicit context size must be positive")
    data=Path(data);settings=vast.Settings(data);key=uuid.uuid4().hex
    from sensenova_migrate import collect,install,qualified,retire_source,session as migration_source
    migration=None;admission_lock=None;prior_migration=None
    if migration_direct_weights and migrate_from is None:raise ValueError("Direct pinned weight transfer mode is for explicit migration")
    if gpu_names is not None and (offer_id is not None or not isinstance(gpu_names,list) or not gpu_names or any(not isinstance(n,str) or not n.strip() for n in gpu_names)):raise ValueError("Choose provider GPU names only for atomic price selection")
    if max_rate is not None:
        import math
        if offer_id is not None or type(max_rate) not in (int,float) or not math.isfinite(max_rate) or max_rate<=0:raise ValueError("Invalid authorized GPU price")
    if migrate_from is not None:
        if migration_id is None or (offer_id is None and (gpu_names is None or max_rate is None)) or not qualify_persistent:raise ValueError("Migration needs a durable ID, exact offer or explicitly authorized model/price selection, and full public qualification")
        old_path,old_state,old_lease=migration_source(data,migrate_from)
        if context_tokens is not None and context_tokens!=old_state.get("contextTokens"):raise ValueError("Migration cannot silently change the authorized context size")
        context_tokens=old_state.get("contextTokens");key=check_id(migration_id)
        if key==migrate_from:raise ValueError("Source and destination session must differ")
        migration=dict(sourceSession=migrate_from,sourceInstance=old_lease["id"],requestId=key,offerId=offer_id,rate=rate,gpuNames=gpu_names,maxRate=max_rate)
    elif migration_id is not None:raise ValueError("Migration request ID needs a source session")
    source_manifest,bundle=repair.source_bundle(__file__,PUBLIC_BUNDLE) # committed/pushed bytes, before any rental
    attempt=uuid.uuid4().hex
    path=sessions(data)/key;path.mkdir(mode=0o700,parents=True,exist_ok=migration is not None)
    if migration is not None:
        admission_lock=(path/"migration-admission.lock").open("a+")
        try:fcntl.flock(admission_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            admission_lock.close();raise ValueError("This migration request is already active") from None
        if (path/"vast-lease.json").exists():
            admission_lock.close();raise ValueError("This exact migration already has a rental receipt; no second contract may be created")
        if (path/"session.json").exists():
            prior_migration=json.loads((path/"session.json").read_text())
            if prior_migration.get("migration")!=migration:
                admission_lock.close();raise ValueError("Migration request identity conflicts")
    profile=session_profile(offer_id,rate,seconds,disk,network)
    if min_gpu_ram is not None:
        if type(min_gpu_ram) is not int or min_gpu_ram<8000:raise ValueError("Invalid authorized GPU memory")
        profile["quotePolicy"]["minGpuRam"]=min_gpu_ram
    if gpu_names is not None:profile["quotePolicy"]["gpuNames"]=gpu_names
    if max_rate is not None:profile["quotePolicy"]["maxRate"]=max_rate
    state=dict(id=key,status="starting",profile=profile,contextTokens=context_tokens,modelRevision=MODEL_REV,runtimeRevision=RUNTIME_REV,created=time.time(),sourceManifest=source_manifest,currentAttempt=attempt,retainDiskControl=True)
    if migration:
        state["migration"]=migration;state["migrationWeightsMode"]="direct-pinned-download" if migration_direct_weights else "verified-local-cache"
        if prior_migration:state["migrationPriorStage"]={k:prior_migration[k] for k in ("updated","migrationProgress","migrationWeightsMode","status") if k in prior_migration}
    atomic_json(path/"session.json",state)
    lease=vast.Lease(settings,path)
    def base_check():
        if lease.stop.is_set() or (path/"stop").exists() or vast.shared_stop_fact(settings):raise vast.CloudUnavailable("SenseNova session stopped")
        row=lease.read()
        if row and state.get("instanceId") is not None and (row.get("state")!="active" or row.get("id")!=state["instanceId"]):raise vast.CloudUnavailable("SenseNova rental no longer active")
        if row and time.time()>=row["deadline"]:
            planned=row.get("sessionDeadline") is not None and row["sessionDeadline"]<=row["deadline"]
            raise vast.CloudUnavailable("Explicit SenseNova session duration ended" if planned else "Verified provider/financial rental deadline reached")
    def check():
        base_check()
        request=control_request(path)
        if request and request["desired"]=="stopped" and state.get("readiness") and not state.get("repairableFailure"):
            raise ComputePause()
    def save(**fields):
        state.update(fields,updated=time.time());atomic_json(path/"session.json",state)
    control=ssh=None;transport={}
    try:
        if migration:
            save(status="staging-public-cache",setupPhase="Validating public source artifacts before rental admission")
            def staged(name,n,total):save(setupPhase="Staging verified public cache before rental",migrationProgress=dict(artifact=name,bytes=n,total=total))
            saved=collect(data,migrate_from,send=send,ssh_args=local_ssh,check=base_check,wait=lease.stop.wait,progress=staged,include_weights=not migration_direct_weights)
            save(migrationSourceReceipt=saved)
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
        ensure_renewable_watchdog(lease,instance,ssh,check,lease.stop.wait,setup_progress)
        save(setupPhase="public bootstrap bundle")
        public_setup(ssh,"mkdir -p "+remote+" && cd "+remote+" && tar -xf -",check,lease.stop.wait,
                     "public bootstrap bundle",setup_progress,bundle)
        checks="\n".join(source_manifest["files"][name]+"  "+name for name in PUBLIC_BUNDLE)+"\n"
        verified=public_setup(ssh,"cd "+shlex.quote(remote)+" && sha256sum -c -",check,lease.stop.wait,"public bootstrap source hashes",setup_progress,checks.encode())
        save(sourceVerifiedAt=time.time(),sourceVerification=verified.decode(errors="replace"))
        config=json.dumps(dict(contextTokens=context_tokens,qualifyPersistent=qualify_persistent)).encode()
        save(sessionConfigSHA256=hashlib.sha256(config).hexdigest())
        save(setupPhase="public session configuration")
        public_setup(ssh,"cd "+remote+" && cat > session-config.json",check,lease.stop.wait,
                     "public session configuration",setup_progress,config)
        save(setupPhase="verified public model/build cache")
        def cache_progress(name,n,total):save(setupPhase="Uploading public immutable cache",migrationProgress=dict(artifact=name,bytes=n,total=total))
        restored=install(data,ssh,remote,(lease.read().get("quoteDetails") or {}).get("compute_cap"),send=send,check=check,wait=lease.stop.wait,progress=cache_progress,include_weights=not migration_direct_weights)
        save(publicCacheRestored=restored,setupPhase="public model and runtime bootstrap")
        transport["ssh"]=ssh
        def migrated_ready(current_ssh,receipt):
            if not migration:
                if state.get("publicBuildCacheCaptured") or not restored:return
                # The existing public weight cache was used on this rental.
                # Cache only the native build missing for this target ABI.
                save(status="ready",readiness=receipt)
                try:
                    saved=collect(data,key,send=send,ssh_args=local_ssh,check=check,wait=lease.stop.wait,progress=cache_progress,include_weights=False)
                    save(publicBuildCacheCaptured=saved)
                except (OSError,ValueError,vast.CloudUnavailable) as error:
                    check();save(migrationCacheNotice="Ready; native public build cache capture pending: "+str(error))
                return
            if state.get("migrationQualified"):return
            proof=json.loads(public_setup(current_ssh,"cd "+shlex.quote(remote)+" && cat qualification.json",check,lease.stop.wait,"verify migration full CUDA qualification",setup_progress))
            qualified(proof)
            atomic_json(path/"migration-qualification.json",proof)
            save(migrationQualified=True,migrationQualification=proof.get("fullArticulationCapacity"))
            try:
                retired=retire_source(data,migrate_from,migration["sourceInstance"],key,proof)
                save(migrationSourceRetirement=retired)
            except (OSError,ValueError,vast.CloudUnavailable) as error:
                check();save(migrationSourceRetirementPending=str(error))
            save(status="ready",readiness=receipt)
            try:
                # Capture only a missing compatible public build for future price-selected GPUs.
                saved=collect(data,key,send=send,ssh_args=local_ssh,check=check,wait=lease.stop.wait,progress=cache_progress,include_weights=False)
                save(migrationDestinationCache=saved)
            except (OSError,ValueError,vast.CloudUnavailable) as error:
                check();save(migrationCacheNotice="Destination is qualified; public build cache capture pending: "+str(error))
        run_lifecycle(lease,settings,path,state,attempt,remote,control,transport,base_check,check,save,setup_progress,**({"on_ready":migrated_ready} if migration or restored else {}))
    except (KeyboardInterrupt,vast.CloudUnavailable) as exc:
        save(status="stopping",reason=str(exc) or "Owner stopped session")
    except BaseException:
        save(status="failed",reason="SenseNova qualification failed")
        raise
    finally:
        ssh=transport.get("ssh",ssh)
        if ssh and control:
            with contextlib.suppress(OSError,subprocess.SubprocessError):
                subprocess.run(ssh[:-1]+["-O","exit",ssh[-1]],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=2)
        if control:
            with contextlib.suppress(OSError):control.cleanup()
        if migration and lease.read() is None:
            save(status="migration-blocked",released=False,reason=state.get("reason") or "Public migration failed before rental admission")
        else:
            released=lease.finish()
            save(status="released" if released else "release-pending",released=released)
        if admission_lock is not None:admission_lock.close()
    return key

def process_record(pid):
    """Stable PID identity, not a process-name substring."""
    if type(pid) is not int or pid<=1:raise ValueError("Invalid process identity")
    def field(name):
        return subprocess.check_output(["/bin/ps","-ww","-p",str(pid),"-o",name+"="],text=True).strip()
    created=field("lstart");command=field("command");status=field("stat")
    if created!=field("lstart") or not command:raise ValueError("Process identity changed")
    cwd=None
    try:
        rows=subprocess.check_output(["/usr/sbin/lsof","-a","-p",str(pid),"-d","cwd","-Fn"],text=True,stderr=subprocess.DEVNULL).splitlines()
        cwd=next((line[1:] for line in rows if line.startswith("n")),None)
    except (OSError,subprocess.SubprocessError):pass
    return dict(pid=pid,created=created,command=command,status=status,cwd=cwd)


def verified_legacy_scripts(controller,guardian,source,*,previous_commit=None):
    # A matching argv alone cannot authorize retiring an unrelated Python
    # process; prove the actual old scripts belong to the same pushed repo.
    def script(record,name):
        args=shlex.split(record["command"])
        raw=next((x for x in args if Path(x).name==name),None)
        if not raw:raise ValueError("Legacy script identity missing")
        script=Path(raw)
        if not script.is_absolute():
            if not record.get("cwd"):raise ValueError("Legacy process working directory unavailable")
            script=Path(record["cwd"])/script
        return script.resolve()
    c=script(controller,"remote_sensenova.py");g=script(guardian,"vast_compute.py")
    if g.parent!=c.parent:raise ValueError("Legacy controller and guardian releases differ")
    if previous_commit is None:
        repo=c.parent.parents[1];commit=repair.git(repo,"rev-parse","HEAD")
    else:
        # Operational releases may be immutable exported source trees,
        # without .git. The owner supplies the exact prior reachable commit;
        # verify both actual process script bytes against that commit in
        # this replacement checkout, never trust a path or hash alone.
        repo=Path(__file__).resolve().parents[2];commit=previous_commit
    manifest,contents=repair.verified_source(repo,commit,("remote_sensenova.py","vast_compute.py"))
    if manifest["originSha256"]!=source["originSha256"] or any((c.parent/name).read_bytes()!=blob for name,blob in contents.items()):
        raise ValueError("Legacy process scripts do not match exact pushed source")
    return manifest


def legacy_process_matches(record,role,data,path,state,row):
    args=shlex.split(record["command"])
    expected="remote_sensenova.py" if role=="controller" else "vast_compute.py"
    if not args or "python" not in Path(args[0]).name.casefold():return False
    script=next((i for i,arg in enumerate(args) if Path(arg).name==expected),None)
    if script is None:return False
    if role=="controller":
        # Exact legacy invocation uses public controller script and the data
        # path recorded by this session's owner. Contract PID comes from receipt.
        return script+1<len(args) and Path(args[script+1]).resolve()==Path(data).resolve() and record["pid"]==row["controllerPid"]
    return args[script+1:]==["guardian",str(Path(data)),str(path),row["label"]]


def same_process(before,after):
    return all(before[k]==after[k] for k in ("pid","created","command")) and before.get("cwd")==after.get("cwd")


def freeze_legacy(record,check,inspect=process_record,send_signal=os.kill):
    check()
    if not same_process(record,inspect(record["pid"])):raise ValueError("Legacy process identity changed")
    send_signal(record["pid"],signal.SIGSTOP)
    while True:
        current=inspect(record["pid"])
        if not same_process(record,current):raise ValueError("Legacy process identity changed")
        if "T" in current["status"]:return
        check();time.sleep(.05)


def takeover_legacy(lease,path,state,controller,guardian,check,*,inspect=process_record,send_signal=os.kill,expected=None,retained_instance=None):
    """One-time migration from the pre-lifecycle code, whose finally always
    destroys the rental. Old guardian remains live until new guard has proven
    fresh account/contract ownership. No remote worker signals are sent."""
    row=lease.read()
    if retained_instance is None:
        if row.get("retainDisk") or state.get("retainDiskControl"):raise ValueError("Not a pre-lifecycle session")
    elif not (row.get("retainDisk") and state.get("retainDiskControl") and retained_instance.get("id")==row["id"]
              and vast.retained_compute_stopped(retained_instance)):
        raise ValueError("Retained controller replacement requires verified stopped contract")
    c=inspect(controller);g=inspect(guardian)
    if expected and (not same_process(expected[0],c) or not same_process(expected[1],g)):raise ValueError("Legacy preflight process changed")
    if controller==guardian or controller==os.getpid() or guardian==os.getpid():raise ValueError("Invalid distinct legacy process identities")
    if not legacy_process_matches(c,"controller",lease.settings.data,path,state,row) or not legacy_process_matches(g,"guardian",lease.settings.data,path,state,row):
        raise ValueError("Legacy process command does not match the exact session and lease")
    receipt=path/"adoption.json";frozen=[];changed=False;committed=False
    lockfile=path/"adoption.lock"
    with lockfile.open("a+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        check()
        began=time.time()
        if receipt.exists():
            prior=json.loads(receipt.read_text())
            if prior.get("status")=="preparing":raise ValueError("Previous custody transfer is unresolved")
            history=path/"adoptions";history.mkdir(mode=0o700,exist_ok=True)
            atomic_json(history/(uuid.uuid4().hex+".json"),prior)
        atomic_json(receipt,dict(status="preparing",controller=controller,guardian=guardian,newController=os.getpid(),instanceId=row["id"],at=began))
        try:
            # Put a potentially interrupted freeze into rollback bookkeeping
            # BEFORE signaling. The original independent guardian remains live.
            frozen.append(c);freeze_legacy(c,check,inspect,send_signal)
            check()
            with (lease.settings.root/"rental-admission.lock").open("a+") as admission:
                fcntl.flock(admission,fcntl.LOCK_EX)
                check();current=lease.read()
                if current["id"]!=row["id"] or current["controllerPid"]!=controller or current["state"]!="active":
                    raise ValueError("Legacy lease ownership changed")
                current["controllerPid"]=os.getpid()
                if retained_instance is None:
                    current.update(retainDisk=True,diskGB=state["profile"]["diskGB"],computeState="running",
                                   quotedStorageCost=(current.get("quoteDetails") or {}).get("storage_cost"))
                lease.write(current);changed=True
            # Old guardian reads the now-new controller PID each iteration;
            # it continues checking real balance during this overlap.
            lease.start_guard(preserve_marker=True)
            heartbeat=path/"guardian-ready.json"
            while True:
                check()
                if lease.guardian.poll() is not None:raise RuntimeError("Replacement guardian exited before ownership verification")
                if heartbeat.exists():
                    h=json.loads(heartbeat.read_text())
                    if (h.get("guardianPid")==lease.guardian.pid and h.get("controllerPid")==os.getpid() and
                            h.get("instanceId")==row["id"] and h.get("label")==row["label"] and
                            h.get("credit",0)>vast.FLOOR and h.get("verifiedAt",0)>=began and h.get("deadline",0)<=lease.read()["deadline"]+1e-6):break
                time.sleep(.25)
            # There is no guard-free interval: new guardian is billing-verified
            # before the exact old guardian can be frozen/retired.
            check();frozen.append(g);freeze_legacy(g,check,inspect,send_signal)
            check()
            if lease.guardian.poll() is not None:raise RuntimeError("Replacement guardian not alive")
            for before in frozen:
                current=inspect(before["pid"])
                if not same_process(before,current) or "T" not in current["status"]:
                    raise RuntimeError("Legacy process unexpectedly changed before guarded transfer")
            atomic_json(receipt,dict(status="committed",controller=controller,guardian=guardian,newController=os.getpid(),
                                        newGuardian=lease.guardian.pid,instanceId=row["id"],at=time.time()))
            committed=True
            # The old controller's finally destroys the contract, so only
            # after committed guarded ownership retire these frozen local PIDs.
            cleanup=[]
            for before in frozen:
                try:
                    current=inspect(before["pid"])
                    if not same_process(before,current) or "T" not in current["status"]:
                        raise RuntimeError("Legacy process changed after guarded transfer")
                    send_signal(before["pid"],signal.SIGKILL)
                except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as error:
                    cleanup.append(dict(pid=before["pid"],error=type(error).__name__))
            final=json.loads(receipt.read_text());final["cleanupPending"]=cleanup;atomic_json(receipt,final)
            return final
        except BaseException:
            if not committed:
                # Keep legacy ownership whenever the shared floor has not
                # already made the lease terminal. No GPU operation to undo.
                if lease.guardian and lease.guardian.poll() is None:
                    lease.guardian.kill()
                if changed:
                    with (lease.settings.root/"rental-admission.lock").open("a+") as admission:
                        fcntl.flock(admission,fcntl.LOCK_EX)
                        current=lease.read()
                        if current and current.get("state")=="active" and current["id"]==row["id"]:
                            current["controllerPid"]=controller
                            for name in ("retainDisk","diskGB","computeState","quotedStorageCost"):
                                if name in row:current[name]=row[name]
                                else:current.pop(name,None)
                            lease.write(current)
                for before in reversed(frozen):
                    with contextlib.suppress(OSError,ValueError,subprocess.SubprocessError):
                        if same_process(before,inspect(before["pid"])):send_signal(before["pid"],signal.SIGCONT)
                atomic_json(receipt,dict(status="rolled-back",instanceId=row["id"],at=time.time()))
            raise


def adopt(data,key,controller,guardian):
    """Explicit owner-requested one-time migration; preserve loaded worker."""
    data=Path(data);settings=vast.Settings(data);key=check_id(key);path=sessions(data)/key
    source,_=repair.source_bundle(__file__,PUBLIC_BUNDLE)
    state=json.loads((path/"session.json").read_text());lease=vast.Lease(settings,path);row=lease.read()
    if not row or row.get("state")!="active" or row.get("id")!=state.get("instanceId") or state.get("status")!="ready":
        raise ValueError("Adoption requires the exact qualified ready contract")
    if row.get("retainDisk") or state.get("retainDiskControl"):raise ValueError("Session already has retained-disk supervisor")
    remote=REMOTE+"/"+key
    control=tempfile.TemporaryDirectory(prefix="biome-sn-",dir="/tmp")
    transport={};owned=False
    def base_check():
        current=lease.read()
        if (lease.stop.is_set() or lease.marker.exists() or (path/"stop").exists() or vast.shared_stop_fact(settings)
                or not current or current.get("state")!="active" or current.get("id")!=row["id"] or time.time()>=current["deadline"]):
            raise vast.CloudUnavailable("Existing SenseNova contract no longer authorized")
    def check():
        base_check()
        request=control_request(path)
        if request and request["desired"]=="stopped" and state.get("readiness") and not state.get("repairableFailure"):raise ComputePause()
    def save(**fields):
        state.update(fields,updated=time.time());atomic_json(path/"session.json",state)
    def progress(phase,error):
        if owned:save(setupPhase=phase,setupTransportDelay=error)
    try:
        base_check();expected=(process_record(controller),process_record(guardian))
        legacy_source=verified_legacy_scripts(*expected,source)
        inst=exact_instance(lease)
        if inst.get("actual_status")!="running":raise ValueError("Existing GPU is not running")
        conn=dict(ssh_host=inst["ssh_host"],ssh_port=inst["ssh_port"],senseNovaSocket=str(Path(control.name)/"s"))
        ssh=local_ssh(conn,settings);transport["ssh"]=ssh
        authenticated_shell(ssh,base_check,lease.stop.wait,progress)
        # Read only the public installation files and existing readiness.
        checks="\n".join(state["sourceManifest"]["files"][name]+"  "+name for name in PUBLIC_BUNDLE)+"\n"
        public_setup(ssh,"cd "+shlex.quote(remote)+" && sha256sum -c -",base_check,lease.stop.wait,"legacy source verification",progress,checks.encode())
        cfg=public_setup(ssh,"cd "+shlex.quote(remote)+" && cat session-config.json",base_check,lease.stop.wait,"legacy public config",progress)
        config=json.loads(cfg)
        if set(config)!={"contextTokens","qualifyPersistent"} or config["contextTokens"]!=state.get("contextTokens") or type(config["qualifyPersistent"]) is not bool:
            raise ValueError("Legacy public configuration cannot be verified")
        command="cd "+shlex.quote(remote)+' && test ! -f done && kill -0 "$(cat bootstrap.pid)" && bash -c "exec 3<>/dev/tcp/127.0.0.1/18777" && cat ready.json'
        live=json.loads(public_setup(ssh,command,base_check,lease.stop.wait,"legacy loaded worker",progress))
        if live!=state["readiness"] or live.get("event")!="ready" or live.get("mode")!=PACKED_MODE:
            raise ValueError("Existing loaded model readiness differs from local receipt")
        # No inference or remote start/stop has occurred. Transfer only the
        # verified local controller/watchdog identities.
        with (path/"inference.lock").open("a+") as exclusive:
            while True:
                base_check()
                try:fcntl.flock(exclusive,fcntl.LOCK_EX|fcntl.LOCK_NB);break
                except BlockingIOError:lease.stop.wait(.5)
            custody=takeover_legacy(lease,path,state,controller,guardian,base_check,expected=expected)
            owned=True
            save(retainDiskControl=True,controllerSourceManifest=source,legacyControllerSource=legacy_source,connection=conn,sessionConfigSHA256=hashlib.sha256(cfg).hexdigest(),
                 adopted=custody,status="ready",serviceNotice=None)
        run_lifecycle(lease,settings,path,state,state["currentAttempt"],remote,control,transport,base_check,check,save,progress,ready=live)
    except (KeyboardInterrupt,vast.CloudUnavailable) as exc:
        if not owned:raise
        save(status="stopping",reason=str(exc) or "Owner stopped session")
    finally:
        if transport.get("ssh"):
            ssh=transport["ssh"]
            with contextlib.suppress(OSError,subprocess.SubprocessError):
                subprocess.run(ssh[:-1]+["-O","exit",ssh[-1]],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=2)
        control.cleanup()
        if owned:
            released=lease.finish()
            save(status="released" if released else "release-pending",released=released)
    return key


def reconcile_stopped_receipt(data,key):
    """Refresh normalized presentation from a fresh stopped-contract proof.
    No compute mutation and no controller replacement."""
    data=Path(data);settings=vast.Settings(data);path=sessions(data)/check_id(key)
    lease=vast.Lease(settings,path)
    with (path/"compute-control.lock").open("a+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        state=json.loads((path/"session.json").read_text());row=lease.read()
        request=control_request(path)
        if (not request or request.get("desired")!="stopped" or not row or row.get("state")!="active"
            or not row.get("retainDisk") or row.get("computeState")!="stopped" or state.get("status")!="paused"
            or not state.get("retainDiskControl") or row["id"]!=state.get("instanceId")
            or request.get("instanceId")!=row["id"] or vast.shared_stop_fact(settings)):
            raise ValueError("No exact paused retained contract to reconcile")
        inst=exact_instance(lease)
        if not vast.retained_compute_stopped(inst):raise ValueError("Provider no longer confirms retained stop")
        if control_request(path)!=request or vast.shared_stop_fact(settings) or lease.read().get("state")!="active":
            raise ValueError("Contract or compute request changed")
        state.update(providerState="stopped",providerActualStatus=inst["actual_status"],providerStopVerifiedAt=time.time())
        atomic_json(path/"session.json",state)
        return {k:state[k] for k in ("id","instanceId","status","providerState","providerActualStatus","providerStopVerifiedAt")}


def recover_stopped_controller(data,key,controller,guardian,*,previous_commit=None):
    """Replace an obsolete local controller only after provider-confirmed stop.
    Keep exact existing disk, watchdog, and schedule; do not send a start/stop."""
    data=Path(data);settings=vast.Settings(data);key=check_id(key);path=sessions(data)/key
    source,_=repair.source_bundle(__file__,PUBLIC_BUNDLE)
    state=json.loads((path/"session.json").read_text());lease=vast.Lease(settings,path);row=lease.read()
    request=control_request(path)
    operation=json.loads((path/"compute-operation.json").read_text())
    if (not row or row.get("state")!="active" or not row.get("retainDisk") or not state.get("retainDiskControl")
        or row.get("id")!=state.get("instanceId") or state.get("status") not in ("pausing","connection-delayed","paused")
        or not state.get("readiness") or not request or request.get("desired")!="stopped"
        or operation.get("id")!=request.get("id") or operation.get("instanceId")!=row["id"]
        or operation.get("desired")!="stopped" or operation.get("outcome") not in ("accepted","unconfirmed")):
        raise ValueError("No exact retained stopped-session custody proof")
    if state.get("sourceManifest",{}).get("files")!={k:source["files"][k] for k in PUBLIC_BUNDLE}:
        raise ValueError("Installed public source differs; do not replace a retained controller blindly")
    control=tempfile.TemporaryDirectory(prefix="biome-sn-",dir="/tmp")
    transport={};owned=False
    def base_check():
        current=lease.read()
        if (lease.stop.is_set() or lease.marker.exists() or (path/"stop").exists() or vast.shared_stop_fact(settings)
                or not current or current.get("state")!="active" or current.get("id")!=row["id"] or time.time()>=current["deadline"]):
            raise vast.CloudUnavailable("Existing retained contract no longer authorized")
    def check():
        base_check()
        r=control_request(path)
        if r and r["desired"]=="stopped" and state.get("readiness") and not state.get("repairableFailure"):raise ComputePause()
    def custody_check():
        base_check()
        if control_request(path)!=request:raise ValueError("Compute request changed during controller custody")
    def save(**fields):
        state.update(fields,updated=time.time());atomic_json(path/"session.json",state)
    def progress(phase,error):
        save(setupPhase=phase,setupTransportDelay=error)
    try:
        custody_check()
        expected=(process_record(controller),process_record(guardian))
        previous=verified_legacy_scripts(*expected,source,previous_commit=previous_commit)
        inst=exact_instance(lease)
        if not vast.retained_compute_stopped(inst):raise ValueError("Provider has not verified retained disk stop")
        # The old controller may hold inference.lock for its entire paused wait.
        # No new inference is admitted while the durable stop request exists.
        # The existing guarded PID custody protocol freezes it before takeover.
        custody=takeover_legacy(lease,path,state,controller,guardian,custody_check,
                                expected=expected,retained_instance=inst)
        owned=True
        save_compute_state(lease,inst,"stopped")
        save(status="paused",serviceState="storage-only",connection=None,providerState="stopped",providerActualStatus=inst["actual_status"],
             controllerSourceManifest=source,previousControllerSource=previous,adopted=custody)
        run_lifecycle(lease,settings,path,state,state["currentAttempt"],REMOTE+"/"+key,control,transport,
                      base_check,check,save,progress,initially_paused=True)
    except (KeyboardInterrupt,vast.CloudUnavailable) as exc:
        if not owned:raise
        save(status="stopping",reason=str(exc) or "Owner stopped session")
    finally:
        if transport.get("ssh"):
            ssh=transport["ssh"]
            with contextlib.suppress(OSError,subprocess.SubprocessError):
                subprocess.run(ssh[:-1]+["-O","exit",ssh[-1]],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=2)
        control.cleanup()
        if owned:
            released=lease.finish()
            save(status="released" if released else "release-pending",released=released)
    return key


class RemoteDecisionProvider:
    """The same predict(payload) contract as LocalDecisionProvider, through SSH only."""
    def __init__(self,data,session_id):
        self.data=Path(data);self.id=check_id(session_id);self.path=sessions(data)/self.id
        self.decision_trace_id=uuid.uuid4().hex
    def state(self):
        return json.loads((self.path/"session.json").read_text())
    def predict(self,payload):
        state=self.state();request=control_request(self.path)
        if state.get("status")!="ready" or (request and request["desired"]=="stopped"):
            raise vast.CloudUnavailable("SenseNova compute is not ready")
        with (self.path/"inference.lock").open("a+") as lock:
            fcntl.flock(lock,fcntl.LOCK_SH)
            request=control_request(self.path)
            if request and request["desired"]=="stopped":raise vast.CloudUnavailable("SenseNova compute is paused or draining")
            return self._predict(payload)
    def _predict(self,payload):
        settings=vast.Settings(self.data);state=self.state();lease=json.loads((self.path/"vast-lease.json").read_text())
        if state.get("status")!="ready" or lease.get("state")!="active" or time.time()>=lease["deadline"] or vast.shared_stop_fact(settings) or (self.path/"stop").exists():
            raise vast.CloudUnavailable("No active authorized SenseNova shadow session")
        ssh=local_ssh(state["connection"],settings)
        # The payload enters curl on stdin and never appears in a command line,
        # environment, remote file or public HTTP route.
        rid=uuid.uuid4().hex;did=self.decision_trace_id
        target=(self.path/"vast-lease.json",lease,state["connection"])
        payload,pins,images=inference_observations.prepare(payload,target)
        cmd="curl -fsS -H 'Content-Type: application/json' -H 'SenseNova-Danger-Zone-Images: true' -H 'TypeSafe-Danger-Zone-Images: true' -H 'X-Biome-SenseNova-Request-ID: "+rid+"' -H 'X-Biome-SenseNova-Decision-ID: "+did+"' --data-binary @- http://127.0.0.1:18777/v1/decisions"
        cmd,data=inference_observations.transport(cmd,payload,pins)
        directory=self.path/"inference-receipts"
        row=dict(schema=1,stage="controller-transport",status="submitted",sessionId=self.id,
            instanceId=lease.get("id"),attempt=state.get("currentAttempt"),
            requestId=rid,decisionTraceId=did,startedAt=time.time(),shape=request_shape(payload,len(data)),
            model=dict(modelRevision=state.get("modelRevision",MODEL_REV),runtimeRevision=state.get("runtimeRevision",RUNTIME_REV),
                quantization="Q8_0",projector="F16",contextLimit=state.get("contextTokens")))
        persist_receipt(directory,row)
        start=time.monotonic()
        try:
            inference_observations.verify(images)
            result=json.loads(send(ssh,cmd,data,timeout=max(1,lease["deadline"]-time.time())))
            inference_observations.verify(images)
            result.setdefault("transportMetrics",{}).update(wallSeconds=time.monotonic()-start,
                requestId=rid,decisionTraceId=did)
            if "answers" not in result:raise ValueError("Unexpected SenseNova structured result")
            row["status"]="complete";row["usage"]=usage_metadata(result)
            metrics=result.get("providerMetrics") or {}
            row["worker"]={k:metrics[k] for k in ("workerInstance","workerPid","sequence","modelLoadSeconds",
                         "wallSeconds","requestId","decisionTraceId") if k in metrics}
            if metrics.get("requestId")==rid and metrics.get("decisionTraceId")==did:
                native=metrics.get("diagnostic") or {}
                row["nativeReceipt"]={k:native[k] for k in ("stage","status","attempt","shape","nativeAllocator","startupAllocator",
                    "nativeDiagnostics","nativeError","gpu","inferredAllocation","usage","workerExitCode",
                    "elapsedSeconds","startedAt","finishedAt","persisted") if k in native}
            return result
        except Exception as error:
            row["status"]="failed";row["errorType"]=type(error).__name__
            # One read-only metadata receipt lookup; never reissue inference.
            # The worker may have persisted an OOM while the HTTP response failed.
            try:
                remote=REMOTE+"/"+self.id+"/inference-receipts/"+rid+".json"
                raw=send(ssh,"cat "+shlex.quote(remote),timeout=8,phase="owned inference metadata receipt")
                receipt=json.loads(raw)
                if (receipt.get("schema")==1 and receipt.get("sessionId")==self.id and
                    receipt.get("requestId")==rid and receipt.get("decisionTraceId")==did):
                    row["nativeReceipt"]={k:receipt[k] for k in ("stage","status","attempt","workerInstance",
                        "workerPid","sequence","shape","nativeAllocator","startupAllocator","nativeDiagnostics","nativeError",
                        "gpu","inferredAllocation","usage","workerExitCode","workerExitBeforeClose","failureDisposition","elapsedSeconds","startedAt","finishedAt") if k in receipt}
            except Exception:row["nativeReceiptUnavailable"]=True
            native=row.get("nativeReceipt") or {}
            if native.get("status")=="rejected" and (native.get("nativeError") or {}).get("code")=="invalid_input":
                from sensenova_media import ProviderInputRejected
                row["status"]="rejected";row["errorType"]="ProviderInputRejected"
                raise ProviderInputRejected(rid,native.get("shape")) from error
            raise
        finally:
            row["finishedAt"]=time.time();row["elapsedSeconds"]=time.monotonic()-start
            persist_receipt(directory,row)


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
            row={k:j[k] for k in ("id","status","gpu","rate","created","updated","readiness","reason","released","currentAttempt","repairableFailure","repairNotice","repairRequestId","serviceState","setupPhase","providerState","serviceNotice","retainDiskControl","migration","migrationWeightsMode","migrationPriorStage","migrationProgress","migrationSourceReceipt","migrationQualified","migrationQualification","migrationSourceRetirement","migrationSourceRetirementPending","publicCacheRestored","publicBuildCacheCaptured","migrationCacheNotice") if k in j}
            receipt=f.parent/"vast-lease.json"
            if receipt.exists():
                live=json.loads(receipt.read_text())
                for k in ("deadline","sessionDeadline","computeState","storageHourly","storageEstimate","computeVerifiedAt","providerDeadline","financialDeadline","watchdogDeadline","watchdogVerifiedAt"):
                    if k in live:row[k]=live[k]
            rows.append(row)
        except (OSError,ValueError):continue
    return sorted(rows,key=lambda x:x.get("created",0),reverse=True)

def main():
    parser=argparse.ArgumentParser();parser.add_argument("data",type=Path)
    selection=parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--offer-id",type=int);selection.add_argument("--cheapest",action="store_true");selection.add_argument("--pause-compute",metavar="SESSION_ID");selection.add_argument("--resume-compute",metavar="SESSION_ID");selection.add_argument("--adopt",metavar="SESSION_ID");selection.add_argument("--recover-stopped-controller",metavar="SESSION_ID");selection.add_argument("--reconcile-stopped-receipt",metavar="SESSION_ID");parser.add_argument("--legacy-controller",type=int);parser.add_argument("--legacy-guardian",type=int);parser.add_argument("--previous-controller-commit")
    parser.add_argument("--rate",type=float);parser.add_argument("--seconds",type=float,help="Optional explicit owner session duration; otherwise use the provider/financial deadline");parser.add_argument("--context-tokens",type=int,help="Optional explicit cap; native engine otherwise sizes itself to the actual input")
    parser.add_argument("--qualify-persistent",action="store_true",help="Run split/packed text, eye, and full synthetic Room parity before serving")
    parser.add_argument("--migrate-from");parser.add_argument("--migration-id");parser.add_argument("--min-gpu-ram",type=int);parser.add_argument("--gpu-name",action="append");parser.add_argument("--max-rate",type=float);parser.add_argument("--migration-direct-weights",action="store_true",help="Reuse only verified public native build; fetch pinned official weights on destination")
    args=parser.parse_args()
    if args.reconcile_stopped_receipt:
        repair.source_bundle(__file__,PUBLIC_BUNDLE)
        print(json.dumps(reconcile_stopped_receipt(args.data,args.reconcile_stopped_receipt)));return
    if args.recover_stopped_controller:
        if args.legacy_controller is None or args.legacy_guardian is None:parser.error("Recovery requires exact controller and guardian PIDs")
        signal.signal(signal.SIGTERM,lambda *a:(_ for _ in ()).throw(KeyboardInterrupt()))
        print(recover_stopped_controller(args.data,args.recover_stopped_controller,args.legacy_controller,args.legacy_guardian,previous_commit=args.previous_controller_commit));return
    if args.adopt:
        if args.legacy_controller is None or args.legacy_guardian is None:parser.error("--adopt requires exact verified legacy controller and guardian PIDs")
        signal.signal(signal.SIGTERM,lambda *a:(_ for _ in ()).throw(KeyboardInterrupt()))
        print(adopt(args.data,args.adopt,args.legacy_controller,args.legacy_guardian));return
    if args.pause_compute or args.resume_compute:
        print(json.dumps(request_compute(args.data,args.pause_compute or args.resume_compute,"stopped" if args.pause_compute else "running")));return
    if (args.offer_id is None)!=(args.rate is None):parser.error("--offer-id and --rate must be specified together")
    signal.signal(signal.SIGTERM,lambda *a:(_ for _ in ()).throw(KeyboardInterrupt()))
    print(start(args.data,args.offer_id,args.rate,args.seconds,args.context_tokens,qualify_persistent=args.qualify_persistent,migrate_from=args.migrate_from,migration_id=args.migration_id,min_gpu_ram=args.min_gpu_ram,gpu_names=args.gpu_name,max_rate=args.max_rate,migration_direct_weights=args.migration_direct_weights))
if __name__=="__main__":main()
