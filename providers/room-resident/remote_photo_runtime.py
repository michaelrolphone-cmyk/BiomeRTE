"""One native Z-Image still, identical frozen input/prompt/ordered LoRAs."""
import hashlib,json,os,sys
from pathlib import Path
from types import SimpleNamespace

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

def prepare_models(folder):
    """Resolve and verify model repositories before native MLX imports."""
    from huggingface_hub import snapshot_download,HfApi
    folder=Path(folder);job=json.loads((folder/"photo-manifest.json").read_text())
    model_path=Path(snapshot_download(repo_id=BASE_REPO,revision=BASE_REVISION,token=False))
    if model_path.name!=BASE_REVISION:raise ValueError("Unexpected base model revision")
    if job.get("controls"):
        if HfApi().model_info(CONTROL_REPO,revision="main",token=False).sha!=CONTROL_REVISION:
            raise ValueError("Pinned ControlNet revision differs from native default; preserving local fallback")
        cp=Path(snapshot_download(repo_id=CONTROL_REPO,revision="main",allow_patterns=["*.json",CONTROL_FILE],token=False))
        if cp.name!=CONTROL_REVISION or digest(cp/CONTROL_FILE)!=CONTROL_SHA:
            raise ValueError("ControlNet weights do not match the frozen version")
    (folder/"model-location.json").write_text(json.dumps({"base":str(model_path),"baseRevision":BASE_REVISION,"controlRevision":CONTROL_REVISION if job.get("controls") else None}))

def main(folder):
    from PIL import Image
    import mlx.core as mx
    from mflux.models.common.config.model_config import ModelConfig
    folder=Path(folder);manifest=folder/"photo-manifest.json";job=json.loads(manifest.read_text())
    source=exact_file(folder,job["input"])
    layers=[(str(exact_file(folder,r)),r["scale"]) for r in job["layers"]]
    controls={k:exact_file(folder,v) for k,v in job.get("controls",{}).items()}
    for p in [source,*controls.values()]:
        with Image.open(p) as im:im.verify()
    mx.set_default_device(mx.gpu)
    mx.eval(mx.ones((32,32))@mx.ones((32,32)))
    mx.set_cache_limit(int(2e9))
    if os.environ.get("HF_HUB_OFFLINE")!="1":raise ValueError("Native inference requires verified offline model cache")
    loc=json.loads((folder/"model-location.json").read_text());model_path=Path(loc["base"])
    if loc["baseRevision"]!=BASE_REVISION or model_path.name!=BASE_REVISION or not model_path.is_dir():raise ValueError("Pinned base missing")
    common=dict(model_path=str(model_path),quantize=4,lora_paths=[p for p,_ in layers] or None,lora_scales=[s for _,s in layers] or None)
    if controls:
        if loc["controlRevision"]!=CONTROL_REVISION:raise ValueError("Pinned ControlNet missing")
        from mflux.models.z_image.variants.controlnet.z_image_turbo_controlnet import ZImageTurboControlnet
        from mflux_control_transform import generate
        model=ZImageTurboControlnet(model_config=ModelConfig.z_image_turbo_controlnet_union_2_1(),**common)
        image=generate(model,SimpleNamespace(image=source,depth=controls["depth"],pose=controls["pose"],
            depth_strength=job["depthStrength"],pose_strength=job["poseStrength"],width=job["width"],height=job["height"],
            seed=job["seed"],steps=job["steps"],strength=job["strength"],prompt=job["prompt"]))
    else:
        from mflux.models.z_image import ZImage
        model=ZImage(model_config=ModelConfig.z_image_turbo(),**common)
        image=model.generate_image(seed=job["seed"],prompt=job["prompt"],num_inference_steps=job["steps"],
            height=job["height"],width=job["width"],image_path=source,image_strength=job["strength"])
    temp=folder/"result.partial.png";result=folder/"result.png"
    image.image.save(temp,format="PNG")
    with Image.open(temp) as im:
        if im.size!=(job["width"],job["height"]):raise ValueError("Still output dimensions differ")
        im.verify()
    temp.replace(result)
    receipt=dict(manifestSHA256=digest(manifest),resultSHA256=digest(result),bytes=result.stat().st_size,
                 resolution=[job["width"],job["height"]],baseRevision=BASE_REVISION,
                 controlRevision=CONTROL_REVISION if controls else None,layers=job["layers"],backend="rented-cuda")
    out=folder/"photo-result-receipt.json";tmp=out.with_suffix(".tmp")
    tmp.write_text(json.dumps(receipt,separators=(",",":")));tmp.replace(out)
    print("PHOTO_RESULT_VERIFIED",flush=True)

if __name__=="__main__":
    (prepare_models if len(sys.argv)>2 and sys.argv[2]=="prepare" else main)(Path(sys.argv[1]))
