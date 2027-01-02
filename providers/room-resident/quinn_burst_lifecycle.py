"""Retained compute lifecycle for a selected prepared-study burst.

The existing independent guardian and static container cutoff stay authoritative.
Queue admission/ready receipt serialization is owned by quinn_study_burst.
"""
from pathlib import Path
import contextlib, fcntl, json, math, os, time, uuid
import vast_compute as vast
from remote_sensenova import change_compute, save_compute_state
from mflux_jobs import atomic_json

def _read(p):
    try:return json.loads(p.read_text())
    except FileNotFoundError:return None

def _check(lease):
    row=lease.read()
    if (not row or row.get("state")!="active" or row.get("purpose")!="quinn"
            or not row.get("id") or lease.marker.exists() or (lease.path/"stop").exists()
            or vast.shared_stop_fact(lease.settings) or time.time()>=row["deadline"]):
        raise vast.CloudUnavailable("Study burst lease no longer authorized")
    os.kill(int(row["controllerPid"]),0)
    return row

def _instance(lease,row):
    matches=lease.match(row,fresh=True)
    if len(matches)!=1 or matches[0]["id"]!=row["id"]:
        raise vast.CloudUnavailable("Study burst same contract unavailable")
    return matches[0]

def adopt(data,path,instance_id):
    """Convert this known running burst to retained storage, without new charge.
    Do not replace guardian ownership, change cutoff, or issue a provider PUT.
    """
    lease=vast.Lease(vast.Settings(data),path);row=_check(lease);inst=_instance(lease,row)
    if row["id"]!=instance_id or inst.get("actual_status")!="running":
        raise vast.CloudUnavailable("Study burst not confirmed running")
    disk=float(inst.get("disk_space") or 0);cost=float(inst.get("storage_total_cost") or 0)
    if not math.isfinite(disk) or disk<=0 or not math.isfinite(cost) or cost<0:
        raise ValueError("Unverified retained disk rate")
    with (lease.settings.root/"rental-admission.lock").open("a+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        actual=_check(lease)
        if actual["id"]!=row["id"] or actual["label"]!=row["label"]:raise ValueError("Study lease changed")
        if not actual.get("retainDisk"):
            actual.update(retainDisk=True,diskGB=disk,quotedStorageRate=cost,
                          quotedStorageCost=inst.get("storage_cost"),computeState="running",
                          computeVerifiedAt=time.time(),retainedBurstAdoptedAt=time.time())
            lease.write(actual)
        return actual

def desired_for(mode, queued, analysis_active, state, *, producer_complete=False, section_complete=None):
    if type(queued) is not int or queued<0 or type(analysis_active) is not bool:
        raise ValueError("Invalid study queue observation")
    if analysis_active:return None
    if not mode.get("enabled") or queued==0:return "stopped"
    if state=="stopped":
        if section_complete is False:return None
        if queued>0 and (section_complete is True or queued>=mode["threshold"] or (mode.get("finalBatch")=="resume" and producer_complete is True)):return "running"
    return None

def reconcile(data,path,mode,queued,analysis_active,*,producer_complete=False, section_complete=None):
    """Caller snapshots mode/queue and invalidates readiness under study-burst.lock.
    Provider I/O deliberately runs outside that owner-facing lock. Return state
    only after exact provider reconciliation. Same command is never replayed.
    """
    path=Path(path);data=Path(data);lease=vast.Lease(vast.Settings(data),path)
    row=_check(lease)
    if not row.get("retainDisk") or mode.get("lease")!=row["id"] or mode.get("threshold")!=30:
        raise ValueError("Study mode/lease mismatch")
    with (path/"compute-control.lock").open("a+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        row=_check(lease);inst=_instance(lease,row)
        pending=_read(path/"compute-control.json")
        operation=_read(path/"compute-operation.json")
        stopped=vast.retained_compute_stopped(inst)
        running=inst.get("actual_status")=="running" and inst.get("intended_status")=="running"
        # Resolve the already issued command, even if the current queue changed.
        if pending and pending["desired"]=="stopped" and stopped:
            save_compute_state(lease,inst,"stopped");pending=None
        elif pending and pending["desired"]=="running" and running:
            # The original absolute cutoff remains unchanged and is rearmed
            # after a retained container restart before admitting inference.
            vast.arm_instance_cutoff(lease.settings,inst,row["deadline"])
            save_compute_state(lease,inst,"running");pending=None
        elif pending:
            if (operation and operation.get("id")==pending["id"] and operation.get("outcome")=="rejected"
                    and pending["desired"]=="running" and stopped):
                # Provider positively confirms this rejected start never ran.
                # Preserve the rejection receipt and remove only its intent.
                save_compute_state(lease,inst,"stopped")
                (path/"compute-control.json").unlink(missing_ok=True)
                return "blocked"
            # A disabled burst or an empty queue no longer authorizes a
            # pending start. Reconcile a fresh STOP command on this same
            # contract, not another start or destructive release.
            terminal_start = (pending["desired"]=="running" and
                inst.get("actual_status")=="exited" and
                "OCI runtime create failed" in str(inst.get("status_msg","")))
            if pending["desired"]=="running" and (terminal_start or
                    (not analysis_active and (not mode.get("enabled") or queued==0))):
                request=dict(schema=1,id=uuid.uuid4().hex,instanceId=row["id"],desired="stopped",requestedAt=time.time())
                atomic_json(path/"compute-control.json",request)
                change_compute(lease,path,request,inst,lambda:_check(lease))
                return "blocked" if terminal_start else "stopping"
            if operation and operation.get("id")==pending["id"] and operation.get("outcome")=="rejected":
                return "blocked"
            change_compute(lease,path,pending,inst,lambda:_check(lease))
            return "starting" if pending["desired"]=="running" else "stopping"
        if stopped:state="stopped"
        elif running:state="running"
        else:return "blocked"
        # Remove only our settled command; subsequent poll must not rearm.
        (path/"compute-control.json").unlink(missing_ok=True)
        if row.get("computeState")!=state:save_compute_state(lease,inst,state)
        desired=desired_for(mode,queued,analysis_active,state,producer_complete=producer_complete,section_complete=section_complete)
        if desired is None or desired==state:return state
        live_mode=_read(data/"quinn-config"/"study-burst-mode.json")
        if live_mode!=mode:return "mode-changed"
        if (data/"quinn-config"/"study-burst.json").exists():
            return "ready-receipt-present"
        request=dict(schema=1,id=uuid.uuid4().hex,instanceId=row["id"],desired=desired,requestedAt=time.time())
        atomic_json(path/"compute-control.json",request)
        change_compute(lease,path,request,inst,lambda:_check(lease))
        return "starting" if desired=="running" else "stopping"
