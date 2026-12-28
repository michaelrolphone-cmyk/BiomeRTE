"""Native video comparison, with optional verified appearance reference."""
import hashlib,json,math,sys,time
from pathlib import Path

MODEL="Wan-AI/Wan2.1-T2V-1.3B-Diffusers"
REVISION="0fad780a534b6463e45facd96134c9f345acfa5b"
REFERENCE_MODEL="Wan-AI/Wan2.1-VACE-1.3B-diffusers"
REFERENCE_REVISION="72ff8bd56b6b08396fcab29d552845c6db9bfb57"
WINDOW=81 # Wan's documented 81-frame native generation window.
STEPS=30
STRENGTH=.45

def clip_windows(count):
    start=0
    while start<count:
        end=min(count,start+WINDOW)
        skip=0 if start==0 else 1
        yield start,end,skip,1+4*math.ceil((end-start-1)/4)
        if end==count:return
        start=end-1

def keyframe_indices(count):
    """Each native window owns two endpoints; shared boundaries occur once."""
    return sorted({i for start,end,skip,padded in clip_windows(count) for i in (start,end-1)})

def keyframe_window_offsets(start,end,padded):
    # A short final window is padded to 4n+1 samples for Wan's temporal VAE.
    # Hold the same final still over synthetic tail samples; none are published.
    return {0:start,**{i:end-1 for i in range(end-start-1,padded)}}

def native_shape(width,height):
    scale=480/min(width,height)
    return tuple(max(16,round(x*scale/16)*16) for x in (width,height))

def verified_reference(folder,job):
    receipt=job.get("referenceReceipt")
    if not receipt:return None
    file=folder/"reference.png"
    if not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest()!=receipt["sha256"]:
        raise ValueError("The pinned appearance reference is missing or differs from its receipt")
    from PIL import Image
    with Image.open(file) as im:
        if list(im.size)!=receipt["resolution"]:raise ValueError("Reference resolution changed")
        im.verify()
    return file

