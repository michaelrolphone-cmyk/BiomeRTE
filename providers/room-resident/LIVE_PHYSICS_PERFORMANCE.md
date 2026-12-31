# Room physics performance and acceptance

December 27, 2026 · [PR 362](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/362) · `feature/room-resident-v2`

**Review status.** Code and Linux measurements are available. Enrolled Mac qualification remains open. No deployment, live input, live state replacement, rented-host dispatch or new rental occurred. The 30 fps camera and interactive material targets remain unverified. Several CPU fixtures still run far below real time.

## Boundaries of the evidence

The incident report describes two camera frames, three HTTP errors and about one accepted quilt update in 17.34 s, roughly 13 s per accepted update, a 1.87 m approach and a rolled-back grasp. Those are owner observations. Neither a receipt nor a rendered frame tells us how many 1/45 s material intervals passed. No exact simulated-time rate or causal split can be recovered from those counts alone.

The recorded mixed continuity source is `459794455407de73496672d819910f3410f394b1`. See [the integration record](PHYSICAL_CONTINUITY_INTEGRATION.md). I inspected the Apple M2 host, the installed Room layout and the 38,599,910-byte portrait pack. The installation's Git pointer alone does not identify all files in that mixed release. The read-only capture and baseline operation `room-physics-live-m2-20261227-base` lost execution confirmation. Its terminal owner was unreachable and all 16 slots were occupied. No returned state checksum, runtime hashes, enrolled replay or paired browser data are available. Reconcile the original operation before retrying it. Protect any local capture at `/tmp/room-physics-926d5fa6/state.json` on the Mac. Creation and cleanup could not be confirmed. No portrait, credentials or private capture appear in this delivery.

The reference for the paired CPU measurements was the tree shared by `c80ac551ffba9ef0dce69722604e9589fa88f3a2` and `b42e60b3d0e3737d120f42cbd6c8d317e130db64`. Only app.js, bedroom.js and body.js under web differed from the recorded continuity source. The kernel change is `928515259e63087cb9d1489cba59df1f33831cc3`. The final scene binding, profiles and measurements are in `15746bae197f1b0c1a9be56dca62decd9385bfb1`. Concurrent garment commits through `3ac442ff` were retained. The changes also applied to a separate copy of the continuity source and passed 24 JS and 17 Python checks there.

## CPU results

[Run records, per-step quantiles, hashes, energy, contact, CPU, memory and profiles](benchmarks/results/room-physics-linux-20261227.json). Linux x86-64, Node v24.24.0, three 0.180.0, shared machine. Two fresh-process runs per variant, A B B A order. A is the control and B the candidate. Solver time is the mean total for one run, including the cold step. Rates divide summed accepted time by summed solver time. Mesh diagnostics, rendering, camera, file I/O and cutting topology construction are outside these timers. Each fixture finished all outer intervals with zero outer integration failures. Retries are internal counts per run. Inner substeps and retries do not add simulated seconds. None of these rows uses the owner's persisted fold.

| Workload | Intervals | A → B ms | Time saved | A → B simulated s / solver s | Substeps / retries |
|---|---:|---:|---:|---:|---:|
| Authored quilt pulled and released | 20 | 3536.42 → 2619.96 | 25.9% | 0.12568 → 0.16964 | 223 / 65 |
| Two driven grips and release | 22 | 302.72 → 219.36 | 27.5% | 1.61501 → 2.22872 | 878 / 212 |
| Pleated skirt, moving capsule | 2 | 10875.36 → 8080.17 | 25.7% | 0.00409 → 0.00550 | 218 / 157 |
| Two sewn layers, moving capsule | 2 | 206.92 → 177.49 | 14.2% | 0.21479 → 0.25040 | 2 / 0 |
| Same layers, longer run | 12 | 1265.39 → 1243.18 | 1.8% | 0.21074 → 0.21450 | 26 / 4 |
| Stitched panels, blade sequence 517–565 | 49 | 4934.43 → 3329.21 | 32.5% | 0.22067 → 0.32707 | 1934 / 498 |
| Folded twill self-contact | 8 | 2850.89 → 2099.10 | 26.4% | 0.06236 → 0.08469 | 186 / 57 |

