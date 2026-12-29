# A private Google Play phone for Apple Silicon

`play_avd.py` runs Google's ARM64 Android Emulator on macOS with a dedicated Android 15 Google Play image. The resident, room, messages and notes stay on the Mac. The emulator keeps its own apps, accounts and app data under `~/.local/share/biome-room/play-phone`. The Docker Android data volume remains intact. Moving between the phones changes which Android apps are available. A physical USB device can still be connected later using [the USB instructions](PHYSICAL.md).

The Play phone uses the emulator's normal networking, which may reach the Mac and local network. The Docker guest's network filtering applies only to the Docker phone. Use a dedicated Google account without personal data or payment methods. Visible app screens and controls are available to the local model while paired. Recognized sign-in screens are withheld, but that detection is best effort. Use **owner** mode for account setup. The Room app takes pictures through its native viewfinder using the room's rendered lens. The emulator's system cameras are disabled. Other Android apps can use their own supported inputs.

## Stage before changing the live phone

Use the same Mac login as the resident and run these commands in `providers/room-resident/android`. Use an ARM64 JDK 17 or later. The launcher checks the Java version, architecture and compiler. Keep enough free disk space for the system image, emulator and private user data. The default emulator console and ADB ports are 5580 and 5581. If those ports are busy, include an even `--console-port` between 5554 and 5584 in every command.

1. Choose the SDK path and reuse the trusted signed Room APK from the existing private Docker guest. If the Mac already has a trusted build, point `apk` to it instead. You can also omit both `--apk` and its argument from every command to build the app locally with Android Platform 35 and Build Tools 35.0.0.

   ```sh
   umask 077
   base="$HOME/.local/share/biome-room"
   sdk="$base/play-phone/sdk"
   apk="$base/data/room.apk"
   temp="$(mktemp "$base/data/room.XXXXXXXX")"
   ssh -T -S none -F "$base/guests/biome-room-phone/ssh.config" lima-biome-room-phone \
     'cat ~/phone/app/build/room.apk' > "$temp" && test -s "$temp" && mv "$temp" "$apk"
   python3 play_avd.py doctor --sdk "$sdk" --apk "$apk"
   ```

2. Review the applicable agreements. The following command reads Google's repository metadata and prints the two complete texts. It also puts a copy in `$base/play-phone/sdk-terms.txt`. It installs nothing and accepts nothing.

   ```sh
   python3 play_avd.py terms --sdk "$sdk" --apk "$apk"
   ```

3. If the SDK tools are installed and the required terms already accepted, run the following command. Missing components are requested from the stable SDK channel with standard input closed.

   ```sh
   python3 play_avd.py prepare --sdk "$sdk" --apk "$apk"
   ```

   After reviewing and explicitly accepting **both** agreements, you can instead append `--accept-sdk-terms` to this one **prepare** command. This enables downloading and checking the pinned Mac ARM64 SDK command-line tools if missing. The launcher verifies Google's archive metadata, length and checksum, and answers only the SDK Manager prompts matching the reviewed agreement names and texts for the requested packages. No other agreements are accepted. To review changed terms or manage packages manually use [Android Studio](https://developer.android.com/studio). The required image is `system-images;android-35;google_apis_playstore;arm64-v8a`. A Google APIs image alone does not qualify.

4. Cold boot in isolation before moving the resident. Verification checks the selected AVD name, Play launcher, Play services, market URL handler and the Room APK installation. It never supplies a pairing key. A successful check does not prove Google account access or eligibility to install any particular app.

   ```sh
   python3 play_avd.py verify --sdk "$sdk" --apk "$apk"
   ```

5. Use the emulator window to complete Android setup and sign in to Play yourself. On a headless Mac, use an existing trusted remote desktop connection for this step. **owner** mode has no resident relay and never uploads the screen. Close the emulator window when done. If Android's setup wizard prevented verification, rerun **verify** after finishing setup.

   ```sh
   python3 play_avd.py owner --sdk "$sdk" --apk "$apk"
   ```

