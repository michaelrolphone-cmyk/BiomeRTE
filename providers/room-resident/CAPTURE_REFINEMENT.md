# Private photo and video refinement

The physical exposure belongs to one accepted scene. The studio can reject that exposure without rejecting the resident's movement. Production qualification is still open. The [measurements](benchmarks/results/capture-refinement-20261228.json) distinguish the enrolled attempt from small test fixtures.

## Shutter and recovery

- The camera copies a completed body, quilt and workshop through the lossless host checkpoint codec. The snapshot carries the native pose and contact buffers, garment material coordinates and topology, velocity endpoints, strain history, seam state, fasteners, guide constraints, grip history, camera matrix and optics. It keeps request ID, source frame, capture wall time and physical clock separately. A UI frame, pending material receipt or cold reconstruction alone is insufficient.
- Only the authenticated renderer may upload a scene. The server stores compressed bytes under a content digest outside the public gallery assets. A job's loopback studio can fetch only its own digests. Hash, size, request, camera and physical identity must all match. Removing a source cleans up its private files. No solver arrays enter the prompt, model parameters or published numerical summary.
- For an active recording the renderer announces a small frame marker before encoding the scene. The final marker can be outstanding at camera stop. The studio skips just that job until every declared exposure arrives. A missing upload fails at the existing 180 second transport deadline. An unrelated shutter stays eligible. Retries and late results cannot replace an admitted frame.
- A recording samples the latest accepted state at each timeline slot. Held frames keep their original clock and source frame. The manifest explicitly reports the leading gap before the first available exposure. No new pose is predicted in that gap. A recording without any accepted exposure is unresolved. A different portrait or lens requires a different capture.
- The studio mounts the original cut and restores the accepted deformation on a private rig. It verifies the installed material, native pose, contacts and hair. It never restores into the live room. Compatible bindings, full skin topology and the most recent exact held result can be reused. A different snapshot always installs its own history. Full resolution is selected privately. No live attention override, native retry change or live clock tick is needed.

## Physical scope

The coupled solve uses the existing cloth equations on the full authored material charts, moves neither the actor root nor the captured skeleton, and retains gravity, seams, straps, handles, closure allowances, layers and rigid scene support. Every candidate is checked for residual contact, unresolved work and seam failure before presentation. A bounded correction interval limits the motion caused by incoming velocity. Spatial retries restore the original interval. The correction is confined to the exposure.

Skin is the complete posed surface of the accepted native articulation and tissue buffers. The surface is kinematic during cloth and guide correction. No additional soft-tissue relaxation feeds back from the refined cloth. Hair uses the physical guides, rest lengths, roots, grips and pins with skin, garment and room contact. The existing groom rebuilds the visible ribbons and fibres. Missing native guides, missing physical charts and unsupported attachment states fail closed.

The original camera and the accepted geometry drive the photo and selected keyframe packets. The existing Cycles path renders them. The capture receipt binds a verified geometry digest to the output byte digest. Resumed clips validate retained sparse packets. A rejected result cannot be published as a refined image. Original camera previews and legacy recipes remain separate. The existing owner settings still select the ray samples, frame sizes, lighting, models, adapters, strength, controls and inference backend.

## Measurements on December 28, 2026

The first read-only Mac attempt observed the enrolled Ivory and CloudSweaterShorts outfit and persisted quilt sequence 177323. The installed browser files differed from the PR. Cold enrollment failed after 5.375 s at a missing cross section before refinement began. A wardrobe checkpoint existed with its own frame clock. Rebuilding a new garment at the current wall time would lose that history. The follow-up diagnostic restores the saved pose, controller and original material cut instead. The recorded first attempt provides no enrolled rendering, inference or steady-state timing. The follow-up was still queued on the shared Mac when the controller reported its authority socket disconnected. The enrolled case remains open.

The following Linux checks use separate fixtures. Their costs cannot be added together to predict a production shutter.

