# Physical resolution in The Room

**The three-per-second target was missed.** The enrolled 60 mm wardrobe trial and dense retry together took 3,496.8 seconds and accepted nothing. Keep the prior wardrobe selection for ordinary use. Using the actual bedroom colliders, the saved M2 quilt accepted all 18 intervals at 1/45 s. Warm adaptive rates ranged from **0.059 to 0.114 accepted updates per wall second**. The catalogue-box replay of the same quilt rejected every start. The construction probe is a much smaller workload.

## What selects resolution

The existing sewn-pattern path for Ivory and CloudSweaterShorts owns the original material charts, seam addresses, dense history and display geometry. It supplies separate physical degrees of freedom to the current solver. Ordinary wardrobe inventory outside the pattern path keeps its existing solver. There is no simulated progress from a draw, a checkpoint restore, a skipped idle step or a rejected proposal.

* Ground topic names and active attention against current joints and measured seams. Use the posed head and signed eye channels as a **gaze estimate**. The bedroom uses the actual eye camera. Fingers, current contact, intended reaches, hand pads, blade travel, needle and material targets add separate patches. Interest only requests more detail.
* Keep boundaries, seam marks and loaded vertices. Independently protect strain, relative motion, curved folds, contact witnesses and their incident support. Local errors return original material indices to the next trial. Renew the chart after a patch stays quiet for two intervals. Failed reductions are revisited even if the set of protected sites stays constant.
* The sewn budget is protected nodes plus area in square metres divided by squared spacing. UV topology, fit, available chart samples and error checks can keep many more points. It is a request, with no permanent face ceiling. Restriction and lift retain linear impulse within 1e-10 N s and refuse kinetic increases beyond 1e-10 J. Current positions must reproduce within roundoff and unresolved previous positions beyond half a material thickness add protected sites. Area-overlap projection supplies the reduced strain field. Accepted fine history advances through the solver's actual material substeps. This is a linear momentum check. There is no independent angular momentum guarantee.
* Bedding and Workshop retain dense ownership. Interior reductions on supported grid regions preserve the original boundaries, cut lips, stitch and grip addresses. The solver checks the lifted work and swept contact before adoption. Ambiguous regions retry with added sites or the full article. Remote coherent batches and unsupported charts stay on their existing path. A 60 mm request leaves the stock quilt at its original spacing.
* The portable CPU computes conservative bounds and partitions the actual skin hierarchy only where traversal reaches it. Narrow-phase tests retain original triangles, edges, ordering and the complete articulated body. Gaze cannot cull a collision. Coarser skin geometry produced contact errors in the sweep below.
* The durable checkpoint carries the actual active chart, both coordinate samples, grip and contact mappings, fine history, prior transform, refinement sites and quiet counter. Restoring a checkpoint does not consume an interval. The native outer retry policy, acceptance rules and source geometry are unchanged.

## Configuration and inspection

Use the execution host environment before starting the resident. The default keeps the prior wardrobe selection. Supported bedding and Workshop grids can adapt at 0.06 m. The following explicitly enables the experimental worn charts as well. The quilt sweep found drift from 0.214 m upward without a consistent speed benefit.

```sh
export ROOM_PHYSICAL_LOD='{"mode":"adaptive","spacingM":0.06}'
export ROOM_PHYSICAL_SKIN_LOD=1
```

Setting only spacing does not opt the wardrobe in. The other modes are `full` for original pattern support and `legacy` for the previous selection logic. Set `ROOM_PHYSICAL_SKIN_LOD=0` for eager native skin trees. Malformed policy JSON selects legacy with an error on the state. The server exposes `physicalLOD`. Read `body.inspectPhysicalLOD()` for mode, attempt sequence, per-article node and triangle counts, protection counts, changes and acceptance. Room and Workshop readings carry `physicalLOD` per mesh. The local numerical receipt provides `skinLod` counters when host profiling is enabled.

### Full-resolution consumer

Use the established physical owner at the next authorized interval. The pattern must already be built. Requests nest independently. In a coupled scene propagate the full policy to both the wardrobe and the room and verify the room's separate accepted material clock. The interface does not operate a camera or create an extra live update.

```js
const before = body.inspectPhysicalLOD()?.sequence ?? 0;
const release = body.requestFullResolution();
try {
  const next = {...state, physicalLOD: {mode: 'full'}};
  await body.updateAsync(next, next.clock);
  const proof = body.inspectPhysicalLOD();
  if (!proof?.accepted || !proof.full || proof.mode !== 'full' || proof.sequence <= before)
    throw Error('No new full-resolution physical acceptance');
} finally {
  release();
}
```

