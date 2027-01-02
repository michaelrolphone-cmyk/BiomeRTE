"""Owner-selected prepared-study lease cycling; no creation or destruction.
The retained lease guardian remains independent and enforces the budget floor.
"""
from pathlib import Path
import fcntl,json,math,os,sqlite3,subprocess,sys,time,urllib.request,urllib.error,uuid
import quinn_study_burst as burst
from quinn_burst_lifecycle import reconcile,desired_for
from quinn_burst_remote import ensure_ready,close_tunnel,_api
from tiktok_study_prepared import PreparedStore
from mflux_jobs import atomic_json
import vast_compute as vast

def queued_rows(data,conn):
    store=PreparedStore(data)
    return [r for r in store.records() if not conn.execute(
          "SELECT 1 FROM tiktok_study_items WHERE handle=? AND section=? AND item=?",
          (r["handle"],r["section"],r["key"])).fetchone()]

def queued_count(data):
    conn=sqlite3.connect((Path(data)/"room.sqlite").resolve().as_uri()+"?mode=ro",uri=True)
    try:return len(queued_rows(data,conn))
    finally:conn.close()

def final_tail_proof(data,mode,queued):
    if mode.get("finalBatch")!="resume" or not 0<queued<mode["threshold"]:return False
    return terminal_producer_proof(data,mode,queued)

def terminal_producer_proof(data,mode,queued):
    """Validate exact durable producer custody independently of batch size."""
    receipt=burst._read(Path(data)/"quinn-config"/"study-producer-complete.json")
    if not isinstance(receipt,dict) or receipt.get("schema")!=1 or receipt.get("burst")!=mode.get("burst"):return False
    if not isinstance(receipt.get("handle"),str) or not receipt["handle"] or not isinstance(receipt.get("night"),str):return False
    status=receipt.get("sections")
    if not isinstance(status,dict) or set(status)!={"posts","likes","reposts","following"} or any(x not in ("complete","private","unavailable") for x in status.values()):return False
    finished=receipt.get("completedAt")
    if type(finished) not in (int,float) or not math.isfinite(finished) or finished<=0:return False
    conn=sqlite3.connect((Path(data)/"room.sqlite").resolve().as_uri()+"?mode=ro",uri=True)
    try:
        rows=queued_rows(data,conn)
        nomination=conn.execute("SELECT added FROM tiktok_study_requests WHERE handle=?",(receipt["handle"],)).fetchone()
        if (nomination[0] if nomination else None)!=receipt.get("nominationAdded"):return False
        if len(rows)!=queued or len({r["id"] for r in rows})!=queued:return False
        if not all(r["handle"]==receipt["handle"] and r["section"] in status for r in rows):return False
        store=PreparedStore(data)
        for section,result in status.items():
            coverage=store.coverage(receipt["handle"],section)
            if coverage is not None:
                if coverage["status"]!=result:return False
                known={r["key"] for r in store.records(receipt["handle"],section)}
                known.update(r[0] for r in conn.execute("SELECT item FROM tiktok_study_items WHERE handle=? AND section=?",(receipt["handle"],section)))
                if not set(coverage["keys"])<=known:return False
            else:
                scan=conn.execute("SELECT status,finished FROM tiktok_study_scans WHERE handle=? AND section=?",(receipt["handle"],section)).fetchone()
                if not scan or scan[0]!=result or type(scan[1]) not in (int,float) or (nomination and scan[1]<nomination[0]):return False
        return True
    finally:conn.close()

def section_batch_proof(data,mode,queued):
    # Exact owner-chosen current Following scope only. Unrelated sections
    # retain ordinary threshold/final-batch behavior.
    hold=mode.get("sectionBatch")
    if not isinstance(hold,dict) or hold.get("section")!="following" or hold.get("burst")!=mode.get("burst") or queued<=0:return None
    handle=hold.get("handle")
    if not isinstance(handle,str) or not handle:return False
    conn=sqlite3.connect((Path(data)/"room.sqlite").resolve().as_uri()+"?mode=ro",uri=True)
    try:
        rows=queued_rows(data,conn)
        if len(rows)!=queued:return False
        if not any(r["handle"]==handle and r["section"]=="following" for r in rows):return None
        nomination=conn.execute("SELECT added FROM tiktok_study_requests WHERE handle=?",(handle,)).fetchone()
        if (nomination[0] if nomination else None)!=hold.get("nominationAdded"):return False
        store=PreparedStore(data);coverage=store.coverage(handle,"following")
        if coverage is None:
            scan=conn.execute("SELECT status,finished FROM tiktok_study_scans WHERE handle=? AND section='following'",(handle,)).fetchone()
            return bool(scan and scan[0] in ("complete","private") and isinstance(scan[1],(int,float)) and scan[1]>=hold["selectedAt"])
        if coverage["status"] not in ("complete","private") or coverage.get("observedAt",0)<hold["selectedAt"]:return False
        known={r["key"] for r in store.records(handle,"following")}
        known.update(r[0] for r in conn.execute("SELECT item FROM tiktok_study_items WHERE handle=? AND section='following'",(handle,)))
        return set(coverage["keys"])<=known and all(r["key"] in coverage["keys"] for r in rows if r["handle"]==handle and r["section"]=="following")
    finally:conn.close()

