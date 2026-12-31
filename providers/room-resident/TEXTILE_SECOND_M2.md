# Second textile solver qualification · 27 December 2026

PR [362](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/362), `feature/room-resident-v2`. Source and isolated measurements only. The production renderer, session catalog and resident state were left unchanged.

**The largest repeatable gain in ordinary simulation was in stitched contact.** A 100-step cut consumed 18.7% less CPU and 21.6% less wall time on the M2. Linux wall time fell 16.0%. On the Mac the sewn band used 6.4% less CPU, the moving skirt 9.6% less. Neither folded-quilt throughput nor first wear improved reliably. The saved quilt advanced correctly on the measured intervals but remained very slow. A separate reconstruction kernel saved substantial time and advanced zero material seconds.

## Source and scope

| Reference | Identity |
|---|---|
| Integrated baseline A | `cf0918a28073194963129661afb629d7e2b993fb` |
| Sparse reconstruction | `83c47f8dbc854207c92ae768770e6190550861e0` |
| Measurement preloads | `6d90eafefedd7f43f950bd0414a1b7021f62bf6c` |
| Candidate B including collision changes | `cb767bcefa5447e13d50f425d54249f6b1d9c46f` |
| Operational source X | `eff8448953094e17cfc939e1eb1194807bf2d5d2` |
| Operational candidate Y | X plus only the two runtime paths below, isolated. Kernel `c9059288695626240a26ac946e465e499c58230ccf5a1261901a784308d5beb2` |
| Evidence, extended warmup and endpoint tests | `f14174c4c706a680137d33449555a1ae1fbb125b` |

A already had scheduling and contact work from 92851525, convergence from 87243817, the remote caller and adaptive placement. The earlier operational counterparts were c00f5713 and 9f9e9826. The newer operational closure X has kernel `22a55a71c6671b9b3a5cd7130ddcce06cdad9d92e2b2abafdea66edb48c1cdb0`. Seven kernel paths distinguish it from A, including the assembly manifold and intrinsic contact modules. Y keeps those modules, welds, the changed-primitive construction filter, implicit metric, fresh endpoint logic and fitted solver intact. The branch also gained unrelated adaptive evidence and cognition commits between A and B. Subsequent renderer and scheduling work through 529bd26f left both optimized files unchanged. The timings here apply to the pinned sources above.

**Entire runtime inventory** under `providers/room-resident`, SHA-256.

| Path | B | Y |
|---|---|---|
| `web/textile_contact.js` | `f4b4e18877c9035a7ba40bfa2d8f365ab3e781a1b9b502ec74d28b1e09ac6ad6` | `4bea2f999203bc7540ad15d0d701ac10c5dd3b65f8d28f63789fc4c702e763fd` |
| `web/textile_physics.js` | `201e9c08bdd2f5ad99817e4d095159e053ec2bda6f6374067e72ab0476c3c6b2` | `97e1757cc0afacd4f1c3b94dba74b02e6494e4288056e8860e6960ab0b443f36` |

All other files in this delivery are tests, benchmarks, results or documentation. Use the appropriate complete attested closure on both hosts. The operational two-file changes can be reconstructed with the patch commands below. No release or new rental is implied.

## Recovered work

The M2 report at 2b7af061 and [ordered contact report](TEXTILE_ORDERED_PERFORMANCE.md) at 133c6e50 used different baselines. Their earlier percentages are independent. [The original M2 evidence](benchmarks/results/textile-second-20261227/ordered-recovered.json) was recovered from the previous isolated directory, with both solver file identities checked against 4c13831a and b1470d5c. It contains 22 rows, scans, retry diagnostics and observer results. The original terminal service had 16 unresolved slots. The independent maintenance channel made the retained files and new isolated runs accessible. The prior Mac measurements had actually executed. Both original Pink fits finished eight updates. The 110-second limit caught layered after one output each, longShirt before either output and longSkirt after two versus one. The first observer startup lacked esbuild. Later runs had the dependency, but no sustained playback. No rerun of those historical comparisons was needed.

## What changed

