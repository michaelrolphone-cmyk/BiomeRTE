#!/usr/bin/env bash
# Dedicated guest. No host mounts or host kernel modules.
set -euo pipefail
umask 077
base="$HOME/.local/share/biome-room"
export LIMA_HOME="$base/guests"
export PATH="$base/lima-2.3.1/bin:$PATH"
vm=biome-room-phone
home="$LIMA_HOME/$vm"
remote=(ssh -T -S none -F "$home/ssh.config" -o ServerAliveInterval=15 -o ServerAliveCountMax=3)

cd -- "$(dirname -- "$0")"
[[ "$(uname -s)-$(uname -m)" == Darwin-arm64 ]] || { echo 'Use mac.sh on Apple Silicon' >&2; exit 1; }
if [[ -z "${PHONE_TOKEN:-}" ]]; then PHONE_TOKEN=$(cat "$base/data/phone.token"); fi
[[ "${PHONE_TOKEN:-}" =~ ^[a-zA-Z0-9_-]{16,200}$ ]] || { echo 'Set PHONE_TOKEN first' >&2; exit 1; }
[[ "${ROOM_PORT:-18765}" =~ ^[0-9]{1,5}$ ]] || exit 1
mkdir -p "$base" "$LIMA_HOME" "$base/log"
if ! command -v limactl >/dev/null; then
    tmp=$(mktemp -d "$base/.lima.XXXXXX")
    curl -fsSL --retry 2 -o "$tmp/lima.tar.gz" https://github.com/lima-vm/lima/releases/download/v2.3.1/lima-2.3.1-Darwin-arm64.tar.gz
    echo "79d2b6c357cfd1c4a93ead440d7f545c5b5e159d1c2090c4a2b418cfa4198bc1  $tmp/lima.tar.gz" | shasum -a 256 -c -
    mkdir "$tmp/lima"
    tar -xzf "$tmp/lima.tar.gz" -C "$tmp/lima"
    mv "$tmp/lima" "$base/lima-2.3.1"
    rm -f "$tmp/lima.tar.gz"
    rmdir "$tmp"
fi
limactl --version
if [[ ! -d "$home" ]]; then
    limactl create -y --name="$vm" --plain --mount-none --vm-type=vz --containerd=none \
        --cpus=3 --memory=4 --disk=24 template:ubuntu-24.04
    touch "$home/room-created"
fi
test -f "$home/room-created" || { echo "Another instance already uses $vm" >&2; exit 1; }
if [[ "$(limactl list --format='{{.Status}}' "$vm")" != Running ]]; then
    limactl start -y "$vm"
fi

"${remote[@]}" "lima-$vm" 'set -eu
    if ! command -v nft >/dev/null || ! command -v docker >/dev/null || ! sudo docker buildx version >/dev/null || ! modinfo binder_linux >/dev/null 2>&1; then
        sudo apt-get update
        sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y nftables docker.io docker-buildx "linux-modules-extra-$(uname -r)"
    fi
    sudo modprobe binder_linux devices=binder,hwbinder,vndbinder
    sudo modprobe nft_ct
    sudo mkdir -p /dev/room-binderfs
    mountpoint -q /dev/room-binderfs || sudo mount -t binder binder /dev/room-binderfs
    # Keep the mount private to guest root. Android services and app UIDs share
    # only the three bound character devices, as they do on a handset.
    sudo chmod 700 /dev/room-binderfs
    for dev in binder hwbinder vndbinder; do
        sudo test -c "/dev/room-binderfs/$dev"
        sudo chmod 666 "/dev/room-binderfs/$dev"
    done
    sudo systemctl start docker
    mkdir -p ~/phone
    sudo docker image inspect redroid/redroid@sha256:0a611199ba2e0b5d60af39b3327a517f6407231f4352114ed3bd3cbfe2be69aa >/dev/null 2>&1 || sudo docker pull redroid/redroid@sha256:0a611199ba2e0b5d60af39b3327a517f6407231f4352114ed3bd3cbfe2be69aa'

COPYFILE_DISABLE=1 tar -cf - Dockerfile .dockerignore run.sh build-apk.sh launch.py bridge.py handset.py catalog.py interaction_proof.py |
    "${remote[@]}" "lima-$vm" 'cd ~/phone && tar -xf -'
if [[ -n "${ROOM_APK:-}" ]]; then
    "${remote[@]}" "lima-$vm" 'cd ~/phone && mkdir -p app/build && cat >app/build/room.apk' \
        < "$ROOM_APK"
else
    # The guest retains its own app signing key, separate from the Android data volume.
    COPYFILE_DISABLE=1 tar -cf - app/src app/res app/Dockerfile.sdk app/.dockerignore app/AndroidManifest.xml app/build.sh |
        "${remote[@]}" "lima-$vm" 'cd ~/phone && tar -xf -'
    "${remote[@]}" "lima-$vm" 'set -eu
        cd ~/phone/app
        sudo docker build -f Dockerfile.sdk -t biome-room-sdk .
        mkdir -p build-release build
        sudo docker run --rm -u "$(id -u):$(id -g)" --network none \
            -v "$PWD:/src" -v "$PWD/build-release:/src/build" -w /src biome-room-sdk bash build.sh
        cp build-release/room.apk build/next.apk && mv build/next.apk build/room.apk'
fi
# Clean up only this supervisor's containers, including after a disconnected SSH session.
stop_handset() {
    "${remote[@]}" -o ConnectTimeout=5 "lima-$vm" 'sudo docker ps -q --filter label=org.biomerte.room.phone=1 |
        xargs -r sudo docker stop -t 10' </dev/null || true
}
stop_handset
trap stop_handset EXIT
printf '%s\n' "$PHONE_TOKEN" | "${remote[@]}" -o ExitOnForwardFailure=yes \
    -R "127.0.0.1:8765:127.0.0.1:${ROOM_PORT:-18765}" "lima-$vm" \
    'cd ~/phone && sudo bash -c "read -r PHONE_TOKEN && export PHONE_TOKEN ROOM_PORT=8765 ROOM_ANDROID=redroid ROOM_INTERNET=1 ROOM_USE_APK=1 && exec bash run.sh"'
