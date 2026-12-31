#!/usr/bin/env bash
set -euo pipefail
trap 'rc=$?; echo "$rc" > done.tmp; mv done.tmp done' EXIT
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq ca-certificates curl libgl1 libglib2.0-0t64 >/dev/null
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
export HF_HOME="$PWD/hf"
uv venv --python 3.13 env
run_ray() {
  if env/bin/python -c 'import json,sys;sys.exit(0 if json.load(open("manifest.json")).get("rayTraceFirst") else 1)'; then
    uv pip install --python env/bin/python numpy pillow
    bash remote_cycles_bootstrap.sh
    while [ ! -f inference-go ]; do sleep 1; done
  fi
}
engine=$(env/bin/python -c 'import json;print(json.load(open("manifest.json"))["videoBackend"])')
if [ "$engine" = "rented-cuda" ]; then
  uv pip install --python env/bin/python 'torch==2.13.0' --index-url https://download.pytorch.org/whl/cpu
  uv pip install --python env/bin/python 'mflux==0.25.0' opencv-python-headless
  env/bin/python - <<'PYTHON'
from huggingface_hub import snapshot_download
from pathlib import Path
import mlx.core as mx
mx.set_default_device(mx.gpu)
mx.eval(mx.ones((32,32))@mx.ones((32,32)))
p=snapshot_download(repo_id="filipstrand/Z-Image-Turbo-mflux-4bit",revision="b3a8f31115a11f2f9e2fa0bfbc8d78dcc3e6568b",token=False)
Path("model").symlink_to(p,target_is_directory=True)
PYTHON
  run_ray
  args=()
  if [ -f primary.safetensors ]; then args+=("$PWD/primary.safetensors"); fi
  env/bin/python mflux_video_transform.py "$PWD" "$PWD/model" "${args[@]}"
elif [ "$engine" = "rented-wan" ]; then
  uv pip install --python env/bin/python 'torch==2.13.0' 'torchvision==0.28.0' --index-url https://download.pytorch.org/whl/cu130
  uv pip install --python env/bin/python 'diffusers==0.43.0' transformers accelerate sentencepiece protobuf pillow ftfy
  # Wan prompt cleaning uses an optional dependency that diffusers does not
  # declare automatically. Exercise the exact pipeline helper before weights or ray work.
  env/bin/python -c 'from diffusers.pipelines.wan.pipeline_wan_video2video import prompt_clean; assert prompt_clean("  preflight &amp; test  ") == "preflight & test"'
  env/bin/python - <<'PYTHON'
import json,inspect
from pathlib import Path
from native_video_test import verified_reference,verified_motion,verified_keyframes
job=json.load(open("manifest.json"))
if job.get("referenceReceipt"):
    from diffusers import WanVACEPipeline
    from diffusers.pipelines.wan.pipeline_wan_vace import prompt_clean
    assert prompt_clean("  preflight &amp; test  ") == "preflight & test"
    assert {"video","reference_images","mask","num_frames","conditioning_scale"} <= set(inspect.signature(WanVACEPipeline.__call__).parameters)
    verified_reference(Path("."),job)
    verified_motion(Path("."),job)
    verified_keyframes(Path("."),job)
    print("Verified VACE reference and video conditioning API")
PYTHON
  run_ray
  env/bin/python native_video_test.py "$PWD"
else
  echo "Unknown backend" >&2; exit 2
fi
