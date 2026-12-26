"""Owner-queued rental video comparison with verified, incremental output custody."""
import hashlib,json,os,re,shlex,subprocess,tarfile,tempfile,time
from pathlib import Path
from mflux_jobs import Stopped,Jobs,atomic_json
import vast_compute as vast
import video_transform

BACKENDS=("local","rented-cuda","rented-wan")
CUDA_MODEL="Z-Image Turbo 4-bit (CUDA)"
WAN_MODEL="Wan 2.1 1.3B native video-to-video"
WAN_REFERENCE_MODEL="Wan VACE 1.3B (LoRA reference + RGB video)"

def backend(value):
    if value not in BACKENDS:raise ValueError("Choose a video test backend")
    return value

def adapter_path(jobs,job):
    if job.get("checkpointTrain"):return jobs.folder(job["id"])/"checkpoint-adapter.safetensors"
    if job.get("productionVideo") and (jobs.folder(job["id"])/"production-primary.safetensors").is_file():
        return jobs.folder(job["id"])/"production-primary.safetensors"
    if job.get("lora"):return Jobs(jobs.data).adapter(job["lora"])
    return None

def same_frozen_recording(first,second):
    # Queue receipts are mutable orchestration metadata, not scene inputs.
    # Compare every other value, including the complete timeline, geometry,
    # render settings, controls and portrait identity.
    def frozen(path):
        record=json.loads(path.read_text())
        for key in ("autoPipelineJob","autoPipelineQueued","autoPipelineError"):
            record.pop(key,None)
        return record
    return frozen(first)==frozen(second)

def pin_reference(jobs,job,path):
    """Bind an already-produced reference to the exact frozen recording."""
    from PIL import Image
    ref=jobs.read(job["referenceJob"])
    previous=jobs.folder(ref["id"])
    frame=job["referenceFrame"]-ref.get("startFrame",0)
    if (ref.get("transformKind")!="video" or ref.get("sourceCaptureId")!=job["sourceCaptureId"]
            or ref.get("fps")!=job["fps"] or not 0<=frame<ref["frames"]
            or not same_frozen_recording(previous/"recording.json",path/"recording.json")):
        raise ValueError("Reference frame does not belong to this frozen recording")
    original=previous/"generated"/f"{frame:06d}.png"
    if not original.is_file():raise ValueError("Requested generated reference frame is not available yet")
    with Image.open(original) as im:
        if im.size!=(ref["width"],ref["height"]):raise ValueError("Reference frame dimensions differ from its job")
        im.verify()
    dest=path/"reference.png";os.link(original,dest)
    receipt=dict(jobId=ref["id"],sourceFrame=job["referenceFrame"],sourceCaptureId=ref["sourceCaptureId"],
                 sha256=hashlib.sha256(dest.read_bytes()).hexdigest(),resolution=[ref["width"],ref["height"]],
                 model=ref.get("model"),lora=ref.get("lora"),checkpointTrain=ref.get("checkpointTrain"),checkpointSteps=ref.get("checkpointSteps"))
    return ref,receipt

def prepare_reference_motion(jobs,job,check):
    """Use renderer-owned, aligned control data without reconstructing lighting or encoding CGI RGB."""
    import zipfile,io
    from PIL import Image
    from native_video_test import CONTINUITY_WINDOW_POLICY,verified_motion,motion_digest,validate_ray_keyframes
    path=jobs.folder(job["id"]);folder=path/"motion-source";folder.mkdir(exist_ok=True)
    archive=path/"original.controls.zip";kind=job["referenceMotion"]
    if kind not in ("depth","pose") or not archive.is_file():raise ValueError("Saved motion control archive unavailable")
    if job.get("motionReceipt"):
        verified_motion(path,job,source=folder)
        return job
    rows=[];start=job["startFrame"];end=start+job["frames"];resolution=[job["sourceWidth"],job["sourceHeight"]]
    with zipfile.ZipFile(archive) as z:
        meta=json.loads(z.read("manifest.json"))
        if job.get("wanWindowPolicy")==CONTINUITY_WINDOW_POLICY:
            indices=validate_ray_keyframes(job["frames"],CONTINUITY_WINDOW_POLICY,job.get("rayKeyframes"))
            if (start!=0 or meta.get("frames")!=end or meta.get("sourceCaptureId")!=job["sourceCaptureId"]
                    or meta.get("wanWindowPolicy")!=CONTINUITY_WINDOW_POLICY
                    or [v.get("index") for v in meta.get("rayKeyframes",[])]!=indices):
                raise ValueError("Saved depth does not match the frozen Wan keyframe timeline")
        if meta.get("frames",0)<end or [meta.get("width"),meta.get("height")]!=resolution or meta.get("fps",job["fps"])!=job["fps"]:
            raise ValueError("Saved motion control dimensions or timeline do not match the recording")
        for i in range(start,end):
            check()
            pose=json.loads(z.read(f"pose/{i:06d}.json"))
            if (pose["frame"],pose["width"],pose["height"])!=(i,*resolution):raise ValueError("Saved motion control is not aligned with its source frame")
            content=z.read(f"{kind}/{i:06d}.png")
            with Image.open(io.BytesIO(content)) as im:
                if list(im.size)!=resolution:raise ValueError("Saved motion frame has unexpected dimensions")
                im.verify()
            digest=hashlib.sha256(content).hexdigest();index=i-start
            dest=folder/f"{index:06d}.png"
            if dest.exists():
                if hashlib.sha256(dest.read_bytes()).hexdigest()!=digest:raise ValueError("Saved motion frame differs from verified archive")
            else:
                temp=dest.with_suffix(".tmp");temp.write_bytes(content);temp.replace(dest)
            rows.append(dict(index=index,sourceFrame=i,sha256=digest))
    receipt=dict(kind=kind,sourceCaptureId=job["sourceCaptureId"],startFrame=start,frames=rows,resolution=resolution,fps=job["fps"])
    if job.get("wanWindowPolicy")==CONTINUITY_WINDOW_POLICY:
        receipt.update(wanWindowPolicy=CONTINUITY_WINDOW_POLICY,rayKeyframes=list(indices))
    receipt["digest"]=motion_digest(receipt)
    verified_motion(path,dict(job,motionReceipt=receipt),source=folder)
    atomic_json(folder/"prepared.json",receipt)
    return jobs.change(job["id"],motionReceipt=receipt,stage=f"Verified {len(rows)} saved {kind} motion frames and appearance anchor")

