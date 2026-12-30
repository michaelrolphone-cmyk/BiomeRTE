"""Z-Image Union ControlNet with native img2img and already-rendered hints.

The installed CLI's Union command is text-to-image and preprocesses every
control with external detectors. Combine the native image-latent initializer
with the native Union residual loop instead, consuming aligned hint pixels.
"""
from __future__ import annotations
import argparse
import os
from pathlib import Path

def still_grid(width,height):
    # MFLUX Z-Image's latent grid rounds each requested side down to 16.
    # Keep the gallery's requested dimensions independent of the model grid.
    if type(width) is not int or type(height) is not int or min(width,height)<16:
        raise ValueError("Invalid photo dimensions")
    return width//16*16,height//16*16


def prepare_still_inputs(job,path,source,controls):
    """Prepare explicit grid-aligned model inputs without altering the capture."""
    from PIL import Image,ImageOps
    width,height=still_grid(job["width"],job["height"])
    desired=(job["width"],job["height"])
    source=Path(source)
    prepared={"image":source}
    if controls:prepared.update(controls)
    if (width,height)!=desired:
        for kind,original in list(prepared.items()):
            target=path/("inference-"+kind+".png")
            with Image.open(original) as im:
                rgb=im.convert("RGB")
                fitted=ImageOps.fit(rgb,(width,height),method=Image.Resampling.LANCZOS)
                tmp=target.with_name("."+target.name+".tmp")
                fitted.save(tmp,format="PNG")
                os.replace(tmp,target)
            prepared[kind]=target
    return dict(job,width=width,height=height),prepared


def encode_prepared_hints(vae,controls,width,height,control_in_dim):
    import mlx.core as mx
    from PIL import Image
    from mflux.models.z_image.latent_creator import ZImageLatentCreator
    from mflux.utils.image_util import ImageUtil
    result=[]
    for path,strength in controls:
        with Image.open(path) as source:
            image=source.convert("RGB").resize((width,height),Image.Resampling.LANCZOS)
        latent=vae.encode(ImageUtil.to_array(image))
        latent=ZImageLatentCreator.pack_latents(latent,height=height,width=width)
        if latent.shape[0]>control_in_dim:raise ValueError("Prepared control channels exceed native ControlNet capacity")
        if latent.shape[0]<control_in_dim:
            latent=mx.concatenate([latent,mx.zeros((control_in_dim-latent.shape[0],*latent.shape[1:]),dtype=latent.dtype)],axis=0)
        mx.eval(latent)
        result.append((latent,float(strength)))
    return result

def merge_residuals(model,latents,t,sigmas,text,controls):
    merged={}
    for control,scale in controls:
        samples=model.controlnet(x=latents,t=t,sigmas=sigmas,cap_feats=text,control_context=control,conditioning_scale=scale)
        for key,value in samples.items():merged[key]=merged[key]+value if key in merged else value
    return merged

