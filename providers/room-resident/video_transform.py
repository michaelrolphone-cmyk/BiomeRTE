"""Owner-requested comparison clips. Never modify recorded sources."""
import base64, contextlib, io, json, os, shutil, sqlite3, struct, subprocess, tempfile, time, zipfile
from pathlib import Path
import camera_roll as roll
import capture_control
import capture_proof
import studio

def options(data,item,db):
    row=db.execute("SELECT recipe FROM renders WHERE id=?",(item["id"],)).fetchone()
    plan=json.loads(row[0]) if row else {}
    # The original renderer supports both captured deltas and the older
    # deterministic shutter recipe (state + clock + fixed frame rate).
    # Reuse the exact recorded recipe in either case, never a poster.
    timeline=plan.get("timeline")
    raw=bool(isinstance(plan.get("state"),dict) and isinstance(plan["state"].get("clock"),(int,float)) and (timeline is None or len(timeline)==item["frames"]))
    archive=roll.control_path(data,item)
    raw=raw and not plan.get('rawDeleted')
    rendered=item['status']=='ready' and not plan.get('renderedDeleted') and roll.path(data,item).is_file()
    rendered_controls=rendered and archive.is_file()
    if rendered_controls:
        try:
            with zipfile.ZipFile(archive) as z:
                m=json.loads(z.read("manifest.json"))
                rendered_controls=all(m.get(k)==item[k] for k in ('width','height','frames','fps'))
        except (OSError,ValueError,KeyError,zipfile.BadZipFile):rendered_controls=False
    return dict(raw=raw,rendered=rendered,rawControls=raw,renderedControls=rendered_controls,frames=item['frames'],fps=item['fps'])

class RawFeed(studio.FrameFeed):
    def full(self):return False
    def do_POST(self):
        s=self.server
        if not self.path.startswith("/frame/"):return super().do_GET()
        import hmac
        if self.headers.get("Host")!="127.0.0.1:"+str(s.server_port) or not hmac.compare_digest(self.headers.get("Authorization",""),"Bearer "+s.key):return self.reply(403)
        if self.path!="/frame/"+str(s.index):return self.reply(409)
        size=int(self.headers.get("Content-Length",-1))
        if size<0 or size>studio.LIMIT:return self.reply(413)
        try:
            raw=self.rfile.read(size)
            if len(raw)!=size:raise ValueError('Incomplete raw scene transfer')
            if s.index>=s.plan["rawStart"]:
                from PIL import Image
                import numpy as np
                if s.plan.get("retainOwnerRay"):
                    ray=None
                    if s.plan.get('retainOwnerRay'):
                        if s.index!=0 or len(raw)<5:raise ValueError('Invalid retained still transfer')
                        n=struct.unpack_from('<I',raw)[0]
                        if n<5 or n>=len(raw)-4:raise ValueError('Incomplete retained still packet')
                        ray,raw=raw[4:4+n],raw[4+n:]
                    d=json.loads(raw);i=s.index-s.plan["rawStart"]
                    if ray is not None:
                        # This is the exact same restored scene and projection as
                        # the raw raster, not a separately reconstructed model.
                        retained=dict(s.plan,rawReplay=False)
                        size=int.from_bytes(ray[:4],'little')
                        if not 0<size<=len(ray)-4:raise ValueError('Invalid owner packet header')
                        proof=json.loads(ray[4:4+size]).get('refinement') or {}
                        if s.plan.get('ownerSourceDigest') and proof.get('canonicalDigest')!=s.plan['ownerSourceDigest']:
                            raise ValueError('Owner canonical source changed')
                        resolved=proof.get('status')=='resolved'
                        name='resolved' if resolved else 'retained'
                        tmp=s.folder/'receiving-retained';stamp=s.folder/(name+'.physical.json')
                        try:
                            with tmp.open('wb') as out:out.write(ray);out.flush();os.fsync(out.fileno())
                            capture_proof.admit(retained,capture_proof.schedule(retained),tmp,0,0,
                                                raster=d['geometry'],retained=not resolved,stamp_path=stamp)
                            tmp.replace(s.folder/(name+'.bin'));studio.fsync_directory(s.folder)
                        finally:tmp.unlink(missing_ok=True)
                else:
                    i=s.index-s.plan["rawStart"]
                    indices=s.plan.get("traceIndices",[])
                    if s.index in indices:
                        # One POST commits both representations at the same shutter.
                        ordinal=indices.index(s.index)
                        size=int.from_bytes(raw[:4],"little")
                        header=int.from_bytes(raw[4:8],"little")
                        if not 0<header<=size-4 or 4+size>=len(raw) or json.loads(raw[8:8+header])["index"]!=ordinal:
                            raise ValueError("Misaligned ray geometry")
                        dest=s.folder/"rays"/f"{ordinal}.bin"
                        temp=dest.with_suffix(".tmp");temp.write_bytes(memoryview(raw)[4:4+size])
                        raw=raw[4+size:]
                    d=json.loads(raw)
                    if s.index in indices:
                        capture_proof.admit(s.plan,s.physical_frames,temp,ordinal,s.index,d.get("geometry"))
                        temp.replace(dest)
                if s.plan.get('preserveOwnerRaster'):
                    if i!=0 or s.plan['frames']!=1:raise ValueError('Owner raster must be a single frozen exposure')
                    target=s.folder/'owner-raster.json'
                    tmp=target.with_suffix('.tmp');tmp.write_bytes(raw);tmp.replace(target)
                    if s.plan.get('ownerSourceDigest'):
                        s.index+=1
                        return self.reply(204)
                w,h=s.plan["width"],s.plan["height"]
                tmp=s.folder/"raster.tmp"
                with Image.open(io.BytesIO(base64.b64decode(d["jpeg"],validate=True))) as im:
                    if im.size!=(w,h):raise ValueError("Raw color dimensions mismatch")
                    im.convert("RGB").save(tmp,format="PNG")
                if s.plan.get('controlData'):
                    with Image.open(io.BytesIO(base64.b64decode(d['depth'],validate=True))) as im:
                        if im.size!=(w,h):raise ValueError('Raw depth dimensions mismatch')
                        a=np.asarray(im.convert('RGB'),dtype=np.uint16)
                        metres=(a[:,:,0]*256+a[:,:,1]).astype(np.float32)/1000
                    doc=d['geometry'];doc['index']=i
                    capture_control.write_frame(s.folder/'controls',i,doc,metres,w,h)
                tmp.replace(s.folder/f"{i:06d}.png")
            s.index+=1
            return self.reply(204)
        except Exception as e:
            (s.folder/"raw-replay-error.log").write_text(str(e))
            s.failed.set()
            return self.reply(500,str(type(e).__name__).encode())

