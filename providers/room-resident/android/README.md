# The Android handset

The phone runs Android 14 and a signed native app. Private texts and photos travel through a single room correspondent. There is no carrier SMS subscription. The Android display comes from `adb exec-out screencap -p` and is uploaded to the room for the handset texture. The app's active screen, compose field and photo preview are real Android views.

## Apple Silicon

With the room service running under the same user, run `python3 android/install.py` from the resident directory. The installer creates the login LaunchAgent `org.biomerte.room.phone`. For foreground diagnostics, run `bash android/mac.sh` **instead** of the agent. Use one supervisor at a time. The service uses `~/.local/share/biome-room/data/phone.token` and host loopback port 18765. Set `ROOM_PORT` to change the host port. The guest port and Android port stay at 8765.

The Mac launcher boots a private Lima Ubuntu 24.04 VM with 3 virtual CPUs, 4 GiB RAM, a sparse 24 GiB disk and no host directory mounts. It installs a checksum-verified Lima 2.3.1 under the room directory when unavailable. It installs Docker Engine and Binder support **inside that VM**. The privileged 64-bit-only ReDroid container requires kernel access, so keep it in a dedicated guest. Its private network has only loopback. The unprivileged bridge container shares this namespace and forwards the app's API over a private Unix socket and the SSH reverse tunnel. No ADB or app port is published. No host camera or microphone is passed through.

This mode uses the room app's live JPEG viewfinder. The 3D handset determines the camera pose. A captured photo retains the source `renderer`. This path does not install a system Camera2 provider for other ReDroid apps.

By default the guest builds the APK using its native JDK and the SDK tooling in `app/Dockerfile.sdk`. Only two SDK executables need x86 translation. Keep `~/phone/app/build-release/private` inside the guest for updates. Android data persists in the Docker volume `biome-room-resident-android14`. Never replace the signing key to resolve an installation failure. A separately signed APK can be supplied via `ROOM_APK` on a fresh instance.

Check the supervisor with `launchctl print gui/$(id -u)/org.biomerte.room.phone`. Check `~/.local/share/biome-room/log/phone.log` and `phone-errors.log` for actual boot and install results. The room's screen and phone acknowledgement timestamps establish the live link. The LaunchAgent starts at login and retries failures. It can reconnect while the room server restarts.

To stop it while preserving data, run these commands in the Mac account.

```sh
launchctl bootout gui/$(id -u)/org.biomerte.room.phone
base="$HOME/.local/share/biome-room"
LIMA_HOME="$base/guests" "$base/lima-2.3.1/bin/limactl" stop biome-room-phone
```

## Linux x86_64 with a system camera

For a Camera2 stream use Linux, KVM, Docker, Python 3.10+ and a dedicated v4l2loopback camera. A generic setup on a compatible Ubuntu host uses the following commands from the resident directory.

```sh
sudo apt-get install v4l2loopback-dkms linux-headers-$(uname -r)
sudo modprobe v4l2loopback video_nr=42 card_label=RoomCamera exclusive_caps=1
export PHONE_TOKEN="$(cat "$HOME/.local/share/biome-room/data/phone.token")"
bash android/run.sh
```

If that module is already loaded, add a matching dedicated node with v4l2loopback tooling and set `ROOM_VIDEO` to its path. The launcher checks the name and device type. No physical webcam is needed. Docker builds the APK with Android SDK platform 35 and build tools 35.0.0, then starts the Android 14 emulator with a persistent AVD. The build uses Google's [Android SDK terms](https://developer.android.com/studio#downloads). Only use it if the terms are accepted.

The bridge rotates portrait frames into a 1280×720 YUYV sensor stream and exposes that single loopback device at `/dev/video0` as the emulator's rear webcam. The app opens Camera2 and rotates the result to portrait. Stale input makes capture unavailable. `ROOM_ANDROID=tcg` explicitly requests experimental software emulation on x86 when KVM is missing. It can be very slow. The Apple Silicon deployment uses ReDroid.

## Verification

Run `python3 -m unittest discover -s android -v` for bridge tests and `bash android/app/test.sh` for native transport tests. These are independent of device acceptance. On a live phone verify the Android boot property, installed app, reverse tunnel, a fresh screenshot, a text acknowledgement and a captured image with its actual source. Data and tokens belong outside version control.

Reference material includes [ReDroid deployment](https://github.com/remote-android/redroid-doc), [Lima](https://lima-vm.io/docs/installation/), [Android Emulator camera options](https://developer.android.com/studio/run/emulator-commandline) and [v4l2loopback](https://github.com/v4l2loopback/v4l2loopback).
