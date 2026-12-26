"""Prepare verified appearance inputs before any billed native-video work."""
import hashlib,json,os,subprocess,sys,time
from pathlib import Path
import io

def digest(path):
    with Path(path).open("rb") as stream:return hashlib.file_digest(stream,"sha256").hexdigest()

def caption_priority(jobs,job):
    from auto_media_pipeline import prioritized_caption_batches
    if not prioritized_caption_batches(jobs.data):return False
    jobs.change(job["id"],status="waiting",stage="Owner prioritized training captions; no video rental started")
    time.sleep(2)
    return True

def scene_indices(job):
    n=job["frames"];return sorted({job["startFrame"],job["startFrame"]+(n-1)//2,job["startFrame"]+n-1})

def scene_inputs(jobs,job,check):
    """Decode only the selected three scene observations, never a framewise ML video."""
    return decode_inputs(jobs,job,check,scene_indices(job),"appearance-inputs")

def decode_inputs(jobs,job,check,indices,folder_name):
    """Decode exact selected shutter frames from the existing ray-lit capture."""
    from PIL import Image
    import studio
    from mflux_jobs import atomic_json
    path=jobs.folder(job["id"]);folder=path/folder_name;folder.mkdir(exist_ok=True)
    source=path/"original.mp4";source_sha=digest(source)
    files=[folder/f"{i:06d}.png" for i in range(len(indices))]
    marker=folder/"prepared.json"
    if marker.is_file():
        receipt=json.loads(marker.read_text())
        if receipt.get("sourceSha256")!=source_sha or receipt.get("indices")!=indices or receipt.get("hashes")!=[digest(f) for f in files]:
            raise ValueError("Stored appearance inputs differ from their frozen receipt")
    else:
        check()
        select="+".join("eq(n\\,"+str(i)+")" for i in indices)
        args=[studio.command("ffmpeg"),"-nostdin","-v","error","-y","-i",str(source),"-vf","select="+select,"-fps_mode","vfr","-start_number","0",str(folder/"%06d.png")]
        subprocess.run(args,check=True,capture_output=True)
        for f in files:
            check()
            with Image.open(f) as im:
                if im.size!=(job["sourceWidth"],job["sourceHeight"]):raise ValueError("Appearance source dimensions differ from recording")
                im.verify()
        atomic_json(marker,dict(sourceSha256=source_sha,indices=indices,hashes=[digest(f) for f in files]))
    return files,source_sha

def ray_inputs(path,job,indices,check):
    """Consume lossless camera exposures. The raster preview is never an appearance seed."""
    import zipfile
    from PIL import Image
    from mflux_jobs import atomic_json
    folder=path/"keyframe-inputs";folder.mkdir(exist_ok=True)
    source_sha=digest(path/"original.mp4")
    files=[]
    with zipfile.ZipFile(path/"original.controls.zip") as archive:
        meta=json.loads(archive.read("manifest.json"))
        expected=dict(sourceSha256=source_sha,sourceCaptureId=job["sourceCaptureId"],frames=job["frames"],
                      fps=job["fps"],width=job["sourceWidth"],height=job["sourceHeight"],wanWindowPolicy=job["wanWindowPolicy"])
        rows=meta.get("rayKeyframes",[])
        if (job["startFrame"]!=0 or indices!=job.get("rayKeyframes") or [r["index"] for r in rows]!=indices
                or any(meta.get(k)!=v for k,v in expected.items())):
            raise ValueError("Ray keyframes do not match the frozen recording or Wan windows")
        marker=folder/"prepared.json"
        receipt=dict(expected,rayKeyframes=rows)
        if marker.exists() and json.loads(marker.read_text())!=receipt:
            raise ValueError("Ray keyframe receipt changed")
        for row in rows:
            check()
            name=f"{row['index']:06d}.png"
            data=archive.read("appearance/"+name)
            if hashlib.sha256(data).hexdigest()!=row["sha256"]:raise ValueError("Ray keyframe digest mismatch")
            with Image.open(io.BytesIO(data)) as im:
                if im.format!="PNG" or im.size!=(expected["width"],expected["height"]):raise ValueError("Ray keyframe dimensions differ")
                im.verify()
            dest=folder/name
            if dest.exists():
                if digest(dest)!=row["sha256"]:raise ValueError("Stored ray keyframe changed")
            else:
                tmp=dest.with_suffix(".tmp");tmp.write_bytes(data);tmp.replace(dest)
            files.append(dest)
        atomic_json(marker,receipt)
    return files,source_sha

def appearance_settings(path,job,adapter,source_sha,first_sha):
    from hf_loras import layers
    from mflux_jobs import model_snapshot
    selected=[dict(sha256=digest(file),scale=scale) for file,scale in layers(path,job,adapter)]
    return dict(sourceSha256=source_sha,sourceImageSha256=first_sha,
                sourceFrame=job["startFrame"],sourceCaptureId=job["sourceCaptureId"],
                prompt=job["prompt"],model="Z-Image Turbo 4-bit",modelSnapshot=Path(model_snapshot()).name,
                lora=job.get("lora"),checkpointTrain=job.get("checkpointTrain"),checkpointSteps=job.get("checkpointSteps"),
                adapterLayers=selected,seed=job["seed"],steps=job["steps"],strength=job["strength"],
                resolution=[job["width"],job["height"]])

def _render_keyframes(jobs,job,check,adapter,config,inputs,relative):
    """Save each verified output before starting the next model call."""
    from contextlib import ExitStack
    from PIL import Image
    from auto_media_pipeline import prioritized_caption_batches
    from mflux_jobs import ModelSlotYield,atomic_json
    from photo_transform import keyframe_session,render_rgb_image
    key=job["id"]
    folder=jobs.folder(key)/"keyframes";folder.mkdir(exist_ok=True)
    # Already queued, unversioned captures retain the original CLI on resume.
    reuse=bool(job.get("wanWindowPolicy"))
    rows=[];first=None;render=None
    def waiting(event):
        check();jobs.change(key,status="waiting",stage=f"Waiting for Mac image memory: {len(rows)}/{len(relative)} appearance keyframes saved; no rental active")
    with ExitStack() as session:
        for i in relative:
            check()
            src=folder/f"{i:06d}.initial.png"
            with Image.open(inputs[job["startFrame"]+i]) as im:
                im.convert("RGB").resize((job["width"],job["height"]),Image.Resampling.LANCZOS).save(src)
            expected=dict(config,index=i,sourceFrame=job["startFrame"]+i,sourceImageSha256=digest(src))
            dest=folder/f"{i:06d}.png";marker=folder/f"{i:06d}.json"
            if marker.is_file():
                saved=json.loads(marker.read_text())
                if any(saved.get(k)!=v for k,v in expected.items()) or not dest.is_file() or digest(dest)!=saved.get("sha256"):
                    raise ValueError("Saved appearance keyframe differs from its queued settings")
                with Image.open(dest) as im:
                    if list(im.size)!=config["resolution"]:raise ValueError("Saved appearance keyframe dimensions changed")
                    im.verify()
            else:
                with ExitStack() as frame:
                    if render is None:
                        if caption_priority(jobs,job):return None
                        sys.path.insert(0,str(Path.home()/".local/share/biome-model-runtime"))
                        from model_runtime import ModelRuntime
                        waiting({})
                        os.environ["HF_HUB_OFFLINE"]="1"
                        runtime=ModelRuntime()
                        (session if reuse else frame).enter_context(runtime.slot("image",progress=waiting))
                    elif any(r["kind"]=="llm" and r["phase"]=="queued" and r.get("priority") for r in runtime.state()):
                        raise ModelSlotYield()
                    check()
                    if prioritized_caption_batches(jobs.data):
                        jobs.change(key,status="waiting",stage="Owner prioritized training captions; no video rental started")
                        return None
                    jobs.change(key,status="running",stage=f"Generating LoRA appearance keyframe {len(rows)+1}/{len(relative)} on Mac; no rental active")
                    temp=folder/f"{i:06d}.partial.png"
                    if reuse:
                        if render is None:render=session.enter_context(keyframe_session(jobs,job,adapter,check))
                        render(src,temp)
                    else:render_rgb_image(jobs,job,src,temp,adapter)
                    check()
                    with Image.open(temp) as im:
                        if list(im.size)!=config["resolution"]:raise ValueError("Appearance keyframe output resolution differs")
                        im.verify()
                    temp.replace(dest)
                    saved=dict(expected,sha256=digest(dest),jobId=key)
                    atomic_json(marker,saved)
            if i==0:first=saved
            rows.append({k:saved[k] for k in ("index","sourceFrame","sourceImageSha256","sha256")})
            jobs.change(key,keyframesPrepared=len(rows),keyframesTotal=len(relative),stage=f"Verified {len(rows)}/{len(relative)} appearance keyframes on Mac; no rental active")
    return rows,first

def prepare_keyframes(jobs,job,check,adapter):
    from photo_transform import prepare_scene_description
    from native_video_test import verified_keyframes,keyframe_indices,motion_digest
    path=jobs.folder(job["id"]);key=job["id"]
    check()
    if job.get("keyframeReceipt"):
        verified_keyframes(path,job)
        return job
    relative=keyframe_indices(job["frames"],job.get("wanWindowPolicy"))
    absolute=[job["startFrame"]+i for i in relative]
    if job.get("wanWindowPolicy"):
        needed=absolute
        captions=sorted({min(absolute,key=lambda i:abs(i-target)) for target in scene_indices(job)})
        files,source_sha=ray_inputs(path,job,needed,check)
    else:
        captions=scene_indices(job)
        needed=sorted(set(absolute+captions))
        files,source_sha=decode_inputs(jobs,job,check,needed,"keyframe-inputs")
    inputs=dict(zip(needed,files))
    if caption_priority(jobs,job):return None
    job=prepare_scene_description(jobs,job,priority=False,scene_images=[inputs[i] for i in captions])
    if caption_priority(jobs,job):return None
    folder=path/"keyframes"
    config=appearance_settings(path,job,adapter,source_sha,None)
    config.pop("sourceFrame");config.pop("sourceImageSha256")
    result=_render_keyframes(jobs,job,check,adapter,config,inputs,relative)
    if result is None:return None
    rows,first=result
    ref=path/"reference.png"
    if ref.exists():
        if digest(ref)!=first["sha256"]:raise ValueError("Existing identity reference differs from first keyframe")
    else:os.link(folder/"000000.png",ref)
    receipt=dict(sourceCaptureId=job["sourceCaptureId"],startFrame=job["startFrame"],frameCount=job["frames"],fps=job["fps"],configuration=config,keyframes=rows)
    if job.get("wanWindowPolicy"):receipt["wanWindowPolicy"]=job["wanWindowPolicy"]
    receipt["digest"]=motion_digest(receipt)
    verified_keyframes(path,dict(job,referenceReceipt=first,keyframeReceipt=receipt))
    return jobs.change(key,referenceReceipt=first,keyframeReceipt=receipt,stage=f"Verified {len(relative)} appearance keyframes and aligned depth; ready for video rental")

def prepare(jobs,job,check,adapter):
    from PIL import Image
    from mflux_jobs import atomic_json
    from photo_transform import prepare_scene_description,render_rgb_image
    from native_video_test import verified_reference
    if job.get("appearanceKeyframes"):return prepare_keyframes(jobs,job,check,adapter)
    path=jobs.folder(job["id"]);key=job["id"]
    check()
    if job.get("referenceReceipt"):
        verified_reference(path,job)
        return job
    files,source_sha=scene_inputs(jobs,job,check)
    if caption_priority(jobs,job):return None
    job=prepare_scene_description(jobs,job,priority=False,scene_images=files)
    if caption_priority(jobs,job):return None
    source=path/"appearance-inputs"/"initial.png"
    with Image.open(files[0]) as im:
        im.convert("RGB").resize((job["width"],job["height"]),Image.Resampling.LANCZOS).save(source)
    expected=appearance_settings(path,job,adapter,source_sha,digest(source))
    ref=path/"reference.png";receipt_file=path/"appearance-seed-receipt.json"
    if receipt_file.is_file():
        receipt=json.loads(receipt_file.read_text())
        if any(receipt.get(k)!=v for k,v in expected.items()):raise ValueError("Appearance seed settings differ from queued selection")
        verified_reference(path,dict(job,referenceReceipt=receipt))
    else:
        # Use the same local model slot and exact RGB CLI as still photos.
        # A complete reference and receipt are published only after the
        # actual generator returns successfully; a partial image is not a seed.
        sys.path.insert(0,str(Path.home()/".local/share/biome-model-runtime"))
        from model_runtime import ModelRuntime
        def waiting(event):
            check();jobs.change(key,status="waiting",stage="Waiting for Mac image memory to generate one appearance frame; no rental active")
        waiting({})
        os.environ["HF_HUB_OFFLINE"]="1"
        with ModelRuntime().slot("image",progress=waiting):
            check()
            from auto_media_pipeline import prioritized_caption_batches
            if prioritized_caption_batches(jobs.data):
                jobs.change(key,status="waiting",stage="Owner prioritized training captions; no video rental started")
                return None
            jobs.change(key,status="running",stage="Generating single LoRA appearance frame on Mac; no rental active")
            temp=path/"appearance-seed.partial.png"
            render_rgb_image(jobs,job,source,temp,adapter)
            check()
            with Image.open(temp) as im:
                if im.size!=(job["width"],job["height"]):raise ValueError("Appearance output resolution differs")
                im.verify()
            temp.replace(ref)
            receipt=dict(expected,sha256=digest(ref),jobId=key)
            atomic_json(receipt_file,receipt)
    return jobs.change(key,referenceReceipt=receipt,stage="Verified first-frame appearance and aligned motion; ready for video rental")

def reuse_seed_for_fallback(jobs,job,adapter):
    """Keep the existing local transform only when its RGB inputs are identical."""
    if not job.get("productionVideo") or not job.get("referenceReceipt") or job.get("useControls"):return False
    from PIL import Image
    from native_video_test import verified_reference
    path=jobs.folder(job["id"]);out=path/"generated";out.mkdir(exist_ok=True)
    dest=out/"000000.png"
    if dest.exists():return False
    try:
        source=path/"source/000000.png"
        with Image.open(source) as im:
            b=io.BytesIO()
            im.convert("RGB").resize((job["width"],job["height"]),Image.Resampling.LANCZOS).save(b,format="PNG")
        expected=appearance_settings(path,job,adapter,digest(path/"original.mp4"),hashlib.sha256(b.getvalue()).hexdigest())
        receipt=job["referenceReceipt"]
        if any(receipt.get(k)!=v for k,v in expected.items()):return False
        ref=verified_reference(path,job)
        os.link(ref,dest)
        jobs.change(job["id"],appearanceSeedReusedLocally=True)
        return True
    except (OSError,ValueError,KeyError):
        return False