Use `requestFullResolution(mesh)` from `web/physical_lod.js` for an individual room mesh. Release it in the same way. A rejected update, an owner swap or a restored boundary cannot serve as a new acceptance. The consumer must also check its own owner and clock identity.

## Enrolled wardrobe on Apple M2

[Measured support and solver receipts](benchmarks/results/attention-lod-wardrobe-m2-177323.json) · durable browser source `0978e3a1` · verified saved checkpoint `6bafef6f…` · 0.1111114025 s action time · no changes to the live database.

The **support inspection** replayed the accepted material state at four spacings. It did not run an integration interval. Contact, boundary, strain and motion protection retained 1,646 of 4,198 top nodes and 17,137 of 17,279 shorts nodes. A single pass per spacing includes allocation and warm-up effects. Candidate support costs cannot be used as per-frame estimates.

| Spacing | Ivory faces / preparation (ms) | Shorts faces / preparation (ms) |
|---|---:|---:|
| Original | 7,920 | 34,176 |
| 18 mm | 4,372 / 883 | 34,176 / 74 |
| 35 mm | 4,228 / 783 | 34,176 / 13 |
| 60 mm | 4,194 / 648 | 34,064 / 2,800 |
| 120 mm | 4,180 / 369 | 33,996 / 2,286 |

Across the reduced candidates, maximum current position error was 2.24e-16 m or less, maximum previous-position error was 0.101 mm or less and linear impulse mismatch was below 4.38e-14 N s. At 60 mm the shorts saved just 112 triangles after nearly 2.8 s of preparation. The data do not justify pushing past the protected sites. Changing from 60 to 120 mm saved only 82 further triangles across both articles.

The **actual Chrome and native run** restored the matching material and body checkpoint in 11.759 s. The next 1/45 s trial at 60 mm protected 1,650 top nodes with the current pose and attention. It proposed 4,208 and 34,064 faces, a total reduction of 9.08%. Reported current-position transfer error stayed below 2.24e-16 m. All three raw body, self and between-article intersection counters were zero. The provisional candidate still reported 1.219e-7 J unresolved. The owner discarded it and retried at all 42,096 faces. Native numerical rejection left both articles at the accepted boundary. No fallback or device fault was reported on the rejection.

| Timed scope | Seconds |
|---|---:|
| Total attempted wardrobe interval including dense retry | 3,496.805 |
| LOD preparation | 3.925 |
| Solve and validation including retry | 3,492.357 |
| Recorded local client proposal round trip | 2,811.602 |
| Native skin preparation on the recorded rejection | 44.870 |
| Native skin solve on the recorded rejection | 2,006.765 |

These timings overlap. The recorded numerical rejection counted 11,122 attempts, 158,490 native outer sweeps and 158,364 skin sweeps. Demand traversal published 37.14 million leaves from 2.21 billion accumulated primitive inputs. Skin solving alone still accounts for about 57% of total failed wall time. The first trial produced no accepted update. The 35 mm policy then reached the 3,600 s browser receipt timeout. Neither 18 mm nor the separate full-only run started. No successful warm wardrobe sample exists. The harness now stops at the first rejected policy unless `--continue-on-rejection` is explicitly requested.

## Mac M2 bedding with the actual bedroom colliders

[Measured bedroom and cut trials](benchmarks/results/attention-lod-m2-room.json) · durable source `c451c3b5` · Node 25.9.0 · native portable CPU · saved Float64 quilt 177323. The digest of the input exactly matches the catalogue replay below. This run uses the authored bedroom rigid shapes at their saved transforms and the saved arm geometry. It isolates bedding from the live wardrobe, fingers and autonomous control. Use this contact set for future bedroom replays.

All six cells advanced three new intervals of 1/45 s, including the first. No shortened timestep was needed. Moving starts with an extra upward velocity of 0.12 m/s. The prescribed four-point grip moves 2 mm per interval. The table excludes the first update for timing. With only two warm measurements per cell, the table uses their arithmetic mean. The recorded `warmMedianMs` is the lower order statistic. Trial and LOD timings are totals over the same two warm updates and are included in wall time.

| Load | Policy | Mean wall (s) | Accepted / s | Native proposal (s) | LOD prep (ms) | Warm sweeps |
|---|---|---:|---:|---:|---:|---:|
| Passive | Full | 18.148 | 0.0551 | 36.240 | 0 | 50,286 |
| Passive | 214 mm | 17.053 | 0.0586 | 34.012 | 16.69 | 50,286 |
| Lift | Full | 10.094 | 0.0991 | 20.136 | 0 | 30,846 |
| Lift | 214 mm | 8.791 | 0.1138 | 17.545 | 6.20 | 30,846 |
| Grip | Full | 13.312 | 0.0751 | 26.601 | 0 | 48,756 |
| Grip | 214 mm | 13.174 | 0.0759 | 26.313 | 5.89 | 48,756 |

