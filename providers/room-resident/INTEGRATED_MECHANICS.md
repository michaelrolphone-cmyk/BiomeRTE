# Enrolled mechanics and strict energy convergence

29 December 2026 · [PR 362](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/362) · Solver `755ffb1` · Paired replay `a421b39` · Warm set reuse `190bb19`

## What the solver accepts

Each leaf measures the change in mechanical energy in joules. The shell includes membrane, bending, kinetic and gravitational energy. Links contribute their elastic potential. Moving skin and capsule contact contribute bounded work, and driven attachments include work from changing the goal. A normal reaction in newtons is not itself energy. The gain at a leaf is

$$g_i=E_{i+1}-E_i-W_i,\qquad U=\sum_i \max(0,g_i).$$

The signed outer balance is separately compared with the greater of 10 nJ and $\sqrt{\epsilon}(|E_0|+|E_1|+|W|)$ in joules. A dissipative outer balance can coexist with positive $U$. The previous inner test could pass a positive gain up to 10 nJ times the interval fraction. The wardrobe then required exactly zero $U$ and discarded the entire proposal. A crossing count measures topology. It does not bound thickness compression, stored strain, velocity, or work. For an existing thickness deficit corrected by a fixed displacement $d$ over $h$ seconds, the kinetic term alone scales as $m d^2/(2h^2)$. Recursively halving the step can quadruple that cost.

The wardrobe now requests the same zero-positive-parts condition inside the shared native outer solver and its JS fallback. It first tries more iterations at the original duration. A successful fourth block can be extended to eight times the original budget when the fourth block improved the residual but still failed. Exhausting a positive leaf stops the unusable suffix. A partial receipt describes the accepted prefix and reports the failed local residual separately. Rejected state rolls back before another proposal. The existing signed balance, material, endpoint and crossing checks still apply. Mixed deployments also reject an old worker's positive local result. Strict replays preserve this condition through endpoint and passive refinement. A partially advanced prefix cannot be projected as a final endpoint. The final check rejects missing or positive work receipts from a local worker before committing them, including a failed component hidden by a clean aggregate.

One portable self-contact schedule moves the old last projection to the midpoint when the iteration count doubles. The extra old midpoint may be retained only if cumulative contact counts, uncertainty and maximum correction prove that it did nothing. The device path avoids an added synchronization to inspect those counters. Broad-phase reopenings retain exact primitive witnesses. The separation test checks current motion against the original plane before skipping a CCD search. It recomputes the closing speed and never reuses an old reaction. The swept envelope includes positions after skin projection.

## Material resolution

An extending edge can lie in an exactly affine patch. Testing every edge against rest length protected almost the entire cut even when interpolation would reproduce its motion. The new test uses agreement of adjacent material triangles, local relaxation gradients, folds and relative motion. Seam incidence, force sites, attention and measured contact remain independent constraints. Targets are computed per panel. Every contracted site is checked against its resulting triangle, including earlier removals affected by later contractions. Retained visual geometry, dense constitutive history, original tactile addresses and the explicit full-resolution capture request remain in place. Worn adaptive mode remains opt-in during qualification.

The [earlier 3,496.805 s failure](NATIVE_SKIN_CONVERGENCE.md) was on a different wardrobe boundary, `6bafef6f…`. Its coarse attempt reported 1.219e-7 J local unresolved work. Its dense retry used 11,122 trials and 158,490 sweeps. The separate shutter analysis found 10,293 thickness deficits up to 76.045 µm. That snapshot did not record per-article dynamic work. The historical contributor cannot be assigned to a specific article from those receipts.

## Actual saved wardrobe

The [matched chart receipt](benchmarks/results/accepted-support-20261229.json) came from a read-only mount of the Mac's Room data in an ARM64 Linux container. The selected state was idle, with no active movement, outfit `Custom~Ivory~CloudSweaterShorts`, wardrobe SHA-256 `52690f59f441bada61da8b7d183c98cf09fd4edd8d682046f321438269f73621` and folded quilt sequence 177357. Both builds used the same verified bytes. This is a newer outfit boundary with a different lower cut from the earlier 34,176-face example. The [independent Mac observation](benchmarks/results/embodied-mac-baseline-20261229.json) also found no published physical change in its 10.019 s window. An idle archive alone cannot establish the cost of a proposed update.

