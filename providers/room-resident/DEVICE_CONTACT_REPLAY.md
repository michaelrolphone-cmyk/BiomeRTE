# Matched full physical updates

Run from `providers/room-resident` in disposable copies of PR #362. Keep the Mac CPU authoritative and use only a currently admitted existing CUDA lease. No catalog installation, production activation or renderer change is needed. The historical reference solver at `708b0c7fd3f9a05b933c86b11421bb7e10e75f04` includes the profiling and capsule changes at `4b156808` and `9105fe9f`. Keep the exact baseline and candidate commits, compiler version and flags alongside the results.

## Inputs

Use the same six private packets for every arm. If an existing qualification capture is available, reuse its recorded digests. Keep any recapture separate from historical results. On the owner host, with the original saved state and portrait paths already in `STATE_PATH` and `PORTRAIT_PACK`, the existing CPU-authoritative captures run as follows in a fresh copy with the locked Node dependencies installed.

```sh
umask 077
export BENCH_CAPTURE_DIR="$PWD/benchmarks/qualified-private"
export PROBE_ADDRESS="$BENCH_CAPTURE_DIR/probe-address.json"
node benchmarks/device-local-enrolled.mjs
node benchmarks/device-enrolled-loaded-packet-capture.mjs
```

| Receipt file | Guard fixture | Case | Input beneath benchmarks/qualified-private |
|---|---|---|---|
| 0.json and 1.json | enrolled-packet | 0 and 1 | physical-frame-0.json and physical-frame-1.json, standing |
| 2.json and 3.json | enrolled-packet | 2 and 3 | physical-frame-2.json and physical-frame-3.json, opposed fingertip pulls |
| 4.json | enrolled-packet | 4 | physical-frame-4.json, release |
| quilt.json | quilt | 0 | folded-quilt.json, persisted state with frozen colliders |

For the last row use the original physical-only `QUILT_SNAPSHOT` schema with `quilt.seq`, `quilt.positions`, `quilt.previous`, `quilt.dynamics` in f64le-v1 format, `quilt.armGeometry` and `objects`. Use the exact saved dynamics and original room catalog. The fixture exercises the stored cloth and its frozen catalog/arm collision shapes. Omitting case 0 selects the original authored control and cannot qualify the folded workload. Keep portrait data, scene state, probe addresses, packets and raw receipts private. Only place the authorized numerical packet in each isolated CUDA trial.

## Execution

Use identical benchmark scripts across all arms. Run the portable C++17 CPU helper against the physical packets in the owner copy. The launcher compiles with `-O3 -ffp-contract=off` and starts a fresh inherited-descriptor session per case. Record the CPU host separately if it differs from the CUDA host.

```sh
python3 -B benchmarks/device_contact_compare.py cpu "$RESULTS/cpu"
```

For the CUDA baseline, compile the unmodified reference native sources. For the candidate, compile the integrated native sources. Use the same compiler, target and options for both. The equivalent retained RTX 2080 Ti build command in each isolated source copy is

```sh
nvcc -arch=sm_75 -O3 --fmad=false -std=c++17 -x cu native/textile_gpu/solver.cpp -o solver
```

Use the existing owner admission and installation procedure for each guarded trial. The executable must be installed at `gpu/<sha256>` within that trial root. Use the same comparison fixtures, compatible profile reader, guard and dependency versions for both arms. Preserve both manifests, including any new pinned headers required by the guard even when the baseline translation unit has no references to them. Record the precise native files actually used to build each binary.

Use one fresh operation and owner configuration per case and arm. Set `fixture` and integer `case` from the table, `profile=true`, `trace=false`, the binary `sha256` and `files` digests of the staged source closure and exact private packet. Preserve the current primary PID receipts, device identity, release hashes, all memory and CPU reserves, lease epoch and deadline. The guard samples utilization and process memory while the helper runs. A refused admission, preemption or missing packet leaves that case unmeasured. Never substitute the authored control.

```sh
PYTHONPATH=. python3 -B benchmarks/device_interval_guard.py < "$OWNER_CONFIG" > "$RESULTS/$ARM/$RECEIPT"
```

Here `ARM` is `baseline` or `candidate`, and `RECEIPT` is the filename from the table. Use separate private directories prepared for each repeat. Alternate CUDA arm order across repeats to check for load and clock bias.

