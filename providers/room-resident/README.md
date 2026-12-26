# Room resident

This optional provider runs a second local assistant in a persistent bedroom. It has a private BiomeRTE controller and uses the existing local model scheduler. Installing it leaves the primary assistant, enrolled providers and site definitions unchanged.

## How a turn works

1. A headless Chrome session renders the room, character, eye view and active phone lens without an owner browser. The phone screen texture comes from Android. The observer camera can orbit separately.
2. On an open **choose** wait in [resident.bpmn](resident.bpmn), the model receives the current view, room and body state, available actions, current objective, recent outcomes, memories and messages she has read. A second image can provide the last photograph. The LM Studio request uses the existing model runtime slot when installed. Inference failure backs off without inventing decisions.
3. The model chooses an action, target and any text, timing, attachment or memory. The world checks reach, posture, phone possession and device availability. Navigation uses collision checks against the bed and room boundaries. Gait follows metres travelled. The avatar uses joint targets, two-link inverse kinematics, skinning, gaze, grasp and contact poses.
4. The world saves the accepted action and a unique ID. The **effect** wait prevents another choice until an outcome exists. At restart, the controller reconciles the saved action with the process cursor. Only the action identity and success status enter the workflow record.
5. When holding the phone, the resident can read, take a photo, record a video or send a message. The app scrolls, types, presses Send and acknowledges the result. Capturing media and sending it are separate choices. A fresh frame from the settled pose is required. The receipt and database effect commit together. Exact retries reuse the result. Stale actions and changed retries fail.

A text from the owner can interrupt a voluntary wait or nap. During scheduled sleep it stays unread for the waking resident.

## Daily sleep

The Room follows midnight to 8 AM in America/Boise by default. **Activity → Daily sleep** lets the owner change bedtime. The end stays eight local clock hours later. On daylight saving transitions the default window is seven or nine elapsed hours. The server saves the setting with the world and checks the clock on startup and during each tick. The owner can also post `{"start":"00:00"}` to `/api/sleep`. The owner state exposes `sleep` with the next transition and the SenseNova supervisor's status.

Sleep leaves the room, inbox, owner controls and existing goals in place. It does not choose a pose or send Sophia to bed. A recording keeps the frames already sampled. Incomplete motion is recorded as interrupted. Outstanding Android input can return a receipt but cannot replay. Unconfirmed input remains uncertain. A fresh eye view is needed when physical work resumes. Manual pause and `--no-brain` remain in effect across wake-up.

While asleep, the enabled local Qwen engine can use one deep reasoning thread to review the preceding waking interval, including actions, observed outcomes, thoughts and related notes. Sophia can choose what to revisit, save or revise, leave herself a continuity note or finish for the night. The review uses a separate durable cursor and does not mark messages read. It has no live imagery or path to send messages, act in the room or control a phone. Day and night model results that cross the boundary are discarded.

Keep the Mac awake, the Room service running and the retained-disk SenseNova supervisor available. The schedule requests a compute stop on qualified SenseNova decision workers. **Stop requested** means provider confirmation is still pending. Only a verified scheduled stop on the same lease can trigger wake-up. An explicit owner stop takes precedence. Expired leases, financial stops and watchdog limits still apply. The schedule never rents replacement hardware, releases a disk or controls training, caption or video jobs. Disk storage can still incur charges during sleep. A missing, unqualified or unsupported worker cannot be powered off by this service.

## Routine Coach in the Room chat

The owner, Sophia and Routine Coach share one chronological thread. The browser labels them You, Sophia and Routine Coach. Sophia sees each speaker after her phone acknowledges a read. Only owner messages can become owner-directed phone requests. A coach check-in cannot approve a gesture, cancel a task or replace the owner’s request.

For coaching and scheduled check-ins, use the Mac client from the active Room provider. Run `python3 coach.py read` for shared text from the first coaching message onward. Pipe the check-in to `python3 coach.py send --id DELIVERY_ID` on standard input. Use a distinct ID per check-in and reuse it for retries. Require the returned sender to be `coach`. If delivery fails, retry as coach and never switch to the owner credential.

The client calls the loopback-only `/api/coach/thread` using its own chat-only key. It has no access to earlier personal messages, attachments, the live view, memories or device controls. Legacy `sophia-coaching-`, `sophia-coach-` and `routine-coach-` delivery IDs on the original endpoint are reserved for coaching. Existing deliveries in those namespaces keep their position and read status. Message wording never selects the sender.

## Phone use

