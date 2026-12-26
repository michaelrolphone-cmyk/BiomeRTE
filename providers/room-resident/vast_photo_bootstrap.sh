#!/usr/bin/env bash
set -euo pipefail
trap 'rc=$?; echo "$rc" > done.tmp; mv done.tmp done' EXIT
# Check real VRAM and CUDA architecture before any large downloads.
printf '%s\n' '{"phase":"installing-runtime"}' > photo-progress.tmp
mv photo-progress.tmp photo-progress.json
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq ca-certificates curl libgl1 libglib2.0-0t64 >/dev/null
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
export HF_HOME="$PWD/hf"
uv venv --python 3.13 env
uv pip install --python env/bin/python 'torch==2.13.0' --index-url https://download.pytorch.org/whl/cpu
uv pip install --python env/bin/python 'mflux==0.25.0' opencv-python-headless
env/bin/python remote_photo_runtime.py "$PWD" native-device
env/bin/python remote_photo_runtime.py "$PWD" prepare
HF_HUB_OFFLINE=1 env/bin/python remote_photo_runtime.py "$PWD"