| Physical faces | Authored | 12 mm | 18 mm | 35 mm | 60 mm | 120 mm |
|---|---:|---:|---:|---:|---:|---:|
| Ivory control | 7,920 | 7,920 | 7,920 | 7,786 | 7,718 | 7,712 |
| Ivory candidate | 7,920 | 7,730 | 7,240 | 6,910 | 6,842 | 6,838 |
| Cloud control | 33,024 | 33,024 | 32,524 | 32,042 | 31,946 | 31,906 |
| Cloud candidate | 33,024 | 27,272 | 25,556 | 24,852 | 24,838 | 24,838 |

At 60 mm, the protected set fell from 4,066 to 3,578 of 4,198 on Ivory and from 15,637 to 11,879 of 16,703 on Cloud. Shorts sites flagged for strain went from 14,617 to 6,677. The 1,563 top and 6,117 lower direct contact sites remained protected. Directional focus was absent in this isolated support check. Repeating with 120 mm saved only four additional faces across both articles. This is a poor reason to increase spacing globally.

The initial 60 mm chart selection took 3.053 s control and 2.683 s candidate. Physical faces fell 20.1% relative to the same 60 mm control. Candidate positions matched dense within 2.23e-16 m. Maximum previous-sample discrepancies were 11.88 µm and 50.08 µm, larger than the corresponding 9.97 µm and 8.30 µm control errors. Lower momentum error was 1.37e-14 N·s. Lower kinetic energy fell from 690.664 to 675.456 µJ. The mapping is dissipative and is not a bitwise copy. These measurements are chart selection and transfer only. They do not qualify a dynamic step, pressure or tactile force.

A second Mac run rebuilt the two 60 mm charts in 3.109 s control and 3.232 s candidate. The cold ordering reversed, so the two runs do not establish a preparation speedup. The [unchanged-support rechecks](benchmarks/results/accepted-support-20261229.json) kept the same binding for all six repetitions on both garments with both builds. The driver checked every original contact address against the retained set. Median resolution-selection time at 60 mm was 2.110 / 2.590 ms on Ivory and 14.767 / 14.130 ms on Cloud (control / candidate). There were no repeat remeshes at 60 mm. A real change in load, gaze, pose or strain can invalidate reuse.

The final warm-set change `190bb19` keeps the prior immutable membership only after proving it equal to the newly measured requirement. A newly loaded area gets a fresh set and can force immediate remeshing. On the separate 28,800-face Cloud construction control the same 9,022-face chart survived 20 identical rechecks. Median selection cost on Linux x86-64 fell from 4.59 to 2.95 ms. There was one initial construction in either run. These static repeats involve no force solve. Set `ROOM_SUPPORT_REPEATS=6` when invoking `benchmarks/attention-support.mjs` to log reuse on a verified checkpoint.

## Reproduction

Use the provider directory, the git history for the pinned revisions and the installed three dependency. The following command validates one read-only database transaction, hashed garment payload, associated portrait and quilt dynamics. It never advances or edits the live state. Both sides use the durable controller from `0978e3a1`. The pinned numerical sources are `abb002ac` and `755ffb1`. The helper selects the shared garment contraction and conditioning functions and the candidate's strict-work option. The same headless camera nodes preserve durable traversal order. The full material readback check ignores only wall-clock bookkeeping.

```sh
PYTHONPATH=. ROOM_SUPPORT_REPEATS=6 python3 benchmarks/paired-wardrobe.py \
  --data "$ROOM_DATA" --support-only --spacing .012 .018 .035 .060 .120
PYTHONPATH=. ROOM_SKIN_THREADS=2 python3 benchmarks/paired-wardrobe.py \
  --data "$ROOM_DATA" --count 3 --spacing 0 .018 .035 .060
PYTHONPATH=. python3 benchmarks/room-textile-lod.py --authored-supports \
  --snapshot "$FROZEN_QUILT" --cases passive release construction --count 3 --spacing .060
```