## Connect and verify

Pause the resident after any pending handset receipt has settled. The following explicit handover reuses the Mac's single phone LaunchAgent. It refuses to switch until the APK digest, image, port and SDK match a verified profile. It waits for the old handset to disconnect. If startup fails or no Play heartbeat arrives, it attempts to restore the previous LaunchAgent.

```sh
python3 play_avd.py install --replace-docker --sdk "$sdk" --apk "$apk"
```

The supervisor runs headless across logins. Check the **Android** tab for the Room screen. Resume the resident and ask her to find an app by name in Play. Review confirmation steps. To verify a genuine installation, check that the package appears among installed apps and opens in the foreground. Some apps require a physical phone, a different device profile, additional account verification or region eligibility.

To run temporarily with the other phone supervisor already stopped, use `python3 play_avd.py run --sdk "$sdk" --apk "$apk"`. Ctrl-C stops this foreground process. The loopback relay owns a dedicated reverse tunnel and refuses to overwrite one created by another application.

## Sign in after a Play phone is already running

On the web portal, use Android and Take control. Sign in directly by tapping
the Android keyboard, then use Return control. On the managed Play emulator
the active owner tab can see authentication screens while paused. Private
frames are held in memory apart from the regular screen and renderer. Android
may still protect some surfaces from capture. The optional Mac window below
also works when the app prevents screen capture.

For the Mac window, run the local shortcut for Google Play sign-in or the following command from the same Mac user's desktop. On a headless Mac, use your existing trusted Screen Sharing connection.

```sh
python3 play_signin.py
```

The helper checks the installed Play LaunchAgent, waits for phone actions to finish and pauses the resident if needed. It detaches the phone, opens the same Android profile in an emulator window and runs without screen uploads or the model's phone connection. Open Play Store and complete your sign-in directly in that window. Keep the terminal open. **Close the emulator window when finished.** The helper starts the saved supervisor again, checks the Play and Room launcher inventory and restores the original pause state. A successful reconnection only confirms the phone is available. Try opening Play Store to confirm your account.

The helper does not enable remote desktop access, publish a network sign-in page or ask for your Google credentials. Avoid typing credentials into the room chat. If another phone is active, do not switch it under a running sign-in session.

## Return to Docker

Pause first and stop the Play supervisor. Neither command below clears the AVD or Docker data.

```sh
python3 play_avd.py stop
python3 install.py
```

The launcher's hardware-independent tests run with `python3 -m unittest discover -s android -p 'test_play*.py'` from the resident directory. For official guidance see [Android virtual device setup](https://developer.android.com/studio/run/managing-avds), [SDK packages and licenses](https://developer.android.com/tools/sdkmanager), [AVD creation](https://developer.android.com/tools/avdmanager) and [emulator startup options](https://developer.android.com/studio/run/emulator-commandline).

### Live display

The Play supervisor compiles RoomCapture.java with javac and SDK d8. One
UiAutomation session pairs the focused accessibility tree with a screenshot
and logical display size and rotation. The host drains this ADB pipe
independently of commands. No new network listener is required.

During a task handoff, the owner can see a stale indicator over the last
public picture. Old controls are unavailable to the resident. Locked and
private views clear the public canvas. The separate owner sign-in path
above still requires the paused owner session. A receipt records input.
Only a fresh correlated view can show the effect.

If capture stops, the supervisor uses checked snapshots and retries the
capture worker. A lost session can reconnect while the emulator continues
to run. Check the supervisor log for `Persistent Play capture started`,
`Play capture reset` or `Recovering Android service`. For [diagnostics and
isolated tests](../ANDROID_CONTINUITY.md), preserve the existing Play
profile, accounts and verification files.

The next normal emulator startup selects half the logical host CPUs with
a two-core floor and four-core ceiling. Guest RAM defaults to 3072 MiB.
`ROOM_ANDROID_CORES` and `ROOM_ANDROID_MEMORY_MB` override these values in
the supervisor environment. Neither setting changes a running guest.