**Per-run p50 / p95 / p99 in ms.** The two triples in a cell are independent runs. Small samples make the high percentiles maxima in several rows. The longer layering case includes a tail regression. A slow quilt cold step also raised one p99. The evidence does not establish a reliable tail improvement across all cases.

| Workload | A | B |
|---|---|---|
| Authored pull | 182.2 / 380.1 / 412.9 · 104.2 / 264.3 / 428.2 | 128.8 / 357.6 / 562.1 · 79.8 / 224.2 / 226.4 |
| Grips | 12.2 / 25.3 / 27.7 · 7.0 / 39.4 / 95.1 | 7.9 / 23.2 / 39.7 · 9.6 / 16.8 / 21.3 |
| Skirt | 3945.4 / 6337.9 / 6337.9 · 5315.0 / 6152.4 / 6152.4 | 2839.9 / 4039.1 / 4039.1 · 4333.3 / 4948.0 / 4948.0 |
| Layers, 2 | 68.7 / 92.4 / 92.4 · 121.1 / 131.6 / 131.6 | 57.0 / 69.1 / 69.1 · 105.7 / 123.1 / 123.1 |
| Layers, 12 | 89.8 / 282.4 / 282.4 · 91.0 / 273.6 / 273.6 | 73.4 / 273.8 / 273.8 · 90.3 / 373.5 / 373.5 |
| Cut | 9.7 / 387.5 / 493.6 · 8.9 / 432.8 / 548.5 | 5.1 / 241.2 / 251.7 · 7.5 / 264.3 / 336.3 |
| Fold | 342.5 / 619.5 / 619.5 · 346.1 / 543.9 / 543.9 | 240.5 / 417.3 / 417.3 · 251.9 / 421.1 / 421.1 |

All non-timing mechanical outputs matched. Full recorded trajectory hashes matched for the swatch, skirt, layers and twill. The cut digest covers final root-panel position, history and constitutive state. The authored pull compares measured scalar fields, without a full path hash. The swatch retained all 64 tactile probe overlaps, 15 held steps, 1 N peak grip estimate and 0.619 mm peak slip. The 936-vertex skirt retained 0.032196 peak strain and 0 m sampled vertex depth. The 12-step layers retained 0.15346 mm peak seam extension, a measure above slack. The fold retained zero proper and coplanar crossings before and after, zero maximum floor depth, 0.04033 peak strain and 0.00091769 J final energy. The pull retained 7.59e-10 m sampled overlap and 11.41547 J final energy. The cut retained 0.00348 kg, one join and 0.000634 J unresolved gain. Existing residuals remain visible. Vertex probes cannot exclude all between-sample penetration. Tactile parity does not calibrate force against an external instrument.

## Where time goes

In separate profiled runs, the median 936-vertex skirt interval took 1964.82 ms, including 1083.16 ms contact, 821.95 ms capsule processing, 232.42 ms self-contact, 437.74 ms membrane, 256.87 ms bending, 53.78 ms energy evaluation and 5.53 ms grips/seams. Its median trial count was 128 with 768 sweeps. The 336-vertex layered case spent 25.09 ms in self-contact out of 32.98 ms total at the median. The authored rail-only quilt needed a median one trial, six sweeps and 13.4 ms. Contact includes its child phases. Separately ranked medians should not be added.

The intrusive preload counted 3,347,449 narrow contact calls in eight folded twill steps. Pair processing took 1674 ms including 1216 ms in contact and 748 ms in continuous sweep. The four-step skirt made 14,726,185 narrow calls. Capsule projection consumed 7174 ms, soft contact 2067 ms and surface refits 317 ms. The pull made 2,190,514 narrow calls. These probes add substantial clock overhead. The JSON includes CPU time, RSS, context switches and heap changes. Heap growth is not allocation volume. A synchronous run can end before GC observations are delivered. Neither memory bandwidth nor live inference interference was measured. The high cost of folds is consistent with repeated, closely overlapping swept regions and energy-driven subdivision. The exact cause of the reported 13-second live latency remains unresolved.

