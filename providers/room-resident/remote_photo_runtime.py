"""One native Z-Image still, identical frozen input/prompt/ordered LoRAs."""
import hashlib,json,os,sys,subprocess,time
from pathlib import Path
from types import SimpleNamespace
import photo_capacity

BASE_REPO="filipstrand/Z-Image-Turbo-mflux-4bit"
BASE_REVISION="b3a8f31115a11f2f9e2fa0bfbc8d78dcc3e6568b"
CONTROL_REPO="alibaba-pai/Z-Image-Turbo-Fun-Controlnet-Union-2.1"
CONTROL_REVISION="5155fc56d17821007d6f62ac192c09e0f0e72016"
CONTROL_FILE="Z-Image-Turbo-Fun-Controlnet-Union-2.1.safetensors"
CONTROL_SHA="7f611e6d52b133f64b84bef2549fcb84589a766b8255954f96ea34684f52b633"

def digest(path):
    with Path(path).open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def exact_file(folder,row):
    path=folder/row["file"]
    if path.parent!=folder or not path.is_file() or path.stat().st_size!=row["bytes"] or digest(path)!=row["sha256"]:
        raise ValueError("Frozen still input checksum differs")
    return path

def record_progress(folder,phase,**fields):
    """Durable, private-safe native stage and measured memory receipt."""
    path=Path(folder)/"photo-progress.json";tmp=path.with_suffix(".tmp")
    try: previous=json.loads(path.read_text())
    except (OSError,ValueError):previous={}
    tmp.write_text(json.dumps(dict(previous,phase=phase,updated=time.time(),**fields),separators=(",",":"),allow_nan=False))
    tmp.replace(path)

def measured_memory(mx):
    stats={k:int(fn()) for k,fn in (("activeBytes",mx.get_active_memory),("cacheBytes",mx.get_cache_memory),("peakBytes",mx.get_peak_memory))}
    try:
        result=subprocess.run(["nvidia-smi","--query-gpu=memory.used,memory.free,memory.total","--format=csv,noheader,nounits"],capture_output=True,text=True,timeout=3)
        rows=result.stdout.strip().splitlines()
        if result.returncode==0 and len(rows)==1:
            used,free,total=map(int,rows[0].split(","))
            stats.update(gpuUsedMiB=used,gpuFreeMiB=free,gpuTotalMiB=total)
    except (OSError,ValueError,subprocess.TimeoutExpired):pass
    return stats

def still_memory_lifecycle(mx,model,folder):
    """Use the installed MFLUX native callback, not modified vendor code.

    The ordinary Z-Image CLI always registers MemorySaver and drops its
    encoded text model. This job is exactly one still, so it can also drop
    the transformer after the final real denoise, before independent VAE
    decode. Preserve the pinned baked LoRAs, full text encoder, default
    precision and spatial resolution. Passing cache_limit_bytes=None does
    NOT implicitly enable tiled VAE, unlike the CLI's --low-ram option.
    """
    from mflux.callbacks.instances.memory_saver import MemorySaver
    class StillMemorySaver(MemorySaver):
        def call_before_loop(self,seed,prompt,latents,config,canny_image=None,depth_image=None,control_images=None):
            # Native PromptEncoder populates an evaluated prompt_cache.
            # Ensure the initial image latents have also materialized.
            mx.eval(latents,*(getattr(model,"prompt_cache",None) or {}).values())
            before=measured_memory(mx)
            super().call_before_loop(seed=seed,prompt=prompt,latents=latents,config=config,canny_image=canny_image,depth_image=depth_image,control_images=control_images)
            total=config.num_inference_steps-config.init_time_step
            record_progress(folder,"denoise",stepsCompleted=0,totalSteps=total,memoryBeforeEncoderRelease=before,memory=measured_memory(mx),textEncoderReleased=getattr(model,"text_encoder",None) is None)

        def call_in_loop(self,t,seed,prompt,latents,config,time_steps):
            # Native ZImage subsequently evaluates this same array; evaluating
            # once here gives the true completed-step boundary and peak.
            mx.eval(latents)
            super().call_in_loop(t=t,seed=seed,prompt=prompt,latents=latents,config=config,time_steps=time_steps)
            total=config.num_inference_steps-config.init_time_step
            record_progress(folder,"denoise",stepsCompleted=int(t)-config.init_time_step+1,totalSteps=total,memory=measured_memory(mx),textEncoderReleased=getattr(model,"text_encoder",None) is None)

        def call_after_loop(self,seed,prompt,latents,config):
            mx.eval(latents)
            before=measured_memory(mx)
            super().call_after_loop(seed=seed,prompt=prompt,latents=latents,config=config)
            total=config.num_inference_steps-config.init_time_step
            record_progress(folder,"decode",stepsCompleted=total,totalSteps=total,memoryBeforeTransformerRelease=before,memory=measured_memory(mx),transformerReleased=getattr(model,"transformer",None) is None)
    return StillMemorySaver(model=model,keep_transformer=False,cache_limit_bytes=None,num_seeds=1,keep_text_encoder=False)

