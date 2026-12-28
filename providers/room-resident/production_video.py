"""Prepare a single genuine appearance seed before any billed native-video work."""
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

def physical_ray_inputs(path,job,indices,check):
    # Capture-specific lossless seeds; preserve the installed Wan policy and
    # all legacy recordings and already queued manifests.
    import zipfile
    from PIL import Image
    from native_video_test import motion_digest
    folder=path/'physical-keyframe-inputs';folder.mkdir(exist_ok=True)
    source_sha=digest(path/'original.mp4');result={}
    with zipfile.ZipFile(path/'original.controls.zip') as archive:
        meta=json.loads(archive.read('manifest.json'));proof=meta.get('physicalReceipt') or {}
        rows=meta.get('physicalKeyframes') or []
        if (meta.get('sourceCaptureId')!=job['sourceCaptureId'] or meta.get('sourceSha256')!=source_sha
                or proof.get('status')!='resolved' or motion_digest(proof)!=job['physicalReceiptDigest']
                or [r['index'] for r in rows]!=indices
                or [(r['index'],r['sha256']) for r in rows]!=[(r['frame'],r['sha256']) for r in proof['frames']]):
            raise ValueError('Physical keyframe receipt differs from recording')
        for row in rows:
            check();frame=row['index'];name=f'{frame:06d}.png';content=archive.read('appearance/'+name)
            if hashlib.sha256(content).hexdigest()!=row['sha256']:raise ValueError('Physical keyframe bytes changed')
            with Image.open(io.BytesIO(content)) as im:
                if im.format!='PNG' or im.size!=(job['sourceWidth'],job['sourceHeight']):raise ValueError('Physical keyframe dimensions changed')
                im.verify()
            dest=folder/name
            if dest.exists():
                if digest(dest)!=row['sha256']:raise ValueError('Stored physical keyframe differs')
            else:
                tmp=dest.with_suffix('.tmp');tmp.write_bytes(content);tmp.replace(dest)
            result[frame]=dest
    return result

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

def prepare_keyframes(jobs,job,check,adapter):
    from PIL import Image
    from mflux_jobs import atomic_json
    from photo_transform import prepare_scene_description,render_rgb_image
    from native_video_test import verified_keyframes,keyframe_indices,motion_digest
    path=jobs.folder(job["id"]);key=job["id"]
    check()
    if job.get("keyframeReceipt"):
        verified_keyframes(path,job)
        return job
    relative=keyframe_indices(job["frames"])
    absolute=[job["startFrame"]+i for i in relative]
    captions=scene_indices(job)
    needed=sorted(set(absolute+captions))
    files,source_sha=decode_inputs(jobs,job,check,needed,"keyframe-inputs")
    inputs=dict(zip(needed,files))
    if job.get('physicalReceiptDigest'):inputs.update(physical_ray_inputs(path,job,absolute,check))
    if caption_priority(jobs,job):return None
    job=prepare_scene_description(jobs,job,priority=False,scene_images=[inputs[i] for i in captions])
    if caption_priority(jobs,job):return None
    folder=path/"keyframes";folder.mkdir(exist_ok=True)
    config=appearance_settings(path,job,adapter,source_sha,None)
    config.pop("sourceFrame");config.pop("sourceImageSha256")
    rows=[];first=None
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
            if caption_priority(jobs,job):return None
            sys.path.insert(0,str(Path.home()/".local/share/biome-model-runtime"))
            from model_runtime import ModelRuntime
            def waiting(event):
                check();jobs.change(key,status="waiting",stage=f"Waiting for Mac image memory: {len(rows)}/{len(relative)} appearance keyframes saved; no rental active")
            waiting({})
            os.environ["HF_HUB_OFFLINE"]="1"
            with ModelRuntime().slot("image",progress=waiting):
                check()
                from auto_media_pipeline import prioritized_caption_batches
                if prioritized_caption_batches(jobs.data):
                    jobs.change(key,status="waiting",stage="Owner prioritized training captions; no video rental started")
                    return None
                jobs.change(key,status="running",stage=f"Generating LoRA appearance keyframe {len(rows)+1}/{len(relative)} on Mac; no rental active")
                temp=folder/f"{i:06d}.partial.png"
                started=time.monotonic();render_rgb_image(jobs,job,src,temp,adapter)
                inference_ms=(time.monotonic()-started)*1000
                check()
                with Image.open(temp) as im:
                    if list(im.size)!=config["resolution"]:raise ValueError("Appearance keyframe output resolution differs")
                    im.verify()
                temp.replace(dest)
                saved=dict(expected,sha256=digest(dest),jobId=key,inferenceMs=inference_ms)
                atomic_json(marker,saved)
        if i==0:first=saved
        rows.append({k:saved[k] for k in ("index","sourceFrame","sourceImageSha256","sha256","inferenceMs") if k in saved})
        jobs.change(key,keyframesPrepared=len(rows),keyframesTotal=len(relative),stage=f"Verified {len(rows)}/{len(relative)} appearance keyframes on Mac; no rental active")
    ref=path/"reference.png"
    if ref.exists():
        if digest(ref)!=first["sha256"]:raise ValueError("Existing identity reference differs from first keyframe")
    else:os.link(folder/"000000.png",ref)
    receipt=dict(sourceCaptureId=job["sourceCaptureId"],startFrame=job["startFrame"],frameCount=job["frames"],fps=job["fps"],configuration=config,keyframes=rows)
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