* Ordered six-slab masks refresh from every vertex sweep. Reuse is limited to unchanged exclusion classifications. Complete threaded traversal remains available for large or nonfinite cases. The continuous edge test uses an early separating bound. Witness order, thickness, current-geometry endpoint tests and fallback paths remain intact.
* Shell material gradients use scalar arithmetic and reusable typed storage. The measured isolated improvements were 16.9% for bedding, 18.4% for twill and 56.8% for coupled gradient assembly. Hinge timing rose about 7% in the mixed microbenchmark. Rest metrics, physical work limits, anisotropy, adaptive retries, node count and damping are unchanged.
* Identical active tangents within a single implicit solve can reuse the sparse matrix and preconditioner. Each new right-hand side is solved. Assembly, active set, dispatch, factor, solve and line search timings are exposed in the trace. The room quilt runs the constraint sweeps, so sparse acceleration cannot explain its results. The installed native request path retains packing, dispatch and native timing evidence. Enrolled skin projection, native sparse work and IPC have no new host timings here.
* The immutable authoring chart is grouped in consecutive padded boxes. Bounds eliminate only groups farther than an already measured closest point, preserving first-face ties and UV picks. Changes to chart binding affect scene startup, outside the isolated kernel rows.
* Serial contact projections alter later witnesses. Parallel processing would need independent components with conservative repartition and rollback. No unconstrained batching, altered stepping rule, GPU or remote authority was introduced. The available preemptible host advertised WASM. One 45 Hz interval allows 22.22 ms for all computation and communication. Sending ordered sweeps or a coupled trial without a measured round trip, exact parity and rollback would risk blocking the main workload. Independent offline qualification is a better first use. No Metal or rented-host speedup was measured. A Metal implementation still needs an exact precision and ordering comparison, including transfer and synchronization costs.

## Scheduling and evidence

The scene retains one writer and can yield between full constraint sweeps after an 8 ms budget. This budget cannot interrupt a long sweep, initial binding, rig setup or a native call. During suspension the renderer serves completed buffers, retains eye and phone capture cadence and can refresh the observer view. Pending workshop data and tactile readings are withheld. The controller compares world identity, physical epoch, action, rewind, geometry, outfit and checkpoint sequences. Supersession unwinds the journal and invalidates local controllers. The server checks operation, epoch, sequence and physical frame on receipt. Failed refresh requests do not prove current identity. The existing server remains the authority.

The separate timer test used a joined authored scene with an empty workshop, a full Float64 checkpoint and no enrolled body. Each run accepted 16 intervals, rejected zero and emitted just two quilt reports. Material trajectory and all sampled quilt UV, position and normal buffers matched exactly. Aggregate accepted s per timed update s rose from **0.1116 to 0.1722** including cold update. An 8 ms timer fired zero times during either control run's warm updates and 140 and 129 times in the candidate. Warm service gaps p50 / p95 / p99 were 130.4 / 377.7 / 377.7 and 120.7 / 253.8 / 253.8 ms on A, 9.7 / 14.1 / 19.8 and 9.7 / 13.0 / 15.5 ms on B. Cold maximum gaps remained 155.7 and 144.0 ms on B. These are event-loop intervals including the terminal fraction of each update. There was no WebGL renderer or camera in this test.

Each completed 1/45 s attempt updates the material clock. Only accepted intervals advance material sequence and timestamp. Reports can coalesce several intervals or end on a rejection after an accepted prefix. An old checkpoint has unknown history until clocked. Rejection alone cannot replace the accepted geometry or timestamp. An unchanged settled quilt is observable without touch. Moving, rejected or invalidated material is described at its last measurement. Eye/body time and checkpoint age are independent.

## Reproduction

From the repository root with Node 24, npm and Python 3.11, create disposable trees outside the working copy. For the recorded mixed version, use the overlay below. Do not replace the live installation with an archive.