def motion_digest(receipt):
    import json
    return hashlib.sha256(json.dumps({k:v for k,v in receipt.items() if k!="digest"},sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def verified_keyframes(folder,job):
    """Check exact appearance inputs, timeline and shared generation receipt."""
    if not job.get("appearanceKeyframes"):return {}
    if not job.get("referenceReceipt"):raise ValueError("Missing first appearance keyframe receipt")
    from PIL import Image
    receipt=job.get("keyframeReceipt") or {}
    indices=keyframe_indices(job["frames"])
    config=receipt.get("configuration") or {}
    rows=receipt.get("keyframes") or []
    expected=dict(sourceCaptureId=job["sourceCaptureId"],startFrame=job["startFrame"],frameCount=job["frames"],fps=job["fps"])
    if (any(receipt.get(k)!=v for k,v in expected.items()) or receipt.get("digest")!=motion_digest(receipt)
        or [r.get("index") for r in rows]!=indices or not config or any(job["referenceReceipt"].get(k)!=v for k,v in config.items())):
        raise ValueError("Appearance keyframe receipt does not match the frozen recording and settings")
    result={}
    for row in rows:
        i=row["index"]
        file=folder/"reference.png" if i==0 else folder/"keyframes"/f"{i:06d}.png"
        if (row.get("sourceFrame")!=job["startFrame"]+i or not row.get("sourceImageSha256") or
            not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest()!=row.get("sha256")):
            raise ValueError("Appearance keyframe is missing or differs from its verified receipt")
        with Image.open(file) as im:
            if list(im.size)!=config["resolution"]:raise ValueError("Appearance keyframe resolution changed")
            im.verify()
        result[i]=file
    first=rows[0]
    if any(first.get(k)!=job["referenceReceipt"].get(k) for k in ("sha256","sourceFrame","sourceImageSha256")):
        raise ValueError("First appearance keyframe differs from the identity reference")
    return result

def verified_keyframe_proof(folder,job,proof):
    """Independently recreate expected pixel digests for actual call receipts."""
    from PIL import Image
    paths=verified_keyframes(folder,job)
    shape=native_shape(job["width"],job["height"])
    hashes={}
    for i,path in paths.items():
        with Image.open(path) as im:hashes[i]=hashlib.sha256(im.convert("RGB").resize(shape,Image.Resampling.LANCZOS).tobytes()).hexdigest()
    if proof.get("keyframeReceiptDigest")!=job["keyframeReceipt"]["digest"]:raise ValueError("Wan keyframe receipt digest differs")
    rows=proof.get("windows",[]);windows=list(clip_windows(job["frames"]))
    if len(rows)!=len(windows):raise ValueError("Wan keyframe window count differs")
    for row,(start,end,skip,padded) in zip(rows,windows):
        expected=[dict(offset=offset,sourceIndex=index,mask=[0,0],pixelsSha256=hashes[index]) for offset,index in sorted(keyframe_window_offsets(start,end,padded).items())]
        if row.get("keyframeAnchors")!=expected or not row.get("otherMasksWhite") or row.get("referencePixelsSha256")!=hashes[0]:
            raise ValueError("Wan call appearance endpoint or mask differs from pinned keyframe")
    return True

def verified_motion(folder,job,source=None):
    """Validate all transferred motion frames before weights or generation."""
    kind=job.get("referenceMotion")
    if not kind:return None
    from PIL import Image
    receipt=job.get("motionReceipt") or {};source=source or folder/"source"
    if (kind not in ("depth","pose") or receipt.get("kind")!=kind or receipt.get("sourceCaptureId")!=job["sourceCaptureId"]
        or receipt.get("startFrame")!=job["startFrame"] or receipt.get("fps")!=job["fps"]
        or receipt.get("digest")!=motion_digest(receipt) or len(receipt.get("frames",[]))!=job["frames"]):
        raise ValueError("Saved motion control receipt does not match this video interval")
    for i,row in enumerate(receipt["frames"]):
        f=source/f"{i:06d}.png"
        if row.get("index")!=i or row.get("sourceFrame")!=job["startFrame"]+i or not f.is_file() or hashlib.sha256(f.read_bytes()).hexdigest()!=row.get("sha256"):
            raise ValueError("Saved motion input differs from its verified frame receipt")
        with Image.open(f) as im:
            if list(im.size)!=receipt["resolution"]:raise ValueError("Saved motion input resolution changed")
            im.verify()
    return receipt

def conditioning(inputs,reference,padded,shape,*,motion=None,anchor_index=None,anchor=None,anchors=None):
    # VACE encodes RGB video and an independently encoded reference image.
    # White masks request regeneration, rather than preserving original pixels.
    if reference is None:return dict(video=inputs,strength=STRENGTH)
    from PIL import Image
    masks=[Image.new("L",shape,255) for _ in range(padded)]
    video=list(inputs)
    if anchors:
        for offset,image in anchors.items():
            video[offset]=image
            masks[offset]=Image.new("L",shape,0)
    elif motion and anchor_index is not None:
        # Frame-level conditioning, not merely an independent reference.
        video[anchor_index]=anchor if anchor is not None else reference
        masks[anchor_index]=Image.new("L",shape,0)
    return dict(video=video,reference_images=[reference],mask=masks,
                num_frames=padded,conditioning_scale=1.)

def main(folder):
    import torch
    from PIL import Image
    from diffusers import AutoencoderKLWan,WanVideoToVideoPipeline,WanVACEPipeline
    from diffusers.schedulers.scheduling_unipc_multistep import UniPCMultistepScheduler
    if not torch.cuda.is_available():raise RuntimeError("CUDA unavailable")
    job=json.loads((folder/"manifest.json").read_text())
    ref_file=verified_reference(folder,job)
    motion=verified_motion(folder,job)
    keyfiles=verified_keyframes(folder,job)
    if keyfiles and not motion:raise ValueError("Appearance keyframes require the saved motion sequence")
    out=folder/"generated";out.mkdir(exist_ok=True)
    native=native_shape(job["width"],job["height"]);full=(job["width"],job["height"])
    reference=None
    if ref_file:
        with Image.open(ref_file) as im:reference=im.convert("RGB").resize(native,Image.Resampling.LANCZOS)
        model,revision,cls=REFERENCE_MODEL,REFERENCE_REVISION,WanVACEPipeline
        print("WAN_REFERENCE "+job["referenceReceipt"]["sha256"]+" MOTION "+(motion["kind"] if motion else "rgb"),flush=True)
    else:model,revision,cls=MODEL,REVISION,WanVideoToVideoPipeline
    vae=AutoencoderKLWan.from_pretrained(model,revision=revision,subfolder="vae",torch_dtype=torch.float32,use_safetensors=True)
    pipe=cls.from_pretrained(model,revision=revision,vae=vae,torch_dtype=torch.bfloat16,use_safetensors=True)
    pipe.scheduler=UniPCMultistepScheduler.from_config(pipe.scheduler.config,flow_shift=3.0)
    pipe.enable_model_cpu_offload()
    prompt=job["promptText"]
    if job.get("sceneDescription"):prompt+=", "+job["sceneDescription"]
    receipts=[]
    previous=None
    start_time=time.monotonic()
    for start,end,skip,padded in clip_windows(job["frames"]):
        inputs=[]
        for i in range(start,end):
            with Image.open(folder/"source"/f"{i:06d}.png") as im:
                inputs.append(im.convert("RGB").resize(native,Image.Resampling.LANCZOS))
        inputs.extend([inputs[-1]]*(padded-len(inputs)))
        def progress(pipe,step,timestep,kwargs):
            print(f"WAN {start}:{end} STEP {step+1}",flush=True)
            return kwargs
        anchor_index=None
        if motion:
            absolute=job["referenceReceipt"]["sourceFrame"]-job["startFrame"]
            if start<=absolute<end:anchor_index=absolute-start
        anchor=None;anchors={};keyframe_offsets={}
        if keyfiles:
            keyframe_offsets=keyframe_window_offsets(start,end,padded)
            # Open one image for each unique endpoint, then share it at every
            # padded offset. The first image remains the independent identity guide.
            current={}
            for i in set(keyframe_offsets.values()):
                with Image.open(keyfiles[i]) as im:current[i]=im.convert("RGB").resize(native,Image.Resampling.LANCZOS)
            anchors={offset:current[i] for offset,i in keyframe_offsets.items()}
            anchor_index=None
        elif job.get("productionVideo") and start>0:
            if previous is None:raise ValueError("Missing generated overlap frame")
            anchor_index=0;anchor=previous
        kwargs=conditioning(inputs,reference,padded,native,motion=motion,anchor_index=anchor_index,anchor=anchor,anchors=anchors)
        if reference is not None:
            print(f"WAN_CONDITIONING reference_images={len(kwargs['reference_images'])} video_frames={len(kwargs['video'])} masks={len(kwargs['mask'])} anchor_index={anchor_index} anchor_mask={kwargs['mask'][anchor_index].getextrema() if anchor_index is not None else None}",flush=True)
        result=pipe(**kwargs,prompt=prompt,width=native[0],height=native[1],
                    num_inference_steps=STEPS,guidance_scale=5.,
                    generator=torch.Generator(device="cpu").manual_seed(job["seed"]),output_type="pil",
                    callback_on_step_end=progress).frames[0]
        if len(result)<end-start:raise ValueError("Native output shorter than requested clip")
        previous=result[end-start-1].convert("RGB")
        if previous.size!=native:raise ValueError("Native window output dimensions differ")
        if reference is not None:
            row=dict(start=start,end=end,conditioningFrames=len(kwargs["video"]),referenceImages=len(kwargs["reference_images"]),masks=len(kwargs["mask"]),outputFrames=len(result))
            if keyframe_offsets:
                row.update(keyframeAnchors=[dict(offset=offset,sourceIndex=i,mask=list(kwargs["mask"][offset].getextrema()),pixelsSha256=hashlib.sha256(kwargs["video"][offset].tobytes()).hexdigest()) for offset,i in sorted(keyframe_offsets.items())],
                           otherMasksWhite=all(mask.getextrema()==(255,255) for i,mask in enumerate(kwargs["mask"]) if i not in keyframe_offsets),
                           referencePixelsSha256=hashlib.sha256(kwargs["reference_images"][0].tobytes()).hexdigest())
            elif motion:
                row.update(anchorIndex=anchor_index,otherMasksWhite=all(mask.getextrema()==(255,255) for i,mask in enumerate(kwargs["mask"]) if i!=anchor_index))
                if anchor_index is not None:
                    row.update(anchorMask=list(kwargs["mask"][anchor_index].getextrema()),anchorPixelsSha256=hashlib.sha256(kwargs["video"][anchor_index].tobytes()).hexdigest(),referencePixelsSha256=hashlib.sha256(kwargs["reference_images"][0].tobytes()).hexdigest())
            row["lastPixelsSha256"]=hashlib.sha256(previous.tobytes()).hexdigest()
            receipts.append(row)
        for offset in range(skip,end-start):
            i=start+offset
            tmp=out/f"{i:06d}.tmp";result[offset].convert("RGB").resize(full,Image.Resampling.LANCZOS).save(tmp,format="PNG")
            tmp.replace(out/f"{i:06d}.png")
            print(f"FRAME {i+1}/{job['frames']}",flush=True)
    if reference is not None:
        receipt=dict(referenceSha256=job["referenceReceipt"]["sha256"],model=model,revision=revision,sourceFrames=job["frames"],windows=receipts,numInferenceSteps=STEPS,guidanceScale=5.0,conditioningScale=1.0,inferenceSeconds=round(time.monotonic()-start_time,3))
        if motion:receipt.update(motionMode=motion["kind"],motionReceiptDigest=motion["digest"])
        if keyfiles:receipt["keyframeReceiptDigest"]=job["keyframeReceipt"]["digest"]
        temp=folder/"reference-inference-receipt.tmp"
        temp.write_text(json.dumps(receipt));temp.replace(folder/"reference-inference-receipt.json")
if __name__=="__main__":main(Path(sys.argv[1]))
