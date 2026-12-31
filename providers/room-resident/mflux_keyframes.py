"""One offline Z-Image instance for an ordered series of independent RGB anchors."""
import json
from pathlib import Path
import sys


def main():
    config=json.loads(sys.stdin.readline())
    import mlx.core as mx
    from mflux.models.common.config.model_config import ModelConfig
    from mflux.models.z_image import ZImage

    mx.set_default_device(mx.gpu)
    mx.set_cache_limit(int(2e9))
    layers=config["layers"]
    model=ZImage(model_config=ModelConfig.z_image_turbo(),model_path=config["model"],quantize=4,
                 lora_paths=[path for path,_ in layers] or None,lora_scales=[scale for _,scale in layers] or None)
    ready=Path(config["ready"])
    partial=ready.with_suffix(".partial.png")
    # The supervisor prepares each input and chooses the seed, including
    # any alternate candidate. The worker keeps no previous frame state.
    for line in sys.stdin:
        request=json.loads(line)
        frame=model.generate_image(seed=request["seed"],prompt=config["prompt"],num_inference_steps=config["steps"],
                                   height=config["height"],width=config["width"],image_path=Path(request["source"]),
                                   image_strength=config["strength"])
        # Keep the still-photo CLI's --no-exif behavior for the transfer.
        frame.image.save(partial,format="PNG")
        partial.replace(ready)
        del frame


if __name__=="__main__":main()
