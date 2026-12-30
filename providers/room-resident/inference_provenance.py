"""Immutable result provenance; do not consult current Training settings.

A published recipe is authoritative for the result it names. Older records may
be enriched only from that exact completed job and its durable worker receipts.
No historical file is rewritten simply because an owner opens the details.
"""
import hashlib
import json
import math
import os
import re
import tempfile
import time
from pathlib import Path

_ID=re.compile(r"[a-f0-9]{32}\Z")
_SHA=re.compile(r"[a-f0-9]{64}\Z")
_REV=re.compile(r"[a-f0-9]{40,64}\Z")


def _obj(v):return v if isinstance(v,dict) else {}
def _rows(v):return v if isinstance(v,list) else []
def _id(v):return isinstance(v,str) and bool(_ID.fullmatch(v))
def _sha(v):return v if isinstance(v,str) and _SHA.fullmatch(v) else None
def _number(v):return v if type(v) in (int,float) and math.isfinite(v) else None
def _first(*values):return next((v for v in values if v is not None),None)
def _read(path):
    try:
        if not path.is_file() or path.is_symlink():return {}
        return _obj(json.loads(path.read_text()))
    except (OSError,ValueError,UnicodeError):return {}


def _job_folder(data,key):
    if not _id(key):return None
    root=Path(data)/"Gallery"/".mflux-transforms"/"jobs"/key
    if any(x.is_symlink() for x in (root,root.parent,root.parent.parent,root.parent.parent.parent)):return None
    return root


def _matched_job(data,key,recipe=None):
    root=_job_folder(data,key)
    if root is None:return {},None
    j=_read(root/"manifest.json")
    if not j or j.get("id")!=key or j.get("status")!="complete" or j.get("resultId")!=key:return {},root
    if recipe and (j.get("sourceCaptureId")!=recipe.get("sourceCaptureId") or
                   ("sourceVariant" in recipe and j.get("sourceVariant")!=recipe["sourceVariant"])):return {},root
    return j,root


def _snapshot(value):
    """Normalize a recorded HF snapshot, never reveal a filesystem path."""
    if not isinstance(value,str):return {}
    parts=Path(value).parts
    for i,p in enumerate(parts[:-1]):
        if p=="snapshots" and _REV.fullmatch(parts[i+1]):
            repo=parts[i-1][len("models--"):].replace("--","/",1) if i and parts[i-1].startswith("models--") else None
            return {"revision":parts[i+1],"repository":repo}
    if _REV.fullmatch(value):return {"revision":value}
    return {}


def _runtime_version(executable):
    try:
        path=Path(executable)
        # Python in a tool venv is commonly a symlink to the framework bin;
        # prefer its actual invoked environment, then a resolved CLI launcher.
        roots=(path.absolute().parent.parent,path.resolve().parent.parent)
        files=next((v for root in roots if len(v:=list(root.glob("lib/python*/site-packages/mflux-*.dist-info/METADATA")))==1),[])
        if files:
            with files[0].open() as f:
                for line in f:
                    if line.startswith("Version: "):return line.split(":",1)[1].strip()
    except (OSError,ValueError):pass
    return None


def _file_sha(path):
    try:
        h=hashlib.sha256()
        with Path(path).open("rb") as f:
            for chunk in iter(lambda:f.read(1<<20),b""):h.update(chunk)
        return h.hexdigest()
    except (OSError,ValueError):return None


def capture_local_execution(folder,job,model_path,layers,executable,*,guidance=None,scheduler=None,seed_policy=None):
    """Record the actual local command configuration before inference starts.

    This is not a new inference. Hash the exact adapter files being passed to
    the worker; only filenames, digests and the actual configured values are
    retained. A multi-pass/resumed clip can retain multiple actual receipts.
    Failure to record provenance never destroys the otherwise valid output.
    """
    folder=Path(folder)
    target=folder/"inference-execution.json"
    snapshot=_snapshot(str(model_path))
    row=dict(schema=1,jobId=job.get("id"),stage="local-final",backend="local",
             baseRepository=snapshot.get("repository"),baseRevision=snapshot.get("revision"),
             model=job.get("model"),runtimeVersion=_runtime_version(executable),quantization=4,
             configuredSteps=job.get("steps"),seed=job.get("seed"),strength=job.get("strength"),
             width=job.get("width"),height=job.get("height"),prompt=job.get("prompt"),
             controls=job.get("useControls"),depthStrength=job.get("depthStrength"),poseStrength=job.get("poseStrength"),
             guidance=guidance,scheduler=scheduler,seedPolicy=seed_policy,
             adapterLayers=[dict(file=Path(path).name,scale=scale,sha256=_file_sha(path)) for path,scale in layers])
    try:
        old=_read(target);entries=_rows(old.get("executions")) if old.get("jobId")==job.get("id") else []
        # Identical resumed configurations are one recorded version, not a
        # repeated hash entry. If weights/settings really changed, keep both.
        if not any(all(r.get(k)==v for k,v in row.items()) for r in entries if isinstance(r,dict)):
            entries.append(dict(row,recordedAt=time.time()))
        fd,tmp=tempfile.mkstemp(prefix=".inference-provenance-",dir=folder)
        try:
            with os.fdopen(fd,"w") as f:
                json.dump(dict(schema=1,jobId=job.get("id"),executions=entries),f,separators=(",",":"),allow_nan=False)
                f.flush();os.fsync(f.fileno())
            os.replace(tmp,target)
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
    except (OSError,ValueError,TypeError):pass