def build_bundle(path,job,adapter,archive,check):
    path=Path(path);archive=Path(archive);src=path/("motion-source" if job.get("referenceMotion") else "source")
    # Fixed manifest projection: no private account information or training dataset.
    fields=("id","videoBackend","frames","width","height","fps","seed","steps","strength","prompt","promptText",
            "sceneDescription","useControls","depthStrength","poseStrength","temporalStrength","trainedAdapterWeight","rayTraceFirst","rayQuality","raySamples","rayWidth","rayHeight","referenceReceipt","referenceMotion","motionReceipt","startFrame","sourceCaptureId","productionVideo","appearanceKeyframes","keyframeReceipt","wanWindowPolicy","rayKeyframes")
    manifest={k:job[k] for k in fields if k in job}
    is_cuda=job["videoBackend"]=="rented-cuda"
    manifest["importedLoras"]=[{k:v[k] for k in ("id","scale")} for v in job.get("importedLoras",[])] if is_cuda else []
    if is_cuda and job.get("adapterStack") is not None:
        manifest["adapterStack"]=[{k:v[k] for k in ("kind","scale","id","file") if k in v} for v in job["adapterStack"]]
    if job.get("raySourceJob"):manifest["rayTraceFirst"]=False
    entries=[]
    from native_video_test import CONTINUITY_WINDOW_POLICY,verified_motion
    if job.get("referenceMotion") or job.get("wanWindowPolicy")==CONTINUITY_WINDOW_POLICY:
        verified_motion(path,job,source=src)
    if job.get("rayTraceFirst") and not job.get("raySourceJob"):
        import remote_cycles
        entries.extend(remote_cycles.bundle_entries(path))
        entries.extend(remote_cycles.partial_bundle_entries(path,job))
    else:
        for i in range(job["frames"]):
            entries.append((src/f"{i:06d}.png",f"source/{i:06d}.png"))
            if is_cuda and job.get("useControls"):
                for name in ("depth","pose"):
                    entries.append((src/f"{i:06d}.{name}.png",f"source/{i:06d}.{name}.png"))
    if job.get("referenceReceipt"):
        from native_video_test import verified_reference
        if is_cuda:raise ValueError("Native Wan reference cannot be supplied to CUDA Z-Image")
        entries.append((verified_reference(path,job),"reference.png"))
    if job.get("appearanceKeyframes"):
        from native_video_test import verified_keyframes
        if is_cuda:raise ValueError("Native Wan keyframes cannot be supplied to CUDA Z-Image")
        for i,file in verified_keyframes(path,job).items():
            if file!=path/"reference.png":entries.append((file,f"keyframes/{i:06d}.png"))
    if is_cuda:
        # Restored CUDA outputs seed the same temporal continuation.
        count=min(valid_frames(path/"generated",job),int(job.get("remoteFramesCompleted",0)))
        entries.extend((path/"generated"/f"{i:06d}.png",f"generated/{i:06d}.png") for i in range(count))
        if adapter:entries.append((Path(adapter),"primary.safetensors"))
        for v in manifest.get("adapterStack",[]):
            if v["kind"]=="trained":
                name=v["file"]
                if not re.fullmatch(r"\d+\.safetensors",name):raise ValueError("Invalid queued trained adapter filename")
                entries.append((path/"trained-loras"/name,"trained-loras/"+name))
        for v in manifest["importedLoras"]:
            from mflux_jobs import check_id
            name=check_id(v["id"])+".safetensors";entries.append((path/"imported-loras"/name,"imported-loras/"+name))
    for name in ("mflux_video_transform.py","mflux_control_transform.py","hf_loras.py","mflux_jobs.py","native_video_test.py","vast_video_bootstrap.sh"):
        entries.append((Path(__file__).with_name(name),"bootstrap.sh" if name=="vast_video_bootstrap.sh" else name))
    with tempfile.TemporaryDirectory(dir=path) as tmp:
        meta=Path(tmp)/"manifest.json";atomic_json(meta,manifest)
        with tarfile.open(archive,"w") as tar:
            for f,name in [(meta,"manifest.json"),*entries]:
                check()
                if not f.is_file():raise ValueError("Missing exact video input: "+name)
                tar.add(f,arcname=name,recursive=False)
    with archive.open("rb") as stream:digest=hashlib.file_digest(stream,"sha256").hexdigest()
    return len(entries),archive.stat().st_size,digest

