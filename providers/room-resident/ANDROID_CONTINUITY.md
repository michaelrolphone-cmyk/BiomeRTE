# Android continuity in The Room

## December 28 incident

Times below are Boise local time (MST). The timeline combines the owner’s
retained observations with the live Android event log. The production device was left running. The two taps
are replays of the supplied normalized points through the native dispatch
builder on a 720 × 1280 display. The prior receipt format does not prove
which Android view consumed a touch.

| Time | Observation | What it establishes |
| --- | --- | --- |
| 17:37 | (852,495) maps to (613,633). Launcher still visible. | Input was accepted. No usable app was observed. |
| 17:38:23.620 | Android recorded a TikTok ANR for process 19668. | The launcher did not prove that the tap missed. |
| 17:59 | (852,772) maps to (613,987). Empty package and unmatched frame, then com.zhiliaoapp.musically with no screen view. | A task transition occurred. There was no valid paired observation of a usable feed. |
| 18:00:14.100 | Android recorded a TikTok input timeout for process 20290. | SplashActivity was unresponsive for at least 5,001 ms. |
| 18:05 | Matched 720 × 1280 accessibility window, type 3, TikTok resumed. | The system window and the underlying activity are different sources of information. Type alone cannot identify an ANR. |
| 18:11 | Owner saw “TikTok isn't responding” and both Close app and Wait over a loaded feed. | Android reported an application ANR. A rendered frame can remain visible while the app is hung. |

For a normalized coordinate `n`, the pixel is `round(n * (dimension - 1) / 1000)`.
The vertical targets differ by 354 pixels. The first point cannot be
classified as a miss from these receipts alone. The replay verifies the
command bytes and both new receipt coordinates. No historical kernel
input event was reconstructed.

### Live evidence

The read-only Mac sample at 18:56:14 MST found the same emulator process
running for 14 h 49 min. ADB reported device state, the correct named AVD
and the expected display override. The guest event buffer retained TikTok
ANRs at 04:08:04, 13:07:14, 17:38:23.620 and 18:00:14.100. These are
event counts, with no measured denominator for the live app. The last
two events involved different processes, 19668 and 20290. Android's last
ANR identifies the latter as an input dispatch timeout in SplashActivity.
This rules out an emulator process restart during the incident. It does
not rule out a bridge outage, or a period of poor scheduling.

| Measurement at the later sample | Observed |
| --- | --- |
| Host | Apple Silicon, 8 logical CPUs, 24 GiB. Load 7.49 / 13.80 / 16.59 |
| Host memory | System free percentage 23%, 4384.88 MiB swap used of 5120 MiB |
| Processes | QEMU 142.2% CPU, production native textile 76.8%, separate low priority native test 88%, virtualization service 83% |
| Android | BiomeRoomPlay35, emulator-5580, API 35, arm64, 1080 × 2400 overridden to 720 × 1280 |
| Guest load and memory | Load 2.36 / 14.33 / 24.60, 1,844,944 KiB available of 3,047,312 KiB |
| Timing boundary | The server process was 11 m 45 s old, so its on-disk revision cannot identify the server that handled the earlier taps. |

The Mac terminal stopped accepting diagnostic work after this sample.
All 16 Mac terminal slots reported unreachable command owners. The
historical receipt rows, exact first ANR reason, full Android main-thread
stack, aligned inference and solver timings, APK version and current
LaunchAgent file hashes could not be recovered. The active bridge command
pointed into the current tree. The active server pointed into the separate
studio-1836 release tree. Neither is identified as the PR build.

The guest denied direct reads of Linux CPU and memory pressure counters.
The load averages and swap usage warrant testing the new allocation. The
later sample alone cannot attribute a 17:38 or 18:00 stall to Qwen, the
solver, CPU or memory. The guest still had substantial available memory
at 18:56. No live emulator restart, shell input or forced app launch was
used to obtain these figures.

## Failure path and repair

* The pre-repair reference native capture required a nonempty resumed component, read
  the active root even when another window had focus, then compared the
  resumed activity and the entire layer list three times. An unrelated
  surface could invalidate good pixels. A blocked app root could delay
  discovery of the system dialog. An empty packet removed the current
  screen and left SenseNova without paired evidence. The new path reads
  the focused window first, accepts verified window identity through task
  handoff and rechecks focus, geometry, protection and rotation. If a
  focused root query exceeds 500 ms, the reader re-enumerates windows.
  A second worker is available for new focus. Each slow window can hold
  one outstanding request, with at most two outstanding across the device.
  Late results are discarded. Responsive transition notices allow up to
  15 seconds before resetting capture. Silence still trips the nine-second
  warm timeout. Neither condition extends pixel or control freshness.
