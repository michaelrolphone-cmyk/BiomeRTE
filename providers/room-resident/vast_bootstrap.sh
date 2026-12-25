#!/usr/bin/env bash
set -euo pipefail
trap 'rc=$?; echo "$rc" > done' EXIT
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq ca-certificates curl libgl1 libglib2.0-0t64 >/dev/null
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
export HF_HOME="$PWD/hf"
uv venv --python 3.13 env
uv pip install --python env/bin/python 'torch==2.13.0' --index-url https://download.pytorch.org/whl/cpu
uv pip install --python env/bin/python 'mflux==0.25.0'
env/bin/python - <<'PY'
from huggingface_hub import snapshot_download
from pathlib import Path
p=snapshot_download(repo_id="filipstrand/Z-Image-Turbo-mflux-4bit",revision="b3a8f31115a11f2f9e2fa0bfbc8d78dcc3e6568b")
Path("model").symlink_to(p,target_is_directory=True)
import mlx.core as mx
mx.set_default_device(mx.gpu)
x=mx.ones((32,32));mx.eval(x@x)
PY
if [ -f resume.zip ]; then
  env/bin/python mflux_checkpoint_runner.py --root "$PWD" --cache-root "$PWD/encoded-cache-v1" --runtime-policy "$PWD/runtime-policy.json" --resume "$PWD/resume.zip"
elif [ -f parent-adapter.safetensors ]; then
  env/bin/python mflux_checkpoint_runner.py --root "$PWD" --cache-root "$PWD/encoded-cache-v1" --runtime-policy "$PWD/runtime-policy.json" --config "$PWD/train.json" --adapter "$PWD/parent-adapter.safetensors"
else
  env/bin/python mflux_checkpoint_runner.py --root "$PWD" --cache-root "$PWD/encoded-cache-v1" --runtime-policy "$PWD/runtime-policy.json" --config "$PWD/train.json"
fi