def raw_frames(data,plan,folder,start,count,width,height,stopped,guides=True,*,trace_indices=None,progress=None,preserve_owner_raster=False,retain_owner_ray=False):
    folder.mkdir(exist_ok=True)
    replay=dict(plan,width=width,height=height,controlData="union-v1" if guides else None,rawReplay=True,rawStart=start,rawEnd=start+count)
    # A raw comparison or clip extraction must not pay for the original
    # full-resolution keyframe schedule or alter the accepted drape.
    replay["traceIndices"]=trace_indices if trace_indices is not None else []
    if preserve_owner_raster:replay['preserveOwnerRaster']=True
    if retain_owner_ray:
        if not preserve_owner_raster or start!=0 or count!=1 or not capture_proof.retained_allowed(plan):
            raise ValueError('Retained ray is only for an exact owner still')
        replay.update(retainOwnerRay=True,traceIndices=[0])
    chrome=studio.command("chromium",[os.getenv("CHROME"),studio.CHROME,shutil.which("google-chrome")])
    models=studio.capture_models(Path(data)/"models",plan.get("portraitDigest"))
    with studio.feed(folder,replay,models,handler=RawFeed,data=data) as channel, tempfile.TemporaryDirectory(dir=folder,ignore_cleanup_errors=True) as profile, (folder/"raw-replay.log").open("ab") as log:
        cmd=[chrome,"--headless=new","--enable-logging=stderr","--no-first-run","--disable-extensions","--no-default-browser-check","--disable-sync","--disable-background-networking","--disable-background-timer-throttling","--disable-renderer-backgrounding","--enable-unsafe-swiftshader","--user-data-dir="+profile,f"http://127.0.0.1:{channel.server_port}/#"+channel.key]
        with studio.child(cmd,log) as browser:
            last=0
            while channel.index<start+count:
                if stopped():raise RuntimeError("Clip stopped")
                if channel.failed.is_set() or browser.poll() is not None:raise ValueError("Recorded scene replay failed; see raw replay log")
                if progress and channel.index>last:
                    last=channel.index
                    if progress(last):raise studio.Interrupted()
                time.sleep(.2)
    if trace_indices is not None:return  # Studio bundles verified ray PNGs alongside the controls.
    return capture_control.bundle(folder/'controls',dict(width=width,height=height,frames=count,fps=plan['fps'],depthSource='Raster camera true depth'),folder/'controls.zip') if guides else None