1. A retained pair slot belongs to an ordered primitive pair and a single trial. Only its initial plane, distance and topological exclusions are invariant. For a previously separated pair, evaluate the same four projected displacements directly from current positions and the fixed start. If the closing rate is nonpositive or below the distance to clearance, no staging is needed. Equality, possible closure, a fresh slot, initial touch and uncertainty continue through the original path. Edge frames use scalar local products in the same order, with the fallback normal rebuilt for coincident features. Dense overflow still visits the same tree. No contacts or depth tests are approximated.
2. The inverse restoration solve assembles one ordered block per vertex pair, retaining all nine coefficients, full tangent and contact gradients. Each axis accumulates its own diagonal first and subsequent columns in original insertion order. The three rows share column lookup and vector loads. The symbolic map is rebuilt for each different system and reused across its Krylov iterations. Topology, an omitted degenerate element or a changed active set can alter even a constant-size system. No numerical factor is shared across edits.
3. The existing BVH already amortizes covered lists and refits fixed body geometry by sweep revision. Prior projections can move an endpoint during traversal. A dirty-vertex set from the start of a pass is insufficient for general acceptance. X's existing changed-only rejection stays local to construction. Full acceptance still needs the complete contact set. The preflight uses the actual four current endpoints at the instant of evaluation. No shape, material, mass, convergence, energy or transport parameter changed.

## Timing protocol

[Current raw host measurements](benchmarks/results/textile-second-20261227/hosts.json) and [Linux timing rows](benchmarks/results/textile-second-20261227/paired.jsonl). Node 25.9.0 arm64 on the M2 and 24.24.0 x86-64 on Linux, three 0.180.0. Two alternating pairs per core workload, separate processes per arm. A group called replay runs the skirt, grasp, two sewn layers, quilt on rail, scraps and slide in sequence. Resident memory is the maximum process high-water mark and includes earlier cases in that group. CPU can exceed wall time from runtime threads. Shared M2 loads were high and variable, and independent qualification processes overlapped. These numbers describe the samples. No uniform speedup or statistical confidence is implied.

Wall and CPU columns give mean total solver milliseconds per trajectory. Rate divides accepted simulated seconds by wall seconds. Each complete checked interval earns its duration once across all contacting components. Throws, unchecked or rejected intervals and reconstructions earn zero. Independent observer or publication clocks never earn material time. B latency uses nearest rank across both trajectories, including cold steps. Per-process A and B ranks, first and warm splits, heap, retries and individual intervals are in the raw records. Only six heavy samples contribute to the skirt, rail quilt and layer rows, so both tail ranks equal the maximum. The slide includes deceleration and settled support.

### Mac M2

| Workload | Wall ms A → B | CPU ms A → B | Accepted s/wall s A → B | B p50 / p95 / p99 ms | Peak MiB A → B |
|---|---:|---:|---:|---:|---:|
| Folded twill | 9,056.7 → 9,253.2 | 4,653.3 → 4,671.7 | 0.02944 → 0.02882 | 712.1 / 1286.5 / 1462.2 | 108 → 112 |
| Stitched cut | 34,780.6 → 27,283.1 | 14,008.0 → 11,394.5 | 0.06389 → 0.08145 | 247.0 / 722.6 / 967.8 | 94 → 88 |
| Sewn band | 2,678.8 → 2,470.8 | 1,760.3 → 1,648.3 | 0.38989 → 0.42272 | 32.8 / 153.3 / 481.1 | 88 → 88 |
| Moving skirt | 34,440.8 → 23,132.9 | 10,211.9 → 9,231.3 | 0.00194 → 0.00288 | 7828.1 / 9360.0 / 9360.0 | 178 → 183 |
| Grasp and release | 2,256.9 → 2,363.3 | 1,074.4 → 1,095.4 | 0.88617 → 0.84627 | 16.5 / 99.6 / 258.0 | 178 → 183 |
| Sewn layers | 578.5 → 1,374.6 | 413.0 → 435.0 | 0.11523 → 0.04850 | 410.6 / 835.2 / 835.2 | 178 → 183 |
| Quilt on rail | 188.4 → 255.8 | 128.9 → 133.9 | 0.35390 → 0.26062 | 37.5 / 255.7 / 255.7 | 178 → 183 |
| 32 scraps | 1,912.3 → 1,794.5 | 882.8 → 856.1 | 1.04587 → 1.11450 | 12.6 / 63.5 / 166.0 | 178 → 183 |
| Floor slide | 138.6 → 191.2 | 101.3 → 66.3 | 14.42952 → 10.45796 | 0.4 / 8.4 / 43.6 | 178 → 183 |

### Linux x86-64

