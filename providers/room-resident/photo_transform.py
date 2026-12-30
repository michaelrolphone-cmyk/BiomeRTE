"""Owner-requested MFLUX comparison captures, independent of the ray-trace pipeline."""
from __future__ import annotations
import contextlib
import hashlib
import fcntl
import io
import math
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import statistics
import subprocess
import sys
import time
import uuid
import zipfile
import camera_roll as roll
import hf_loras
from mflux_control_transform import still_grid as local_photo_grid,prepare_still_inputs
from training_caption import DEFAULT_SCENE_PROMPT
from mflux_jobs import Jobs,ACTIVE,ID,Stopped,atomic_json,check_id,executable,model_snapshot,run_child,latest_checkpoint,extract_checkpoint_adapter,checkpoints

DEFAULT_PROMPT="Natural photograph of the same scene and visible subjects. Preserve existing clothing, pose, hair, composition and framing. Realistic diffuse lighting, natural colors, photographic detail."


CONTROL_SHA="7f611e6d52b133f64b84bef2549fcb84589a766b8255954f96ea34684f52b633"

def control_weights_ready(data):
    receipt=Path(data).parent/"controlnet-install"/"receipt.json"
    try:
        j=json.loads(receipt.read_text());p=Path(j["file"])
        return j["sha256"]==CONTROL_SHA and p.is_file() and j["bytes"]==p.stat().st_size
    except (OSError,ValueError,KeyError):return False

def control_bundle(data,item,variant=None):
    if not item.get("controlData") or (variant=='raw' and item.get('rawDeleted')) or (variant!='raw' and item.get('renderedDeleted')):return None
    p=roll.gallery(data)/(item['id']+'.raw.controls.zip') if item.get('variant')=='view-capture' and not item.get('rawOnly') and variant=='raw' else roll.control_path(data,item)
    if not p.is_file() or p.is_symlink():return None
    with zipfile.ZipFile(p) as z:
        meta=json.loads(z.read("manifest.json"))
        if (meta.get("width"),meta.get("height"),meta.get("frames"))!=(item["width"],item["height"],1):raise ValueError("Capture control identity or dimensions do not match")
        pose=json.loads(z.read("pose/000000.json"))
        if (pose.get("width"),pose.get("height"),pose.get("frame"))!=(item["width"],item["height"],0):raise ValueError("Capture pose frame does not match")
        return dict(path=p,faceCount=len(pose.get("facialGeometry",{}).get("landmarks",{})))

def effective_prompt(text,trigger,include_trigger):
    return trigger+(", "+text if text else "") if include_trigger and trigger else text


class PhotoRentalHandoff(Exception):
    """A waiting local still must release its model ticket before paid admission."""


def pending_photo_rental(job):
    return bool(job.get("transformKind")!="video" and job.get("photoRentalRequested") and job.get("executionBackend")!="rented")


def worker_mode(job):
    if job.get("ownerBackendChoicePending"):return "owner-choice"
    if job.get("transformKind")!="video" and job.get("photoBackend")=="rented-cuda" and job.get("executionBackend")=="rented":return "remote-photo"
    if job.get("transformKind")=="video" and job.get("videoBackend","local")!="local" and job.get("executionBackend")=="rented":return "remote"
    return "checkpoint" if job.get("checkpointTrain") else "normal"