* The ADB reader assembles fragmented packets continuously. Each pair
  carries the native sequence, guest wall clock, monotonic capture times,
  host receipt and a host capture estimate. The clock offset tracks the
  minimum delay, so excess pipe delay is measurable and absolute one-way
  latency remains an estimate. The first post-input frame must follow a
  native synchronization marker. The bridge drains pending frames while
  PackageManager, activity launch or ordinary Android input is outstanding.
  Only the latest pair is needed. Superseded pairs differ from missing
  observations at an action boundary.
* The server refuses a late sequence or timestamp within the same bridge
  instance. Five seconds without current Play evidence expires a frame.
  A transition or disconnect invalidates controls immediately. The owner
  panel keeps the last public canvas with an explicit stale indicator and
  disables input on it. Protected surfaces purge the canvas. The async
  decoder no longer discards a pending frame when a state poll arrives.
  The owner socket and HTTP fallback share capture identity and geometry.
* The resident sees real control labels, focus type, resumed package, size,
  frame age and operation lineage. Acknowledgement records the issued
  coordinates. Effects require a newer, correlated, public observation.
  Unrelated motion does not invalidate a locally verified target. Window
  replacement, rotation or a changed target still invalidates it. Both
  dialog options can be selected. No recovery choice is built into the
  resident. Existing device lock, credential and owner privacy paths remain.
* A broken command response causes session reconciliation. Receipt retry
  never replays an uncertain touch. A dead capture worker falls back to
  checked snapshots and retries after 15 seconds. Snapshot-only capture
  cannot identify every non-activity overlay. The supervisor retries
  service failures without its former one-minute exit that tore down a
  healthy AVD. An actual emulator process exit remains a separate fault.
* The next normal start on an eight-core host selects four guest cores
  instead of two and keeps 3072 MiB of guest RAM. The change is configurable.
  This is a scheduling hypothesis for the M2. It has not established that
  the guest was CPU-starved on December 28.

## Replays

The [measurements](benchmarks/results/android-continuity-20261228.json)
separate generated fixtures, browser timings and actual Android runs.
The loopback test uses a temporary World, authenticated HTTP, generated
JPEGs and accessibility trees and the real SenseNova request builder.
No inference runs in that measurement.

| Measurement | Reference | Repair |
| --- | ---: | ---: |
| Stable focused native windows accepted, JVM | 20/100 | 100/100 |
| Real focus changes wrongly admitted, JVM | 0/20 | 0/20 |
| Forced owner state-poll / JPEG races displayed, Chromium | 0/20 | 20/20 |
| Correctly paired owner frames and SenseNova requests | 140/180 | 180/180 |
| Already resumed type-3 dialog observed | 20/20 | 20/20 |
| Empty-resume launch and notification windows | 0/40 | 40/40 |
| Older packets replacing current | 20/20 | 0/20 |
| Stale observations still presented as fresh at six seconds | 20/20 | 0/20 |
| First valid request after transition, median / p95 (ms) | 7.40 / 13.86 | 2.35 / 7.94 |
| Same resumed fixtures, median / p95 (ms) | 4.36 / 10.49 | 3.08 / 14.44 |
| Re-pair to usable request, median / p95 (ms) | 7.79 / 16.04 | 7.75 / 20.47 |
| Competing CPU worker, correctly paired | 280/360 | 360/360 |
| Competing CPU worker, re-pair median / p95 (ms) | 5.97 / 14.34 | 9.71 / 17.55 |

The repaired browser painted in 31.7 ms median and 43.9 ms p95 during the
race. It resumed in 45.3 ms after a simulated socket interruption. Loopback
timings exclude Android, WAN transit and model generation. Tail latency
regressed on several common paths, especially re-pair under contention.
The old pipeline could already see a stable system dialog once a resumed
app and consistent focus were available. That distinction matters when
interpreting the incident.

On the last device-tested revision the browser again displayed 20/20
racing frames with a 33.4 ms median and 59.3 ms p95. All 180 loopback
observations paired. In a fresh contended replay, re-pair medians were
10.23 ms for the reference and 8.29 ms for the repair. The corresponding
p95 was 17.89 and 22.44 ms. The latency samples vary and do not support
a universal speedup.

## Android 35 device measurements