| Workload | Wall ms A → B | CPU ms A → B | Accepted s/wall s A → B | B p50 / p95 / p99 ms | Peak MiB A → B |
|---|---:|---:|---:|---:|---:|
| Stitched cut | 15,215.4 → 12,778.0 | 16,002.8 → 13,653.5 | 0.14605 → 0.17391 | 139.2 / 272.3 / 375.4 | 108 → 107 |
| Moving skirt | 8,759.2 → 9,483.1 | 9,755.8 → 10,398.7 | 0.00761 → 0.00703 | 3209.3 / 4099.0 / 4099.0 | 219 → 255 |
| Grasp and release | 966.2 → 948.5 | 1,401.7 → 1,399.6 | 2.06988 → 2.10859 | 10.8 / 22.9 / 39.8 | 219 → 255 |
| Sewn layers | 199.0 → 199.3 | 419.2 → 513.1 | 0.33501 → 0.33453 | 66.6 / 98.2 / 98.2 | 219 → 255 |
| Quilt on rail | 62.0 → 74.5 | 164.0 → 217.4 | 1.07603 → 0.89466 | 21.0 / 40.0 / 40.0 | 219 → 255 |
| 32 scraps | 662.1 → 755.7 | 1,029.0 → 1,134.9 | 3.02073 → 2.64652 | 7.1 / 18.1 / 25.4 | 219 → 255 |
| Floor slide | 38.3 → 58.9 | 67.7 → 136.9 | 52.26245 → 33.97464 | 0.4 / 1.4 / 6.2 | 219 → 255 |
| Sewn band | 1,284.2 → 958.1 | 2,186.6 → 1,772.7 | 0.81333 → 1.09014 | 16.6 / 49.3 / 60.1 | 92 → 91 |
| Folded twill | 4,421.4 → 4,526.7 | 5,058.5 → 5,129.7 | 0.06031 → 0.05891 | 375.7 / 555.4 / 579.4 | 108 → 109 |
| Bedroom drape | 3,498.5 → 3,337.8 | 4,249.5 → 3,912.3 | 0.19056 → 0.19973 | 102.4 / 178.2 / 353.9 | 101 → 103 |
| Pull and release | 2,808.9 → 3,116.7 | 3,724.3 → 3,873.9 | 0.23734 → 0.21390 | 83.8 / 186.0 / 422.3 | 106 → 109 |

### Attribution and adverse results

- In the [49-step instrumented cut](benchmarks/results/textile-second-20261227/profile.jsonl) both sides used 2,522 attempts, 60,936 refits and shell solves, 15,252 link evaluations and 2,048 restores. Staged sweep calls fell from 9,425,572 to 2,722,151. The other 6,703,421 candidates were resolved before scratch staging, including already excluded slots. This is a reduction in full calls, not a reduction in the broad collision problem.
- The same probe measured narrow response plus CCD at 5.708 → 2.216 s, interlayer 4.911 → 1.903 s, self 0.708 → 0.227 s and broad phase plus dispatch (including preflight) 3.229 → 2.195 s. Refit alone cost 194 → 190 ms, shell 1,166 → 1,155 ms and links 57 → 50 ms. These are nested diagnostic clocks. Heap sampling estimated 2.14 → 1.18 GB allocated, including rest arguments and timer objects in the profiler itself. The instrumented peak RSS was 162,476 → 138,900 KiB. No allocation-free claim follows. The primary table uses the much lighter interval observer.
- The [preflight-only comparison](benchmarks/results/textile-second-20261227/trial-only.jsonl) kept the old edge arithmetic. It reduced cut wall time by 14.8% and band time by 29.6% in separate Linux pairs. It did not rescue the folded replay, which took 4.5% longer. Isolated, [additional Linux comparisons](benchmarks/results/textile-second-20261227/isolated.jsonl) reversed the primary skirt, scraps and slide deltas. Separate skirt wall time fell 6.4%, but one pair got slower. Pull took 1.1% longer, folded 10.1% longer. Treat the smaller cases as load and JIT sensitive. Single-sheet motion without a layered trial gets no retained-plane shortcut.
- Grasp discarded 952 held and six free attempts. The shadow refinement predictor would skip 126 winning attempts, 124 after release. The skirt discarded 164, costing 3.225 → 2.860 s in the retry diagnostic. Reusing the last solution or suppressing work checks would change these trajectories.
- [Worker tests](benchmarks/results/textile-second-20261227/workers.jsonl) used 32 strictly separated panels. In B, serial passes bracketing the experiment took 490 and 387 ms. Two workers took 915 ms and four took 949 ms including serialization. Digests matched. The parallel split is not applicable to a coupled contacting set. No worker or placement change was made.

### Physical equivalence