```sh
set -eu
umask 077
work=$(mktemp -d)
A=$work/A
B=$work/B
mkdir "$A" "$B"
base=b42e60b3d0e3737d120f42cbd6c8d317e130db64
candidate=15746bae197f1b0c1a9be56dca62decd9385bfb1
git archive "$base:providers/room-resident" | tar -xf - -C "$A"
git archive "$candidate:providers/room-resident" | tar -xf - -C "$B"
(cd "$B" && npm ci)
ln -s "$B/node_modules" "$A/node_modules"
for dir in "$A" "$B" "$B" "$A"; do
  (cd "$dir"
   node benchmarks/unified_quilt.mjs 20 . pull
   node benchmarks/textile_parity.mjs 22 2 grasp skirt layers
   LAST=565 node benchmarks/textile_strokes.mjs)
done
for dir in "$A" "$B" "$B" "$A"; do
  (cd "$dir"
   node benchmarks/textile_folded.mjs 8
   node benchmarks/textile_parity.mjs 22 12 layers)
done
for dir in "$A" "$B" "$B" "$A"; do
  (cd "$B" && node benchmarks/scene_latency.mjs "$dir" 16)
done
(cd "$B"
 node benchmarks/textile_parity.mjs 22 4 --profile grasp skirt layers quilt
 node --import ./benchmarks/contact_profile.mjs benchmarks/textile_folded.mjs 8
 node --import ./benchmarks/contact_profile.mjs benchmarks/textile_parity.mjs 22 4 skirt
 node --import ./benchmarks/contact_profile.mjs benchmarks/unified_quilt.mjs 20 . pull
 node benchmarks/textile_differential.mjs "$A"
 node benchmarks/textile_sweep_differential.mjs "$A"
 node tests/textile-shell-parity.mjs "$A")
```

The preload emits timing on stderr, with normal physical results on stdout. Use the same Node version and no other preload for paired speed runs. The fit and grip fixtures do not exercise native anatomy.

### Enrolled replay pending on the Mac

First reconcile the original capture operation. For an isolated A/B run, use a verified copy of the matching installed provider or reconstruct the recorded release as follows. Check current file hashes before attributing results to the installed version. Copy only the replay script into A. Keep the capture local to this run. Do not substitute a default sheet when the checkpoint is absent.

```sh
R=$work/reference
T=$work/treatment
mkdir "$R" "$T"
git archive 459794455407de73496672d819910f3410f394b1:providers/room-resident | tar -xf - -C "$R"
cp -R "$R/." "$T/"
git diff --relative=providers/room-resident -U1 "$base" "$candidate" -- providers/room-resident > "$work/room.patch"
(cd "$T" && git apply --check -C1 "$work/room.patch" && git apply -C1 "$work/room.patch")
cp "$B/benchmarks/physical_replay.mjs" "$R/benchmarks/"
for dir in "$R" "$T"; do ln -s "$B/node_modules" "$dir/node_modules"; done
export PORTRAIT_PACK="$HOME/.local/share/biome-room/data/models/portrait.gz"
fixture="$work/quilt.json"
for dir in "$R" "$T"; do
  (cd "$dir"
   ROOM_SOURCE="$dir" python3.11 "$B/benchmarks/live_observer.py" --snapshot "$fixture" --seconds 30
   node benchmarks/physical_replay.mjs "$fixture" 8 fixed
   PHYSICAL_PROFILE=1 node --import "$B/benchmarks/contact_profile.mjs" benchmarks/physical_replay.mjs "$fixture" 8 fixed
   python3.11 benchmarks/textile_mac.py node benchmarks/physical_replay.mjs "$fixture" 8 live
   node benchmarks/textile_enrolled.mjs Pink 2
   node benchmarks/textile_enrolled.mjs layered 2
   node --test tests/owner-quilt.test.mjs
   node benchmarks/textile_parity.mjs 22 12 grasp skirt layers
   LAST=565 node benchmarks/textile_strokes.mjs)
done
```

