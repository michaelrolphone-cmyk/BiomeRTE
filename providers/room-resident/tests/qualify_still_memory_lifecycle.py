"""Run with the installed native MFLUX environment; neutral CPU-only tensors."""
import json,tempfile
from pathlib import Path
from types import SimpleNamespace
import mlx.core as mx
from mflux.callbacks.callback_registry import CallbackRegistry
from remote_photo_runtime import still_memory_lifecycle

mx.set_default_device(mx.cpu)
with tempfile.TemporaryDirectory() as tmp:
    folder=Path(tmp)
    model=SimpleNamespace(text_encoder=mx.ones((4,4)),transformer=mx.ones((4,4)),
        vae=object(),prompt_cache={"neutral":mx.ones((2,2))},tiling_config=None)
    config=SimpleNamespace(num_inference_steps=9,init_time_step=4)
    callbacks=CallbackRegistry();callbacks.register(still_memory_lifecycle(mx,model,folder))
    context=callbacks.start(42,"neutral",config)
    latents=mx.ones((2,2));context.before_loop(latents)
    assert model.text_encoder is None and model.transformer is not None
    assert model.tiling_config is None
    assert json.loads((folder/"photo-progress.json").read_text())["stepsCompleted"]==0
    for t in range(4,9):
        latents=latents+model.transformer[0,0]
        context.in_loop(t,latents,range(4,9))
        assert json.loads((folder/"photo-progress.json").read_text())["stepsCompleted"]==t-3
    context.after_loop(latents)
    assert model.transformer is None and model.vae is not None and model.tiling_config is None
    assert mx.array_equal(latents,mx.full((2,2),6)).item()
    proof=json.loads((folder/"photo-progress.json").read_text())
    assert proof["stepsCompleted"]==5 and proof["totalSteps"]==5 and proof["transformerReleased"]
    assert "peakBytes" in proof["memory"]
    print("Native MFLUX single still lifecycle: 5 real neutral steps, output parity, encoder/transformer released, VAE retained, no tiling.")