[Independent Linux audit](benchmarks/results/textile-second-20261227/audit.jsonl) matched all 11 result sequences, including accepted decisions, contact nodes, step history, grip/tactile data, and separate ordered swept-response and static endpoint hashes. Primitive identities, material weights, normals and time of impact identify swept responses, including discarded attempts. The static audit freezes both endpoints in disposable owners and rebuilds the hierarchy. Its depth is the remaining local contact correction for sampled cloth and capsules. It does not measure all body interiors. Binding distance includes any slack.

| Replay | Swept responses | Static witnesses across accepted frames | Max static depth mm | Max binding distance mm |
|---|---:|---:|---:|---:|
| Cut | 2,667,625 | 8,648 | 0.520 | 1.061 |
| Band | 88,570 | 240 | 0.015 | 1.232 |
| Folded twill | 175,732 | 18,860 | 0.154 | — |
| Layers | 6,732 | 6,811 | 0.058 | 0.677 |
| Bedroom pull | 56,116 | 549 | 0.891 | — |

The 100-step cut retained mass, one seam, 8,462 substeps, 1,266 retries and 0.001146905 J positive residual. The skirt retained 0.000581662 J. These residuals were observed on both revisions. They remain physical issues. The inverse fold diagnostic is distinct from these advances.

## Sparse and native paths

A deliberate 16-crossing, 578-node fold exercised reconstruction. All directions, preconditioner diagonals, reports and rebuilt endpoints matched within each host pair. The reconstruction cleared the proper crossings and still had a significant energy defect. It earned **zero accepted seconds**. [Linux reconstruction ABBA](benchmarks/results/textile-restoration-linux-20261227.jsonl) is ordered A, sparse-only, sparse-only, A. Both B and the sparse-only commit contain the same physics module.

| Host | Directions per run | Assembly s A → B | Krylov s A → B | Full wall s A → B | Full CPU s A → B |
|---|---:|---:|---:|---:|---:|
| Linux, two pairs | 450 | 10.839 → 3.597 | 4.702 → 2.888 | 22.017 → 13.295 | 24.589 → 15.805 |
| M2, one pair | 458 | 14.792 → 4.390 | 5.606 → 3.772 | 29.699 → 17.480 | 20.351 → 12.392 |

The independent [Accelerate integration](NATIVE_CONTACT_METRIC.md) already supports same-pattern sparse refactors and batched RHS solves. Stationary packing and HTTP were previously measured at 22.1–27.0 ms together with unpacking. Only 26 of 60 measured moving requests shared the immediately reusable form. No extension to unproven active sets or new factorization path was justified.

On this M2, 100 warm scans of the baseline interlayer case gave median JS 0.406 ms, CPU native core 0.309 ms, Metal kernel 0.058 ms and Metal complete boundary 7.931 ms, of which 7.781 ms was wait time. Bounds packing took another 0.023 ms. Candidate Metal medians were 8.107 ms versus JS 0.615 ms for interlayer, and 0.941 ms plus 0.112 ms packing versus JS 0.999 ms for quilt. The native CPU number excludes JS marshalling and dispatch. The separate native tool includes process, load and verification timings. Results preserve ordering but do not establish a production win. Scalar local products retain exact Float64 reductions. No reduced-precision SIMD or GPU path was enabled.

## Actual M2 scene

**Persisted quilt.** The previous private 176480 fixture had been removed. A single read-only capture of the current persisted article at sequence 177025, with 29,328 material bytes, both Float64 samples, refinement 3 and the hash-matched enrolled rig, supplied all four trials. No flat initialization or reconstruction was substituted. All within-pair trajectory digests and energies matched.

| Matched run | Accepted | Setup s | Rollout wall s | CPU s | Accepted s/wall s | Solve p50 / p95 / p99 s |
|---|---:|---:|---:|---:|---:|---:|
| A | 4/4 | 148.079 | 29.171 | 13.575 | 0.003047 | 5.730 / 10.720 / 10.720 |
| B | 4/4 | 273.496 | 67.469 | 16.504 | 0.001317 | 15.159 / 22.739 / 22.739 |
| X | 2/2 | 311.646 | 12.776 | 7.750 | 0.003479 | 5.270 / 7.204 / 7.204 |
| Y | 2/2 | 194.480 | 17.309 | 7.922 | 0.002568 | 8.064 / 8.843 / 8.843 |

