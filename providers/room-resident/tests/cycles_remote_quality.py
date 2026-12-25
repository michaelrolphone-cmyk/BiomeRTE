"""Actual Blender neutral quality/device configuration, no resident models."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cycles_scene import Studio
photo=Studio(64,48,32,"CPU")
video=Studio(64,48,32,"CPU",video=True)
remote=Studio(64,48,32,"CPU",video=True,quality="photo")
keys=("samples","max_bounces","glossy_bounces","diffuse_bounces","transmission_bounces","adaptive_threshold","adaptive_min_samples","use_denoising")
for name in keys:
    assert getattr(remote.scene.cycles,name)==getattr(photo.scene.cycles,name),name
assert remote.scene.render.use_persistent_data
if remote.scene.cycles.use_denoising:
    assert remote.scene.cycles.denoising_prefilter=="ACCURATE"
assert video.scene.cycles.max_bounces==5
assert remote.scene.cycles.max_bounces==6
if sys.platform=="darwin":
    try: Studio(64,48,1,"CUDA")
    except RuntimeError as e: assert "No CUDA device" in str(e),e
    else: raise AssertionError("A Mac silently accepted native CUDA")
print("Photo-parity video quality and explicit GPU no-CPU-fallback passed",flush=True)
