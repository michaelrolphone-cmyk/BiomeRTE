#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
python3 launch.py --check
bash build-apk.sh
target=emulator
if [[ "${ROOM_ANDROID:-kvm}" == redroid ]]; then
    target=sidecar
fi
docker build --target "$target" --tag biome-room-android .
exec python3 launch.py