Add `--warm-sets` to select the subsequent `190bb19` warm-set optimization. The body and wardrobe measurement includes proposal generation, physical adoption and the accepted-frame checks. It excludes rendering, owner transport and independent quilt evolution. The quilt test restores the original previous sample and material history with authored rigid supports and saved arms. The release fixture applies a 2 mm displacement to a four-site grip and removes the load on the next interval. It is a prescribed mechanical probe. The construction fixture uses the recorded stitched cut. Setup, compilation and cold restoration are outside the clocks. Attempt 0 is reported separately from warm intervals. Every attempted warm interval, including a terminal failure, contributes wall time. No warm rate exists if the first interval fails.

## Regression evidence

| Check | Control | Candidate |
|---|---:|---:|
| Layered directional retries across 14 loads, trials | 1,117 | 73 |
| Actual sweeps with continuation | 1,478 | 111 |
| Cases with positive local residual | 6 | 0 |
| Moving skin probe, median ms per 18 sweeps | 66.679 | 53.505 |
| Projection time within that probe, median ms | 53.090 | 40.539 |
| Cloud construction, protected vertices of 14,591 | 12,877 | 1,921 |
| Physical faces at 18 / 35 mm, authored 28,800 | 27,044 / 26,100 | 10,396 / 9,160 |
| Physical faces at 60 / 120 mm | 25,934 / 25,890 | 9,022 / 9,000 |

The layered regression covers two cloth layers, moving skin, a hand capsule, slipping grip and seam loads. The strict result matched the strict full-replay control using 194 sweeps. Peak work-accounting discrepancy was 6.78e-21 J. The [repeated skin probe](benchmarks/results/accepted-skin-control-20261229.json) used four alternating pairs of independent processes at 96 body cells. Each side yielded 24 warm windows on Linux x86-64 with one skin thread. Median work was unchanged at 453,354.5 pairs and 329,398 edges. Reused witnesses rose from 71,569.5 to 96,972.5. The native buffer counters recorded zero new allocations in the median warm window. The output SHA-256 was identical on both sides, `39a3b0afa087b12d86c05298cfe7484c9e25b9b08699f48c4913072ca225b14d`. The Cloud construction control at 60 mm preserved both sample positions within 1.23e-16 m with zero measured momentum error and zero body/self crossings. Its energy offset from dense was about +0.0501 J. A valid mapping by itself does not establish equivalent deformation under load.

The Linux native authored-room control accepted 36 of 36 intervals across passive, grip-release and construction cases at full, 35 mm and 60 mm. Full release recorded 0.089 mm maximum grip slip and zero proper crossings or coplanar overlaps. Tests also cover crotch placement, leg opening topology, native touch, opposed pinch and opening, layered cloth, sewing, retained sleep, support changes and cutting. The detached sleep test retained the exact boundary for 1,000 ticks after 16 accepted intervals. Dormant ticks add no simulated time. A stationary infeasible plane fixture now explicitly verifies rejection. A second, incoming moving specimen verifies retry and direct replay equality.

The final focused suite across 57 JavaScript test files passed 298 checks and skipped 16, including private long-hem and foot-scale trouser adjustment. The earlier 56 selected Python tests passed before the last JS receipt guard. CUDA hardware was unavailable. No rental was started. No model, renderer, live catalog, garment asset or capture transport was replaced.

### Matched authored-room controls

The [control and candidate receipts](benchmarks/results/accepted-interval-controls-20261229.json) include successful and failed wall time per cell. Both sides advanced 4/45 s per cell. Work residuals matched across builds in all nine cells. Full passive and release were slower on this short candidate run. These are separate, small controls and do not establish the enrolled wardrobe's rate.

| Warm accepted intervals/s | Baseline full | Candidate full | Baseline 35 mm | Candidate 35 mm | Baseline 60 mm | Candidate 60 mm |
|---|---:|---:|---:|---:|---:|---:|
| Grip then release | 36.71 | 33.04 | 37.50 | 36.17 | 37.93 | 37.63 |
| Passive | 39.94 | 27.92 | 29.09 | 35.68 | 30.09 | 40.64 |
| Stitched construction | 409.58 | 476.54 | 517.83 | 462.42 | 388.65 | 575.07 |

The following five native costs are from the three accepted warm full release intervals. Each carried 576 quilt faces. A native scope includes its children and exclusive cost excludes them. The input row includes header reads. Timings are wall milliseconds, not CPU samples.

