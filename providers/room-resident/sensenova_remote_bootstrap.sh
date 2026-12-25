#!/usr/bin/env bash
set -euo pipefail
umask 077
trap 'rc=$?; printf "%s
" "$rc" > done.tmp; mv done.tmp done' EXIT
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq ca-certificates curl git cmake ninja-build build-essential python3 >/dev/null
rev=6320962c3725325120cf174a84d2b77f2eb7ddbe
git init upstream -q
git -C upstream remote add origin https://github.com/OpenSenseNova/SenseNova-Decision.git
git -C upstream fetch --depth=1 origin "$rev"
git -C upstream checkout --detach FETCH_HEAD
test "$(git -C upstream rev-parse HEAD)" = "$rev"
cc=$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader | head -n1 | tr -d '.')
nvcc --version
cmake -S upstream -B upstream/build/cuda -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_CUDA_ARCHITECTURES="$cc"
cmake --build upstream/build/cuda --target sensenova-decision-infer -j 4
mkdir -p weights empty-media
base=https://huggingface.co/sensenova/SenseNova-Decision-4B-GGUF-Q8/resolve/24011ff4d5b20d55bdca65e3febbade836070d24
curl --fail --location --retry 3 --retry-all-errors -o weights/model.gguf "$base/SenseNova-Decision-4B-Q8_0.gguf"
curl --fail --location --retry 3 --retry-all-errors -o weights/projector.gguf "$base/mmproj-SenseNova-Decision-4B-F16.gguf"
printf '%s  %s
' 6754818fbe8901f0bb68eb763a49b8c33a8dfdb0a3d13584ab1fc28f9eab2559 weights/model.gguf 8f2f44450bbca8f9e5bbc14536eb5da2447fea761cd2e236be4d4d0512a96d34 weights/projector.gguf | sha256sum -c -
export SENSENOVA_DECISION_MAX_CTX="$(python3 -c 'import json; print(json.load(open("session-config.json"))["contextTokens"])')"
python3 sensenova_split_server.py "$PWD/upstream" "$PWD/weights/model.gguf" "$PWD/weights/projector.gguf" "$PWD/ready.json"