def verify_reference_proof(path,job,proof):
    from native_video_test import REFERENCE_MODEL,REFERENCE_REVISION,clip_windows
    windows=verified_reference_windows(job,proof)
    rows=proof.get("windows",[])
    if job.get("referenceMotion"):
        if (proof.get("motionMode")!=job["referenceMotion"] or proof.get("motionReceiptDigest")!=job["motionReceipt"]["digest"]):
            raise ValueError("The inferred motion input did not match the pinned control sequence")
        if job.get("appearanceKeyframes"):
            from native_video_test import verified_keyframe_proof
            verified_keyframe_proof(path,job,proof,generated=path/"native-remote-frames")
        else:
            reference_index=job["referenceReceipt"]["sourceFrame"]-job["startFrame"]
            last_pixels=None
            for row,(a,b,skip,n) in zip(rows,windows):
                expected=0 if job.get("productionVideo") and a>0 else reference_index-a if a<=reference_index<b else None
                expected_pixels=last_pixels if job.get("productionVideo") and a>0 else row.get("referencePixelsSha256")
                if (row.get("anchorIndex")!=expected or not row.get("otherMasksWhite") or
                    (expected is not None and (row.get("anchorMask")!=[0,0] or
                     row.get("anchorPixelsSha256")!=expected_pixels or not row.get("anchorPixelsSha256")))):
                    raise ValueError("The actual Wan call did not apply the requested appearance keyframe mask")
                last_pixels=row.get("lastPixelsSha256")
                if job.get("productionVideo") and not last_pixels:raise ValueError("Missing native overlap receipt")
    return True


class FinalizationError(RuntimeError):
    """Remote output is durable; a local encode error never triggers rerental."""


def saved_remote_output(path,job,row):
    """Validate complete, released rental output before any new compute."""
    if job.get("remoteFramesCompleted")!=job["frames"]:return False
    engine=backend(job["videoBackend"])
    if not row or row.get("state")!="released" or not row.get("id") or job.get("actualVideoBackend")!=engine:
        raise ValueError("Complete remote frames require a reconciled matching rental receipt")
    if engine=="rented-wan":
        native=path/"native-remote-frames"
        if valid_frames(native,job)!=job["frames"]:raise ValueError("Incomplete saved native output")
        if job.get("referenceReceipt"):
            if not job.get("referenceInferenceVerified"):raise ValueError("Missing verified reference inference")
            verify_reference_proof(path,job,json.loads((path/"reference-inference-receipt.json").read_text()))
        import filecmp
        for i in range(job["frames"]):
            target=path/"generated"/f"{i:06d}.png";source=native/target.name
            if target.exists() and not (os.path.samefile(source,target) or filecmp.cmp(source,target,shallow=False)):
                raise ValueError("Saved native and generated output differ")
    elif valid_frames(path/"generated",job)!=job["frames"]:
        raise ValueError("Incomplete saved remote CUDA frames")
    return True


def finalize_saved_remote(jobs,job):
    """Encode verified frames on the Mac; never rent, transfer, or infer."""
    path=jobs.folder(job["id"]);row=vast.Lease(vast.Settings(jobs.data),path).read()
    if not saved_remote_output(path,job,row):raise ValueError("No complete saved remote output")
    jobs.change(job["id"],status="running",stage="Finalizing verified remote frames on Mac")
    if job["actualVideoBackend"]=="rented-wan":
        generated=path/"generated";generated.mkdir(exist_ok=True)
        for i in range(job["frames"]):
            target=generated/f"{i:06d}.png"
            if not target.exists():os.link(path/"native-remote-frames"/target.name,target)
    if valid_frames(path/"generated",job)!=job["frames"]:raise ValueError("Incomplete saved generated frames")
    import studio
    studio.encode(path/"generated",dict(frames=job["frames"],fps=job["fps"],width=job["width"],height=job["height"]))


