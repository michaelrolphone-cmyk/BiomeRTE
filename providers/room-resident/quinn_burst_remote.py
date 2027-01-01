"""Exact existing-lease standard Quinn service and private burst tunnel.

Only the owner-approved existing retained contract is used. No provisioning,
model selection change, cache upload, or other inference lane is performed.
"""
from pathlib import Path
import base64
import fcntl
import hashlib
import io
import json
import os
import signal
import socket
import sqlite3
import uuid
import subprocess
import time
import urllib.request

import quinn_study_burst as burst

RUNTIME = "7b923e60af99239b876f33c192b736623ab573cf"
ROOT = "/workspace/quinn-study-burst"
FORWARD = "127.0.0.1:18778:127.0.0.1:18778"


def _tunnel_path(data):
    return Path(data) / "quinn-config" / "study-burst-tunnel.json"


def _api(path, body=None):
    request=urllib.request.Request("http://127.0.0.1:18778"+path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(request,timeout=120 if body is not None else 5) as response:
        return json.load(response)


def _current_ssh(data, run_path, mode):
    import vast_compute as vast
    lease=vast.Lease(vast.Settings(data),Path(run_path))
    row=lease.read()
    if not (row and row.get("state")=="active" and row.get("purpose")=="quinn"
            and row.get("id")==mode.get("lease") and row.get("retainDisk")
            and not lease.marker.exists() and not (lease.path/"stop").exists()
            and not vast.shared_stop_fact(lease.settings) and time.time()<row["deadline"]):
        raise vast.CloudUnavailable("Study burst lease no longer authorized")
    matches=lease.match(row,fresh=True)
    if len(matches)!=1 or matches[0].get("id")!=row["id"]:
        raise vast.CloudUnavailable("Retained study contract unavailable")
    inst=matches[0]
    if inst.get("actual_status")!="running":
        return None
    return vast.ssh_args(inst,lease.settings),row.get('computeVerifiedAt')


def _ssh(ssh, command, *, data=None, timeout=60):
    p=subprocess.run([*ssh,command],input=data,capture_output=True,timeout=timeout)
    if p.returncode==255:
        raise ConnectionError("Remote Quinn SSH unavailable")
    if p.returncode:
        raise RuntimeError("Remote Quinn command failed")
    return p.stdout.decode(errors="replace")


def _owned_tunnel(data, mode):
    row=burst._read(_tunnel_path(data))
    if not (isinstance(row,dict) and row.get("burst")==mode.get("burst")
            and row.get("lease")==mode.get("lease") and type(row.get("pid")) is int):
        return None
    p=subprocess.run(["/bin/ps","-p",str(row["pid"]),"-o","command="],capture_output=True,text=True)
    if p.returncode or "ssh" not in p.stdout or FORWARD not in p.stdout:
        return None
    return row["pid"]


def close_tunnel(data, mode):
    """Close only the exact tunnel owned by this burst; no lease mutation."""
    pid=_owned_tunnel(data,mode)
    if pid is not None:
        try:os.kill(pid,signal.SIGTERM)
        except ProcessLookupError:pass
    p=_tunnel_path(data)
    row=burst._read(p)
    if (isinstance(row,dict) and row.get("burst")==mode.get("burst")
            and row.get("lease")==mode.get("lease")):
        p.unlink(missing_ok=True)


def _neutral_qualification():
    from PIL import Image
    models=_api("/v1/models")
    if not any(x.get("id")==burst.MODEL for x in models.get("data",[])):
        raise RuntimeError("Unexpected remote model")
    picture=Image.new("RGB",(96,96),(245,10,10))
    buf=io.BytesIO();picture.save(buf,format="PNG")
    uri="data:image/png;base64,"+base64.b64encode(buf.getvalue()).decode()
    schema={"type":"object","properties":{"color":{"type":"string"}},
            "required":["color"],"additionalProperties":False}
    common={"model":burst.MODEL,"stream":False,"max_tokens":512,
            "response_format":{"type":"json_schema","json_schema":{"name":"neutral_vision","schema":schema}},
            "temperature":.7,"top_p":.8,"top_k":20,"min_p":0.,"presence_penalty":1.5,"repeat_penalty":1.,
            "reasoning_budget_tokens":0,"reasoning_effort":"none","chat_template_kwargs":{"enable_thinking":False}}
    body=dict(common,messages=[{"role":"system","content":"Identify the dominant color in the picture. Return JSON."},
            {"role":"user","content":[{"type":"text","text":"Dominant color?"},
                                 {"type":"image_url","image_url":{"url":uri}}]}])
    start=time.monotonic();response=_api("/v1/chat/completions",body)
    choice=response["choices"][0];answer=json.loads(choice["message"]["content"])
    if not isinstance(answer.get("color"),str) or not answer["color"].strip() or choice["finish_reason"]=="length":
        raise RuntimeError("Remote neutral vision or direct mode failed")
    print("Room study burst native vision qualification",round(time.monotonic()-start,3),response.get("usage"),flush=True)
    body=dict(common,messages=[{"role":"user","content":"Think about the dominant color of a clear sky and give only the color in the requested JSON."}],
              reasoning_budget_tokens=32,chat_template_kwargs={"enable_thinking":True},temperature=1.,top_p=.95)
    body.pop("reasoning_effort",None)
    start=time.monotonic();response=_api("/v1/chat/completions",body)
    choice=response["choices"][0];answer=json.loads(choice["message"]["content"])
    if not isinstance(answer.get("color"),str) or not answer["color"].strip() or choice["finish_reason"]=="length":
        raise RuntimeError("Remote neutral thinking failed")
    print("Room study burst native thinking qualification",round(time.monotonic()-start,3),response.get("usage"),flush=True)


def _saved(data):
    conn=sqlite3.connect((Path(data)/"room.sqlite").resolve().as_uri()+"?mode=ro",uri=True)
    try:return conn.execute("SELECT count(*) FROM tiktok_study_items").fetchone()[0]
    finally:conn.close()

def _can_relaunch(prior, qualified, mode, epoch, saved):
    if not prior or prior.get("burst")!=mode["burst"] or prior.get("runningEpoch")!=epoch:
        return True  # genuinely resumed container, first launch
    if not qualified or qualified.get("burst")!=mode["burst"] or qualified.get("runningEpoch")!=epoch or qualified.get("launchId")!=prior.get("launchId") or qualified.get("qualifiedAt",0)<prior.get("at",0):
        return False  # no proof that previous launch ever worked
    recovered=prior.get("recoverySaved")
    return recovered is None or saved>recovered

def ensure_ready(data, run_path, mode):
    """Start retained artifacts when the verified lease is running.

    Return 'pending' while startup is in progress; no new cloud lease. A
    fresh real server qualification publishes readiness under the same lock
    as queue lifecycle and owner opt-out.
    """
    if not burst._enabled(mode):
        return "disabled"
    receipt=burst._read(burst.receipt_path(data))
    if burst._ready(mode,receipt):
        try:
            if _api("/health").get("status")=="ok":return "ready"
        except OSError:
            pass
        # A once-qualified server failed. The caller must return to local.
        raise RuntimeError("Qualified remote Quinn service lost")
    connection=_current_ssh(data,run_path,mode)
    if connection is None:return "pending"
    ssh,running_epoch=connection
    # The retained setup script is the committed, immutable launcher. Its
    # normal checks reuse verified existing bytes; no repeat download.
    src=Path(__file__).with_name("quinn_burst_setup.sh").read_bytes()
    expected=hashlib.sha256(src).hexdigest()
    command=f"""set -eu; cd {ROOT};
if curl -fsS http://127.0.0.1:18778/health >/dev/null 2>&1; then echo ready;
elif [ -f setup.pid ] && kill -0 "$(cat setup.pid)" 2>/dev/null &&
tr '\\0' ' ' < /proc/$(cat setup.pid)/cmdline | grep -Eq 'setup.sh|llama-server'; then echo pending;
else echo missing; fi"""
    state=_ssh(ssh,command).strip().splitlines()[-1]
    if state=="missing":
        # Distinguish a proven post-ready server death from a launch that
        # never qualified. A repeated recovery requires real saved progress.
        launch_receipt=Path(run_path)/"quinn-service-launch.json"
        last_ready=Path(run_path)/"quinn-last-qualified.json"
        prior=burst._read(launch_receipt);qualified=burst._read(last_ready)
        saved=_saved(data)
        if not _can_relaunch(prior,qualified,mode,running_epoch,saved):
            raise RuntimeError("Retained Quinn service failed without new qualified progress")
        recovery=bool(prior and prior.get("burst")==mode["burst"] and prior.get("runningEpoch")==running_epoch)
        if recovery:
            try:
                raw=_ssh(ssh,"cd "+ROOT+"; if test -f service-exit.json; then cat service-exit.json; fi").strip()
                exit_receipt=json.loads(raw) if raw else {}
                if exit_receipt.get("launchId")==prior.get("launchId") and type(exit_receipt.get("exitCode")) is int:
                    print("Room study native server exit",exit_receipt["exitCode"],flush=True)
            except (OSError,ValueError,RuntimeError):pass
            close_tunnel(data,mode)
        launch_id=uuid.uuid4().hex
        # Record intent before the only launch; a lost SSH acknowledgement
        # is reconciled against the native process rather than replayed.
        attempt={"burst":mode["burst"],"runningEpoch":running_epoch,"at":time.time(),"launchId":launch_id}
        if recovery:attempt["recoverySaved"]=saved
        burst._atomic(launch_receipt,attempt)
        command=("set -eu; umask 077; mkdir -p "+ROOT+"; cd "+ROOT+
            "; cat >setup.sh; printf '%s  %s\\n' "+expected+" setup.sh | sha256sum -c; chmod 700 setup.sh; "+
            "nohup env QUINN_LAUNCH_ID="+launch_id+" bash setup.sh </dev/null >setup-resume.log 2>&1 & echo $! >setup.pid")
        _ssh(ssh,command,data=src)
        print("Room study service launch", "post-ready-recovery" if recovery else "retained-start",flush=True)
        return "pending"
    if state!="ready":
        prior=burst._read(Path(run_path)/"quinn-service-launch.json") or {}
        qualified=burst._read(Path(run_path)/"quinn-last-qualified.json") or {}
        if (qualified.get("burst")==mode["burst"] and qualified.get("runningEpoch")==running_epoch
                and qualified.get("launchId")==prior.get("launchId") and qualified.get("qualifiedAt",0)>=prior.get("at",0)):
            raise ConnectionError("Previously qualified remote service health unavailable")
        return "pending"
    command=("cd "+ROOT+"; cat version.txt; sha256sum models/Qwen3.5-9B-Q4_K_M.gguf "
             "models/mmproj-Qwen3.5-9B-BF16.gguf")
    proof=_ssh(ssh,command)
    if "7b923e6" not in proof or burst.MODEL_SHA not in proof or burst.PROJECTOR_SHA not in proof:
        raise RuntimeError("Remote standard artifact attestation failed")
    if _owned_tunnel(data,mode) is None:
        prior_tunnel=burst._read(_tunnel_path(data))
        if isinstance(prior_tunnel,dict):
            if prior_tunnel.get("burst")!=mode["burst"] or prior_tunnel.get("lease")!=mode["lease"]:
                raise RuntimeError("Unexpected tunnel ownership receipt")
            # Direct authenticated SSH and the remote artifact/service proof
            # already succeeded. Retire the exact dead tunnel receipt, never
            # signal a reused or unrelated PID; recreate its owned forward.
            close_tunnel(data,mode)
        with socket.socket() as test:
            if test.connect_ex(("127.0.0.1",18778))==0:
                raise RuntimeError("Unexpected local Quinn tunnel")
        log=open(Path(data)/"quinn-config"/"study-burst-tunnel.log","ab")
        try:
            proc=subprocess.Popen([*ssh[:-1],"-o","ExitOnForwardFailure=yes","-N","-L",FORWARD,ssh[-1]],
                stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
        finally:log.close()
        burst._atomic(_tunnel_path(data),{"burst":mode["burst"],"lease":mode["lease"],"pid":proc.pid})
        return "pending"
    try:
        if _api("/health").get("status")!="ok":return "pending"
        _neutral_qualification()
        with (Path(data)/"quinn-config"/"study-burst.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            if burst._read(burst.mode_path(data))!=mode:
                close_tunnel(data,mode)
                return "disabled"
            launch=burst._read(Path(run_path)/"quinn-service-launch.json") or {}
            burst._atomic(Path(run_path)/"quinn-last-qualified.json",{"burst":mode["burst"],"runningEpoch":running_epoch,
                "launchId":launch.get("launchId"),"qualifiedAt":time.time(),"saved":_saved(data)})
            burst._atomic(burst.receipt_path(data),{"burst":mode["burst"],"lease":mode["lease"],"model":burst.MODEL,
                "modelSHA256":burst.MODEL_SHA,"projectorSHA256":burst.PROJECTOR_SHA,"runtime":RUNTIME,
                "qualifiedAt":time.time()})
        print("Room study burst restored remote readiness",mode["lease"],flush=True)
        return "ready"
    except BaseException:
        close_tunnel(data,mode)
        raise

