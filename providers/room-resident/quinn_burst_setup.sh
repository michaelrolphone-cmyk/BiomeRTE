#!/usr/bin/env bash
set -euo pipefail
umask 077
cd /workspace
mkdir -p quinn-study-burst
cd quinn-study-burst
mkdir -p models runtime
printf 'setup start %s\n' "$(date -Is)"
nvidia-smi --query-gpu=name,memory.total,memory.used,driver_version --format=csv,noheader
curl --fail --show-error --silent --location https://api.github.com/repos/ggml-org/llama.cpp/releases/tags/b13368 -o release.json
python3 - <<'PY'
import json
r=json.load(open("release.json"))
assert r["tag_name"]=="b13368"
assets={a["name"]:a for a in r["assets"]}
for n in ["llama-b13368-bin-ubuntu-cuda-12.8-x64.tar.gz","cudart-llama-b13368-bin-ubuntu-cuda-12.8-x64.tar.gz"]:
 a=assets[n]
 assert a["browser_download_url"].startswith("https://github.com/ggml-org/llama.cpp/releases/download/b13368/")
 assert a["digest"].startswith("sha256:")
 print(a["name"],a["size"],a["digest"])
PY
fetch_model() {
 f="$1"; hash="$2"
 if [ -f "models/$f" ] && printf '%s  %s\n' "$hash" "models/$f" | sha256sum -c --status; then return; fi
 curl --fail --show-error --silent --location --continue-at - "https://huggingface.co/lmstudio-community/Qwen3.5-9B-GGUF/resolve/main/$f" -o "models/$f.part"
 printf '%s  %s\n' "$hash" "models/$f.part" | sha256sum -c
 mv "models/$f.part" "models/$f"
}
fetch_asset() {
 f="$1"; hash="$(python3 -c 'import json,sys; print(next(a["digest"].split(":")[1] for a in json.load(open("release.json"))["assets"] if a["name"]==sys.argv[1]))' "$f")"
 if [ ! -f "$f" ] || ! printf '%s  %s\n' "$hash" "$f" | sha256sum -c --status; then
  curl --fail --show-error --silent --location --continue-at - "https://github.com/ggml-org/llama.cpp/releases/download/b13368/$f" -o "$f.part"
  printf '%s  %s\n' "$hash" "$f.part" | sha256sum -c
  mv "$f.part" "$f"
 fi
}
fetch_model Qwen3.5-9B-Q4_K_M.gguf cd76ec205963b3b33350093e6904d9de16c4e666fd104e1f632d25c7f15f2a13 & m=$!
fetch_model mmproj-Qwen3.5-9B-BF16.gguf 330d17547bfdbcd0e7a0cb3f4b06b4ceeac0aaa1e449122d9d66ef957aeb74b3 & v=$!
fetch_asset llama-b13368-bin-ubuntu-cuda-12.8-x64.tar.gz & r=$!
fetch_asset cudart-llama-b13368-bin-ubuntu-cuda-12.8-x64.tar.gz & c=$!
wait "$m"; wait "$v"; wait "$r"; wait "$c"
printf 'verified downloads %s\n' "$(date -Is)"
tar -xf llama-b13368-bin-ubuntu-cuda-12.8-x64.tar.gz -C runtime
tar -xf cudart-llama-b13368-bin-ubuntu-cuda-12.8-x64.tar.gz -C runtime
server=$(find "$PWD/runtime" -type f -name llama-server -print -quit)
test -n "$server"
export LD_LIBRARY_PATH="$(find "$PWD/runtime" -type f -name '*.so*' -printf '%h\n' | sort -u | paste -sd:):$(printenv LD_LIBRARY_PATH || true)"
# The minimal CUDA Ubuntu image lacks the binary's OpenMP runtime.
if ldd "$server" | grep -q 'libgomp.so.1 => not found'; then
 DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends libgomp1
fi
"$server" --version 2>&1 | tee version.txt
grep -q '7b923e6' version.txt
printf 'starting configured model %s\n' "$(date -Is)"
set +e
"$server" --model "$PWD/models/Qwen3.5-9B-Q4_K_M.gguf" --mmproj "$PWD/models/mmproj-Qwen3.5-9B-BF16.gguf" --alias qwen3.5-9b --host 127.0.0.1 --port 18778 --parallel 2 --ctx-size 65536 --no-kv-unified --fit off --batch-size 2048 --ubatch-size 512 --cache-type-k f16 --cache-type-v f16 --flash-attn auto --gpu-layers all --jinja --reasoning-format deepseek --reasoning-budget -1 --metrics --slots --no-webui --log-disable

rc=$?
printf '{"launchId":"%s","exitCode":%s,"at":%s}\n' "${QUINN_LAUNCH_ID:-unknown}" "$rc" "$(date +%s)" > service-exit.json.tmp
mv service-exit.json.tmp service-exit.json
exit "$rc"
