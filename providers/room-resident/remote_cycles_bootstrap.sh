#!/usr/bin/env bash
# Run inside the already-admitted GPU rental, after creating the existing ML env.
set -euo pipefail
cd "$(dirname "$0")"
: "${ROOM_RAY_PYTHON:=env/bin/python}"
archive=blender-4.5.9-linux-x64.tar.xz
folder=blender-4.5.9-linux-x64
if [ ! -x "$folder/blender" ]; then
  apt-get install -y -qq xz-utils libgl1 libx11-6 libxi6 libxrender1 libxxf86vm1 libsm6 libice6 libxfixes3 libxkbcommon0 libxext6 >/dev/null
  curl --fail --location --retry 3 "https://download.blender.org/release/Blender4.5/$archive" -o "$archive.part"
  echo "dcdc3eca6c9825bb35a8033b689c053f3cb5a9b0cd2a61b2eac2a49436b4ad3d  $archive.part" | sha256sum --check
  mv "$archive.part" "$archive"
  tar -xJf "$archive"
  rm "$archive"
fi
"$folder/blender" --background --factory-startup --disable-autoexec --python-exit-code 9 --python cycles_batch.py -- ray-packets
"$ROOM_RAY_PYTHON" remote_cycles.py "$PWD"