def _log_evidence(folder,name):
    """Recognize only explicit worker progress and applied-layer statements.

    Do not return raw log text or interpret download progress as denoising.
    Multiple completed denoise totals remain ambiguous instead of inventing
    which one created the final result.
    """
    result=dict(completedDenoiseCounts=[],appliedGroups=[],runtimeVersion=None,baked=None,bakedUpdatePercent=None)
    if folder is None:return result
    path=folder/name
    if not path.is_file() or path.is_symlink():return result
    steps=set();versions=set();groups=[];group=None;percentages=set()
    # tqdm writes carriage returns as well as newlines; universal newline
    # translation preserves the actual lines without reading the media.
    try:
        with path.open("r",encoding="utf-8",errors="replace",newline=None) as f:
            for line in f:
                line=re.sub(r"\x1b\[[0-9;?]*[A-Za-z]","",line).strip()
                m=re.match(r"^100%\|[^|]*\|\s*(\d+)/(\d+)\s*\[",line)
                if m and int(m.group(1))==int(m.group(2)) and int(m.group(1))>0:steps.add(int(m.group(1)))
                if re.search(r"Loading \d+ LoRA file\(s\)",line):group=[]
                m=re.search(r"Applying LoRA:\s*([^\s/\\]+\.safetensors)\s*\(scale=([-+0-9.eE]+)\)",line)
                if m and group is not None:
                    try:
                        scale=float(m.group(2))
                        if math.isfinite(scale):group.append(dict(file=m.group(1),scale=scale))
                    except ValueError:pass
                if "All LoRA weights applied successfully" in line and group is not None:
                    groups.append(group);group=None
                if "LoRA weights baked successfully" in line:result["baked"]=True
                if "baked weights hold " in line:
                    m=re.search(r"baked weights hold\s+(\d+(?:\.\d+)?)%",line)
                    if m:percentages.add(float(m.group(1)))
                m=re.match(r"^[+ ]*mflux==([0-9][\w.\-+]*)\s*$",line,re.I)
                if m:versions.add(m.group(1))
    except OSError:return result
    result["completedDenoiseCounts"]=sorted(steps)
    # Same repeated application receipt is one observation.
    for g in groups:
        if g not in result["appliedGroups"]:result["appliedGroups"].append(g)
    if len(versions)==1:result["runtimeVersion"]=next(iter(versions))
    if len(percentages)==1:result["bakedUpdatePercent"]=next(iter(percentages))
    return result


def _training_label(data,run):
    """Use only the saved original train run's own name/trigger, not catalog settings."""
    if not _id(run):return {}
    # Existing Jobs root is a durable original training manifest.
    root=Path(data)/"mflux-jobs"/"jobs"/run
    if any(x.is_symlink() for x in (root,root.parent,root.parent.parent)):return {}
    j=_read(root/"manifest.json")
    if j.get("id")!=run or j.get("kind")!="train":return {}
    return {k:j[k] for k in ("name","title","datasetName","trigger","modelName","modelId","modelVersion") if isinstance(j.get(k),(str,int)) and type(j.get(k)) is not bool}