def check_device(folder,*,native=False):
    folder=Path(folder)
    capacity=json.loads((folder/"photo-capacity.json").read_text())
    record_progress(folder,"checking-gpu")
    reply=subprocess.run(["nvidia-smi","--query-gpu=memory.total,memory.free,compute_cap","--format=csv,noheader,nounits"],capture_output=True,text=True,check=True)
    device=photo_capacity.parse_device(reply.stdout)
    photo_capacity.validate_device(capacity,device)
    if native:
        import mlx.core as mx
        mx.set_default_device(mx.gpu)
        a=mx.ones((32,32),dtype=mx.bfloat16);b=a@a;mx.eval(b)
        if not mx.all(b==32).item():raise RuntimeError("Native BF16 GPU preflight produced incorrect result")
    record_progress(folder,"gpu-ready",gpuCapacity=device)

def prepare_models(folder):
    """Resolve and verify model repositories before native MLX imports."""
    from huggingface_hub import snapshot_download,HfApi
    folder=Path(folder);job=json.loads((folder/"photo-manifest.json").read_text())
    record_progress(folder,"fetching-model")
    model_path=Path(snapshot_download(repo_id=BASE_REPO,revision=BASE_REVISION,token=False))
    if model_path.name!=BASE_REVISION:raise ValueError("Unexpected base model revision")
    if job.get("controls"):
        if HfApi().model_info(CONTROL_REPO,revision="main",token=False).sha!=CONTROL_REVISION:
            raise ValueError("Pinned ControlNet revision differs from native default; preserving local fallback")
        cp=Path(snapshot_download(repo_id=CONTROL_REPO,revision="main",allow_patterns=["*.json",CONTROL_FILE],token=False))
        if cp.name!=CONTROL_REVISION or digest(cp/CONTROL_FILE)!=CONTROL_SHA:
            raise ValueError("ControlNet weights do not match the frozen version")
    (folder/"model-location.json").write_text(json.dumps({"base":str(model_path),"baseRevision":BASE_REVISION,"controlRevision":CONTROL_REVISION if job.get("controls") else None}))
    record_progress(folder,"model-ready")