def valid_frames(path,job):
    from PIL import Image
    count=0
    for i in range(job["frames"]):
        file=Path(path)/f"{i:06d}.png"
        if not file.is_file():break
        with Image.open(file) as im:
            if im.size!=(job["width"],job["height"]):raise ValueError("Remote frame dimensions differ")
            im.verify()
        count+=1
    return count

def receive_batch(ssh,remote,folder,start,end,job,lease,check,directory="generated"):
    from PIL import Image
    names=[f"{i:06d}.png" for i in range(start,end)]
    if not names:return
    folder.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        tmp=Path(tmp);command="cd "+shlex.quote(remote+"/"+directory)+" && tar -cf - "+" ".join(names)
        archive=tmp/"frames.tar"
        with archive.open("wb") as out:
            child=subprocess.Popen(ssh+[command],stdout=out,stderr=subprocess.DEVNULL)
            try:
                while child.poll() is None:
                    check()
                    if lease.stop.wait(.5):raise vast.CloudUnavailable("Rental ended during output transfer")
                if child.returncode:raise vast.CloudUnavailable("Remote frame transfer interrupted")
            finally:
                if child.poll() is None:child.terminate();child.wait()
        with tarfile.open(archive) as tar:
            members=tar.getmembers()
            if [m.name for m in members]!=names or any(not m.isfile() for m in members):
                raise ValueError("Unexpected frame archive contents")
            for m in members:
                dest=tmp/m.name;dest.write_bytes(tar.extractfile(m).read())
                with Image.open(dest) as im:
                    if im.size!=(job["width"],job["height"]):raise ValueError("Remote frame dimensions differ")
                    im.verify()
                dest.replace(folder/m.name)

def receive_ray_source(ssh,remote,path,job,lease,check):
    """Recover the whole verified ray pass before starting ML conversion."""
    from PIL import Image
    import remote_cycles
    path=Path(path);source=path/"source";source.mkdir(exist_ok=True)
    receipt=json.loads(vast.run_ssh(ssh,"cat "+remote+"/ray-receipt.json"))
    profile=receipt["render"]
    if profile["device"]!="CUDA" or profile["resolution"]!=[job["rayWidth"],job["rayHeight"]] or profile["samples"]!=job["raySamples"]:
        raise ValueError("Rented ray pass differs from the requested quality")
    frozen=remote_cycles.validate_packets(path/"ray-packets")
    if receipt["planDigest"]!=frozen["planDigest"] or receipt["recordingDigest"]!=frozen["recordingDigest"] or len(receipt["frames"])!=job["frames"]:
        raise ValueError("Rented ray result is not from the frozen capture")
    files=[]
    for i,frame in enumerate(receipt["frames"]):
        if frame["index"]!=i:raise ValueError("Rented ray frame order differs")
        files.append((f"{i:06d}.png",frame["sha256"]))
        if job.get("useControls"):
            files.extend([(f"{i:06d}.depth.png",frame["depthSha256"]),(f"{i:06d}.pose.png",frame["poseSha256"])])
    # The ray worker returns atomic PNGs as they are completed. Reuse
    # previously received exact bytes rather than transfer them twice.
    for name,h in files:
        if name.count(".")!=1:continue
        partial=path/"ray-partial"/f"{int(name.split('.')[0])+job['startFrame']:06d}.png"
        dest=source/name
        if partial.is_file() and remote_cycles.digest(partial)==h and not dest.exists():os.link(partial,dest)
    for start in range(0,len(files),12):
        pending=[(n,h) for n,h in files[start:start+12] if not (source/n).is_file() or remote_cycles.digest(source/n)!=h]
        if not pending:continue
        names=[n for n,h in pending];check()
        with tempfile.TemporaryDirectory(dir=source) as tmp:
            tmp=Path(tmp);archive=tmp/"ray-source.tar";cmd="cd "+shlex.quote(remote+"/source")+" && tar -cf - "+" ".join(names)
            with archive.open("wb") as out:
                child=subprocess.Popen(ssh+[cmd],stdout=out,stderr=subprocess.DEVNULL)
                try:
                    while child.poll() is None:
                        check()
                        if lease.stop.wait(.5):raise vast.CloudUnavailable("Rental ended during ray transfer")
                    if child.returncode:raise vast.CloudUnavailable("Rented ray source transfer interrupted")
                finally:
                    if child.poll() is None:child.terminate();child.wait()
            with tarfile.open(archive) as tar:
                members=tar.getmembers()
                if [m.name for m in members]!=names or any(not m.isfile() for m in members):raise ValueError("Unexpected ray source archive members")
                hashes=dict(pending)
                for m in members:
                    dest=tmp/m.name
                    with dest.open("wb") as f:
                        import shutil
                        shutil.copyfileobj(tar.extractfile(m),f)
                    if remote_cycles.digest(dest)!=hashes[m.name]:raise ValueError("Rented ray source checksum failed")
                    with Image.open(dest) as im:
                        if im.size!=(job["rayWidth"],job["rayHeight"]):raise ValueError("Rented ray image dimensions differ")
                        im.verify()
                    dest.replace(source/m.name)
    atomic_json(path/"ray-receipt.json",receipt)
    atomic_json(source/"prepared.json",dict(frames=job["frames"],startFrame=job["startFrame"],rayTraceFirst=True))
    return receipt

