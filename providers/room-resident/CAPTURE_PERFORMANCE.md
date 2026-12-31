# Owner stills and video keyframes

December 29, 2026 · [PR 362](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/362) · tested source `ca1fa6384e72db1caf531295f42a23984aee46b8`

## Qualification

**The enrolled 60 second photo target is open.** The reported prior measurements were 91 s cold and 42.3 s warm. The Mac terminal was unreachable and the read-only Docker status probe timed out. No new enrolled measurement, live deployment, GPU rental or change to interactive resolution was made. The following timings measure a different scene and machine. They cannot establish a speedup on the enrolled resident.

### Request to published master

[Raw timings and source, geometry and image digests](benchmarks/results/capture-owner-20261229.json) cover three consecutive shutters in a private Linux gallery using headless Chromium with software graphics, Blender 4.3.2 CPU Cycles, 624 × 1024 and eight samples. The test rig substitutes a neutral pair of sewn cotton panels, a guide and a simplified contact surface. All three shots resolved from 96 accepted faces to 256 authored faces. Each row is one observation.

| Shutter | Wall (s) | Prepare (s) | Restore (s) | Solve (s) | Cycles packet to controls (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Cold process and rig | 16.144 | 3.487 | 1.408 | 0.224 | 7.668 |
| Same source, camera moved 12 mm | 12.606 | 0.421 | 0 | 0 | 6.774 |
| Changed pose, same clock, compatible rig | 20.887 | 1.390 | 0.086 | 0.303 | 10.871 |

Timing starts at owner request admission with the accepted source already stored. It ends after development and publication. It includes private replay, geometry admission, fresh Blender startup on every still, RGB and controls, encoding and storage. Preparation includes restore and solve. Cycles stage time excludes process startup. The columns overlap and omit overhead. The harness excludes initial enrollment, prior source upload, UI transport, backlog, optional diffusion and reading the result back for verification. Cold means no running replay browser or mounted source. OS file caches were not flushed. The harness sets eight samples explicitly. The existing owner queue default of 32 samples is unchanged.

The first two shots shared canonical digest `b8594569…`. Each request bound a distinct camera and shutter digest. The third changed one pose component and retained clock 13.8. It produced canonical digest `fa8662e3…` and ran the solve again. The harness compared the complete physical payload, requested camera matrix, request ID, captured time, clock, original source hash and published master hash with their records. All three geometry and image digests were distinct. These checks establish source continuity. They do not measure the quality of fitted shorts, the Ivory top, folded bedding, skin or hair.

### Owner default of 32 samples

[Two further shutters](benchmarks/results/capture-owner-32-20261229.json) used the same geometry, resolution and camera bindings at the existing owner queue sample count. Both resolved. Source and geometry digests matched the corresponding eight-sample exposures. Each run used a separate Blender process.

| Shutter | Wall (s) | Prepare (s) | Restore (s) | Solve (s) | Cycles packet to controls (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Cold process and rig | 49.713 | 5.436 | 2.466 | 0.344 | 34.673 |
| Same source, camera moved 12 mm | 23.868 | 0.744 | 0.000 | 0.000 | 16.712 |

Reproduce with `python3 benchmarks/capture-owner.py --panel --shots 2 --samples 32`. This pair is a single cold and warm observation on the neutral panel and cannot establish the enrolled deadline or a latency percentile.

## Where time goes

1. `view_capture.py` keeps the ordered, durable request and selected source. Preparation runs off the live owner path. It mounts the accepted source before binding the individual request, so the immutable payload only needs one decode. The cache is digest-bound. Clocks alone cannot identify exposures.
2. `owner_capture_warm.py` and `web/capture_replay.js` keep a private browser for compatible enrollment and room state. A different source restores its own checkpoint and invalidates solved state. Another camera on the exact solved source reuses its physical result and immutable vertex data while rebuilding projection and cutaway. An independent retained packet is secured before speculative work. A failed browser is discarded. Rejected sources do not spin through the same solve on successive angles.
3. `web/capture_material.js` restores authored material history, topology and motion. Capture-only static descent uses the projected workspace, local skin acceleration and damped backtracking. Rejected trials restore component state. The bound counts trial audits and terminates stalled work. The original contact and component energy checks still decide acceptance. Corrections preserve the velocity encoded by the two history positions. A stalled panel went from 223 full audits to two. Both projected-native and variational paths on the 1.05 stretch fixture gave −0.00132034574458 J in three audits with unchanged velocity. These are numerical regression cases.
4. `studio.py` consumes the admitted result without launching a second physical reconstruction for a completed packet. A still keeps a persistent physical window capped at 60 s by `ROOM_CAPTURE_SOLVER_SECONDS`. The existing preference to start rays after 20 s limits speculative work once an original packet exists. Neither time is a guarantee on queueing or ray completion. On failure only the verified original exposure can be used, with **incomplete** refinement recorded. A missing or unverified source is an error. No current world frame is substituted.
5. `cycles_batch.py` and `cycles_scene.py` verify packet identity and reuse compatible meshes, transforms, material graphs and groom data within a batch. Held pixels require a matching exposure and valid output and are excluded when controls are required. Separate still jobs do not share a Blender process or a Cycles BVH. Receipts carry preparation, owner shutter-to-publication and per-frame ray timings.

### Cycles quality and costs

A second neutral profile used 144 meshes, 41,472 triangles and eight samples at 624 × 1024. In the same Blender process, interleaving the prior importer at `c3d27aa242d5998264dd62e78501f778a1de776f` and the new importer in ABBAAB order with fresh scene setup gave the following medians over three trials per version.

| Import only | Previous (ms) | Current (ms) |
| --- | ---: | ---: |
| First frame | 3,866.76 | 1,556.26 |
| Camera change | 637.51 | 60.98 |
| One mesh changed | 568.52 | 41.44 |

Material graph builds fell from 144 to two. Decoded RGB matched byte for byte on all three comparisons. Separate, unpaired ray runs were **slower** on the shared CPU during the later run. Prior trace times were 29.90, 24.75 and 24.75 s. Current times were 60.16, 57.72 and 56.22 s. Load varied, so the cause is unresolved. Import savings do not demonstrate a ray throughput improvement. The heavier scene can exceed the total target in tracing alone.

## Video

The private replay solves an upcoming keyframe once and retains accepted endpoints. Intermediate samples interpolate fine material offsets by simulation time on each frame's own accepted drape, pose and camera. Topology, attachment, contact, force and component energy checks guard reuse. A cut or failed interpolation uses that frame's own source. An unresolved required keyframe cannot be published as solved. A small panel test measured 473/967 ms for the first keyframe, 235/387 ms for the next and 104/148 ms for the intermediate sample (solve or reconstruction / total replay, including lookahead where applicable). These figures exclude video ray tracing and encoding. A moving enrolled sequence remains unqualified.

## Reproduce

Run in `providers/room-resident` with its Python and Node dependencies, Chromium and Blender. Set `CHROME` and `ROOM_BLENDER` to their executables when necessary. Both owner modes use a temporary database and gallery. The second command requires a canonical retained owner source with its matching portrait assets.

```sh
python3 benchmarks/capture-owner.py --panel --shots 3
python3 benchmarks/capture-owner.py --source /path/to/retained.json.gz --models /path/to/models --shots 2 --samples 8
blender -b --factory-startup --disable-autoexec -t 3 --python-exit-code 1 -P tests/cycles_capture_profile.py
blender -b --factory-startup --disable-autoexec -t 3 --python-exit-code 1 -P tests/cycles_capture_reuse.py
```

Append `-- /path/to/previous/room-resident` to the profile command for interleaved importer timings. The Blender reuse checks exercise held frames, controls, normals, camera and lighting changes and tampered input. The focused suites passed 76 Python and 35 Node tests. They include queue continuity, retained sources, deadlines, physical receipts, browser replay, sparse rendering and video keyframe tests. Local model availability was stubbed in queue tests. No inference quality was evaluated.

```sh
PYTHONPATH=.:tests ROOM_TEST_SPARSE_CYCLES=1 ROOM_TEST_CAPTURE_BROWSER=1 python3 -m unittest \
  test_owner_capture_queue test_owner_retained_onepass test_owner_capture_warm \
  test_still_refinement_deadline test_view_capture test_capture_refinement test_capture_proof \
  test_capture_static_assets test_capture_browser test_capture_control test_adaptive_keyframes \
  test_production_keyframes test_sparse_capture test_keyframe_session test_studio
node --test --test-concurrency=2 tests/capture-{convergence,material,contact,audit-reuse,static-reconstruction}.test.mjs \
  tests/{accepted-capture-boundary,retained-capture-source}.test.mjs
```

For enrolled qualification, record multiple cold starts, same-source angles and new poses at the deployed sample count, plus the eight-sample comparison. Inspect receipt status, clock, source and geometry digests, authored face counts and contact quality. Measure rapid shutters through the live queue while tracking owner input latency and cognition progress. Check motion across accepted keyframes and review the matched-load ray times before drawing a performance conclusion.