```sh
python3 -B benchmarks/device_contact_compare.py compare \
  "$RESULTS/cpu" "$RESULTS/baseline" "$RESULTS/candidate" > "$RESULTS/comparison.json"
```

The default comparison requires all six cases. Both commands accept an explicit subset such as `--cases 2 3 4` for a partial report. Preserve any failures alongside successful comparisons. The utility checks matching hardware and driver for CUDA, fixture and input identities, completion and fallback counts, and exact state and sensory hashes between CUDA arms. Independent state and history tolerances for enrolled CPU agreement are 1e-12, force tolerance is 1e-10 N, slip tolerance is 1e-12 m and work tolerance is 1e-12 J. The original contact node and accepted timestep gates still apply. Any changed numerical method needs additional independent qualification if the exact CUDA checks fail.

## Timing

For enrolled workloads, `wallMs` measures the complete initialized numerical proposal through the worker, including its local transport, checkpoint creation and candidate processing. `updateMs` adds independent receipt verification and commit. Decode, asset serialization and session initialization are separate. For the quilt, both times cover the full sheet step and retries. The separate JavaScript control is inside the quilt process time. A verified rejected quilt attempt receives zero accepted time and no speedup credit.

`nodeWallMs` includes process startup. `trialWallMs` includes the CUDA guard. The interval event counter is `kernelMs` and individual event categories in `phases` are nested and inclusive. Do not sum those categories. `boundaryMs` includes native work. The cooperative descent cycle counts sample one thread. Peak utilization in percent is a device sample, not continuous per-process attribution. Helper VRAM and host RSS peaks are in bytes. Compare like-for-like profiled arms and identify any separate timing runs with profiling disabled. These results cover physical updates and exclude WAN and viewport time.

## PR 362 source and integration

The CUDA changes are in `c1a67c5b6b1a2092091ad8bbf43246f9407a673f` and `b5327ac25d578625120146ff0b6c96c22ed27838`. The instrumented build at `33cdca2d6b5121bf092d76a9f0f27156cc019571` includes the later host changes through `11b058696bfa49f9edd995578c57673e1d627b2f`. The native parent for a matched comparison is `946ca63a86dc6e1e8a7cf7e7b7bcdabc2c5890e8`. This includes the contemporary host implementation, the profiled solver and the capsule changes. For the baseline trial, start from the candidate benchmark tree, overlay the tracked parent files under `native/textile_gpu/` and compile that translation unit. The unused new headers can stay for manifest verification. Use an independent pristine candidate tree for the other arm. Check both builds against their respective git blobs.

Use the normal variational-v2 local device interface. Keep the original precision flags, dependency lock, budget, primary protection and checkpoint protocol. Include the new header files in source and build manifests. The profile decoder supports the older 24 phase records and adds eight nested scopes for the candidate. Use the decoder at 33cdca2 or later with the instrumented build.

The optional profile's `contactSchedule` reports self, cross and skin separately. `workspaceSweeps` counts graph launches, including empty passes. `candidateRows` counts compacted rows admitted for projection, before narrow rejection. `windows` counts nonempty workspace chunks. `serialSweeps` counts direct or unrepresentable exact paths. Check these values before crediting any acceleration. A zero count for a contact class supplies no timing evidence for that class. `orderedDecisions.start` and `.trial` count cooperative descent decisions requiring the original order. Older builds omit these fields. Existing production placement, capsule CCD, host serialization and Mac CPU selection are unchanged. Leave production activation pending matched, guarded acceptance and wall-time results.

## Device audit

