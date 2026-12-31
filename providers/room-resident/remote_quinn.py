"""Dormant explicit Quinn/Qwen rental and local-compatible provider adapter.

Dry-run is offline and has no billing/settings side effects. Paid admission
requires a separately explicit start invocation plus an owner-selected hardware
policy. Resident integration does not import this module until configured.
"""
from __future__ import annotations
import argparse,contextlib,fcntl,hashlib,io,json,math,os,shlex,signal,subprocess,tarfile,tempfile,threading,time,urllib.request,uuid
from pathlib import Path
import quinn_config as cfg
import vast_compute as vast
import remote_sensenova as lifecycle
import sensenova_repair as source_verify

HERE=Path(__file__).resolve().parent
IMAGE="nvidia/cuda:12.8.1-devel-ubuntu24.04"
REMOTE="/workspace/quinn-rented"
PORT=18778
PUBLIC=("quinn_config.py","quinn_bootstrap.py","quinn_benchmark.py")
CONTROLLER=("remote_quinn.py","vast_compute.py","vast_watchdog.py","remote_sensenova.py","sensenova_repair.py")

def root(data):return Path(data)/"quinn-rented"/"runs"

def policy(config,*,offer_id=None,max_rate=None,gpu_names=None,min_gpu_mib=None,min_cpu_mib=8000,min_cuda=12.8,min_compute_cap=600):
    selected=cfg.validate(config);memory=cfg.memory_estimate(selected,"rented")
    # Filter by a measured/owner-selected memory requirement if supplied, or
    # the transparent lower bound for full offload. Never label it qualified.
    minimum=math.ceil(memory["fullOffloadLowerBoundBytes"]/1048576) if min_gpu_mib is None else min_gpu_mib
    if selected["servers"]["rented"]["gpuLayers"]!="all" and min_gpu_mib is None:
        raise ValueError("Partial offload requires explicit GPU memory selection")
    if type(minimum) is not int or minimum<=0:raise ValueError("Invalid chosen GPU memory")
    q=dict(minGpuRam=minimum,minCuda=min_cuda,minCpuRam=min_cpu_mib,minComputeCap=min_compute_cap)
    if offer_id is None:q["selection"]="lowest-rate"
    else:
        if max_rate is None:raise ValueError("An exact offer requires the approved all-in rate")
        q["quoteId"]=int(offer_id)
    if max_rate is not None:
        if not math.isfinite(max_rate) or max_rate<=0:raise ValueError("Invalid rate")
        q["maxRate"]=float(max_rate)
    if gpu_names is not None:q["gpuNames"]=list(gpu_names)
    return q

def plan(config,*,disk=20,network=10.,seconds=None,matrix_contexts=None,matrix_slots=None,**hardware):
    selected=cfg.validate(config)
    if type(disk) not in (int,float) or disk<=0 or type(network) not in (int,float) or network<=0:raise ValueError("Invalid storage or network estimate")
    cases=None
    if matrix_contexts is not None or matrix_slots is not None:
        import quinn_benchmark
        cases=quinn_benchmark.matrix(selected,matrix_contexts or (32768,65536,131072),matrix_slots or (1,2))
        if not cases:raise ValueError("Select at least one benchmark case")
        if hardware.get("min_gpu_mib") is None and selected["servers"]["rented"]["gpuLayers"]=="all":
            hardware["min_gpu_mib"]=math.ceil(max(x["memory"]["fullOffloadLowerBoundBytes"] for x in cases)/1048576)
    q=policy(selected,**hardware)
    profile=dict(purpose="quinn",networkGB=network,diskGB=disk,quotePolicy=q,retainDisk=selected["retention"]["retainDisk"],
                 image=IMAGE,independentTarget=True,allowConcurrent=True)
    if seconds is not None:
        if seconds<=0:raise ValueError("Invalid explicit lease duration")
        profile["sessionSeconds"]=seconds
    return dict(schema=1,mode="dry-run",configSHA256=cfg.digest(selected),config=selected,
          profile=profile,model=dict(repo=cfg.MODEL_REPO,revision=cfg.MODEL_REV,license="Apache-2.0",artifacts=cfg.ARTIFACTS),
          native=dict(repo=cfg.RUNTIME_REPO,revision=cfg.RUNTIME_REV,
                      args=cfg.server_args(selected,"rented","<verified-model>","<verified-mmproj>",port=PORT)),
          memory=cfg.memory_estimate(selected,"rented"),matrix=cases,budget=dict(hardBalanceFloor=vast.FLOOR,monthlyPlanningTarget=vast.MONTHLY_TARGET,
                     stopAllAtFloor=True,autoRefill=False),schedule=selected["retention"],authorized=False)