def retire_section_batch(data,mode):
    hold=mode.get("sectionBatch")
    if not isinstance(hold,dict) or hold.get("section")!="following" or hold.get("burst")!=mode.get("burst"):return False
    conn=sqlite3.connect((Path(data)/"room.sqlite").resolve().as_uri()+"?mode=ro",uri=True)
    try:
        if any(r["handle"]==hold["handle"] and r["section"]=="following" for r in queued_rows(data,conn)):return False
        scan=conn.execute("SELECT status,finished FROM tiktok_study_scans WHERE handle=? AND section='following'",(hold["handle"],)).fetchone()
        return bool(scan and scan[0] in ("complete","private") and isinstance(scan[1],(int,float)) and scan[1]>=hold["selectedAt"])
    finally:conn.close()

def activity(data):
    data=Path(data)
    req=urllib.request.Request("http://127.0.0.1:18765/api/state",headers={
        "Authorization":"Bearer "+(data/"owner.token").read_text().strip()})
    with urllib.request.urlopen(req,timeout=8) as f:state=json.load(f)
    study=state.get("sleep",{}).get("tiktokStudy",{})
    pipeline=study.get("pipeline")
    if not isinstance(pipeline,dict) or type(pipeline.get("analysisActive")) is not bool:
        # No active pipeline is a valid idle receipt only if the study says so.
        if study.get("phase") in ("idle","done","complete","completed"):return False
        if pipeline is None and study.get("phase")=="compacting":
            # The final overview runs locally, outside the producer/consumer
            # pipeline. Match the durable terminal record and committed queue;
            # do not treat an absent pipeline alone as proof of remote idle.
            mode=burst._read(burst.mode_path(data))
            receipt=burst._read(data/"quinn-config"/"study-producer-complete.json")
            if (isinstance(mode,dict) and isinstance(receipt,dict)
                    and receipt.get("compaction")=="active"
                    and terminal_producer_proof(data,mode,0)):
                ready=burst._read(burst.receipt_path(data))
                if not burst._ready(mode,ready):return False
                slots=_api("/slots")
                if isinstance(slots,list) and slots and all(
                        type(s.get("is_processing")) is bool and not s["is_processing"] for s in slots):
                    return False
        raise ValueError("Study analysis activity unavailable")
    return pipeline["analysisActive"]

def qualify(data,path,mode):
    path=Path(path);failure=path/"quinn-requalification-failure.json"
    try:
        state=ensure_ready(data,path,mode)
        if state=="ready":failure.unlink(missing_ok=True)
        return state
    except Exception as error:
        now=time.time();prior=burst._read(failure) or {}
        first=prior.get("firstAt",now) if prior.get("burst")==mode["burst"] else now
        transient=(isinstance(error,(OSError,subprocess.TimeoutExpired,vast.TransientCloudUnavailable))
                   and (not isinstance(error,urllib.error.HTTPError) or error.code>=500))
        detail=str(error) if type(error) is RuntimeError and str(error) in (
            "Retained Quinn service failed without new qualified progress",
            "Remote Quinn command failed","Remote standard artifact attestation failed",
            "Unexpected tunnel ownership receipt","Unexpected local Quinn tunnel",
            "Unexpected remote model","Remote neutral vision or direct mode failed",
            "Remote neutral thinking failed","Qualified remote Quinn service lost") else None
        record={"burst":mode["burst"],"lease":mode["lease"],"firstAt":first,"at":now,
                "errorType":type(error).__name__,"transient":transient,"detail":detail}
        if isinstance(error,urllib.error.HTTPError):record["httpStatus"]=error.code
        atomic_json(failure,record)
        print("Room study requalification",record["errorType"],detail or "",flush=True)
        # Reconcile transport loss within the existing provider retry window.
        # Never replay a launch operation or keep paid idle indefinitely.
        if transient and now-first<vast.Client.RETRY_WINDOW:
            return "connection-delayed"
        burst.opt_out(data,expected=mode);close_tunnel(data,mode)
        return "service-failed"

