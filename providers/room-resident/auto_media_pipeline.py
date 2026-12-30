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

def prepare(db,uid,recipe,*,preserve_samples=False,new_capture=True):
    cfg=settings(db)
    if not cfg["enabled"] or recipe.get("autoPipelineJob"):return recipe
    job=hashlib.sha256(("automatic-final:"+uid).encode()).hexdigest()[:32]
    result=dict(recipe,samples=recipe["samples"] if preserve_samples else cfg["raySamples"],autoPipelineJob=job,autoPipelineControls=cfg["useControls"])
    if new_capture and recipe["kind"]=="video":
        result["autoVideoPipeline"]="wan-depth-v1"
        # Imported movies and metadata-only records lack a replayable shutter.
        if (recipe.get("frames",0)>1 and not recipe.get("ownerViewPacket")
                and isinstance((recipe.get("state") or {}).get("clock"),(int,float))):
            from native_video_test import CONTINUITY_WINDOW_POLICY,keyframe_indices,validate_ray_keyframes
            from adaptive_keyframes import select_keyframes
            # Resolve once at the shutter. Retries keep the same indices,
            # even if the motion detector is subsequently updated.
            policy=CONTINUITY_WINDOW_POLICY
            mandatory=keyframe_indices(recipe["frames"],policy)
            indices=select_keyframes(recipe,mandatory)
            result.update(autoVideoPipeline="wan-depth-v2",wanWindowPolicy=policy,
                          rayKeyframes=validate_ray_keyframes(recipe["frames"],policy,indices),
                          controlData="union-v1",depthSource="Raster camera true depth")
    return result

def apply_pending(db):
    """Existing untouched captures use the selected pass; retain partially rendered frame settings."""
    for uid,text,done in db.execute("SELECT id,recipe,completed FROM renders WHERE status IN ('queued','failed')"):
        old=json.loads(text)
        if old.get("variant")=="photorealistic" or old.get("rawOnly") or old.get("autoPipelineJob") or "samples" not in old:continue
        plan=prepare(db,uid,old,preserve_samples=bool(done),new_capture=False)
        if plan!=old:db.execute("UPDATE renders SET recipe=? WHERE id=?",(json.dumps(plan,separators=(",",":")),uid))

def adapter_spec(data, selection="auto"):
    """Select the newest trained family with actual usable weights, not a fabricated training result."""
    from mflux_jobs import Jobs,latest_checkpoint,checkpoints,check_id
    trainer=Jobs(data)
    if selection=="base":return {}
    if selection!="auto":
        if not isinstance(selection,str) or ":" not in selection:raise ValueError("Choose an available trained model or checkpoint")
        key,version=selection.split(":",1);check_id(key)
        if version=="final":trainer.adapter(key);return dict(lora=key)
        run=trainer.read(key)
        if run["kind"]!="train":raise ValueError("Selected model unavailable")
        if version=="latest":
            if run["status"]=="complete":
                try:trainer.adapter(key);return dict(lora=key)
                except (OSError,ValueError):pass
            saved=latest_checkpoint(trainer.folder(key))
            if saved:return dict(checkpointTrain=key,checkpointStep=saved[0],checkpointNow=True)
        elif version.isdecimal():
            step=int(version)
            if any(row[0]==step for row in checkpoints(trainer.folder(key))):
                return dict(checkpointTrain=key,checkpointStep=step,checkpointNow=True)
        raise ValueError("Selected trained model or checkpoint is unavailable")
    for j in sorted(trainer._records(),key=lambda x:x["created"],reverse=True):
        if j["kind"]!="train":continue
        if j["status"]=="complete":
            try:trainer.adapter(j["id"]);return dict(lora=j["id"])
            except (ValueError,OSError):pass
        saved=latest_checkpoint(trainer.folder(j["id"]))
        if saved:return dict(checkpointTrain=j["id"],checkpointStep=saved[0],checkpointNow=True)
    return {}