def verified_bundle():
    # Verify actual executable bytes against an exact pushed commit on the
    # existing feature branch, not an uncommitted operational overlay.
    repo=HERE.parents[1];commit=source_verify.git(repo,"rev-parse","HEAD")
    manifest,content=source_verify.verified_source(repo,commit,(*PUBLIC,*CONTROLLER))
    for name,blob in content.items():
        if (HERE/name).read_bytes()!=blob:raise ValueError("Quinn source has uncommitted drift: "+name)
    return manifest,content

def bundle(content,selected,manifest,cases=None):
    output=io.BytesIO()
    with tarfile.open(fileobj=output,mode="w") as tar:
        rows={name:content[name] for name in PUBLIC}
        rows.update({"session-config.json":cfg.canonical(selected),"public-source.json":cfg.canonical({k:manifest["files"][k] for k in PUBLIC})})
        if cases is not None:rows["matrix-config.json"]=cfg.canonical(cases)
        for name,blob in rows.items():
            t=tarfile.TarInfo(name);t.size=len(blob);t.mode=0o600;tar.addfile(t,io.BytesIO(blob))
    return output.getvalue()

def request_compute(data,key,desired,*,schedule_window=None):
    if desired not in ("stopped","running"):raise ValueError("Choose stopped or running")
    path=root(data)/lifecycle.check_id(key);settings=vast.Settings(data);lease=vast.Lease(settings,path)
    with (path/"compute-control.lock").open("a+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        state=json.loads((path/"session.json").read_text());row=lease.read();prior=lifecycle.control_request(path)
        if not row or row.get("state")!="active" or not row.get("retainDisk") or row["id"]!=state.get("instanceId") or vast.shared_stop_fact(settings):
            raise ValueError("No active retained Quinn contract")
        if desired=="running" and state.get("status") not in ("paused","resume-blocked","ready"):
            raise ValueError("Wait for the verified stop before requesting resume")
        if prior and prior.get("desired")==desired:
            if desired=="stopped" and schedule_window is None and prior.get("sleepWindow"):
                prior.pop("sleepWindow",None);prior.pop("sessionId",None)
                cfg.write_json(path/"compute-control.json",prior)
            return prior
        if desired=="running" and state.get("status")=="ready":return dict(alreadyRunning=True,instanceId=row["id"])
        row=dict(schema=1,id=uuid.uuid4().hex,desired=desired,instanceId=row["id"],requestedAt=time.time())
        if schedule_window is not None:
            row.update(sleepWindow=schedule_window,sessionId=key)
            if desired=="running":row["sleepPauseId"]=prior["id"]
        elif desired=="running" and prior and prior.get("sleepWindow"):
            row["ownerResumedWindow"]=prior["sleepWindow"]
        cfg.write_json(path/"compute-control.json",row);return row

def schedule_tick(data,key,retention,now=None):
    """Pure local schedule admission, only for an explicitly configured start.
    Never wake an independently owner-paused disk."""
    window=cfg.schedule_state(retention,now)
    if not window["enabled"]:return window
    path=root(data)/lifecycle.check_id(key)
    state=json.loads((path/"session.json").read_text())
    row=json.loads((path/"vast-lease.json").read_text())
    prior=lifecycle.control_request(path) or {}
    if not row.get("retainDisk") or row.get("state")!="active":return window
    if window["asleep"] and state.get("status")=="ready":
        if prior.get("desired")=="stopped" or prior.get("ownerResumedWindow")==window["window"]:return window
        window["request"]=request_compute(data,key,"stopped",schedule_window=window["window"])
    elif not window["asleep"] and state.get("status")=="paused" and prior.get("desired")=="stopped" and prior.get("sleepWindow"):
        op=path/"compute-operation.json"
        if op.exists():
            op=json.loads(op.read_text())
            if (op.get("id")==prior["id"] and op.get("instanceId")==row["id"] and op.get("desired")=="stopped"
                and op.get("outcome") in ("accepted","unconfirmed") and prior["requestedAt"]<=op["issuedAt"]<=row.get("computeVerifiedAt",0)):
                window["request"]=request_compute(data,key,"running",schedule_window=prior["sleepWindow"])
    return window

def run_schedule(data,key,retention,stop):
    if not cfg.schedule_state(retention)["enabled"]:return
    while not stop.is_set():
        try:schedule_tick(data,key,retention)
        except (OSError,ValueError,KeyError):pass
        stop.wait(2)


def wait_instance(lease,check,save):
    while True:
        check()
        try:instance=lifecycle.exact_instance(lease)
        except vast.TransientCloudUnavailable:
            save(status="connection-delayed");lease.stop.wait(vast.Client.STATUS_INTERVAL);continue
        actual=instance.get("actual_status")
        if actual=="running" and instance.get("ssh_host") and instance.get("ssh_port"):return instance
        # A just-admitted instance can report exited while provider intends
        # running and is provisioning. No second rental or elapsed-only failure.
        if actual in ("offline","unknown","exited") and instance.get("intended_status")!="running":raise vast.CloudUnavailable("Provider contract unavailable: "+str(actual))
        save(status="provisioning",providerState=actual);lease.stop.wait(vast.Client.STATUS_INTERVAL)

def boot_command(remote,attempt,benchmark,matrix=False,hourly=None):
    # Each attempt has its own log/receipt and idempotent launch marker.
    q=shlex.quote;folder=remote+"/attempts/"+attempt
    args=["python3",remote+"/quinn_bootstrap.py",folder,"--cache",REMOTE+"/public-cache",
          "--config",remote+"/session-config.json","--port",str(PORT)]
    if matrix:args+=["--matrix-file",remote+"/matrix-config.json"]
    elif benchmark:args.append("--benchmark")
    if hourly is not None:args+=["--hourly",str(hourly)]
    command=" ".join(q(a) for a in args)
    return f"mkdir -p {q(folder)}; if mkdir {q(folder+'/launch')} 2>/dev/null; then nohup {command} </dev/null >{q(folder+'/bootstrap.log')} 2>&1 & echo $! >{q(folder+'/pid')}; fi; printf launched"

def read_boot(ssh,remote,attempt):
    folder=remote+"/attempts/"+attempt
    cmd="cd "+shlex.quote(folder)+" && if [ -f failure.json ]; then cat failure.json; elif [ -f matrix.json ] && ( grep -q 'matrix-complete' matrix.json || { [ -f pid ] && kill -0 \"$(cat pid)\" 2>/dev/null; } ); then cat matrix.json; elif [ -f done.json ]; then cat done.json; elif [ -f pid ] && ! kill -0 \"$(cat pid)\" 2>/dev/null; then printf '%s' '{\"type\":\"BootstrapProcessExited\"}'; elif [ -f ready.json ]; then cat ready.json; else printf '{}'; fi"
    return json.loads(lifecycle.send(ssh,cmd,phase="Quinn public readiness"))

def start(data,selected,*,explicit=False,benchmark=False,**kwargs):
    if not explicit:raise ValueError("Paid start requires separate explicit owner authorization")
    spec=plan(selected,**kwargs);manifest,content=verified_bundle()
    data=Path(data);key=uuid.uuid4().hex;path=root(data)/key;path.mkdir(mode=0o700,parents=True)
    settings=vast.Settings(data);lease=vast.Lease(settings,path);remote=REMOTE+"/"+key
    state=dict(id=key,status="admitting",created=time.time(),configSHA256=spec["configSHA256"],sourceManifest=manifest,profile=spec["profile"])
    def save(**fields):
        state.update(fields,updated=time.time());cfg.write_json(path/"session.json",state)
    def check():
        row=lease.read()
        if (lease.stop.is_set() or lease.marker.exists() or (path/"stop").exists() or vast.shared_stop_fact(settings)
            or row and (row.get("state")!="active" or time.time()>=row["deadline"])):
            raise vast.CloudUnavailable("Quinn contract no longer authorized")
    def setup_progress(phase,notice):save(status="connection-delayed",setupPhase=phase,notice=notice)
    cfg.write_json(path/"plan.json",spec);save()
    try:
        row=lease.create({"id":key},spec["profile"])
        matrix=spec["matrix"]
        save(instanceId=row["id"],status="provisioning",retainDiskControl=bool(row.get("retainDisk")))
        instance=wait_instance(lease,check,save)
        if spec["profile"].get("retainDisk") and cfg.schedule_state(spec["config"]["retention"])["enabled"]:
            threading.Thread(target=run_schedule,args=(data,key,spec["config"]["retention"],lease.stop),daemon=True).start()
        while True:
            check();ssh=vast.ssh_args(instance,settings)
            lifecycle.authenticated_shell(ssh,check,lease.stop.wait,setup_progress)
            lifecycle.ensure_renewable_watchdog(lease,instance,ssh,check,lease.stop.wait,setup_progress)
            payload=bundle(content,spec["config"],manifest,matrix)
            command="mkdir -p "+shlex.quote(remote)+" && tar -xf - -C "+shlex.quote(remote)
            lifecycle.public_setup(ssh,command,check,lease.stop.wait,"Quinn exact public bundle",setup_progress,payload)
            checks="\n".join(hashlib.sha256(content[n]).hexdigest()+"  "+n for n in PUBLIC)+"\n"
            checks+=hashlib.sha256(cfg.canonical(spec["config"])).hexdigest()+"  session-config.json\n"
            if matrix is not None:checks+=hashlib.sha256(cfg.canonical(matrix)).hexdigest()+"  matrix-config.json\n"
            lifecycle.public_setup(ssh,"cd "+shlex.quote(remote)+" && sha256sum -c -",check,lease.stop.wait,"Quinn public source verification",setup_progress,checks.encode())
            attempt=uuid.uuid4().hex
            save(status="installing",currentAttempt=attempt,providerState="running",configuration=spec["config"],
                 connection=dict(ssh_host=instance["ssh_host"],ssh_port=instance["ssh_port"]))
            lifecycle.public_setup(ssh,boot_command(remote,attempt,benchmark,matrix=matrix is not None,hourly=row["rate"]),check,lease.stop.wait,"Quinn launch",setup_progress)
            paused=False
            while True:
                check();request=lifecycle.control_request(path)
                if request and request["desired"]=="stopped":
                    if not row.get("retainDisk"):raise vast.CloudUnavailable("Owner stopped non-retained session")
                    paused=True;break
                try:receipt=read_boot(ssh,remote,attempt)
                except vast.TransientCloudUnavailable as exc:
                    save(status="connection-delayed",notice=str(exc));lease.stop.wait(vast.Client.STATUS_INTERVAL);continue
                if receipt.get("status") in ("matrix-progress","matrix-complete"):
                    cfg.write_json(path/"matrix.json",receipt);save(status="benchmarking")
                    if receipt["status"]=="matrix-complete":
                        if not row.get("retainDisk"):raise vast.CloudUnavailable("Quinn matrix complete")
                        request_compute(data,key,"stopped");paused=True;break
                elif receipt.get("status")=="ready":
                    if receipt.get("configSHA256")!=spec["configSHA256"] or receipt.get("runtime")!=cfg.RUNTIME_REV or not receipt.get("warmup",{}).get("correct"):
                        raise vast.CloudUnavailable("Native Quinn qualification receipt differs")
                    if state.get("status")!="ready":save(status="ready",readiness=receipt,notice=None)
                    if benchmark:
                        remote_result=remote+"/attempts/"+attempt+"/benchmark.json"
                        try:
                            result=json.loads(lifecycle.send(ssh,"cat "+shlex.quote(remote_result),phase="Quinn public benchmark receipt"))
                            cfg.write_json(path/"benchmark.json",result)
                            expected=set((1,spec["config"]["servers"]["rented"]["slots"]))
                            if {r["concurrency"] for r in result.get("results",[])}==expected:
                                # Benchmark-only execution is finished. Preserve
                                # retained public cache without billing idle GPU.
                                if not row.get("retainDisk"):raise vast.CloudUnavailable("Quinn benchmark complete")
                                request_compute(data,key,"stopped");paused=True;break
                        except (lifecycle.RemoteSetupFailure,vast.TransientCloudUnavailable):pass
                elif receipt:
                    # An owned application failure need not discard downloaded
                    # artifacts. Stop compute, retain disk; next explicit resume
                    # retries a fresh attempt with verified cache.
                    save(status="repair-hold",failure=receipt)
                    if not row.get("retainDisk"):raise vast.CloudUnavailable("Non-retained Quinn bootstrap failed")
                    request_compute(data,key,"stopped");paused=True;break
                lease.stop.wait(2)
            if not paused:continue
            # Shared owner's established same-contract stop/resume workflow.
            instance=lifecycle.wait_retained_compute(lease,path,check,lease.stop.wait,save)
            if (path/"benchmark.json").exists():benchmark=False
            if (path/"matrix.json").exists() and json.loads((path/"matrix.json").read_text()).get("status")=="matrix-complete":matrix=None
    except (KeyboardInterrupt,vast.CloudUnavailable) as error:
        save(status="stopping",reason=str(error) or "Owner stopped Quinn")
    finally:
        released=lease.finish() if lease.read() else True
        save(status="released" if released else "release-pending",released=released)
    return key

class LocalProvider:
    """Existing OpenAI-compatible local Qwen contract; no live setting change."""
    def __init__(self,endpoint="http://127.0.0.1:1234/v1/chat/completions",headers=None):
        self.endpoint=endpoint;self.headers=dict(headers or {})
    def complete(self,body):
        req=urllib.request.Request(self.endpoint,data=json.dumps(body).encode(),headers={"Content-Type":"application/json",**self.headers})
        return json.load(urllib.request.urlopen(req))

class RoutedProvider:
    """Dormant caller-owned adapter. No automatic paid start. Fall back before
    remote submission if verified readiness is unavailable, never blindly
    replay an ambiguously transmitted request. Only the future explicit
    resident routing change will supply private observations."""
    def __init__(self,data,local,session_id=None,*,backend="local"):
        self.data=Path(data);self.local=local;self.session_id=session_id;self.backend=backend
    def complete(self,body):
        if self.backend=="local" or not self.session_id:return self.local.complete(body)
        path=root(self.data)/lifecycle.check_id(self.session_id)
        try:
            state=json.loads((path/"session.json").read_text());row=json.loads((path/"vast-lease.json").read_text())
            settings=vast.Settings(self.data)
            usable=(state.get("status")=="ready" and state.get("instanceId")==row.get("id") and row.get("state")=="active" and
                    time.time()<row["deadline"] and not vast.shared_stop_fact(settings) and not (path/"stop").exists())
        except (OSError,ValueError,KeyError):usable=False
        if not usable:return self.local.complete(body)
        with (path/"inference.lock").open("a+") as lock:
            fcntl.flock(lock,fcntl.LOCK_SH)
            request=lifecycle.control_request(path)
            state=json.loads((path/"session.json").read_text());row=json.loads((path/"vast-lease.json").read_text())
            if (request and request.get("desired")=="stopped" or state.get("status")!="ready" or row.get("state")!="active"
                or state.get("instanceId")!=row.get("id") or time.time()>=row["deadline"] or vast.shared_stop_fact(settings)):return self.local.complete(body)
            ssh=vast.ssh_args(state["connection"],settings)
            # Body travels only over authenticated SSH stdin, not CLI/env/files.
            raw=json.dumps(body,ensure_ascii=False,allow_nan=False).encode()
            result=lifecycle.send(ssh,"curl -fsS -H 'Content-Type: application/json' --data-binary @- http://127.0.0.1:"+str(PORT)+"/v1/chat/completions",raw,
                                  timeout=max(1,row["deadline"]-time.time()))
            return json.loads(result)

def main():
    p=argparse.ArgumentParser();p.add_argument("data",type=Path);p.add_argument("--config",type=Path)
    mode=p.add_mutually_exclusive_group(required=True);mode.add_argument("--dry-run",action="store_true");mode.add_argument("--start",action="store_true")
    mode.add_argument("--pause-compute");mode.add_argument("--resume-compute")
    p.add_argument("--confirm-rent",action="store_true");p.add_argument("--offer-id",type=int);p.add_argument("--max-rate",type=float);p.add_argument("--gpu-name",action="append")
    p.add_argument("--min-gpu-mib",type=int);p.add_argument("--min-cpu-mib",type=int,default=8000)
    p.add_argument("--disk",type=int,default=20);p.add_argument("--network",type=float,default=10.);p.add_argument("--seconds",type=float)
    p.add_argument("--benchmark",action="store_true");p.add_argument("--matrix",action="store_true")
    p.add_argument("--contexts",nargs="+",type=int,default=[32768,65536,131072]);p.add_argument("--slots",nargs="+",type=int,default=[1,2])
    a=p.parse_args()
    if a.pause_compute or a.resume_compute:
        print(json.dumps(request_compute(a.data,a.pause_compute or a.resume_compute,"stopped" if a.pause_compute else "running")));return
    selected=json.loads(a.config.read_text()) if a.config else cfg.default()
    options=dict(offer_id=a.offer_id,max_rate=a.max_rate,gpu_names=a.gpu_name,min_gpu_mib=a.min_gpu_mib,min_cpu_mib=a.min_cpu_mib,disk=a.disk,network=a.network,seconds=a.seconds)
    if a.matrix:options.update(matrix_contexts=a.contexts,matrix_slots=a.slots)
    if a.dry_run:print(json.dumps(plan(selected,**options),indent=2));return
    signal.signal(signal.SIGTERM,lambda *_:(_ for _ in ()).throw(KeyboardInterrupt()))
    print(start(a.data,selected,explicit=a.confirm_rent,benchmark=a.benchmark,**options))
if __name__=="__main__":main()