| Stage | Parallel work and reuse | Remaining dependencies |
|---|---|---|
| Swept bounds and BVH | Point bounds and per-depth refits use parallel rows. Immutable skin uses the existing geometry cache. Branch bounds and stable merge ranks use device workers. | Parents follow children. Branch levels and merges remain ordered. Deferred initial ordering can require a host exchange. |
| Self and interarticle broad phase | One frozen BVH query per worker. Short queries reuse their ordered leaves. Tile scans use 64-bit totals, then scatter directly to compact input order. Cross sweeps borrow a nonoverlapping owner receipt buffer. | A single query follows its stackless tree order. The self no-impact proof can repeat a proximity evaluation when an earlier projection could change a pair. Later windows may revisit long queries. |
| Contact ordering | Each mutable vertex has an increasing incidence list. Atomic minimum insertion displaced toward larger keys gives the same predecessor independent of issue order. Each incidence releases a countdown once. | A shared vertex serializes its writers and readers. Grid barriers separate ready queues. A lane continues through one newly ready successor before returning extra ready successors to the queue. |
| Skin | Tile counts remember the first hit. Contiguous pairs with identical cloth addresses form runs. Reverse-direction triangles retain individual dependencies. Warp lanes evaluate signed winding angles concurrently and consume them in authored order. | CCD iterations and each run use current projected positions. The ordered signed sum prevents sign drift near an inside test. |
| Capacity | Full windows complete in original order, retaining frozen boxes, current coordinates, first-touch ranks and running physical sums across boundaries. | Missing workspace or unrepresentable index ranges select the original ordered device path. Unsupported cooperative launch uses one block for contact graphs. No candidate truncation. |
| Contact output | Parallel masks, first-touch minima, rank scans, maxima, integer totals and nonzero receipt compaction. Outer hit assembly retains owner and root order. | Only surviving floating-point terms feed the ordered impulse and work sums. Cross-clock convergence and outer work per owner and finish are scalar decisions. |
| Constitutive step | Existing parallel face, hinge and node passes feed block reductions of signed and absolute terms. Dead gradient slots store partials. Conservative bounds enclose the original binary64 Armijo comparison. | Overlapping bounds, nonfinite terms and uncertain slope signs execute the original ordered evaluation. Final physical energy always uses the original left fold within four concurrent families. |
| Constraints | Independent attachments share a warp within planned 32-row tiles. Driven work, potential, floor, envelopes, occupancy and fine binding checks distribute row evaluation. Wide quilt face and hinge levels use a resident cooperative grid. | Tiles and conflict levels execute in order. Thin levels use one block. Immutable quilt level construction stays at setup. If the plan cannot fit, the exact ordered sweep remains. |
| Synchronization | Graph counts, frontiers, projections and reductions remain on device between sweeps. Capacity is set at setup using launch occupancy and the admitted buffer budget. | Initial uploads, downloads, interval events, physical acceptance, material validity checks, checkpoints and result reads still require ordering or waits. Diagnostic tracing forces launch waits. Keep it disabled for timing. |

## Historical RTX measurements

These are the existing post-capsule receipts from [cuda-full-enrolled-20261228.json](benchmarks/results/cuda-full-enrolled-20261228.json), groups `parallel_profiled` and `parallel_loaded`. All times are milliseconds. The host path and instrumentation subsequently changed. These rows identify which work to optimize. They cannot measure the new kernels.

| Frame | Proposal | With verification and commit | Device | Skin | Self | Cross | Descent | Peak GPU | Helper MiB |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Standing 0 | 7813.92 | 9153.30 | 641.02 | 574.56 | 8.99 | 0 | 25.89 | 48% | 456 |
| Standing 1 | 10440.70 | 10895.31 | 1456.04 | 601.04 | 769.87 | 0 | 47.40 | 100% | 620 |
| Pull 2 | 12723.09 | 13137.63 | 1522.50 | 642.13 | 806.01 | 0 | 48.36 | 100% | 620 |
| Pull 3 | 13198.71 | 14927.89 | 1676.69 | 746.16 | 856.35 | 0 | 47.32 | 100% | 620 |
| Release 4 | 10431.39 | 11908.14 | 1729.35 | 843.20 | 812.85 | 0 | 47.65 | 100% | 620 |

The enrolled packets recorded no interarticle phase duration. For an explicit interarticle correctness check run `PYTHONPATH=. python3 -B benchmarks/device-cross-clock.py` and the guarded `cross-clock` CUDA fixture. The portable test at the candidate source matched the independent control with zero maximum state error in both directions and on rejected writeback. The two accepted contact-only controls recorded 135 vertex-face and 14 edge-edge contacts, then 365 and 858 in reverse. This exercise advances no physical time and supplies no enrolled performance evidence.

## Qualification on December 28, 2026

The owner inventory returned zero eligible running CUDA hosts. The retained decision lease reported stopped. No lease was created, started or resumed. The workspace has no CUDA device. There is **no candidate GPU measurement** for any of the six cases. Candidate utilization, device memory, serial fallback counts, full-update speedup and CUDA physical equivalence remain unknown. Keep the CPU default. See [the numerical record](benchmarks/results/ordered-contacts-20261228.json) for source, all five enrolled packet hashes, the folded input hash prefix and timing boundaries.

