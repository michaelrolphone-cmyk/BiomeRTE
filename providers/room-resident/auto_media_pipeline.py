"""Durable quick-shading -> local image conversion pipeline for new captures."""
import json,hashlib,logging
from pathlib import Path

def init(db):
    db.execute("CREATE TABLE IF NOT EXISTS media_pipeline_settings(id INTEGER PRIMARY KEY CHECK(id=1),data TEXT NOT NULL)")

def settings(db):
    row=db.execute("SELECT data FROM media_pipeline_settings WHERE id=1").fetchone()
    return json.loads(row[0]) if row else dict(enabled=False,raySamples=4,useControls=False)

def set_settings(db,spec):
    enabled=spec.get("enabled");samples=spec.get("raySamples");controls=spec.get("useControls",False)
    if type(enabled)!=bool or type(samples)!=int or samples<1 or type(controls)!=bool:raise ValueError("Provide pipeline enablement, positive ray samples and control preference")
    cfg=dict(enabled=enabled,raySamples=samples,useControls=controls)
    db.execute("INSERT OR REPLACE INTO media_pipeline_settings VALUES(1,?)",(json.dumps(cfg),))
    return cfg

def prepare(db,uid,recipe,*,preserve_samples=False):
    cfg=settings(db)
    if not cfg["enabled"] or recipe.get("autoPipelineJob"):return recipe
    job=hashlib.sha256(("automatic-final:"+uid).encode()).hexdigest()[:32]
    return dict(recipe,samples=recipe["samples"] if preserve_samples else cfg["raySamples"],autoPipelineJob=job,autoPipelineControls=cfg["useControls"])

def apply_pending(db):
    """Existing untouched captures use the selected pass; retain partially rendered frame settings."""
    for uid,text,done in db.execute("SELECT id,recipe,completed FROM renders WHERE status IN ('queued','failed')"):
        old=json.loads(text)
        if old.get("variant")=="photorealistic" or old.get("rawOnly") or old.get("autoPipelineJob") or "samples" not in old:continue
        plan=prepare(db,uid,old,preserve_samples=bool(done))
        if plan!=old:db.execute("UPDATE renders SET recipe=? WHERE id=?",(json.dumps(plan,separators=(",",":")),uid))

def adapter_spec(data):
    """Select the newest trained family with actual usable weights, not a fabricated training result."""
    from mflux_jobs import Jobs,latest_checkpoint
    trainer=Jobs(data)
    for j in sorted(trainer._records(),key=lambda x:x["created"],reverse=True):
        if j["kind"]!="train":continue
        if j["status"]=="complete":
            try:trainer.adapter(j["id"]);return dict(lora=j["id"])
            except (ValueError,OSError):pass
        saved=latest_checkpoint(trainer.folder(j["id"]))
        if saved:return dict(checkpointTrain=j["id"],checkpointStep=saved[0],checkpointNow=True)
    return {}

def queue_ready(world,data):
    """Called by the renderer's existing worker after the ray pass (including recovery)."""
    from photo_transform import PhotoJobs
    jobs=PhotoJobs(data)
    with world.lock,world.db:
        rows=world.db.execute("""SELECT id,recipe FROM renders WHERE status='ready'
            AND json_extract(recipe,'$.autoPipelineJob') IS NOT NULL
            AND coalesce(json_extract(recipe,'$.autoPipelineQueued'),0)=0
            AND coalesce(json_extract(recipe,'$.autoPipelineError'),'')=''
            ORDER BY created,rowid""").fetchall()
        for uid,text in rows:
            plan=json.loads(text);key=plan["autoPipelineJob"]
            try:
                from mflux_jobs import check_id
                if (jobs.jobs/check_id(key)/"manifest.json").is_file():
                    job=jobs.read(key)
                    if job["sourceCaptureId"]!=uid or not job.get("autoPipeline"):raise ValueError("Pipeline receipt conflict")
                    if job["status"] in ("queued","waiting","running"):jobs.ensure_worker()
                else:
                    spec=dict(requestId=key,variant="rendered",autoPipeline=True,useControls=bool(plan.get("autoPipelineControls")),**adapter_spec(data))
                    job=(jobs.queue_video if plan["kind"]=="video" else jobs.queue_photo)(world.db,uid,spec)
                    if job["id"]!=key:raise ValueError("Pipeline receipt conflict")
                plan["autoPipelineQueued"]=True
                world.db.execute("UPDATE renders SET recipe=? WHERE id=?",(json.dumps(plan,separators=(",",":")),uid))
                return job["status"] in ("queued","waiting","running")
            except (OSError,ValueError,KeyError) as exc:
                plan["autoPipelineError"]=str(exc)
                world.db.execute("UPDATE renders SET recipe=? WHERE id=?",(json.dumps(plan,separators=(",",":")),uid))
    return False

def retry(db,data,uid):
    from photo_transform import PhotoJobs
    row=db.execute("SELECT recipe,status FROM renders WHERE id=?",(uid,)).fetchone()
    if not row or row[1]!="ready":return False
    plan=json.loads(row[0]);key=plan.get("autoPipelineJob")
    if not key:return False
    jobs=PhotoJobs(data)
    try:j=jobs.read(key)
    except (OSError,ValueError):j=None
    failed=bool(j and j["status"] in ("failed","stopped"))
    if failed or (j is None and plan.get("autoPipelineError")):
        # The failed execution is immutable evidence. A user-directed retry
        # creates a new inference receipt on the same completed lighting pass.
        # Queue admission reads the current owner prompt and shared LoRA stack.
        attempts=plan.setdefault("autoPipelineAttempts",[])
        attempts.append(dict(id=key,status=j["status"] if j else "not queued",
                             error=(j or {}).get("error") or plan.get("autoPipelineError","")))
        plan["autoPipelineJob"]=hashlib.sha256(("automatic-retry:"+key).encode()).hexdigest()[:32]
        plan.pop("autoPipelineError",None);plan.pop("autoPipelineQueued",None)
        plan["autoPipelineControls"]=settings(db)["useControls"]
        db.execute("UPDATE renders SET recipe=? WHERE id=?",(json.dumps(plan,separators=(",",":")),uid))
    # A replay while this new receipt is pending or finished must not
    # recreate Blender work or launch a second independent conversion.
    return True

def stop_source(db,data,uid):
    from photo_transform import PhotoJobs
    row=db.execute("SELECT recipe FROM renders WHERE id=?",(uid,)).fetchone()
    if not row:return
    key=json.loads(row[0]).get("autoPipelineJob")
    if key:
        jobs=PhotoJobs(data)
        try:
            j=jobs.read(key)
            if j.get("sourceCaptureId")==uid and j.get("autoPipeline") and j["status"] in ("queued","waiting","running"):jobs.stop_job(key)
        except (OSError,ValueError):pass


def record_failure(data,job,error):
    import sqlite3
    try:
        with sqlite3.connect(Path(data)/"room.sqlite",timeout=30) as db:
            row=db.execute("SELECT recipe FROM renders WHERE id=? AND status!='cancelled'",(job["sourceCaptureId"],)).fetchone()
            if row:
                plan=json.loads(row[0])
                if plan.get("autoPipelineJob")==job["id"]:
                    plan["autoPipelineError"]=error
                    db.execute("UPDATE renders SET recipe=? WHERE id=?",(json.dumps(plan,separators=(",",":")),job["sourceCaptureId"]))
    except (OSError,ValueError,sqlite3.Error) as exc:
        # The transform's own durable manifest already holds its real error.
        logging.warning('Could not project final conversion receipt (%s)',type(exc).__name__)