| Check | First measurement | Later measurements |
| --- | --- | --- |
| Two welded panels, 96 accepted faces lifted to 256 authored faces | 316.79 ms | 302.75 ms median over 12 additional poses, 223.37–406.23 ms range |
| One moving hair guide | 0.605 ms | 0.226 ms median over 12 additional contacts |
| Neutral Cycles still, 64 × 48, one sample | 319.56 ms | One still |
| Neutral Cycles video, 96 raster slots, rays at 0, 48 and 95 | 295.00 ms | 23.22 ms and 30.56 ms. Restarting Blender to resume the final ray took 309.19 ms inside the render call |

The material input moved 2 mm horizontally per pose. Every accepted result retained the movement, reported zero unresolved joules and no final clearance violations, and preserved the original material readback. A separate infeasible crossing produced no scene. Hair contact error fell from 0.398–0.518 mm to below 0.020 mm. The neutral renderer tests use synthetic packet headers. Their placeholder refinement times are excluded. No production settings were reduced.

A separate temporary HTTP Room served state requests at roughly 10 Hz. Idle, queued, active and post-work medians were 3.27, 3.73, 3.55 and 3.29 ms. The 49 active samples had p95 11.96 ms. No request failed across 92 samples. A post-work request took 176.62 ms. This measures HTTP service alongside a separate solver process. Resident thought latency, accepted updates per second, live capture copy time and performance under production inference still need measurement on the enrolled host.

## Reproduction and integration

The PR run passed 70 Node checks and 71 Python checks. Nine further media checks passed with model discovery mocked. One private rig test and one whole-checkout native test skipped. The total is 150 passed, two skipped. The camera roll shows stage times when measured, labels held keyframes and keeps the unrefined preview distinct from the verified render.

Run from the Room provider directory. The full receipt tests need Chromium, Three.js, Blender, FFmpeg and the project's Python dependencies. Only opt-in measurement cases print local timings.

```bash
ROOM_CAPTURE_MEASURE=1 node --test --test-concurrency=1 tests/capture-material.test.mjs tests/capture-contact.test.mjs
PYTHONPATH=.:tests ROOM_TEST_CAPTURE_BROWSER=1 ROOM_TEST_SPARSE_CYCLES=1 python -m unittest test_capture_browser test_capture_proof test_capture_refinement test_sparse_capture test_remote_cycles
python benchmarks/capture-responsiveness.py
```

For an enrolled replay, use a private copy of the exact portrait pack and accepted exposure with PORTRAIT_PACK and CAPTURE_PATH. Run `node --max-old-space-size=8192 benchmarks/capture-enrolled.mjs`. A matching STATE_PATH and WARDROBE_PATH pair requires the retained runtime's durable reader. KEYFRAME_STATE_PATH supplies a subsequent pose for that fixture path. A held frame only measures exact reuse. CAPTURE_BENCH_DIR is optional, must be new, and must stay outside the repository. The probe never submits inference or books compute. Photo inference time is saved in inferenceMs. Appearance keyframe receipts carry individual inference times. Missing stages remain unmeasured.

PR implementation 12ed8566 and race correction 5bfca772 are on feature/room-resident-v2. The retained integration delta [0304d9a to c3a7ffc](https://github.com/michaelrolphone-cmyk/BiomeRTE/compare/0304d9a85e814779943f864df4991e14744f5cec...c3a7ffc3c621412597f8310d01ffe3407572630a) uses the actual saved draft and posed skin ordering. It supersedes the earlier 0978e3a to 785e385 diagnostic integration. Preserve installed progress reporting and the integration owner's native closure during activation. No live deployment or lease purchase is part of these results.

The retained delta passed 33 Node capture, LOD and notice checks and 26 Python capture checks. Two separate older suites in that line, host-checkpoint and adaptive-checkpoint, import retired measurementBlock and resolveContactResolution exports and fail to start even on the unchanged retained source. Both run on the PR source. Native styles without a bound authored shell in the retained controller are unresolved. The integration owner must verify the actual enrolled moving clip and still before activating this build.