def _layer_rows(data,recipe,job,*,appearance=False,reference=None):
    """Resolve actual frozen selected rows; never resolve current default models."""
    reference=_obj(reference)
    stack=(recipe.get("appearanceAdapterStack") if appearance else recipe.get("adapterStack"))
    if stack is None:stack=job.get("adapterStack")
    lora=_first(reference.get("lora"),recipe.get("appearancePrimaryModel") if appearance else recipe.get("lora"),job.get("lora"))
    train=_first(reference.get("checkpointTrain"),recipe.get("appearanceCheckpointTrain") if appearance else recipe.get("checkpointTrain"),job.get("checkpointTrain"))
    step=_first(reference.get("checkpointSteps"),recipe.get("appearanceCheckpointSteps") if appearance else recipe.get("checkpointSteps"),job.get("checkpointSteps"))
    # The recorded imported metadata is an immutable repo/revision/SHA selection.
    imports=_first(job.get("importedLoras"),recipe.get("importedLoras") if not appearance else None)
    imported={r.get("id"):r for r in _rows(imports) if isinstance(r,dict)}
    rows=[]
    if appearance and stack==[] and reference.get("adapterLayers") and (train or lora):
        # The historical final Wan stack was explicitly empty. The separate
        # Z-Image reference receipt records a primary file that was applied.
        stack=None
    if isinstance(stack,list):
        source="Recorded ordered adapter stack"
        entries=stack
    else:
        source="Legacy saved adapter selections; order not recorded"
        entries=[]
        if train or lora:
            entries.append(dict(kind="primary",scale=job.get("trainedAdapterWeight") if appearance else _first(recipe.get("trainedAdapterWeight"),job.get("trainedAdapterWeight"))))
        entries.extend(dict(kind="imported",id=r.get("id"),scale=r.get("scale"),**({"trigger":r["trigger"]} if "trigger" in r else {})) for r in _rows(imports) if isinstance(r,dict))
        if not entries and imports is None:
            return None,"Adapter selection not recorded"
        if imports is None:source="Legacy saved primary; additional imported selections and order not recorded"
    for raw in entries:
        if not isinstance(raw,dict) or raw.get("enabled") is False:continue
        kind=raw.get("kind")
        if kind=="primary":
            # A primary slot can be enabled with no resolved trained adapter.
            # Such a slot supplied no file and is not an applied layer.
            run=train or lora
            if not run:continue
            rr=_training_label(data,run)
            # Triggers from aggregated job.trigger may refer to multiple
            # layers. The original training manifest is the per-run source.
            trigger=_first(raw.get("trigger"),rr.get("trigger"))
            rows.append(dict(kind="trained",role="Primary",name=_first(raw.get("name"),rr.get("modelName"),rr.get("name"),rr.get("title"),rr.get("datasetName")),
                runId=run,trainingModelId=rr.get("modelId"),trainingModelVersion=rr.get("modelVersion"),checkpointStep=step,versionKind="checkpoint" if step is not None else ("final" if lora else None),
                modelId=None,weight=_number(raw.get("scale")),trigger=trigger,sha256=_sha(raw.get("sha256")),
                snapshotFile=None))
        elif kind=="trained":
            run=raw.get("runId");rr=_training_label(data,run)
            cp=raw.get("checkpointStep")
            rows.append(dict(kind="trained",role="Trained",name=_first(raw.get("name"),rr.get("modelName"),rr.get("name"),rr.get("title"),rr.get("datasetName")),
                runId=run,trainingModelId=rr.get("modelId"),trainingModelVersion=rr.get("modelVersion"),checkpointStep=cp,versionKind="checkpoint" if cp is not None else ("final" if raw.get("model") else None),
                modelId=raw.get("model"),weight=_number(raw.get("scale")),trigger=_first(raw.get("trigger"),rr.get("trigger")),
                sha256=_sha(raw.get("sha256")),snapshotFile=Path(raw["file"]).name if isinstance(raw.get("file"),str) else None))
        elif kind=="imported":
            meta=_obj(imported.get(raw.get("id")))
            rows.append(dict(kind="imported",role="Imported",name=_first(meta.get("filename"),raw.get("filename")),
                adapterId=raw.get("id"),repository=_first(meta.get("repo"),raw.get("repo")),revision=_first(meta.get("revision"),raw.get("revision")),
                weight=_number(_first(raw.get("scale"),meta.get("scale"))),trigger=_first(raw.get("trigger"),meta.get("trigger")),
                sha256=_sha(_first(meta.get("sha256"),raw.get("sha256"))),snapshotFile=(raw["id"]+".safetensors") if _id(raw.get("id")) else None))
    # Some older records had no weights at all; missing metadata is not no LoRA.
    return rows,source


