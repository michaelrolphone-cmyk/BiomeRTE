#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
# Persist the APK signing key outside the Docker layers and the Android data volume.
if [[ "${ROOM_USE_APK:-0}" != 1 ]]; then
    docker build --platform linux/amd64 --target sdk --tag biome-room-sdk .
    mkdir -p app/build
    docker run --platform linux/amd64 --rm --network none -u "$(id -u):$(id -g)" \
        -v "$PWD/app:/src" -w /src -e HOME=/tmp biome-room-sdk bash build.sh
fi
test -s app/build/room.apk || { echo 'Native APK not found' >&2; exit 1; }
