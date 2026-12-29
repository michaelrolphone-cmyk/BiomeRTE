# Resident vision, touch and owner delivery

## Scope and source

PR [362](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/362) carries the implementation in `793e998e350bf08486113af029b5cb999a73a68a` on top of `60844b47f94d58ad2326f11b760995bf91364eee`. The integrated regression pass used `6ca2d5f85d103fc76d57eec1c0af0ee07b6e7eea`. This is a local Room renderer and transport change. The whole-host execution path keeps its own frame and inference binding. Physics, action selection and Qwen policy remain with their respective owners.

**Deployment remains unverified.** The native Mac terminal reported 16 occupied slots with unreachable command owners. The private away page required authentication. No live service restart, enrolled portrait test or remote rental was performed in this run. The Mac baseline below measures only persisted state. The browser comparisons ran on Linux.

## Where the evidence comes from

1. The authoritative browser samples articulation, clothing, contact and tools on completed geometry. It starts the local appearance upload before archiving and camera waits. The measurement time, server receipt time, room revision, physical epoch, action ID and simulation clock travel separately. Reads age the previous receipt. They cannot create contact, complete a grasp or move an object.
2. The previous first-person upload depended on the browser doing the expensive physical work. The independent display now receives accepted poses even without an owner. It also restores an archived scene after checking the digest, size, revision and portrait. Each archive binds the pose to the mounted eye's world matrix and lens parameters. The independent display draws a dedicated 360 × 640 eye exposure. It applies the world transform once, without the owner orbit, cutaway or a second head transform. The authoritative renderer retains its own visual feedback path.
3. The loopback renderer uploads the JPEG with a session and source marker. The server checks the latest matching archived source, camera, outfit, epoch, revision, clock and screen authority. A revoked phone texture cannot remain in an eligible observation. A screen-free replacement can keep the old physical time. Retries cannot renew an exposure, an operation or renderer progress.
4. Owner-authenticated loopback GET `/api/camera.jpg?lens=eyes` returns the eye bytes and `X-Eye-Observation`, or an unavailable response. The receipt separates pose time, archive time, render time and arrival time. It identifies the physical and material clocks, archive digest, JPEG digest and work still pending. Recovered poses without a verified measurement time have unknown age. Pending, superseded, repeated and old samples remain distinguishable. Existing inference age limits still apply. Android comes from its own paired native screenshot, view and timestamp. Neither feed can freshen the other.
5. The owner renderer polls camera demand independently. A shutter freezes the displayed source ID and clock, matrix, optics, focus, dimensions and lens before another drag. The LAN control stream preserves source acknowledgements and pending pins. Request bodies are read outside the world lock. The server commits distinct IDs and source bindings before acknowledgement. Reconnect reconciles by ID. The existing private refinement and sparse keyframe paths consume immutable geometry and material history. Owner room/follow cutaways apply to camera rendering only. Missing physical input must fail explicitly.

## Mac baseline before activation

On 29 December 2026 at 06:45:38 Boise time the [read-only Mac sample](benchmarks/results/embodied-mac-baseline-20261229.json) found archive `9c82bffe4338478eb73bf96218b4c926` at simulation clock `572837.3471136093` and quilt sequence `177357`. Its archive time was 331.326 seconds old. The receipt had no separate pose time or pending flag. Across 11 SQLite reads in 10.019 seconds the wardrobe digest, frame clock, physical epoch and quilt step counter (5,195) remained unchanged. There was no stored motion clock. This establishes zero observed persisted changes over that interval. It cannot establish a native solver rate, an eye age, a touch rate or a cause of the stall.

Repeat with `python3 benchmarks/embodied_live.py --checkpoints-only --seconds 10 --interval 1`. The probe opens SQLite read-only without an owner token, browser, or gallery requests. The original query retained the first row, any changes, and the final row. This reproduction retains every sample.

### Installed owner HTTP path