def generate(model,args,*,lifecycle=None):
    import mlx.core as mx
    from mflux.models.common.config.config import Config
    from mflux.models.common.latent_creator.latent_creator import Img2Img,LatentCreator
    from mflux.models.common.vae.vae_util import VAEUtil
    from mflux.models.z_image.latent_creator import ZImageLatentCreator
    from mflux.models.z_image.model.z_image_text_encoder.prompt_encoder import PromptEncoder
    from mflux.utils.image_util import ImageUtil
    config=Config(model_config=model.model_config,width=args.width,height=args.height,guidance=0.,scheduler="linear",
                  num_inference_steps=args.steps,image_path=args.image,image_strength=args.strength)
    latents=LatentCreator.create_for_txt2img_or_img2img(seed=args.seed,width=config.width,height=config.height,
              img2img=Img2Img(vae=model.vae,latent_creator=ZImageLatentCreator,image_path=config.image_path,
                           sigmas=config.scheduler.sigmas,init_time_step=config.init_time_step,tiling_config=model.tiling_config))
    text=PromptEncoder.encode_prompt(prompt=args.prompt,tokenizer=model.tokenizers["z_image"],text_encoder=model.text_encoder,prompt_cache=getattr(model,"prompt_cache",None))
    mx.eval(latents,text);mx.clear_cache()
    controls=encode_prepared_hints(model.vae,[(args.depth,args.depth_strength),(args.pose,args.pose_strength)],
                                   config.width,config.height,model.controlnet.config.control_in_dim)
    if lifecycle is not None:lifecycle.call_before_loop(seed=args.seed,prompt=args.prompt,latents=latents,config=config)
    for t in config.time_steps:
        merged=merge_residuals(model,latents,t,config.scheduler.sigmas,text,controls)
        noise=model.transformer(timestep=t,x=latents,cap_feats=text,sigmas=config.scheduler.sigmas,controlnet_block_samples=merged)
        latents=config.scheduler.step(noise=noise,timestep=t,latents=latents)
        mx.eval(latents)
        del merged,noise
        if lifecycle is not None:lifecycle.call_in_loop(t=t,seed=args.seed,prompt=args.prompt,latents=latents,config=config,time_steps=config.time_steps)
    del controls,text
    if lifecycle is not None:lifecycle.call_after_loop(seed=args.seed,prompt=args.prompt,latents=latents,config=config)
    mx.clear_cache()
    latents=ZImageLatentCreator.unpack_latents(latents,config.height,config.width)
    decoded=VAEUtil.decode(vae=model.vae,latent=latents,tiling_config=model.tiling_config)
    return ImageUtil.to_image(decoded_latents=decoded,config=config,seed=args.seed,prompt=args.prompt,
        quantization=model.bits,lora_paths=model.lora_paths,lora_scales=model.lora_scales,image_path=config.image_path,
        image_strength=config.image_strength,controlnet_image_path=str(args.depth),generation_time=config.time_steps.format_dict["elapsed"],
        generation_parameters={"prepared_depth":str(args.depth),"prepared_pose":str(args.pose),"depth_strength":args.depth_strength,"pose_strength":args.pose_strength})

def main():
    parser=argparse.ArgumentParser()
    for key in ("model","image","depth","pose","output"):parser.add_argument("--"+key,required=True,type=Path)
    parser.add_argument("--lora",action="append",nargs="+",default=[]);parser.add_argument("--prompt",required=True)
    parser.add_argument("--width",type=int,required=True);parser.add_argument("--height",type=int,required=True)
    parser.add_argument("--seed",type=int,default=42);parser.add_argument("--steps",type=int,default=9)
    parser.add_argument("--strength",type=float,default=.45);parser.add_argument("--depth-strength",type=float,default=.8);parser.add_argument("--pose-strength",type=float,default=.8)
    parser.add_argument("--dry-run",action="store_true");args=parser.parse_args()
    from PIL import Image
    for path in (args.image,args.depth,args.pose):
        with Image.open(path) as im:im.verify()
    if args.dry_run:print("RGB and prepared depth and pose inputs validated.",flush=True);return
    import mlx.core as mx
    from mflux.models.common.config.model_config import ModelConfig
    from mflux.models.z_image.variants.controlnet.z_image_turbo_controlnet import ZImageTurboControlnet
    mx.set_cache_limit(int(2e9))
    layers=[(g[0],float(g[1]) if len(g)==2 else 1.) for g in args.lora]
    if any(len(g) not in (1,2) for g in args.lora):raise ValueError("Each LoRA takes a path and optional scale")
    model=ZImageTurboControlnet(model_path=str(args.model),model_config=ModelConfig.z_image_turbo_controlnet_union_2_1(),
                              quantize=4,lora_paths=[x[0] for x in layers] or None,lora_scales=[x[1] for x in layers] or None)
    image=generate(model,args)
    image.save(path=str(args.output),export_json_metadata=True)
    print("Saved image with actual RGB initialization, prepared depth and pose ControlNet residuals.",flush=True)

if __name__=="__main__":
    main()
