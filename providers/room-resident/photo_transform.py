"""Owner-requested MFLUX comparison captures, independent of the ray-trace pipeline."""
from __future__ import annotations
import contextlib
import fcntl
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
import camera_roll as roll
from mflux_jobs import Jobs,ACTIVE,ID,Stopped,atomic_json,check_id,executable,model_snapshot,run_child

class PhotoJobs(Jobs):
    """A separate worker queue; the existing shared model-runtime lease
    serializes actual model-memory use with training and resident inference."""
    def __init__(self,data):
        self.data=Path(data);self.root=self.data/"Gallery"/".mflux-transforms"
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.jobs=self.root/"jobs";self.jobs.mkdir(mode=0o700,exist_ok=True);self.process=None

    def ensure_worker(self):
        if self.process is not None and self.process.poll() is None:return
        with (self.root/"worker.log").open("ab") as log:
            self.process=subprocess.Popen([sys.executable,"-B",str(Path(__file__).resolve()),str(self.data)],
                stdout=log,stderr=subprocess.STDOUT,start_new_session=True)

    def options(self):
        return [dict(id=j["id"],trigger=j.get("trigger",""),label="Trained LoRA "+j["id"][:8])
                for j in Jobs(self.data)._records() if j["kind"]=="train" and j["status"]=="complete"
                and (Jobs(self.data).folder(j["id"])/"adapter.safetensors").is_file()]

    def enrich(self,db,items):
        jobs=self.listing("transform")
        source_jobs={}
        for job in jobs:source_jobs.setdefault(job["sourceCaptureId"],[]).append(job)
        for item in items:
            raw=db.execute("SELECT image IS NOT NULL AND length(image)>0 FROM photos WHERE id=?",(item["id"],)).fetchone()
            item["preRender"]=bool(item["kind"]=="photo" and item.get("variant")!="photorealistic" and raw and raw[0])
            item["transformJobs"]=source_jobs.get(item["id"],[])
        return items

    def queue_photo(self,db,source_id,spec):
        from PIL import Image
        key=check_id(spec.get("requestId"));source_id=check_id(source_id)
        variant=spec.get("variant")
        if variant not in ("raw","rendered"):raise ValueError("Choose raw shutter preview or ray-traced photo")
        lora=spec.get("lora") or None
        if lora:check_id(lora)
        with self.lock():
            path=self.jobs/key
            if path.exists():
                job=self._read(self.folder(key))
                if (job["sourceCaptureId"],job["sourceVariant"],job.get("lora"))!=(source_id,variant,lora):
                    raise ValueError("Transform receipt conflict")
                return job
            for job in self._records():
                if job["status"] in ACTIVE and (job["sourceCaptureId"],job["sourceVariant"],job.get("lora"))==(source_id,variant,lora):return job
            item=roll.items(db,source_id)
            if not item or item["kind"]!="photo":raise ValueError("Choose a camera-roll photo")
            if variant=="raw":
                if item.get("variant")=="photorealistic":raise ValueError("No raw shutter preview for a transformed copy")
                row=db.execute("SELECT image FROM photos WHERE id=?",(source_id,)).fetchone()
                if not row or not row[0]:raise ValueError("Raw shutter preview unavailable")
                original=bytes(row[0])
            else:
                if item["status"]!="ready":raise ValueError("Ray-traced photo is not ready")
                source=roll.path(self.data,item)
                if not source.is_file() or source.is_symlink():raise ValueError("Ray-traced photo unavailable")
                original=source.read_bytes()
            with Image.open(io.BytesIO(original)) as image:
                original_size=image.size;image.verify()
            executable("mflux-generate-z-image-turbo");model_snapshot()
            trigger=""
            if lora:
                trainer=Jobs(self.data);trainer.adapter(lora);trigger=trainer.read(lora).get("trigger","")
            # Both variants of a capture use the same test geometry, model,
            # seed, prompt and strength. Original source bytes stay immutable.
            ratio=item["width"]/item["height"]
            width,height=(576,1024) if ratio<.9 else (1024,576) if ratio>1.1 else (768,768)
            path.mkdir(mode=0o700)
            try:
                (path/"input.jpg").write_bytes(original)
                now=time.time();job=dict(id=key,kind="transform",sourceCaptureId=source_id,sourceVariant=variant,
                    sourceWidth=original_size[0],sourceHeight=original_size[1],lens=item["lens"],
                    width=width,height=height,seed=42,steps=9,strength=.45,totalSteps=5,stepsCompleted=0,
                    model="Z-Image Turbo 4-bit",lora=lora,trigger=trigger,created=now,updated=now,status="queued",
                    stage="Queued for photorealistic conversion",error="",stopRequested=False)
                atomic_json(path/"manifest.json",job)
            except BaseException:
                shutil.rmtree(path);raise
        self.ensure_worker();return job