A and B each advanced 0.088889 s in 32 substeps, with 449 trial observations and only one publication. Energy rose from 2,488.519 to 2,796.454 J. The recorded accepted residual totaled 501.162 J, peak strain 1.315 and peak support estimate 6,253 N. Solver acceptance does not establish physical convergence. X and Y each advanced 0.044444 s. The measured rollout regression under shared load remains unresolved, including 21.6% more CPU on B and 2.2% more CPU on Y. Neither the old 623 J configuration nor a 30 fps target is qualified by this run.

**Enrolled Pink.** First rig load plus first wear took 4.417 → 7.522 s. Its first material step accounted for 660 → 872 ms wall, 708 → 653 ms CPU. Seven warm steps each side advanced 0.233333 s, with 10.484 → 10.591 s wall and 6.921 → 6.663 s CPU. The warm p50 / p95 / p99 in ms changed from 1,351 / 2,991 / 2,991 to 1,653 / 2,838 / 2,838. Rates were 0.02226 → 0.02203. Peak RSS was 560,496 → 418,144 KiB.

In the separate placement profile, building two groups took 185 → 167 ms, size fitting under 0.2 ms, 4,342 initial skin calls within 46 → 207 ms of projection, and 6,666 more occupancy calls within 488 → 737 ms settling. Pre-relaxation energy was 12,366 J and post-relaxation energy 12,198 J. The independent posed audit found 45 + 1,533 body crossings before the first solve and 60 + 1,580 afterward, with 349 → 391 cloth crossings on **both** builds. Two audited updates matched 5,805 self, 44 interlayer and 750 capsule responses, plus 660 fresh static witnesses. Peak static depth was 5.857 mm. The maximum 257.67 mm separation is a raw binding distance across garment constraints, without slack normalization. This workload cannot certify a physically correct first wear.

**Longer setups.** Both versions exceeded 110 s on each of the other three fits. Layered and longShirt had no verified update, with matching progress recorded through at least 64 and 32 trials respectively. LongSkirt completed first wear in 32.270 → 33.237 s with 51 substeps, then reached the 256th recorded trial of the second interval on both versions. Power-of-two progress samples are lower bounds. The timeouts show unfinished solves. They do not establish physical rejection.

**Viewport.** Neither standard 72 s warmup produced a receiver sample. A diagnostic with a longer wait but the old subscription was inconclusive. The corrected candidate probe kept its isolated subscription active through a 240 s warmup with the original five-draw gate. It recorded one 159.223 s simulation update, one 720 × 1280 camera upload, 51 observer samples, zero observer poses and zero draws. The receiving browser never launched. The stall precedes receiver playback. Sustained fps remains unmeasured. The standard runs used the pinned renderers with the matching numerical sources. No live session or independent renderer repair was changed.

## Existing rented CPU

A neutral folded grip and release on the already running host used the guarded Node worker with X and Y independently attested. The test selected the complete neutral set and required remote acceptance for measurement. It excluded initialization from the six-frame transport clock. The normal policy and exact local fallback are unchanged. The installer checked the trusted baseline. Both the private Mac directory and the isolated candidate bundle were removed and their absence verified. No new rental, GPU work or live deployment was performed.

| Six consecutive frames | X | Y |
|---|---:|---:|
| Accepted s | 0.133333 | 0.133333 |
| Stage / initialize s | 9.236 / 16.511 | 21.612 / 11.149 |
| Worker compute ms | 2,845.9 | 2,546.3 |
| Frame wall including communication and adoption ms | 10,858.8 | 11,798.4 |
| Frame p50 / p95 / p99 ms | 1,911 / 1,961 / 1,961 | 1,821 / 2,669 / 2,669 |
| Accepted s per frame wall s | 0.01228 | 0.01130 |

State, physical report and sensory hashes matched on all six commits. Outbound traffic was 6,254 bytes per run and return traffic 559,355 → 559,348 bytes. Worker elapsed compute fell 10.5%, while frame wall rose 8.7%. Remote process CPU and RSS are unavailable from the existing frame contract. The channel is expensive relative to compute for this fixture. The evidence does not support forcing remote placement or changing the adaptive routing. The [handoff evidence](benchmarks/results/textile-adaptive-placement-20261227.json) covers the placement worker's cold and warm transitions.

## Verification and reproduction

The [summary program](benchmarks/textile_qualification.py) verifies the recorded acceptance sequences, endpoint and sweep hashes, reconstruction directions and remote receipts. The [raw results](benchmarks/results/textile-second-20261227) include individual intervals. The matched hardware commands and exit statuses are in `hosts.json`. Private rig and state data are excluded. Use Node 24.24.0 or 25.9.0 and the checked-in lock.