### Owner Mac portable CPU

The verified owner pass ran c1a67c5. The controller abandoned a repeat at b5327ac after a command fence timeout. No second timing is credited. The Linux portable C++ builds from c1a67c5 and 33cdca2 are byte-identical under the same compiler flags. This comparison excludes the Mac binary and later host changes. All five packet digests match the historical profiled workloads above. Each accepted the entire 1/240 s physical interval with two numerical attempts. The pulls retained three handles each and release retained zero. Maximum position error was 6.78 × 10⁻²¹ m, maximum force error was 2.17 × 10⁻¹⁹ N and handle slip error was zero. Times are milliseconds, with one observation per case.

| Frame | Proposal | Including verification and commit | Fresh Node process |
|---|---:|---:|---:|
| Standing 0 | 3382.27 | 4251.43 | 6689 |
| Standing 1 | 4159.83 | 4824.00 | 6201 |
| Pull 2 | 3740.67 | 4384.41 | 5918 |
| Pull 3 | 4049.13 | 4659.68 | 6238 |
| Release 4 | 3945.78 | 4799.88 | 6599 |
| Folded quilt 177299 | 13095.63 | 13095.63 | 19894 |

The folded physical snapshot was replayed with its stored previous coordinates, binary64 history, props and arm geometry. Both solvers reported unresolved cloth energy. The portable path recorded 2,308 numerical attempts, restored positions, previous positions and relaxed strain, and accepted zero time. The quilt process includes the separate JavaScript reference run. This is a rejection-cost observation. It gives no speedup credit.

### Software checks

NVCC 13.0.88 compiled and linked the SM75 build at 33cdca2 with the flags above and `-Xptxas=-v`. The skin, self and cross graph kernels used 252, 228 and 230 registers per thread respectively. The cooperative descent and quilt kernels used 128 and 156. The compiler reported zero spill loads or stores for those five kernels. Graph occupancy and long chains of shared vertices need measurement on hardware.

The focused solver and benchmark run passed 61 tests, with the explicit Darwin Metal hardware test skipped. It covers the ordering graph with shuffled execution and single-row windows, signed skin, attachment dependencies, near-boundary energy decisions, custody of accepted state, rollback, actual garment and cut fixtures, profile decoding and physical receipt validation. After the host worker's 9a3dac6 update, 19 host and benchmark checks plus three Node reference tests passed. Counts overlap. Run from the provider directory with its locked dependencies installed.

```sh
export PYTHONPATH=.:tests
python3 -B -m unittest \
  test_textile_gpu_guard test_textile_gpu_local test_textile_armijo \
  test_device_interval_guard test_device_contact_compare test_device_contact_profile \
  test_native_ordered_graph test_native_outer_receipt test_textile_device_install \
  test_variational_session test_textile_gpu_fallback test_device_capsule \
  test_device_rollback test_device_skin test_device_coupled test_device_occupancy \
  test_device_box test_device_cut test_device_fine test_device_fresh_order \
  test_device_metal test_device_outer test_device_quilt test_device_rigid \
  test_device_samples test_textile_gpu_native test_textile_session test_textile_session_endpoint
python3 -B -m unittest test_textile_host_buffers
node --test tests/textile-local-references.test.mjs
python3 -B benchmarks/device-cross-clock.py
```

## Actual retained RTX 2080 Ti qualification, later December 28

The six exact physical-only inputs were staged on the same already-serving GPU, with no new rental. Candidate native source and common host/fixture source are pinned to cedb7b711c8fa4b8a282903e2ddde0567adacd58. The baseline uses native source 946ca63a86dc6e1e8a7cf7e7b7bcdabc2c5890e8 over the same host and benchmark code. Exact SM75 binaries: baseline be4b5997…, candidate a4c7b71d…; driver 595.91.07. The guarded runs monitored the existing primary PID, measured reserve and actual inference demand, using benchmark guard b1b431a8. No operational GPU selection or Mac default change occurred.

All five independent enrolled candidate and baseline cases completed the full 1/240 s physical interval, with the comparison utility confirming exact complete state and sensory hashes across both CUDA arms, plus independent CPU parity and no native fault/fallback. Concurrent primary allocation was retained in the valid runs. Quantities below are measured milliseconds; the cold independent proposal includes first device topology setup, unlike the warm persistent table later.