def model_choices(data):
    """List actual saved weights; choices remain independent of training scheduling."""
    from mflux_jobs import Jobs,checkpoints
    trainer=Jobs(data);result=[]
    # The named catalog is an organization layer; it does not rename immutable
    # model lineages or alter the checkpoint identities used by existing jobs.
    groups_path=Path(data)/"mflux-training"/"groups.json"
    try:groups=json.loads(groups_path.read_text())
    except (OSError,ValueError):groups=[]
    names={}
    for group in groups:
        for dataset in group.get("datasets",[]):names.setdefault(dataset,[]).append(group.get("name",""))
    for j in sorted(trainer._records(),key=lambda x:x["created"],reverse=True):
        if j["kind"]!="train":continue
        key=j["id"];lineage=trainer.lineage(j)
        label=lineage["modelName"]+" · v"+str(lineage["modelVersion"])
        group_names=[x for x in names.get(j.get("dataset"),[]) if x]
        if group_names:label=" / ".join(group_names)+" — "+label
        saved=checkpoints(trainer.folder(key))
        final=False
        try:trainer.adapter(key);final=True
        except (OSError,ValueError):pass
        if final or saved:
            result.append(dict(value=key+":latest",label=label+" · follow latest usable weights",trigger=j.get("trigger","")))
        if final:result.append(dict(value=key+":final",label=label+" · final adapter",trigger=j.get("trigger","")))
        result.extend(dict(value=key+":"+str(step),label=label+" · checkpoint "+str(step),trigger=j.get("trigger","")) for step,_,_ in reversed(saved))
    actual=adapter_spec(data)
    current=(actual.get("lora","")+":final" if actual.get("lora") else
             actual.get("checkpointTrain","")+":"+str(actual["checkpointStep"]) if actual.get("checkpointTrain") else "base")
    resolved=next((row for row in result if row["value"]==current),dict(label="base model",trigger=""))
    label=resolved["label"]
    return [dict(value="auto",label="Automatic — newest usable model ("+label+")",trigger=resolved.get("trigger","")),
            dict(value="base",label="Base model (no trained adapter)"),*result]

def queue_ready(world,data,*,handoff=None):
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
            if handoff is not None and handoff["captures"].get(uid)!=key:continue
            try:
                from mflux_jobs import check_id
                if (jobs.jobs/check_id(key)/"manifest.json").is_file():
                    job=jobs.read(key)
                    if job["sourceCaptureId"]!=uid or not job.get("autoPipeline"):raise ValueError("Pipeline receipt conflict")
                    if job["status"] in ("queued","waiting","running"):jobs.ensure_worker()
                else:
                    from hf_loras import primary_enabled
                    owner_settings=jobs.external_loras.settings()
                    adapter=adapter_spec(data,owner_settings["defaultModel"]) if primary_enabled(owner_settings) else {}
                    spec=dict(requestId=key,variant="rendered",autoPipeline=True,useControls=bool(plan.get("autoPipelineControls")),**adapter)
                    # The source has no transform receipt yet. Adopt the
                    # current production backend at admission without altering
                    # the existing immutable capture or previously queued jobs.
                    if plan["kind"]=="video":
                        spec.update(videoBackend="rented-wan",productionVideo=True,referenceMotion="depth",appearanceKeyframes=True)
                    job=(jobs.queue_video if plan["kind"]=="video" else jobs.queue_photo)(world.db,uid,spec,owner_settings=owner_settings)
                    if job["id"]!=key:raise ValueError("Pipeline receipt conflict")
                plan["autoPipelineQueued"]=True
                world.db.execute("UPDATE renders SET recipe=? WHERE id=?",(json.dumps(plan,separators=(",",":")),uid))
                return job["status"] in ("queued","waiting","running")
            except (OSError,ValueError,KeyError) as exc:
                plan["autoPipelineError"]=str(exc)
                world.db.execute("UPDATE renders SET recipe=? WHERE id=?",(json.dumps(plan,separators=(",",":")),uid))
    return False

def upstream_media(world):
    """Capture identities and their eventual immutable transform receipts."""
    with world.lock:
        rows=world.db.execute("SELECT id,status,recipe FROM renders WHERE status IN ('queued','rendering','ready')").fetchall()
    result={}
    for uid,status,text in rows:
        plan=json.loads(text);key=plan.get("autoPipelineJob")
        if status in ("queued","rendering") or (key and not plan.get("autoPipelineQueued") and not plan.get("autoPipelineError") and not plan.get("renderedDeleted")):
            result[uid]=key
    return result