def prepare(jobs,job):
    path=jobs.folder(job["id"]);folder=path/"source";folder.mkdir(exist_ok=True)
    start,count=job["startFrame"],job["frames"]
    if (folder/"prepared.json").exists():return
    plan=json.loads((path/"recording.json").read_text())
    if job.get("rayTraceFirst"):
        import remote_cycles
        from mflux_jobs import Stopped
        def check():
            if jobs.read(job["id"]).get("stopRequested"):raise Stopped()
        remote_cycles.prepare_packets(jobs.data,plan,job,path,check,lambda n:jobs.change(job["id"],stage=f"Reconstructing scene packets {n}/{job['frames']}"))
        quality=dict(quality=job["rayQuality"],samples=job["raySamples"]) if job.get("videoBackend")=="local" else {}
        receipt=remote_cycles.render_local(jobs.data,path,check,lambda n:jobs.change(job["id"],stage=f"Mac ray pass {n}/{job['frames']}"),**quality)
        jobs.change(job["id"],rayBackend="local",rayReceipt=receipt["render"])
        return
    if job["sourceVariant"]=="raw":
        archive=raw_frames(jobs.data,plan,folder,start,count,job["width"],job["height"],lambda:jobs.read(job['id']).get('stopRequested'),guides=job.get('useControls',True))
        index=0
    else:
        archive=path/"original.controls.zip";index=start
        cmd=[studio.command("ffmpeg"),"-nostdin","-v","error","-y","-i",str(path/"original.mp4"),"-vf",f"select=between(n\\,{start}\\,{start+count-1})","-fps_mode","vfr","-start_number","0",str(folder/"%06d.png")]
        subprocess.run(cmd,check=True,capture_output=True)
    from PIL import Image
    if not job.get('useControls',True):
        for i in range(count):
            with Image.open(folder/f'{i:06d}.png') as im:im.verify()
        (folder/'prepared.json').write_text(json.dumps(dict(frames=count,startFrame=start)))
        return
    with zipfile.ZipFile(archive) as z:
        meta=json.loads(z.read("manifest.json"))
        if meta["frames"]<index+count:raise ValueError("Control archive does not cover requested clip")
        for i in range(count):
            if jobs.read(job["id"]).get("stopRequested"):raise RuntimeError("Clip stopped")
            with Image.open(folder/f"{i:06d}.png") as im: im.verify()
            src=index+i
            pose=json.loads(z.read(f"pose/{src:06d}.json"))
            if (pose["frame"],pose["width"],pose["height"])!=(src,meta["width"],meta["height"]):raise ValueError("Pose frame identity mismatch")
            for kind in ("depth","pose"):
                content=z.read(f"{kind}/{src:06d}.png")
                with Image.open(io.BytesIO(content)) as im:
                    if im.size!=(meta["width"],meta["height"]):raise ValueError("Unaligned control frame")
                    im.verify()
                (folder/f"{i:06d}.{kind}.png").write_bytes(content)
    (folder/"prepared.json").write_text(json.dumps(dict(frames=count,startFrame=start)))

def transform(jobs,job,adapter):
    from mflux_jobs import executable,model_snapshot,run_child
    path=jobs.folder(job["id"])
    prepare(jobs,job)
    if job.get("productionVideo"):
        from production_video import reuse_seed_for_fallback
        reuse_seed_for_fallback(jobs,job,adapter)
    python=Path(executable("mflux-generate-z-image-turbo")).resolve().parent/"python"
    model_path=model_snapshot()
    import hf_loras,inference_provenance as provenance
    provenance.capture_local_execution(path,job,model_path,hf_loras.layers(path,job,adapter),python,
        guidance=0. if job.get("useControls") else None,scheduler="linear" if job.get("useControls") else None,seed_policy="Same configured seed for every frame")
    args=[str(python),str(Path(__file__).with_name("mflux_video_transform.py")),str(path),str(model_path)]
    if adapter:args.append(str(adapter))
    run_child(jobs,job,args,path,yield_for_vision=True)
    result=path/"generated"
    if job["frames"]==1:raise ValueError("Video clip needs at least two frames")
    master,poster=studio.encode(result,dict(frames=job["frames"],fps=job["fps"],width=job["width"],height=job["height"]))
    return master,poster

