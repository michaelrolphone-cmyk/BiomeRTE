"""Durable owner-triggered local image jobs. No model action on UI page load."""
from __future__ import annotations
import contextlib
import fcntl
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import sys
import time
import uuid
import zipfile

ID=re.compile(r"[a-f0-9]{32}")
MODEL="z-image-turbo"
MODEL_REPO="models--filipstrand--Z-Image-Turbo-mflux-4bit"
SNAPSHOT="b3a8f31115a11f2f9e2fa0bfbc8d78dcc3e6568b"
ACTIVE=("queued","waiting","running")

def local_image_work_pending(data,*,exclusive=False):
    """Only actual or denoise-ready local ML work, not ray/VLM preparation."""
    data=Path(data)
    for root in (data/"mflux-jobs"/"jobs",data/"Gallery"/".mflux-transforms"/"jobs"):
        for manifest in root.glob("*/manifest.json"):
            if not ID.fullmatch(manifest.parent.name) or manifest.parent.is_symlink():continue
            try:job=json.loads(manifest.read_text())
            except (OSError,ValueError):continue
            if job.get("checkpointTest") or job.get("mediaHandoff"):return True
            if job.get("status") not in ACTIVE or job.get("executionBackend")=="rented":continue
            phase=job.get("imageAdmission")
            if phase=="preparing" or (phase is None and job.get("describeScene") and not job.get("sceneDescription")):continue
            if exclusive and phase=="shared":continue
            return True
    return False


class Stopped(Exception):
    pass


class ModelSlotYield(Exception):
    pass


def training_backend(job,default):
    """Actual failure fallback wins; explicit owner preference otherwise wins."""
    return "local" if job.get("rentedFallback") else job.get("preferredBackend") or default

def check_id(value):
    if not isinstance(value,str) or not ID.fullmatch(value):raise ValueError("Invalid job or dataset identity")
    return value

def atomic_json(path,obj):
    tmp=path.with_name(path.name+"."+uuid.uuid4().hex+".tmp")
    tmp.write_text(json.dumps(obj,ensure_ascii=False,allow_nan=False))
    os.replace(tmp,path)

def model_snapshot():
    path=Path.home()/".cache/huggingface/hub"/MODEL_REPO/"snapshots"/SNAPSHOT
    if not path.is_dir():raise ValueError("The tested local Z-Image Turbo 4-bit model is not installed")
    return path

def executable(name):
    path=Path.home()/".local/bin"/name
    if not path.is_file():raise ValueError(name+" is not installed")
    return str(path)

def config_for(dataset_dir,output,settings,model_path):
    rank=settings["rank"]
    targets=[{"module_path":f"layers.{{block}}.{name}","blocks":{"start":0,"end":30},"rank":rank}
             for name in ("attention.to_q","attention.to_k","attention.to_v","attention.to_out.0",
                          "feed_forward.w1","feed_forward.w2","feed_forward.w3")]
    targets.extend({"module_path":name,"rank":rank} for name in ("cap_embedder.1","all_final_layer.2-1.linear"))
    return dict(model=MODEL,model_path=str(model_path),data=str(dataset_dir),seed=4,steps=9,guidance=0.0,
                quantize=4,max_resolution=settings["resolution"],low_ram=True,gradient_checkpointing=True,cache_limit_gb=2,
                training_loop=dict(num_epochs=settings["epochs"],batch_size=settings.get("batchSize",1),timestep_low=4,timestep_high=9,timestep_type="sigmoid"),
                optimizer=dict(name="AdamW",learning_rate=settings["learningRate"]),
                checkpoint=dict(save_frequency=settings["checkpointEvery"],output_path=str(output)),
                lora_layers=dict(targets=targets))

