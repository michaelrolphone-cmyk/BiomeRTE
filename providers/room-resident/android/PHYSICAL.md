# Connecting a dedicated USB Android handset

This optional foreground launcher replaces the Docker handset while it is connected. The phone needs a trusted copy of the Room APK and an authorized USB debugging connection to the machine running the resident. Allow only a computer you trust. The bridge can read the foreground UI, show its screen in the room, send it to the local model, and operate apps. Use a dedicated profile without personal credentials or confidential information. Password-field detection is best effort. The phone uses its own data plan and network policies.

Run these commands from the resident's `android` directory. Install Android Platform Tools on the host. Pause the resident in the owner page before switching handsets.

1. Stop the Docker phone supervisor. For the managed Mac installation use the following command. Leave the resident server running.

   ```sh
   launchctl bootout gui/$(id -u)/org.biomerte.room.phone
   ```

2. Wait for the old handset to go offline. Connect the dedicated device, unlock it, enable USB debugging and approve this computer on the phone. Find its exact serial using `adb devices -l`. If Room is missing, build the trusted APK using [the app instructions](app/README.md). Install it on that serial.

   ```sh
   serial='replace-with-the-exact-USB-serial'
   adb -s "$serial" install app/build/room.apk
   ```

3. Start the bridge as the same unprivileged user who runs the room. Include `--internet` only to advertise existing Internet access to the model. Omitting it does not block network access for installed apps. The bridge never provisions apps from its catalog on a physical phone.

   ```sh
   python3 physical.py --serial "$serial" --internet
   ```

4. Verify the **Android** screen on the owner page and test taps while paused. Resume the resident when ready. A physical device retains its own orientation, permissions, display settings and lock screen. Keep it awake and unlocked during use. The Room app still uses the scene camera. Other apps retain their normal hardware camera behavior.
5. Pause the resident and press Ctrl-C to close the foreground bridge. The relay removes only its own reverse rule on device port 8765 while it still owns that rule. Disconnect USB and revoke debugging when finished. Room stores its app pairing on the device. Clear its app storage before transferring the phone to someone else.

To resume the Mac Docker handset, run `python3 install.py` after the USB bridge exits. The existing Android data volume is reused. Never run both phone supervisors concurrently.


## Dedicated Mac USB handset
Use the existing authorized physical device serial with platform tools on PATH.
The bridge now uses the same native paired frame/focus and input receipt transport
as Play for the explicit USB device. The physical phone is not a provisioning
catalog, and protected windows remain protected. Android API and hardware
capabilities remain authoritative.

Optional user-controlled `--mute` maintains ordinary audio streams at zero
and Android total-silence DND. Emergency alerts and platform-enforced stream
minima are not overridden. `--headless-server PATH` uses the official pinned
scrcpy 5.2 server artifact (SHA256 24c077cb675b72adfa759e9d46a561585201a999fba172e196de85c71aae7e56)
with its control-only display-power protocol, no audio/video/clipboard.
SurfaceFlinger power mode, actual paired capture and input should be verified
on the handset. Disconnecting restores normal panel power.