The [first complete comparison](https://github.com/michaelrolphone-cmyk/BiomeRTE/actions/runs/52429002260)
found a capture reset during the deliberate stall in **all three** runs.
Time from stall input to a verified dialog was 12.40 seconds on the
reference, 12.61 seconds on the first repair and 15.67 seconds with
contention. The watcher could retire a useful capture process while it
was still waiting for accessibility. This prompted the bounded queries
and separate transition timeout.

The [second comparison](https://github.com/michaelrolphone-cmyk/BiomeRTE/actions/runs/52430057937)
used fresh Linux KVM guests. Each job ran one ordinary window suite and
one independent ANR suite. The reference uses the same fixture and
compiler against the older Android bridge. The contended job adds one
busy host process. Only the probe deliberately stalls. No real account,
social app or messages were used.

| Metric | Reference | Repair | Repair with CPU load |
| --- | ---: | ---: | ---: |
| First verified frame (s) | 4.72 | 4.86 | 2.40 |
| Three cold launches, median (s) | 4.94 | 4.37 | 5.37 |
| Window observations reaching target | 24/24 | 24/24 | 24/24 |
| Valid window frames / sampled packets | 45/75 | 35/105 | 34/102 |
| Unavailable packets excluding known transitions | 30 | 1 | 1 |
| Classified transitions with no pixels | unclassified | 69 | 67 |
| Input accepted / effects confirmed / attempted | 5 / 5 / 5 | 5 / 5 / 5 | 5 / 5 / 5 |
| Capture process replacement to usable screen (s) | 2.45 | 2.03 | 2.51 |
| JPEG decode p50 / p95 (ms) | 6.25 / 18.14 | 6.68 / 15.38 | 6.7 / 19.45 |
| Estimated frame age p50 / p95 (ms) | unmeasured | 216.33 / 786.67 | 267.51 / 837.18 |
| Largest stream supersession counter | unmeasured | 4 | 6 |
| Probe ANRs during ordinary work | 0 | 0 | 0 |
| Deliberate probe ANRs | 0 | 1 | 1 |
| Capture resets during deliberate stall | 0 | 0 | 0 |
| Stall input to verified Wait and Close app (s) | missing | 8.69 | 12.02 |
| ADB round trip at start / end (ms) | 37.79 / 27.25 | 99.47 / 14.44 | 20.66 / 68.43 |
| Guest CPU at start / end (%) | 89 / 99 | 83 / 83 | 83 / 83 |
| Available guest memory at start / end (MiB) | 1630 / 1297 | 1498 / 1282 | 1552 / 1283 |

The reference in this second comparison rejected the stall touch at its
final focus check. The zero ANR count here means no stall was induced. The first comparison
supplies the 12.40-second reference observation. The two repaired runs
kept the same capture worker throughout the stall, even while the separate
Android key injection remained unconfirmed. Both runs detected a type-3
window owned by Android, with the probe resumed and both options present.
This shows recovery of visible feedback. No decision to close or wait was
sent, so there is no claim of automatic application recovery.

Median launch and capture restart improved in the second comparison.
First-frame time in the unloaded run rose slightly. The proportion of
reads with usable pixels fell from 60% to 33% in the window suite.
Repeated explicit transitions account for 69 of 70 missing images in
the repaired run. This is still a gap in pixel availability. The owner
retains the marked stale image during these intervals.

A window sample is an event-driven read inside a condition wait, including
reads during animation. The denominator changes with timing, transition
notices and the number of frames needed to reach a condition. These are
not time-weighted uptime estimates. An unavailable read contributes no
usable pixels. Freshness and focus checks were kept enabled throughout.
The button test takes two matching localizations before dispatch. It
never repeats an input whose outcome is unknown. The ANR interval includes
Android’s own detection time. Dialog discovery required the actual labels
and window type, without choosing either answer.

The guests used Android 15 API 35 Google Play x86-64, two vCPUs and 3072 MiB
on four logical CPU runners. The device changed between 1080 × 2400,
2400 × 1080 and 720 × 1280. See the results file for exact SDK versions,
pressure samples, timing by operation, focus identities, and interruption
counts. Separate runners, cold emulator boot and three launches per job
limit comparisons. There is no direct M2 four-vCPU performance result.

## Source and reproduction

The comparison revisions are in [PR 362](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/362)
on `feature/room-resident-v2`. The results file includes the Git blob ID of
every tested Android change. Main integration points follow.

| Revision | Contents |
| --- | --- |
| `b32856a343d1d399a51674eccd6edfb43d8266f3` | Pre-repair capture, bridge and owner reference |
| `ba417207e0cb169d46de8abd3421a40d90f79cd7` | Concurrent Qwen parent retained in the integration |
| `7da9cab77f1f3b06fd8369c71ba407091a338833` | Initial Android repair and browser, JVM and loopback measurements |
| `061b6c67d83aede470c44b84998080b563c67f98` | Slow-root fallback, owner module routes, read-only sampler and device comparison |
| `0636f696d55a663c2ab8abf3277a6940f806a5d5` | Asynchronous streaming input, independent guest cases and regression test |
| `f4dd6773e7b66bc341b8b1a29c91effa9f575e86` | First full comparison, independent AVD ports and concurrent Qwen integration |
| `7bcb9c02d325b0e228ededc3a0dc8419e001c7dd` | Bounded focus queries, transition handling and device comparison with concurrent editor work |
| `eaec25893c5330f6cfb1254cb434b760c78f2bfe` | Concurrent editor deadlines retained and retested locally. The preceding revision is the source for the device table. |

Local tests used Linux x86-64 6.18.64, Python 3.12.16, Pillow 13.0.0,
NumPy 2.3.5, OpenJDK 21.0.13.1 with Java 11 target, Node 24.24.0
and Chromium 138.0.7204.0. The bridge suite passed 89 tests. Another
194 tests passed across HTTP delivery, window continuity, Android profiling,
interaction proof, recovery, SenseNova, receipts and the concurrent grounding
code. In the broader observer and LAN run 37 of 38 passed. Photo provenance
could not queue because this Linux environment lacks the Mac command
`mflux-generate-z-image-turbo`. The bundled owner page and its static module
routes passed on both listeners.

From `providers/room-resident`, use a second checkout at the reference SHA.
The Chromium test requires Playwright and its browser or a local executable
in `CHROME`. The comparison workflow is
[Room Android continuity](../../.github/workflows/room-android-continuity.yml).

```bash
export PYTHONPATH=.:tests:android
base="$REFERENCE_ROOT/providers/room-resident"
python3 -m unittest discover -s android -p 'test*.py'
python3 -m unittest test_resident_nova_feedback test_android_delivery test_android_runtime_profile \
  test_android_window_continuity test_sensenova_android test_android_interaction_proof \
  test_resident_action_evidence test_phone_control test_android_recovery test_directed_phone \
  test_general_android test_embodied_phone test_resident_sensorimotor test_resident_nova test_sensenova_episode \
  test_sensenova_provider test_owner_raw_touch test_grounding_audit \
  test_grounding_cases test_grounding_replay test_resident_grounding test_resident_reconcile
python3 android/test_focused_capture.py --replay "$base/android/RoomCapture.java"
python3 android/test_focused_capture.py --replay android/RoomCapture.java
node tests/test_android_viewport.mjs "$base/web/app.js"
python3 benchmarks/android_window_replay.py --source "$base" --rounds 20
python3 benchmarks/android_window_replay.py --rounds 20
```

For the competing-worker loopback test run the commands below on Linux.
The Android device workload uses a separate single busy process without
CPU affinity. Use a separate test host during live activity.

```bash
cpu=$(python3 -c 'import os;print(min(os.sched_getaffinity(0)))')
taskset -c "$cpu" python3 -c 'while True: pass' &
worker=$!
trap 'kill "$worker" 2>/dev/null || true' EXIT
for checkout in "$base" .; do
  taskset -c "$cpu" python3 benchmarks/android_window_replay.py --source "$checkout" --rounds 40
done
kill "$worker"
trap - EXIT
```

The isolated driver requires a hardware-accelerated Android 35 Google Play
image with the host ABI, build-tools 35.0.0 and free emulator ports 5584 and 5582.
It creates fresh randomly named AVDs, checks the selected guest and empty
account list, disables data and Wi-Fi and installs only the locally built
probe. The permission and deliberate stall each end on an unanswered
system dialog. Only the temporary guest processes and directories are
removed. The same compiler is used for both Java sources.

```bash
python3 android/qualification/run.py --sdk "$ANDROID_HOME" --source "$base/android" --report-reference
python3 android/qualification/run.py --sdk "$ANDROID_HOME"
python3 android/qualification/run.py --sdk "$ANDROID_HOME" --contend
```

## Deployment boundary

The [runtime handoff](https://tasker-workboard.cantikash.chatgpt.site/?comment=882e0f2b-d91a-4e32-b176-3c74f8dce9d8)
keeps rollout with the owner of the current mixed Room installation. No
model, goal, account, permission or application state was changed on the
resident phone. No owner session was taken over. No social action was used.

Before activation, compare the running LaunchAgent source roots and the
current renderer, solver, brain and Android hashes with the integrated
release. Collect a read-only profile during normal physics and local
inference. Explicit process IDs can identify generically named workers.

```bash
python3 benchmarks/android_runtime_profile.py \
  --adb "$HOME/.local/share/biome-room/play-phone/sdk/platform-tools/adb" \
  --serial emulator-5580 --samples 5 --interval 2 --package com.zhiliaoapp.musically
```

Correlate the time of the event with retained ActivityManager events,
last ANR reason, capture resets, operation IDs and actual decision call
times. No matching retained events can also mean that the ring rolled
over. A later load snapshot cannot establish historical starvation.

At the coordinated handoff preserve the running data directories, AVD,
accepted checkpoints, queues, current instructions and enrolled identity.
Install the matching bridge, native helper, server, resident and web changes
from the integrated source. Retain the existing native solver and renderer
closure. Check an advancing frame sequence, display geometry and focused
controls on the owner and resident paths before relying on it. Repeat
the load profile. If needed, restore the prior matched code as a unit.
Never reset or recreate the live profile to recover a broken stream.