Every trial kept the original 576 faces. All matched endpoints had zero position difference between policies. Peak rigid support deficit was 5.18e-11 m or less. Peak grip error was 0.1184 mm or less. There were no observed static self-crossings, coplanar overlaps, native faults or fallbacks. Each policy used identical sweep counts for a given load. These small timing differences cannot be attributed to spatial reduction. Even the fastest cell requires roughly 26 times the target wall budget. Since the catalogue and bedroom probes used different revisions, this comparison does not isolate a particular collider as the cause of the catalogue failures.

The extended Mac construction replay ran all three strokes through sequence 528. The full, 60 mm and 214 mm policies accepted 12/12 each. Their warm medians were 2.082, 1.575 and 1.842 ms with 307.8, 497.0 and 391.2 accepted updates/s respectively. All three kept the original 34, 50 and then 52 faces across the cuts, matched positions exactly and reported **one proper crossing and two coplanar overlaps** each. The Linux cut audit below localizes those observations. The tiny construction fixture does not qualify the enrolled outfit or certify a clear cut.

## Mac M2 catalogue supports and short construction control

[Raw M2 measurements](benchmarks/results/attention-lod-m2-177323.json) · durable source `8a652664` · Node 25.9.0 · Float64 quilt 177323 · garment marker time 0.11111140251159668 s. The isolated process read the accepted database, reconstructed catalogue supports and saved arm geometry, and used the original two position samples, constitutive memory and fixed 1/45 s interval. It did not reproduce a full live integrated scene. The lift adds 0.12 m/s to the initial upward velocity. The prescribed grip moves a four-point material address by 2 mm per interval. It measures the mechanical load path without evidence of an autonomous grasp.

All fifteen catalogue quilt starts rejected with `Unresolved cloth energy`. Warm averages, penetration and deformation differences for those starts are unavailable because there was no accepted endpoint. Zero placeholders in the raw error accumulators with `matched: 0` are unmeasured. An unsuccessful first attempt contributes zero accepted updates per second. The construction column is warm accepted intervals per wall second with the first of six excluded. The five policies accepted 30 of 30 construction intervals at the same original support, 34 to 50 faces. The first six intervals end before the final cut.

| Requested spacing | Passive wall / solve (s) | Lift wall / solve (s) | Grip wall / solve (s) | Construction median (ms) | Construction / s |
|---|---:|---:|---:|---:|---:|
| Full | 24.92 / 24.57 | 19.62 / 19.38 | 25.42 / 24.96 | 1.500 | 498.8 |
| 60 mm | 24.56 / 24.22 | 19.33 / 19.03 | 24.56 / 24.25 | 1.357 | 539.1 |
| 160 mm | 24.28 / 23.87 | 20.57 / 20.34 | 25.23 / 24.93 | 1.803 | 529.4 |
| 214 mm | 23.40 / 23.10 | 19.88 / 19.63 | 25.04 / 24.70 | 1.389 | 594.9 |
| 280 mm | 22.60 / 22.39 | 22.07 / 21.56 | 23.75 / 23.45 | 1.148 | 678.7 |

Each passive start took 3,352 attempts and 65,958 native sweeps. Lift took 2,734 and 56,646. Grip took 3,353 and 66,036. All exhausted four native outer proposals, with zero reported backend faults or fallbacks. Passive full control spent 24.571 s inside the native solve and 0.225 s in native orchestration. The wall total was 24.921 s. Counted sweeps, attempts and construction mesh sizes were invariant by policy. The timing differences do not establish a spatial speedup. The previously qualified [native retry baseline](NATIVE_OUTER_RETRY.md) used a different accepted boundary.

The concurrent [passive-island experiment](PHYSICAL_ISLAND_SLEEP.md) used a separate bedroom replay with no rig. Its [Mac receipts](benchmarks/results/physical-island-sleep-20261229.json) show 12 increments of the physical clock on the same saved quilt. The last 11 averaged 0.0380 accepted updates/s with a median of 24.09 s. The later sleeping ticks did not advance simulated time. This is independent evidence that the checkpoint can advance in a different contact and solver configuration. It cannot qualify the adaptive native path.

## Independent controls

[Linux portable material sweep](benchmarks/results/attention-lod-portable-linux.json) · 160 of 160 physical intervals accepted on the authored quilt and construction fixture. The first of eight intervals is excluded per cell. Each entry is warm median milliseconds / accepted intervals per second / peak dense position difference in millimetres at matched material times. Rates divide accepted count by elapsed wall time, so a median is not the reciprocal of the rate. The raw files give interval timings, retry paths, stage totals, transfer error, work, strain and native counters. Profiling contains nested timers. Do not sum the native kernel, blocking read and wall durations.