| Candidate stage and caller | Calls | Inclusive ms | Exclusive ms |
|---|---:|---:|---:|
| Worker::solveContact from stepPrepared | 32 | 27.294 | 26.982 |
| Worker::descend from stepPrepared | 96 | 13.072 | 13.072 |
| Worker::projectExternal from stepPrepared | 96 | 12.440 | 12.440 |
| Native dispatch and input buffers, 1,165,956 bytes | 33 | 5.711 | 5.711 |
| Worker::finishInterval from stepPrepared | 16 | 1.075 | 1.075 |

The [earlier measured Mac trace](benchmarks/results/native-skin-enrolled-m2.json) helps distinguish causes. At digest `f16b01fa…`, 15,832 of 15,921 trials involved upper charts. In one six-pass failed leaf the membrane term alone rose 33.256 J, with 33.28 J concentrated on face 482 and a 75.1 N skin reaction. The kinetic increase was only 0.00746 J. These measurements motivated checking the material mapping and work together. They cannot be transplanted to a newer checkpoint.

## What remains to qualify

The three accepted updates/s target is **unverified**. The private workload was kept on the owner's Mac and production state was mounted read-only. No native Darwin timing was collected. The full wardrobe trial is distinct from the Linux authored-room and moving-skin controls. A missing result must not be interpreted as an accepted interval, a rejected numerical step, or a zero crossing count.

The controller lost its authority connection during the [paired dynamic collection](benchmarks/results/accepted-replay-20261229.json). On-host completion records from the original commands were recovered read-only. The outer Docker commands finished, but each Node child received SIGKILL before a verified restoration receipt or a native trial trace. These times include startup. They measure lost wall time only.

| Same wardrobe digest, 3 requested intervals per cell | Control process s | Candidate process s |
|---|---:|---:|
| Full | 7.501 | 9.961 |
| 60 mm | 16.431 | 36.964 |

The four interrupted processes cost 70.857 s in total. The separate enrolled hand, long top and foot-scale trouser probes hit the 155 s limit each. They yielded no tactile verdict. The original quilt grid and a separate four-interval prescribed release from the folded quilt have no retrievable result. The site marks these operations uncertain. No warm measurement or crossing verdict is available for quilt 177357. The [historical M2 folded grip result](ATTENTION_LOD.md#mac-m2-bedding-with-the-actual-bedroom-colliders) of 0.0751 accepted intervals/s at full detail was for sequence 177323 on different code. It cannot stand in for a matched baseline here. The process signals alone do not identify who or what stopped the processes.

The revised paired driver discards the original encoded copy before restoring the durable state. It rereads the private frozen file and verifies every top-level field individually with the same physical codec. Use `ROOM_REPLAY_COLD_PROFILE=1` for resident, heap and external memory by phase. Collection of that profile ends before the native timing window.

A separate instrumented full-resolution candidate replay on the verified same state identified an out-of-memory kill. This Mac's ARM64 Linux VM reported 2,465,084 KiB total memory (2.35 GiB), with 1,022,280 KiB available at the start. The container had no narrower memory limit. The cgroup's `oom_kill` counter went from zero to one, the child exited on SIGKILL at 99.687 s and the native trial count stayed zero. The last completed phase was decoding. The process never reported completion of `body.updateAsync` and release of the temporary checkpoint. The driver stopped before starting the paired control. This diagnoses the instrumented attempt only. The earlier four SIGKILL events did not have memory counters.

| Startup phase | Process RSS MiB | JS heap used MiB | External MiB |
|---|---:|---:|---:|
| Start | 71.4 | 9.2 | 4.2 |
| Rig loaded | 337.3 | 31.7 | 213.4 |
| Portrait installed | 451.4 | 36.5 | 255.0 |
| Encoded checkpoint read | 578.0 | 187.0 | 284.8 |
| Decoded | 758.7 | 171.6 | 307.9 |

These are post-collection snapshots, not peak memory values. External and heap usage overlap resident memory. No change was made to VM memory, running services or saved data. The next run should use native Darwin or a host with sufficient memory to get through the same durable restoration, respecting its topology and exact material checks.

The next comparison needs accepted work under motion with pressure, seams, unresolved work and local geometric errors at matched physical times. Retain the dense default for explicit capture and the existing worn rollout selection until that comparison qualifies the change. Benchmark CUDA only on an already available host using the same material boundary, independent setup and resident device state.
