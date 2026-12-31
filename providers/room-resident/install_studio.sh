#!/bin/bash
# Private, per-user renderer. Never replace a system Blender installation.
set -euo pipefail
umask 077
if [[ $(uname -s) != Darwin || $(uname -m) != arm64 ]]; then
    echo 'The Studio installer is for Apple silicon. Set ROOM_BLENDER for other systems.' >&2
    exit 1
fi
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
for tool in ffmpeg ffprobe; do
    command -v "$tool" >/dev/null || { echo "Missing $tool. Install FFmpeg before setup." >&2; exit 1; }
done
ffmpeg -hide_banner -encoders 2>/dev/null | grep -E ' libx264 ' >/dev/null || {
    echo 'FFmpeg needs the libx264 encoder.' >&2
    exit 1
}
studio="$HOME/.local/share/biome-room/studio"
mkdir -p "$studio"
cd "$studio"
version=4.5.9
disk="blender-$version-macos-arm64.dmg"
digest=e3a3d7aac381fb4e4d05197f99cd8899484d7e8bc4497c134066e6733f372238

verify_app() {
    codesign --verify --deep --strict "$1"
    [[ "$(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' "$1/Contents/Info.plist")" == "$version" ]] ||
        { echo 'Unexpected Blender version. Leaving the installation unchanged.' >&2; exit 1; }
    test -x "$1/Contents/MacOS/Blender"
}
if [[ -e Blender.app ]]; then
    verify_app Blender.app
    echo 'Studio already installed.'
    exit 0
fi
work=$(mktemp -d "$studio/.install.XXXXXX")
mounted=false
cleanup() {
    if $mounted; then hdiutil detach "$work/mount" >/dev/null || return; fi
    rm -rf "$work"
}
trap cleanup EXIT
mkdir "$work/mount"
curl --fail --location --retry 3 --proto '=https' --proto-redir '=https' \
    -o "$work/$disk" "https://download.blender.org/release/Blender4.5/$disk"
printf '%s  %s\n' "$digest" "$disk" > "$work/blender-$version.sha256"
(cd "$work" && shasum -a 256 -c "blender-$version.sha256")
hdiutil attach -nobrowse -readonly -mountpoint "$work/mount" "$work/$disk" >/dev/null
mounted=true
ditto "$work/mount/Blender.app" "$work/Blender.app"
verify_app "$work/Blender.app"
test ! -e Blender.app
mv "$work/Blender.app" .
mv "$work/blender-$version.sha256" .
echo "Studio is installed in $studio."