class Jobs:
    def __init__(self,data):
        self.data=Path(data);self.root=self.data/"mflux-jobs";self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.jobs=self.root/"jobs";self.jobs.mkdir(mode=0o700,exist_ok=True)
        self.process=None

    @contextlib.contextmanager
    def lock(self):
        with (self.root/"state.lock").open("a+") as handle:
            fcntl.flock(handle,fcntl.LOCK_EX)
            yield

    def folder(self,key):
        p=self.jobs/check_id(key)
        if not p.is_dir() or p.is_symlink():raise ValueError("Job not found")
        return p

    def _read(self,path):
        return json.loads((path/"manifest.json").read_text())

    def _records(self):
        return [self._read(p) for p in self.jobs.iterdir()
                if p.is_dir() and not p.is_symlink() and ID.fullmatch(p.name) and (p/"manifest.json").is_file()]

    def read(self,key):
        return self._read(self.folder(key))

    def change(self,key,**patch):
        with self.lock():
            p=self.folder(key);job=self._read(p)
            if any(job.get(k)!=v for k,v in patch.items()):
                job.update(patch,updated=time.time());atomic_json(p/"manifest.json",job)
            return job

    def listing(self,kind=None):
        jobs=sorted(self._records(),key=lambda j:j["created"],reverse=True)
        result=[self.describe(j) for j in jobs if kind is None or j["kind"]==kind]
        if any(j["status"] in ACTIVE for j in jobs):self.ensure_worker()
        return result

    def completed_steps(self,job):
        done=job.get("stepsCompleted",0)
        if job.get("executionBackend")=="rented" and job["status"]=="running":
            return max(done,job.get("remoteStepsCompleted",0))
        if job["status"]=="running":
            try:
                with (self.folder(job["id"])/"run.log").open("rb") as f:
                    f.seek(max(0,os.fstat(f.fileno()).st_size-32000));log=f.read()
                for n,total in reversed(re.findall(rb"(\d+)\s*/\s*(\d+)\s*\[",log)):
                    if int(total)==job.get("totalSteps"):return max(done,int(n))
            except OSError:pass
        return done

    def describe(self,job):
        job=dict(job)
        path=self.folder(job["id"])
        job["stepsCompleted"]=self.completed_steps(job)
        if job["kind"]=="train" and job["status"]=="queued":
            target=training_backend(job,self.compute_settings()["target"])
            job["stage"]="Queued for "+("rented GPU" if target=="rented" else "Mac GPU")+" training"

        if job["kind"]=="train":
            job.update(self.lineage(job))
            job["savedCheckpoints"]=[x[0] for x in checkpoints(path)]
            try:
                names=set()
                for prior in self.history_runs(job):
                    manifest=json.loads((self.folder(prior["id"])/"dataset-manifest.json").read_text())
                    names.update(x["image"] for x in manifest["frames"])
                job["historyImageCount"]=len(names)
            except (OSError,ValueError,KeyError):job["historyImageCount"]=job.get("images",0)
            checkpoint=latest_checkpoint(path)
            if checkpoint:job["checkpointSteps"]=checkpoint[0]
            job["adapterReady"]=(path/"adapter.safetensors").is_file() and job["status"]=="complete"
            if job.get("checkpointTest"):
                job["stage"]="Camera-roll checkpoint test; training will resume automatically"
            elif job.get("mediaHandoff"):
                h=job["mediaHandoff"]
                label="labeling and media" if h.get("captionBatches") and h.get("captures") else "dataset labeling" if h.get("captionBatches") else "queued media"
                job["stage"]=("Serving "+label+" at saved checkpoint "+str(h["step"])+"; training will resume automatically" if h.get("step") else "Waiting for training checkpoint "+str(h["target"])+" for "+label)
        if job.get("computeHandoff"):
            job["stage"]="Switching training compute at saved checkpoint "+str(job["computeHandoff"]["target"])
        return {k:v for k,v in job.items() if k not in ("settingsInternal","sourcePath")}

    @staticmethod
    def lineage(job):
        return dict(modelId=job.get("modelId",job["id"]),modelName=job.get("modelName","Model "+job["id"][:8]),
                    modelVersion=job.get("modelVersion",1),parentRun=job.get("parentRun"),
                    parentCheckpoint=job.get("parentCheckpoint"),trainingMode=job.get("trainingMode","new"),
                    includeHistory=job.get("includeHistory",False),datasetIds=job.get("datasetIds",[job["dataset"]] if job.get("dataset") else []))

    @staticmethod
    def dataset_rows(source,manifest):
        if not manifest.get("frames") or manifest.get("count")!=len(manifest["frames"]):
            raise ValueError("Invalid prepared dataset manifest")
        rows={}
        for frame in manifest["frames"]:
            name=frame.get("image")
            if not isinstance(name,str) or not re.fullmatch(r"[a-f0-9]{32}_\d+\.jpg",name):raise ValueError("Invalid prepared image name")
            image=source/name;caption=image.with_suffix(".txt")
            if image.is_symlink() or caption.is_symlink() or not image.is_file() or not caption.is_file():raise ValueError("Prepared image or caption missing")
            if caption.read_text()!=frame.get("caption") or not frame["caption"].strip():raise ValueError("Prepared caption missing or changed")
            if name in rows:raise ValueError("Duplicate prepared image")
            rows[name]=(image,caption,frame)
        return rows

    def history_runs(self,parent):
        lineage=[];seen=set()
        while parent:
            key=parent["id"]
            if key in seen:raise ValueError("Invalid model ancestry")
            seen.add(key);lineage.append(parent)
            parent=self.read(parent["parentRun"]) if parent.get("parentRun") else None
        return list(reversed(lineage))

    def queue_training(self,spec):
        key=check_id(spec.get("requestId"));dataset_id=check_id(spec.get("dataset"))
        source=self.data/"mflux-training"/"datasets"/dataset_id
        if not source.is_dir() or source.is_symlink():raise ValueError("Prepared dataset not found")
        manifest=json.loads((source/"manifest.json").read_text())
        if manifest.get("id")!=dataset_id:raise ValueError("Invalid dataset identity")
        mode=spec.get("trainingMode","new")
        if mode not in ("new","continue","fork"):raise ValueError("Choose new, continue or fork")
        parent_id=spec.get("parentRun") or None
        parent_step=spec.get("parentCheckpoint")
        if mode=="new" and (parent_id or parent_step is not None):raise ValueError("New models do not have a parent")
        if mode!="new" and not parent_id:raise ValueError("Choose a parent model version")
        history=spec.get("includeHistory",False)
        if type(history)!=bool or (mode=="new" and history):raise ValueError("Choose a parent for previous samples")
        requested_name=spec.get("modelName","")
        if not isinstance(requested_name,str):raise ValueError("Model name must be text")
        requested_name=requested_name.strip()
        parent=self.read(check_id(parent_id)) if parent_id else None
        source_adapter=None;source_checkpoint=None
        if parent:
            if parent["kind"]!="train":raise ValueError("Choose a training version")
            if parent_step is not None:
                if type(parent_step)!=int or parent_step<=0:raise ValueError("Invalid parent checkpoint")
                source_checkpoint=next((x for x in checkpoints(self.folder(parent_id)) if x[0]==parent_step),None)
                if not source_checkpoint:raise ValueError("Saved parent checkpoint unavailable")
            else:source_adapter=self.adapter(parent_id)
        settings={}
        for k,default in (("epochs",10),("rank",parent["settings"]["rank"] if parent else 16),("resolution",768)):
            value=spec.get(k,default)
            if type(value)!=int or value<1:raise ValueError(k+" must be a positive integer")
            settings[k]=value
        if "batchSize" in spec:
            batch_size=spec["batchSize"]
            if type(batch_size)!=int or batch_size<1:raise ValueError("Batch size must be a positive integer")
            settings["batchSize"]=batch_size
        if parent and settings["rank"]!=parent["settings"]["rank"]:raise ValueError("Parent adapter rank must be preserved; choose a new model to change rank")
        rate=spec.get("learningRate",0.0001)
        if type(rate) not in (int,float) or not math.isfinite(rate) or rate<=0:raise ValueError("Learning rate must be positive")
        settings["learningRate"]=rate
        rows={};dataset_ids=[]
        if history:
            for prior in self.history_runs(parent):
                folder=self.folder(prior["id"])
                prior_manifest=json.loads((folder/"dataset-manifest.json").read_text())
                rows.update(self.dataset_rows(folder/"dataset",prior_manifest))
                for did in self.lineage(prior)["datasetIds"]:
                    if did not in dataset_ids:dataset_ids.append(did)
        rows.update(self.dataset_rows(source,manifest))
        if dataset_id not in dataset_ids:dataset_ids.append(dataset_id)
        settings["checkpointEvery"]=(len(rows)+settings.get("batchSize",1)-1)//settings.get("batchSize",1)
        snapshot=model_snapshot();executable("mflux-train")
        family=self.lineage(parent) if parent else None
        model_id=family["modelId"] if mode=="continue" else key
        model_name=family["modelName"] if mode=="continue" else requested_name or ((family["modelName"]+" fork") if family else "Model "+key[:8])
        with self.lock():
            path=self.jobs/key
            if path.exists():
                job=self._read(self.folder(key))
                if (job["kind"],job["dataset"],job["settings"],job.get("trainingMode","new"),job.get("parentRun"),job.get("parentCheckpoint"),job.get("includeHistory",False),job.get("modelName","Model "+key[:8]))!=("train",dataset_id,settings,mode,parent_id,parent_step,history,model_name):raise ValueError("Job receipt conflict")
                return job
            version=1+max((self.lineage(j)["modelVersion"] for j in self._records() if j["kind"]=="train" and self.lineage(j)["modelId"]==model_id),default=0)
            path.mkdir(mode=0o700);inputs=path/"dataset";inputs.mkdir(mode=0o700)
            try:
                for image,caption,_ in rows.values():
                    os.link(image,inputs/image.name);shutil.copyfile(caption,inputs/caption.name)
                selected=dict(manifest,frames=[frame for _,_,frame in rows.values()],count=len(rows),datasetIds=dataset_ids)
                atomic_json(path/"dataset-manifest.json",selected)
                if parent:
                    adapter_path=path/"parent-adapter.safetensors"
                    if source_checkpoint:extract_checkpoint_adapter(source_checkpoint,adapter_path)
                    else:shutil.copyfile(source_adapter,adapter_path)
                    validate_adapter(adapter_path,settings["rank"])
                atomic_json(path/"train.json",config_for(inputs,path/"output",settings,snapshot))
                now=time.time();job=dict(id=key,kind="train",dataset=dataset_id,created=now,updated=now,status="queued",
                    stage="Queued for training",settings=settings,model=MODEL,quantization=4,trigger=manifest.get("trigger",""),
                    images=len(rows),totalSteps=settings["epochs"]*settings["checkpointEvery"],stepsCompleted=0,error="",stopRequested=False,
                    trainingMode=mode,modelId=model_id,modelName=model_name,modelVersion=version,parentRun=parent_id,
                    parentCheckpoint=parent_step,includeHistory=history,datasetIds=dataset_ids)
                atomic_json(path/"manifest.json",job)
            except BaseException:
                shutil.rmtree(path);raise
        self.ensure_worker();return job

    def stop_job(self,key):
        with self.lock():
            path=self.folder(key);j=self._read(path)
            if j["status"] not in ACTIVE and not j.get("checkpointTest") and not j.get("mediaHandoff") and not j.get("computeHandoff"):return j
            # A deliberate owner stop supersedes automatic test resumption.
            j.pop("checkpointTest",None)
            j.pop("mediaHandoff",None)
            j.pop("computeHandoff",None)
            j["stopRequested"]=True
            if j["status"]=="queued":j.update(status="stopped",stage="Stopped before starting")
            else:j["stage"]="Stop requested; preserving saved checkpoints"
            j["updated"]=time.time();atomic_json(path/"manifest.json",j);return j

    def resume_job(self,key,batch_size=None,*,gpu_name=None,allow_concurrent=None,backend=None):
        """Requeue the same immutable training run at its native saved boundary."""
        with self.lock():
            path=self.folder(key);j=self._read(path)
            if j["kind"]!="train":raise ValueError("Choose a training run")
            if backend is not None and backend not in ("local","rented","default"):raise ValueError("Choose Mac, rented GPU, or shared default")
            desired=None if backend=="default" else backend
            if j["status"] in ACTIVE:
                if backend is not None and desired!=j.get("preferredBackend"):
                    raise ValueError("Stop at a native checkpoint before changing this run's backend")
                return j
            if j["status"] not in ("stopped","failed"):raise ValueError("This training run is not stopped or failed")
            saved=latest_checkpoint(path)
            if not saved and j.get("stepsCompleted",0):
                raise ValueError("No native checkpoint for recorded progress; existing training data is unchanged")
            step=saved[0] if saved else 0
            if backend=="default":j.pop("preferredBackend",None)
            elif backend is not None:j["preferredBackend"]=backend
            if gpu_name is not None or allow_concurrent is not None:
                profile=dict(j.get("rentalProfile") or {})
                if gpu_name is not None:
                    if not isinstance(gpu_name,str) or not gpu_name.strip():raise ValueError("GPU name must be a provider model name")
                    profile["gpuName"]=gpu_name.strip()
                if allow_concurrent is not None:
                    if type(allow_concurrent)!=bool:raise ValueError("allowConcurrent must be boolean")
                    profile["allowConcurrent"]=allow_concurrent
                j["rentalProfile"]=profile
            if batch_size is not None:
                if type(batch_size)!=int or batch_size<1:raise ValueError("Batch size must be a positive integer")
                if saved or j.get("stepsCompleted",0) or j.get("remoteStepsCompleted",0):raise ValueError("Batch size is frozen after training begins; start a continuation to change it")
                settings=dict(j["settings"],batchSize=batch_size,checkpointEvery=(j["images"]+batch_size-1)//batch_size)
                j.update(settings=settings,totalSteps=settings["epochs"]*settings["checkpointEvery"])
            if not saved and (path/"train.json").is_file() and "batchSize" in j["settings"]:
                # Reconcile the config from the durable job settings before admitting work.
                cfg=json.loads((path/"train.json").read_text());cfg["training_loop"]["batch_size"]=j["settings"]["batchSize"]
                cfg["checkpoint"]["save_frequency"]=j["settings"]["checkpointEvery"];atomic_json(path/"train.json",cfg)
            for k in ("checkpointTest","mediaHandoff","computeHandoff","transport","rentedFallback"):j.pop(k,None)
            j.update(status="queued",stopRequested=False,error="",stepsCompleted=step,
                     executionBackend=None,remoteStepsCompleted=0,
                     resumeValidationPending=bool(saved),resumeCheckpointStep=step,
                     stage=("Resume queued; validating saved checkpoint "+str(step) if saved else "Retrying same training run"),updated=time.time())
            atomic_json(path/"manifest.json",j)
        self.ensure_worker()
        return j

    def pause_for_checkpoint_test(self,key,test,step):
        """Request the existing worker's graceful stop only after a durable checkpoint."""
        with self.lock():
            path=self.folder(key);j=self._read(path)
            if j.get("checkpointTest")==test:return True
            if j.get("executionBackend")=="rented":return False
            if j["status"] not in ACTIVE or j.get("stopRequested") or (j.get("mediaHandoff") or {}).get("step"):return False
            j.pop("mediaHandoff",None)
            checkpoint=latest_checkpoint(path)
            if not checkpoint or checkpoint[0]<step:raise ValueError("Checkpoint is not saved")
            j.update(checkpointTest=test,stopRequested=True,stage="Yielding at a saved checkpoint for camera-roll test",stepsCompleted=checkpoint[0],updated=time.time())
            atomic_json(path/"manifest.json",j);return True

    def resume_after_checkpoint_test(self,key,test,next_test=None):
        """Only resume a run whose pause belongs to this exact test."""
        with self.lock():
            path=self.folder(key);j=self._read(path)
            if j.get("checkpointTest")!=test:return False
            if j["status"] not in ("stopped","failed","complete"):return False
            if next_test and j["status"]!="complete":
                j.update(checkpointTest=check_id(next_test),updated=time.time())
                atomic_json(path/"manifest.json",j);return True
            j.pop("checkpointTest",None)
            if j["status"]!="complete":
                j.update(status="queued",stopRequested=False,error="",stage="Resuming from saved training checkpoint")
            j["updated"]=time.time();atomic_json(path/"manifest.json",j)
        if j["status"]=="queued":self.ensure_worker()
        return True

    def request_media_handoff(self,key,captures,caption_batches=None):
        """Reserve the next durable boundary for upstream media; no source data is altered."""
        with self.lock():
            path=self.folder(key);j=self._read(path)
            if j.get("checkpointTest") or j.get("stopRequested") or j["status"]!="running":return None
            h=j.get("mediaHandoff")
            if h and h.get("step"):return h
            if not captures and not caption_batches:
                if h:
                    j.pop("mediaHandoff");atomic_json(path/"manifest.json",j)
                return None
            saved=latest_checkpoint(path);step=saved[0] if saved else 0
            done=self.completed_steps(j)
            target=(h or {}).get("target")
            if target is None or (step>=target and done>step):
                target=step if step and done<=step else min(j["totalSteps"],step+j["settings"]["checkpointEvery"])
            h=dict(target=target,captures=captures)
            if caption_batches:h["captionBatches"]=caption_batches
            if saved and step>=target and done<=step and step<j["totalSteps"]:
                if not resume_checkpoint_valid(saved,path):return None
                # Validation can take time. Never discard an already completed
                # optimizer update merely to meet an earlier handoff boundary.
                if self.completed_steps(j)>step:
                    h["target"]=min(j["totalSteps"],step+j["settings"]["checkpointEvery"])
                else:
                    h["step"]=step
                    j.update(stopRequested=True,stepsCompleted=step,stage="Yielding at saved checkpoint for queued media")
            if j.get("mediaHandoff")!=h:
                j.update(mediaHandoff=h,updated=time.time());atomic_json(path/"manifest.json",j)
            return h

    def clear_unadmitted_media(self,key):
        with self.lock():
            path=self.folder(key);j=self._read(path);h=j.get("mediaHandoff")
            if h and not h.get("step") and j["status"] not in ACTIVE:
                j.pop("mediaHandoff");j["updated"]=time.time();atomic_json(path/"manifest.json",j)

    def finish_media_handoff(self,key,step):
        """Release only the matching durable handoff; deliberate Stop wins."""
        with self.lock():
            path=self.folder(key);j=self._read(path);h=j.get("mediaHandoff")
            if not h or h.get("step")!=step or j["status"] in ACTIVE:return False
            j.pop("mediaHandoff")
            if j["status"]=="stopped":
                j.update(status="queued",stopRequested=False,error="",stage="Resuming after media checkpoint handoff")
            j["updated"]=time.time();atomic_json(path/"manifest.json",j)
        if j["status"]=="queued":self.ensure_worker()
        return True

    def compute_settings(self):
        from vast_compute import Settings
        return Settings(self.data).read()

    def set_cuda_runtime(self,key,spec):
        from mflux_training_runtime import validate_policy
        spec=dict(spec);rollback=spec.pop("rollbackRelease",False)
        if type(rollback)!=bool:raise ValueError("rollbackRelease must be boolean")
        update=validate_policy(spec)
        j=self.read(key)
        if j.get("kind")!="train":raise ValueError("CUDA runtime settings apply to training jobs")
        prior=dict(j.get("cudaRuntime") or {})
        policy=dict(prior);policy.update(update)
        release=None
        if j.get("status")=="running" and j.get("executionBackend")=="rented":
            from training_runtime_release import stage_training_release
            if rollback:
                saved=j.get("cudaRuntimeRelease") or {}
                if "previousPolicy" not in saved:raise ValueError("No prior CUDA runtime policy")
                policy=dict(saved["previousPolicy"]);policy.update(update)
            if policy!=prior or rollback:
                release=stage_training_release(self,j,rollback=rollback)
        elif rollback:raise ValueError("Runtime release rollback requires an active rental")
        with self.lock():
            path=self.folder(key);current=self.read(key)
            if dict(current.get("cudaRuntime") or {})!=prior:raise ValueError("CUDA runtime policy changed while staging")
            if release and (current.get("status")!="running" or current.get("executionBackend")!="rented"):raise ValueError("Training rental changed while staging")
            current.update(cudaRuntime=policy,updated=time.time())
            if release:
                previous=current.get("cudaRuntimeRelease") or {}
                rollback_policy=previous.get("previousPolicy",prior) if previous.get("release")==release.get("release") else prior
                current["cudaRuntimeRelease"]=dict(release,previousPolicy=rollback_policy)
            atomic_json(path/"manifest.json",current)
        return current

    def select_compute(self,target):
        from vast_compute import Settings
        result=Settings(self.data).select(target)
        # Coordination happens at real native checkpoints, not on a browser timer.
        return result

    def coordinate_compute(self):
        settings=self.compute_settings()
        if settings["target"]=="local" and not any(j.get("computeHandoff") or (j["status"] in ACTIVE and training_backend(j,settings["target"])=="rented") for j in self._records()):return
        # Requeue only after the old detached worker has released its ownership.
        with (self.root/"worker.lock").open("a+") as guard:
            free=True
            try:fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:free=False
            requeue=False
            with self.lock():
                for j in self._records():
                    path=self.folder(j["id"]);h=j.get("computeHandoff");backend_target=training_backend(j,settings["target"])
                    if j["status"]=="stopped" and h and free and not j.get("checkpointTest") and not j.get("mediaHandoff"):
                        j.pop("computeHandoff")
                        j.update(status="queued",stopRequested=False,error="",stage="Resuming from saved checkpoint on "+backend_target,executionBackend=None,remoteStepsCompleted=0,updated=time.time())
                        atomic_json(path/"manifest.json",j);requeue=True;continue
                    if j["status"] in ("complete","failed") and h:
                        j.pop("computeHandoff");atomic_json(path/"manifest.json",j);continue
                    if j["status"] not in ACTIVE or j.get("executionBackend")=="rented" or j.get("checkpointTest") or j.get("mediaHandoff") or j.get("rentedFallback"):continue
                    # Unassigned admission/validation is not a local compute
                    # execution. Only an admitted Mac worker can be migrated.
                    # Legacy workers lacked backend metadata while actually running.
                    backend=j.get("executionBackend")
                    if j.get("resumeValidationPending") or not (backend=="local" or (backend is None and j["status"]=="running")):continue
                    if backend_target=="local":
                        if h and not j.get("stopRequested"):
                            j.pop("computeHandoff");atomic_json(path/"manifest.json",j)
                        continue
                    if j.get("stopRequested"):continue
                    if j["status"]=="queued":continue
                    saved=latest_checkpoint(path);step=saved[0] if saved else 0
                    done=self.completed_steps(j)
                    target=step if step and done<=step else min(j["totalSteps"],step+j["settings"]["checkpointEvery"])
                    h=dict(target=target)
                    if j["status"]=="waiting" or (saved and step>=target and step<j["totalSteps"] and done<=step and resume_checkpoint_valid(saved,path) and self.completed_steps(j)<=step):
                        j.update(stopRequested=True,stepsCompleted=step,stage="Yielding to rented GPU at saved checkpoint")
                    if j.get("computeHandoff")!=h or j.get("stopRequested"):
                        j.update(computeHandoff=h,updated=time.time());atomic_json(path/"manifest.json",j)
            if free:fcntl.flock(guard,fcntl.LOCK_UN)
        if requeue:self.ensure_worker()

    def adapter(self,key):
        job=self.read(key);p=self.folder(key)/"adapter.safetensors"
        if job["kind"]!="train" or job["status"]!="complete" or not p.is_file() or p.is_symlink():raise ValueError("Final adapter not ready")
        return p

    def ensure_worker(self):
        if self.process is not None and self.process.poll() is None:return
        # Detached worker owns image admission; resident/service restart
        # does not interrupt a live training subprocess.
        with (self.root/"worker.log").open("ab") as log:
            self.process=subprocess.Popen([sys.executable,"-B",str(Path(__file__).resolve()),str(self.data)],
                stdout=log,stderr=subprocess.STDOUT,start_new_session=True)

def checkpoints(path):
    matches=[]
    for f in path.glob("output*/checkpoints/*_checkpoint.zip"):
        if f.is_file() and not f.is_symlink():
            try:
                step=int(f.name.split("_")[0])
                with zipfile.ZipFile(f) as z:
                    meta=json.loads(z.read("checkpoint.json"))
                    name=meta["files"]["lora_adapter"]
                    if "/" in name or not name.endswith(".safetensors") or name not in z.namelist():continue
                matches.append((step,f,name))
            except (OSError,ValueError,KeyError,zipfile.BadZipFile):continue
    return sorted(matches,key=lambda x:x[0])

def latest_checkpoint(path):
    matches=checkpoints(path)
    return matches[-1] if matches else None

def resume_checkpoint_valid(saved,path):
    """Check complete native resume state without loading the training model."""
    try:
        with zipfile.ZipFile(saved[1]) as z:
            meta=json.loads(z.read("checkpoint.json"))
            if any(meta["files"].get(k) not in z.namelist() for k in ("config","optimizer","iterator","loss","lora_adapter")):return False
        result=subprocess.run([executable("mflux-train"),"--resume",str(saved[1]),"--dry-run"],cwd=path,capture_output=True)
        return result.returncode==0
    except (OSError,ValueError,KeyError,zipfile.BadZipFile):return False

def validate_adapter(path,rank=None):
    with path.open("rb") as fp:
        size=int.from_bytes(fp.read(8),"little")
        if not 2<=size<=path.stat().st_size-8:raise ValueError("Invalid LoRA safetensors header")
        tensors=json.loads(fp.read(size))
    loras={k:v for k,v in tensors.items() if k!="__metadata__" and "lora" in k.lower()}
    if not loras:raise ValueError("Checkpoint has no LoRA tensors")
    if rank is not None:
        meta=tensors.get("__metadata__",{})
        if meta.get("model") not in (None,MODEL):raise ValueError("Parent adapter base model is incompatible")
        for k,v in loras.items():
            dims=v.get("shape",[])
            if len(dims)!=2 or (k.endswith("lora_A.weight") and dims[0]!=rank) or (k.endswith("lora_B.weight") and dims[1]!=rank):
                raise ValueError("Parent adapter rank does not match its training configuration")
    return tensors


def extract_checkpoint_adapter(result,destination):
    step,checkpoint,name=result
    tmp=destination.with_name(destination.name+"."+uuid.uuid4().hex+".tmp")
    with zipfile.ZipFile(checkpoint) as z,z.open(name) as src,tmp.open("wb") as dst:shutil.copyfileobj(src,dst)
    validate_adapter(tmp)
    os.replace(tmp,destination)
    return step

def export_adapter(path,total):
    result=latest_checkpoint(path)
    if not result or result[0]<total:raise ValueError("Training exited without the final checkpoint")
    return extract_checkpoint_adapter(result,path/"adapter.safetensors")

def run_child(jobs,job,args,path,*,yield_for_vision=False,resource_profile=None):
    marker=Path(path)/"yield-model-slot"
    runtime=None;meter=None;peak=None
    if resource_profile:
        sys.path.insert(0,str(Path.home()/".local/share/biome-model-runtime"))
        from model_runtime import ModelRuntime,physical_peak
        meter=ModelRuntime().resources
    if yield_for_vision:
        sys.path.insert(0,str(Path.home()/".local/share/biome-model-runtime"))
        from model_runtime import ModelRuntime
        runtime=ModelRuntime()
    measurement=None
    if meter and sys.platform=="darwin":
        fd,measurement=tempfile.mkstemp(prefix=".physical-footprint-",dir=path);os.close(fd)
        args=["/usr/bin/time","-l","-o",measurement,*args]
    with (path/"run.log").open("ab",buffering=0) as log:
        child=subprocess.Popen(args,cwd=path,stdout=log,stderr=subprocess.STDOUT,start_new_session=bool(measurement))
        stop=False
        try:
            while True:
                if meter:
                    sample=physical_peak(child.pid)
                    if sample is not None:peak=max(peak or 0,sample)
                if child.poll() is not None:break
                if jobs.read(job["id"]).get("stopRequested") and not stop:
                    if measurement:os.killpg(child.pid,signal.SIGINT)
                    else:child.send_signal(signal.SIGINT)
                    stop=True
                if runtime is not None:
                    waiting=any(r["kind"]=="llm" and r["phase"]=="queued" and r.get("priority") for r in runtime.state())
                    if waiting:marker.touch(exist_ok=True)
                    else:marker.unlink(missing_ok=True)
                time.sleep(.5)
            if stop or jobs.read(job["id"]).get("stopRequested"):raise Stopped()
            if yield_for_vision and child.returncode==75:raise ModelSlotYield()
            if child.returncode:raise ValueError("MFLUX exited with code "+str(child.returncode)+"; saved checkpoints retained")
        finally:
            if meter:
                # A sampled lifetime high-water is evidence, not by itself a
                # qualified upper bound. Do not auto-promote incomplete runs.
                try:
                    exact=False
                    if measurement:
                        match=re.search(r"(?m)^\s*(\d+)\s+peak memory footprint\s*$",Path(measurement).read_text())
                        if match:peak=max(peak or 0,int(match[1]));exact=True
                    exclusive=jobs.read(job["id"]).get("imageAdmission")!="shared"
                    meter.record(resource_profile,peak,child.returncode==0 and not stop,exact=exact,exclusive=exclusive)
                except (OSError,ValueError,sqlite3.Error):pass
                finally:
                    if measurement:Path(measurement).unlink(missing_ok=True)
            if yield_for_vision:marker.unlink(missing_ok=True)

def execute_training(jobs,job):
    from vast_compute import Settings,guarded_remote,CloudUnavailable,Handoff,NativeTrainerFailed
    key=job["id"];path=jobs.folder(key);cmd=executable("mflux-train")
    # An owner-selected rented backend is optional; the same immutable job always has a Mac path.
    settings=Settings(jobs.data)
    checkpoint=latest_checkpoint(path)
    # Acknowledge Resume before running the native dry-run. Only the single
    # durable worker can validate and admit compute; failed validation cannot
    # rent a GPU or overwrite the original native checkpoint.
    validated=False
    if job.get("resumeValidationPending"):
        jobs.change(key,status="waiting",stage="Validating saved native checkpoint")
        if not checkpoint or checkpoint[0]!=job["resumeCheckpointStep"] or not resume_checkpoint_valid(checkpoint,path):
            raise ValueError("Saved native checkpoint validation failed; original training data unchanged")
        if jobs.read(key).get("stopRequested"):raise Stopped()
        validated=True
    if checkpoint and checkpoint[0]>=job["totalSteps"]:
        steps=export_adapter(path,job["totalSteps"]);jobs.change(key,status="complete",stage="LoRA adapter saved",stepsCompleted=steps);return
    if jobs.read(key).get("stopRequested"):raise Stopped()
    # Select the backend only after native admission has succeeded. Publish
    # both facts together so the coordinator never sees validation as Mac work.
    target=training_backend(jobs.read(key),settings.read()["target"])
    facts=dict(executionBackend=target,remoteStepsCompleted=0,resumeValidationPending=False)
    if validated:facts["stage"]="Native checkpoint validated"
    jobs.change(key,**facts)
    if target=="rented":
        try:
            guarded_remote(jobs,job)
            return
        except Stopped:raise
        except Handoff:
            jobs.change(key,status="queued",executionBackend=None,remoteStepsCompleted=0,stage="Continuing saved checkpoint on Mac",error="")
            return
        except Exception as error:
            saved=latest_checkpoint(path);live=jobs.read(key)
            if live.get("stopRequested") and not isinstance(error,NativeTrainerFailed):raise Stopped()
            lease_id=None
            if (path/"vast-lease.json").is_file():
                lease_id=json.loads((path/"vast-lease.json").read_text()).get("id")
            current_telemetry=(live.get("trainingTelemetry") or {}) if lease_id is not None and live.get("trainingTelemetryLeaseId")==lease_id else {}
            failure=dict(reason=str(error),errorType=type(error).__name__,at=time.time(),savedStep=saved[0] if saved else 0,
                         attemptedStep=max(live.get("remoteStepsCompleted",0),saved[0] if saved else 0,current_telemetry.get("nativeStep",0)))
            if live.get("stopRequested"):
                jobs.change(key,status="stopped",executionBackend=None,remoteStepsCompleted=0,stepsCompleted=failure["savedStep"],
                            rentedFallback=failure,stage="Rented training failed; stopped with verified checkpoint retained",error=failure["reason"])
                return
            jobs.change(key,status="queued",executionBackend=None,remoteStepsCompleted=0,stepsCompleted=failure["savedStep"],
                        rentedFallback=failure,stage="Rented GPU fallback; resuming local training",error="")
            return
    jobs.change(key,executionBackend="local",remoteStepsCompleted=0,imageAdmission="preparing")

    if checkpoint:args=[cmd,"--resume",str(checkpoint[1])]
    elif job.get("parentRun"):
        python=Path(cmd).resolve().parent/"python"
        args=[str(python),str(Path(__file__).with_name("mflux_warm_start.py")),"--config",str(path/"train.json"),"--adapter",str(path/"parent-adapter.safetensors")]
    else:args=[cmd,"--config",str(path/"train.json")]
    jobs.change(key,stage="Validating training configuration",status="waiting")
    if not validated:
        check=subprocess.run([*args,"--dry-run"],cwd=path,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
        if check.returncode:raise ValueError("MFLUX training configuration validation failed")
    runtime_dir=Path.home()/".local/share/biome-model-runtime"
    sys.path.insert(0,str(runtime_dir))
    from model_runtime import ModelRuntime
    def progress(event):
        if jobs.read(key).get("stopRequested"):raise Stopped()
        jobs.change(key,status="waiting",stage="Waiting for existing inference and exclusive model memory",imageAdmission="ready")
    progress({})
    with ModelRuntime().slot("image",progress=progress):
        if jobs.read(key).get("stopRequested"):raise Stopped()
        jobs.change(key,status="running",stage="Loading model, encoding samples, then training",imageAdmission="consuming")
        # Preserve the native dry-run above. At actual Mac admission the
        # wrapper uses the original Mac runtime fields, even when resuming
        # a native checkpoint created under a different CUDA memory policy.
        python=Path(cmd).resolve().parent/"python"
        wrapped=[str(python),str(Path(__file__).with_name("mflux_checkpoint_runner.py")),"--root",str(path),
                 "--cache-root",str(jobs.root/"encoded-cache-v1"),"--runtime-policy",str(path/"train.json")]
        if checkpoint:wrapped+=["--resume",str(checkpoint[1])]
        else:
            wrapped+=["--config",str(path/"train.json")]
            if job.get("parentRun"):wrapped+=["--adapter",str(path/"parent-adapter.safetensors")]
        run_child(jobs,job,wrapped,path)
        steps=export_adapter(path,job["totalSteps"])
    jobs.change(key,status="complete",stage="Final LoRA adapter saved; resident inference can resume",stepsCompleted=steps)

def worker(data):
    jobs=Jobs(data)
    # One local image-job worker across service restarts. A queued second
    # worker may wait for this one; neither can execute a duplicate job.
    with (jobs.root/"worker.lock").open("a+") as guard:
        fcntl.flock(guard,fcntl.LOCK_EX)
        while True:
            with jobs.lock():
                records=jobs._records()
                if any((j.get("mediaHandoff") or {}).get("step") and j["status"] not in ACTIVE for j in records):return
                unfinished=sorted([j for j in records if j["status"] in ACTIVE],key=lambda j:j["created"])
                job=unfinished[0] if unfinished else None
            if job is None:return
            key=job["id"]
            try:
                if job.get("stopRequested"):raise Stopped()
                if job["kind"]=="train":execute_training(jobs,job)
                else:raise ValueError("Unsupported local image job")
            except Stopped:
                jobs.change(key,status="stopped",stage="Stopped; existing checkpoints retained")
            except Exception as error:
                jobs.change(key,status="failed",stage="Training failed",error=f"{type(error).__name__}: {error}")

if __name__=="__main__":
    worker(Path(sys.argv[1]))