class PhotoJobs(Jobs):
    """A separate worker queue; the existing shared model-runtime lease
    serializes actual model-memory use with training and resident inference."""
    def __init__(self,data):
        self.data=Path(data);self.root=self.data/"Gallery"/".mflux-transforms"
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.jobs=self.root/"jobs";self.jobs.mkdir(mode=0o700,exist_ok=True);self.processes={}
        self.external_loras=hf_loras.Library(data)

    @staticmethod
    def visible(job):
        if job["status"]=="awaiting-worker":return dict(job,status="queued")
        if job["status"]=="owner-backend-choice":return dict(job,status="waiting",ownerBackendChoicePending=True)
        return job

    def _records(self):
        return [self.visible(j) for j in super()._records()]

    def read(self,key):
        return self.visible(super().read(key))

    def stop_job(self,key):
        with self.lock():
            path=self.folder(key);j=self._read(path)
            if j["status"] in ("awaiting-worker","owner-backend-choice"):
                j.update(ownerBackendChoicePending=False,status="stopped",stopRequested=True,stage="Stopped before starting",updated=time.time())
                atomic_json(path/"manifest.json",j);return j
        return super().stop_job(key)

    def ensure_worker(self):
        active=[j for j in self._records() if j["status"] in ACTIVE]
        for mode in ("normal","checkpoint","remote","remote-photo"):
            if not any(worker_mode(j)==mode for j in active):continue
            process=self.processes.get(mode)
            if process is not None and process.poll() is None:continue
            with (self.root/(mode+"-worker.log")).open("ab") as log:
                self.processes[mode]=subprocess.Popen([sys.executable,"-B",str(Path(__file__).resolve()),str(self.data),mode],
                    stdout=log,stderr=subprocess.STDOUT,start_new_session=True)

    def manual_transform(self,db,source,spec,*,video=False):
        """Resolve the owner's manual choice once; explicit rows are job-only."""
        spec=dict(spec)
        key=check_id(spec.get("requestId"))
        mode=spec.pop("stackMode",None)
        if mode not in (None,"global","override"):raise ValueError("Choose shared or this-job LoRA stack")
        if mode=="override" and "adapterStack" not in spec:raise ValueError("Choose the this-job adapter stack")
        if mode!="override" and "adapterStack" in spec:raise ValueError("Select this-job stack before editing")
        if mode is None:
            return (self.queue_video if video else self.queue_photo)(db,source,spec)
        settings=self.external_loras.settings()
        # Explicit checkpoint test still selects its primary model; the
        # ordinary manual transform follows the exact saved global primary.
        prior=(self.jobs/key/"manifest.json").is_file()
        if prior:
            row=self.read(key)
            if row.get("manualStackMode")!=mode:raise ValueError("Transform receipt conflict")
            if mode=="override" and row.get("manualStackRows")!=spec.get("adapterStack"):raise ValueError("Transform receipt conflict")
            if not spec.get("checkpointTrain"):
                spec.update(lora=row.get("lora"),checkpointTrain=row.get("checkpointTrain"),
                            checkpointStep=row.get("requestedCheckpointStep"),checkpointNow=row.get("checkpointNow",False))
        elif not spec.get("checkpointTrain"):
            from auto_media_pipeline import adapter_spec
            rows=(self.external_loras.normalize_stack(spec["adapterStack"]) if mode=="override" else settings.get("adapterStack"))
            active=rows is None or any(r.get("kind")=="primary" and r.get("enabled",True) for r in rows)
            spec.update(lora=None,checkpointTrain=None,checkpointNow=False)
            if active:spec.update(adapter_spec(self.data,settings.get("defaultModel","auto")))
        # Queue's immutable receipt already includes actual resolved stack,
        # inputs, prompt and checkpoint. These raw rows distinguish a retry
        # from an edited payload even when current catalog choices moved.
        spec["manualStackMode"]=mode
        return (self.queue_video if video else self.queue_photo)(db,source,spec,owner_settings=settings)

    def hold_photo_backend_choice(self,key,source):
        """Explicit temporary owner choice, only at a quiesced waiting boundary."""
        check_id(source)
        with self.lock():
            path=self.folder(key);j=self._read(path)
            interrupted=bool(j.get("status")=="stopped" and j.get("stopRequested") and j.get("ownerBackendChoicePending"))
            if j.get("sourceCaptureId")!=source or j.get("transformKind")=="video" or (not interrupted and j.get("status") not in ("queued","waiting","awaiting-worker")) or j.get("executionBackend")=="rented" or (j.get("stopRequested") and not interrupted) or (path/"result.png").exists():
                raise ValueError("Only waiting local photos can await owner selection")
            j.update(status="owner-backend-choice",ownerBackendChoicePending=True,localPhotoClaim=None,imageAdmission=None,
                     stopRequested=False,stage="Waiting for your choice: rented GPU or Mac",updated=time.time())
            atomic_json(path/"manifest.json",j)
        return self.visible(j)

    def resume_photo_local(self,key,source):
        check_id(source)
        with self.lock():
            path=self.folder(key);j=self._read(path)
            if j.get("sourceCaptureId")!=source or j.get("status")!="owner-backend-choice":
                raise ValueError("Choose the photo waiting for your backend selection")
            j.update(status="awaiting-worker",ownerBackendChoicePending=False,executionBackend="local",imageAdmission="ready",
                     stage="Queued for local photo inference",updated=time.time())
            atomic_json(path/"manifest.json",j)
        self.ensure_worker();return self.visible(j)

    def request_photo_rental(self,key,source,request_id):
        """One owner-authorized handoff of immutable still-image work."""
        check_id(request_id);check_id(source)
        with self.lock():
            path=self.folder(key);job=self._read(path)
            if job.get("sourceCaptureId")!=source or job.get("transformKind")=="video":
                raise ValueError("Choose a waiting photo transform for this capture")
            seen=job.get("photoRentalRequests",[])
            if request_id in seen:return self.visible(job)
            if job.get("photoRentalRequested") or job.get("executionBackend")=="rented":
                # No second rental while this owner request is already admitted.
                return self.visible(job)
            if job["status"] not in ("queued","awaiting-worker","waiting","owner-backend-choice") or job.get("stopRequested") or (path/"result.png").exists():
                raise ValueError("Only queued or waiting photos can switch; active denoising cannot migrate")
            receipt=path/"vast-lease.json"
            if receipt.is_file() and json.loads(receipt.read_text()).get("state")!="released":
                raise ValueError("Previous rental release is not yet confirmed")
            job.update(photoRentalRequests=[*seen,request_id],photoRentalRequestId=request_id,
                       photoRentalRequested=True,stage="Owner requested rented GPU; releasing local waiting ticket",updated=time.time())
            # A locally claimed or older waiting job must acknowledge before
            # the remote worker can acquire a lease. Untouched queued jobs
            # have no local ticket and switch atomically under this same lock.
            if job["status"] in ("queued","awaiting-worker","owner-backend-choice") and not job.get("localPhotoClaim"):
                self._photo_rental_ack(job)
            atomic_json(path/"manifest.json",job)
        self.ensure_worker()
        return self.visible(job)

    @staticmethod
    def _photo_rental_ack(job):
        job.update(photoRentalRequested=False,ownerBackendChoicePending=False,localPhotoClaim=None,photoBackend="rented-cuda",
                   executionBackend="rented",imageAdmission=None,status="awaiting-worker",
                   stage="Queued on owner-selected rented GPU; no rental yet",updated=time.time())

    def acknowledge_photo_rental(self,key):
        # Called only after the local ModelRuntime context has unwound, or
        # before any local ticket was entered.
        with self.lock():
            path=self.folder(key);j=self._read(path)
            if j.get("stopRequested"):raise Stopped()
            if not pending_photo_rental(j):return False
            self._photo_rental_ack(j);atomic_json(path/"manifest.json",j)
        self.ensure_worker();return True

    def local_photo_progress(self,key,event=None,*,admitted=False,shared=False):
        """Serialize handoff versus the first irreversible local denoise."""
        with self.lock():
            path=self.folder(key);j=self._read(path)
            if j.get("stopRequested"):raise Stopped()
            if pending_photo_rental(j) and (admitted or not event or event.get("stage")=="queued"):
                raise PhotoRentalHandoff()
            if admitted:
                j.update(status="running",stage="MFLUX converting the selected photo",executionBackend="local",imageAdmission="shared" if shared else "consuming")
            elif not pending_photo_rental(j):
                j.update(status="waiting",stage="Waiting for model memory or inference slot",imageAdmission="ready")
            j["updated"]=time.time();atomic_json(path/"manifest.json",j)

    def adapter_configuration(self,key,spec,owner_settings=None):
        """Resolve one atomic owner setting snapshot, preserving accepted receipts."""
        old=self.jobs/key/"manifest.json"
        if old.is_file():
            prior=self.read(key)
            selection=self.external_loras.selection(spec["importedLoras"]) if "importedLoras" in spec else prior.get("importedLoras",[])
            return selection,prior.get("trainedAdapterWeight",1.),prior.get("adapterStack")
        settings=self.external_loras.settings() if owner_settings is None else owner_settings
        if spec.get("manualStackMode")=="override":
            rows=self.external_loras.normalize_stack(spec["adapterStack"])
            selection=self.external_loras.selection([r for r in rows if r["kind"]=="imported" and r["enabled"]])
            weight=next((r["scale"] for r in rows if r["kind"]=="primary"),1.)
            return selection,weight,self.external_loras.resolve_stack(selection,weight,settings=dict(settings,adapterStack=rows),imported_override=False)
        override="importedLoras" in spec
        selection=self.external_loras.selection(spec["importedLoras"] if override else settings["importedLoras"])
        weight=settings["trainedAdapterWeight"]
        return selection,weight,self.external_loras.resolve_stack(selection,weight,settings=settings,imported_override=override)

    def prompt_settings(self):
        path=self.root/"default-prompt.json"
        if not path.is_file():return dict(text=DEFAULT_PROMPT,includeTrigger=True)
        return json.loads(path.read_text())

    def save_prompt(self,spec):
        text=spec.get("text");include=spec.get("includeTrigger")
        if not isinstance(text,str) or type(include)!=bool:raise ValueError("Provide prompt text and trigger preference")
        result=dict(text=text,includeTrigger=include)
        with self.lock():atomic_json(self.root/"default-prompt.json",result)
        return result

    def scene_prompt_settings(self):
        path=self.root/"scene-description-prompt.json"
        return json.loads(path.read_text()) if path.is_file() else dict(prompt=DEFAULT_SCENE_PROMPT)

    def save_scene_prompt(self,spec):
        prompt=spec.get("prompt")
        if not isinstance(prompt,str):raise ValueError("Provide scene-description prompt text")
        result=dict(prompt=prompt)
        with self.lock():atomic_json(self.root/"scene-description-prompt.json",result)
        return result

    def scene_prompt_for(self,variant,key):
        # Existing receipts and previously queued jobs keep their admission
        # settings; jobs from before this setting use the original default.
        if variant not in ("rendered","result"):return None
        if (self.jobs/key/"manifest.json").is_file():
            return self.read(key).get("scenePrompt",DEFAULT_SCENE_PROMPT)
        return self.scene_prompt_settings()["prompt"]

    def remove_result(self,key):
        # A completed result is an independent photo. Keep its durable
        # receipt, but clear its duplicate work files, not the source capture.
        with self.lock():
            path=self.jobs/check_id(key)
            if not path.is_dir() or path.is_symlink():return
            job=self._read(path)
            if job["status"]=="complete" and job.get("resultId")==key:
                job.update(status="deleted",resultId=None,stage="Test capture removed from camera roll",updated=time.time())
                atomic_json(path/"manifest.json",job)
            if job["status"]=="deleted":
                for name in ('result.png','input.jpg','checkpoint-adapter.safetensors','original.mp4','original.controls.zip','depth.png','pose.png','initial.png'):
                    (path/name).unlink(missing_ok=True)
                for name in ('source','generated','imported-loras','trained-loras'):
                    folder=path/name
                    if not folder.is_symlink():shutil.rmtree(folder,ignore_errors=True)

    def options(self):
        return [dict(id=j["id"],trigger=j.get("trigger",""),label=Jobs.lineage(j)["modelName"]+" · v"+str(Jobs.lineage(j)["modelVersion"]))
                for j in Jobs(self.data)._records() if j["kind"]=="train" and j["status"]=="complete"
                and (Jobs(self.data).folder(j["id"])/"adapter.safetensors").is_file()]

    def control_options(self,item):
        bundle=control_bundle(self.data,item,'raw' if item.get('rawOnly') else 'rendered') if item["kind"]=="photo" else None
        raw=control_bundle(self.data,item,'raw') if item["kind"]=="photo" else None
        ready=control_weights_ready(self.data)
        return dict(available=bool(bundle),faceCount=bundle['faceCount'] if bundle else 0,weightsReady=ready,byVariant={v:dict(available=bool(b),faceCount=b['faceCount'] if b else 0,weightsReady=ready) for v,b in (('raw',raw),('rendered',bundle))})

    def checkpoint_options(self):
        trainer=Jobs(self.data);options=[]
        for j in sorted(trainer._records(),key=lambda x:x["created"],reverse=True):
            if j["kind"]!="train" or j["status"]=="complete":continue
            current=latest_checkpoint(trainer.folder(j["id"]))
            step=current[0] if current else 0
            active=j["status"] in ACTIVE and not j.get("stopRequested")
            if active or step:
                target=min(j["totalSteps"],step+j["settings"]["checkpointEvery"]) if active else step
                options.append(dict(id=j["id"],active=active,backend=j.get("executionBackend"),savedSteps=step,targetSteps=target,totalSteps=j["totalSteps"],completedSteps=max(step,trainer.describe(j).get("stepsCompleted",0)),trigger=j.get("trigger","")))
        return options

    def checkpoint_selection(self,trainer,train,now,requested):
        if requested is not None:
            if type(requested)!=int or not train:raise ValueError("Choose an exact saved checkpoint")
            training=trainer.read(train)
            if training["kind"]!="train" or not any(x[0]==requested for x in checkpoints(trainer.folder(train))):
                raise ValueError("Selected saved checkpoint unavailable")
            return requested,training.get("trigger","")
        if not train:return None,""
        chosen=next((x for x in self.checkpoint_options() if x["id"]==train),None)
        if not chosen:raise ValueError("Training checkpoint unavailable")
        target=chosen["savedSteps"] if now else chosen["targetSteps"]
        if not target:raise ValueError("No saved checkpoint available")
        return target,chosen["trigger"]

    def recover_checkpoint_tests(self):
        trainer=Jobs(self.data)
        for j in trainer._records():
            test=j.get("checkpointTest")
            if not test:continue
            try:preview=self.read(test)
            except (OSError,ValueError):continue
            if preview["status"] not in ACTIVE:trainer.resume_after_checkpoint_test(j["id"],test)

    def enrich(self,db,items,jobs=None):
        if jobs is None:jobs=self.listing("transform")
        source_jobs={}
        for job in jobs:source_jobs.setdefault(job["sourceCaptureId"],[]).append(job)
        for item in items:
            item['variants']=roll.variants(db,item)
            item['preRender']=bool(item['variants']['raw'] and item['variants']['rendered'] and item['kind']=='photo')
            item["transformJobs"]=source_jobs.get(item["id"],[])
            if item.get("autoPipelineJob") and item["status"]=="ready":
                auto=next((j for j in item["transformJobs"] if j["id"]==item["autoPipelineJob"]),None)
                item["pipelineStage"]=auto["status"] if auto else "failed" if item.get("autoPipelineError") else "queued"
                if auto and auto.get("error"):item["autoPipelineError"]=auto["error"]
                if auto and auto.get("resultId"):item["finalCaptureId"]=auto["resultId"]
            if item.get("variant")=="photorealistic" and item.get("sourceVariant")=="rendered" and item.get("sourceCaptureId"):
                source=roll.items(db,item.get("sourceCaptureId"))
                if source and source.get("renderSamples"):item["renderSamples"]=source["renderSamples"]

        return items

    def video_options(self,db,item):
        import video_transform as video
        return video.options(self.data,item,db)

    def describe(self,job):
        result=super().describe(job)
        folder=self.folder(result["id"])
        if result["status"] not in ACTIVE:return result
        if result.get("executionBackend")=="rented" and result["status"]=="queued":
            try:lease=json.loads((folder/"vast-lease.json").read_text())
            except (OSError,ValueError):lease={}
            if lease.get("state")=="active" and lease.get("id"):
                result.update(status="waiting",stage="Vast provisioning rented GPU",remoteInstanceId=lease["id"])
        video=result.get("transformKind")=="video"
        metrics={}
        if video:
            frames=sorted((f for f in (folder/"generated").glob("??????.png") if f.stem.isdigit()),key=lambda f:f.name)
            completed=max(len(frames),int(result.get("remoteFramesCompleted",0))) if result.get("executionBackend")=="rented" else len(frames)
            result["stepsCompleted"]=completed
            metrics.update(framesCompleted=completed,framesTotal=result["frames"])
            try:
                times=[f.stat().st_mtime for f in frames]
                intervals=[b-a for a,b in zip(times,times[1:]) if b>a]
                if intervals and len(frames)<result["frames"] and result["status"]=="running":
                    seconds=statistics.median(intervals)
                    metrics["etaSeconds"]=max(0,round(seconds*(result["frames"]-len(frames))-max(0,time.time()-times[-1])))
                    metrics["secondsPerFrame"]=round(seconds,1)
                if times:metrics["lastFrameAt"]=times[-1]
            except OSError:pass
        if not video and result.get("executionBackend")=="rented":
            progress=result.get("photoProgress") or {}
            if type(progress.get("stepsCompleted"))==type(progress.get("totalSteps"))==int:
                metrics.update(denoiseCompleted=progress["stepsCompleted"],denoiseTotal=progress["totalSteps"])
        elif result["status"]=="running":
            try:
                log=folder/("remote-run.log" if result.get("executionBackend")=="rented" else "run.log")
                with log.open("rb") as f:
                    f.seek(max(0,os.fstat(f.fileno()).st_size-32000));tail=f.read()
                if video:
                    marks=list(re.finditer(rb"FRAME\s+\d+/\d+",tail))
                    if marks:tail=tail[marks[-1].end():]
                counts=re.findall(rb"(\d+)\s*/\s*(\d+)\s*\[",tail)
                if counts:
                    step,total=map(int,counts[-1]);metrics.update(denoiseCompleted=step,denoiseTotal=total)
                native=re.findall(rb"WAN (\d+):(\d+) STEP (\d+)",tail)
                if native:
                    first,last,step=map(int,native[-1]);metrics.update(nativeWindowStart=first,nativeWindowEnd=last,nativeDenoiseStep=step)
                metrics["lastLogAt"]=log.stat().st_mtime
            except OSError:pass
        result["workProgress"]=metrics
        return result

    def use_comparison_caption(self,key,reference):
        """Explicitly use a verified description covering the same recorded clip."""
        with self.lock():
            path=self.folder(check_id(key));refpath=self.folder(check_id(reference))
            job=self._read(path);ref=self._read(refpath)
            if job.get("transformKind")!="video" or ref.get("transformKind")!="video":
                raise ValueError("Choose video comparison jobs")
            if job.get("sourceCaptureId")!=ref.get("sourceCaptureId") or (path/"recording.json").read_bytes()!=(refpath/"recording.json").read_bytes():
                raise ValueError("Comparison description belongs to another recording")
            if ref.get("sourceVariant")!="rendered" and not ref.get("rayTraceFirst"):
                raise ValueError("Comparison description must come from a ray-traced source")
            if not ref.get("sceneDescription") or job.get("scenePrompt",DEFAULT_SCENE_PROMPT)!=ref.get("scenePrompt",DEFAULT_SCENE_PROMPT):
                raise ValueError("No verified matching scene-description prompt")
            start,end=job["startFrame"],job["startFrame"]+job["frames"]
            first,last=ref["startFrame"],ref["startFrame"]+ref["frames"]
            if job["fps"]!=ref["fps"] or not first<=start<end<=last:
                raise ValueError("Comparison description does not cover the selected interval")
            if job.get("sceneDescriptionReference")==reference:return job
            if job.get("sceneDescription") or job.get("remoteFramesCompleted",0) or any((path/"generated").glob("??????.png")):
                raise ValueError("Comparison already has its own description or generated frames")
            description=ref["sceneDescription"];base=job.get("promptText",DEFAULT_PROMPT)
            job.update(sceneDescription=description,prompt=effective_prompt(base+("\n\n" if base else "")+description,job.get("trigger",""),job.get("includeTrigger",True)),
                       sceneDescriptionReference=reference,sceneDescriptionCoverage={"startFrame":first,"frames":ref["frames"]},updated=time.time())
            atomic_json(path/"manifest.json",job)
            return job

    def resume_rented_video(self, key, source_id):
        """Explicitly resume the same immutable rental test; retain all work."""
        with self.lock():
            path=self.folder(check_id(key));job=self._read(path)
            if job.get("sourceCaptureId")!=check_id(source_id) or job.get("transformKind")!="video" or job.get("videoBackend") not in ("rented-cuda","rented-wan"):
                raise ValueError("Choose an existing rented video test")
            if self.visible(job)["status"] in ACTIVE:return self.visible(job)
            if job["status"] not in ("failed","stopped"):raise ValueError("Choose a stopped or failed rented video test")
            from vast_compute import Lease,Settings
            lease=Lease(Settings(self.data),path);row=lease.read()
            if row and row.get("state")!="released":raise ValueError("Previous rental must be reconciled before retry")
            from remote_video import saved_remote_output
            if saved_remote_output(path,job,row):
                job.update(status="queued",executionBackend="rented",error="",stopRequested=False,
                           finalizeSavedRemote=True,stage="Queued finalization of verified remote frames",updated=time.time())
                atomic_json(path/"manifest.json",job)
                self.ensure_worker()
                return self.visible(job)
            attempt=len(job.get("remoteAttempts",[]))+1
            history=path/"remote-attempts"/str(attempt)
            history.mkdir(parents=True,exist_ok=True)
            # Preserve locally produced fallback outputs, not as native/CUDA inference results.
            # The verified CUDA prefix is safe for temporal continuation.
            count=int(job.get("remoteFramesCompleted",0)) if job["videoBackend"]=="rented-cuda" else 0
            generated=path/"generated"
            for f in generated.glob("*"):
                if f.is_file() and (not f.stem.isdecimal() or int(f.stem)>=count):
                    dest=history/"generated"/f.name;dest.parent.mkdir(exist_ok=True)
                    if not dest.exists():f.replace(dest)
            if job["videoBackend"]=="rented-wan":
                native=path/"native-remote-frames"
                if native.is_dir():
                    dest=history/"native-remote-frames"
                    if not dest.exists():native.replace(dest)
            record={k:job.get(k) for k in ("status","error","remoteFailure","actualVideoBackend","remoteComputeCostEstimate","remoteDurationSeconds","remoteLeaseSeconds","remoteFramesCompleted","rentalPhases")}
            if row:record["leaseId"]=row.get("id")
            job.setdefault("remoteAttempts",[]).append(record)
            for k in ("actualVideoBackend","remoteFailure","remoteComputeCostEstimate","remoteDurationSeconds","remoteLeaseSeconds","remoteLeaseReleased","transport","rentalPhases"):
                job.pop(k,None)
            job.update(status="awaiting-worker" if job.get("adapterStack") is not None else "queued",executionBackend="rented",error="",stopRequested=False,remoteFramesCompleted=count,stage="Resuming the same rented video test",updated=time.time())
            atomic_json(path/"manifest.json",job)
        self.ensure_worker()
        return self.visible(job)

    def queue_video(self,db,source_id,spec,*,owner_settings=None):
        import video_transform as video
        key=check_id(spec.get("requestId"));source_id=check_id(source_id)
        item=roll.items(db,source_id)
        if not item or item["kind"]!="video":raise ValueError("Choose a camera-roll video")
        variant=spec.get("variant");options=self.video_options(db,item)
        if variant not in ("raw","rendered") or not options.get(variant):raise ValueError("That video source lacks the recording or aligned controls")
        from remote_video import backend
        selected_backend=backend(spec.get("videoBackend","local"))
        # Older clients may still send this retired switch. It no longer
        # selects admission behavior or contributes to transform identity.
        if "concurrentRental" in spec and type(spec["concurrentRental"])!=bool:raise ValueError("Invalid legacy concurrentRental value")
        ray_first=spec.get("rayTraceFirst",False)
        if type(ray_first)!=bool:raise ValueError("Choose whether to render the frozen source first")
        if ray_first and variant!="raw":raise ValueError("Ray-trace testing requires the recorded scene source")
        ray_fields={}
        if ray_first:
            scale=spec.get("rayScale",1);samples=spec.get("raySamples",32);quality=spec.get("rayQuality","photo")
            if type(scale)!=int or scale<1 or type(samples)!=int or samples<1 or quality not in ("photo","video"):
                raise ValueError("Provide positive ray scale, ray samples and quality")
            ray_fields=dict(rayTraceFirst=True,rayScale=scale,raySamples=samples,rayQuality=quality,
                            rayWidth=item["width"]*scale,rayHeight=item["height"]*scale)
        else:ray_fields=dict(rayTraceFirst=False)

        sample=spec.get('sampleOneSecond',False)
        if type(sample)!=bool:raise ValueError('Invalid sample selection')
        start=0;count=min(item['fps'],item['frames']) if sample else item['frames']
        production=spec.get("productionVideo",False)
        if type(production)!=bool:raise ValueError("Invalid production video preference")
        if production and (not spec.get("autoPipeline") or variant!="rendered" or sample or ray_first or selected_backend!="rented-wan"):
            raise ValueError("Production video requires an entire rendered recording")
        reference_job=spec.get("referenceJob")
        if production and reference_job:raise ValueError("Production video prepares its own first frame")
        reference_fields={"productionVideo":True} if production else {}
        keyframes=spec.get("appearanceKeyframes",False)
        if type(keyframes)!=bool or keyframes and not production:raise ValueError("Appearance keyframes require an automatic production video")
        if keyframes:
            reference_fields["appearanceKeyframes"]=True
            # Derive boundaries from the frozen shutter, never a caller override.
            recording=json.loads(db.execute("SELECT recipe FROM renders WHERE id=?",(source_id,)).fetchone()[0])
            if "rayKeyframes" in recording:
                from native_video_test import validate_ray_keyframes
                policy=recording.get("wanWindowPolicy")
                if not policy or spec.get("referenceMotion")!="depth" or not options.get("renderedControls"):
                    raise ValueError("Automatic video requires matching saved ray keyframes and depth")
                validate_ray_keyframes(count,policy,recording["rayKeyframes"])
                reference_fields.update(wanWindowPolicy=policy,rayKeyframes=recording["rayKeyframes"])
                if "capturePhysical" in recording or "physicalReceipt" in recording:
                    from capture_proof import validate_result
                    from native_video_test import motion_digest
                    proof=validate_result(recording)
                    reference_fields["physicalReceiptDigest"]=motion_digest(proof)
        if reference_job is not None:
            reference_job=check_id(reference_job)
            reference_frame=spec.get("referenceFrame",start)
            if selected_backend!="rented-wan" or type(reference_frame)!=int or not start<=reference_frame<start+count:
                raise ValueError("Choose a generated reference within the selected Wan video interval")
            reference_fields=dict(referenceJob=reference_job,referenceFrame=reference_frame)
        reference_motion=spec.get("referenceMotion")
        if reference_motion is not None:
            if reference_motion not in ("depth","pose") or (not reference_job and not production) or selected_backend!="rented-wan":
                raise ValueError("Choose a supported saved motion control and a Wan appearance reference")
            if not production and not options.get("renderedControls"):
                raise ValueError("The selected recording has no aligned saved motion controls")
            if ray_first:raise ValueError("Saved motion control uses the existing recording without new ray tracing")
            reference_fields["referenceMotion"]=reference_motion
        lora=spec.get("lora") or None; checkpoint_train=spec.get("checkpointTrain") or None
        if lora:check_id(lora)
        if checkpoint_train:check_id(checkpoint_train)
        checkpoint_now=spec.get("checkpointNow",False)
        if type(checkpoint_now)!=bool or (checkpoint_now and not checkpoint_train) or (lora and checkpoint_train):raise ValueError("Choose one model adapter")
        requested=spec.get("checkpointStep")
        if requested is not None and not checkpoint_train:raise ValueError("Choose an exact saved checkpoint")
        settings=self.prompt_settings()
        # A repeated request keeps its original implicit global prompt even
        # if the owner saved different defaults while the receipt was pending.
        if (self.jobs/key/"manifest.json").is_file():
            prior=self.read(key)
            settings=dict(text=prior.get("promptText",DEFAULT_PROMPT),includeTrigger=prior.get("includeTrigger",True))
        prompt_text=spec.get("promptText",settings["text"]);include_trigger=spec.get("includeTrigger",settings["includeTrigger"])
        scene_prompt=self.scene_prompt_for("rendered" if ray_first else variant,key)
        if not isinstance(prompt_text,str) or type(include_trigger)!=bool:raise ValueError("Provide prompt text and trigger preference")
        depth=spec.get("depthStrength",.8);pose=spec.get("poseStrength",.8);temporal=spec.get("temporalStrength",.35)
        if any(type(v) not in (int,float) or not math.isfinite(v) for v in (depth,pose,temporal)) or not 0<=temporal<=1:raise ValueError("Invalid depth, pose or temporal blend")
        use_controls=spec.get('useControls',False)
        if type(use_controls)!=bool:raise ValueError('Invalid control preference')
        if use_controls and not options.get(variant+'Controls'):raise ValueError('No matched control data for this source')
        trainer=Jobs(self.data);trigger="";target=None
        if lora:trainer.adapter(lora);trigger=trainer.read(lora).get("trigger","")
        if checkpoint_train:
            target,trigger=self.checkpoint_selection(trainer,checkpoint_train,checkpoint_now,requested)
        executable("mflux-generate-z-image-turbo");model_snapshot()
        ratio=item["width"]/item["height"];width,height=(576,1024) if ratio<.9 else (1024,576) if ratio>1.1 else (768,768)
        now=time.time()
        selection,trained_weight,stack=self.adapter_configuration(key,spec,owner_settings)
        trigger=hf_loras.combined_trigger(trigger,stack)
        spec_fields=dict(**({"manualStackMode":spec["manualStackMode"],"manualStackRows":spec.get("adapterStack")} if "manualStackMode" in spec else {}),**ray_fields,**reference_fields,importedLoras=selection,trainedAdapterWeight=trained_weight,adapterStack=stack,autoPipeline=bool(spec.get("autoPipeline",False)),transformKind="video",videoBackend=selected_backend,sourceCaptureId=source_id,sourceVariant=variant,startFrame=start,frames=count,fps=item["fps"],width=width,height=height,lens=item["lens"],lora=lora,checkpointTrain=checkpoint_train,checkpointNow=checkpoint_now,requestedCheckpointStep=requested,promptText=prompt_text,includeTrigger=include_trigger,scenePrompt=scene_prompt,useControls=use_controls,depthStrength=depth,poseStrength=pose,temporalStrength=temporal,sampleOneSecond=sample)
        with self.lock():
            path=self.jobs/key
            if path.exists():
                job=self.read(key)
                if any(job.get(k,[] if k=="importedLoras" else 1. if k=="trainedAdapterWeight" else False if k=="autoPipeline" else "local" if k=="videoBackend" else False if k=="rayTraceFirst" else (DEFAULT_SCENE_PROMPT if variant=="rendered" or ray_first else None) if k=="scenePrompt" else None)!=v for k,v in spec_fields.items()):raise ValueError("Transform receipt conflict")
                return job
            for job in self._records():
                if job["status"] in ACTIVE and all(job.get(k,[] if k=="importedLoras" else 1. if k=="trainedAdapterWeight" else False if k=="autoPipeline" else "local" if k=="videoBackend" else False if k=="rayTraceFirst" else (DEFAULT_SCENE_PROMPT if variant=="rendered" or ray_first else None) if k=="scenePrompt" else None)==v for k,v in spec_fields.items()):return job
            path.mkdir(mode=0o700)
            try:
                plan=db.execute("SELECT recipe FROM renders WHERE id=?",(source_id,)).fetchone()[0]
                (path/"recording.json").write_text(plan)
                self.external_loras.snapshot(selection,path)
                self.external_loras.snapshot_stack(stack,path)
                if lora and (production or stack is not None):
                    os.link(trainer.adapter(lora),path/"production-primary.safetensors")
                if variant=="rendered":
                    os.link(roll.path(self.data,item),path/'original.mp4')
                    if use_controls:os.link(roll.control_path(self.data,item),path/'original.controls.zip')
                if reference_motion and not (path/'original.controls.zip').exists() and (not production or options.get('renderedControls')):
                    os.link(roll.control_path(self.data,item),path/'original.controls.zip')
                job=dict(id=key,kind="transform",**spec_fields,sourceWidth=item["width"],sourceHeight=item["height"],seed=42,steps=9,strength=.45,totalSteps=count,stepsCompleted=0,model="Z-Image Turbo 4-bit + Union ControlNet 2.1" if use_controls else "Z-Image Turbo 4-bit",trigger=trigger,triggerPrefix=trigger if include_trigger else "",prompt=effective_prompt(prompt_text,trigger,include_trigger),checkpointTarget=target,describeScene=(variant=="rendered" or ray_first),created=now,updated=now,status="queued",stage="Queued for "+("Mac video comparison" if selected_backend=="local" else "rented video comparison"),executionBackend="local" if selected_backend=="local" else "rented",error="",stopRequested=False)
                if production:
                    job.update(model="Wan VACE 1.3B (LoRA keyframes + depth)" if keyframes else "Wan VACE 1.3B (LoRA anchor + depth)",stage="Queued full depth-guided native video")
                if reference_job:
                    from remote_video import pin_reference
                    ref,receipt=pin_reference(self,job,path)
                    job.update(referenceReceipt=receipt,model=("Wan VACE 1.3B (LoRA anchor + "+reference_motion+")") if reference_motion else "Wan VACE 1.3B (LoRA reference + RGB video)")
                    if ref.get("sceneDescription"):
                        description=ref["sceneDescription"]
                        job.update(sceneDescription=description,sceneDescriptionReference=reference_job,
                                   sceneDescriptionCoverage={"startFrame":ref["startFrame"],"frames":ref["frames"]},
                                   prompt=effective_prompt(prompt_text+("\n\n" if prompt_text else "")+description,trigger,include_trigger))
                if stack is not None:job["status"]="awaiting-worker"
                atomic_json(path/"manifest.json",job)
            except BaseException:
                shutil.rmtree(path);raise
        self.ensure_worker();return self.visible(job)

    def queue_photo(self,db,source_id,spec,*,owner_settings=None):
        from PIL import Image
        key=check_id(spec.get("requestId"));source_id=check_id(source_id)
        variant=spec.get("variant")
        if variant not in ("raw","rendered","result"):raise ValueError("Choose a saved photo source")
        backend=spec.get("photoBackend","local")
        if backend not in ("local","rented-cuda"):raise ValueError("Choose Mac or rented GPU")
        if backend=="rented-cuda" and spec.get("autoPipeline"):raise ValueError("Rented still inference requires an explicit owner selection")
        lora=spec.get("lora") or None
        if lora:check_id(lora)
        checkpoint_train=spec.get("checkpointTrain") or None
        if checkpoint_train:check_id(checkpoint_train)
        checkpoint_now=spec.get("checkpointNow",False)
        if type(checkpoint_now)!=bool or (checkpoint_now and not checkpoint_train):raise ValueError("Choose a saved training checkpoint")
        if lora and checkpoint_train:raise ValueError("Choose a final adapter or a checkpoint test")
        requested=spec.get("checkpointStep")
        if requested is not None and not checkpoint_train:raise ValueError("Choose an exact saved checkpoint")
        settings=self.prompt_settings()
        # A repeated request keeps its original implicit global prompt even
        # if the owner saved different defaults while the receipt was pending.
        if (self.jobs/key/"manifest.json").is_file():
            prior=self.read(key)
            settings=dict(text=prior.get("promptText",DEFAULT_PROMPT),includeTrigger=prior.get("includeTrigger",True))
        prompt_text=spec.get("promptText",settings["text"]);include_trigger=spec.get("includeTrigger",settings["includeTrigger"])
        scene_prompt=self.scene_prompt_for(variant,key)
        if not isinstance(prompt_text,str) or type(include_trigger)!=bool:raise ValueError("Provide prompt text and trigger preference")
        selection,trained_weight,stack=self.adapter_configuration(key,spec,owner_settings)
        source_item=roll.items(db,source_id)
        bundle=control_bundle(self.data,source_item,variant) if source_item and source_item["kind"]=="photo" else None
        use_controls=spec.get("useControls",False)
        depth_strength=spec.get("depthStrength",.8);pose_strength=spec.get("poseStrength",.8)
        if type(use_controls)!=bool or any(type(v) not in (int,float) or not math.isfinite(v) for v in (depth_strength,pose_strength)):raise ValueError("Invalid control settings")
        if use_controls and not bundle:raise ValueError("This capture has no aligned depth and pose maps")
        with self.lock():
            path=self.jobs/key
            if path.exists():
                job=self.read(key)
                if (job.get("requestedPhotoBackend","local"),job["sourceCaptureId"],job["sourceVariant"],job.get("lora"),job.get("checkpointTrain"),bool(job.get("checkpointNow")),job.get("requestedCheckpointStep"),job.get("promptText",DEFAULT_PROMPT),job.get("includeTrigger",True),job.get("scenePrompt",DEFAULT_SCENE_PROMPT if variant in ("rendered","result") else None),bool(job.get("useControls")),job.get("depthStrength",.8),job.get("poseStrength",.8),job.get("importedLoras",[]),job.get("trainedAdapterWeight",1.),job.get("adapterStack"),bool(job.get("autoPipeline")))!=(backend,source_id,variant,lora,checkpoint_train,checkpoint_now,requested,prompt_text,include_trigger,scene_prompt,use_controls,depth_strength,pose_strength,selection,trained_weight,stack,bool(spec.get("autoPipeline",False))):
                    raise ValueError("Transform receipt conflict")
                return job
            for job in self._records():
                if job["status"] in ACTIVE and (job.get("requestedPhotoBackend","local"),job["sourceCaptureId"],job["sourceVariant"],job.get("lora"),job.get("checkpointTrain"),bool(job.get("checkpointNow")),job.get("requestedCheckpointStep"),job.get("promptText",DEFAULT_PROMPT),job.get("includeTrigger",True),job.get("scenePrompt",DEFAULT_SCENE_PROMPT if variant in ("rendered","result") else None),bool(job.get("useControls")),job.get("depthStrength",.8),job.get("poseStrength",.8),job.get("importedLoras",[]),job.get("trainedAdapterWeight",1.),job.get("adapterStack"),bool(job.get("autoPipeline")))==(backend,source_id,variant,lora,checkpoint_train,checkpoint_now,requested,prompt_text,include_trigger,scene_prompt,use_controls,depth_strength,pose_strength,selection,trained_weight,stack,bool(spec.get("autoPipeline",False))):return job
            item=roll.items(db,source_id)
            if not item or item["kind"]!="photo":raise ValueError("Choose a camera-roll photo")
            source_physical={}
            if variant=="raw":
                if not roll.variants(db,item)['raw']:raise ValueError("Raw shutter preview unavailable")
                row=db.execute("SELECT image FROM photos WHERE id=?",(source_id,)).fetchone()
                if not row or not row[0]:raise ValueError("Raw shutter preview unavailable")
                original=bytes(row[0])
            else:
                available=roll.variants(db,item)
                if item["status"]!="ready" or (variant=="result" and not available["result"]) or (variant=="rendered" and not (available["rendered"] or available["result"])):raise ValueError("Selected photo source is not ready")
                source=roll.path(self.data,item)
                if not source.is_file() or source.is_symlink():raise ValueError("Ray-traced photo unavailable")
                original=source.read_bytes()
                if variant=="rendered":
                    recording=json.loads(db.execute("SELECT recipe FROM renders WHERE id=?",(source_id,)).fetchone()[0])
                    if "capturePhysical" in recording or "physicalReceipt" in recording:
                        from capture_proof import validate_result
                        proof=validate_result(recording,allow_retained_still=True)
                        if proof['status']=='incomplete':
                            source_physical=dict(sourcePhysicalStatus='incomplete',sourcePhysicalReason=proof['reason'])
                        if proof["frames"][0]["sha256"]!=hashlib.sha256(original).hexdigest():
                            raise ValueError("Rendered photograph differs from its verified physical exposure")
            with Image.open(io.BytesIO(original)) as image:
                original_size=image.size;image.verify()
            if backend=="local":executable("mflux-generate-z-image-turbo");model_snapshot()
            trigger=""
            if lora:
                trainer=Jobs(self.data);trainer.adapter(lora);trigger=trainer.read(lora).get("trigger","")
            checkpoint_target=None
            if checkpoint_train:
                trainer=Jobs(self.data)
                checkpoint_target,trigger=self.checkpoint_selection(trainer,checkpoint_train,checkpoint_now,requested)
            trigger=hf_loras.combined_trigger(trigger,stack)
            # Both variants of a capture use the same test geometry, model,
            # seed, prompt and strength. Original source bytes stay immutable.
            ratio=item["width"]/item["height"]
            width,height=(item['width'],item['height']) if item.get('variant')=='view-capture' else (576,1024) if ratio<.9 else (1024,576) if ratio>1.1 else (768,768)
            path.mkdir(mode=0o700)
            try:
                (path/"input.jpg").write_bytes(original)
                self.external_loras.snapshot(selection,path)
                self.external_loras.snapshot_stack(stack,path)
                if lora and stack is not None:
                    os.link(Jobs(self.data).adapter(lora),path/"production-primary.safetensors")
                if use_controls:
                    # Snapshot exact aligned hints; never run DepthPro/OpenPose over a prepared map.
                    with zipfile.ZipFile(bundle["path"]) as z:
                        for member,name in (("depth/000000.png","depth.png"),("pose/000000.png","pose.png")):
                            content=z.read(member)
                            with Image.open(io.BytesIO(content)) as hint:
                                if hint.size!=(item["width"],item["height"]):raise ValueError("Control map dimensions mismatch")
                                hint.verify()
                            (path/name).write_bytes(content)
                now=time.time();job=dict(**source_physical,**({"manualStackMode":spec["manualStackMode"],"manualStackRows":spec.get("adapterStack")} if "manualStackMode" in spec else {}),id=key,kind="transform",sourceCaptureId=source_id,sourceVariant=variant,
                    sourceWidth=original_size[0],sourceHeight=original_size[1],lens=item["lens"],
                    width=width,height=height,seed=42,steps=9,strength=.45,totalSteps=5,stepsCompleted=0,
                    model="Z-Image Turbo 4-bit + Union ControlNet 2.1" if use_controls else "Z-Image Turbo 4-bit",lora=lora,importedLoras=selection,trainedAdapterWeight=trained_weight,adapterStack=stack,autoPipeline=bool(spec.get("autoPipeline",False)),trigger=trigger,triggerPrefix=trigger if include_trigger else "",useControls=use_controls,depthStrength=depth_strength,poseStrength=pose_strength,faceCount=bundle["faceCount"] if use_controls else 0,promptText=prompt_text,includeTrigger=include_trigger,scenePrompt=scene_prompt,prompt=effective_prompt(prompt_text,trigger,include_trigger),checkpointTrain=checkpoint_train,checkpointTarget=checkpoint_target,checkpointNow=checkpoint_now,requestedCheckpointStep=requested,describeScene=(variant in ("rendered","result")),created=now,updated=now,status="queued",
                    stage=(f"Testing saved checkpoint {checkpoint_target}; training resumes from its latest saved checkpoint" if checkpoint_now else f"Checkpoint {checkpoint_target} selected; waiting for safe training handoff" if requested is not None else f"Waiting for training checkpoint {checkpoint_target}") if checkpoint_train else "Queued for photorealistic conversion",error="",stopRequested=False)
                job["requestedPhotoBackend"]=backend
                if backend=="rented-cuda":
                    job.update(photoBackend="rented-cuda",executionBackend="rented",photoRentalRequestId=key,photoRentalRequests=[key],
                               status="awaiting-worker",stage="Queued directly on owner-selected rented GPU; no rental yet",imageAdmission=None)
                elif stack is not None:job["status"]="awaiting-worker"
                atomic_json(path/"manifest.json",job)
            except BaseException:
                shutil.rmtree(path);raise
        self.ensure_worker();return self.visible(job)