def caption_batches(data):
    """Read durable batch IDs and priority; never read captions or samples."""
    from mflux_jobs import ID
    records={}
    for p in (Path(data)/"mflux-training"/"sources").glob("*/manifest.json"):
        if not ID.fullmatch(p.parent.name) or p.parent.is_symlink():continue
        try:
            j=json.loads(p.read_text()).get("captionJob") or {}
            if j.get("id") and (j.get("status") in ("queued","running") or j.get("current") is not None):
                records[p.parent.name]=j
        except (OSError,ValueError):continue
    return records

def prioritized_caption_batches(data):
    """Priority is resource allocation for the caption queue, not a resident-only pause."""
    records=caption_batches(data)
    if not any(j.get("priority") and j.get("status") in ("queued","running") for j in records.values()):return {}
    return {uid:j["id"] for uid,j in records.items() if j.get("status") in ("queued","running")}

def pending_caption_batches(data,cohort):
    records=caption_batches(data)
    return any(records.get(uid,{}).get("id")==key for uid,key in cohort.items())

def pending_handoff(world,data,handoff,*,include_captures=True):
    """Resolve both stages after a crash, including before transform creation."""
    if pending_caption_batches(data,handoff.get("captionBatches",{})):return True
    if not include_captures:return False
    from photo_transform import PhotoJobs
    from mflux_jobs import ACTIVE
    jobs=PhotoJobs(data)
    with world.lock:
        for uid,key in handoff["captures"].items():
            row=world.db.execute("SELECT status,recipe FROM renders WHERE id=?",(uid,)).fetchone()
            if key:
                try:
                    job=jobs.read(key)
                    if job["status"] in ACTIVE:return True
                    continue
                except (OSError,ValueError):pass
            if not row or row[0] in ("cancelled","failed"):continue
            plan=json.loads(row[1])
            if row[0] in ("queued","rendering"):return True
            if key and plan.get("autoPipelineJob")==key and not (plan.get("autoPipelineError") or plan.get("renderedDeleted")):return True
    return False

def coordinate(world,data,*,manual_pause=False):
    """Single capture-to-transform handoff, with restart-safe ownership in trainer manifest."""
    from mflux_jobs import Jobs,ACTIVE
    trainer=Jobs(data);trainer.coordinate_compute();records=trainer._records()
    for j in records:
        h=j.get("mediaHandoff")
        if not h:continue
        if not h.get("step"):
            if j["status"] not in ACTIVE:trainer.clear_unadmitted_media(j["id"])
            continue
        if j["status"] in ACTIVE:return None
        if j["status"]!="stopped" or not pending_handoff(world,data,h,include_captures=not manual_pause):
            trainer.finish_media_handoff(j["id"],h["step"])
            return None
        return dict(h,train=j["id"])
    # Queued training jobs have not yet acquired the model; only interrupt a
    # running trainer, and let explicit checkpoint tests finish their handoff.
    active=next((j for j in records if j["status"]=="running" and j.get("executionBackend")!="rented" and not j.get("checkpointTest") and not j.get("stopRequested") and not j.get("computeHandoff")),None)
    if active:trainer.request_media_handoff(active["id"],{} if manual_pause else upstream_media(world),prioritized_caption_batches(data))
    return None

def retry(db,data,uid):
    from photo_transform import PhotoJobs,recover_saved_local_dimensions,saved_local_dimension_failure
    row=db.execute("SELECT recipe,status FROM renders WHERE id=?",(uid,)).fetchone()
    if not row or row[1]!="ready":return False
    plan=json.loads(row[0]);key=plan.get("autoPipelineJob")
    if not key:return False
    jobs=PhotoJobs(data)
    try:j=jobs.read(key)
    except (OSError,ValueError):j=None
    if j and j.get("autoPipeline") and j.get("sourceCaptureId")==uid and saved_local_dimension_failure(j):
        # Finish the original job before allocating a new one. A damaged
        # or unrelated result still takes the ordinary owner retry path.
        try:
            recover_saved_local_dimensions(jobs,key)
            return True
        except BlockingIOError:
            return True  # Another finalizer already owns this exact job.
        except (FileNotFoundError,ValueError,KeyError):
            pass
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
