#!/usr/bin/env bash
set -euo pipefail
umask 077
export DEBIAN_FRONTEND=noninteractive
# NVIDIA's base image need not include Python. Native recovery takes over
# only once the per-lease journal can be written.
if ! command -v python3 >/dev/null; then
  trap 'rc=$?; printf "%s\n" "$rc" > done.tmp; mv done.tmp done' EXIT
  apt-get update -qq
  apt-get install -y -qq python3
  trap - EXIT
fi
exec python3 -u sensenova_stage.py