def _actual_layers(rows,proof):
    """Correlate an actual ordered layer receipt only when it matches exactly."""
    proof=_rows(proof)
    if rows is None or len(rows)!=len(proof) or any(not isinstance(p,dict) for p in proof):return False
    if any(r.get("weight") is not None and _number(p.get("scale"))!=r["weight"] for r,p in zip(rows,proof)):return False
    # Local file receipts identify every non-primary layer by its recorded
    # snapshot basename. Remote photo names are unique transport indices;
    # matching the known immutable ordered manifest is the binding there.
    for pos,(r,p) in enumerate(zip(rows,proof),1):
        file=p.get("file")
        if isinstance(file,str) and not file.startswith("adapter-") and r.get("snapshotFile") and Path(file).name!=r["snapshotFile"]:return False
    for pos,(r,p) in enumerate(zip(rows,proof),1):
        if _number(p.get("scale")) is not None:r["weight"]=p["scale"]
        if _sha(p.get("sha256")):r["sha256"]=_sha(p["sha256"]);r["hashEvidence"]="Actual worker layer receipt"
        if isinstance(p.get("file"),str):r["appliedFilename"]=Path(p["file"]).name
        r["order"]=pos
    return True


def _model_recipe(job,recipe):
    """Match worker evidence to the actual grid, retaining gallery dimensions separately."""
    fit=_obj(recipe.get("dimensionFit"))
    if recipe.get("kind")!="photo" or not fit:return recipe
    output=(recipe.get("width"),recipe.get("height"))
    grid=(fit.get("inferenceWidth"),fit.get("inferenceHeight"))
    if (output!=(job.get("width"),job.get("height"))
            or output!=(fit.get("outputWidth"),fit.get("outputHeight"))
            or not all(type(side) is int and side>=16 for side in output)
            or grid!=tuple(side//16*16 for side in output)):return recipe
    if not recipe.get("outputRecoveredWithoutInference") and (
            job.get("inferenceGrid")!=16 or grid!=(job.get("inferenceWidth"),job.get("inferenceHeight"))):
        return recipe
    return dict(recipe,width=grid[0],height=grid[1])


def _metadata(folder,job,recipe):
    if folder is None:return {}
    v=_read(folder/"result.metadata.json")
    if not v:return {}
    for key in ("width","height","seed"):
        expected=_first(recipe.get(key),job.get(key))
        if expected is not None and v.get(key)!=expected:return {}
    if job.get("prompt") is not None and v.get("prompt")!=job["prompt"]:return {}
    return v


def _execution(folder,job,recipe):
    if folder is None:return []
    saved=_read(folder/"inference-execution.json")
    if saved.get("schema")!=1 or saved.get("jobId")!=job.get("id"):return []
    out=[]
    for row in _rows(saved.get("executions")):
        if not isinstance(row,dict) or row.get("jobId")!=job.get("id") or row.get("backend")!="local":continue
        if any(_first(recipe.get(k),job.get(k)) is not None and row.get(k)!=_first(recipe.get(k),job.get(k)) for k in ("width","height","seed")):continue
        if job.get("prompt") is not None and row.get("prompt")!=job["prompt"]:continue
        out.append(row)
    return out


def _trigger_prefix(recipe,job,appearance=False):
    value=_first(recipe.get("appearanceTriggerPrefix") if appearance else recipe.get("triggerPrefix"),job.get("triggerPrefix"))
    if value is not None:return value
    if job.get("includeTrigger") is False:return ""
    trigger=job.get("trigger");prompt=job.get("prompt")
    if job.get("includeTrigger") is True and isinstance(trigger,str) and isinstance(prompt,str):
        if not trigger:return ""
        if prompt==trigger or prompt.startswith(trigger+", "):return trigger
    return None


def _zstage(data,recipe,job,folder,*,appearance=False,reference=None):
    ref=_obj(reference)
    # Actual photo backend and requested backend are distinct. Older results
    # may not have observed executionBackend; don't silently assume a rental.
    backend=_first(recipe.get("actualPhotoBackend"),recipe.get("actualVideoBackend"),job.get("actualPhotoBackend"),
                   job.get("actualVideoBackend"),recipe.get("executionBackend"),job.get("executionBackend"))
    if appearance:backend=_first(ref.get("backend"),"local" if ref.get("modelSnapshot") else None,
                               recipe.get("actualVideoBackend") if recipe.get("actualVideoBackend")!="rented-wan" else None,
                               recipe.get("actualPhotoBackend"),job.get("executionBackend") if ref.get("jobId")!=job.get("id") or job.get("actualVideoBackend")!="rented-wan" else None)
    requested=_first(job.get("requestedPhotoBackend"),job.get("videoBackend"),recipe.get("videoBackend"))
    model_recipe=recipe if appearance else _model_recipe(job,recipe)
    metadata=_metadata(folder,job,model_recipe) if job and recipe.get("kind")!="video" else {}
    actual_remote=backend in ("rented","rented-cuda")
    remote=_read(folder/"remote-photo-receipt.json") if actual_remote and folder is not None and job else {}
    if remote:
        remote_manifest=_read(folder/"photo-manifest.json")
        if (not job.get("remotePhotoVerified") or remote.get("backend")!="rented-cuda"
                or remote.get("resolution")!=[model_recipe.get("width"),model_recipe.get("height")]
                or (model_recipe is not recipe and remote.get("requestedResolution")!=[recipe["width"],recipe["height"]])
                or remote.get("manifestSHA256")!=_file_sha(folder/"photo-manifest.json")
                or remote_manifest.get("id")!=job.get("id") or remote.get("layers")!=remote_manifest.get("layers")):
            remote={}
    logs=_log_evidence(folder,"remote-run.log" if actual_remote else "run.log") if job else _log_evidence(None,"run.log")
    if appearance and ref.get("adapterLayers") and ref.get("modelSnapshot"):logs=dict(logs,appliedGroups=[])
    # Before explicit alignment, the command requested the full viewport and
    # MFLUX rounded internally. Keep that command's actual receipt intact.
    command_recipe=recipe if recipe.get("outputRecoveredWithoutInference") else model_recipe
    executions=_execution(folder,job,command_recipe) if not appearance and not actual_remote and job else []
    exec_row=executions[0] if len(executions)==1 else {}
    # New actual local receipts may show several distinct weight versions for
    # a resumed video. Retain all configurations; don't collapse them.
    revision=_first(remote.get("baseRevision"),_snapshot(ref.get("modelSnapshot")).get("revision"),
                    exec_row.get("baseRevision"),_snapshot(metadata.get("model_path")).get("revision"))
    repository=_first(metadata.get("model"),_snapshot(ref.get("modelSnapshot")).get("repository"),exec_row.get("baseRepository"))
    model=_first(ref.get("model"),recipe.get("model") if not appearance else None,job.get("model"))
    quant=_first(metadata.get("quantize"),exec_row.get("quantization"),4 if isinstance(model,str) and "4-bit" in model else None)
    rows,order=_layer_rows(data,recipe,job,appearance=appearance,reference=ref)
    proof=_first(remote.get("layers"),ref.get("adapterLayers"),exec_row.get("adapterLayers"))
    selected_rows=None
    if proof is not None and _actual_layers(rows,proof):order="Actual ordered worker layer receipt"
    elif proof is not None and isinstance(proof,list) and all(isinstance(r,dict) for r in proof):
        # The actual receipt is stronger than an incompatible/absent selected
        # stack. Keep known requested identities separate; don't invent a
        # name/version binding for an unmatched actual hash.
        selected_rows=rows
        rows=[dict(kind="unknown",role="Actual worker layer",name=None,weight=_number(v.get("scale")),
              sha256=_sha(v.get("sha256")),appliedFilename=Path(v["file"]).name if isinstance(v.get("file"),str) else None,
              order=i+1,hashEvidence="Actual worker layer receipt" if _sha(v.get("sha256")) else None) for i,v in enumerate(proof)]
        order="Actual ordered worker layer receipt; saved identity mapping incomplete"
    elif len(logs["appliedGroups"])==1 and _actual_layers(rows,logs["appliedGroups"][0]):order="Saved worker log confirms layer order and weights"
    elif len(logs["appliedGroups"])==1:
        selected_rows=rows
        rows=[dict(kind="unknown",role="Actual worker layer",name=None,weight=_number(v.get("scale")),
              sha256=None,appliedFilename=Path(v["file"]).name if isinstance(v.get("file"),str) else None,
              order=i+1) for i,v in enumerate(logs["appliedGroups"][0])]
        order="Saved worker log records actual order and weights; layer identities incompletely recorded"
    else:
        for pos,r in enumerate(rows or [],1):r["order"]=pos if order.startswith("Recorded") else None
    for r in rows or []:
        if r.get("sha256") and "hashEvidence" not in r:r["hashEvidence"]="Frozen adapter selection"
        r.pop("snapshotFile",None)
    steps=logs["completedDenoiseCounts"]
    inferred_local=backend is None and bool(steps) and job and not job.get("remoteGPU")
    if inferred_local:backend="local"
    # Remote progress belongs to a verified successful rented photo, not an
    # abandoned CUDA attempt preceding a local fallback.
    progress=_read(folder/"photo-progress.json") if remote and folder is not None else {}
    actual_steps=progress.get("stepsCompleted") if progress.get("stepsCompleted")==progress.get("totalSteps") and _number(progress.get("stepsCompleted")) is not None else (steps[0] if len(steps)==1 else None)
    controls=_first(recipe.get("controlsUsed"),["depth","pose"] if job.get("useControls") is True else [] if job.get("useControls") is False else None)
    if appearance:controls=[] if ref.get("modelSnapshot") else None
    width,height=(ref.get("resolution") or [None,None]) if appearance else [model_recipe.get("width"),model_recipe.get("height")]
    result=dict(kind="appearance-reference" if appearance else "z-image",label="Z-Image appearance reference / keyframes" if appearance else "Image inference" if recipe.get("kind")=="photo" else "Z-Image video inference",
        model=model,baseRepository=repository,baseRevision=revision,runtimeVersion=_first(metadata.get("mflux_version"),exec_row.get("runtimeVersion"),logs.get("runtimeVersion")),
        quantization=quant,backend=backend,requestedBackend=requested if not appearance else None,
        width=width,height=height,frames=recipe.get("frames") if not appearance else None,fps=recipe.get("fps") if not appearance else None,
        seed=_first(ref.get("seed"),exec_row.get("seed"),recipe.get("seed") if not appearance else None,job.get("seed") if not appearance else None),
        seedPolicy=exec_row.get("seedPolicy"),configuredSteps=_first(ref.get("steps"),exec_row.get("configuredSteps"),recipe.get("steps") if not appearance else None,job.get("steps") if not appearance else None,metadata.get("steps")),
        actualSteps=actual_steps,observedCompletedDenoiseCounts=steps,stepScope="per frame" if recipe.get("kind")=="video" and not appearance else "per image",
        strength=_first(ref.get("strength"),exec_row.get("strength"),metadata.get("image_strength"),recipe.get("strength") if not appearance else None,job.get("strength") if not appearance else None),
        guidance=_first(metadata.get("guidance"),exec_row.get("guidance")),scheduler=exec_row.get("scheduler"),
        precision=metadata.get("precision"),negativePrompt=metadata.get("negative_prompt"),generationTimeSeconds=metadata.get("generation_time_seconds"),
        sourceWidth=job.get("sourceWidth"),sourceHeight=job.get("sourceHeight"),sourceFrameStart=_first(recipe.get("sourceFrameStart"),job.get("startFrame")),
        controls=controls,depthStrength=_first(metadata.get("depth_strength"),recipe.get("depthStrength"),job.get("depthStrength")) if controls and "depth" in controls else None,
        poseStrength=_first(metadata.get("pose_strength"),recipe.get("poseStrength"),job.get("poseStrength")) if controls and "pose" in controls else None,
        controlRevision=remote.get("controlRevision"),temporalStrength=_first(recipe.get("temporalStrength"),job.get("temporalStrength")) if not appearance else None,
        prompt=_first(ref.get("prompt"),recipe.get("appearanceGenerationPrompt") if appearance else recipe.get("generationPrompt"),job.get("prompt") if not appearance else None),
        promptText=job.get("promptText") if not appearance else None,sceneDescription=recipe.get("sceneDescription") or job.get("sceneDescription"),
        triggerPrefix=_trigger_prefix(recipe,job,appearance),
        adapters=rows,adapterOrderEvidence=order,lorasBaked=logs.get("baked"),bakedUpdatePercent=logs.get("bakedUpdatePercent"))
    if model_recipe is not recipe:result["dimensionFit"]=recipe["dimensionFit"]
    if selected_rows is not None:
        result["savedSelectedAdapters"]=[{k:v for k,v in r.items() if k!="snapshotFile"} for r in selected_rows]
    if len(executions)>1:
        result["executionVersions"]=[{k:r.get(k) for k in ("baseRepository","baseRevision","runtimeVersion","configuredSteps","seed","strength","adapterLayers","recordedAt")} for r in executions]
        result["executionNote"]="Saved local execution configurations differ; each recorded version is shown rather than implying one version produced every frame."
    if inferred_local:result["backendEvidence"]="Completed saved local inference log"
    elif backend is None:result["backendEvidence"]="Unknown (not recorded)"
    if appearance:
        result["referenceImageSha256"]=_sha(ref.get("sha256"))
        result["referenceJobId"]=ref.get("jobId")
    return result


def _wanstage(data,recipe,job,folder):
    proof=_read(folder/"reference-inference-receipt.json") if job and folder is not None else {}
    reference=_obj(_first(recipe.get("referenceReceipt"),job.get("referenceReceipt")))
    # A receipt must agree with the frozen reference image and clip length.
    if proof and ((reference.get("sha256") and proof.get("referenceSha256")!=reference["sha256"]) or
                  (proof.get("sourceFrames") is not None and proof.get("sourceFrames")!=recipe.get("frames"))):proof={}
    observed={}
    if folder is not None and job:
        path=folder/"remote-run.log"
        try:
            if path.is_file() and not path.is_symlink():
                with path.open("r",encoding="utf-8",errors="replace") as f:
                    for line in f:
                        for m in re.finditer(r"\bWAN (\d+):(\d+) STEP (\d+)",line):
                            begin,end,n=map(int,m.groups());key=(begin,end)
                            observed[key]=max(observed.get(key,0),n)
        except OSError:pass
    completed=_log_evidence(folder,"remote-run.log").get("completedDenoiseCounts",[]) if folder and job else []
    # Numeric callbacks alone are not proof of a completed window: the
    # older rolling log may contain only part of the denoise sequence.
    actual=proof.get("numInferenceSteps") if proof and job.get("referenceInferenceVerified") else (completed[0] if len(completed)==1 and job.get("remoteFramesCompleted")==recipe.get("frames") else None)
    return dict(kind="wan",label="Final Wan video inference",model=_first(proof.get("model"),recipe.get("model"),job.get("model")),
        baseRepository=proof.get("model"),baseRevision=proof.get("revision"),runtimeVersion=None,quantization=None,
        backend=_first(recipe.get("actualVideoBackend"),job.get("actualVideoBackend")),requestedBackend=_first(job.get("videoBackend"),recipe.get("videoBackend")),
        width=recipe.get("width"),height=recipe.get("height"),frames=recipe.get("frames"),fps=recipe.get("fps"),
        seed=proof.get("seed"),savedJobSeed=_first(job.get("seed"),recipe.get("seed")),
        configuredSteps=proof.get("numInferenceSteps"),actualSteps=actual,observedCompletedDenoiseCounts=completed,observedWindowLastStep=[dict(start=a,end=b,lastLoggedStep=n) for (a,b),n in sorted(observed.items())],
        stepScope="per native window",strength=None,guidance=proof.get("guidanceScale"),conditioningScale=proof.get("conditioningScale"),scheduler=proof.get("scheduler"),
        controls=recipe.get("controlsUsed"),motionMode=_first(proof.get("motionMode"),recipe.get("referenceMotion"),job.get("referenceMotion")),
        windows=proof.get("windows"),inferenceSeconds=proof.get("inferenceSeconds"),prompt=recipe.get("generationPrompt"),
        promptText=job.get("promptText"),sceneDescription=_first(recipe.get("sceneDescription"),job.get("sceneDescription")),
        triggerPrefix="",adapters=[],adapterOrderEvidence="No Z-Image LoRA applied directly to the native Wan model",
        referenceInferenceVerified=_first(job.get("referenceInferenceVerified"),recipe.get("referenceInferenceVerified")))


def build(data,result_id,recipe,job=None,*,publishing=False):
    if recipe.get("variant")!="photorealistic":return None
    if job is None:matched,folder=_matched_job(data,result_id,recipe)
    else:
        matched=job if publishing and job.get("id")==result_id and job.get("sourceCaptureId")==recipe.get("sourceCaptureId") else {}
        folder=_job_folder(data,result_id)
    job=matched
    sources=["Published result recipe"]
    if matched:sources.append("Matching original transform job")
    actual_backend=_first(recipe.get("actualVideoBackend"),job.get("actualVideoBackend"))
    wan=actual_backend=="rented-wan"
    if wan:
        stages=[_wanstage(data,recipe,job,folder)]
        reference=_obj(_first(recipe.get("appearanceSeedReceipt"),recipe.get("referenceReceipt"),job.get("referenceReceipt")))
        if reference:
            # Older Wan tests referenced the frozen result of another job.
            # Recover only that exact job ID and source identity, not a current adapter.
            ref_job=job;ref_folder=folder;ref_recipe=recipe
            key=reference.get("jobId")
            if _id(key) and key!=result_id:
                rc,rf=_matched_job(data,key,{"sourceCaptureId":reference.get("sourceCaptureId")})
                if rc:
                    ref_job=rc;ref_folder=rf
                    ref_recipe=dict(variant="photorealistic",kind=rc.get("transformKind","photo"),
                        sourceCaptureId=rc.get("sourceCaptureId"),lora=rc.get("lora"),checkpointTrain=rc.get("checkpointTrain"),
                        checkpointSteps=rc.get("checkpointSteps"),adapterStack=rc.get("adapterStack"),importedLoras=rc.get("importedLoras"),
                        appearanceAdapterStack=rc.get("adapterStack"),appearancePrimaryModel=rc.get("lora"),
                        appearanceCheckpointTrain=rc.get("checkpointTrain"),appearanceCheckpointSteps=rc.get("checkpointSteps"),
                        appearanceGenerationPrompt=rc.get("prompt"),appearanceTriggerPrefix=rc.get("triggerPrefix"),
                        trainedAdapterWeight=rc.get("trainedAdapterWeight"),model=rc.get("model"),
                        executionBackend=rc.get("executionBackend"),actualVideoBackend=rc.get("actualVideoBackend"),actualPhotoBackend=rc.get("actualPhotoBackend"))
                else:ref_job={};ref_folder=None
            # Newer reference configuration stores exact model, hashes and
            # inference settings. Older referenced jobs supply frozen fields.
            enriched=dict(reference)
            for key0 in ("seed","steps","strength","prompt"):
                if key0 not in enriched and key0 in ref_job:enriched[key0]=ref_job[key0]
            if "resolution" not in enriched and ref_job.get("width") and ref_job.get("height"):
                enriched["resolution"]=[ref_job["width"],ref_job["height"]]
            appearance=_zstage(data,ref_recipe,ref_job,ref_folder,appearance=True,reference=enriched)
            keyframes=_obj(_first(recipe.get("keyframeReceipt"),job.get("keyframeReceipt")))
            if keyframes:
                appearance["keyframes"]=[{k:r[k] for k in ("index","sourceFrame","sha256","sourceImageSha256") if k in r} for r in _rows(keyframes.get("keyframes")) if isinstance(r,dict)]
                appearance["keyframeReceiptDigest"]=keyframes.get("digest")
                appearance["keyframeInferenceVerified"]=_first(job.get("keyframeInferenceVerified"),recipe.get("keyframeInferenceVerified"))
            stages.append(appearance)
    else:stages=[_zstage(data,recipe,job,folder)]
    return dict(schema=1,resultId=result_id,sourceCaptureId=recipe.get("sourceCaptureId"),sourceVariant=recipe.get("sourceVariant"),
        status="frozen" if publishing else "recovered" if matched else "partial",
        recordedSources=sources,stages=stages,rayBackend=_first(recipe.get("rayBackend"),job.get("rayBackend")),
        rayReceipt=_first(recipe.get("rayReceipt"),job.get("rayReceipt")),remoteGPU=_first(recipe.get("remoteGPU"),job.get("remoteGPU")),
        remoteFallback=_first(recipe.get("remoteFailure"),job.get("remoteFailure")),remoteFramesCompleted=job.get("remoteFramesCompleted"))


def _partial(data,result_id,recipe):
    """Saved recipe survives even if optional execution evidence is malformed."""
    scalar=(str,int,float,bool,type(None))
    cleaned={k:v for k,v in _obj(recipe).items() if isinstance(v,scalar)}
    # Never turn a missing or malformed selection into a known empty list.
    for k in ("adapterStack","importedLoras","appearanceAdapterStack","controlsUsed"):
        cleaned.pop(k,None)
    wan=cleaned.get("actualVideoBackend")=="rented-wan"
    stage=dict(kind="wan" if wan else "z-image",label="Final Wan video inference" if wan else "Image inference",
               model=cleaned.get("model"),backend=_first(cleaned.get("actualPhotoBackend"),cleaned.get("actualVideoBackend")),
               width=cleaned.get("width"),height=cleaned.get("height"),seed=None if wan else cleaned.get("seed"),
               configuredSteps=None if wan else cleaned.get("steps"),strength=None if wan else cleaned.get("strength"),
               actualSteps=None,prompt=cleaned.get("generationPrompt"),adapters=[] if wan else None,
               adapterOrderEvidence="No Z-Image LoRA applied directly to native Wan" if wan else "Adapter execution evidence unavailable")
    return dict(schema=1,resultId=result_id,sourceCaptureId=cleaned.get("sourceCaptureId"),sourceVariant=cleaned.get("sourceVariant"),
                status="partial",recordedSources=["Published result recipe; some optional metadata unavailable"],stages=[stage])


def freeze(data,result_id,recipe,job):
    # Optional provenance must not prevent custody of an otherwise successfully
    # generated (possibly expensive) image or movie.
    try:return build(data,result_id,recipe,job,publishing=True)
    except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError):return _partial(data,result_id,recipe)


def result_details(db,data,item):
    if item.get("variant")!="photorealistic" or item.get("status")!="ready":return None
    row=db.execute("SELECT recipe FROM renders WHERE id=?",(item["id"],)).fetchone()
    if not row:return None
    try:recipe=_obj(json.loads(row[0]))
    except (ValueError,TypeError):recipe={}
    saved=_obj(recipe.get("inferenceProvenance"))
    if saved.get("schema")==1 and saved.get("resultId")==item["id"]:return saved
    try:return build(data,item["id"],recipe)
    except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError):return _partial(data,item["id"],recipe)