def prepare_checkpoint(jobs,job):
    """Use an immutable adapter and yield only at a saved training boundary."""
    trainer=Jobs(jobs.data);key=job["id"];train=job["checkpointTrain"];path=jobs.folder(key)
    adapter=path/"checkpoint-adapter.safetensors"
    while True:
        current=jobs.read(key)
        if current.get("stopRequested"):raise Stopped()
        if pending_photo_rental(current):raise PhotoRentalHandoff()
        training=trainer.read(train)
        saved=latest_checkpoint(trainer.folder(train))
        checkpoint=saved
        target=job["checkpointTarget"]
        historical=job.get("requestedCheckpointStep") is not None
        backend=training.get("executionBackend")
        remote=backend=="rented"
        local_yield=job.get("executionBackend")!="rented" and training["status"] in ACTIVE and not training.get("stopRequested") and (backend=="local" or (backend is None and training["status"]=="running"))
        if historical and not job.get("checkpointNow") and local_yield:
            # Pin the comparison adapter separately; yield training only at
            # its next actual saved boundary, not at the historical step.
            boundary=job.get("yieldTarget")
            if boundary is None or (saved and saved[0]>=boundary and trainer.describe(training).get("stepsCompleted",0)>saved[0]):
                boundary=min(training["totalSteps"],(saved[0] if saved else 0)+training["settings"]["checkpointEvery"])
                jobs.change(key,yieldTarget=boundary);job=jobs.read(key)
            if not saved or saved[0]<boundary:
                jobs.change(key,status="waiting",stage=f"Checkpoint {target} selected; waiting for training save {boundary}")
                time.sleep(1);continue
        if job.get("checkpointNow") or historical:
            checkpoint=next((x for x in checkpoints(trainer.folder(train)) if x[0]==target),None)
            if not checkpoint:raise ValueError("Selected saved checkpoint is unavailable")
        elif remote and saved and saved[0]>=target:
            # A remote checkpoint is immutable once received. Pin the requested
            # boundary, rather than chasing the remote trainer's live updates.
            checkpoint=next((x for x in checkpoints(trainer.folder(train)) if x[0]>=target),saved)
        if not checkpoint or checkpoint[0]<target:
            if training["status"] not in ACTIVE:
                if not checkpoint:raise ValueError("Training ended before saving a checkpoint")
                target=checkpoint[0]
            else:
                jobs.change(key,status="waiting",stage=f"Waiting for training checkpoint {target}")
                time.sleep(1);continue
        step,archive,_=checkpoint
        # A delayed request may arrive after the checkpoint and after more
        # completed steps. Do not roll those completed steps back.
        if not historical and not job.get("checkpointNow") and local_yield and trainer.describe(training).get("stepsCompleted",0)>step:
            target=min(training["totalSteps"],step+training["settings"]["checkpointEvery"])
            jobs.change(key,checkpointTarget=target,status="waiting",stage=f"Waiting for training checkpoint {target}")
            job=jobs.read(key);time.sleep(1);continue
        if not adapter.is_file():
            # The ZIP central directory, adapter CRC and checkpoint configuration
            # must validate before any training interruption.
            with zipfile.ZipFile(archive) as z:
                meta=json.loads(z.read("checkpoint.json"))
                for member in ("config","optimizer","iterator","loss","lora_adapter"):
                    if meta["files"].get(member) not in z.namelist():raise ValueError("Incomplete training checkpoint")
            validated=subprocess.run([executable("mflux-train"),"--resume",str(archive),"--dry-run"],cwd=trainer.folder(train),capture_output=True)
            if validated.returncode:raise ValueError("Checkpoint cannot resume training")
            extract_checkpoint_adapter(checkpoint,adapter)
            jobs.change(key,checkpointSteps=step)
        else:step=jobs.read(key).get("checkpointSteps",step)
        # Remote training owns no local image-model memory. The local slot
        # independently serializes local inference, even if training falls back.
        training=trainer.read(train)
        if training.get("executionBackend")=="rented" or job.get("executionBackend")=="rented":return
        if training.get("checkpointTest")==key:
            if training["status"] in ACTIVE:
                jobs.change(key,status="waiting",stage=f"Checkpoint {step} saved; waiting for training memory to release")
                time.sleep(.5);continue
            return
        if training["status"] in ACTIVE and not training.get("stopRequested") and (training.get("executionBackend")=="local" or (training.get("executionBackend") is None and training["status"]=="running")):
            # Re-read latest checkpoint under the training manifest lock;
            # the installed legacy worker already honors stopRequested.
            if trainer.pause_for_checkpoint_test(train,key,step):
                continue
        return