| Case | Device old → new | Skin old → new | Self old → new | Full independent update old → new |
|---|---:|---:|---:|---:|
| Standing 0 | 671.9 → 502.8 | 602.7 → 471.0 | 9.6 → 10.7 | 4331.8 → 4583.1 |
| Standing 1 | 1456.8 → 1432.4 | 594.6 → 351.0 | 777.4 → 1050.3 | 5189.3 → 4474.0 |
| Pull 2 | 1494.5 → 1596.1 | 635.9 → 419.3 | 785.8 → 1157.4 | 5263.6 → 5286.5 |
| Pull 3 | 1609.1 → 1566.9 | 738.3 → 470.6 | 797.8 → 1076.2 | 5438.9 → 6283.7 |
| Release 4 | 1700.3 → 1634.0 | 823.8 → 565.5 | 804.9 → 1046.9 | 4722.4 → 7750.5 |

Skin contact improved in every measured case. The candidate processed 395,082–559,025 actual skin rows (12 workspace sweeps/windows), and in cases 1–4 609,416–613,314 actual self rows (6 nonempty windows), with no serial sweeps. Self projection regressed materially despite complete parallel scheduling. The common host implementation already improved staging relative to historical runs, so those older numbers are not a controlled native speed attribution.

### Warm accepted physical iteration, no one-time setup

The exact accepted loaded trajectory 2→3→4 ran in a single persistent helper/session using the actual parent checkpoints. The two subsequent frames 3 and 4 reused material order, body/skin state references and native topology. Initial session initialization was separate: CPU 1.015 s, candidate CUDA 2.205 s. Candidate warm updates had **zero native topology uploads, zero setupMs, zero checkpoint rebases**, 2,022/1,501 byte inputs, about 217 KB local native calls and no checkpoint wire copy. The independent parity validator is included in full update wall time; production endpoint validation is not assumed to have precisely that same cost. All three persistent state and sensory hashes were exact across Mac CPU, baseline CUDA and candidate CUDA, with independent physical tolerances, actual handle/slip/force/work custody and no fallback/fault.

| Accepted physical interval | Mac CPU update (s) | Old RTX update (s) | Candidate RTX update (s) | Old RTX kernel (s) | Candidate RTX kernel (s) |
|---|---:|---:|---:|---:|---:|
| Pull 3 (warm) | 1.481 | 3.037 | 3.080 | 1.600 | 1.557 |
| Release 4 (warm) | 1.145 | 3.239 | 2.982 | 1.658 | 1.592 |

Mean warm RTX update 3.138→3.031 s (3.4% lower); mean device kernel 1.629→1.575 s (3.3% lower). These are measured accepted physical intervals of 1/240 s, not viewport FPS; the current entire GPU-host iteration is still slower than the Mac portable reference. Warm candidate worker compute 1.852/1.817 s; independent verification 0.975/0.897 s. Skin pairs 725.2→465.5 ms and 784.7→529.2 ms, descent 46.8→3.74 ms and 45.3→3.53 ms, but self pairs 804.3→1073.8 ms and 805.1→1046.2 ms. Almost all candidate self time is projection (1055/1030 ms), not broad phase. Further exact self-graph dependency scheduling/occupancy investigation is warranted. No claim of full renderer operation or a completed whole-host migration.

### Folded replay limitation and resource custody

The actual persisted seq177299 replay matched its recorded exact packet digest. The contemporary Mac CPU replay rejected unresolved energy after 18.434 s; baseline RTX replay likewise rejected after 117.024 s, restored state and accepted zero physical time. Candidate GPU replay disconnected over SSH before a receipt. Provider reported running but SSH banner timed out; the existing primary itself became transport-delayed during the same outage. Its normal controller and guardian were retained. The cause is not established as a solver or benchmark error. The candidate folded replay is **unmeasured**, no speedup credited, and no blind retry or primary restart was made. The lease owner reconciles remote process and temporary data custody.

Exact numerical evidence: [ordered-contacts-rtx-20261228.json](benchmarks/results/ordered-contacts-rtx-20261228.json). The five accepted independent cases and full warm loaded chain genuinely qualify the corresponding numerical paths; cross-pair graph and folded candidate remain unverified in this run. Operational activation remains separately coordinated with whole-host integration.
