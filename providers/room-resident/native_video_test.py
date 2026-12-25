"""Native RGB video-to-video comparison, independent of Z-Image adapters."""
import json,math,sys
from pathlib import Path

MODEL="Wan-AI/Wan2.1-T2V-1.3B-Diffusers"
REVISION="0fad780a534b6463e45facd96134c9f345acfa5b"
WINDOW=81 # Wan's documented 81-frame native generation window.
STEPS=30
STRENGTH=.45

def clip_windows(count):
    # Entire input is represented exactly once after one-frame overlaps.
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

def main(folder):
    import torch
    from PIL import Image
    from diffusers import AutoencoderKLWan,WanVideoToVideoPipeline
    from diffusers.schedulers.scheduling_unipc_multistep import UniPCMultistepScheduler
    if not torch.cuda.is_available():raise RuntimeError("CUDA unavailable")
    job=json.loads((folder/"manifest.json").read_text())
    out=folder/"generated";out.mkdir(exist_ok=True)
    native=native_shape(job["width"],job["height"]);full=(job["width"],job["height"])
    vae=AutoencoderKLWan.from_pretrained(MODEL,revision=REVISION,subfolder="vae",torch_dtype=torch.float32,use_safetensors=True)
    pipe=WanVideoToVideoPipeline.from_pretrained(MODEL,revision=REVISION,vae=vae,torch_dtype=torch.bfloat16,use_safetensors=True)
    pipe.scheduler=UniPCMultistepScheduler.from_config(pipe.scheduler.config,flow_shift=3.0)
    pipe.enable_model_cpu_offload()
    # Do not send a learned Z-Image trigger to an unrelated model.
    prompt=job["promptText"]
    if job.get("sceneDescription"):prompt+=", "+job["sceneDescription"]
    for start,end,skip,padded in clip_windows(job["frames"]):
        inputs=[]
        for i in range(start,end):
            with Image.open(folder/"source"/f"{i:06d}.png") as im:
                inputs.append(im.convert("RGB").resize(native,Image.Resampling.LANCZOS))
        inputs.extend([inputs[-1]]*(padded-len(inputs)))
        def progress(pipe,step,timestep,kwargs):
            print(f"WAN {start}:{end} STEP {step+1}",flush=True)
            return kwargs
        result=pipe(video=inputs,prompt=prompt,width=native[0],height=native[1],
                    strength=STRENGTH,num_inference_steps=STEPS,guidance_scale=5.,
                    generator=torch.Generator(device="cpu").manual_seed(job["seed"]),output_type="pil",
                    callback_on_step_end=progress).frames[0]
        if len(result)<end-start:raise ValueError("Native output shorter than requested clip")
        for offset in range(skip,end-start):
            i=start+offset
            tmp=out/f"{i:06d}.tmp";result[offset].convert("RGB").resize(full,Image.Resampling.LANCZOS).save(tmp,format="PNG")
            tmp.replace(out/f"{i:06d}.png")
            print(f"FRAME {i+1}/{job['frames']}",flush=True)
if __name__=="__main__":main(Path(sys.argv[1]))
