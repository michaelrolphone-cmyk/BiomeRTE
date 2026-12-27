# The Room textile solver on Apple M2

December 27, 2026 · [PR 362](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/362) · [Machine-readable measurements](benchmarks/results/textile-m2-20261227.json)

**The initial contact optimization on the saved stitched cut averaged 30.814 s before and 20.479 s after, a 33.5% reduction in solver wall time.** The same 2.222 simulated seconds still take 9.22 times real time. The [final Mac pair](#final-mac-comparison) cut solver time by 35.6% and increased layered installation time by 7.5%. Both integrated viewport runs failed warmup. The [high-resolution follow-up](#choosing-how-to-handle-dense-motion) and its separate control are below. The enrolled layered outfit fails physical qualification in the reference and the candidate.

The only production edit in this change is [web/textile_contact.js](web/textile_contact.js). It preserves the public API, existing geometry, physical constants, projection order, tactile reporting and adaptive checks. The paired trees isolate this change within each revision. No resident data, wardrobe, bedding integration, deployed build, cloud billing or renderer settings were changed for this experiment.

| Pair | Reference | Optimized | Purpose |
| --- | --- | --- | --- |
| Quilt integration | `6cc00cc6` | `2501c5b8` | Instrumented attribution, allocation, component controls and physical quilt pull |
| Transient contact integration | `e5d1d303` | `056a75dc` | Repeated cut, trajectories and isolated viewport |
| Wardrobe | `f60670bc` with reference contact and the same endpoint test | `f60670bc` | Default fit and startup diagnostic |
| Posed placement | `6520d97c` with matched contact control | `6520d97c` with original cache or `6eb4c02f` contact | Real requested outfits, dense traversal, skirt and cut |

See also the parallel [unified textile qualification](UNIFIED_TEXTILES.md) for its independent garment measurements, substep changes and remaining physical failures.

The M2 has eight CPU cores and 24 GiB unified memory. The JavaScript measurements used Node v25.9.0 and three.js 0.180.0. Runs used private copies on the shared Mac. Load fluctuated with simultaneous work, including other qualification processes. The four cut runs started at one-minute loads of 16.34, 16.79, 16.52 and 15.84. The two controls bracket the candidates. This is a repeated observed gain on this trace, with insufficient independent runs for a confidence interval or a universal speedup.

## Saved cut, sequence 517–616

Each measurement sums 100 calls to `stepCloth` at 45 Hz, including the existing built-in profile argument. Slicing, fixture setup, diagnostic hashing, rendering and optional instrumentation are outside this window. Distributions in this report use nearest rank in milliseconds, including cold steps unless noted. The upper ranks coincide on the shortest trajectories.

| In execution order | Total s | Median ms | p95 | p99 | Worst | Simulated s per wall s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Reference 1 | 29.566 | 358.66 | 583.21 | 676.66 | 860.89 | 0.0752 |
| Optimized 1 | 20.724 | 247.28 | 438.54 | 611.81 | 625.69 | 0.1072 |
| Optimized 2 | 20.235 | 237.60 | 437.85 | 501.65 | 563.22 | 0.1098 |
| Reference 2 | 32.063 | 375.34 | 646.36 | 853.74 | 891.25 | 0.0693 |

The two-layer trace kept all four cut pieces, 52 triangles, one seam, 0.02175 m² and 3.48 g. Both versions accepted 8,462 intervals and recorded 1,266 retries. Peak extension was 54.503% and cumulative unresolved work 1.147 mJ. Initial and final membrane energy were 9.690875 J and 0.002224 J. The dedicated 100-step input and result SHA-256 in both trees was `622f78e5eda8eb7d14ea875b2144337488bd086efeaad51bb2e0e25dd7be9b6a`. Final geometry and physical summaries also matched on each timed run. The work check is a bounded residual test. The original residual remains.

## Shared solver trajectories

Each cell shows reference → optimized. CPU sums process time around the solver calls, including V8 worker time. RSS and heap are maximum process samples after each step, including retained diagnostics and earlier cases within the same process. The dense skirt was run separately. JSON `par` includes the cost with diagnostics. Values for the matched controls are under `headref` and `headfast`.

| Fixture | Vertices × steps | Median / p95 / p99 / worst ms | Simulated s | Wall ms | CPU ms | RSS MiB | Heap MiB |
| --- | ---: | --- | ---: | --- | --- | --- | --- |
| slide | 12 × 90 | 0.38 / 6.25 / 10.34 / 10.34 → 0.15 / 1.17 / 6.09 / 6.09 | 2.000 | 95.7 → 39.3 | 70.4 → 67.3 | 73.2 → 74.3 | 12.2 → 12.0 |
| scraps | 384 × 90 | 8.16 / 24.86 / 140.94 / 140.94 → 4.82 / 13.28 / 56.96 / 56.96 | 2.000 | 1057.5 → 553.9 | 674.9 → 541.1 | 90.5 → 89.1 | 19.4 → 19.3 |
| grasp | 12 × 90 | 13.99 / 44.17 / 68.20 / 68.20 → 12.44 / 26.10 / 32.46 / 32.46 | 2.000 | 1305.1 → 1038.3 | 919.6 → 848.6 | 92.3 → 88.8 | 19.1 → 19.0 |
| quilt | 323 × 10 | 71.97 / 1561.46 / 1561.46 / 1561.46 → 66.11 / 918.52 / 918.52 / 918.52 | 0.222 | 3051.7 → 2091.4 | 2009.7 → 1786.3 | 116.6 → 114.5 | 29.5 → 32.4 |
| layers | 336 × 10 | 68.25 / 619.83 / 619.83 / 619.83 → 98.36 / 517.11 / 517.11 / 517.11 | 0.222 | 1568.1 → 1538.1 | 1200.2 → 1247.6 | 123.7 → 158.2 | 38.1 → 42.2 |
| skirt | 936 × 3 | 7434.03 / 9176.46 / 9176.46 / 9176.46 → 6184.90 / 6254.36 / 6254.36 / 6254.36 | 0.067 | 22331.1 → 17887.4 | 13492.8 → 11417.2 | 115.7 → 149.3 | 31.0 → 42.3 |

The slide starts a jersey swatch at 0.35 m/s. The scraps fixture drops 32 separate pieces of jersey, twill, silk and cotton. The two-pad traction case pulls for 60 steps and releases for 30. The quilt uses the authored folded geometry over a rail. Two concentric cotton and jersey sleeves share two links around a moving limb. The 72 × 13 pleated skirt uses a moving waist capsule and 12 grips. The last two are controlled geometries. The enrolled outfit tests are separate.

The layered median rose from 68.25 to 98.36 ms and sampled RSS from 123.7 to 158.2 MiB. Its p95 fell, with little change in total time. On the earlier pair a 30-step authored bed pull also slowed, from 3,364 to 4,280 ms (median 72.77 → 80.89, p95 367.12 → 518.72, worst 653.51 → 971.32). The earlier three-step skirt median rose from 4,057 to 6,226 ms. Changing load, cache size and cold-start costs limit attribution. These results do not establish a general garment or bedding speedup.

### Physical parity

All six complete trajectory digests matched within **each** pair. They include material state, mesh positions and previous positions, shape segments, decisions, contact records, links, grips, energies and measured pad records where present. The integration added fields, so compare digests only within a pair. The following readings are common to both sides of the transient contact pair.

| Fixture | Substeps / retries | Peak → final extension % | Peak bending mJ | Height span mm | Final RMS m/s | Unresolved mJ |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| slide | 90 / 0 | 0.0000 → 0.0000 | 0 | 0.000 | 1.165e-17 | 0 |
| scraps | 2880 / 0 | 0.0000 → 0.0000 | 0 | 0.000 | 9.464e-17 | 3.0493e-17 |
| grasp | 6890 / 958 | 8.8299 → 0.1505 | 0.0289214 | 35.956 | 0.000242 | 0 |
| quilt | 129 / 78 | 26.5901 → 26.5901 | 5.65083 | 553.727 | 1.378 | 0 |
| layers | 18 / 4 | 5.7478 → 5.7478 | 0.00018864 | 180.636 | 1.781 | 0 |
| skirt | 346 / 157 | 3.2196 → 2.5629 | 0.0221198 | 251.721 | 0.05682 | 0.58166 |

* The measured floor and capsule vertex-depth maximum was zero in all six fixtures. This metric does not detect arbitrary face intersections. Layer seam extension peaked at 0.15346 mm. A separate seeded test matched every correction and report in 480 sweeps across moving layers, owner reversals, partition switches and capsule contact.
* The slide stopped after 9.878 mm. The scraps and slide reached less than 1e−15 m/s RMS speed. The short quilt, sleeves and skirt runs capture motion before equilibrium.
* The grip reached 1 N with 0.619 mm peak slip. Four prescribed pad probes returned 244 overlap records through the actual tactile extraction code. Updating the held mesh and recomputing normals took 0.023 / 0.143 / 2.473 / 2.473 → 0.020 / 0.071 / 0.250 / 0.250 ms. Tactile extraction took 0.140 / 0.437 / 3.149 / 3.149 → 0.131 / 2.418 / 6.529 / 6.529 ms. These clocks are separate from step time. No change was made to sensing. Agreement verifies digital parity only.
* The separate bed pull preserved 175.523 mm travel, 6.671 mm maximum grip error, 204 intervals, 79 retries, 0.654 mJ unresolved work, 0.90 nm peak vertex overlap after placement and contact with mattress, bed and pillow. Initial placement overlap was 19.821 mm. Neither run settled within 0.667 simulated seconds.
* The earlier [material validation](TEXTILE_MATERIALS.md) still reports 11.24 ± 0.38% measured work return versus 19.17% predicted for held-out changed-rate knit cycles. The material response was left intact. This benchmark cannot establish calibration on unknown fabrics or validate absolute tactile force.

## Attribution on the quilt integration

Separate 49-step profiled runs end at sequence 565. Elapsed times include wrapper overhead. Nested rows overlap. Broad phase and dispatch include tree maintenance, pair enumeration and JavaScript dispatch outside narrow phase. Integration and support are the remainder of `advance` after the separately timed shell, seam and contact work. The material response is called in both the energy and projection paths.

| Stage | Reference ms | Optimized ms | Calls in each, if wrapped |
| --- | ---: | ---: | ---: |
| `stepCloth` | 13381.35 | 10399.60 | 49 |
| `advance` | 13120.02 | 10182.76 | 2,522 |
| `broadAndDispatch` | 4354.95 | 2528.38 | derived |
| `refitSurface` | 241.47 | 158.62 | 60,936 |
| `contact` | 6806.07 | 5817.02 | 9,669,604 |
| `sweep` | 4027.71 | 3182.59 | 9,669,604 |
| `responseAndProjection` | 2778.36 | 2634.44 | derived |
| `interlayerNarrow` | 5642.54 | 4825.06 | derived |
| `selfNarrow` | 929.32 | 719.71 | derived |
| `capsuleNarrow` | 234.21 | 272.26 | derived |
| `solveShell` | 1472.87 | 1363.97 | 60,936 |
| `membrane` | 947.52 | 827.26 | 792,744 |
| `responseAt` | 283.69 | 220.03 | 926,316 |
| `bend` | 231.96 | 232.69 | 792,816 |
| `connect` | 67.29 | 69.03 | 15,252 |
| `integrationAndSupport` | 353.77 | 324.96 | derived |
| `shellEnergy` | 114.57 | 78.99 | 10,260 |
| `checkpoint` | 82.51 | 75.62 | 10,204 |
| `restore` | 3.32 | 3.73 | 2,048 |
| `adaptiveAndSetup` | 60.92 | 58.51 | derived |

Process CPU fell from 8.243 to 6.809 s, wall time including startup from 13.658 to 10.547 s. Peak process RSS rose from 86.2 to 88.6 MiB. All wrapped counts matched, including 9,669,604 continuous collision queries and 60,936 shell solves. The broad-phase saving of 1.827 s accounts for 61% of the instrumented step-time reduction.

Separate 100-step V8 collection traces summed 4.410 → 3.927 GB of reported allocation through the last collection (−10.95%), 583 → 480 collections and 184.66 → 145.63 ms of reported pauses. This includes initialization and excludes the uncollected tail. The synchronous fixture can exit before JavaScript GC observers deliver events. Use V8 trace records for these figures.

Eight measured repetitions after two warmups of the additional component test gave these solver medians. The active fragment, adaptive decisions, component membership and residuals matched in all five cases.

| Component case | Reference ms | Optimized ms | Slice topology ms before → after |
| --- | ---: | ---: | --- |
| alone | 203.87 | 207.53 | 0.563 → 0.516 |
| distant | 229.34 | 243.71 | 0.584 → 0.524 |
| interacting | 14.64 | 7.88 | 0.951 → 0.461 |
| many | 201.82 | 200.95 | 1.088 → 1.242 |
| gripped | 312.31 | 169.68 | 0.635 → 0.671 |

## Enrolled reach, hold and release

The enrolled hand driver ran in two isolated temporary Worlds at `6cc00cc6` and `2501c5b8`, each with the same supplied kit and posed rig. Each performed 205 updates with a total of 661 checked physical steps, 30,314 substeps, 4,280 retries, ten iteration retries, zero rejections and the same 0.06126 mJ cumulative unresolved work. Both completed the physical grasp test. The driver reports no separate tactile clock in this mode. For pad timings see the prescribed grip fixture.

The same 14.689 simulated seconds took 497.61 → 470.49 wall seconds (5.45% less in a single pair, 0.0295 → 0.0312 simulated s per wall s). The optimized version ran first. This includes the full driver, so the ordering and host load preclude a precise attribution of that difference. Textile update median fell 23.8%. Each update can contain multiple physical steps.

| Per-update clock | Reference median / p95 / p99 / worst ms | Optimized median / p95 / p99 / worst ms |
| --- | --- | --- |
| update_ms | 1204.883 / 7886.547 / 9492.526 / 11846.373 | 917.939 / 7724.381 / 8735.360 / 9455.905 |
| solve | 1203.848 / 7885.634 / 9491.277 / 11845.388 | 915.741 / 7723.660 / 8734.756 / 9454.848 |
| contactMs | 834.276 / 5608.342 / 6756.055 / 8420.862 | 570.106 / 5206.152 / 5879.278 / 6236.021 |
| membraneMs | 173.165 / 1145.939 / 1405.117 / 1692.115 | 156.648 / 1237.286 / 1472.644 / 1618.799 |
| bendingMs | 103.876 / 639.486 / 751.751 / 960.142 | 88.439 / 702.887 / 792.915 / 868.068 |
| gripSeamMs | 0.135 / 1.554 / 3.135 / 6.973 | 0.121 / 1.803 / 2.995 / 7.068 |
| pose | 0.175 / 0.486 / 2.280 / 9.671 | 0.163 / 0.850 / 2.959 / 22.330 |
| shapes | 0.479 / 1.947 / 4.928 / 9.805 | 0.507 / 2.485 / 3.811 / 6.867 |
| sync | 0.184 / 0.779 / 1.929 / 3.416 | 0.170 / 0.474 / 7.108 / 48.902 |
| topologyMs | 0.000 / 0.000 / 0.177 / 1.159 | 0.000 / 0.000 / 0.189 / 0.686 |

The longest optimized textile update took 9.46 s. This remains the principal obstacle to responsive manipulation. These readings describe the shared workshop and bedding integration before the wardrobe migration. They do not verify live outfit performance.

## Migrated garments

The live Mac's `textile_physics.js` at sampling matched `98531804`. The subsequent commits were tested in isolated source trees. The control for the migrated outfits retains the same swept endpoint test as the candidate. Its contact file has SHA-256 `c7ffbe24f6796185ceb985242248d296632fd9ef33c84725f95b71a55ecd5222`. The first cached candidate is `b22d1dbec4343cb64d3edd4703c715b5fdc020601f419fcd727e7a33e8b56cac`.

On the M2 at `f60670bc`, both the fitted Pink and the layered OrchidCropJeans and CourtTennisSkirt fit exceeded the 95 s process window on **each** solver before emitting a frame. These timeouts include startup. The empty runs carry no parity or throughput evidence.

The progress hook established that `body.loadPortrait` installs the rig and calls `update(lastState,lastTime)` **before** the stock diagnostic sets its requested outfit. Both names exercised the same initial state with 2,222 vertices and 4,224 faces across two meshes. Separate diagnostic pairs ran concurrently, with a 170 s window for the first pair and 85 s for the second. All shared sampled configurations through trial 64 matched. None of those four runs accepted a frame. A trial is an internal attempt, including work that may be rolled back.

| First 64 advance calls on the default outfit | Cumulative time s | CPU s | Contact s | Membrane s | Bending s |
| --- | ---: | ---: | ---: | ---: | ---: |
| Reference 1 | 39.298 | 21.751 | 38.290 | 0.587 | 0.282 |
| Optimized 1 | 51.342 | 26.796 | 50.405 | 0.471 | 0.309 |
| Reference 2 | 42.004 | 22.758 | 40.960 | 0.564 | 0.325 |
| Optimized 2 | 50.192 | 26.795 | 49.205 | 0.583 | 0.290 |

The first-wear regression is material. Contact accounted for about 98% of the candidate advance time. The largest jump in both pairs was between trials 16 and 32. This timer includes skin projection and contact processing as well as the shared search. It does not isolate the source of the additional time. The cut improvement cannot be extrapolated to this unstable placement. `installTrials` in the data preserves both samples including peaks. The parallel migration subsequently changed initial placement and energy relaxation in `6520d97c`. The [enrolled diagnostic](benchmarks/textile_enrolled.mjs) sets the desired fit on the unloaded body before installation, charges the full install time and reports any later updates separately.

### Enrolled fits after placement changes

For `6520d97c` the Mac ran each control and candidate pair concurrently. These are single comparisons under shared load. The standard loader reached two Pink updates with the same returned measurements. Times were 13.348 → 18.052 s and 4.092 → 3.972 s. Both standard layered processes timed out at 95 s. The reference completed one 80.485 s update reporting 4,950.645 J unresolved. The candidate returned no layered frame within that window.

The dedicated fit driver set the last requested state before loading. The first time includes installation. It starts a different trajectory from the standard driver. Node's diagnostic hook also sampled internal state. The time limit was 100 s per process. The reference uses the same endpoint and placement logic as the candidate. This table describes the initial cached implementation on the migration.

| Requested fit | Vertices / faces | Reference → cached ms | Accepted intervals / retries | Peak extension ratio | Unresolved J |
| --- | --- | ---: | --- | ---: | ---: |
| Pink install | 2222 / 4224 | 2153.38 → 2260.85 | 4 / 2 | 3.56078 | 0 |
| Pink update | 2222 / 4224 | 677.09 → 663.10 | 2 / 0 | 3.98690 | 0 |
| Layered install | 2392 / 4286 | 50877.56 → 65002.27 | 22 / 32 | 12.11474 | 8795.814 |
| Layered update | 2392 / 4286 | 34300.22 → timeout | 20 / 18 reference only | 12.11474 reference only | 19331.109 reference only |

The two Pink steps and first layered step matched selected full-precision motion and contact digests. They included eight, two and 113 trial calls respectively. On the incomplete second layered step, both variants matched through the 32nd trial. Cumulative trial time at that point was 13.317 → 20.624 s, including 12.164 → 19.365 s in contact, with 11.320 → 15.890 CPU s and 737.7 → 715.0 MiB sampled process RSS.

**Neither fit is physically qualified.** Both controls have excessive extension, and the layered fit also has extreme unexplained energy. The solver's checked result alone does not demonstrate stability. The numerical issue exists with the original contact method on the very same migrated fit. The additional cached runtime is a separate performance issue. These findings were passed to the migration owner. No material or tolerance was adjusted to mask them.

On the same Mac run the migration's sewn band matched all 47 step receipts (`6fa30e15391c36c4721ba4c66ff3ce8f9679a8005d3af4ef74d037bc2948b6db`), with the same 39 contact frames, six seams and 1.232 mm peak separation. Compare hashes on the same platform. Last-bit differences between the Mac and Linux are visible in this fixture.

### Integration checks

The Linux runner used Node v24.24.0. The transient-contact comparison passed 46 focused tests per tree. The migrated suite grew from 54 at `f60670bc` to 57 at `61f95bb9` and 59 at `6520d97c`. All passed with matching sources. The last revision passed a further 480 seeded sweep comparisons against the matched contact control. On `61f95bb9`, the 100-step cut and all six trajectory hashes and physical measurements also matched the control. The earlier Mac integration passed 57 tests including its full textile test set.

The migration's [two-panel wristband](benchmarks/sewn_band.mjs) at `6520d97c` starts with a cut, closes six seams, takes support from a moving forearm, persists and restores, then holds a seam through withdrawal and releases it. The optimized and matched control Linux runs gave the same 47-step receipt `b1f927647c55f3ef00419e1b8f12f139c066c1fb81afe28e48f1bf7ef141c708`. Both recorded 39 contact frames, maximum seam separation 1.232 mm, minimum radius 32.845 mm on a 32 mm arm, peak strain 19.127%, 31.791 mm lift, 182.995 mm drop and 4.10e−10 J residual. This is a fitted, load-bearing, cut-and-sewn article. It does not test a full wardrobe's skin contacts.

### Choosing how to handle dense motion

Constructing a large list is wasted work if motion repeatedly invalidates its cover. A follow-up M2 pair on `6520d97c` compared the cached version above with an experiment that streamed exact BVH queries when any mesh in a solve had at least 1,024 faces, including the single unseamed skirt in this experiment. The streamed version reused touching witnesses keyed by feature only within the same trial. Each variant ran in its own process concurrently on the same Mac.

| Case | Cached ms | Streamed ms | Change |
| --- | ---: | ---: | ---: |
| Pink install | 2894.01 | 2676.94 | −7.5% |
| Pink update | 1269.03 | 1171.72 | −7.7% |
| Layered install | 80746.61 | 69254.67 | −14.2% |
| Standalone skirt, three steps | 11714.43 | 14753.08 | +25.9% |

The same 113 layered trial calls took 60.617 → 51.304 CPU s, with the same final state and identical sampled trial digests. Pink also matched. The skirt used 346 intervals and 157 retries on both sides. Its digest matched, but the median rose from 4,225 to 5,402 ms.

**Selection in `6eb4c02f`.** Use the dense streaming path only when the caller supplies a trial token (coupling, seams, revisions or partitioned contact) and at least one owner in that solve has 1,024 or more faces. Keep coherent lists for an isolated high-resolution unseamed drape. The crossover is a storage heuristic based on the tested regimes, with no demonstrated optimum at precisely 1,024. Both routes run the same exact contacts. There is no article or candidate limit. The regression test moves between sparse and dense modes across changing initial states.

The final source was assembled on `8f0be7d9` with the concurrent inherited-refinement recovery left intact. All 61 selected Linux tests passed. So did the 480 moving-contact comparisons, 100-step cut digest, 47-step sewn band and all six full trajectory digests against a matched contact control on the final source. The report distinguishes the measured revision of each Mac trial from later concurrent changes.

### Final Mac comparison

These figures compare the endpoint-matched reference with the **final** contact source from `6eb4c02f` on otherwise identical `6520d97c` provider copies. Both processes started together at one-minute load 7.39. This is a separate pair from the sequential cut comparison. Times are ms for all steps in each row. The fits include the diagnostic hook. One or two enrolled samples cannot support meaningful tail percentiles.

| Workload | Reference | Selected | Change | Reference → selected median / p95 / p99 / worst ms |
| --- | ---: | ---: | ---: | --- |
| Stitched cut, 100 steps | 16448.07 | 10592.12 | −35.6% | 180.37 / 352.94 / 467.09 / 474.11 → 113.91 / 259.18 / 292.30 / 320.23 |
| Pleated skirt, three steps | 13774.42 | 10037.67 | −27.1% | 4710.73 / 6122.78 / 6122.78 / 6122.78 → 3603.91 / 3825.46 / 3825.46 / 3825.46 |
| Pink install | 1996.94 | 2018.41 | +1.1% | Single frame |
| Pink update | 721.81 | 771.06 | +6.8% | Single frame |
| Layered install | 68942.64 | 74123.43 | +7.5% | Single frame |

The final cut retained 8,462 intervals and 1,266 retries. The skirt retained 346 and 157 respectively. Both reported matching trajectory or geometry digest prefixes. Sampled skirt RSS rose from 112.5 to 147.4 MiB. All ten Pink and nine layered progress records matched on the selected physical fields including the final state of each accepted step. Layered trial CPU increased from 46.631 to 50.424 s. The 22 accepted intervals still required 32 retries. Direct traversal reduced the earlier cost of building dense lists, yet the final enrolled pair did not demonstrate an improvement over the matched original. Do not use the cut speedup as a viewport or outfit estimate.

## End-to-end observer

The Mac ran an isolated 720 × 1280 observer, encoder, local receiver and simulation against the same private state snapshot within each pair. The requested window was 12 s after warmup. These are offline diagnostics, with no deployment or live camera or resident changes. GPU values are machine-wide AGX samples at approximately 0.4 s plus sampling overhead. They include unrelated workloads. CPU for the wrapper includes short-lived measurement utilities.

| Integrated warmup diagnostic | Reference | Optimized |
| --- | ---: | ---: |
| Observer span, draws | 47.42 s, 14 | 45.68 s, 13 |
| Draws/s | 0.30 | 0.28 |
| Presentation ms, median / p95 / p99 / worst | 57.1 / 3500.6 / 3500.6 / 3500.6 | 51.0 / 2784.6 / 2784.6 / 2784.6 |
| Observe ms, same order | 50.3 / 3467.6 / 3467.6 / 3467.6 | 24.8 / 2770.3 / 2770.3 / 2770.3 |
| Blend ms, same order | 7.3 / 45 / 45 / 45 | 13.2 / 118.9 / 118.9 / 118.9 |
| Simulation span, updates | 55.56 s, 4 | 52.65 s, 4 |
| Updates and sensing/s | 0.07 | 0.08 |
| Update ms, same order | 2180.6 / 23580.4 / 23580.4 / 23580.4 | 2533.5 / 26402.5 / 26402.5 / 26402.5 |
| Sense ms, same order | 125.3 / 246.2 / 246.2 / 246.2 | 124 / 281.4 / 281.4 / 281.4 |
| GPU device utilization %, 141 samples | 0 / 3 / 40 / 54 | 0 / 3 / 10 / 40 |
| Wrapper CPU / wall s | 18.96 / 73.14 | 19.43 / 73.44 |
| Largest child RSS MiB | 951.7 | 976.4 |

Both failed warmup. There is no valid steady receiver FPS for this pair. The host was busy (one-minute load 18.24 and 16.90, median free pages equivalent to 83 and 80 MiB). Long update stalls coexist with low GPU utilization. The trial cannot partition the stalls between scheduling, solver and observer waits.

An **earlier** experiment on `98531804`, before the unified bed migration, did reach steady viewing. It compared the original build to the last prototype described below. Draws/s were 27.69 → 27.46, encoder FPS 27.69 → 27.55 and received frames/s 27.99 → 27.92. Receiver callbacks/s were 11.03 → 13.55, with 16.96 → 14.37 drops/s. Median and worst callback gaps were 108.4 / 193.2 → 67.7 / 205.6 ms. Simulation and sensing were only 1.93 → 1.58 Hz. GPU utilization was 23 / 39 / 55 / 55 → 25 / 56 / 61 / 61 percent. The wrapper recorded 9.42 CPU s in 28.73 wall s → 10.09 CPU s in 32.15 wall s including startup. These rates describe different stages and revisions. They cannot stand in for the integrated run.

## What changed in the solver

The hot loop in the earlier Node CPU profile was `sweep` (5,206 self samples in the six-repeat Linux component run). The original solver already built threaded BVHs and reused zero-time witnesses. It still refitted both entire trees, searched them and performed key lookups for the same features on successive sweeps.

1. The contact path now keeps conservative candidate lists in the original traversal order. Search boxes include up to 2 mm of **extra search space only**. The old skin and the exact swept leaf bounds still decide admission. If any vertex leaves its box, the tree cover is refitted and the lists touching its generation become invalid. Topology replacement creates new owners. Reordering owners invalidates which direction handles edges. The migration's partition test still runs before contact.
2. A list slot stores a trial-local initial witness or separating plane. A new trial has a fresh token. Each projection reloads current displacement and inverse mass. A negative result at a previous velocity cannot suppress a fresh sweep. Only a coincident slit, zero normal or excluded adjacent material at the invariant initial point can bypass that work. Capsule BVHs retain their independent exact bounds and native solve order. Fully covered capsule subtrees at the root use the native array directly.
3. Small standalone meshes without a trial stream their exact pairs directly. A dense mesh pair that exhausts the linear slot buffer falls back to a full streamed traversal, including candidates beyond the buffer. No article, triangle, iteration, contact, tactile node or work check is pruned for timing. The budget is per ordered owner pair. Many mutually overlapping articles can still use substantial memory.
4. Capsule descriptors and four-vertex query storage are reused. The two fixed witness layouts avoid repeated ownership dispatch. The timestep schedule, projection order, tolerances, material matrices, compliance, velocity, gravity, force calculations, recovery history, seam mechanics and scene ownership stay with the existing solvers.

### Component experiments

The initial integrated checkout was `9853180426217bfa6579515bf1b1efaad7525737`. The M2 measurements below use 100 saved steps from sequence 517 through 616. Independent runs under changing load are useful for rejecting poor candidates. They are insufficient to attribute small speed differences to one code path.

| Experiment | Total s | Median ms | p95 | p99 | Max |
| --- | ---: | ---: | ---: | ---: | ---: |
| Earlier reference | 16.57 | 201.77 | 329.51 | 425.36 | 437.42 |
| Repeated reference | 17.91 | 198.78 | 380.92 | 448.90 | 456.19 |
| Cache additional planes using the original key lookups | 17.13 | 205.74 | 353.44 | 421.65 | 533.84 |
| Conservative pair lists alone | 21.27 | 247.15 | 439.28 | 550.85 | 597.08 |
| Pair lists with directly indexed witnesses | 13.82 | 159.52 | 283.05 | 325.26 | 334.92 |
| Add explicit vertex layouts and reuse capsule descriptors | 12.60 | 142.52 | 270.33 | 326.90 | 368.46 |

The isolated and 32-scrap synthetic component controls had the same active hash prefix `9b93a8d5ab` in every variant. The overlapping control correctly differed (`cea5edd0ce`) and matched its reference. The saved run kept four fragments, one join, 8,462 accepted intervals, 1,266 bisections and final active geometry digest `05e0398787bc23c429f784842ff7d421caeb9ddfc9e076a8c3e41bbe2295e87b`. The last two experiments motivated the combined implementation. On the earlier checkout, caching every small standalone sheet increased grasp time from 638 to 976 ms in one paired run. The integrated version therefore keeps direct streaming for small isolated meshes. The quilt migration added its own capsule traversal, partitioning, transient touch records and iteration-first option. Its independent changes remain in place. Results from different revisions are kept separate.

## Compute placement and learned dynamics

**CPU and Metal.** The measured solver runs in JavaScript on the CPU. Its alternating in-place sweeps have read-after-write dependencies. Parallelizing adjacent triangles or changing the order of interlayer projections can change which energy branch is accepted. A future lower-copy CPU experiment could assign disconnected components to workers, maintain their original order on receipt, then apply the existing swept-bound merge and rollback test. A useful first Metal experiment is a conservative candidate generator with stable output order and exact CPU verification. Include upload, completion fences and readback on every trial. A float32 position kernel is not interchangeable with the present double-precision history and reductions. No Metal kernel, topology partition or new adaptive rule has been qualified for hot-path use here. The GPU readings in the observer section cover the whole Mac including the observer and other processes. They cannot identify the cost of a Metal physics kernel.

**Serving host.** [Earlier measurements on the existing SenseNova connection](LEARNED_TEXTILES.md#existing-sensenova-host-and-live-connection) recorded 5,255 of 12,288 MiB in use on a TITAN X Pascal over a brief idle sample. This is historical, with no guarantee of current headroom. A binary round trip for 10,000 vertices sends 240,000 bytes of XYZ positions and velocities and returns 120,000 bytes of displacement, or 16.2 MB/s at 45 Hz. The measured application path took 870.37 ms minimum, 1,209.39 ms median and 2,553.41 ms p95 including host scheduling, serialization through pipes, transport and synchronization. Even the minimum consumes 39 step budgets before graph construction, accelerator copies, inference or physical correction. Waiting per substep would multiply this penalty. No server allocation or billing change was made.

### Model review

The [earlier checkpoint and dependency audit](LEARNED_TEXTILES.md) is the starting point. A repository license by itself does not establish permission for separately downloaded weights, body assets or training data.

| Implementation | Rights and requirements | Input, generalization and gaps |
| --- | --- | --- |
| [HOOD](https://github.com/Dolorousrtur/HOOD) · [paper](https://arxiv.org/abs/2212.07242) | MIT source. Separate checkpoint and auxiliary downloads. No independent grant verified here for those assets. Documented Linux, Torch 2.0.1, CUDA 11.7, PyG and PyTorch3D. | Hierarchical garment graph and posed body or obstacle mesh. Scalar density, Lamé coefficients and bending. Unseen garment examples and button-edge edits do not establish remeshed cuts, multilayer contact or measured tactile reactions. |
| [ContourCraft](https://github.com/Dolorousrtur/ContourCraft) · [paper](https://arxiv.org/abs/2405.09522) | MIT top-level code. Separate checkpoint downloads. [CCCollisions](https://github.com/Dolorousrtur/CCCollisions) incorporates [restricted intersection code](https://github.com/vchoutas/torch-mesh-isect/blob/master/LICENSE) with noncommercial and redistribution limits. Linux, Torch 2.5.1, CUDA 12.4, PyG, Warp and compiled collision operations. | Adds interlayer collision and intersection recovery, including unfamiliar outfits. Layer order can still fail. No native representation of thread slack, arbitrary slit ancestry, anisotropic history or verified pad impulses. |
| [ClothTransformer](https://github.com/YuCrazing/ClothTransformer) | MIT source and [preview weights](https://huggingface.co/YuCrazing/ClothTransformer-checkpoint). [Dataset](https://huggingface.co/datasets/YuCrazing/ClothTransformer-dataset) lists CC BY 4.0 with upstream asset terms. Tested with CUDA 12.1 and Torch 2.4. | Rest triangles, UV and collider trajectories. The dataset uses a single material setting and fixed connectivity per trajectory. The preview omits CCD in the checkpoint. Optional collision postprocessing does not supply the missing fabric response or tactile qualification. |
| [NeDO](https://github.com/zhojyu/nedo) · [paper](https://arxiv.org/abs/2612.31513) | Apache-2.0 repository including a checkpoint. External data and demo assets have their own terms. Released device path requires CUDA. | Iterative updates conditioned on current and prior potential gradients. The authors report transfer across energies and manipulation tasks. The most promising research option for proposing an update, but the Room would first need matching force gradients, reset after topology edits and an independent correction and fallback test. |

The first two implementations also have optional body assets governed by the [SMPL](https://smpl.is.tue.mpg.de/modellicense.html) and [SMPL-X](https://smpl-x.is.tue.mpg.de/modellicense.html) terms. None supplies a demonstrated M2 path preserving the full matrix response, cutting, seam history and tactile reactions. No candidate passed the prerequisite for prediction tests, so there is no learned-versus-reference timing or held-out accuracy claim. The physical benchmark includes unfamiliar shapes and several materials. It compares deterministic physical implementations only. An ML trial must hold out complete material families, cuts and grip sequences, charge for graph construction, fallback and synchronization, and reject the whole proposal on a failed physical or tactile check.

### Parallel scheduling and packing

[The worker experiment](benchmarks/textile_workers.mjs) used the optimized transient-contact revision, with 32 separated swatches for 90 steps on the Mac. It tests one design with persistent Node workers, packing, structured clones, rebuilding objects and a barrier on every step. Startup and SHA computation are outside each wall timer. CPU includes hashing and worker work. The two single-thread runs bracket the workers.

| Worker threads | Median / p95 / p99 / worst ms | Total wall ms | CPU ms | End RSS MiB |
| --- | --- | ---: | ---: | ---: |
| 0 | 3.91 / 20.12 / 48.65 / 48.65 | 563.60 | 616.04 | 136.7 |
| 2 | 9.26 / 28.23 / 73.73 / 73.73 | 1121.23 | 1730.89 | 343.4 |
| 4 | 7.97 / 30.85 / 48.37 / 48.37 | 1015.73 | 2186.01 | 499.6 |
| 0 | 4.05 / 11.44 / 15.37 / 15.37 | 444.77 | 498.19 | 487.8 |

The selected motion, contact and history fields matched across the four runs. Retained RSS includes prior workers. The data does not justify per-step structured cloning. The benchmark's spatial separation is specific to the fixture. Any production scheduler must still detect cross-component motion and roll back newly coupled work. Colored or vectorized in-place constraints would also need order-preserving reductions and independent energy and contact comparisons.

A separate 100-iteration packing microbenchmark after ten warmups converted 60,000 doubles to float32 and expanded 30,000 results to doubles. The median / p95 / p99 / worst were 0.265 / 1.212 / 2.495 / 4.140 ms. That measures contiguous array conversion alone. Mesh extraction, network, inference, memory fences and correction add cost. These reduced precision values never entered the physical run.

## Remaining work, ranked by observed cost

1. **Reduce repeated collision work inside adaptive trials.** First profile the shared contact and skin projection costs separately on the 2,222-vertex first wear. The two 64-trial comparisons regressed even as the saved cut improved. Narrow phase consumed 5.82 of 10.40 instrumented seconds. Interlayer pairs accounted for 4.83 s, with CCD at 3.18 s across all pair classes. Rechecking trial velocity and correcting in the original order remain essential. The skirt took 346 accepted intervals and 157 retries for three steps. The prescribed grip took 6,890 intervals for 90 steps. A better predictor needs to preserve the final work, energy and tactile decisions across all of these cases.
2. **Reduce candidate maintenance and memory.** Broad phase and dispatch still used 2.53 s. Rebuilding a whole owner's cover on any escape favors coherent cuts. Fine moving pleats and layers need smaller dirty regions and denser numeric storage. Recheck cold RSS and GC as well as CPU. Resting-contact reuse must invalidate on changed neighbors, supports, motion, topology and history. Freezing a whole article would also freeze material recovery.
3. **Keep coupled constraints deterministic.** Shell solves cost 1.36 s including 0.83 s of membrane and 0.23 s of bending work. The best next CPU candidates are independent read-only material evaluations, shared numeric buffers and long-lived isolated components with a merge check. Preserve constitutive history and seam reduction order. Avoid per-step object transfer.
4. **Decouple observation from long simulation stalls.** Measure queueing and blocking around presentation before spending the GPU budget on physics. Frame delivery and new physical observations need separate counters. Repeatedly encoding an old pose cannot raise the sensor update rate.

No deployment, paid compute or change to the parallel article migration was made. Requalification should include the latest enrolled articles on an otherwise quiet Mac and a sustained receiver window.

## Reproducing the comparison

Run from a repository checkout with this report, using Node v25.9.0, three 0.180.0 and the Room's Python 3.11 environment. Keep the harness fixed. These commands extract disposable provider copies and leave the branch alone. Repeat with different task loads and alternate order to quantify variance.

```bash
set -eu
ROOM=providers/room-resident
HARNESS="$PWD/$ROOM/benchmarks"
WORK=$(mktemp -d)
export TEXTILE_TIMING=1 PYTHONPATH=.:tests
for rev in e5d1d303 056a75dc 6cc00cc6 2501c5b8 f60670bc
do
  mkdir "$WORK/$rev"
  git archive "$rev:$ROOM" | tar -xf - -C "$WORK/$rev"
  (cd "$WORK/$rev" && npm install --no-audit --no-fund --no-package-lock)
done
for rev in e5d1d303 056a75dc 056a75dc e5d1d303
do
  (cd "$WORK/$rev" && LAST=616 node benchmarks/textile_strokes.mjs)
done
for rev in e5d1d303 056a75dc 6cc00cc6 2501c5b8
do
  (
    cd "$WORK/$rev"
    LAST=616 node --import "$HARNESS/textile_receipts.mjs" benchmarks/textile_strokes.mjs
    node "$HARNESS/textile_parity.mjs" 90 10 slide scraps grasp quilt layers
    node "$HARNESS/textile_parity.mjs" 90 3 skirt
  )
done
for rev in 6cc00cc6 2501c5b8
do
  (
    cd "$WORK/$rev"
    node benchmarks/textile_components.mjs 8
    node benchmarks/unified_quilt.mjs 30 . pull
    LAST=565 node --import "$HARNESS/textile_profile.mjs" benchmarks/textile_strokes.mjs
    LAST=616 node --trace-gc-nvp benchmarks/textile_strokes.mjs > "$WORK/$rev.gc" 2>&1
  )
done
(cd "$WORK/056a75dc" && node "$HARNESS/textile_workers.mjs")
for rev in 056a75dc f60670bc
do
  cp "$HARNESS/textile_differential.mjs" "$WORK/$rev/benchmarks/"
  (cd "$WORK/$rev" && node --test --test-concurrency=1 tests/textile-*.test.mjs tests/unified-quilt.test.mjs)
done
(cd "$WORK/056a75dc" && node benchmarks/textile_differential.mjs "$WORK/e5d1d303")
```

The JSON file maps the four revision aliases to full commits. Fields `st` and `sha` describe the receipt run. Use `repeat` for uninstrumented wall comparisons. Fields `cc`, `uq`, `prof` and `gc` contain component, pull, instrumented and V8 runs. For V8 trace lines with `allocated` and `pause`, parse the JSON from the first opening brace, count rows and sum both fields. The optional `TEXTILE_HEAP=1` sampling flag on the profile command adds allocation-site estimates with further overhead. Treat those runs separately.

For an enrolled Mac only, use the local portrait path in `PORTRAIT_PACK`. The diagnostic driver creates a temporary World. Use the same private snapshot for the two observer runs and remove it after use. The observer needs the local Room server, browser and its normal Python environment. Its warmup failure returns a nonzero status.

```bash
for rev in 2501c5b8 6cc00cc6
do
  (cd "$WORK/$rev" && python3 tests/qualify_textiles_native.py)
done
(
  trap 'rm -f "$WORK/state.json"' EXIT
  for rev in e5d1d303 056a75dc
  do
    (cd "$WORK/$rev" && python3 "$HARNESS/textile_mac.py" python3 benchmarks/live_observer.py \
      --seconds 12 --snapshot "$WORK/state.json") || echo "Inspect warmup diagnostics for $rev"
  done
)
```

For the wardrobe control keep the migration's freshly projected endpoint check in **both** variants. The helper below operates only on a new copy and verifies the exact control used for this report.

```bash
cp -R "$WORK/f60670bc" "$WORK/control"
python3 - "$WORK" <<'PY'
from hashlib import sha256
from pathlib import Path
import sys
work = Path(sys.argv[1])
path = 'web/textile_contact.js'
old = (work/'6cc00cc6'/path).read_text()
new = (work/'f60670bc'/path).read_text()
start = '// Reject a capsule endpoint'
end = "// A capsule's closest pair"
old = old.replace(end, new[new.index(start):new.index(end)] + end)
start = '   for(const tri of candidates'
end = '   if(!sphere&&!edgesReady)'
old = old[:old.index(start)] + new[new.index(start):new.index(end)] + old[old.index(end):]
assert sha256(old.encode()).hexdigest() == 'c7ffbe24f6796185ceb985242248d296632fd9ef33c84725f95b71a55ecd5222'
(work/'control'/path).write_text(old)
PY
(cd "$WORK/f60670bc" && node benchmarks/textile_differential.mjs "$WORK/control")
for rev in f60670bc control
do
  for outfit in Pink layered
  do
    (cd "$WORK/$rev" && node benchmarks/wardrobe_qualification.mjs 2 "$outfit")
  done
done
```

Keep the model, snapshots and any full native logs local. The repository data only contains aggregates and synthetic or fixture digests. The unit suites and seeded differential test run without the portrait.

Repeat the wardrobe extraction and control procedure with `61f95bb9` or `6520d97c` substituted for `f60670bc` in a fresh scratch directory. On `6520d97c` and its matched control also run `node --import "$HARNESS/textile_receipts.mjs" benchmarks/sewn_band.mjs`. The newer wardrobe tests use `node --test tests/wardrobe-textiles.test.mjs`. Each outfit process above was given 95 s including startup during this campaign. In separate instrumented runs use `node --import "$HARNESS/textile_progress.mjs" benchmarks/wardrobe_qualification.mjs 1 Pink` or substitute `layered`. The progress hook records cumulative solver trial time and selected state digests at powers of two. A trial can be rolled back. A timeout never counts as a completed frame.

To start directly in the requested fit, copy `"$HARNESS/textile_enrolled.mjs"` into both disposable `6520d97c` benchmark directories. Run each of these from both matching provider roots, with one process per fit. The separate `textile_progress` hook leaves diagnostic records on stderr even if the process window ends before a full step.

```bash
node --import "$HARNESS/textile_progress.mjs" benchmarks/textile_enrolled.mjs Pink 2
node --import "$HARNESS/textile_progress.mjs" benchmarks/textile_enrolled.mjs layered 2
```

For the final paired Mac replay, start two separate copies of `6520d97c`, retaining the endpoint-matched reference contact in one. To reproduce the optimized variant, write `git show 6eb4c02f:providers/room-resident/web/textile_contact.js` into the other copy's `web/textile_contact.js`. Confirm the SHA-256 is `8e716226fdb5cd3a988199d92c16bd5355db28ea65dee52ce7bd76a0a4126f7e`. Use the same enrollment script and hooks in both copies. Run the saved cut, two Pink frames, three skirt steps and one layered install in that order in each process group. Use the progress hook for the enrolled cases only. The concurrent pairs give a load-matched cross-check. Use the earlier alternating runs for repeated sequential cut distributions.

To rerun the final local tests in Bash, extract `6eb4c02f`, install the pinned dependencies and run `node --test --test-concurrency=1 tests/textile-{coherence,components,contact,scene,shell}.test.mjs tests/unified-quilt.test.mjs tests/wardrobe-textiles.test.mjs` from the provider. Use the named textile test files from the report's source checkouts for comparing counts, as the PR continues to change.

## Change inventory

All paths are relative to `providers/room-resident`. The initial implementation [2501c5b8](https://github.com/michaelrolphone-cmyk/BiomeRTE/commit/2501c5b87bb7d2c60a362c7a6c32e40ae2dcf504) entered the concurrent branch at [056a75dc](https://github.com/michaelrolphone-cmyk/BiomeRTE/commit/056a75dce3c67bc52bcff5ade55884c305556725). The dense-motion follow-up is [6eb4c02f](https://github.com/michaelrolphone-cmyk/BiomeRTE/commit/6eb4c02f933a3ea5fc4a82e975a31af874778eb9). Later edits to other files on this branch belong to their respective workstreams.

| Path | Purpose |
| --- | --- |
| [web/textile_contact.js](web/textile_contact.js) | Shared solver contact acceleration |
| [tests/textile-coherence.test.mjs](tests/textile-coherence.test.mjs) | Cache invalidation, exact fallback and dense traversal tests |
| [benchmarks/textile_mac.py](benchmarks/textile_mac.py) | Child resources, AGX and VM samples |
| [benchmarks/textile_parity.mjs](benchmarks/textile_parity.mjs) | Six controlled trajectories and tactile sampling |
| [benchmarks/textile_profile.mjs](benchmarks/textile_profile.mjs) | Opt-in solver clocks and V8 allocation sampling |
| [benchmarks/textile_receipts.mjs](benchmarks/textile_receipts.mjs) | Step-by-step comparison of inputs and results |
| [benchmarks/textile_differential.mjs](benchmarks/textile_differential.mjs) | Seeded sweep comparisons |
| [benchmarks/textile_workers.mjs](benchmarks/textile_workers.mjs) | Scheduling and packing experiment |
| [benchmarks/textile_progress.mjs](benchmarks/textile_progress.mjs) | Progress within expensive trials |
| [benchmarks/textile_enrolled.mjs](benchmarks/textile_enrolled.mjs) | Requested first-wear state and later updates |
| [benchmarks/results/textile-m2-20261227.json](benchmarks/results/textile-m2-20261227.json) | Aggregate measurements |
| [TEXTILE_PERFORMANCE.md](TEXTILE_PERFORMANCE.md) | This report |
