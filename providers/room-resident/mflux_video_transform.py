"""One native model instance across a clip; motion-aligned temporal initialization."""
import argparse,json,sys
from pathlib import Path
from types import SimpleNamespace
import cv2
import numpy as np
from PIL import Image
from mflux_control_transform import generate
from hf_loras import layers

def temporal_input(previous_source,current_source,previous_result,amount):
    """Backward flow maps current pixels to the previous frame. Forward/backward
    consistency and source photometry reduce propagation through occlusions."""
    if amount==0:return current_source
    prev=cv2.cvtColor(previous_source,cv2.COLOR_RGB2GRAY);cur=cv2.cvtColor(current_source,cv2.COLOR_RGB2GRAY)
    kwargs=dict(pyr_scale=.5,levels=4,winsize=21,iterations=4,poly_n=7,poly_sigma=1.5,flags=0)
    back=cv2.calcOpticalFlowFarneback(cur,prev,None,**kwargs)
    forward=cv2.calcOpticalFlowFarneback(prev,cur,None,**kwargs)
    h,w=cur.shape;y,x=np.mgrid[:h,:w].astype(np.float32)
    mapping=np.dstack((x+back[:,:,0],y+back[:,:,1]))
    def warp(a):return cv2.remap(a,mapping,None,cv2.INTER_LINEAR,borderMode=cv2.BORDER_CONSTANT)
    consistent=np.linalg.norm(back+warp(forward),axis=2)
    photometry=np.mean(np.abs(warp(previous_source).astype(np.float32)-current_source.astype(np.float32)),axis=2)
    valid=(mapping[:,:,0]>=0)&(mapping[:,:,0]<w-1)&(mapping[:,:,1]>=0)&(mapping[:,:,1]<h-1)
    alpha=(amount*np.exp(-consistent/2)*np.exp(-photometry/30)*valid)[:,:,None]
    return np.clip(current_source*(1-alpha)+warp(previous_result)*alpha,0,255).astype(np.uint8)

def main(folder,model_path,adapter=None):
    import mlx.core as mx
    from mflux.models.common.config.model_config import ModelConfig
    from mflux.models.z_image.variants.controlnet.z_image_turbo_controlnet import ZImageTurboControlnet
    job=json.loads((folder/"manifest.json").read_text());source=folder/"source";out=folder/"generated";out.mkdir(exist_ok=True)
    mx.set_default_device(mx.gpu)
    mx.set_cache_limit(int(2e9))
    controls=job.get('useControls',True)
    selected=layers(folder,job,adapter)
    common=dict(model_path=str(model_path),quantize=4,lora_paths=[x[0] for x in selected] or None,lora_scales=[x[1] for x in selected] or None)
    if controls:model=ZImageTurboControlnet(model_config=ModelConfig.z_image_turbo_controlnet_union_2_1(),**common)
    else:
        from mflux.models.z_image import ZImage
        model=ZImage(model_config=ModelConfig.z_image_turbo(),**common)
    shape=(job["width"],job["height"])
    def rgb(path):return np.array(Image.open(path).convert("RGB").resize(shape,Image.Resampling.LANCZOS))
    for i in range(job["frames"]):
        result=out/f"{i:06d}.png"
        current=rgb(source/f"{i:06d}.png")
        if result.exists():
            with Image.open(result) as im:im.verify()
        else:
            if i:
                current=temporal_input(rgb(source/f"{i-1:06d}.png"),current,rgb(out/f"{i-1:06d}.png"),job["temporalStrength"])
            init=folder/"initial.png";Image.fromarray(current).save(init)
            args=SimpleNamespace(image=init,depth=source/f"{i:06d}.depth.png",pose=source/f"{i:06d}.pose.png",depth_strength=job["depthStrength"],pose_strength=job["poseStrength"],width=shape[0],height=shape[1],seed=job["seed"],steps=job["steps"],strength=job["strength"],prompt=job["prompt"])
            if controls:img=generate(model,args)
            else:img=model.generate_image(seed=job['seed'],prompt=job['prompt'],num_inference_steps=job['steps'],height=shape[1],width=shape[0],image_path=init,image_strength=job['strength'])
            tmp=out/'partial.png';img.save(path=str(tmp),export_json_metadata=False)
            tmp.replace(result)
        print(f"FRAME {i+1}/{job['frames']}",flush=True)
        if i+1<job["frames"] and (folder/"yield-model-slot").is_file():return 75
    return 0
if __name__=="__main__":raise SystemExit(main(Path(sys.argv[1]),Path(sys.argv[2]),Path(sys.argv[3]) if len(sys.argv)>3 else None))