| Spacing | Passive | Induced lift | Mechanical grip | Construction |
|---|---:|---:|---:|---:|
| Full | 61.12 / 14.44 / 0.000 | 85.13 / 9.48 / 0.000 | 111.47 / 8.39 / 0.000 | 6.81 / 86.19 / 0.000 |
| 60 mm | 79.25 / 6.57 / 0.000 | 108.28 / 8.90 / 0.000 | 134.41 / 7.56 / 0.000 | 6.51 / 129.77 / 0.000 |
| 160 mm | 55.07 / 15.10 / 0.000 | 57.24 / 16.10 / 0.000 | 73.46 / 11.31 / 0.000 | 7.34 / 114.68 / 0.000 |
| 214 mm | 144.08 / 6.13 / 2.792 | 130.05 / 8.17 / 1.947 | 124.90 / 8.30 / 3.626 | 15.78 / 45.30 / 0.000 |
| 280 mm | 85.26 / 8.64 / 2.792 | 81.52 / 9.81 / 1.947 | 127.53 / 5.58 / 3.626 | 16.04 / 31.38 / 0.000 |

A separate [authored furniture control](benchmarks/results/attention-lod-authored-supports-linux.json) accepted 18 of 18 intervals on the original Linux fixture. This uses the visible bedroom geometry in place of the catalogue boxes.

The 60 and 160 mm quilt targets retained all 576 faces and matched the control. At 214 and 280 mm the minimum was 556 for passive, 554 for lift and 564 for grip. Peak transfer impulse error across the sweep was 4.22e-16 N s. Peak mass drift was below 9e-19 kg. A [longer cut audit](benchmarks/results/attention-lod-cut-audit-linux.json) showed one proper crossing and two coplanar overlap observations at the freshly split lips on sequences 523–524. The control and all three adaptive settings gave identical hits and positions. Both pairs cleared by 525. Solver acceptance alone does not certify this seam geometry.

[Linux synthetic skin projection](benchmarks/results/skin-lod-sweep-linux.json) · all 20 pitch and coverage combinations matched the eager result at the same pitch, including contact rank, positions, work and force. At 4 mm, median eager to on-demand wall time was 18.92 to 0.76 ms separated, 21.18 to 4.56 ms for narrow overlap, 25.48 to 19.73 ms for half overlap and 46.57 to 55.95 ms at full coverage. Broad overlap can favor the eager path. Against a 4 mm reference, 8 and 16 mm spacing produced up to 0.060 and 0.422 mm of position error. At 32 and 64 mm the full patch produced 40 and 52 extra contact nodes. These are synthetic projections and supply no room clock updates.

## Reproduction and integration

Run in `providers/room-resident` with pinned dependencies. Keep the private SQLite database, portrait and material states outside the repository. The wardrobe tool needs the durable runtime side, a current verified checkpoint, Chrome and the existing Mac memory envelope. It constructs a temporary matched CPU catalog and rejects stale ownership, missing recovery or incomplete native receipts. Use the merged PR tree for general development and the durable runtime delta for the enrolled browser. Preserve the concurrent retry, independent controls and capture changes when integrating. Rebuild the verified CPU closure after combining sources.

```sh
python3 benchmarks/room-textile-lod.py --count 8 --spacing .06 .16 .214 .28
python3 benchmarks/room-textile-lod.py --cases construction --count 12 --spacing .06 .214 .28
python3 benchmarks/room-textile-lod.py --snapshot "$PRIVATE_QUILT" --count 6 --spacing .06 .16 .214 .28
python3 benchmarks/room-textile-lod.py --snapshot "$PRIVATE_QUILT" --authored-supports --cases passive moving grip --count 3 --spacing .214
PYTHONPATH=.:tests python3 benchmarks/attention-wardrobe.py --data "$ROOM_DATA" --count 2 --spacing .06 .035 .018 0
python3 benchmarks/skin-lod-sweep.py
```

The last command is Linux-only. For an isolated support inspection pass the verified decoded JSON payload bytes on stdin to `node benchmarks/attention-support.mjs .018 .035 .06 .12`. It measures support transfer alone. The optional bedding subdivision flag changes physical time and prescribed travel together for diagnosis only. Shorter intervals are reported separately.

With the final wardrobe default, the combined JS suite passed 95 with one enrolled-only skip. Eight targeted Python tests passed. The durable source passed 38 applicable JS tests. An extended run on the separate durable tree also exposed three incompatible older tests expecting canonical-only exports or barrier placement. Broader baseline checks had existing failures in free fall, needle contact, split grips, refinement energy and a skin counter. No live activation or GPU rental was performed.