def main(folder):
    from PIL import Image
    from mflux_control_transform import prepare_still_inputs
    import mlx.core as mx
    from mflux.models.common.config.model_config import ModelConfig
    folder=Path(folder);manifest=folder/"photo-manifest.json";job=json.loads(manifest.read_text())
    source=exact_file(folder,job["input"])
    layers=[(str(exact_file(folder,r)),r["scale"]) for r in job["layers"]]
    controls={k:exact_file(folder,v) for k,v in job.get("controls",{}).items()}
    for p in [source,*controls.values()]:
        with Image.open(p) as im:im.verify()
    # Leave the original inputs and requested viewport untouched. Use the
    # same grid for every image, control and denoising pass as on the Mac.
    requested=[job["width"],job["height"]]
    job,prepared=prepare_still_inputs(job,folder,source,controls)
    source=prepared.pop("image")
    controls=prepared
    mx.set_default_device(mx.gpu)
    mx.eval(mx.ones((32,32))@mx.ones((32,32)))
    mx.set_cache_limit(int(2e9));mx.clear_cache();mx.reset_peak_memory()
    record_progress(folder,"loading-model",memory=measured_memory(mx))
    if os.environ.get("HF_HUB_OFFLINE")!="1":raise ValueError("Native inference requires verified offline model cache")
    loc=json.loads((folder/"model-location.json").read_text());model_path=Path(loc["base"])
    if loc["baseRevision"]!=BASE_REVISION or model_path.name!=BASE_REVISION or not model_path.is_dir():raise ValueError("Pinned base missing")
    common=dict(model_path=str(model_path),quantize=4,lora_paths=[p for p,_ in layers] or None,lora_scales=[s for _,s in layers] or None)
    if controls:
        if loc["controlRevision"]!=CONTROL_REVISION:raise ValueError("Pinned ControlNet missing")
        from mflux.models.z_image.variants.controlnet.z_image_turbo_controlnet import ZImageTurboControlnet
        from mflux_control_transform import generate
        model=ZImageTurboControlnet(model_config=ModelConfig.z_image_turbo_controlnet_union_2_1(),**common)
        lifecycle=still_memory_lifecycle(mx,model,folder)
        record_progress(folder,"encoding",memory=measured_memory(mx))
        image=generate(model,SimpleNamespace(image=source,depth=controls["depth"],pose=controls["pose"],
            depth_strength=job["depthStrength"],pose_strength=job["poseStrength"],width=job["width"],height=job["height"],
            seed=job["seed"],steps=job["steps"],strength=job["strength"],prompt=job["prompt"]),lifecycle=lifecycle)
    else:
        from mflux.models.z_image import ZImage
        model=ZImage(model_config=ModelConfig.z_image_turbo(),**common)
        model.callbacks.register(still_memory_lifecycle(mx,model,folder))
        record_progress(folder,"encoding",memory=measured_memory(mx))
        image=model.generate_image(seed=job["seed"],prompt=job["prompt"],num_inference_steps=job["steps"],
            height=job["height"],width=job["width"],image_path=source,image_strength=job["strength"])
    record_progress(folder,"verifying-output",memory=measured_memory(mx))
    temp=folder/"result.partial.png";result=folder/"result.png"
    image.image.save(temp,format="PNG")
    with Image.open(temp) as im:
        if im.size!=(job["width"],job["height"]):raise ValueError("Still output dimensions differ")
        im.verify()
    temp.replace(result)
    receipt=dict(manifestSHA256=digest(manifest),resultSHA256=digest(result),bytes=result.stat().st_size,
                 requestedResolution=requested,resolution=[job["width"],job["height"]],baseRevision=BASE_REVISION,
                 controlRevision=CONTROL_REVISION if controls else None,layers=job["layers"],backend="rented-cuda")
    out=folder/"photo-result-receipt.json";tmp=out.with_suffix(".tmp")
    tmp.write_text(json.dumps(receipt,separators=(",",":")));tmp.replace(out)
    record_progress(folder,"verified-output",memory=measured_memory(mx))
    print("PHOTO_RESULT_VERIFIED",flush=True)

if __name__=="__main__":
    folder=Path(sys.argv[1])
    mode=sys.argv[2] if len(sys.argv)>2 else "generate"
    if mode=="device":check_device(folder)
    elif mode=="native-device":check_device(folder,native=True)
    elif mode=="prepare":prepare_models(folder)
    else:
        try:main(folder)
        except Exception:
            # Even failed allocation gets a final best-effort measured receipt.
            try:
                import mlx.core as mx
                path=folder/"photo-progress.json"
                phase=json.loads(path.read_text()).get("phase","loading-model") if path.exists() else "loading-model"
                record_progress(folder,phase,memory=measured_memory(mx),nativeFailed=True)
            except Exception:pass
            raise
