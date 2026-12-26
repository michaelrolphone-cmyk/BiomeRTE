#!/usr/bin/env bash
set -euo pipefail
umask 077
trap 'rc=$?; printf "%s
" "$rc" > done.tmp; mv done.tmp done' EXIT
phase() { printf '%s %s\n' "$(date +%s)" "$1" >> phases.log; printf 'phase: %s\n' "$1"; }
phase prerequisites
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq ca-certificates curl git cmake ninja-build build-essential python3 >/dev/null
phase source-checkout
rev=6320962c3725325120cf174a84d2b77f2eb7ddbe
git init upstream -q
git -C upstream remote add origin https://github.com/OpenSenseNova/SenseNova-Decision.git
git -C upstream fetch --depth=1 origin "$rev"
git -C upstream checkout --detach FETCH_HEAD
test "$(git -C upstream rev-parse HEAD)" = "$rev"
cc=$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader | head -n1 | tr -d '.')
phase native-cuda-build
nvcc --version
cmake -S upstream -B upstream/build/cuda -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_CUDA_ARCHITECTURES="$cc"
cmake --build upstream/build/cuda --target sensenova-decision-infer -j 4
phase pinned-model-fetch
mkdir -p weights empty-media
base=https://huggingface.co/sensenova/SenseNova-Decision-4B-GGUF-Q8/resolve/24011ff4d5b20d55bdca65e3febbade836070d24
curl --fail --location --retry 3 --retry-all-errors -o weights/model.gguf "$base/SenseNova-Decision-4B-Q8_0.gguf"
curl --fail --location --retry 3 --retry-all-errors -o weights/projector.gguf "$base/mmproj-SenseNova-Decision-4B-F16.gguf"
phase pack-and-hash
python3 sensenova_gguf_pack.py weights/model.gguf weights/projector.gguf weights/packed.gguf > packed-receipt.json
phase native-byte-verification
c++ -std=c++17 -O2 tests/sensenova_gguf_check.cpp -Iupstream/src/llama.cpp/ggml/include \
  upstream/build/cuda/src/llama.cpp/ggml/src/libggml-base.a -pthread -ldl -lm -o verify-gguf
./verify-gguf weights/model.gguf weights/projector.gguf weights/packed.gguf bytes
# The native engine allocates for the actual tokenized request; no default artificial cap.
ctx=$(python3 -c 'import json; print(json.load(open("session-config.json")).get("contextTokens") or "")')
if [[ -n "$ctx" ]]; then export SENSENOVA_DECISION_MAX_CTX="$ctx"; else unset SENSENOVA_DECISION_MAX_CTX; fi
if [[ $(python3 -c 'import json; print(json.load(open("session-config.json")).get("qualifyPersistent") is True)') == True ]]; then
  phase public-split-vs-packed-qualification
  python3 sensenova_qualify_worker.py upstream weights/model.gguf weights/projector.gguf weights/packed.gguf qualification.json || {
    if [[ -f qualification.json ]]; then cat qualification.json; fi; exit 1;
  }
fi
phase persistent-worker-load
python3 sensenova_resident_worker.py "$PWD/upstream" "$PWD/weights/packed.gguf" "$PWD/ready.json"