She can work across Android apps, including downloading verified apps and navigating a browser. Ask her to open the clock, use a calculator or look something up. The **Android** tab shows the device, the foreground package, passive task status and optional manual controls. See [handset operation and limits](android/README.md#using-other-apps).

### Google Play and progress

[Set up the private Play phone](android/PLAY.md) to test the Room app on an official Google Play image for Apple Silicon. It runs in Android Emulator directly on the Mac, with separate device data. The Docker volume is preserved. The owner can also review the two SDK agreements from the Android panel if a trusted operator has staged them using `play_avd.py terms` and the signed Room APK is available in the private data directory. Setup uses a private SDK at `~/.local/share/biome-room/play-phone/sdk`. The listener is limited to the paired owner. SDK acceptance and authorizing a device switch are separate from Google account sign-in.

Use `python3 android/play_signin.py` in the Mac GUI session for private sign-in. It pauses an active resident, takes the relay offline, and opens the same device without model screen access. Close the emulator window after signing in to restore the original service and pause setting. Keep passwords and verification codes out of messages and notes. App availability, regional restrictions and compatibility are determined by the Play service.

The resident can search Play by app name or open an exact package listing. The Android tab shows the current objective, progress and an optional stop control. A launch requires the expected foreground. An installation needs fresh installed-package evidence. A general task can be marked complete when a visible label matches the model's reported evidence. This last check cannot independently verify an external service outcome.

- An owner instruction that the resident has read authorizes its matching emulator steps. Launching an app, navigating its controls, handling a relevant Android dialog, or saving requested profile fields does not need a second Room approval. A screen label, remembered note or model proposal cannot grant permission. She skips out-of-scope actions, changes strategy and leaves private credentials alone.
- Try “Open Clock”, “Search TikTok for birds”, “Go to the next video on TikTok”, or “Open my TikTok profile”. The resident rechecks the current app and controls after each gesture. During profile setup the resident validates the editor, types or replaces the requested value, saves and checks for the value on the profile before reporting success. TikTok controls vary by version and account. Availability or rate limits on usernames can prevent a change.
- In Android, expand **TikTok · Quick actions**. Browse 1–30 distinct clips on For You or Following, search a topic, follow an exact @handle, or like, save or follow the current item. Open **Create from Gallery** to preview a synced capture. **Save draft** and **Post to TikTok** are separate actions. Posting uses the current TikTok account and audience settings.
- Use **Memory → TikTok criteria** to describe your intended audience, interests, follow criteria and comment style. Text “TikTok feedback: Prefer original choreography over reposts” for an explicit correction. Relevant preferences and recent experiences are retrieved for each For You decision. You can edit or delete these notes in Memory. A confirmed input only establishes what the phone did, not the quality of the choice.
- Android streams the latest matching display to the visible Android tab over the authenticated LAN WebSocket. When WebSocket upgrade is unavailable, the viewer tries a streaming HTTPS response and falls back to snapshots. The capture cadence still depends on the emulator.
- On For You, use **Like**, **Follow**, or type into **Comment on this video** and choose **Post comment**. You can also text “Like this video”, “Follow this creator”, or “Comment: Great timing!” while the clip is visible. Comments use 1–100 printable ASCII characters, single spaces and no `%s`. The helper checks the text before posting and does not retry a submission without confirmation. If the video changes, clear the draft before commenting on the new clip.
- Text examples include “Browse 5 videos on TikTok”, “Browse the TikTok Following feed”, “Like this TikTok”, “Save this video on TikTok”, “Follow @creator on TikTok”, “Save your latest photo to TikTok drafts” and “Post your latest selfie to TikTok with caption Good morning”. Captions support 100 printable ASCII characters with single spaces and no `%s`. A capture still rendering or syncing stays pinned. She rechecks it automatically after syncing.
- She can select a feed and video count herself. During her own For You browsing she decides independently whether to like, follow, write a comment or skip. Her choices appear in the raw model log as `for_you`. The journal records decisions and observed results separately. Manual control suspends her actions. Explicit browse-only shortcuts stay read-only. If TikTok asks for contacts or notifications during a routine, Room declines that optional access. A slow app launch can continue once the actual TikTok foreground is visible.
- These routines run on the paired Play emulator. They use the ordinary Room controller, foreground checks, Android receipts and new accessibility observations. The media shortcut opens one verified DCIM/Room item with a temporary read grant. It never chooses a gallery thumbnail by position. When a control disappears she tries another route. She keeps the original target, and watches for a result after an uncertain submission without sending it twice.
- Android tasks continue unattended. A failed route triggers another observation with increasing delays from 4 seconds to 4 minutes. She can do other things between attempts. Retries survive a restart. **Stop task** cancels further work, and **Take control** and **Return control** are for intentional manual use.
- The active phone context is smaller than a room turn. It contains the objective, recent outcomes and the latest safe view. An observed success, failure or interruption survives a restart independently of the chat history.

## Ray-traced photos and videos

With the [Mac prerequisites](#run-on-an-apple-silicon-mac) in place, run these commands from `providers/room-resident`. Skip the Homebrew step if `ffmpeg` with `libx264` and `ffprobe` are already available.

```sh
brew install ffmpeg
bash install_studio.sh
python3 install_mac.py
```

The studio installer places a private copy of Blender 4.5.9 LTS in `~/.local/share/biome-room/studio`. The last command installs or restarts the resident. Keep the existing Android installation. For a foreground run, `ROOM_BLENDER` can point to another Blender executable. `ROOM_STUDIO_DEVICE=AUTO` selects Metal when available and otherwise uses the CPU. Set it to `CPU` or `METAL` to require a specific device.

1. Text her “Take a selfie and send it to me” or “Record a one-second video with the front camera.” She needs to hold the connected phone. Both actions support the front and rear lenses, including rear-camera mirror shots.
2. Open **Gallery** in the paired owner view or tap a message attachment. **Camera preview** shows the initial still while the original renders. The Android thread uses a still for video attachments. Check frame progress in the viewer.
3. When **Ray-traced original** appears, inspect a photo at **Actual size**, play a video or choose **Download**. Sending an attachment shares the latest capture in the private conversation.

| Capture | Output | Maximum Cycles samples per pixel |
| --- | --- | --- |
| Photo | 2160 × 3840 JPEG | 32 |
| Full Cycles video | 1080 × 1920 silent H.264 MP4 at 24 fps, 1–30 whole seconds (default 4) | 12 per frame |

The Android receipt, preview and scene settings commit together. A separate local worker reconstructs the room in headless Chrome from the saved pose, lens choice, simulation time, outfit, model release and lighting. It advances the character and cloth simulation at fixed intervals. Blender Cycles traces reflections and indirect light and applies lens focus, skin shading, denoising and AgX color management. FFmpeg assembles the movie and `ffprobe` checks the result before publication.

For full renders, adaptive sampling starts checking after eight samples for photos and four for video. The first complete scene starts the video render while Chrome prepares later frames. At most three geometry packets wait on disk. Each garment stores its triangle pattern once and sends updated vertices and hidden faces as it moves. Interrupted older movies retain their original sampling and shading settings.

Skin pores, cloth weave and denim twill use separate bump maps anchored to the moving surfaces. Fine relief fades as it becomes too small to resolve. The renderer also uses directional hair highlights, separate eye and lip finishes, glass transmission, floor reflections and woven rug shading. New full Cycles video frames stay lossless in PNG until the final H.264 encode. The encoder labels the color matrix, transfer function and range, and can finish older jobs with JPEG frames.

Rendering can take much longer than recording. A four-second clip needs 96 frames and shares Mac resources with the local model. Photos take priority between video frames. An open viewer can share the Mac with a new export after every active feed has delivered fresh frames for 15 seconds. If a requested view stalls for five seconds, the worker releases its current render and queues it again with completed frames intact. Interrupted jobs reuse completed frames after restart. If processing fails, check free disk space, the installed tools and the original Portrait release, then select **Retry render**. Failed jobs keep diagnostics under `data/Gallery/.frames/<id>/render.log` when available.

Clips replay the handheld capture pose with natural motion. She cannot dance or walk during recording. Fine detail depends on the installed model and materials. Reflections and exposure can differ from the preview, and cloth intersections or flicker may remain. Processing covers the Room camera only. Other Android apps and physical cameras use their own capture paths.

### Automatic Wan video

New automatic Room recordings use `continuity-v2`. The camera saves a raster preview, depth and pose at the original frame rate. Cycles traces the window endpoints plus selected changes in recorded motion, expression, contact, props, camera or lighting. The shutter fixes these indices for retries. The controls archive holds the lossless ray images in `appearance/`, indexed by original frame number and bound to the source movie by SHA-256. Full Cycles comparisons remain available from the unrendered recording. Existing jobs keep their original schedule, including the single shared endpoint in `balanced-v1`.

A quiet 96-frame clip uses frames 0, 48 and 95 for appearance. Wan receives 49 then 53 samples. The second call uses generated frames 44–47 as motion history and the same appearance image at frame 48. The overlap and one held tail sample are discarded, leaving 96 unique frames. The 81-sample limit can require an extra call for longer recordings.

One Z-Image process loads the selected adapters for the pending keyframes. It renders the clearest frontal view first, using projected landmarks and measured depth to avoid occlusions. If no usable face is visible, the first frame guides the scene and face guidance is disabled. For comparable views, the input receives a small amount of aligned facial detail from that fixed reference, excluding eyes and lips. Each exposure keeps its own pose and lighting. The job saves the checkpoint, adapter hashes and weights, reference index, prompt and generation settings. After interruption it verifies saved results before resuming.

Local checks measure unexpected changes in appearance relative to the source images. These are visual heuristics and cannot verify identity. A flagged image gets one alternate seed before rental. The better usable image is retained, with a gallery warning if drift remains. Two unusable results stop that job before rental. The gallery numbers frames from one.

Wan stays on the GPU across windows when estimated weights plus activation headroom fit in free VRAM. A CUDA memory failure rebuilds the pipeline from the local cache with CPU offload and retries the affected window with the original seed. Rental teardown is unchanged. The inference receipt records the memory mode and any fallback. Wan remains at 30 steps. To qualify fewer steps, hold the clip, checkpoint, seed, prompts, depth, keyframes, window schedule and inference settings fixed. Compare motion, identity, hands, reflections and boundary continuity as well as inference seconds.

### Android album

While the resident is active, the enrolled Play emulator receives finished originals in `DCIM/Room` by default. **Saved on phone** confirms a verified copy and Android media indexing. Disconnected transfers retry later. The owner Gallery works independently. Docker and physical devices are excluded from automatic copying.

Android apps with media access may see these files. To disable future copies, run `touch ~/.local/share/biome-room/data/disable-phone-album` or set `ROOM_PHONE_ALBUM=0` in the resident process environment. Existing copies remain on the phone.

## Her notebook

Open **Memory** in the paired owner view. Choose **Edit** under a note or **Add memory**. Scroll the fields above the Save and Cancel buttons. Save checks the original version. If the note changed, review the current version alongside your draft before deciding whether to replace it. Search by topic or follow a link to a related note. Try asking her to remember a preference, correct a note or recall a project. She can also choose to create, revise, link, recall and archive notes. Recent conversation supplies search terms after read acknowledgement. The model sees a bounded mix of related notes and recent experiences, including verified room and phone milestones. An old note never grants approval.

The private SQLite database is authoritative. A searchable index uses FTS5 where available and falls back to token matches. The first upgrade imports the previous short memories once. Open `~/.local/share/biome-room/data/Memory` as an Obsidian vault to browse the generated Markdown and backlinks, beginning at `Home.md`. Local file edits are preserved but do not sync back. Make corrections through Memory. Owner entries accept contextual years and counts such as “in 2026” or “1000 followers”. Keep credentials, codes, URLs and private contact details out of the notebook. Raw screenshots, phone control labels and message transcripts are excluded from automatic notes. Filtering of model-authored notes is best effort. Treat the entire data directory as private.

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

For a foreground run without the LaunchAgents, use `python3 server.py`. The optional `--no-brain` flag leaves the room idle for deterministic tests. The `--no-render` flag omits the camera process, studio worker and album sync. Neither flag substitutes artificial responses. The server binds to 127.0.0.1 on port 18765. The owner, renderer and handset use different credentials.

## Pair one owner browser on home Wi-Fi

After updating the Room files, run `python3 install_mac.py` from the installed checkout.
It bundles the interface, Three.js and styles into one HTML response before restarting.
It waits for the new resident process and checks the response and browser files over loopback.
If the Wi-Fi service is already installed and active on the same pinned network, the
installer also reloads it and checks those files over HTTPS. The phone and existing
pairing stay in place. A successful request for the HTML alone can miss a failed
JavaScript import.

On the trusted network run the following on the Mac.

```sh
python3 lan.py --install
python3 lan.py --fingerprint
python3 lan.py --invite
```

Use the Mac's Bonjour name on port 18766 if your device resolves .local names. The listener follows a new DHCP lease on the same interface, subnet, router and hostname. A bookmark using the previous IP will stop working. To use the current IP or switch to a different hostname, request a fresh code with `python3 lan.py --invite`. Chrome saves the pairing for each address separately. Reinstall the listener after a trusted network identity change.

Android and other mobile browsers use the Mac to render the live view. Desktop browsers switch to the same view if local WebGL, model loading or decompression fails. Drag or pinch in Room or Follow to orbit or zoom. Her view and Phone lens use the resident's own cameras. Up to four open pages can share the Mac camera. Each receives its own lens, framing and current JPEG, held in memory for up to two seconds. A fabric grip temporarily keeps the renderer on its originating camera. Switching cameras invalidates it. Room and Follow keep per-page demand open for twenty seconds (ten for legacy clients). Other lenses expire after three seconds. During a stall the viewer labels the last screen-free image and suspends picking. Each authenticated response for the same per-page camera and room revision may renew that still for at most fifteen seconds, with a ninety-second total limit. No phone pixels qualify. Older clients retain the twenty-second limit. Frame cursors avoid retransmitting identical images while waiting for the next render. Expiring the displayed image does not cancel an incoming replacement. Refreshing the browser keeps its pairing.

The server certificate is self-signed. Verify its SHA-256 fingerprint through a trusted channel before pairing and after an address change. The one-use code expires in 48 hours. A successful exchange stores a separate browser key on that device and replaces the previously paired key. The permanent loopback key never has to leave the Mac. Use `python3 lan.py --revoke` to remove the pairing and outstanding code. The listener does not open a public tunnel. A device outside the subnet needs another trusted access path.

**Take control** freezes the resident and cancels unacknowledged phone commands. The conversation remains available. **Room**, **Her view** and **Phone lens** show the same world from different cameras. The **Android** panel shows the actual guest screen. A phone resting face-up on the vanity can show only the tabletop through its rear lens.

## Away from home

Open the owner-private Room Site and sign in with the owning ChatGPT account. The Site is already paired to the Mac. Local Wi-Fi pairing remains independent. The Site sends signed requests to the same BiomeRTE stream gateway used by Rover. The Room has separate credentials and a dedicated HTTP path. Its receiver accepts only the existing owner and static routes. The owner key stays on the Mac.

The signed request verifier is in `away.py`. The receiver runs as the `org.biomerte.room-away` LaunchAgent in `~/.local/share/biome-room/away`. The private directory contains `config.json` (gateway HTTPS origin, scoped link credential and separate signing key), the receiver and the gateway's `biomerte/room_transport.py` and `biomerte/rover_transport.py` from BiomeRTE-Heorku-Gateway-Stream f21b8e4. Keep the configuration and log files on the host. Use a Python environment with aiohttp 3.12 or later in the 3.x series. The receiver uses the current deployment's LAN allowlist and does not start a listener.

To disable remote access without stopping the resident or home viewer, unload the Room receiver with `launchctl bootout gui/$(id -u)/org.biomerte.room-away` and remove its LaunchAgent plist. To recover an existing installation after an interruption, use `launchctl kickstart -k gui/$(id -u)/org.biomerte.room-away`. Verify that a signed owner request loads the thread and that the observer returns JPEG data with the camera metadata. Leave the Site restricted to its owner.

## State and rig

The Mac installation keeps private data in `~/.local/share/biome-room/data`. The SQLite database contains state, memories, messages, camera previews and render settings. Finished originals and posters live in `Gallery` under that directory. The camera roll displays the newest 24 captures and keeps older renders on disk. Shared media remains linked from the conversation. An unshared photo without a render job is replaced on recapture. The live camera feed stays in memory. The private controller keeps two runs and bounded wait and event histories. Back up the data directory while stopped. Treat the entire directory, guest volume, browser profile and signing material as private.

### Silk and Portrait

A verified Silk kit adds physical fabric controls and a fully articulated face to the Portrait skeleton. Older private kits keep their original controls. Try “Put on your ivory outfit and show me the second dance,” “Wave, then sit on the bed” or “Tilt your head 15 degrees toward your shoulder and raise your left arm.” She chooses one action at a time. **Follow** tracks her at close range. Drag to orbit and pinch or scroll to change the distance. **Activity** shows her current outfit, hairstyle, action, planned sequence and any pose angles.

- `pose` supports wave, open_arms, reach, stretch, frame_face, look_back, balance and custom. She can specify local offsets across 27 groups and 81 axes, including each finger. A focused local inference refines custom poses. The world checks ranges and array lengths before any movement. Pose durations run from 2 to 30 seconds.
- `dance` plays the supplied Dance or Steps performance for 10 or 8 seconds on the rug. Choreography drives the skeleton and facial channels. The supplied mechanics and joint solvers deform the visible surfaces. **Her view** follows the resulting head transform.
- `change` selects Pink, Blush, Berry, Stripe, Ivory, Swim, Sport, Short or Studio. The closet uses lightweight hanging versions of each garment. She retrieves the new look from the rail, gathers the garment in her hands and lets the fabric settle. With separates, she changes the upper layer first. `hair` selects HairBraid or HairLoose at the vanity.
- She can use a free hand to move a section of her hair. Try “Tuck your hair behind your right ear” or “Drape your hair over your left shoulder.” The resident can also choose a `groom` target during a walk. The side is hers. The section is the temple, side, length or back. Loose hair has all eight sections. The tied braid has two temples and a single left-side plait. Lifting lets the lock settle again. A tuck, sweep or drape is remembered until released or the hairstyle changes.
- Hair guides follow the actual thumb and index pads, with collision against the body, garments and bedding. A photograph stores the selected placements. In a reclined pose the cheek and jaw surface responds to gravity relative to the head. A fitted performance can also supply a head-local gravity vector when the camera moves independently.
- She can sit from across the room. When a chosen activity needs free hands, the planner stands her up if needed, walks her to the vanity to put down a held phone and retrieves it afterward. A phone already on the vanity stays there. Motion phases use the normal navigation and reach constraints. The saved sequence has a single workflow action ID. Pausing and resuming does not issue new handset commands.

#### Using the interactive wardrobe

- In **Room** or **Follow**, orbit and zoom to the garment, tap **Fabric**, then hold a visible fold. Drag and release. Use **Done** to return to camera controls. On mobile the Mac uses the same camera and aspect ratio as the displayed frame. The brief framing message means the camera is settling. For a sleeve, try the Blush pullover, grip the ribbed edge and slide toward the elbow. Friction can keep it gathered. The inner jersey is fixed and opaque.
- In **Style → Wardrobe** choose a look, hair, or a motion available for the current garment. The resident can also act on requests such as “Put on Blush and push up your left sleeve.” Pink, Berry, Stripe and Ivory let her crouch to adjust one trouser cuff or both together. Resume the room before asking for movement.
- **Expression** has a neutral face and 14 expressions, strength and 42 individual controls. Arc 24 kits prepared with the lip solver add 12 more. Under **Fine adjustments**, use **Corners** to stretch or tuck each side, **Lip movement** to lift the upper lip or lower the bottom lip independently on each side, and **Lip contact** to close, part or roll the lips. Try a small lift on one side with the lips gently sealed. Left and right are the resident’s own. Clear fine adjustments to return to the preset.
- **Makeup** offers palettes, six separately tinted layers and a freehand brush on the face map. Loaded brush strokes use that same map in the room and in the photo studio. Save and load facial looks as JSON. Brush limits are 64 strokes and 900 sampled points.
- Each local model prompt includes the outfit, current styling, hair and measured clothing fit, even while using the phone or refining a pose. The Mac measures seam displacement in millimetres relative to nearby joints and the share of lower hair falling in front of and behind each shoulder. It sends measurements independently of camera encoding. Stale readings carry their age and cannot trigger a reach. She can use `prefer_fit` to remember a preferred position. A deliberate cuff roll applies only to the current wearing.
- If the browser stalls, a local Node process runs the same enrolled model without drawing images. It follows the current pose and garment physics. Individual folds may differ after a handoff, so the resident waits for the fabric to settle again. Only the solver that started a correction can confirm it. A camera outage still appears as a camera outage. If both sources are unavailable, the prompt distinguishes the last measured state from current feedback.
- If a shift persists, a free hand can reach, pinch, tug and let go during a walk, dance or compatible pose. The foreground action keeps its own clock and identity. A viewer grip, phone gesture or supporting hand takes priority. Correction requires measured contact and a fresh reading after release. Misses and ineffective tugs slow down retries. The owner can inspect recent attempts and sample counts in `/api/state` under `appearance` and prompt coverage under `brain.appearance`.
- The Portrait rig shapes the lower abdomen, hips, seat and upper thighs together. The fitted patterns follow the same contours, with extra clearance over the seat when the shorts fold. Long trousers follow the moving body through the cloth solver.
- Styles and fit preferences survive a restart. Folds and grips live only in the active simulation. Desktop WebGL has local cloth until **Fabric** connects to the live Mac view. A disconnected grip expires after three seconds. The fixed ivory panels stay opaque. Separate scalloped lace extends beyond the neckline, chest band, waist and leg openings. The skin beneath the net shows through the spaces between threads in both the viewer and the studio.
- Motion uses arm and finger targets, hand contact, a staged transfer and gravity-driven settling over a fitted base. It approximates changing clothes. It does not thread each limb through a separate opening. Tight bends and overlapping layers can still intersect. Original Portrait releases switch whole looks during the reach.

#### Practice, learning and handling objects

Open **Style → Practice** on a paired viewer. Perform an existing movement or choose a discipline and let her invent a pose or a routine. A name is optional. Her completed attempts appear under **Her poses** or **Her routines**. **Move an object** offers each present item and a destination. A nearby spot lets her choose a short displacement. **Style → Makeup** has separate controls for a direct preview and for asking her to use her brush.

She can also choose these actions herself or respond to texts after the phone acknowledges a read. Try “Show me a handstand”, “Do a yoga routine”, “Invent a new gymnastics routine and remember it as Evening Line”, “Show me Evening Line again”, “Move the lipstick onto the bed” or “Do your own makeup”. Ambiguous and compound requests still use the local language model.

- `practice` and `routine` play fitted joint targets. `explore` searches variations or transitions, accepts an optional base, and can take explicit joints or an ordered list of two to eight pose names. The world commits joint values or a sequence, timing and play count on completion. Pausing and restarting preserve the current phase. The movement repertoire lives in the private Room database.
- The 10 yoga poses, seven gymnastics poses and six sequences include single-leg balances, floor positions, jumps and a handstand. The trainer fits joint offsets to this skeleton. Playback plants measured support points and uses ballistic flight for jumps. It does not learn dynamic balance or simulate recovery from falls.
- `move_object` uses the same approach, hold and placement simulation as the handset and the makeup applicator. The resident rehearses a short tug, adjusts pressure and retains measured grip results per object. A fixed 120 Hz solver checks opposition, integrates the load separately under gravity and friction, and samples the result for the rig, mirrors and cameras. A missed or slipping grip can fail. The renderer fits the articulated fingers to the requested contacts. It does not drive the authoritative world from a client's frame rate.
- The 76 entries in `web/objects.json` include the handset, hanging outfits, drawers, loose props, textiles and furniture. The current outfit uses the wardrobe controls instead. Heavy pieces slide with two hands. Some placements require clearing space first. The room shell and built-in features remain fixed. The physics uses approximate contact surfaces and support bounds. Large or crowded items, soft goods and extreme reaches can still intersect.
- **Gallery** reports queue position, tile and sample counts when available, and delayed log updates. Older shutter records retain their original layout. Each new capture stores its own object transforms, without the private practice book or grip history.

To refit against a separately enrolled private pack and exercise the dressed rig, run from this directory.

```sh
export PORTRAIT_PACK="$HOME/.local/share/biome-room/data/models/portrait.gz"
node train_movement.mjs
node --test --test-concurrency=1 tests/*.test.mjs
python3 -m unittest discover -s tests
```

#### Prepare a private Tempo, Dance or Silk release

Use a fresh private copy of the matching source and offline viewer. Verify the source checksums and review the scripts before running them. Use the source's Node dependencies, Python with NumPy and SciPy, and the Room provider checkout.

```sh
umask 077
room="$PWD"
cd "$SILK_SOURCE"
sha256sum -c SHA256SUMS
npm install
# Use the corresponding offline viewer. Tempo includes its fitted surfaces.
if test -f restore20.py; then
    python3 from_viewer14.py ../Tempo.html
    python3 restore20.py
    python3 validate20.py
else
    # For Dance use the matching '../Dance(1).html' instead of ../Silk.html.
    python3 from_viewer14.py ../Silk.html
    python3 boundary17.py
    python3 material17.py
    python3 organ17.py
fi
python3 pack16.py
python3 "$room/prepare_portrait.py" "$PWD" "$PRIVATE_STAGE"
cd "$room"
PORTRAIT_PACK="$PRIVATE_STAGE/portrait.gz" node --test tests/*.test.mjs
python3 -m unittest discover -s tests
```

Tempo supplies the revised body, support field, garment panels and hair guides. It preserves the joint animation from Dance. Both solvers trace the touched triangle to the particles in that fold, even when two trouser legs are close together. During a change the solver keeps the motion of each layer that stays on.

Deploy the matching portrait.gz, portrait.sha256, silk.sha256 and face.png together under the private models directory, keeping the old portrait.gz in `models/releases/<old digest>/` for pending camera jobs. The digest in silk.sha256 enables the extra controls only for that exact pack. Restart using install_mac.py and reload owner views. Do not commit models, textures, prepared runtime code or saved looks.

#### Arc 24 and articulated lip contact

Use the complete reviewed Arc 24 export as the source for `prepare_portrait.py`. Keep its expression module, matching skin maps, eye shaders and `arc24` directory together. An older viewer rebuild can overwrite those files. Include the generated `lips.sha256` with the four release files above. Only a matching release enables the extra channels. A stale marker leaves the existing controls available. Keep earlier packs for pending captures.

The rig derives its mouth boundary from the private mesh. The live view, mirror and studio share the same surface displacement and inner mouth lining. Presets recruit secondary movements automatically. Sparse overrides are absolute values from zero to one. The muscles use a geometric approximation with a limited closing distance. A high jaw opening or extended tongue can prevent a full seal.

#### Rigid jaw in private portrait kits

A kit with `arc26/jaw.json` uses its own pivot, opening angle, forward slide, side travel, yaw and clearance. Supply the matching mouth geometry with unweighted lower teeth and gums. The upper row follows the skull. The lower row shares one rigid transform. Older kits keep their authored jaw displacement. Jaw opening, left and right travel, lip controls, and the saved expression format stay compatible.

Run `node --test tests/jaw_motion.test.mjs` to check the joint and run the full suite with `PORTRAIT_PACK` set to the trusted release. Keep the measured profile and meshes in private model storage.

### Install a private Portrait release

Build only from reviewed source. The bundle contains executable rig code along with the exterior mesh, textures, physics field and animation. Keep it outside the checkout. The source needs its own exporter dependencies and esbuild. In the trusted Portrait directory, run `python3 restore.py`, `python3 refine.py` and `python3 export.py`. Then from this provider run the following with the source directory in `PORTRAIT_SOURCE`.

```sh
umask 077
models="$HOME/.local/share/biome-room/data/models"
python3 prepare_portrait.py "$PORTRAIT_SOURCE" "$models"
PORTRAIT_PACK="$models/portrait.gz" node --test tests/body.test.mjs
python3 install_mac.py
```

The service reads `portrait.gz` and `portrait.sha256` on startup. Keep the recorded digest with your private deployment records. Authenticated owner and renderer clients check it again before importing the rig. The checksum detects corruption. It cannot authenticate an untrusted model author. Refresh open views after upgrading. The older wardrobe remains available if you remove the manifest and restart. A room with no private model uses a clothed procedural stand-in.

For older releases use private skinned GLBs named `models/rose.glb`, `models/sage.glb` and `models/indigo.glb` under the data directory. The adapter uses a Y-up, positive-Z-forward skeleton and recognizes the earlier 29-joint wardrobe. A different skeleton can pass bone-name overrides to `loadModel` in [body.js](web/body.js).

An optional `data/resident.json` changes the next decision without restarting the server. This wardrobe mapping applies only to older outfits. Portrait supplies its own list. The interval is measured in seconds between decisions after the previous choice. Explicit waits and sleep can take longer.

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


### Camera controls for local Union ControlNet processing

New Room-rendered captures include a private `<capture-id>.controls.zip`
alongside the unchanged JPEG/MP4 and poster in the Camera Roll gallery.
Use **Depth & pose** in the opened capture to download it, or extract the
archive locally alongside the original before running a model. Existing
rendered captures are not re-rendered or given invented depth or pose data.

Each archive contains `manifest.json` (dimensions, frame count, FPS and
depth range), zero-based `depth/%06d.png` RGB near-white inverse-depth
controls normalized consistently across the whole clip,
`depth-mm/%06d.png` 16-bit lossless metric Z-pass data in millimetres
(0 invalid; first visible surface, including mirror glass),
`pose/%06d.png` OpenPose COCO-18 RGB body controls on black, and
`pose/%06d.json` projected actual rig joints, camera matrix and OpenPose
coordinates. Reflected poses are projected through the actual finite
mirror; unknown facial landmarks are omitted rather than estimated.
Every sidecar uses the same camera, frame index and dimensions as the
master; video time is frame index divided by FPS. The Z pass is written
during the original Cycles render, not a second lighting render.

MFLUX's documented Qwen-Image-2.1 Fun Union accepts prepared control
images directly via `--controlnet-image-path`. Use a matching frame's
depth or pose PNG; see the [MFLUX Qwen Union documentation](https://github.com/mflux-community/mflux/blob/main/src/mflux/models/qwen21/README.md#controlnet).
The documented [Z-Image Union CLI](https://github.com/mflux-community/mflux/blob/main/src/mflux/models/z_image/README.md#z-image-turbo-controlnet-union-21)
runs its own preprocessors on ordinary source images; use a compatible
prepared-hint interface if supplying these already-computed maps instead.
No model download, image conversion or training is triggered by capture.

### Resident spatial attention and ongoing physical work

The resident can give SenseNova a physical objective with the optional `novaGoal`
field on an ordinary thought. A single choice can be as simple as

```json
{"operation":{"action":"think"},"novaGoal":{"goal":"Explore the space around you"}}
```

This is a model output example. There are no installed goals. The resident may
also take direct actions, send Room messages, pursue other interests or change
its mind. Existing customized system prompts remain in effect.

* The worker uses an already-ready Room SenseNova session. It cannot rent,
  start, extend or resume compute. An unavailable session leaves an active
  goal pending. The resident loop must be enabled. The owner manual test path
  remains separate and keeps its existing behavior when the brain is paused.
* Each native operation uses the resident eye and current Room geometry. The
  next selection receives measured effects from earlier operations. An invalid
  placement returns the proposed coordinates and physical rejection. One
  selection can require several provider questions for target and parameters.
* The normal thinking threads see `novaGoal.latest` and the current physical
  operation. A periodic `novaGoal.review` appears after four outcomes or
  60 seconds with unreported results by default. The resident can change
  `reviewEvery` and `reviewSeconds`. Reviews use the existing inference calls.
  The worker does not wait for an acknowledgment. The eight most recent
  results form a compact excerpt. Counts and the original journal persist.
* Omit the update to continue. The resident can revise the goal or set
  `state` to `paused`, `active` or `ended`. A selection already in progress
  is discarded on a revision. A committed movement retains its original goal
  identity through settlement. When Nova selects no operation, the goal
  becomes `yielded` for reconsideration. Success remains unverified.
* `spatialAttention` provides local coordinates and stable episode references.
  The optional `attention` output selects a topic or event ID, clears focus
  or gives relevance feedback. Signed 128-dimensional lexical features,
  learned cue associations and links from attended episodes to subsequent
  actions live in SQLite on the Mac. This version has no pretrained semantic
  encoder. Proximity never establishes authorship, physical success or priority.
* The first motor request can carry an extra chart question if there are
  physical memories to select. This increases inference work within that
  request. The chart contains physical observations identified by local
  marker numbers. Private notes, Room dialogue and phone screenshots stay
  out of the chart. Only share physical goal text suitable for the remote
  worker. The selected marker resolves against that particular chart.
* A reset of thoughts clears resident goals. Clearing notes, context, thoughts
  or conversation clears the derived spatial index and learned focus links.
  Remaining experience records can rebuild the index incrementally.

The offline tests in `tests/test_resident_nova.py`, `tests/test_resident_spatial.py`
and `tests/test_resident_atlas.py` use temporary worlds and scripted results.
Real model evaluation should compare matched episodes with a list, a spatial
layout and shuffled positions. Measure recovery of supporting evidence, time
to resume an interrupted interest, response to changed outcomes, placement
error, provider latency and mistaken attribution across goal revisions.

