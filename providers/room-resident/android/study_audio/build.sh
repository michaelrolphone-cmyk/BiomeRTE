#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:?Set ANDROID_HOME or ANDROID_SDK_ROOT}}"
tools="$sdk/build-tools/35.0.0"
android="$sdk/platforms/android-35/android.jar"
out="$PWD/build"
mkdir -p "$out/private"
chmod 700 "$out/private"
work=$(mktemp -d "$out/apk.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
mkdir "$work/classes"
native=()
if [[ -n "${ROOM_SDK_X86_LIB:-}" ]]; then
    native=(qemu-x86_64 "$ROOM_SDK_X86_LIB/ld-linux-x86-64.so.2"
        --library-path "$ROOM_SDK_X86_LIB:$tools/lib64")
fi
"${native[@]}" "$tools/aapt2" compile --dir res -o "$work/res.zip"
"${native[@]}" "$tools/aapt2" link -I "$android" --manifest AndroidManifest.xml "$work/res.zip" -o "$work/base.apk"
compiler=(javac)
if ! command -v javac >/dev/null; then
    compiler=(java -m jdk.compiler/com.sun.tools.javac.Main)
fi
"${compiler[@]}" -encoding UTF-8 -source 8 -target 8 -Xlint:-options -classpath "$android" \
    -d "$work/classes" src/org/biomerte/room/studyaudio/*.java
"$tools/d8" --release --min-api 29 --lib "$android" --output "$work" "$work"/classes/org/biomerte/room/studyaudio/*.class
(cd "$work" && jar uf base.apk classes.dex)
"${native[@]}" "$tools/zipalign" -f 4 "$work/base.apk" "$work/aligned.apk"
key="$out/private/study-audio.p12"
pass="$out/private/password"
if [[ ! -e "$key" ]]; then
    (
        umask 077
        head -c 32 /dev/urandom | base64 > "$pass"
        keytool -genkeypair -keystore "$key" -storetype PKCS12 -alias study-audio -keyalg RSA \
            -keysize 3072 -validity 10000 -dname "CN=Room dedicated study audio" -storepass:file "$pass" -noprompt
    )
fi
"$tools/apksigner" sign --ks "$key" --ks-pass "file:$pass" --out "$work/study-audio.apk" "$work/aligned.apk"
"$tools/apksigner" verify --verbose "$work/study-audio.apk"
mv "$work/study-audio.apk" "$out/study-audio.apk"
echo "$out/study-audio.apk"