def render_result(jobs,job):
    key=job["id"];path=jobs.folder(key)
    prompt="Natural photograph of the same scene and visible subjects. Preserve existing clothing, pose, hair, composition and framing. Realistic diffuse lighting, natural colors, photographic detail."
    if job.get("trigger"):prompt=job["trigger"]+", "+prompt
    # Exact cached model path avoids a second default model download.
    args=[executable("mflux-generate-z-image-turbo"),"--model",str(model_snapshot()),"--base-model","z-image-turbo",
          "--quantize","4","--prompt",prompt,"--seed",str(job["seed"]),"--steps",str(job["steps"]),
          "--width",str(job["width"]),"--height",str(job["height"]),"--image",str(path/"input.jpg"),str(job["strength"]),
          "--mlx-cache-limit-gb","2","--no-exif","--output",str(path/"result.png")]
    if job.get("lora"):args.extend(["--lora",str(Jobs(jobs.data).adapter(job["lora"])), "1.0"])
    run_child(jobs,job,args,path)

def publish(jobs,job):
    from PIL import Image
    key=job["id"];path=jobs.folder(key);source=path/"result.png"
    master=roll.gallery(jobs.data)/(key+".jpg");poster=roll.gallery(jobs.data)/(key+".poster.jpg")
    with Image.open(source) as image:
        rgb=image.convert("RGB")
        if rgb.size!=(job["width"],job["height"]):raise ValueError("Unexpected MFLUX output dimensions")
        mp=path/"master.jpg";rgb.save(mp,quality=95)
        rgb.thumbnail((480,854));pp=path/"poster.jpg";rgb.save(pp,quality=90)
    pp.replace(poster);mp.replace(master)
    recipe=dict(kind="photo",lens=job["lens"],frames=1,fps=24,width=job["width"],height=job["height"],
                variant="photorealistic",sourceCaptureId=job["sourceCaptureId"],sourceVariant=job["sourceVariant"],
                model=job["model"],lora=job.get("lora"),seed=job["seed"],steps=job["steps"],strength=job["strength"])
    with contextlib.closing(sqlite3.connect(jobs.data/"room.sqlite",timeout=30)) as db,db:
        # The new post-processed image is an ordinary new camera-roll
        # capture, but never enters the renderer's queued work or replaces
        # the original source / current resident photo pointer.
        db.execute("INSERT OR IGNORE INTO photos(id,image,source) VALUES(?,?,?)",(key,poster.read_bytes(),"mflux"))
        db.execute("INSERT OR IGNORE INTO renders(id,created,recipe,status,completed,phone) VALUES(?,?,?,?,1,0)",
                   (key,job["created"],json.dumps(recipe,separators=(",",":")),"ready"))
    jobs.change(key,status="complete",stage="Photorealistic copy saved as a new camera-roll photo",stepsCompleted=job["totalSteps"],resultId=key)

def worker(data):
    jobs=PhotoJobs(data)
    with (jobs.root/"worker.lock").open("a+") as guard:
        fcntl.flock(guard,fcntl.LOCK_EX)
        while True:
            with jobs.lock():
                queued=sorted([j for j in jobs._records() if j["status"] in ACTIVE],key=lambda j:j["created"])
                job=queued[0] if queued else None
            if not job:return
            key=job["id"];path=jobs.folder(key)
            try:
                if job.get("stopRequested"):raise Stopped()
                if not (path/"result.png").is_file():
                    sys.path.insert(0,str(Path.home()/".local/share/biome-model-runtime"))
                    from model_runtime import ModelRuntime
                    def progress(event):
                        if jobs.read(key).get("stopRequested"):raise Stopped()
                        jobs.change(key,status="waiting",stage="Waiting for existing inference or training and exclusive model memory")
                    progress({})
                    # Actual local cached weights; no remote image service.
                    os.environ["HF_HUB_OFFLINE"]="1"
                    with ModelRuntime().slot("image",progress=progress):
                        if jobs.read(key).get("stopRequested"):raise Stopped()
                        jobs.change(key,status="running",stage="MFLUX converting the selected photo")
                        render_result(jobs,job)
                publish(jobs,job)
            except Stopped:
                jobs.change(key,status="stopped",stage="Transform stopped; original photo kept")
            except Exception as e:
                jobs.change(key,status="failed",stage="Transform failed; original photo kept",error=f"{type(e).__name__}: {e}")

if __name__=="__main__":worker(Path(sys.argv[1]))