def detach_native_output(path,job):
    if job.get("videoBackend")!="rented-wan":return
    path=Path(path)
    for i in range(job["frames"]):
        name=f"{i:06d}.png";original=path/"native-remote-frames"/name;linked=path/"generated"/name
        if original.is_file() and linked.is_file() and os.path.samefile(original,linked):linked.unlink()

def reuse_ray_source(jobs,job):
    """Reuse only exact verified ray receipts from the same frozen recording."""
    import remote_cycles
    path=jobs.folder(job["id"]);own=path/"source";own.mkdir(exist_ok=True)
    fields=("sourceCaptureId","sourceVariant","startFrame","frames","rayTraceFirst","rayWidth","rayHeight","raySamples","rayQuality","useControls")
    for old in jobs._records():
        if old["id"]==job["id"] or any(old.get(k)!=job.get(k) for k in fields):continue
        previous=jobs.folder(old["id"])
        if not (previous/"ray-receipt.json").is_file() or not (previous/"source/prepared.json").is_file():continue
        if not same_frozen_recording(previous/"recording.json",path/"recording.json"):continue
        receipt=json.loads((previous/"ray-receipt.json").read_text());profile=receipt.get("render",{})
        if profile.get("device")!="CUDA" or profile.get("samples")!=job["raySamples"] or profile.get("resolution")!=[job["rayWidth"],job["rayHeight"]] or len(receipt.get("frames",[]))!=job["frames"]:continue
        files=[]
        for i,row in enumerate(receipt["frames"]):
            if row.get("index")!=i:raise ValueError("Invalid prior ray receipt")
            files.append((f"{i:06d}.png",row["sha256"]))
            if job.get("useControls"):files.extend([(f"{i:06d}.depth.png",row["depthSha256"]),(f"{i:06d}.pose.png",row["poseSha256"])])
        if not all((previous/"source"/name).is_file() and remote_cycles.digest(previous/"source"/name)==h for name,h in files):continue
        for name,h in files:
            source=previous/"source"/name;dest=own/name
            if dest.exists():
                if remote_cycles.digest(dest)!=h:raise ValueError("Existing comparison source differs")
            else:os.link(source,dest)
        atomic_json(path/"ray-receipt.json",receipt)
        atomic_json(own/"prepared.json",dict(frames=job["frames"],startFrame=job["startFrame"],rayTraceFirst=True))
        patch=dict(raySourceJob=old["id"],rayBackend="reused-rented",rayReceipt=profile,stage="Reusing the exact verified rented ray pass")
        if old.get("scenePrompt")==job.get("scenePrompt") and old.get("sceneDescription"):
            from photo_transform import effective_prompt
            description=old["sceneDescription"];base=job.get("promptText","")
            patch.update(sceneDescription=description,prompt=effective_prompt(base+("\n\n" if base else "")+description,job.get("trigger",""),job.get("includeTrigger",True)))
        return jobs.change(job["id"],**patch)
    return job

def verified_reference_windows(job,proof):
    """Recreate the schedule locally before accepting the remote inference proof."""
    from native_video_test import CONTINUITY_WINDOW_POLICY,REFERENCE_MODEL,REFERENCE_REVISION,STEPS,GUIDANCE_SCALE,CONDITIONING_SCALE,clip_windows
    policy=job.get("wanWindowPolicy")
    windows=list(clip_windows(job["frames"],policy))
    rows=proof.get("windows",[])
    if (proof.get("referenceSha256")!=job["referenceReceipt"]["sha256"] or proof.get("model")!=REFERENCE_MODEL
        or proof.get("revision")!=REFERENCE_REVISION or proof.get("sourceFrames")!=job["frames"]
        or proof.get("wanWindowPolicy")!=policy or len(rows)!=len(windows)):
        raise ValueError("Wan reference conditioning receipt did not match the requested video")
    for row,(a,b,skip,n) in zip(rows,windows):
        actual=(row.get("start"),row.get("end"),row.get("conditioningFrames"),row.get("referenceImages"),row.get("masks"))
        if (actual!=(a,b,n,1,n) or row.get("outputFrames",0)<b-a
                or policy==CONTINUITY_WINDOW_POLICY and row.get("skip")!=skip):
            raise ValueError("Wan reference conditioning receipt did not match the requested video")
    if policy is not None:
        if (proof.get("numInferenceSteps"),proof.get("guidanceScale"),proof.get("conditioningScale"))!=(STEPS,GUIDANCE_SCALE,CONDITIONING_SCALE):
            raise ValueError("Wan inference settings differ from the requested video")
    return windows

