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

def conditioning(inputs,reference,padded,shape):
    # VACE encodes RGB video and an independently encoded reference image.
    # White masks request regeneration, rather than preserving original pixels.
    if reference is None:return dict(video=inputs,strength=STRENGTH)
    from PIL import Image
    return dict(video=inputs,reference_images=[reference],
                mask=[Image.new("L",shape,255) for _ in range(padded)],
                num_frames=padded,conditioning_scale=1.)

def main(folder):
    import torch
    from PIL import Image
    from diffusers import AutoencoderKLWan,WanVideoToVideoPipeline,WanVACEPipeline
    from diffusers.schedulers.scheduling_unipc_multistep import UniPCMultistepScheduler
    if not torch.cuda.is_available():raise RuntimeError("CUDA unavailable")
    job=json.loads((folder/"manifest.json").read_text())
    ref_file=verified_reference(folder,job)
    out=folder/"generated";out.mkdir(exist_ok=True)
    native=native_shape(job["width"],job["height"]);full=(job["width"],job["height"])
    reference=None
    if ref_file:
        with Image.open(ref_file) as im:reference=im.convert("RGB").resize(native,Image.Resampling.LANCZOS)
        model,revision,cls=REFERENCE_MODEL,REFERENCE_REVISION,WanVACEPipeline
        print("WAN_REFERENCE "+job["referenceReceipt"]["sha256"]+" RGB_VIDEO true",flush=True)
    else:model,revision,cls=MODEL,REVISION,WanVideoToVideoPipeline
    vae=AutoencoderKLWan.from_pretrained(model,revision=revision,subfolder="vae",torch_dtype=torch.float32,use_safetensors=True)
    pipe=cls.from_pretrained(model,revision=revision,vae=vae,torch_dtype=torch.bfloat16,use_safetensors=True)
    pipe.scheduler=UniPCMultistepScheduler.from_config(pipe.scheduler.config,flow_shift=3.0)
    pipe.enable_model_cpu_offload()
    prompt=job["promptText"]
    if job.get("sceneDescription"):prompt+=", "+job["sceneDescription"]
    receipts=[]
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
        kwargs=conditioning(inputs,reference,padded,native)
        if reference is not None:
            print(f"WAN_CONDITIONING reference_images={len(kwargs['reference_images'])} video_frames={len(kwargs['video'])} masks={len(kwargs['mask'])}",flush=True)
        result=pipe(**kwargs,prompt=prompt,width=native[0],height=native[1],
                    num_inference_steps=STEPS,guidance_scale=5.,
                    generator=torch.Generator(device="cpu").manual_seed(job["seed"]),output_type="pil",
                    callback_on_step_end=progress).frames[0]
        if len(result)<end-start:raise ValueError("Native output shorter than requested clip")
        if reference is not None:receipts.append(dict(start=start,end=end,conditioningFrames=len(kwargs["video"]),referenceImages=len(kwargs["reference_images"]),masks=len(kwargs["mask"]),outputFrames=len(result)))
        for offset in range(skip,end-start):
            i=start+offset
            tmp=out/f"{i:06d}.tmp";result[offset].convert("RGB").resize(full,Image.Resampling.LANCZOS).save(tmp,format="PNG")
            tmp.replace(out/f"{i:06d}.png")
            print(f"FRAME {i+1}/{job['frames']}",flush=True)
    if reference is not None:
        receipt=dict(referenceSha256=job["referenceReceipt"]["sha256"],model=model,revision=revision,sourceFrames=job["frames"],windows=receipts,inferenceSeconds=round(time.monotonic()-start_time,3))
        temp=folder/"reference-inference-receipt.tmp"
        temp.write_text(json.dumps(receipt));temp.replace(folder/"reference-inference-receipt.json")
if __name__=="__main__":main(Path(sys.argv[1]))
