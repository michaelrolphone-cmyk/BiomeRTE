# Room resident

This optional provider runs a second local assistant in a persistent bedroom. It has a private BiomeRTE controller and uses the existing local model scheduler. Installing it leaves the primary assistant, enrolled providers and site definitions unchanged.

## How a turn works

1. A headless Chrome session renders the room, character, eye view and rear phone lens without an owner browser. The phone screen texture comes from Android. The observer camera can orbit separately.
2. On an open **choose** wait in [resident.bpmn](resident.bpmn), the model receives the current view, room and body state, available actions, current objective, recent outcomes, memories and messages she has read. A second image can provide the last photograph. The LM Studio request uses the existing model runtime slot when installed. Inference failure backs off without inventing decisions.
3. The model chooses an action, target and any text, timing, attachment or memory. The world checks reach, posture, phone possession and device availability. Navigation uses collision checks against the bed and room boundaries. Gait follows metres travelled. The avatar uses joint targets, two-link inverse kinematics, skinning, gaze, grasp and contact poses.
4. The world saves the accepted action and a unique ID. The **effect** wait prevents another choice until an outcome exists. At restart, the controller reconciles the saved action with the process cursor. Only the action identity and success status enter the workflow record.
5. When holding the phone, the resident can read, take a photo or send a message. The app scrolls, types, presses Send and acknowledges the result. A photograph is separate from sending. A fresh frame from the settled pose is required. The receipt and database effect commit together. Exact retries reuse the result. Stale actions and changed retries fail.

A text from the owner interrupts waiting or sleeping. It becomes a notification immediately. The model receives its contents after a read acknowledgement. A pending model response is discarded if the owner pauses or another message arrives during inference. An unanswered outbound message starts a configurable interval before another spontaneous text. The next incoming message opens a new turn.

## Phone use

