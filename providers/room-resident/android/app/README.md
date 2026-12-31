# Room handset

This Android app runs inside the dedicated guest. It has one private conversation with the room owner. There is no carrier number, SMS permission, address book or generic shell command channel. The app communicates only with the loopback port forwarded by the Android bridge. The bridge supplies its pairing token and camera mode on launch.

A read command scrolls the native conversation to its last message. A text command enters the requested Unicode string into the composer and presses Send. The service commits the message only after validating the returned composer text. A photo command opens the viewfinder, saves the last image privately and returns it to the service. Sharing requires a separate text command with an attachment. The server issues one command at a time and the app writes its result before transmitting. If a response is lost, the same command ID reuses the saved bytes across restarts. The phone retains the latest capture and latest command result. Older shared photos belong to the conversation on the room service.

## Camera modes

- **Camera2** uses the Android rear camera. A YUV image stream supplies both viewfinder and photograph. The app converts each frame using the reported row and pixel strides and reverses the bridge’s quarter turn. A separate renderer health check guards against a disconnected feed.
- **Room** uses the renderer’s JPEG stream in the native Android viewfinder. This supports guests without a camera HAL. System camera apps in that guest cannot see this stream.

The service records the chosen source. A camera failure produces an error receipt without automatically switching sources.

## Building and verifying

Use the parent Android launcher for normal setup. To build directly with Android SDK platform 35, Build Tools 35.0.0, JDK 17 or newer and zip, set `ANDROID_HOME` and run `bash build.sh`. For a Linux ARM64 guest the included Dockerfile runs only Google's x86-64 resource compiler and ZIP aligner under QEMU. Run these commands from this directory.

```sh
docker build -f Dockerfile.sdk -t biome-room-sdk .
docker run --rm --network none -u "$(id -u):$(id -g)" -v "$PWD:/src" biome-room-sdk
```

The signed APK lands at `build/room.apk`. Preserve the private signing directory `build/private/` on the machine that builds updates. The Mac launcher maps this directory to `~/phone/app/build-release/private/` on its Linux builder VM. Keep it out of Git and the Android container. Android rejects upgrades signed with a different key.

Run `bash test.sh` in the full repository with a JDK and Python 3.10 or newer. The host tests exercise the Java transport, durable receipts, private relay and room service using a generated JPEG. The relay test reports whether it used a Unix socket or the loopback fallback. Android UI, gesture timing, physical frame orientation and actual guest camera availability require a running device.

## Opt-in handset acceptance

Use a dedicated test phone instance and an unused port. The test creates a fresh SQLite room and isolated credentials, starts the actual headless renderer, and issues scripted actions through the world clock. It never starts the language model. Keep the live phone connected to its own instance, or arrange a separate maintenance window before repointing it.

From the room service directory, install its normal rendering dependencies and run the following in one terminal.

```sh
qa=$(mktemp -d)
printf 'Qualification directory %s\n' "$qa"
# Optional private rig. Only link a directory that you intend to use for this test.
# ln -s "$HOME/.local/share/biome-room/data/models" "$qa/models"
python3 android/app/test/device.py --data "$qa" --port 18767
```

In a second terminal set `qa` to that same temporary path. Start the isolated Android launcher with `ROOM_PORT=18767` and `PHONE_TOKEN=$(cat "$qa/phone.token")` in its environment. Wait for Android to report a fresh screen and for the app to connect. Then use `touch "$qa/proceed"` to start the test.

The script walks to the vanity, picks up the phone, receives and reads a message, walks to the mirror, photographs the room and sends the photo with a Unicode caption. It checks the read watermark, exact message and attachment, camera source, Android display changes and three distinct receipts. In Room mode it also compares the received photo against the actual renderer frame bytes. The script shuts down the temporary server and renderer on exit. Stop the test launcher separately. Treat its SQLite database and profile as private.