The [Mac owner API probe](benchmarks/results/embodied-mac-owner-20261229.json) ran at 06:52:55 Boise time through the local Docker host alias. Authentication remained on the Mac. The installed page hash was `84dad9c588cd7b6b834022714280b6038e99133a63b5607f2a34fa6b98e702ff`. Its bundle lacked the new eye-source header. The service reported independent presentation enabled and a native proposal pending. The two Android screenshots were captured 5.949 seconds apart. Over the same interval the eye still reported body clock `572837.3471136093`, quilt sequence `177357` and pending material. Its old accepted timestamp matched the quilt receipt, so it cannot date the eye pixels. The touch status was awaiting an actual rig observation.

The probe used two successive independent viewers. Each sent three distinct room camera requests with `waitForFrame`, pausing 250 ms between responses. All six returned HTTP 200 with 17 bytes and zero matching JPEGs. The median 680.86 ms was time to a response, not frame latency. No shutter was issued against an unverified image. The cloud browser separately encountered an owner sign-in page.

## Linux browser replay on 29 December 2026

[Eye and owner receipts](benchmarks/results/embodied-delivery-linux-20261229.json) · [Garment and control receipts](benchmarks/results/embodied-wardrobe-linux-20261229.json)

Chromium 143 with software WebGL ran the production display and owner page against a temporary HTTP service. A stand-in body sampled the Room idle and walk trajectories. The producer waited for each eye readback, then stopped publishing at the ninth pose. The held interval used a pending-work indication. It did not run the Mac native solver. There was no owner during the first nine exposures.

| Measurement | Result |
| --- | --- |
| Idle, four different eye images | 6.245 sequential readbacks/s, median 163.5 ms from pose to readback |
| Walking, four different eye images | 3.885 sequential readbacks/s, median 269.8 ms |
| Camera and pixel checks | 9/9 matrices matched the mounted camera and returned JPEG digests matched the receipts |
| Held source | 20/20 retained observations over 7.61 s, zero new eye sources or eye renders, median GET 1.29 ms |
| Owner during hold | 14 decoded frames over 7.981 s, 1.754 frames/s from one source and one clock |
| Camera response | 4/4 drags matched, median input to matching image 1,429.25 ms. First image after reload 124.9 ms |
| Shutter burst | Three clicks in 3 ms, acknowledgements in 3.7, 4.4 and 4.2 ms. All three exact bindings persisted and were observed after reload |
| Separate garment fixture | 3 × 24 checked JavaScript jersey intervals. 9/9 decoded controls, 7 during calculation, median 66.77 ms. All three quilt grips remained unresolved |

In the first report, `shutter: live` means the real queue on the disposable server. It measures admission, not time to a refined photograph. The other fixture uses a simulated handset. Those acknowledgements say nothing about native Android latency. Neither test measures enrolled physical throughput or tactile update frequency. The held display produced zero additional physical receipts. Missing counters are null. Software rendering and archive compression remain costs, and a long native proposal can still prevent the next accepted body change.

The held source was `df5d56f7d04c4a4fbecf59c53eabd780`, clock `4.002992630004883`. Pose time was `1798551118.446`, render time `1798551118.540` and server receipt `1798551118.6648564` in Unix seconds. Archive SHA-256 was `637f8527c70d74ebaf6651648ffedadd7b1427379fd8cdb8eb5e8c64335d7b69`. JPEG SHA-256 was `80c02e672dee89f5a75afcecd662e0c4461e6c622372c88d466484c6c9a7d8fb`.

## Reproduction

Run in `providers/room-resident` with Room Python dependencies, Node modules from `npm ci`, Blender for Cycles and CHROME set to the Chromium executable.