She can work across Android apps, including downloading verified apps and navigating a browser. Ask her to open the clock, use a calculator or look something up. The **Android** tab shows the device, the foreground package, controls for your review and manual takeover while paused. See [handset operation and limits](android/README.md#using-other-apps).

## Room colors and lighting

She can choose a look herself or respond to a text such as “Make the walls lavender and dim the vanity to 25%. Leave the other lights alone.” Open **Activity** to see the target during a transition and the saved values afterward. You can ask her to undo her last decorating change or restore the original room.

The model can choose `style_room` from anywhere, including in bed and while Android is offline. With the `custom` target she supplies one entry per change, in any order. For example, this choice leaves the vanity, daylight and all other surfaces alone.

```json
{"action":"style_room","target":"custom","text":"","intent":"Get ready for the evening","room":[{"stringColor":"#6044ff"},{"ceiling":0},{"bedding":"#17412e"}]}
```

- `walls`, `paneling`, `bedding`, `curtains` and `rug` accept six-digit hex colors or `original` for that surface.
- `ceilingColor`, `vanityColor` and `stringColor` each control a light group. Set `ceiling`, `vanity` or `string` to 0–100% for brightness. The vanity switch and `power` control all three groups while preserving their settings. Setting positive brightness wakes the master switch unless the choice explicitly keeps it off.
- `daylight` admits 0–100% of the available outdoor light, which varies with local time. A small ambient contribution keeps the scene legible in darkness.
- The `previous` and `original` targets take no edits. They restore the previous settings or the initial room, including master power.

The world validates the entire choice before beginning a 3.2-second hand gesture and fade. Both endpoints survive pause and restart. Materials and lights are shared by the mirrors, observer, eyes and handset. Once a change settles, older camera frames cannot replace the new view. Saved photos retain their original appearance.

## Run on an Apple Silicon Mac

From a separate checkout of BiomeRTE, use Python 3.10+, Node and npm, Chrome and an authenticated local LM Studio server with a vision-capable model. The default model is `qwen3.5-9b` on loopback port 1234. The token, when used, belongs in `~/.local/share/biome-lmstudio/api-token`. The model scheduler is loaded from `~/.local/share/biome-model-runtime`. No model credentials or personal assets belong in Git.

```sh
cd providers/room-resident
npm ci --no-audit --no-fund
python3 install_mac.py
python3 android/install.py
python3 server.py --open
```

The room starts at login under `org.biomerte.room.resident`. The [Android handset](android/README.md) runs under `org.biomerte.room.phone`. First boot downloads a Linux guest, Docker and Android components. The dedicated guest has no host directory mounts. Its Android 14 container has its own persistent data and uses the app's rendered viewfinder. System-wide Camera2 wiring is a separate x86 Linux configuration. Messages are exchanged with a private browser thread, with no carrier number or SMS subscription.

For a foreground run without the LaunchAgents, use `python3 server.py`. The optional `--no-brain` flag leaves the room idle for deterministic tests. The `--no-render` flag omits the camera process. Neither flag substitutes artificial responses. The server binds to 127.0.0.1 on port 18765. The owner, renderer and handset use different credentials.

## Pair one owner browser on home Wi-Fi

On the trusted network run the following on the Mac.

```sh
python3 lan.py --install
python3 lan.py --fingerprint
python3 lan.py --invite
```

Use the Mac's local HTTPS address on port 18766. The server certificate is self-signed. Verify its SHA-256 fingerprint through a trusted channel before pairing. The one-use code expires in 48 hours. A successful exchange stores a separate browser key on that device and replaces the previously paired key. The permanent loopback key never has to leave the Mac. Use `python3 lan.py --revoke` to remove the pairing and outstanding code. Reinstall the listener after a trusted network identity or address change. It does not open a public tunnel. A device outside the subnet needs another trusted access path.

**Pause** freezes the resident and cancels unacknowledged phone commands. The conversation remains available. **Room**, **Her view** and **Phone lens** show the same world from different cameras. The **Android** panel shows the actual guest screen. A phone resting face-up on the vanity can show only the tabletop through its rear lens.

## State and rig

The Mac installation keeps private data in `~/.local/share/biome-room/data`. The SQLite database contains state, memories, messages and photos. The last unshared photograph is replaced on recapture. Shared photos remain with the conversation. The camera feed stays in memory. The private controller keeps two runs and bounded wait and event histories. Back up the data directory while stopped. Treat the entire directory, guest volume, browser profile and signing material as private.

The default character is a clothed procedural stand-in. Supply private skinned GLBs as `models/rose.glb`, `models/sage.glb` and `models/indigo.glb` under the data directory. These IDs correspond to closet positions. The included adapter uses a Y-up, positive-Z-forward skeleton and recognizes the 29-joint wardrobe rig. A different skeleton can pass bone-name overrides to `loadModel` in [body.js](web/body.js). Body motion drives the mesh in real time. Baked choreography and soft tissue animation do not drive new movements. Limbs and fabric can intersect on deep bends. Garment changes exchange dressed meshes during a reach.

An optional `data/resident.json` changes the next decision without restarting the server. The wardrobe mapping should describe the installed outfits. The interval is measured in seconds between decisions after the previous choice. Explicit waits and sleep can take longer.

```json
{
  "model": "qwen3.5-9b",
  "vision": true,
  "structured": true,
  "interval": 12,
  "followup_seconds": 14400,
  "personality": "",
  "wardrobe": {
    "rose": "rose outfit",
    "sage": "sage outfit",
    "indigo": "indigo outfit"
  }
}
```

## Verify or stop

```sh
python3 -m unittest discover -s tests -v
python3 -m unittest discover -s android -v
node --test tests/*.test.mjs
bash android/app/test.sh
```

The native process test needs the BiomeRTE checkout. The app transport suite needs Java. See [device acceptance](android/app/README.md#opt-in-handset-acceptance) for the real Android and renderer checks using disposable state. The scripted device test does not assess the language model. For autonomous verification compare the live turn count, workflow phase, action outcomes, phone receipts and a fresh screen and lens. Login registration alone does not verify the app.

Use `python3 lan.py --uninstall` and `python3 install_mac.py --stop` to remove the optional listener and resident services. Follow the Android guide to stop the phone and VM without clearing their data.
