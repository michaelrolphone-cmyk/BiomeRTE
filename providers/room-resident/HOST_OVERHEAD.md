# Host costs in the enrolled physical solver

PR [#362](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/362) · 28 December 2026 · binary64 · isolated trials

The **full M2 coordinator trial fell from 48.551 s to 14.233 s** across two pulls and release. Its two warm updates averaged 13.275 s before and 1.798 s after the changes.

In the separately timed worker, the two warm loaded M2 updates averaged **4.175 s → 1.410 s** including input preparation, the physical proposal, independent packet checks and settlement (66.2% less time). The worker’s complete three-frame run took **15.999 s → 9.435 s**. Each accepted frame advances 1/240 s. Interactive rates remain out of reach.

The test uses the five original SHA-256 pinned packets in [CAPSULE_CCD_QUALIFICATION.md](CAPSULE_CCD_QUALIFICATION.md). Cases 0 and 1 have distinct material charts. Cases 2–4 share a chart and form one trajectory. Each row is a single observation. The warm sample covers the two later updates of that trajectory. The benchmark does not reset the clock or repeat the same contact as a new accepted movement.

## M2 whole-process timing

All times in this table are seconds. Wall time includes fresh native and Node processes, private file decode, hashing, initialization, proposals, verification, commit or explicit rejection, and teardown. Proposal time covers only the worker dispatcher. For chained rows, the proposal column sums all three attempts. The measured packet verification compares frozen physical reference results. It is separate from the live renderer’s geometric endpoint callback.

| Workload | Old proposal | New proposal | Old wall | New wall | Wall reduction |
|---|---:|---:|---:|---:|---:|
| Standing 0 | 3.962 | 1.799 | 6.489 | 5.246 | 19.2% |
| Standing 1 | 4.575 | 1.916 | 6.798 | 4.197 | 38.3% |
| Pull 1 | 4.082 | 1.853 | 5.819 | 4.630 | 20.4% |
| Pull 2 | 4.292 | 2.037 | 6.439 | 4.373 | 32.1% |
| Release | 4.370 | 2.948 | 6.123 | 4.862 | 20.6% |
| Persistent pull → pull → release | 12.266 | 5.289 | 15.999 | 9.435 | 41.0% |
| Reject twice → commit standing 1 | 14.958 | 5.525 | 18.367 | 9.065 | 50.6% |

## Separating the host changes

The reference uses 02e27e0 with the common measurement entry point. Its solver includes the capsule work following 4b156808. The first three optimization stages below keep that collision implementation fixed. The integrated build includes the parallel contact and diagnostic changes up to 33cdca2. The results file records individual observations and identity comparisons.

| Build | Cold 0 wall (s) | Cold 1 wall (s) | Loaded run (s) | Mean warm update (s) | Reject run (s) |
|---|---:|---:|---:|---:|---:|
| Reference | 6.489 | 6.798 | 15.999 | 4.175 | 18.367 |
| Persistent buffers and parent inputs | 5.322 | 5.579 | 10.252 | 1.657 | 8.395 |
| Also defer CPU hierarchy | 3.429 | 3.664 | 7.181 | 1.441 | 6.366 |
| Also reuse seed bytes | 4.918 | 4.688 | 10.953 | 1.391 | 7.356 |
| Integrated 9a3dac6 | 5.246 | 4.197 | 9.435 | 1.410 | 9.065 |

1. The client sends a complete first chart. Later requests can inherit exactly equal body positions, previous pose, primitive order and dense material history. Equality preserves signed zero. Parent identity follows a committed sequence and state hash. A rejected attempt may have reusable scratch storage, but can never become the reference for a later request.
2. The worker validates primitive order and topology and stages the packed order for the existing solver. A CPU query materializes the checked tree on demand. This removed a duplicate reconstruction that took 1,015 ms on the first loaded proposal in the initial optimized build. No capsule or pair projection algorithm was changed by this task.
3. The native worker keeps typed staging and readback capacity, shares the unchanged skin and swaps ownership of compatible buffers. It still supplies provisional contacts and fine history to the validating consumer. A failed endpoint reverts to the accepted checkpoint. Any later rebase is counted.
4. A colocated coordinator can request local-splice-v1. Both sides hold the approved checkpoint, so a candidate can reference its exact quoted seed by offset and length and send only the other bytes. The coordinator verifies base identity, bounds, size, encoding and reconstructed SHA-256. The first local candidate sends one literal. Older workers still have both their XOR delta and full checkpoint checked. WAN batch formats are unchanged.

## Qualification and custody

Each M2 build was checked against the same reference across five cold calls, three successive updates, two deliberately refused candidates and one committed replay. All 11 state and sensory hashes match in each M2 dispatcher comparison. The sensory digest covers the complete readings, handle and seam receipts. The tests also check positions, previous positions, material history, dense history, exact contact-node sets, forces, slip, work, substep count and accepted duration. Failed proposals advance no accepted time. Replay must reproduce the same state and sensory digests. All completed benchmark intervals require one full numerical interval and zero faults or fallback.

The deliberate refusal exercises local rollback after numerical success. It does not count an integrator failure as physical success. A separate native callback test covers signed and unsigned surfaces, dense history, stale acknowledgements, exact rollback and retry. The JS test exercises the actual endpoint exception path and compares negotiated and legacy checkpoint bytes side by side.

## M2 time by stage

Each column of the first table sums to the update within rounding. Input preparation counts wire encoding for the benchmark. The separate offline fixture topology comparison, packet decode, session startup and teardown appear only in process totals. Each stage excludes instrumented children. The worker SHA row includes the commit check. The residual includes timer boundaries and dispatch overhead.

| Stage (ms) | Cold 0 | Cold 1 | Pull 1 | Pull 2 | Release | Retry |
|---|---:|---:|---:|---:|---:|---:|
| Input preparation | 40.52 | 27.09 | 18.50 | 11.23 | 24.65 | 0.00 |
| Parse and colliders | 11.11 | 14.03 | 12.45 | 0.11 | 0.42 | 23.00 |
| Order and orientation | 152.84 | 105.84 | 353.46 | 0.00 | 0.00 | 0.00 |
| Pose and fine staging | 18.63 | 14.01 | 47.27 | 3.61 | 4.83 | 10.14 |
| Physical solver incl. native call | 1518.47 | 1569.38 | 2634.26 | 910.31 | 915.75 | 1446.21 |
| Material and snapshot | 2.70 | 8.36 | 6.06 | 2.73 | 3.99 | 3.66 |
| Canonical bytes | 55.95 | 125.58 | 88.60 | 51.78 | 164.93 | 95.10 |
| SHA-256 | 27.86 | 44.24 | 22.45 | 19.75 | 32.90 | 29.70 |
| Checkpoint and delta | 4.17 | 8.56 | 2.61 | 1.49 | 3.02 | 3.03 |
| Other proposal work | 20.06 | 53.98 | 18.28 | 19.30 | 15.09 | 28.80 |
| Commit or rollback | 175.22 | 20.18 | 10.46 | 12.42 | 237.92 | 582.61 |
| Uninstrumented residual | 0.08 | 0.10 | 0.04 | 0.03 | 0.03 | 0.04 |
| Independent packet verification | 168.14 | 539.73 | 161.66 | 92.52 | 291.04 | 207.85 |
| **Total update** | 2195.76 | 2531.07 | 3376.09 | 1125.28 | 1694.57 | 2430.14 |

The next table expands the numerical path. The JS boundary includes native execution. Pipe reads can wait for the solver. Native timers measure a different process and can overlap JS staging and pipe activity. Do not add them to the update table. Native exclusive time subtracts nested timed scopes. Native exchanges also include diagnostic counters when enabled.

| Stage (ms) | Cold 0 | Cold 1 | Pull 1 | Pull 2 | Release | Retry |
|---|---:|---:|---:|---:|---:|---:|
| JS boundary, inclusive | 1437.89 | 1422.67 | 2066.78 | 835.57 | 792.96 | 1224.41 |
| JS pipe writes | 404.72 | 56.70 | 108.70 | 0.27 | 0.68 | 11.08 |
| JS pipe reads incl. wait | 510.29 | 921.04 | 1203.85 | 811.49 | 741.00 | 1027.55 |
| Startup and control | 0.99 | 0.73 | 0.76 | 0.39 | 0.85 | 1.36 |
| Read and parse | 472.09 | 170.10 | 254.99 | 0.51 | 1.12 | 3.72 |
| Setup and preparation | 92.56 | 10.02 | 13.29 | 0.10 | 0.12 | 0.10 |
| Allocate | 1.95 | 0.32 | 0.41 | 0.00 | 0.03 | 0.00 |
| Upload, download, copy | 30.99 | 14.08 | 64.73 | 1.71 | 2.33 | 12.49 |
| Numerical solve | 492.81 | 878.89 | 1119.80 | 797.80 | 731.05 | 998.97 |
| Output | 3.39 | 5.64 | 41.69 | 1.78 | 3.32 | 29.13 |

### Memory and transfers

Values are bytes except the allocation count. JS-to-native pipe traffic is distinct from transfers to a discrete GPU. Native counts track instrumented solver storage, excluding general allocator and JS runtime allocations. RSS is a process sample. Warm zero topology uploads still allow changed numerical state and required candidate readback.

| Measure | Cold 0 | Cold 1 | Pull 1 | Pull 2 | Release | Retry |
|---|---:|---:|---:|---:|---:|---:|
| Input text | 10,604,864 | 9,548,096 | 9,523,074 | 2,022 | 1,501 | 9,548,096 |
| JS → native | 54,617,940 | 58,921,736 | 58,904,296 | 217,308 | 216,828 | 2,012,140 |
| Native → JS | 2,247,288 | 2,563,180 | 2,413,716 | 2,415,268 | 2,417,676 | 2,563,052 |
| New native allocations | 153 | 140 | 141 | 1 | 3 | 0 |
| Allocated | 186,139,652 | 249,539,820 | 249,429,836 | 1,856 | 65,728 | 0 |
| Peak live native | 186,139,652 | 249,539,820 | 249,429,836 | 249,431,516 | 249,432,988 | 249,539,820 |
| Ownership swaps | 5,769,072 | 5,885,424 | 5,885,424 | 5,885,424 | 5,885,424 | 5,885,424 |
| Canonical checkpoint | 14,432,207 | 14,649,718 | 14,598,639 | 14,599,212 | 14,599,507 | 14,649,718 |
| Seed bytes reused | 0 | 0 | 0 | 9,523,238 | 9,523,238 | 0 |
| Base64 literal | 19,242,944 | 19,532,960 | 19,464,852 | 6,767,968 | 6,768,360 | 19,532,960 |
| Node RSS | 767,492,096 | 709,476,352 | 723,910,656 | 1,007,812,608 | 832,749,568 | 668,385,280 |

## RTX 2080 Ti

The [archived RTX measurements](benchmarks/results/cuda-full-enrolled-20261228.json) at 4b156808 show unprofiled proposal times of 9.689 and 13.411 s and full guarded wall times of 16.343 and 19.142 s. The later capsule implementation measured 9.608 and 10.519 s per proposal and 16.217 and 16.993 s guarded. These are historical measurements. The 4.976 and 8.745 s JS/native boundaries include the device kernels. The 2.075 and 4.484 s of kernel time cannot be added to the native-call duration or subtracted from an unrelated unprofiled trial.

## Python coordinator and child processes

The same two pulls and release also ran through Coordinator.propose_local, the actual CLI worker and a persistent native child. This separately includes Python wire encoding, pipe transport, candidate reconstruction, digest checking, independent verification and commit. Aggregate wall time fell by 70.7%. Mean warm update time fell from 13.275 s to 1.798 s, an 86.5% reduction. Initial session setup increased by 0.498 s. State and sensory hashes agree within this matched pair. Python and JS serialize the seed differently, so the dispatcher and coordinator controls have separate reference hashes.

| Process stage | Reference (s) | Integrated (s) |
|---|---:|---:|
| Private load and chart check | 5.815 | 4.446 |
| Session and native startup | 2.456 | 2.954 |
| Pull 1 | 13.338 | 3.136 |
| Pull 2 | 12.628 | 2.069 |
| Release | 13.923 | 1.526 |
| Full process control | 48.551 | 14.233 |

| Frame | Encode (ms) | Worker and pipe (ms) | Coordinator checks (ms) | Ref. reply (B) | New reply (B) |
|---|---:|---:|---:|---:|---:|
| 2 | 152.81 | 2568.13 | 100.56 | 31029379 | 19726752 |
| 3 | 0.09 | 1468.29 | 194.46 | 34139861 | 7030242 |
| 4 | 0.05 | 1156.23 | 135.59 | 34131544 | 7030726 |

The worker and pipe column includes the solve. Request bytes including the commit fell from 9,524,140 and 9,523,571 to 2,963 and 2,394 on the two warm updates. Maximum independent position and previous-position error was 6.78 × 10⁻²¹ m. The maximum force and work errors were 2.17 × 10⁻¹⁹ N and 4.24 × 10⁻²² J. Handle force, slip and material histories matched exactly. Reply bytes are measured on the Node-to-Python pipe and include the commit acknowledgement. The independently verified full checkpoint is still supplied to the renderer when needed. These totals do not include the renderer or any WAN hop.

## Independent endpoint timing

This separate isolated run uses the enrolled renderer state and matching local model with the portable native solver. It measures the actual outfit endpoint including material, contact, strain and dense-geometry checks. It has its own start state and is not part of the frozen packet speedup calculation. This renderer snapshot has 42,096 physical faces. The two pulls established three native handles each and the release retained none. Both the endpoint and dense audits recorded zero body, self and interarticle triangle crossings on all three loaded and release frames. No portrait or state is exported.

| Phase | Index | Accepted | Endpoint (ms) | Solve incl. endpoint (ms) |
|---|---:|---:|---:|---:|
| standing | 0 | True | 494.11 | 11191.12 |
| standing | 1 | True | 684.15 | 2457.79 |
| loaded | 0 | True | 431.12 | 2244.49 |
| loaded | 1 | True | 516.18 | 2866.52 |
| released | 2 | True | 391.47 | 1899.3 |

## Reproduce and integrate

The [runtime inventory](benchmarks/results/host-overhead-runtime-20261228.json) gives the 14 changed runtime files with exact SHA-256 values at 9a3dac6, plus the qualification file hashes accompanying this report. The [numeric results](benchmarks/results/host-overhead-20261228.json) contain the individual trial durations, packet digests, parity errors, allocations, stage counts and bytes. No private geometry is included.

1. Use the existing PR branch containing a77c00f, 11b0586 and 9a3dac6 and their ancestors. Preserve the intervening kernel and placement commits. Apply the complete provider bundle from the chosen revision with its locked dependencies, including the CUDA headers and both Metal headers. Use the [whole-host deployment instructions](EXECUTION_DEPLOYMENT.md) and regenerate that deployment manifest for the selected source tree. The changed-file list alone cannot form a release. Compare hashes before rebuilding. If a later commit changes any of these files, qualify the resulting combination separately.
2. From the provider directory, place the five authorized physical packet copies in the private qualification directory using the recorded names. Keep the source, CPU and GPU arms on the same packet hashes. Keep the portrait and room data on the owner host. With the pinned Node installation, run the following in a disposable source copy.

```sh
export PYTHONPATH=.:tests
python3 -B -m unittest test_textile_host_buffers test_textile_session test_textile_batch test_textile_gpu_guard test_device_interval_guard
node --test tests/textile-local-references.test.mjs tests/variational-session.test.mjs
python3 -B benchmarks/device-local-callback.py --device portable
python3 -B benchmarks/device_host_profile.py
c++ -O3 -std=c++17 -ffp-contract=off native/textile_gpu/solver.cpp -o "${TMPDIR:-/tmp}/host-portable"
python3 -B benchmarks/device_host_channel.py "${TMPDIR:-/tmp}/host-portable"
```

3. On an eligible existing NVIDIA host, follow the [guarded replay procedure](DEVICE_CONTACT_REPLAY.md) with the full updated source manifest including `benchmarks/device-host-packet.mjs` and the five SHA-verified inputs. Use `fixture=enrolled-packet`, `host_trial=true`, cases 0–4 separately, then case 2 with `chain=true` and case 1 with `replay=true`. For NVIDIA use the primary-inference guard at b1b431a or its successor and retain all admission, preemption, process, driver and memory checks. Repeat with profiling enabled to separate native and device costs. Keep the matching helper and JS reader together. Native opcode 290 is opt-in and requires both peers. Existing production launches do not request counters. Recheck memory, lease, preemption and primary reservations for each job.
4. Rebuild the provider manifest, kernel identity, binary digest, qualification and release catalog together. An older digest cannot qualify a new executable. Keep the coordinator, renderer and authoritative worker together on one host. Do not send dependent proposals across the WAN. Replay the last verified snapshot on CPU on failed admission, stale identity or numerical failure, retaining endpoint rejection semantics. Leave automatic selection governed by the existing whole-host admission and paired workload checks. No live catalog or production placement was switched here.

## Test coverage

The exact runtime at 9a3dac6 passed the 38 Python and 36 JavaScript focused checks. Portable signed, unsigned and dense callbacks passed. NVCC 13.0.88 compiled the integrated SM75 translation unit with `-O3 --fmad=false`. The object SHA-256 is `3256d05cac16c8be8d5c52fd0f76e47045bdec6bede56965732ffa0454985512`. Nine additional demand and interval checks passed at b1b431a. The larger native suite at 0879403 passed 72 checks with the Darwin Metal hardware test skipped. The broader Node suite passed 132 of 136 tests. The same four failures were reproduced on the earlier baseline, covering stale refinement, gravity and free fall, machine feed and split grips. The separate mobile browser check could not start because the workspace has a Chromium launcher without its binary. The guard tests that failed under parallel resource pressure passed in the isolated runs.