def pulse(data,path):
    data=Path(data);path=Path(path)
    mode_path=burst.mode_path(data);ready_path=burst.receipt_path(data)
    mode=burst._read(mode_path)
    if not isinstance(mode,dict):return "waiting-mode"
    row=json.loads((path/"vast-lease.json").read_text())
    if mode.get("lease")!=row["id"]:return "different-lease"
    if row.get("state")!="active" or (path/"vast-budget-stop.json").exists() or vast.shared_stop_fact(vast.Settings(data)):
        burst.opt_out(data,expected=mode);close_tunnel(data,mode);return "terminal"
    # Avoid cloud polls and holding the admission lock during normal warm work.
    queued=queued_count(data)
    local_state=row.get("computeState")
    command=(path/"compute-control.json").exists()
    ready=burst._read(ready_path)
    if mode.get("enabled") and local_state=="running" and not command and queued>0:
        if burst._ready(mode,ready):return "running"
        # Interrupted transport readiness is not a new provider admission.
        # Requalify the existing running server independently of an active
        # local item, which may legitimately finish during preparation.
        return qualify(data,path,mode)
    if mode.get("enabled") and local_state=="stopped" and not command:
        if retire_section_batch(data,mode):
            with (mode_path.parent/"study-burst.lock").open("a") as lock:
                fcntl.flock(lock,fcntl.LOCK_EX)
                if burst._read(mode_path)==mode and retire_section_batch(data,mode):
                    updated=dict(mode);updated.pop("sectionBatch",None);burst._atomic(mode_path,updated)
            return "section-batch-complete"
        section_complete=section_batch_proof(data,mode,queued)
        if section_complete is False or (section_complete is None and queued<mode["threshold"] and not final_tail_proof(data,mode,queued)):
            return "stopped"
    if not mode.get("enabled") and local_state=="stopped" and not command:
        close_tunnel(data,mode);return "disabled"
    # Check actual room state before stopping. A prepared .meta remains
    # retained through actual analysis until durable commit/removal.
    if local_state=="stopped" and not command and mode.get("enabled"):
        # A stopped provider cannot own any in-flight remote inference.
        # Starting the approved backlog burst is independent of local work.
        active=False
    else:
        try:active=activity(data)
        except (OSError,ValueError):
            if not command:raise
            active=True  # Unknown activity may reconcile an already-issued command, never initiate stop.
    if active and not mode.get("enabled"):
        # Opt-out prevents new remote admissions. If the exact owned tunnel
        # still reports every slot idle, local work need not hold compute.
        try:
            slots=_api("/slots")
            if isinstance(slots,list) and slots and all(type(s.get("is_processing")) is bool and not s["is_processing"] for s in slots):
                active=False
        except (OSError,ValueError,TypeError):pass
    with (mode_path.parent/"study-burst.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if burst._read(mode_path)!=mode:return "mode-changed"
        queued=queued_count(data)
        producer_complete=final_tail_proof(data,mode,queued)
        section_complete=section_batch_proof(data,mode,queued)
        desired=desired_for(mode,queued,active,local_state,producer_complete=producer_complete,section_complete=section_complete)
        if desired=="stopped" and local_state!="stopped":
            # Durable zero-drain decision precedes readiness/tunnel teardown
            # and any provider read. A newly prepared item cannot turn an
            # already authorized stop into an accidental warm restart.
            with (path/"compute-control.lock").open("a+") as control_lock:
                fcntl.flock(control_lock,fcntl.LOCK_EX)
                request=path/"compute-control.json"
                if not request.exists() and local_state=="running":
                    atomic_json(request,dict(schema=1,id=uuid.uuid4().hex,instanceId=row["id"],
                        desired="stopped",requestedAt=time.time()))
                ready_path.unlink(missing_ok=True)
    # Cloud I/O is deliberately outside study-burst.lock. The consumer can
    # observe immediate owner opt-out; mode is rechecked by lifecycle.
    if desired=="stopped" and not active:
        close_tunnel(data,mode)
    if not active or command:
        state=reconcile(data,path,mode,queued,active,producer_complete=producer_complete,section_complete=section_complete)
    else:return "analysis-active"
    if state=="blocked":
        burst.opt_out(data,expected=mode);close_tunnel(data,mode);return "blocked"
    if state=="running" and mode.get("enabled") and queued>0 and not burst._ready(mode,burst._read(ready_path)):
        return qualify(data,path,mode)
    return state

def run(data,path):
    data=Path(data);path=Path(path)
    with (path/"cycle-watcher.lock").open("a+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        while True:
            try:
                state=pulse(data,path)
                atomic_json(path/"cycle-watcher.json",dict(pid=os.getpid(),at=time.time(),state=state))
                if state in ("terminal","different-lease"):return
            except (OSError,ValueError,sqlite3.Error) as error:
                # No speculative provider operation on unavailable observations.
                atomic_json(path/"cycle-watcher.json",dict(pid=os.getpid(),at=time.time(),state="observation-delayed",errorType=type(error).__name__))
            time.sleep(5)
if __name__=="__main__":run(Path(sys.argv[1]),Path(sys.argv[2]))