def execute(jobs,job):
    """Return only after the complete movie is encoded; caller falls back locally on failure."""
    path=jobs.folder(job["id"]);key=job["id"];settings=vast.Settings(jobs.data)
    engine=backend(job["videoBackend"]);native=engine=="rented-wan"
    output=path/("native-remote-frames" if native else "generated");output.mkdir(exist_ok=True)
    lease=vast.Lease(settings,path);remote="/workspace/room-video/"+key
    start=time.time()
    def check():
        if jobs.read(key).get("stopRequested"):raise Stopped()
        if lease.stop.is_set():raise vast.CloudUnavailable("Rental ended or budget guard stopped")
        if vast.shared_stop_fact(settings):raise vast.CloudUnavailable("Shared $1 rental budget stop recorded")
    try:
        check()
        if job.get("productionVideo"):
            from production_video import prepare,caption_priority
            if not job.get("referenceReceipt") and caption_priority(jobs,job):return False
            job=prepare_reference_motion(jobs,job,check)
            job=prepare(jobs,job,check,adapter_path(jobs,job))
            if job is None:return False
        elif job.get("referenceMotion"):
            job=prepare_reference_motion(jobs,job,check)
        elif job.get("rayTraceFirst"):
            job=reuse_ray_source(jobs,job)
        if job.get("referenceMotion"):
            pass # The dedicated saved control bundle is prepared above.
        elif job.get("rayTraceFirst") and not job.get("raySourceJob"):
            import remote_cycles
            recording=json.loads((path/"recording.json").read_text())
            remote_cycles.prepare_packets(jobs.data,recording,job,path,check,lambda n:jobs.change(key,stage=f"Reconstructing frozen scene {n}/{job['frames']} packets"))
        else:
            video_transform.prepare(jobs,job)
            if job.get("raySourceJob"):
                from photo_transform import prepare_scene_description,SceneDescriptionUnavailable
                try:job=prepare_scene_description(jobs,job,priority=True)
                except SceneDescriptionUnavailable as exc:
                    jobs.change(key,status="waiting",localVisionFailure=str(exc),stage="Verified ray pass saved; local vision unavailable; no rental active")
                    # No paid rental is acquired until the local request actually succeeds.
                    check();time.sleep(2);return False
                jobs.change(key,localVisionFailure=None)
        with tempfile.TemporaryDirectory(dir=path) as tmp:
            archive=Path(tmp)/"video.tar"
            count,total,digest=build_bundle(path,job,adapter_path(jobs,job),archive,check)
            # Actual bundle size plus conservative model and returned image byte estimate.
            model_bytes=20e9 if native or job.get("useControls") else 8e9
            output_bytes=job["frames"]*job["width"]*job["height"]*3
            if job.get("rayTraceFirst") and not job.get("raySourceJob"):
                model_bytes+=remote_cycles.BLENDER_BYTES
                output_bytes+=job["frames"]*job["rayWidth"]*job["rayHeight"]*3*(3 if job.get("useControls") else 1)
            profile=dict(purpose="video",independentTarget=True,networkGB=(model_bytes+total+output_bytes)/1e9,
                         diskGB=int((model_bytes+total+output_bytes)/1e9+35)+1)
            row=lease.read()
            if row and row["state"]=="released":
                if job.get("productionVideo") and not any(a.get("leaseId")==row.get("id") for a in job.get("remoteAttempts",[])):
                    raise vast.CloudUnavailable("Previous video rental ended; retaining its output and using local fallback without another rental")
                history=path/"released-rentals";history.mkdir(exist_ok=True)
                receipt=history/(str(row.get("id") or row["label"])+".json")
                if receipt.exists():
                    if json.loads(receipt.read_text())!=row:raise ValueError("Released rental receipt conflict")
                    lease.receipt.unlink()
                else:lease.receipt.replace(receipt)
                row=None
            while row is None:
                check()
                if job.get("productionVideo") and caption_priority(jobs,job):return False
                try:
                    row=lease.create(job,profile)
                except vast.RentalBusy as error:
                    jobs.change(key,status="waiting",stage=str(error)+"; no additional rental started")
                    lease.stop.wait(5)
            if lease.guardian is None:lease.start_guard()
            jobs.change(key,status="waiting",stage="Vast provisioning rented "+str(row.get("gpu","GPU")))
            inst=lease.wait_ready(independent=True);ssh=vast.ssh_args(inst,settings)
            jobs.change(key,status="running",stage="Rented "+row["gpu"]+" · preparing video test",executionBackend="rented",remoteGPU=row["gpu"],remoteRate=row["rate"])
            while True:
                check()
                try:
                    vast.run_ssh(ssh,"mkdir -p "+remote);break
                except (vast.CloudUnavailable,subprocess.TimeoutExpired):lease.stop.wait(2)
            started=vast.run_ssh(ssh,"test -f "+remote+"/launch.lock && echo yes || true").strip()==b"yes"
            if not started:
                def progress(sent,total,verified):
                    jobs.change(key,stage="Video bundle verified; installing model" if verified else "Uploading video bundle: "+str(round(sent*100/total,1))+"%",transport=dict(files=count,bytesSent=sent,bytesTotal=total,verified=verified))
                vast.upload_training_bundle(ssh,archive,remote,lease,check,progress,digest)
                check()
                vast.run_ssh(ssh,"cd "+remote+" && (set -C; : > launch.lock) && (nohup bash bootstrap.sh > run.log 2>&1 </dev/null &); echo started")
        if job.get("rayTraceFirst") and not job.get("raySourceJob"):
            # Bootstrap has generated the ray pass and waits for a locally
            # captioned prompt; recovering it first preserves paid lighting work.
            partial=path/"ray-partial";partial.mkdir(exist_ok=True)
            first=job["startFrame"];ray_local=first
            while (partial/f"{ray_local:06d}.png").is_file():ray_local+=1
            while True:
                check()
                try:
                    raw=vast.run_ssh(ssh,"cd "+remote+"; tail -c 16000 run.log 2>/dev/null; printf '\nROOM_RAY_FILES\n'; for f in ray-packets/[0-9][0-9][0-9][0-9][0-9][0-9].png; do [ ! -f \"$f\" ] || basename \"$f\"; done; printf '\nROOM_EXIT\n'; cat done 2>/dev/null || true")
                    log,tail=raw.rsplit(b"\nROOM_RAY_FILES\n",1);rayfiles,done=tail.rsplit(b"\nROOM_EXIT\n",1)
                    (path/"remote-run.log").write_bytes(log)
                    available={int(x[:6]) for x in rayfiles.splitlines() if re.fullmatch(rb"[0-9]{6}\.png",x)}
                    end=ray_local
                    while end in available and end<first+job["frames"]:end+=1
                    while ray_local<end:
                        check();batch=min(ray_local+4,end)
                        shape=dict(job,width=job["rayWidth"],height=job["rayHeight"])
                        receive_batch(ssh,remote,partial,ray_local,batch,shape,lease,check,directory="ray-packets")
                        ray_local=batch
                        jobs.change(key,rayFramesVerified=ray_local-first,stage=f"CUDA ray pass {ray_local-first}/{job['frames']} frames received")
                    if b"RAY_READY" in log or (path/"ray-receipt.json").is_file():
                        receipt=receive_ray_source(ssh,remote,path,job,lease,check)
                        jobs.change(key,rayBackend="rented",rayReceipt=receipt["render"],stage="Rented CUDA ray pass verified on Mac")
                        # Rendered visual captions are the same owner-editable
                        # prompt as for other ray-traced sources.
                        from photo_transform import prepare_scene_description,SceneDescriptionUnavailable
                        current=jobs.read(key)
                        try:
                            job=prepare_scene_description(jobs,current,priority=True)
                        except SceneDescriptionUnavailable as exc:
                            # The complete verified ray receipt is durable. Only a genuine failed
                            # local inference releases the rental, never ordinary queue contention.
                            jobs.change(key,status="waiting",raySourceJob=key,localVisionFailure=str(exc),stage="Verified ray pass saved; local vision failed; releasing GPU")
                            return False
                        jobs.change(key,localVisionFailure=None)
                        check()
                        patch=json.dumps({k:job[k] for k in ("prompt","promptText","sceneDescription") if k in job}).encode()
                        import base64
                        enc=base64.b64encode(patch).decode()
                        # Atomic manifest update, then commit admission of ML phase.
                        command="cd "+remote+" && env/bin/python -c "+shlex.quote("import base64,json,pathlib; p=pathlib.Path('manifest.json'); d=json.loads(p.read_text()); d.update(json.loads(base64.b64decode("+repr(enc)+"))); t=p.with_suffix('.tmp'); t.write_text(json.dumps(d)); t.replace(p); pathlib.Path('inference-go').touch()")
                        vast.run_ssh(ssh,command)
                        break
                    if done.strip():raise ValueError("Rented ray pass ended before source receipt: "+done.decode().strip())
                except (vast.CloudUnavailable,subprocess.TimeoutExpired):
                    check();lease.stop.wait(2);continue
                jobs.change(key,stage=f"CUDA Cycles ray pass {ray_local-first}/{job['frames']} frames received")
                lease.stop.wait(2)
        received=valid_frames(output,job)
        while received<job["frames"]:
            check()
            try:
                raw=vast.run_ssh(ssh,"cd "+remote+"; tail -c 16000 run.log 2>/dev/null; printf '\nROOM_EXIT\n'; cat done 2>/dev/null || true")
                log,done=raw.rsplit(b"\nROOM_EXIT\n",1)
                (path/"remote-run.log").write_bytes(log)
                found=re.findall(rb"FRAME (\d+)/(\d+)",log)
                available=max([received,*[int(n) for n,t in found if int(t)==job["frames"]]])
                while received<available:
                    check();end=min(received+16,available)
                    receive_batch(ssh,remote,output,received,end,job,lease,check)
                    received=valid_frames(output,job)
                    jobs.change(key,remoteFramesCompleted=received,stage=f"Rented video: {received}/{job['frames']} frames verified on Mac")
                if done.strip() and received!=job["frames"]:
                    raise ValueError("Rented video exited with "+done.decode().strip()+"; "+str(received)+" frames retained")
            except (vast.CloudUnavailable,subprocess.TimeoutExpired):
                check();lease.stop.wait(2);continue
            lease.stop.wait(2)
        if native and job.get("referenceReceipt"):
            # Confirm the actual inference call used the frozen reference, not
            # just that it was present in the input tarball.
            while True:
                check()
                try:
                    raw=vast.run_ssh(ssh,"cd "+remote+"; cat reference-inference-receipt.json 2>/dev/null || true")
                    if raw.strip():break
                    done=vast.run_ssh(ssh,"cat "+remote+"/done 2>/dev/null || true")
                    if done.strip():raise ValueError("Wan reference conditioning receipt was not produced")
                except (vast.CloudUnavailable,subprocess.TimeoutExpired):
                    check()
                lease.stop.wait(2)
            proof=json.loads(raw)
            verify_reference_proof(path,job,proof)
            metrics={}
            if proof.get("wanMemoryMode") in ("cuda-resident","cpu-offload"):
                metrics.update(wanMemoryMode=proof["wanMemoryMode"],wanOomFallback=bool(proof.get("wanOomFallback")))
            if job.get("appearanceKeyframes"):metrics["keyframeInferenceVerified"]=True
            atomic_json(path/"reference-inference-receipt.json",proof)
            jobs.change(key,referenceInferenceVerified=True,referenceInferenceSeconds=proof["inferenceSeconds"],anchorInferenceVerified=bool(job.get("referenceMotion")),**metrics)
        if native:
            # Do not mix a partial native clip with Z-Image fallback frames.
            generated=path/"generated";generated.mkdir(exist_ok=True)
            for i in range(job["frames"]):
                target=generated/f"{i:06d}.png";source=output/target.name
                if not target.exists():os.link(source,target)
        if valid_frames(path/"generated",job)!=job["frames"]:raise ValueError("Incomplete remote output")
        import studio
        jobs.change(key,executionBackend="rented",actualVideoBackend=engine,remoteFramesCompleted=job["frames"],
                    model=(("Wan VACE 1.3B (LoRA "+("keyframes" if job.get("appearanceKeyframes") else "anchor")+" + "+job["referenceMotion"]+")") if job.get("referenceMotion") else WAN_REFERENCE_MODEL if job.get("referenceReceipt") else WAN_MODEL) if native else CUDA_MODEL+(" + Union ControlNet 2.1" if job.get("useControls") else ""),
                    remoteDurationSeconds=round(time.time()-start,2))
        # Complete remote frames and inference proof are durable before encoding.
        try:
            studio.encode(path/"generated",dict(frames=job["frames"],fps=job["fps"],width=job["width"],height=job["height"]))
        except Exception as exc:
            raise FinalizationError(str(exc)) from exc
        return True
    finally:
        # All verified local frames are retained even if lease teardown is delayed.
        # A prior released receipt while retrying local vision is not a live paid phase.
        if lease.read() and (lease.read().get("state")!="released" or lease.guardian is not None):
            released=lease.finish();row=lease.read()
            if row and row.get("rate") and row.get("created"):
                elapsed=max(0,time.time()-row["created"])
                phases=jobs.read(key).get("rentalPhases",[])
                phase=dict(instanceId=row.get("id"),seconds=round(elapsed,2),cost=round(elapsed*row["rate"]/3600,4))
                phases=[p for p in phases if p.get("instanceId")!=phase["instanceId"]]+[phase]
                jobs.change(key,remoteLeaseReleased=released,remoteLeaseSeconds=round(sum(p["seconds"] for p in phases),2),
                            rentalPhases=phases,remoteComputeCostEstimate=round(sum(p["cost"] for p in phases),4))
            if not released:jobs.change(key,stage="Video rental teardown pending; no additional rental will start")
