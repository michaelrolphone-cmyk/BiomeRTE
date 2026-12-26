"""Native video comparison, with optional verified appearance reference."""
import hashlib,json,sys,time
from pathlib import Path

MODEL="Wan-AI/Wan2.1-T2V-1.3B-Diffusers"
REVISION="0fad780a534b6463e45facd96134c9f345acfa5b"
REFERENCE_MODEL="Wan-AI/Wan2.1-VACE-1.3B-diffusers"
REFERENCE_REVISION="72ff8bd56b6b08396fcab29d552845c6db9bfb57"
WINDOW=81 # Wan's documented 81-frame native generation window.
BALANCED_WINDOW_POLICY="balanced-v1"
CONTINUITY_WINDOW_POLICY="continuity-v2"
HISTORY=4 # Generated samples before the shared appearance endpoint.
STEPS=30
GUIDANCE_SCALE=5.
CONDITIONING_SCALE=1.
STRENGTH=.45

def clip_windows(count,policy=None):
    """Yield (start, exclusive end, overlap to skip, padded frame count)."""
    if policy not in (None,BALANCED_WINDOW_POLICY,CONTINUITY_WINDOW_POLICY):
        raise ValueError("Unknown Wan window policy")
    if count<1:return
    # Each window has a first frame and up to 20 four-frame VAE blocks.
    # Distribute whole blocks to minimize quadratic attention work while
    # keeping the minimum call count and all padding at the end of the clip.
    capacity=(WINDOW-1)//4
    blocks=(count-1+3)//4
    # A continuity window after the first spends one block on the
    # preceding output. Balance *total* sizes, counting that extra block.
    history=HISTORY if policy==CONTINUITY_WINDOW_POLICY else 0
    advance=capacity-history//4
    calls=1+max(0,(blocks-capacity+advance-1)//advance)
    base,extra=divmod(blocks+(calls-1)*(history//4),calls)
    start=0
    for i in range(calls):
        # Unversioned jobs retain their original full windows and short tail.
        if policy is None:size=min(capacity,blocks-i*capacity)
        elif history:size=base+int(i>=calls-extra)
        else:size=base+int(i<extra)
        padded=1+4*size
        end=min(count,start+padded)
        yield start,end,(1+history if i else 0),padded
        start=end-1-history

def keyframe_indices(count,policy=None):
    """Each native window owns two endpoints; shared boundaries occur once."""
    ends=[end-1 for _,end,_,_ in clip_windows(count,policy)]
    return [0]+ends if count>1 else ends

def validate_ray_keyframes(count,policy,indices):
    """Only continuity jobs can include additional shutter-selected images."""
    required=keyframe_indices(count,policy)
    if (not isinstance(indices,list) or not indices or any(type(i)!=int or not 0<=i<count for i in indices)
            or indices!=sorted(set(indices)) or not set(required).issubset(indices)
            or (policy!=CONTINUITY_WINDOW_POLICY and indices!=required)):
        raise ValueError("Ray keyframe indices do not match the Wan schedule")
    return indices

def keyframe_window_offsets(start,end,padded,*,skip=0,indices=()):
    # Leave the history prefix to the preceding generated frames. An adaptive
    # anchor there already conditioned the window that produced those frames.
    boundary=start+max(0,skip-1)
    offsets={boundary-start:boundary}
    offsets.update({i-start:i for i in indices if boundary<i<end-1})
    # A short final window is padded to 4n+1 samples for Wan's temporal VAE.
    # Hold the same final still over synthetic tail samples; none are published.
    offsets.update({i:end-1 for i in range(end-start-1,padded)})
    return offsets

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
    policy=job.get("wanWindowPolicy")
    if policy==CONTINUITY_WINDOW_POLICY and not (job.get("appearanceKeyframes") and job.get("referenceMotion")=="depth"):
        raise ValueError("Wan continuity requires appearance keyframes and saved depth")
    if not job.get("appearanceKeyframes"):return {}
    if not job.get("referenceReceipt"):raise ValueError("Missing appearance reference receipt")
    from PIL import Image
    receipt=job.get("keyframeReceipt") or {}
    identity=0
    if policy==CONTINUITY_WINDOW_POLICY:
        indices=validate_ray_keyframes(job["frames"],policy,job.get("rayKeyframes"))
        identity=receipt.get("identityIndex")
        if (type(identity)!=int or identity not in indices or type(job["referenceReceipt"].get("index"))!=int
                or job["referenceReceipt"]["index"]!=identity):
            raise ValueError("Identity reference must match a selected keyframe")
    else:
        indices=keyframe_indices(job["frames"],policy)
    config=receipt.get("configuration") or {}
    rows=receipt.get("keyframes") or []
    expected=dict(sourceCaptureId=job["sourceCaptureId"],startFrame=job["startFrame"],frameCount=job["frames"],fps=job["fps"])
    if (receipt.get("wanWindowPolicy")!=job.get("wanWindowPolicy")
        or any(receipt.get(k)!=v for k,v in expected.items()) or receipt.get("digest")!=motion_digest(receipt)
        or [r.get("index") for r in rows]!=indices or not config or any(job["referenceReceipt"].get(k)!=v for k,v in config.items())):
        raise ValueError("Appearance keyframe receipt does not match the frozen recording and settings")
    result={}
    for row in rows:
        i=row["index"]
        if type(i)!=int:raise ValueError("Invalid appearance keyframe index")
        file=folder/"reference.png" if i==identity else folder/"keyframes"/f"{i:06d}.png"
        if (row.get("sourceFrame")!=job["startFrame"]+i or not row.get("sourceImageSha256") or
            not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest()!=row.get("sha256")):
            raise ValueError("Appearance keyframe is missing or differs from its verified receipt")
        with Image.open(file) as im:
            if list(im.size)!=config["resolution"]:raise ValueError("Appearance keyframe resolution changed")
            im.verify()
        result[i]=file
    chosen=rows[indices.index(identity)]
    if any(chosen.get(k)!=job["referenceReceipt"].get(k) for k in ("sha256","sourceFrame","sourceImageSha256")):
        raise ValueError("Appearance keyframe differs from the identity reference")
    return result

def verified_keyframe_proof(folder,job,proof,*,generated=None):
    """Independently recreate expected pixel digests for actual call receipts."""
    from PIL import Image
    paths=verified_keyframes(folder,job)
    shape=native_shape(job["width"],job["height"])
    hashes={}
    for i,path in paths.items():
        with Image.open(path) as im:hashes[i]=hashlib.sha256(im.convert("RGB").resize(shape,Image.Resampling.LANCZOS).tobytes()).hexdigest()
    if proof.get("keyframeReceiptDigest")!=job["keyframeReceipt"]["digest"]:raise ValueError("Wan keyframe receipt digest differs")
    if proof.get("wanWindowPolicy")!=job.get("wanWindowPolicy"):raise ValueError("Wan window policy differs")
    rows=proof.get("windows",[]);windows=list(clip_windows(job["frames"],job.get("wanWindowPolicy")))
    if len(rows)!=len(windows):raise ValueError("Wan keyframe window count differs")
    continuity=job.get("wanWindowPolicy")==CONTINUITY_WINDOW_POLICY
    identity=job["keyframeReceipt"]["identityIndex"] if continuity else 0
    if continuity and proof.get("identityIndex")!=identity:
        raise ValueError("Wan identity reference index differs")
    history=[]
    for row,(start,end,skip,padded) in zip(rows,windows):
        offsets=keyframe_window_offsets(start,end,padded,skip=skip,indices=paths)
        expected=[dict(offset=offset,sourceIndex=index,mask=[0,0],pixelsSha256=hashes[index]) for offset,index in sorted(offsets.items())]
        if row.get("keyframeAnchors")!=expected or not row.get("otherMasksWhite") or row.get("referencePixelsSha256")!=hashes[identity]:
            raise ValueError("Wan call appearance endpoint or mask differs from pinned keyframe")
        if not continuity:continue
        expected=[dict(offset=i,sourceIndex=start+i,mask=[0,0],pixelsSha256=h) for i,h in enumerate(history)]
        if (row.get("start"),row.get("end"),row.get("skip"),row.get("historyAnchors"))!=(start,end,skip,expected):
            raise ValueError("Wan history does not match the preceding generated frames")
        # The inference pixels are native size. The returned PNG is resized,
        # so check the two digests separately rather than rounding a second time.
        tail=row.get("generatedHistory")
        required=list(range(end-1-HISTORY,end-1)) if end<job["frames"] else []
        if not isinstance(tail,list) or [v.get("sourceIndex") for v in tail]!=required:
            raise ValueError("Wan generated history indices differ")
        history=[]
        for item in tail:
            h=item.get("pixelsSha256")
            if not isinstance(h,str) or len(h)!=64:raise ValueError("Missing generated history pixels")
            history.append(h)
            if generated is not None:
                path=generated/f"{item['sourceIndex']:06d}.png"
                if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=item.get("pngSha256"):
                    raise ValueError("Saved Wan history frame differs from its generated output")
    return True

def verified_motion(folder,job,source=None):
    """Validate all transferred motion frames before weights or generation."""
    kind=job.get("referenceMotion")
    continuity=job.get("wanWindowPolicy")==CONTINUITY_WINDOW_POLICY
    if continuity and (kind!="depth" or not job.get("appearanceKeyframes")):
        raise ValueError("Wan continuity requires appearance keyframes and saved depth")
    if not kind:return None
    from PIL import Image
    receipt=job.get("motionReceipt") or {};source=source or folder/"source"
    if continuity:
        indices=validate_ray_keyframes(job["frames"],CONTINUITY_WINDOW_POLICY,job.get("rayKeyframes"))
        if receipt.get("wanWindowPolicy")!=CONTINUITY_WINDOW_POLICY or receipt.get("rayKeyframes")!=indices:
            raise ValueError("Saved motion keyframe schedule differs from recording")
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
                num_frames=padded,conditioning_scale=CONDITIONING_SCALE)

def anchor_proof(kwargs,offsets):
    return [dict(offset=o,sourceIndex=i,mask=list(kwargs["mask"][o].getextrema()),
                 pixelsSha256=hashlib.sha256(kwargs["video"][o].tobytes()).hexdigest())
            for o,i in sorted(offsets.items())]

def can_reside(torch,pipe,shape):
    """Use actual loaded dtypes and free VRAM, including the text encoder and VAE."""
    from itertools import chain
    try:
        free,_=torch.cuda.mem_get_info()
        weights=sum(t.numel()*t.element_size() for component in pipe.components.values()
                    if isinstance(component,torch.nn.Module)
                    for t in chain(component.parameters(),component.buffers()))
    except (AttributeError,RuntimeError,TypeError,ValueError):
        return False
    # Conservative heuristic for activations, VAE decoding and allocator slack
    # at the maximum 81-frame window. Scale up for wider aspect ratios.
    reserve=12*(1<<30)*max(1,shape[0]*shape[1]/(480*864))
    return weights>0 and free>=weights+reserve

class WanRunner:
    """One worker-local pipeline. Fall back once, without replaying saved windows."""
    def __init__(self,torch,load,shape,allow_resident):
        self.torch=torch
        self.load=load
        self.pipe=load()
        self.mode="cpu-offload"
        self.oom_fallback=False
        if allow_resident and can_reside(torch,self.pipe,shape):
            try:
                self.pipe.to("cuda")
                self.mode="cuda-resident"
            except torch.cuda.OutOfMemoryError:
                pass
            else:
                return
            self._recover()
        else:
            self.pipe.enable_model_cpu_offload()

    def _recover(self):
        # Run outside the exception handler so its traceback releases tensors.
        # A fresh scheduler and pipeline avoid partially transferred weights
        # and stale inference state after a mid-window allocation failure.
        import gc
        self.pipe=None
        gc.collect()
        self.torch.cuda.empty_cache()
        self.mode="cpu-offload"
        self.oom_fallback=True
        print("WAN CUDA memory exhausted, retrying with model CPU offload",flush=True)
        self.pipe=self.load(local_files_only=True)
        self.pipe.enable_model_cpu_offload()

    def __call__(self,seed,**kwargs):
        while True:
            generator=self.torch.Generator(device="cpu").manual_seed(seed)
            try:
                return self.pipe(generator=generator,**kwargs)
            except self.torch.cuda.OutOfMemoryError:
                if self.mode!="cuda-resident":raise
            self._recover()

def main(folder):
    import torch
    from PIL import Image
    from diffusers import AutoencoderKLWan,WanVideoToVideoPipeline,WanVACEPipeline
    from diffusers.schedulers.scheduling_unipc_multistep import UniPCMultistepScheduler
    if not torch.cuda.is_available():raise RuntimeError("CUDA unavailable")
    job=json.loads((folder/"manifest.json").read_text())
    windows=list(clip_windows(job["frames"],job.get("wanWindowPolicy")))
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
    def load(**options):
        vae=AutoencoderKLWan.from_pretrained(model,revision=revision,subfolder="vae",torch_dtype=torch.float32,use_safetensors=True,**options)
        pipe=cls.from_pretrained(model,revision=revision,vae=vae,torch_dtype=torch.bfloat16,use_safetensors=True,**options)
        pipe.scheduler=UniPCMultistepScheduler.from_config(pipe.scheduler.config,flow_shift=3.0)
        return pipe
    continuity=job.get("wanWindowPolicy")==CONTINUITY_WINDOW_POLICY
    runner=WanRunner(torch,load,native,continuity or job.get("wanWindowPolicy")==BALANCED_WINDOW_POLICY)
    prompt=job["promptText"]
    if job.get("sceneDescription"):prompt+=", "+job["sceneDescription"]
    receipts=[]
    previous=None
    history={}
    start_time=time.monotonic()
    for start,end,skip,padded in windows:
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
        anchor=None;anchors={};keyframe_offsets={};history_offsets={}
        if keyfiles:
            keyframe_offsets=keyframe_window_offsets(start,end,padded,skip=skip,indices=keyfiles)
            # Open each actual appearance anchor once, including a held tail.
            current={}
            for i in set(keyframe_offsets.values()):
                with Image.open(keyfiles[i]) as im:current[i]=im.convert("RGB").resize(native,Image.Resampling.LANCZOS)
            anchors={offset:current[i] for offset,i in keyframe_offsets.items()}
            if continuity and skip:
                history_offsets={o:start+o for o in range(HISTORY)}
                if set(history)!=set(history_offsets.values()):raise ValueError("Missing Wan motion history")
                anchors.update({o:history[i] for o,i in history_offsets.items()})
            anchor_index=None
        elif job.get("productionVideo") and start>0:
            if previous is None:raise ValueError("Missing generated overlap frame")
            anchor_index=0;anchor=previous
        kwargs=conditioning(inputs,reference,padded,native,motion=motion,anchor_index=anchor_index,anchor=anchor,anchors=anchors)
        if reference is not None:
            print(f"WAN_CONDITIONING reference_images={len(kwargs['reference_images'])} video_frames={len(kwargs['video'])} masks={len(kwargs['mask'])} anchor_index={anchor_index} anchor_mask={kwargs['mask'][anchor_index].getextrema() if anchor_index is not None else None}",flush=True)
        result=runner(job["seed"],**kwargs,prompt=prompt,width=native[0],height=native[1],
                      num_inference_steps=STEPS,guidance_scale=GUIDANCE_SCALE,output_type="pil",
                      callback_on_step_end=progress).frames[0]
        if len(result)<end-start:raise ValueError("Native output shorter than requested clip")
        previous=result[end-start-1].convert("RGB")
        if previous.size!=native:raise ValueError("Native window output dimensions differ")
        if reference is not None:
            row=dict(start=start,end=end,conditioningFrames=len(kwargs["video"]),referenceImages=len(kwargs["reference_images"]),masks=len(kwargs["mask"]),outputFrames=len(result),wanMemoryMode=runner.mode)
            if keyframe_offsets:
                row.update(keyframeAnchors=anchor_proof(kwargs,keyframe_offsets),
                           otherMasksWhite=all(mask.getextrema()==(255,255) for i,mask in enumerate(kwargs["mask"]) if i not in anchors),
                           referencePixelsSha256=hashlib.sha256(kwargs["reference_images"][0].tobytes()).hexdigest())
                if continuity:
                    row.update(skip=skip,historyAnchors=anchor_proof(kwargs,history_offsets),generatedHistory=[])
            elif motion:
                row.update(anchorIndex=anchor_index,otherMasksWhite=all(mask.getextrema()==(255,255) for i,mask in enumerate(kwargs["mask"]) if i!=anchor_index))
                if anchor_index is not None:
                    row.update(anchorMask=list(kwargs["mask"][anchor_index].getextrema()),anchorPixelsSha256=hashlib.sha256(kwargs["video"][anchor_index].tobytes()).hexdigest(),referencePixelsSha256=hashlib.sha256(kwargs["reference_images"][0].tobytes()).hexdigest())
            row["lastPixelsSha256"]=hashlib.sha256(previous.tobytes()).hexdigest()
            receipts.append(row)
        history={}
        for offset in range(skip,end-start):
            i=start+offset
            rgb=result[offset].convert("RGB")
            tmp=out/f"{i:06d}.tmp";rgb.resize(full,Image.Resampling.LANCZOS).save(tmp,format="PNG")
            if continuity and end<job["frames"] and end-1-HISTORY<=i<end-1:
                if rgb.size!=native:raise ValueError("Wan history frame dimensions differ")
                history[i]=rgb
                row["generatedHistory"].append(dict(sourceIndex=i,pixelsSha256=hashlib.sha256(rgb.tobytes()).hexdigest(),
                                                    pngSha256=hashlib.sha256(tmp.read_bytes()).hexdigest()))
            tmp.replace(out/f"{i:06d}.png")
            print(f"FRAME {i+1}/{job['frames']}",flush=True)
    if reference is not None:
        receipt=dict(referenceSha256=job["referenceReceipt"]["sha256"],model=model,revision=revision,sourceFrames=job["frames"],windows=receipts,numInferenceSteps=STEPS,guidanceScale=GUIDANCE_SCALE,conditioningScale=CONDITIONING_SCALE,inferenceSeconds=round(time.monotonic()-start_time,3))
        receipt.update(wanMemoryMode=runner.mode,wanOomFallback=runner.oom_fallback)
        if job.get("wanWindowPolicy") is not None:receipt["wanWindowPolicy"]=job["wanWindowPolicy"]
        if motion:receipt.update(motionMode=motion["kind"],motionReceiptDigest=motion["digest"])
        if keyfiles:receipt["keyframeReceiptDigest"]=job["keyframeReceipt"]["digest"]
        if continuity:receipt["identityIndex"]=job["keyframeReceipt"]["identityIndex"]
        temp=folder/"reference-inference-receipt.tmp"
        temp.write_text(json.dumps(receipt));temp.replace(folder/"reference-inference-receipt.json")
if __name__=="__main__":main(Path(sys.argv[1]))