def publish(jobs,job):
    path=jobs.folder(job["id"]);key=job["id"]
    master=roll.gallery(jobs.data)/(key+".mp4");poster=roll.gallery(jobs.data)/(key+".poster.jpg")
    for src,dest in ((path/"generated/movie.mp4",master),(path/"generated/poster.jpg",poster)):
        if not dest.exists():
            tmp=dest.with_suffix(dest.suffix+".tmp");shutil.copyfile(src,tmp);tmp.replace(dest)
    native=job.get("actualVideoBackend")=="rented-wan"
    recipe=dict(kind="video",lens=job["lens"],frames=job["frames"],fps=job["fps"],width=job["width"],height=job["height"],variant="photorealistic",sourceCaptureId=job["sourceCaptureId"],sourceVariant=job["sourceVariant"],sourceFrameStart=job["startFrame"],model=job["model"],lora=None if native else job.get("lora"),importedLoras=[] if native else job.get("importedLoras",[]),trainedAdapterWeight=0 if native else job.get("trainedAdapterWeight",1.),adapterStack=[] if native else job.get("adapterStack"),triggerPrefix="" if native else job.get("triggerPrefix",job.get("trigger","") if job.get("includeTrigger",True) else ""),pipelineFinal=bool(job.get("autoPipeline")),controlsUsed=['depth','pose'] if not native and job.get('useControls',True) else [],generationPrompt=(job["promptText"]+(", "+job["sceneDescription"] if job.get("sceneDescription") else "")) if native else job["prompt"],sceneDescription=job.get("sceneDescription"),checkpointTrain=None if native else job.get("checkpointTrain"),checkpointSteps=None if native else job.get("checkpointSteps"),seed=job["seed"],temporalStrength=job["temporalStrength"],videoBackend=job.get("videoBackend","local"),actualVideoBackend=job.get("actualVideoBackend","local"),remoteFailure=job.get("remoteFailure"),remoteDurationSeconds=job.get("remoteDurationSeconds"),remoteLeaseSeconds=job.get("remoteLeaseSeconds"),remoteComputeCostEstimate=job.get("remoteComputeCostEstimate"),remoteLeaseReleased=job.get("remoteLeaseReleased"),rayBackend=job.get("rayBackend"),rayReceipt=job.get("rayReceipt"),raySourceJob=job.get("raySourceJob"),referenceReceipt=job.get("referenceReceipt") if native else None,referenceInferenceVerified=bool(job.get("referenceInferenceVerified")) if native else False,referenceMotion=job.get("referenceMotion") if native else None,anchorInferenceVerified=bool(job.get("anchorInferenceVerified")) if native else False)
    if native and job.get("productionVideo"):
        recipe.update(controlsUsed=["depth"],appearanceSeedReceipt=job["referenceReceipt"],productionVideo=True,
                      appearanceAdapterStack=job.get("adapterStack"),appearancePrimaryModel=job.get("lora"),
                      appearanceTriggerPrefix=job.get("triggerPrefix",job.get("trigger","") if job.get("includeTrigger",True) else ""),
                      appearanceGenerationPrompt=job.get("prompt"),
                      appearanceCheckpointTrain=job.get("checkpointTrain"),appearanceCheckpointSteps=job.get("checkpointSteps"))
        if job.get("appearanceKeyframes"):
            recipe.update(appearanceKeyframes=True,keyframeReceipt=job["keyframeReceipt"],keyframeInferenceVerified=job.get("keyframeInferenceVerified",False))
            recipe.update({k:job[k] for k in ("wanWindowPolicy","rayKeyframes","wanMemoryMode","wanOomFallback") if k in job})
    import inference_provenance as provenance
    recorded_job=job
    with contextlib.suppress(OSError,ValueError,KeyError,TypeError):recorded_job=jobs.read(key) or job
    recipe["inferenceProvenance"]=provenance.freeze(jobs.data,key,recipe,recorded_job)
    with contextlib.closing(sqlite3.connect(jobs.data/"room.sqlite",timeout=30)) as db,db:
        db.execute("INSERT OR IGNORE INTO photos(id,image,source) VALUES(?,?,?)",(key,poster.read_bytes(),"mflux"))
        db.execute("INSERT OR IGNORE INTO renders(id,created,recipe,status,completed,phone) VALUES(?,?,?,?,?,0)",(key,job["created"],json.dumps(recipe),"ready",job["frames"]))
    jobs.change(key,status="complete",stage="Photorealistic clip saved as a new camera-roll video",stepsCompleted=job["frames"],resultId=key)