```bash
# From the repository root at this report commit
set -eu
P=providers/room-resident
a=cf0918a28073194963129661afb629d7e2b993fb
b=cb767bcefa5447e13d50f425d54249f6b1d9c46f
x=eff8448953094e17cfc939e1eb1194807bf2d5d2
work=$(mktemp -d)
python3 "$P/benchmarks/textile_qualification.py"
for arm in a b x y; do
  case "$arm" in a) rev=$a ;; b) rev=$b ;; *) rev=$x ;; esac
  mkdir "$work/$arm"
  git archive "$rev:$P" | tar xf - -C "$work/$arm"
  (cd "$work/$arm" && npm ci)
  cp "$P"/benchmarks/{textile_compare.py,textile_profile.mjs,textile_measure.mjs,textile_restoration.mjs,live_observer.py} "$work/$arm/benchmarks/"
  cp "$P"/tests/{textile-global-step,textile-coherence}.test.mjs "$work/$arm/tests/"
done
git diff "$a" "$b" -- "$P/web/textile_contact.js" "$P/web/textile_physics.js" > "$work/kernel.patch"
(cd "$work/y" && git apply -p3 "$work/kernel.patch")
cd "$work/b"
node benchmarks/textile_differential.mjs ../a
node benchmarks/textile_sweep_differential.mjs ../a
python3 benchmarks/textile_compare.py ../a . ../paired.jsonl --measure --rounds 2 --only cut replay band folded bed pull
python3 benchmarks/textile_compare.py ../a . ../audit.jsonl --witnesses --rounds 1 --only replay cut band folded bed pull
python3 benchmarks/textile_compare.py ../a . ../profile.jsonl --rounds 1 --only allocation retry
python3 benchmarks/textile_compare.py ../a . ../isolated.jsonl --rounds 2 --measure --only loose skirt pull folded
for dir in ../a .; do (cd "$dir" && node benchmarks/textile_workers.mjs); done
node --test --test-concurrency=1 tests/textile-*.test.mjs tests/textiles.test.mjs tests/unified-quilt.test.mjs \
  tests/{wardrobe-textiles,native-fitted-lower,paired-branch-contact,compute-contact,native-contact-client,garment-contact,lower-ring-contact}.test.mjs
PYTHONPATH=.:tests python3 -m unittest test_native_contact_sparse test_textile_adaptive test_textile_session \
  test_textile_session_endpoint test_textile_materials test_textiles test_unified_quilt test_quilt_clock test_observation_transport
```

For the restoration-only ABBA comparison, extract 83c47f8d to another provider and call `node benchmarks/textile_restoration.mjs "$dir"` with A, that provider twice and A again. For the preflight-only run, use B with the old `closestEdge`, original zero-normal fallback and original four uncached edge dot products from A. The only retained contact diff is the addition starting at the comment before `function projected` and the `pairs` changes. Run the measurement command for `folded skirt cut band` in that order.

On the M2, use the matching isolated enrollment, `PORTRAIT_PACK`, `TEXTILE_TIMING=1` and `PYTHONPATH=.:tests`. Follow the commands in `hosts.json → metadata.commands`. Keep the same private snapshot through the comparison. Run the physical replay with five fixed opportunities for A/B and three for X/Y. Run setup, surface audit, witness observation and timing separately. The optional observer diagnostic is `python3.11 benchmarks/live_observer.py --warmup-seconds 240 --seconds 45 --snapshot ../private.json`. Dispose of private inputs after testing. The [remote fixture driver](benchmarks/textile_remote_qualification.py) documents the exact catalog, temporary roots and cleanup requirements. It is specific to this measured kernel pair.

**Test outcomes.** The PR suite passed 160 JavaScript tests with nine environment skips. Both source families matched 480 differential sweeps, 36 moving surface calls including 3,177 contacts and 32 mixed calls. The operational side initially failed one assertion on both X and Y. Its line search discovered six rows across two failed probes, then found a clear 2.5 mm endpoint with no active rows. The old test required a retained row. The revised test independently observes infeasible moving samples, verifies the returned positions and enforces a final static zero-travel evaluation for the relinearizing solver. The branch path still has to retain and react to an actual constraint. The operational subset then passed 31/31.

Linux Python passed 35 of 39, with three Accelerate skips and one environment failure also reproduced on A. The sandbox denied AF_UNIX socket creation with EPERM, so the observation fallback used TCP. The M2 ran the same IPC test plus all four native sparse checks successfully, 5/5. No upstream test dependency or transport behavior was altered.