The observer harness obtains one sanitized snapshot and the local model via read-only authenticated requests. Its Chrome instances send simulated publications to a disposable loopback server. The installed model may predate the common wardrobe adapter expected by `textile_enrolled.mjs`. In that case use the installed fitted-clothes qualification from the integration record and report the missing adapter. No native wardrobe substitution is valid. Keep private fixtures out of version control and remove the disposable fixture after comparison.

Check fixture and portrait digests, the actual fold and configuration, 29,328 bytes of Float64 history for this material, refinement and starting sequence. The Node harness freezes the enrolled pose after rig setup. Fixed mode drives equal material opportunities for trajectory comparison. Live mode uses elapsed wall time and the existing catch-up bound, so counts can differ. Wall time includes diagnostics, publication serialization and any suspension. CPU and elapsed timers differ. Per-trial profiles are inclusive for a joined workshop. Compare rejected outer time separately from internal trials. Report final state, force, strain, work, timing and trajectory even on a failed grasp. The observer distinguishes report seq, accepted counter deltas where available, upload gaps, observer draws and receiver presentations. A reference without a material clock requires the instrumented replay for accepted counts. A failed warmup or fewer than two clocked reports cannot establish published throughput.

Outstanding live work includes a real articulated reach, pinch and release under moving body contact, the current fitted and layered wardrobes, the folded quilt under simultaneous rendering and inference, cut and sewn articles, native solver and IPC timing, camera HTTP errors, and actual 720 × 1280 presentation latency and frame rate. Retain the failed-grasp evidence and compare accepted sequences, measured contact penetration, strain, material work, seam extension and tactile traces under identical initial conditions. No Linux result closes these checks.

### Regression checks

From the candidate provider directory in Bash with its Python dependencies available, the following gave 171 JS passes, one skipped enrolled avatar and pointer test and 84 Python passes. The owner page bundled successfully. Separate differentials matched 480 cases, 36 ordered sweeps with 3,177 contacts over six revisions, 32 mixed sweeps and 216 shell comparisons.

```bash
node --test --test-concurrency=2 tests/{textile-*,textiles,physical-scheduling,physical-continuity,unified-quilt,native-fitted-lower,paired-branch-contact,wardrobe-textiles,observer-scene,owner-quilt,objects,bedroom}.test.mjs
PYTHONPATH=.:tests python3 -m unittest test_quilt_clock test_room_fabric test_unified_quilt test_room_fabric_feedback test_motion_continuity test_direct_articulation.NativeBinding test_native_motion_learning test_motion_practice test_sensenova_manual test_sensenova_spatial test_textiles test_textile_materials test_resident_physical_continuity
python3 -c 'import browser_page; print(len(browser_page.owner_page()))'
```

## Exact runtime inventory

All 15 files are relative to `providers/room-resident/`. Integrate these changes against the appropriate source. In particular retain the installed garment, body, native motion, observer and cognition implementations and concurrent edits in the shared files. The existing shared shell, mesh, material, contact, async, controller, native bridge and epoch contracts are required. The mixed runtime has its own wardrobe path. Do not infer fitted performance from the common adapter.

| Area | Files |
|---|---|
| Presentation and single-writer scene | `web/app.js`, `web/bedroom.js`, `web/textile_async.js` |
| Ordered cloth and workshop execution | `web/room_fabric.js`, `web/textile_view.js`, `web/textile_shop.js`, `web/textile_physics.js` |
| Collision, shell, sparse active set | `web/textile_contact.js`, `web/textile_shell.js`, `web/textile_contact_metric.js` |
| Receipt validation and sensing | `room_fabric.py`, `articulation.py`, `world.py`, `fabric_grounding.py`, `sensenova_manual.py` |

Non-runtime additions and edits comprise this report, `benchmarks/contact_profile.mjs`, `benchmarks/live_observer.py`, `benchmarks/physical_replay.mjs`, `benchmarks/scene_latency.mjs`, `benchmarks/results/room-physics-linux-20261227.json`, `tests/physical-scheduling.test.mjs`, `tests/test_quilt_clock.py`, `tests/textile-capsule-masks.test.mjs` and `tests/textile-shell-parity.mjs`.