class SceneDescriptionUnavailable(ValueError):
    """Actual local vision failure; ray output can be retained independently."""


def prepare_scene_description(jobs,job,*,priority=False,scene_images=None):
    """Caption actual immutable lighting output before acquiring MFLUX memory."""
    if not job.get("describeScene") or job.get("sceneDescription"):return job
    from types import SimpleNamespace
    import training_caption
    key=job["id"];path=jobs.folder(key)
    if jobs.read(key).get("stopRequested"):raise Stopped()
    jobs.change(key,status="waiting",stage="Preparing ray-traced source for scene description",imageAdmission="preparing")
    if scene_images is not None:
        images=[Path(f).read_bytes() for f in scene_images]
    elif job.get("transformKind")=="video":
        import video_transform
        # Reuse the exact prepared RGB frames that inference will consume.
        video_transform.prepare(jobs,job)
        n=job["frames"]
        indices=sorted({0,(n-1)//2,n-1})
        images=[(path/"source"/f"{i:06d}.png").read_bytes() for i in indices]
    else:
        images=[(path/"input.jpg").read_bytes()]
    if jobs.read(key).get("stopRequested"):raise Stopped()
    def admitted():
        if jobs.read(key).get("stopRequested"):raise Stopped()
        jobs.change(key,status="running",stage="Qwen describing ray-traced source")
    jobs.change(key,status="waiting",stage="Waiting for Qwen vision model")
    try:
        def waiting(event):
            if jobs.read(key).get("stopRequested"):raise Stopped()
        description=training_caption.describe_scene(SimpleNamespace(data=jobs.data),images,on_admitted=admitted,prompt=job.get("scenePrompt",DEFAULT_SCENE_PROMPT),priority=priority,on_wait=waiting).strip()
        if not description:raise ValueError("Empty scene description")
    except Stopped:raise
    except Exception as exc:
        if jobs.read(key).get("stopRequested"):raise Stopped() from exc
        raise SceneDescriptionUnavailable("Scene description failed: "+str(exc)) from exc
    if jobs.read(key).get("stopRequested"):raise Stopped()
    # Derive from the immutable base text, not the previous effective prompt.
    base=job.get("promptText",DEFAULT_PROMPT)
    combined=base+("\n\n" if base else "")+description
    prompt=effective_prompt(combined,job.get("trigger",""),job.get("includeTrigger",True))
    return jobs.change(key,sceneDescription=description,prompt=prompt,stage="Scene described; waiting for MFLUX")

def local_photo_inputs(jobs,job,path,source,*,controls=False):
    hints={k:path/(k+".png") for k in ("depth","pose")} if controls else {}
    inference,prepared=prepare_still_inputs(job,path,source,hints)
    jobs.change(job["id"],inferenceWidth=inference["width"],inferenceHeight=inference["height"],inferenceGrid=16)
    return inference,prepared


def output_photo_rgb(image,job,*,legacy_grid_recovery=False):
    """Only exact intended size or an explicitly recorded MFLUX grid is valid."""
    from PIL import Image,ImageOps
    desired=(job["width"],job["height"]);rgb=image.convert("RGB")
    if rgb.size==desired:return rgb,None
    backend=job.get("executionBackend","local")
    verified_remote=(backend=="rented" and job.get("actualPhotoBackend")=="rented-cuda"
                     and job.get("remotePhotoVerified") is True and not legacy_grid_recovery)
    if (backend!="local" and not verified_remote) or job.get("transformKind")=="video":
        raise ValueError("Unexpected MFLUX output dimensions")
    grid=local_photo_grid(*desired)
    recorded=(job.get("inferenceWidth"),job.get("inferenceHeight"))
    if rgb.size!=grid or not (recorded==grid and job.get("inferenceGrid")==16 or legacy_grid_recovery):
        raise ValueError("Unexpected MFLUX output dimensions")
    # Uniformly scale and center-crop the few grid-rounding pixels; never
    # stretch the image or modify the original PNG / shutter source.
    return ImageOps.fit(rgb,desired,method=Image.Resampling.LANCZOS),{"method":"aspect-preserving-center-crop","inferenceWidth":grid[0],"inferenceHeight":grid[1],"outputWidth":desired[0],"outputHeight":desired[1]}


def photo_resource_profile(job):
    """Exact configuration fingerprint for the isolated photo subprocess."""
    if job.get("transformKind")=="video":return None
    from model_runtime import workload_profile
    settings={k:job.get(k) for k in ("width","height","steps","strength","model","useControls","adapterStack","checkpointSteps","depthStrength","poseStrength")}
    settings["width"],settings["height"]=local_photo_grid(job["width"],job["height"])
    settings["snapshot"]=str(model_snapshot())
    settings["promptBytes"]=len(job.get("prompt","").encode("utf-8"))
    return workload_profile("photo",settings)


def render_result(jobs,job):
    key=job["id"];path=jobs.folder(key)
    if job.get("checkpointTrain"):adapter=path/"checkpoint-adapter.safetensors"
    elif (path/"production-primary.safetensors").is_file():adapter=path/"production-primary.safetensors"
    elif job.get("lora"):adapter=Jobs(jobs.data).adapter(job["lora"])
    else:adapter=None
    if job.get("transformKind")=="video":
        import video_transform
        video_transform.transform(jobs,job,adapter);return
    if job.get("useControls"):
        if not control_weights_ready(jobs.data):raise ValueError("Union ControlNet model weights not installed")
        python=Path(executable("mflux-generate-z-image-turbo")).resolve().parent/"python"
        model_path=model_snapshot()
        actual_prompt=job.get("prompt",effective_prompt(DEFAULT_PROMPT,job.get("trigger",""),True))
        inference,prepared=local_photo_inputs(jobs,job,path,path/"input.jpg",controls=True)
        layers=hf_loras.layers(path,job,adapter)
        import inference_provenance as provenance
        provenance.capture_local_execution(path,dict(inference,prompt=actual_prompt),model_path,layers,python,guidance=0.,scheduler="linear")
        args=[str(python),str(Path(__file__).with_name("mflux_control_transform.py")),"--model",str(model_path),"--prompt",actual_prompt,
              "--seed",str(job["seed"]),"--steps",str(job["steps"]),"--width",str(inference["width"]),"--height",str(inference["height"]),
              "--image",str(prepared["image"]),"--strength",str(job["strength"]),"--depth",str(prepared["depth"]),"--pose",str(prepared["pose"]),
              "--depth-strength",str(job["depthStrength"]),"--pose-strength",str(job["poseStrength"]),"--output",str(path/"result.png")]
        for file,scale in layers:args.extend(["--lora",file,str(scale)])
        run_child(jobs,job,args,path,resource_profile=photo_resource_profile(job));return
    render_rgb_image(jobs,job,path/"input.jpg",path/"result.png",adapter,resource_profile=photo_resource_profile(job))

def render_rgb_image(jobs,job,source,result,adapter,*,resource_profile=None):
    path=jobs.folder(job["id"])
    prompt=job.get("prompt",effective_prompt(DEFAULT_PROMPT,job.get("trigger",""),True))
    # Exact cached model path avoids a second default model download.
    model_path=model_snapshot()
    runner=executable("mflux-generate-z-image-turbo")
    layers=hf_loras.layers(path,job,adapter)
    inference=job
    if job.get("transformKind")!="video":
        inference,prepared=local_photo_inputs(jobs,job,path,source)
        source=prepared["image"]
        import inference_provenance as provenance
        provenance.capture_local_execution(path,dict(inference,prompt=prompt),model_path,layers,runner)
    args=[runner,"--model",str(model_path),"--base-model","z-image-turbo",
          "--quantize","4","--prompt",prompt,"--seed",str(job["seed"]),"--steps",str(job["steps"]),
          "--width",str(inference["width"]),"--height",str(inference["height"]),"--image",str(source),str(job["strength"]),
          "--mlx-cache-limit-gb","2","--no-exif","--output",str(result)]
    for file,scale in layers:args.extend(["--lora",file,str(scale)])
    run_child(jobs,job,args,path,resource_profile=resource_profile)

@contextlib.contextmanager
def keyframe_session(jobs,job,adapter,check,*,pinned=None):
    """Own one MFLUX process for exactly the lifetime of this job's image slot."""
    from tempfile import TemporaryDirectory
    path=jobs.folder(job["id"])
    python=Path(executable("mflux-generate-z-image-turbo")).resolve().parent/"python"
    worker=Path(__file__).with_name("mflux_keyframes.py")
    config={k:job[k] for k in ("prompt","seed","steps","strength","width","height")}
    config.update(model=str(model_snapshot()),layers=hf_loras.layers(path,job,adapter))
    if pinned is not None:
        from production_video import digest
        loaded=[dict(sha256=digest(file),scale=scale) for file,scale in config["layers"]]
        if loaded!=pinned["adapterLayers"] or Path(config["model"]).name!=pinned["modelSnapshot"]:
            raise RuntimeError("Appearance model or adapter changed while waiting for image memory")
    with TemporaryDirectory(dir=path) as work,(path/"run.log").open("ab",buffering=0) as log:
        # A private output path prevents a stale result from an interrupted
        # process being mistaken for a response after resumption.
        ready=Path(work).resolve()/"ready.png"
        child=subprocess.Popen([str(python),str(worker)],cwd=path,stdin=subprocess.PIPE,stdout=log,stderr=subprocess.STDOUT)
        def send(value):
            child.stdin.write((json.dumps(value)+"\n").encode("ascii"))
            child.stdin.flush()
        def render(source,result,*,seed=None):
            check()
            send(dict(source=str(source.resolve()),seed=job["seed"] if seed is None else seed))
            while not ready.is_file():
                check()
                if child.poll() is not None:
                    raise ValueError(f"MFLUX keyframe process exited with code {child.returncode}; saved frames retained")
                time.sleep(.25)
            check()
            ready.replace(result)
        try:
            send(dict(config,ready=str(ready)))
            yield render
            child.stdin.close()
            if child.wait(timeout=15):raise ValueError(f"MFLUX keyframe process exited with code {child.returncode}")
        finally:
            # Reap on stop, a change of execution target, or an invalid frame
            # before returning the model slot to another job.
            if child.poll() is None:
                child.terminate()
                try:child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
            with contextlib.suppress(BrokenPipeError):child.stdin.close()

def publish(jobs,job,*,legacy_grid_recovery=False):
    if job.get("transformKind")=="video":
        import video_transform
        return video_transform.publish(jobs,job)
    from PIL import Image
    key=job["id"];job=jobs.read(key) or job;path=jobs.folder(key);source=path/"result.png"
    master=roll.gallery(jobs.data)/(key+".jpg");poster=roll.gallery(jobs.data)/(key+".poster.jpg")
    with Image.open(source) as image:
        rgb,dimension_fit=output_photo_rgb(image,job,legacy_grid_recovery=legacy_grid_recovery)
        mp=path/"master.jpg";rgb.save(mp,quality=95)
        rgb.thumbnail((480,854));pp=path/"poster.jpg";rgb.save(pp,quality=90)
    pp.replace(poster);mp.replace(master)
    recipe=dict(kind="photo",lens=job["lens"],frames=1,fps=24,width=job["width"],height=job["height"],
                variant="photorealistic",sourceCaptureId=job["sourceCaptureId"],sourceVariant=job["sourceVariant"],
                model=job["model"],lora=job.get("lora"),importedLoras=job.get("importedLoras",[]),trainedAdapterWeight=job.get("trainedAdapterWeight",1.),adapterStack=job.get("adapterStack"),executionBackend=job.get("executionBackend","local"),actualPhotoBackend=job.get("actualPhotoBackend","local"),remoteGPU=job.get("remoteGPU"),remoteComputeCostEstimate=job.get("remoteComputeCostEstimate"),remoteLeaseReleased=job.get("remoteLeaseReleased"),remoteFailure=job.get("remoteFailure"),triggerPrefix=job.get("triggerPrefix",job.get("trigger","") if job.get("includeTrigger",True) else ""),pipelineFinal=bool(job.get("autoPipeline")),controlsUsed=["depth","pose"] if job.get("useControls") else [],faceCount=job.get("faceCount",0),generationPrompt=job.get("prompt",effective_prompt(DEFAULT_PROMPT,job.get("trigger",""),True)),sceneDescription=job.get("sceneDescription"),checkpointTrain=job.get("checkpointTrain"),checkpointSteps=job.get("checkpointSteps"),seed=job["seed"],steps=job["steps"],strength=job["strength"])
    import inference_provenance as provenance
    recorded_job=job
    with contextlib.suppress(OSError,ValueError,KeyError,TypeError):recorded_job=jobs.read(key) or job
    if "inferenceMs" in recorded_job:recipe["inferenceMs"]=recorded_job["inferenceMs"]
    for field in ("sourcePhysicalStatus","sourcePhysicalReason"):
        if field in recorded_job:recipe[field]=recorded_job[field]
    if dimension_fit:recipe["dimensionFit"]=dimension_fit
    if legacy_grid_recovery:recipe["outputRecoveredWithoutInference"]=True
    recipe["inferenceProvenance"]=provenance.freeze(jobs.data,key,recipe,recorded_job)
    with contextlib.closing(sqlite3.connect(jobs.data/"room.sqlite",timeout=30)) as db,db:
        # The new post-processed image is an ordinary new camera-roll
        # capture, but never enters the renderer's queued work or replaces
        # the original source / current resident photo pointer.
        db.execute("INSERT OR IGNORE INTO photos(id,image,source) VALUES(?,?,?)",(key,poster.read_bytes(),"mflux"))
        db.execute("INSERT OR IGNORE INTO renders(id,created,recipe,status,completed,phone) VALUES(?,?,?,?,1,0)",
                   (key,job["created"],json.dumps(recipe,separators=(",",":")),"ready"))
        if job.get("autoPipeline"):
            # A recovered result supersedes only its own failure. An owner
            # may already have requested a different attempt on this source.
            db.execute("""UPDATE renders SET recipe=json_remove(recipe,'$.autoPipelineError')
                          WHERE id=? AND status='ready' AND json_extract(recipe,'$.autoPipelineJob')=?
                          AND json_extract(recipe,'$.autoPipelineError') IS NOT NULL""",
                       (job["sourceCaptureId"],key))
    jobs.change(key,status="complete",stage="Photorealistic copy saved as a new camera-roll photo",stepsCompleted=job["totalSteps"],resultId=key,error="")

def saved_local_dimension_failure(job):
    return (job.get("status")=="failed" and job.get("error")=="ValueError: Unexpected MFLUX output dimensions"
            and job.get("executionBackend","local")=="local" and job.get("transformKind")!="video"
            and not (job.get("stopRequested") or job.get("localPhotoClaim") or job.get("photoRentalRequested")))


def recover_saved_local_dimensions(jobs,key):
    """Finalize a positively completed old local model output, never rerun it."""
    from PIL import Image
    import inference_provenance as provenance
    check_id(key)
    path=jobs.folder(key)
    # This terminal job cannot be claimed by a worker. Unrelated ongoing
    # inference must not prevent recovery of an already completed file.
    with (path/"finalize.lock").open("a+") as guard:
        fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
        job=jobs.read(key)
        if job.get("id")!=key:raise ValueError("Existing result identity differs")
        if job.get("status")=="complete":return job
        if not saved_local_dimension_failure(job):
            raise ValueError("Not an unclaimed completed local dimension failure")
        source=job["sourceCaptureId"];check_id(source)
        evidence=path/"inference-execution.json"
        has_evidence=evidence.exists()
        with contextlib.closing(sqlite3.connect(jobs.data/"room.sqlite",timeout=30)) as db:
            if db.execute("SELECT status FROM renders WHERE id=?",(source,)).fetchone()!=("ready",):
                raise ValueError("Original photo is not ready")
            existing=db.execute("SELECT recipe,status FROM renders WHERE id=?",(key,)).fetchone()
            if existing and (existing[1]!="ready" or json.loads(existing[0]).get("sourceCaptureId")!=source):
                raise ValueError("Existing result identity differs")
            # Older jobs could finish without the optional command record.
            # In that case independently match the entire frozen input.
            if not has_evidence:
                if job["sourceVariant"]=="raw":
                    row=db.execute("SELECT image FROM photos WHERE id=?",(source,)).fetchone()
                    original=row[0] if row else None
                else:
                    original=(roll.gallery(jobs.data)/(source+".jpg")).read_bytes()
                if original!=(path/"input.jpg").read_bytes():
                    raise ValueError("Saved input differs from the source photograph")
        # Command-line and ControlNet workers use different success text.
        # The local worker records inferenceMs only after a successful exit.
        if not (type(job.get("inferenceMs")) in (int,float) and math.isfinite(job["inferenceMs"]) and job["inferenceMs"]>0):
            if job["totalSteps"] not in provenance._log_evidence(path,"run.log")["completedDenoiseCounts"]:
                raise ValueError("No completed local inference receipt")
        if has_evidence:
            execution=json.loads(evidence.read_text())
            wanted={"jobId":key,"backend":"local","width":job["width"],"height":job["height"],
                    "seed":job["seed"],"configuredSteps":job["steps"],"strength":job["strength"]}
            if "prompt" in job:wanted["prompt"]=job["prompt"]
            if (not isinstance(execution,dict) or execution.get("jobId")!=key
                or not any(isinstance(row,dict) and all(row.get(k)==v for k,v in wanted.items())
                           for row in execution.get("executions",[]))):
                raise ValueError("Saved inference configuration differs")
        if (path/"result.png").is_symlink():raise ValueError("Saved result is not local to this job")
        try:
            with Image.open(path/"result.png") as im:
                if im.format!="PNG" or im.size!=local_photo_grid(job["width"],job["height"]):
                    raise ValueError("Saved inference size differs")
                im.verify()
            with Image.open(path/"input.jpg") as im:im.verify()
        except (OSError,SyntaxError) as exc:
            raise ValueError("Saved photo is missing or damaged") from exc
        publish(jobs,job,legacy_grid_recovery=True)
        return jobs.read(key)


def worker(data,mode="normal"):
    # The yield exception is needed only by a worker, not by clients importing
    # prompt or metadata helpers from an older in-flight process.
    from mflux_jobs import ModelSlotYield
    jobs=PhotoJobs(data)
    # Checkpoint coordination must not sit behind an ordinary transform
    # already waiting for the running training job's exclusive lease.
    checkpoint=mode=="checkpoint"
    lockname={"normal":"worker.lock","checkpoint":"checkpoint-worker.lock","remote":"remote-video-worker.lock","remote-photo":"remote-photo-worker.lock"}[mode]
    with (jobs.root/lockname).open("a+") as guard:
        fcntl.flock(guard,fcntl.LOCK_EX)
        if checkpoint:jobs.recover_checkpoint_tests()
        while True:
            with jobs.lock():
                queued=sorted([j for j in jobs._records() if j["status"] in ACTIVE and worker_mode(j)==mode],key=lambda j:j["created"])
                handoffs={j.get("checkpointTest") for j in Jobs(data)._records()} if checkpoint else set()
                job=next((j for j in queued if j["id"] in handoffs),queued[0] if queued else None)
                if job:
                    path=jobs.folder(job["id"]);raw=jobs._read(path)
                    if raw["status"]=="awaiting-worker":
                        raw.update(status="queued",updated=time.time())
                    if mode in ("normal","checkpoint") and raw.get("transformKind")!="video":
                        raw["localPhotoClaim"]=uuid.uuid4().hex
                    atomic_json(path/"manifest.json",raw);job=raw
            if not job:return
            key=job["id"];path=jobs.folder(key)
            try:
                if job.get("stopRequested"):raise Stopped()
                if pending_photo_rental(job):raise PhotoRentalHandoff()
                if mode=="remote-photo" and (path/"result.png").is_file():
                    import remote_photo
                    remote_photo.execute(jobs,job);publish(jobs,jobs.read(key));continue
                if job.get("finalizeSavedRemote"):
                    from remote_video import finalize_saved_remote
                    finalize_saved_remote(jobs,job)
                    publish(jobs,jobs.read(key))
                    jobs.change(key,finalizeSavedRemote=False,finalizedFromSavedRemote=True)
                    continue
                if not (path/("generated/movie.mp4" if job.get("transformKind")=="video" else "result.png")).is_file():
                    while job.get("useControls") and mode!="remote-photo" and not (mode=="remote" and job.get("productionVideo")) and not control_weights_ready(jobs.data):
                        current=jobs.read(key)
                        if current.get("stopRequested"):raise Stopped()
                        if pending_photo_rental(current):raise PhotoRentalHandoff()
                        root=jobs.data.parent/"controlnet-install"
                        try:pid=int((root/"pid").read_text())
                        except (OSError,ValueError):raise ValueError("Union ControlNet weights have not been installed")
                        if subprocess.run(["ps","-p",str(pid)],capture_output=True).returncode and not control_weights_ready(jobs.data):
                            raise ValueError("Union ControlNet model installation ended without a verified receipt")
                        jobs.change(key,status="waiting",stage="Waiting for verified Union ControlNet model weights")
                        time.sleep(2)
                    if job.get("checkpointTrain"):
                        prepare_checkpoint(jobs,job);job=jobs.read(key)
                    if mode!="remote" or not (job.get("rayTraceFirst") or job.get("productionVideo")):job=prepare_scene_description(jobs,job,priority=mode=="remote")
                    if pending_photo_rental(jobs.read(key)):raise PhotoRentalHandoff()
                    if mode=="remote-photo":
                        import remote_photo,vast_compute
                        try:remote_photo.execute(jobs,jobs.read(key))
                        except Stopped:raise
                        except (vast_compute.CloudUnavailable,vast_compute.Handoff,OSError,ValueError,subprocess.SubprocessError) as exc:
                            if jobs.read(key).get("stopRequested"):raise Stopped() from exc
                            verified=False
                            if (path/"result.png").is_file():
                                try:remote_photo.recover_result(jobs,job);verified=True
                                except (ValueError,OSError,KeyError):
                                    (path/"result.png").replace(path/"unverified-rented-result.png")
                            if not verified:
                                jobs.change(key,executionBackend="local",actualPhotoBackend="local",photoRentalRequested=False,remoteFailure=str(exc),status="awaiting-worker",stage="Rented still unavailable; continuing on Mac: "+str(exc))
                                jobs.ensure_worker();continue
                        publish(jobs,jobs.read(key));continue
                    if mode=="remote":
                        import remote_video,vast_compute
                        try:
                            if remote_video.execute(jobs,job) is False:
                                # The complete verified ray source is now local; next pass captions it
                                # before acquiring any new billed remote instance.
                                continue
                        except Stopped:raise
                        except (vast_compute.CloudUnavailable,vast_compute.Handoff,OSError,ValueError,subprocess.SubprocessError) as exc:
                            if jobs.read(key).get("stopRequested"):raise Stopped() from exc
                            # CUDA frames are reusable; native partial frames stay
                            # separate and never contaminate the Mac output.
                            remote_video.detach_native_output(path,job)
                            jobs.change(key,executionBackend="local",actualVideoBackend="local",remoteFailure=str(exc),
                                        model="Z-Image Turbo 4-bit + Union ControlNet 2.1" if job.get("useControls") else "Z-Image Turbo 4-bit",
                                        status="awaiting-worker" if job.get("adapterStack") is not None else "queued",stage="Rented video unavailable; continuing on Mac: "+str(exc))
                            jobs.ensure_worker()
                            continue
                        publish(jobs,jobs.read(key));continue
                    sys.path.insert(0,str(Path.home()/".local/share/biome-model-runtime"))
                    from model_runtime import ModelRuntime
                    def progress(event):
                        if job.get("transformKind")!="video":jobs.local_photo_progress(key,event)
                        else:
                            if jobs.read(key).get("stopRequested"):raise Stopped()
                            jobs.change(key,status="waiting",stage="Waiting for model memory or inference slot",imageAdmission="ready")
                    progress({})
                    # Actual local cached weights; no remote image service.
                    os.environ["HF_HUB_OFFLINE"]="1"
                    runtime=ModelRuntime()
                    with runtime.slot("image",progress=progress,resource_profile=photo_resource_profile(job)):
                        shared=any(r["pid"]==os.getpid() and r["kind"]=="image" and r["phase"]=="running" and r["shared"] for r in runtime.state())
                        if job.get("transformKind")!="video":jobs.local_photo_progress(key,admitted=True,shared=shared)
                        else:
                            if jobs.read(key).get("stopRequested"):raise Stopped()
                            jobs.change(key,status="running",imageAdmission="shared" if shared else "consuming",stage="MFLUX converting the selected clip")
                        started=time.monotonic()
                        render_result(jobs,jobs.read(key))
                        if job.get("transformKind")!="video":
                            jobs.change(key,inferenceMs=(time.monotonic()-started)*1000)
                publish(jobs,job)
            except PhotoRentalHandoff:
                # ModelRuntime's context has exited; its exact ticket is gone
                # before remote dispatch becomes visible to another worker.
                try:jobs.acknowledge_photo_rental(key)
                except Stopped:jobs.change(key,status="stopped",stage="Transform stopped; original capture kept")
                continue
            except ModelSlotYield:
                jobs.change(key,status="queued",stage="Saved frame boundary; priority vision taking model slot")
                continue
            except Stopped:
                jobs.change(key,status="stopped",stage="Transform stopped; original capture kept")
                if job.get('autoPipeline'):
                    import auto_media_pipeline
                    auto_media_pipeline.record_failure(jobs.data,job,'Final inference stopped')
            except Exception as e:
                jobs.change(key,status="failed",stage="Transform failed; original capture kept",error=f"{type(e).__name__}: {e}")
                if job.get('autoPipeline'):
                    import auto_media_pipeline
                    auto_media_pipeline.record_failure(jobs.data,job,f'{type(e).__name__}: {e}')
            finally:
                if mode in ("normal","checkpoint") and job.get("transformKind")!="video":
                    with jobs.lock():
                        raw=jobs._read(path)
                        if raw.get("localPhotoClaim")==job.get("localPhotoClaim"):
                            raw["localPhotoClaim"]=None;atomic_json(path/"manifest.json",raw)
                final=jobs.read(key)
                if job.get("checkpointTrain") and (final["status"] not in ACTIVE or final.get("executionBackend")=="rented"):
                    trainer=Jobs(jobs.data)
                    while True:
                        state=trainer.read(job["checkpointTrain"])
                        if state.get("checkpointTest")!=key:break
                        # Run other already-requested tests for this saved boundary
                        # before reloading the trainer, preserving an exact A/B pair.
                        checkpoint=latest_checkpoint(trainer.folder(job["checkpointTrain"]))
                        pending=sorted([x for x in jobs._records() if x["id"]!=key and x["status"] in ACTIVE and not x.get("stopRequested")
                                        and x.get("executionBackend")!="rented" and x.get("checkpointTrain")==job["checkpointTrain"] and checkpoint and x["checkpointTarget"]<=checkpoint[0]],key=lambda x:x["created"])
                        if trainer.resume_after_checkpoint_test(job["checkpointTrain"],key,pending[0]["id"] if pending else None):break
                        time.sleep(.5)

if __name__=="__main__":
    if len(sys.argv)>3 and sys.argv[2]=="finalize-local-dimensions":
        jobs=PhotoJobs(Path(sys.argv[1]))
        for key in sys.argv[3:]:
            j=recover_saved_local_dimensions(jobs,key);print(json.dumps({"id":key,"status":j["status"],"resultId":j.get("resultId")}),flush=True)
    else:worker(Path(sys.argv[1]),sys.argv[2] if len(sys.argv)>2 else "normal")