```bash
python3 benchmarks/eye_delivery.py
python3 benchmarks/room_concurrent_http.py
export PYTHONPATH=.:tests ROOM_TEST_CAPTURE_BROWSER=1 ROOM_TEST_SPARSE_CYCLES=1
python3 -m unittest test_resident_eye test_tactile_provenance test_shutter_transport \
  test_observer test_independent_cognition test_sensenova_manual test_execution_host \
  test_inference_observations test_current_handset_vision test_nova_evidence_origin \
  test_memory_evidence_origin test_reasoning_sources test_reasoning_trial \
  benchmarks.test_embodied_live test_qwen_general_reasoning test_capture_browser \
  test_capture_control test_capture_refinement test_capture_proof test_capture_static_assets \
  test_owner_capture_queue test_sparse_capture
node --test tests/{observer*,retained-capture-source,accepted-capture-boundary,capture-*,body-tactile*,view-capture-notice,independent-wardrobe,rigid-groom-contact}.test.mjs
```

117 Python tests passed including browser capture, TLS reconnect and Blender Cycles. 77 JavaScript tests passed with three private portrait checks skipped. Three additional queue tests passed only with Mac mflux installation and model lookup mocked. Two WebRTC tests and one ring-light notification decision test failed on both the integrated branch and the preceding `60844b4` tree. A separate peer connection gathered zero ICE candidates in 2.5 seconds. The fallback test saw 37 JPEG paints and zero blank samples. The decision test expected unmount before read. Its policy belongs to cognition.

The [repeat on c73bb2e](benchmarks/results/embodied-repeat-linux-20261229.json) after the concurrent cognition and physics changes passed all nine camera checks. Idle and walking readback medians were 158.75 and 258.57 ms. All 20 held observations kept the original source. All three shutters survived reload. Fourteen owner frames used one clock in 7.934 seconds. The integrated regression suite then contained 119 passing Python tests. Including the checkpoint-only probe, all 120 Python tests in the command above passed. Running that suite with `test_resident_delegation` after integrating `a421b39` gave 124 passes.

### Cold display recovery

The [cold-start test](benchmarks/results/embodied-cold-linux-20261229.json) unloaded the display browser page, cleared its volatile eye cache and opened a new session with the pose producer silent. The fresh display loaded the retained archive in 2,881.29 ms. Source ID, archive digest, eye matrix and original acceptance time matched. The new JPEG was marked retained. Comparing decoded 360 × 640 RGB samples gave a mean absolute difference of 0.000437 and maximum difference of 2 on the 0–255 channel scale. No physical contact or new acceptance was created.

## Compatibility check

The PR also retains a [tested compatibility commit](https://github.com/michaelrolphone-cmyk/BiomeRTE/commit/d6d89c7039a6325c851d3f89986c201378a3a33d) based on the repository's `feb2433` line. It preserves the physical implementation from that line. Applying only the new transport there left an older SenseNova reader that lost the bound eye and body during two hosted-consumer tests. The qualified tree includes the existing integrated `sensenova_manual.py` and the handset test's current request-order assertion. The older assertion assumed that the final multimodal message was a string. The same selection passed 100 Python and 77 JavaScript tests with three enrolled tests skipped. Its [separate browser replay](benchmarks/results/embodied-compat-linux-20261229.json) verified 21 retained readbacks, four drag responses and three exact durable requests. No solver or Qwen change was made to obtain this result.

A longer Mac request to check installed source hashes and hold each angle for four seconds lost its controller connection before returning results. The active files have not been matched to this compatibility commit. Neither the compatibility tree nor the PR head can be treated as installed.

## Mac qualification remaining

Verify the active launch directory and mixed installation against the pushed files before activation. Preserve ongoing physical work, durable checkpoints, current controller ownership and independent workers. Verify active server and bundled browser identities after the managed update. Do not infer installation from Git ancestry.

From the running Room host, `python3 benchmarks/embodied_live.py --seconds 60 --interval 0.25 --captures 3` exercises the real owner UI with an isolated shutter queue by default. Add `--live-captures` only for a permanent gallery burst with automatic transforms disabled. Inspect the resulting gallery refinement separately. Sample idle, walking, clothing, manipulation and a long native solve as they occur. Report each action window and missing observations. The probe counts distinct durable body, motion, material, touch and eye boundaries separately from decoded owner frames. Polling gives lower bounds. Compare the exact shutter source and camera, oldest outstanding operation and final physical receipt before crediting progress.
