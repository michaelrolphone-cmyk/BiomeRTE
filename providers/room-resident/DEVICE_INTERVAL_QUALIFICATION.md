# Variational GPU intervals on PR 362

**Release decision — retain the exact CPU solver for the resident.** CUDA executed accepted sewn-chart intervals on the existing 2080 Ti. There is no qualified full-room GPU release. The production kernel, renderer placement and resident data were left alone. This report supersedes the scope of the earlier [device shell experiments](TEXTILE_DEVICE_SOLVER.md) and distinguishes them from the current session path.

The last measured solver at `fb143c09` took **2.093 s on CUDA versus 3.959 s on CPU** for 41.667 ms of matched neutral cloth motion. The two protected 20,000-face runs gave 1.89× and 2.27× speedups. They neither demonstrate real-time performance nor measure the dressed resident. The sampled grip used five real CUDA intervals and agreed with the checked CPU values exactly. The [final enrolled M2 replay](#final-paired-replay-on-m2) matched dense positions and grip receipts after rollback, but every accepted interval used the full garment and both arms retained positive clearance deficits. The later release validator and cold dressing changes have no full-host GPU qualification.

## Baseline and hardware

The starting point was adaptive side `d970578b0777875346a31e26202b582af7dcbf34`, gold `32f64caca3e3b0d63e4cfc3b4460ab8d188a30ba` and remote CPU kernel `fe6554fdcff0d150cb8378bc01b1435350d355950e33c97633561d54e7b66fd8`.

* [Candidate-only measurements](TEXTILE_GPU_QUALIFICATION.md) at `43fa4031` showed a folded grip and release regression from 2,202.85 to 2,301.20 ms on M2 and 2,709.28 to 3,163.80 ms on the rental. The CPU still handled the nonlinear solve.
* The enrolled comparison at `d278a085` kept 42,096 visual triangles and 20,080 resting physical triangles. The first two solve times were 3,502 and 3,207 ms dense versus 1,794 and 1,840 ms adaptive. The second complete update was 5,738 versus 3,871 ms. The controlled second loaded solve only improved from 3,138 to 3,002 ms. Probe capacity changed from 0.00175083 to 0.00191032 N. The adaptive dense body overlap reached 0.013718 mm. A low crossing count cannot certify the loaded surface.
* The co-located host measurements at `300118f4` recorded 24.572 s for a first physical update including 15.507 s for the body and 9.031 s for room materials. Sensory preparation took 1.055 s. The separate renderer took 6.751 s to draw and 1.681 s to encode. None of the new neutral panel timings measures this entire sequence or proves recovery from the reported 45-minute stall.

Only existing instance 68365294 was used. NVIDIA reported compute capability 7.5, driver 595.91.07, driver API 13020, runtime 12080 and nvcc 12.8.93. The remote build used `-arch=sm_75 -O3 --fmad=false -std=c++17 -x cu`. The auxiliary process ran through the existing admission lock, inherited pipes, restricted Node runtime, identity fences, deadline, memory accounting and temporary isolated working directory. See [the recovered hardware report](CUDA_CURRENT_RENTAL.md) for the earlier shell and 4 vertex–face plus 1 edge–edge control. The new session guard retains its original occupancy policy for legacy catalogs.

The earlier ~5.07 GB reading was virtual address space. The same helper had roughly 109 MB resident memory and 158 MiB device usage. Applying a 4 GiB physical budget as an address limit excluded it. New releases account for process mappings, measured resident memory, live solver buffers, CUDA device memory and reserved primary headroom separately. They also bind source closure, helper hash, hardware UUID, driver, session asset, positive accepted time, physical receipts and actual wall benefit. A shared release additionally needs exact primary identity, boot and lease, allocation and non-regressing measured primary p95. No such certificate was installed. Idle sampling does not establish concurrent inference latency.

## What the device owns

The persistent binary64 worker uses the variational constitutive law. It keeps welded topology, material coefficients, inverse mass, previous and current positions, per-face history, incidence lists, contact BVHs, friction workspace and candidate / accepted buffers. Velocity is implicit in the two position frames and the preceding interval. A complete interval includes prediction, membrane and signed hinge gradients, ordered node assembly, Armijo trials, seam and grip projection, including sampled face attachments, swept sewn self-contact, supported rigid boxes, floor friction, history and energy. Its stream uses the device's lowest priority. It sends no per-sweep readback or individual WAN requests.

The ordered tile reduction preserves the sequence of floating-point additions. The later empty-sweep check tests the full continuous collision predicate. If no pair can touch the unmodified geometry, there can be no first modifying projection. If even one pair can touch or has uncertain time of impact, the entire ordered candidate set is retained. Capacity overflow executes the exact device traversal. It never truncates candidates.

The session keeps CPU authority for input preparation, outer energy and work balance, geometry validation, subdivision and retry, reconstruction, ownership and commit. The host still receives candidate positions, previous positions, history and contact results at the interval boundary for that verification. The GPU commits only after validation. The current adapter accepts a single eligible sewn shell with established contact ordering. It falls back for multiple coupled articles, moving skin callbacks, nearby capsules and arbitrary colliders, degenerate attachment faces, pinned and reference-position meshes, and unsupported refinement or retries. An absent tree first establishes traversal order on CPU. Cutting and sewing operations still rebuild topology on CPU. Adaptive reconstruction and device installation both invalidate stale state. These boundaries leave the current dynamically fitted pair, the full quilt and native hand interaction on CPU. They are the main limits on production coverage.

The [sampled attachment control](benchmarks/results/textile-device-interval-20261227/samples-portable.json) exercises five material samples across six sewn nodes. One face is sampled twice. Opcode 260 carries ordered samples with tangent and normal offsets. The worker differentiates the moving face normal, accumulates contributions on shared nodes before evaluating compliance and re-evaluates the second endpoint after the first displacement. The same worker retains the existing fixed-stencil path for ordinary links. The old adapter sent all three loaded trials back to CPU. At `fb143c09` the portable binary64 worker performed all five intervals with one topology upload and zero fallback, rollback or measured error in the checked state and receipts. The three loaded intervals reached 1 mN and 1.407126 mm peak slip before release. The [same five intervals on the actual 2080 Ti](benchmarks/results/textile-device-interval-20261227/cuda-interval-fb143c09.json) also showed zero maximum error across all checked values and used 160 MiB at the sampled peak. No trial used a portable interval on that device. This is a controlled grip. The active hand and moving skin still require their contact callbacks.

## Matched physical trials

Each row sums five accepted 1/240 s intervals (20.833 ms of simulated time). Wall times include the first interval in a fresh chart. Warm values average intervals 2–5. Each arm uses the same JavaScript physical reference inputs on the rental, CPU first, then CUDA. The CUDA path includes host verification, upload on first use and receipt handling. These are short single runs with startup and JIT variance. The harness, model inference, rendering and network setup are outside the wall columns. Separate process and trial elapsed times are in the receipts. All rows below use actual CUDA commits with zero portable intervals, faults or fallbacks.

| Revision | Faces | Activity | CPU ms | CUDA ms | Warm CPU ms | Warm CUDA ms |
|---|---:|---|---:|---:|---:|---:|
| 13cc6f2d | 288 | Bounded grip and release | 99.45 | 92.92 | 13.46 | 14.33 |
| 13cc6f2d | 288 | Sliding support | 94.21 | 107.14 | 8.85 | 15.11 |
| 615269c9 | 288 | Bounded grip and release | 87.21 | 168.95 | 12.58 | 13.24 |
| 615269c9 | 288 | Sliding support | 81.76 | 67.20 | 7.05 | 10.97 |
| 615269c9 | 20,000 | Bounded grip and release | 1,760.96 | 2,037.84 | 287.45 | 313.08 |
| 615269c9 | 20,000 | Sliding support | 1,909.61 | 1,970.17 | 241.53 | 301.64 |
| 837811ba | 288 | Bounded grip and release | 89.77 | 40.64 | 13.11 | 5.46 |
| 837811ba | 288 | Sliding support | 93.95 | 33.77 | 8.82 | 4.28 |
| 837811ba | 16,200 | Bounded grip and release | 1,672.58 | 758.17 | 262.39 | 91.94 |
| 837811ba | 16,200 | Sliding support | 1,701.79 | 712.67 | 204.14 | 60.64 |
| b8e13571 | 20,000 | Bounded grip and release | 2,175.29 | 940.52 | 294.14 | 102.40 |
| b8e13571 | 20,000 | Sliding support | 1,954.05 | 877.31 | 253.03 | 75.66 |
| fb143c09 | 20,000 | Bounded grip and release | 1,903.13 | 1,085.91 | 298.78 | 126.97 |
| fb143c09 | 20,000 | Sliding support | 2,055.96 | 1,006.93 | 269.59 | 86.42 |

The [16,200-face run](benchmarks/results/textile-device-interval-20261227/cuda-parity-837811ba.json) took 3,374.37 ms on CPU and 1,470.84 ms on CUDA across 41.667 ms of accepted simulation. This gives 0.012348 and 0.028328 accepted seconds per wall second respectively, a 2.29× speedup. The grip arm had zero measured differences. Only the sliding support force differed, by 1.032e-11 N. This is still far below real-time simulation.

The guard maintained the same 16 GiB free reserve and 320 MiB helper limit throughout that retest. Peak sampled utilization was 19% and the helper used 228 MiB on the device, 116,289,536 bytes of resident host memory and 3,029,422,080 bytes of virtual space. Of 1,121.22 ms measured across the worker boundary, setup accounted for 535.68 ms and CUDA event time for 417.66 ms. The same hardware run accepted five box intervals and handled the unsupported custom projector on CPU. Four CUDA intervals were committed on the stiff-grip control, two candidates discarded and 168 CPU retry trials counted separately. The primary allocation was unchanged. Cleanup of both the previous aborted trial and the retest was confirmed.

For 20,000 faces at `615269c9`, the combined throughput was 0.011352 simulated seconds per wall second on CPU and 0.010396 on CUDA. The 4,008.01 ms CUDA path included 3,558.31 ms at the worker boundary, of which 676.94 ms was first-use setup and 2,638.41 ms was device event time. The remaining 242.96 ms includes packing, local pipe I/O, data copies, launches, synchronization and decoding. Those subcosts were not individually timed. The pipe carried 19,858,616 request bytes and 10,513,432 response bytes across two uploads and ten trials. These counts are local protocol traffic, not PCIe counters. The Node process used 5,542.1 CPU ms on the reference and 2,059.4 CPU ms with CUDA. Device utilization reached a sampled 73%, device usage 248 MiB, solver buffers 82,301,932 bytes, helper RSS 117,882,880 bytes and virtual address space 3,064,270,848 bytes. The primary retained 5,248 MiB and free memory returned to 16,750 MiB. Sampled utilization can miss short runs.

Grip, slip, work, history and position differences were zero on the large grip arm. On the large floor arm the maximum difference was 1.39e-17 m for previous positions, 1.33e-11 N for force and 9.81e-25 J for kinetic energy. At `837811ba` the 288-face throughput increased from 0.226794 to 0.559958 simulated seconds per wall second with 30.79 ms of device time across all ten intervals. The next 20,000-face run stopped under the protected memory guard. No timing or clearance result is credited for that arm. The original combined guard error cannot distinguish helper allocation pressure from remaining primary headroom. They are now reported separately.

The [20,000-face diagnostic](benchmarks/results/textile-device-interval-20261227/cuda-interval-03b1601d.json) at `03b1601d` refused the trial with 16,592 MiB free and 16,704 MiB required. The sample attributed zero bytes to the helper. The deficit is consistent with a 158 MiB context disappearing between two separate device and PID queries, but that timing alone does not establish the cause. At `b8e13571` the supervisor retains a writer until both final measurements are complete and rejects any helper exit during accounting. The guard still requires the full 16 GiB primary reserve plus the unspent portion of the 320 MiB auxiliary budget. No unidentified GPU use is credited to the helper.

The [guarded 20,000-face trial at `b8e13571`](benchmarks/results/textile-device-interval-20261227/cuda-interval-b8e13571.json) accepted 41.667 ms of physics in 4,129.35 ms on the CPU and 1,817.83 ms on CUDA. Throughput rose from 0.010090 to 0.022921 simulated seconds per wall second (2.27×). All ten CUDA intervals committed with zero fallback or rollback. All checked grip fields matched. Sliding force differed by at most 1.32e-11 N. The maximum previous-position difference was 1.39e-17 m and the kinetic energy difference 9.81e-25 J. The worker boundary took 1,390.73 ms, including 726.26 ms of first use, 471.24 ms of kernel events and 193.23 ms of combined protocol, synchronization and transfer overhead. Node CPU time fell from 6,216.05 to 1,920.71 ms. Peak sampled device use was 248 MiB with 17% peak sampled utilization. Total trial time including both arms, admission and cleanup was 12.182 s.

The [guarded 20,000-face trial at `fb143c09`](benchmarks/results/textile-device-interval-20261227/cuda-interval-fb143c09.json) accepted 41.667 ms of physics in 3,959.09 ms on the CPU and 2,092.84 ms on CUDA. Throughput rose from 0.010524 to 0.019909 simulated seconds per wall second (1.89×). All ten CUDA intervals committed with zero fallback or rollback. All checked grip fields matched. Sliding force differed by at most 1.32e-11 N. The maximum previous-position difference was 1.39e-17 m and the kinetic energy difference 9.81e-25 J. The worker boundary took 1,537.60 ms, including 831.76 ms of first use, 464.47 ms of kernel events and 241.37 ms of combined protocol, synchronization and transfer overhead. Node CPU time fell from 5,988.41 to 2,293.22 ms. Peak sampled device use was 248 MiB with 25% peak sampled utilization. Total trial time including both arms, admission and cleanup was 11.886 s.

On `fb143c09`, the two CPU controls spent 2,101.04 ms in assembly (including 900.56 ms of line search), 1,204.10 ms in contacts (including 1,104.74 ms self-contact), 54.07 ms updating history and 306.83 ms on energy checks. The CUDA arms still spent 303.31 ms on host energy checks. The local protocol carried 19,858,616 bytes in and 10,513,432 bytes out. Averaging the eight warm CUDA intervals gives 106.69 ms per 4.167 ms interval, 25.6× the real-time budget even without first upload. The sample size is too small for a meaningful tail-latency estimate.

A separate [portable 20,000-face profile](benchmarks/results/textile-device-interval-20261227/portable-20k.json) measures the JavaScript control on Linux. Five grip/release intervals spent 486.46 ms in nonlinear assembly including 136.03 ms in face gradients, 145.20 ms in hinge gradients and 176.63 ms across 30 objective trials. Contacts took 490.78 ms including 476.66 ms of self-contact. The energy check took 71.34 ms and constitutive history updates 17.62 ms. Sliding support took 61 line evaluations for 30 accepted lines and 448.22 ms of line search. Nested counters overlap. This profile has zero CUDA intervals.

## State integrity

* `ba3a7149` extends the accepted boundary to include coarse and fine topology, UV bindings, previous positions and constitutive histories. The independently drafted cold restore tests check byte-identical native state and traversal inputs on both sides of hand refinement. Both 3.25 and 3.10 mm swept probe endpoints produced work and contact nodes. A second cold restore at the held boundary continued through release. Non-representable velocity and history stayed fine. These tests use neutral articles and CPU hand contact. The host epoch, action journal, physical acceptance, and presentation freshness remain separate.
* Inherited-descriptor worker tests compare state hashes, receipts and tactile readings after helper termination between batches, insufficient device buffers and an asset qualification mismatch. The guard never gives these CPU steps device credit. A mass-only change or restored contact ordering now invalidates device reuse. Otherwise an accepted grip could read roughly half the actual reaction.
* Two 8 mm stiff grip attempts on the portable worker rejected 6.128353e-5 J of unexplained work apiece. Both restored the exact original state. The complete control recorded two device-candidate discards, four committed portable intervals and 168 CPU retry trials. The rotated box control touched all 25 nodes on both top and side, recovered support and release and sent a custom projector to CPU.
* The earlier stitched-stack test queried kinetic energy with an undefined interval after a rejected step. Cotton at a 0.50 mm gap is initially compressed by 20 microns. Lifting the 1.74 g upper sheet through that distance requires about 3.41e-7 J. The unchanged work test disallows creating that energy. The revised test requires six explicit rejections and exact rollback of state, UVs, seam addresses and history at 0.50 mm. It separately requires acceptance, finite energy and mass conservation at 0.52 and 0.54 mm. This records an unresolved initial placement, not a successful compressed-stack simulation.

## Backend and host selection

[Metal precision](METAL_PRECISION.md) records 288 actual Apple M2 intervals for each arithmetic method. Compensated float pairs with improved transcendental functions reached 1.23e-13 m position error and 2.89e-14 J energy error, but strain history reached 1.19e-12 against 1e-12 and line counts differed in 72 intervals. Binary64 CPU remains authoritative on M2. No looser precision gate was introduced.

CUDA execution succeeds separately from graphics admission. The current rental has no Chromium or complete EGL/GLVND/GBM desktop dependencies, denies the tested namespace operations and excludes the unprivileged renderer from its render node. Leave the renderer on the Mac. A future provider-supported template needs Chromium and its normal Linux sandbox, compatible graphics libraries, provider-granted render access and NVIDIA driver capabilities for compute, utility and graphics. Add display for a display server or video for hardware encoding when required. Confirm the actual unprivileged browser can create a hardware WebGL2 context, render and read back a frame and deliver fresh host-local observations under load. Keep one physical authority and migrate the accepted checkpoint as a unit. No sandbox exception, permission override, new rental or live graphics change was attempted.

References for template provisioning are the [NVIDIA Container Toolkit driver capabilities](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/docker-specialized.html) and [Chromium Linux sandbox](https://chromium.googlesource.com/chromium/src/+/HEAD/sandbox/linux/README.md).

## Enrolled Mac results

The original matched private state at `13cc6f2d` failed during the first dressed solve. The Ivory top had one positive skin-thickness witness despite zero body, self or inter-article crossings. `05ade11e` solves a normal displacement weighted by inverse mass only on a fresh, unadvanced rest loft. A candidate must stay within the original placement radius, reduce the witnessed deficit, introduce no crossing, and pass the complete thickness check. Failed proposals restore the original cut and still raise the error. No existing worn positions, pattern pieces, UVs, seams or fit settings were edited.

The [isolated M2 run](benchmarks/results/textile-device-interval-20261227/enrolled-m2.json) used the same saved state and enrolled portrait. The first dressed solve finished in 30.786 s. Before transfer the body took 17.068 s and room materials 6.161 s, with accepted quilt count advancing from 5,138 to 5,139. Capture took 2.170 s, serialization 0.407 s and parsing 0.523 s for 77,740,701 bytes. Destination dressing took 36.893 s. Restore took 17.183 s and the complete boundary comparison passed after another 8.916 s. The 145 s diagnostic ended in source continuation. That run alone establishes no next-interval equivalence.

A [second enrolled cold restore](benchmarks/results/textile-device-interval-20261227/enrolled-continuation.json) at `03b1601d` transferred 77,741,279 bytes, restored in 28.967 s and verified the same complete boundary 161.231 s after start. The source body's next update had still not finished when the 420 s limit expired. There was no next-state comparison. This also rules out treating that stall as proof of a failed destination restore. The next source body step itself remains a blocker.

Both controlled arms below used the actual two garments, native fingertip radii and one matched material address. Both ran on CPU. The stages are the solve durations reported by the garment path. Cold setup, inspection of the dense reconstruction and the rest of the body frame are excluded. Contact-driven restoration can make the adaptive arm run at full resolution.

| Stage | Dense requested, ms | Adaptive requested, ms |
|---|---:|---:|
| First standing solve | 2,610.76 | 3,072.53 |
| Second standing solve | 2,448.25 | 6,352.56 |
| First loaded solve | 2,339.73 | 4,444.35 |
| Second loaded solve | 2,692.45 | 4,633.56 |
| Release | 2,650.78 | 5,493.17 |

The second loaded solve in the dense run spent 2,068.82 ms in contacts, including 1,081.32 ms of self-contact and 39.52 ms of capsule work. Nonlinear assembly took 175.53 ms and energy checks 26.26 ms. The adaptive run recorded 3,632.39 ms of contact including 1,543.08 ms of self-contact. Those are sequential observations under different host load. The selected representation and timing cannot be treated as a clean resolution speed ratio.

Both arms reported three loaded handles and four touched nodes on the shorts. Second-load force summed to 0.000621280 N. Work bound was 1.433296e-6 J with 1.125856e-7 J of capsule work and zero unresolved work. Individual grip, slip, contact counts and work matched. Release removed all three handles and all hand contact nodes. The independent dense inspection still found seven positive body deficits at second load, maximum 0.00002603 mm, and two positive cloth deficits. On release the body maximum was 0.00003891 mm in both arms but there were 20 positive body witnesses for dense and 19 for adaptive. These are real clearance discrepancies despite the solver accepting the intervals. Neither arm establishes exact loaded geometry.

The saved resolution receipts show why the adaptive label is misleading for this pair. On the first solve the top used 3,696 physical triangles and the bottom 34,176, totaling 37,872. The reducer silently ignored the caller's protected source addresses. The subsequent identity check detected a missing seam address on the shorts and retained their dense state. On the second solve the top also returned to full resolution for contact. Both loaded solves and release used all 42,096 triangles. Revision `33f5dd25` passes the protected addresses through the reducer and prohibits even a collinear sub-thickness collapse from dropping one. The new shorts regression failed before this change. It now verifies every registered seam and protected interior address, exact seam lengths, mass and shared-join error after reduction.

The [post-protection Mac control](benchmarks/results/textile-device-interval-20261227/enrolled-seam-repair.json) at `33f5dd25` did retain the seam sites. The three initial shorts refinements found 771, 423 and 60 positive cloth thickness witnesses before a clear 17,122-face shorts proposal. With the 3,696-face top, 20,818 physical triangles entered the first trial. That number is not an accepted resting state. Three differential-strain retries left the same number of triangles each time, then the shorts returned to 34,176 faces. This took 27,695.99 ms for the first solve and 9,301.25 ms for the second, which restored the full top. Second-load and release solves took 4,188.14 and 4,119.75 ms. The three grip forces totaled 0.000622480 N at second load. The release had no handles or touched nodes, yet 20 positive body and two cloth deficits remained. Peak body deficit rose to 0.000206206 mm. This is an unsuccessful control.

The two resolutions had been prepared independently. Starting at `b01d69a0`, initial reduction uses the one clearance-checked full garment, its previous positions and its exact sewn material addresses. Both the reduced and reconstructed surfaces still undergo independent clearance checks. A first-interval strain failure retries on that original full state without reinterpolation. Later accepted adaptive history still follows the local refinement procedure. The initial-contact regression perturbs a speculative chart and verifies byte-identical restoration of the prepared positions.

### Final paired replay on M2

The [common-loft CPU replay](benchmarks/results/textile-device-interval-20261227/enrolled-common-loft.json) at `b01d69a0` ran each arm from the same private inputs at the same dense face address with independent output paths. Full-arm elapsed times were 54.899 s dense and 82.662 s adaptive, including preparation, inspection and output. The table gives reported solve time alone.

| Stage | Dense requested, ms | Adaptive requested, ms |
|---|---:|---:|
| First standing solve | 3,277.51 | 13,908.34 |
| Second standing solve | 4,093.55 | 5,931.45 |
| First loaded solve | 4,361.55 | 2,384.35 |
| Second loaded solve | 4,158.73 | 2,911.03 |
| Release | 3,929.98 | 2,617.97 |

After both standing solves, each of the two opposed-probe translations and the release, the maximum Euclidean difference between corresponding dense vertex positions was exactly 0 m in all four comparisons. Each loaded and released report had identical checked work, grip force, slip, capacities, touch nodes and clearance counts. Three handles acted on four shorts nodes, totaling 0.000621280 N at second load. All handles and touches cleared on release.

The shorts produced 581, 427, 25, 15 and 15 positive thickness witnesses during initial reduction. The unchanged count triggered full resolution. Active contact also restored the top before the first accepted interval. Both arms therefore used **42,096 physical triangles** at every accepted boundary. The adaptive attempt was slower overall even though it eliminated the independent-loft discrepancy. These sequential timings do not establish a speedup.

Both arms still had seven positive body and two cloth deficits at second load. Both released with 20 body deficits (maximum 0.000038910 mm) and four cloth deficits (maximum 0.00000005665 mm). The work test reported zero unresolved energy in both arms. Their matching geometry and work do not qualify those states. The comparison does not establish complete swept clearance, voluntary native grasping, GPU execution or continuation through the cold enrolled host transfer.

The variational admission code at `45b7d551` requires the [owner comparison record](TEXTILE_REMOTE_SESSION.md) to cover every committed interval at matched simulated time. It rejects signed deficits even if the CPU showed the same defect, uncertain swept checks, and discrepancies in reconstructed positions, material addresses or tactile receipts. A regression checks missing fields, unequal simulation durations, incomplete verification, seven positive deficits and a Boolean mistakenly used as an integer count. None of the enrolled runs qualifies for promotion.

## Reproduction and remaining work

The [measurement directory](benchmarks/results/textile-device-interval-20261227) contains per-frame times, forces, slip, work, error maxima, CPU usage, resource samples and source identities. The [earlier Metal measurements](benchmarks/results/textile-metal-precision-20261227) include M2 and CPU controls. The camera roll, model pack, private state and geometry traces are excluded.

Run the neutral tests from the provider directory with the pinned Node dependencies. The portable control is compiled from the same source as CUDA with FP contraction off.

```sh
node --test --test-concurrency=3 tests/*.test.mjs
PYTHONPATH=.:tests python3 -B -m unittest test_variational_session test_device_interval_guard test_device_rollback test_device_samples test_device_box test_textile_device_install test_textile_gpu_guard
c++ -std=c++17 -O3 -ffp-contract=off native/textile_gpu/solver.cpp -o /tmp/room-variational
node benchmarks/device-contact-parity.mjs /tmp/room-variational
node benchmarks/device-shell-parity.mjs /tmp/room-variational 70
```

For a supervised current-rental replay, the owner trial receives its pinned installation and budget via standard input to `benchmarks/device_interval_guard.py`. Select `fixture` from `interval`, `box`, `rollback` and `samples`. For the first use `grid=12` or `grid=100` to reproduce 288 or 20,000 faces. The prior runs used the same two dimensions through the exact fixture replacement described in their receipts. A guard refusal is a failed admission. The benchmark policy is never an operational qualification. See [session staging](TEXTILE_REMOTE_SESSION.md) for the device binary, workload digest, primary identity and fallback contract.

The selected Linux test set passed 88 JavaScript tests with one private-enrollment test skipped and 48 Python tests including the renderer-only HTTP endpoint. Three child-process tests could not start Node under the per-user thread limit with JS tests and compilation running concurrently. They passed in the serial run under the unchanged limits. The Linux build compiled and linked for sm_75 with CUDA 13.0.88. The physical worker and runtime changes through `03b1601d` were read back from GitHub and matched the 47 expected blob IDs. All nine later source and test blobs through `fb143c09` were independently read back and matched. A new exact release manifest and matched workload evidence are required before activation.

The release still needs the following work.

1. Port coupled moving signed skin, detailed hand probes, capsule reactions and inter-article constraints, including ordering, slip and measured work. Integrate adaptive promotion and all fine history into a persistent multi-article device session. Ensure the retry tree and accepted boundary do not require host candidate readback at every physical interval.
2. Compare the same enrolled cut, quilt, articulated motion, loaded release and cut/sew histories against CPU over identical accepted time. Verify signed clearance, swept contact, dense positions, material work, history and sensor receipts on every boundary. A failed placement, altered grip, uncertain clearance or CPU fallback cannot qualify the GPU route.
3. Measure primary demand and preemption, stable warm and cold throughput, tail latency and host synchronization in a guarded same-workload trial. Repeat hardware checks against the exact intended release hashes. Keep the Mac as sole authority until the full hardware renderer and host-local observations pass together.

## Continuation: native swept hand capsules and adaptive retry custody

The existing variational session now serializes the exact native capsule (spherical or segment, including previous and current endpoints and native bounds), retains the body's kinematic inverse mass of zero, uses continuous VF/EE contact and the same Coulomb/friction and signed actuator-work law, and sends ordered contact-node receipts. Arbitrary custom colliders remain on the CPU. It uses the actual stepCloth entry and native hand capsule constructors, not a separate material solver.

The native numerical checkpoint opcode restores accepted p/prev/per-face history and preceding interval under the unchanged rest topology, inverse mass and contact order. The host's original adaptive retry tree can provisionally commit a chosen left child, discard a losing candidate, or rebase an ancestor without reuploading topology. The final outer work/geometry transaction alone gives interval credit; rejected or nonzero-residual candidates retain no such credit. Host endpoint verification still receives the full state at each trial; a device-owned retry tree and compact accepted-boundary protocol are not yet complete.

The [paired portable Mac fixture](benchmarks/results/textile-device-interval-20261227/capsule-retry-portable.json) runs real native swept sphere and segment contacts with bounded moving grip and release. Across 289 nonlinear/retry candidates: two topology uploads, 15 numeric rebases, 98 provisional child commits, 189 discarded candidates, zero CPU fallback/fault. Initial contact in each arm committed a qualified outer interval. The later loaded and release controls had genuine positive reference work residuals (3.76–9.80e-9 J), so neither arm claims those four intervals as certified device acceptance. Both arms executed those retry candidates in native code and matched the original JS result: p max5.08e-21 m, constitutive history/tactile force/grip and touched-node order exact, work max5.30e-23 J. The rejected stiff grip control restored exact prior state twice, 174 native attempts, 86 rollbacks, zero CPU retries. No precision or energy tolerance changed.

Tests: PYTHONPATH=.:tests python3 -B -m unittest test_device_capsule test_device_box test_device_samples test_device_rollback test_variational_session (six tests pass). These are portable CPU executions of common CUDA source, not new CUDA hardware measurements. The rental is compute-stopped for scheduled sleep; no wake, rent, or production activation.

Remaining: complete moving signed skin, multiple coupled articles and actual adaptive fine history on device; device-resident outer acceptance and fewer endpoint readbacks; actual enrolled/cut/sew/body qualification. Current user state and production source untouched.

### Moving native triangle-skin surface and retained device topology (Dec 28)

The same interval worker now evaluates cloth→skin vertex-face and edge-edge and skin→cloth vertex-face CCD, in original persistent tree order, with actual relative motion, Coulomb friction and signed actuator work. The existing Ivory/Cloud collision callback is constructed by the shared declarative surface projector. Arbitrary orientation or occupancy callbacks still use CPU; explicitly qualified oriented closed surfaces can use the identical winding and incident normal rules natively. No closed-surface assumption was added to the enrolled open/overlapping skin pack. The signed fixture is a real consistently oriented neutral tetrahedron, not proof that the enrolled full skin is oriented. Native capsules, rigid objects and skin execute in the original sweep order. Native support and cloth/skin contact node ranks remain transaction receipts.

Actual portable C++17 binary64 worker, through normal stepCloth with moving surface at a cloth-face interior and at a cloth vertex, both signed/unsigned: 4 certified initial intervals, all 10,768 nonlinear attempts native (zero fallback/fault). In the two stress continuations per interior control the independent CPU itself retained positive residual up to 6.682e-9 J, so those are NOT credited as accepted device intervals. Native vs CPU max position 4.081e-14 m, history 9.598e-16, force/work and ordered touches exact, residual difference 2.681e-17 J. After exact CPU permutation verification, only 2,084 full skin topology uploads, 3,558 numeric endpoint updates, and 5,126 fully resident reuses; tree refits on the device once per actual skin sweep, not each constraint iteration. Request bytes reduced 11,483,128 to 4,741,608 in the stress fixture (slightly expanded aligned test). Exact results at benchmarks/results/textile-device-interval-20261227/moving-skin-portable.json. Existing 7 targeted Python/Node native-entry tests passed; CUDA for this new path, enrolled multi-article/adaptive and signed oriented actual body remain unqualified, and host still owns outer acceptance. No new GPU rental or operational activation.

### Coupled native articles, material seam and moving skin/hand (Dec 28)

The original Worker prediction, variational descent, contact, support and history phases are shared by standalone and coupled device intervals. Each article's physical law, mass, BVH, local constitutive history and previous timestep remain independent, while shared attachments gather/scatter on device and cross-article contacts process the exact nested owner/feature order. Boundary seams are admitted only through the existing actual boundary binding predicate; no hidden connection or suppression of interior stitches. A coupled candidate adopts/rolls back all articles together; no candidate geometry moves to host between nonlinear sweeps. Exact independent endpoint and outer work checks remain with the original integrator. The device guard hashes all new native headers; neutral new fixtures are available under the existing guarded benchmark.

Two separate sewn charts with cotton and jersey, a loaded boundary seam, bounded grip/release, and combined native signed skin/hand capsule were exercised at the normal stepCloth entry. Three attempted intervals, two independently certified outer intervals, no fallback/fault. The release reference retained 4.979e-9 J positive residual and therefore not credited. Full control reports including actual touches, energy, strain, and grip are in benchmarks/results/textile-device-interval-20261227/coupled-articles-portable.json. Earlier stiff coupled retry control additionally ran 194 native attempts with 129 losing branches discarded and no CPU fallback (one accepted interval; positive CPU-reference residual on release). Exact prior single-shell regression suite 7/7 and coupled neutral test passed. CUDA hardware and actual enrolled full adaptive histories are still pending, not claimed. No operational activation or rental.

### Device component custody and original dense material history (Dec 28)

The actual previous accepted enrolled snapshot had two independent physical articles, so the old device gate rejected both as requiring component sweep bounds. The new exact min/max envelope is computed from original predicted/current coordinates, after shared attachments, and after actual rigid/capsule/floor projection (before the separate skin callback), at the CPU component observation points. The host still applies the existing conservative merge/replay and original work test. A neutral moving native actuator actually crosses the initially disjoint component margin: both controls merge/replay once and agree on the resulting physical state. Unlike a fixed projection with an invalid work balance, the actual swept hand supplies the original measured work.

On actual enrolled pack 33e4…d4eb and the prior accepted physical-only snapshot, two standing frames were accepted with 36,512 physical / 40,714 dense triangles; body/self/inter-article intersections zero. Six attempts were native with two qualified outer intervals; two initial preparation fallbacks remained for unsupported room colliders, no native faults. Timing (portable, not CUDA) includes expensive initial shirt/shorts preparation; first full update75.90s, second13.25s. The prior unrelated enrolled pose fails both independent CPU and device entry before any solver trial, insufficient medial cutting clearance. Exact aggregate receipts in enrolled-component-track-portable.json. These observations motivated retaining each independent device context (instead of repeatedly discarding the other physical article's immutable chart and posed body hierarchy). No claim of real-time dynamics or hardware speed yet.

Fine history uses the actual original dense sewn barycentric/tangent binding, all welded duplicate witnesses and original per-face relaxation/softening law. Native tentative histories are tokenized at the exact accepted adaptive substeps; rewind discards unowned branches and restores the actual retained checkpoint. A complete physical component reads back fine history once, before switching independent native contexts; the actual dense article remains unchanged until common geometry/energy validation succeeds. If material binding/dense pose degenerates or exact checkpoint is unavailable, the existing CPU reconstruction from accepted endpoints remains the fallback. Native fine neutral fixture 96 physical / 256 dense faces, 2 accepted substeps, zero CPU discrepancy, one complete fine readback; an intentional endpoint failure restored coarse positions/velocity/history and did not change the original dense history. Reports in fine-history-portable.json and component-track-portable.json. Actual enrolled fine-history/retained-context measurements are subsequent qualification, not claimed by these neutral receipts.

### Device outer checkpoint restoration, bedding reference shell and actual rigid room geometry (Dec 28)

The original adaptive integrator's actual level checkpoint now saves/restores the native accepted coordinates, previous coordinates, constitutive history and previous timestep directly in device-owned memory. The host still makes the independent original outer work decision, but rewinds no longer reupload coordinates if the exact prior native checkpoint exists. The stiff-grip rejection/release control ran all174 attempts native, exact retained prior state, 86 rollbacks, zero numeric rebases (previously four), 172 actual level saves, two device restores. Packet-control overhead is accounted separately, not claimed as a speedup for tiny fixtures.

The real authored quilt uses ordered unprojected XPBD with a non-flat reference metric, not the variational garment shell. Both original membrane block update and signed hinge update now run on the same native device worker, with original ordered forward/reverse sweeps. Device self-CCD respects original reference clearance, material chart slit/adjacency semantics and actual thickness. The neutral authored nonflat quilt accepted two free-motion intervals exactly (geometry/history/energy receipts all bitwise equal). Its invalid supported-placement control rejected the same original energy test and restored exactly. All158 trials native, zero CPU fallback/fault. Actual stored folded quilt seq177299 using original f64le-v1 dynamics and same frozen original object/arm catalog colliders ran 1,154 native attempts, zero fallback/fault; independent CPU reference also failed the work test. Both restored bitwise original geometry/history/energy. This deliberately does NOT claim actual folded quilt progression or a full registered authored scene replay. No active render/physics manipulation took place.

Original room collider types now include native transformed authored compound boxes/disks and unilateral sampled garment-support surfaces. Actual normal stepCloth fixture accepted three intervals with physical reactions (sampled surface .0004635N, disk .0014602N, compound physical support) and exact ordered touch nodes. Position, previous positions and history exactly equal; maximum force error8.674e-19N. Actual collider descriptors retain original child order/transform and physical support projection, no bounding-box substitution for a disk, no omitted interior component.

On the actual enrolled adaptive snapshot after independent context retention, two accepted standing body intervals again had zero raw body/self/between intersections, 36,512 physical and 40,714 dense triangles. Independently recomputed original fine history for 7,690 dense top faces equaled the device receipt bitwise in each interval. Warm second full update4.644s, including unchanged owner geometry and fine verification, versus earlier portable13.246s. Incremental input9.466MB (earlier97.510MB), four total topology uploads vs six; peak native buffer337.53MB. Both remaining initial fallbacks were an actual legacy resident occupancy custom projector; the definitive fitted intervals ran native. Actual CUDA hardware, full moving projected-occupancy garment compatibility, combined adaptive multi-article legacy rest family and fully device-decided outer recursive work remain open. No new rental, no activation. Reports in benchmarks/results/textile-device-interval-20261227/{legacy-quilt-portable,actual-folded-quilt-portable,rigid-colliders-portable,outer-checkpoint-portable,enrolled-fine-context-portable}.json.

### Native adaptive outer transaction and shared posed body (Dec 28)

For the currently qualified single-article stationary contact domain, the native worker owns the original nonlinear adaptive work tree (including losing iterations, temporal subdivision, work tolerance, native checkpoint and actual accepted branch). It admits the actual same nearby colliders after each substep prediction on the native device. The complete proposed endpoint and accepted sparse contact observations are returned once; the caller independently re-evaluates the original energy and endpoint and only then commits. Positive unresolved work, unsupported motion or unavailable checkpoint remains the exact existing compatibility path, not a weakened success. Actual physical state is unchanged on native proposal rejection; identical rejected inputs reuse rejection rather than repeat an expensive same proposal. Physical report schema unchanged, native diagnostics record actual trial/sweep/accepted counts.

Actual four accepted 1/960 s substeps under a real stationary support: endpoint/previous/history and energy bitwise identical to CPU and original per-candidate native path, force 0.0127079713 N (difference1.388e-17N), precise contact nodes and work receipt; output 9,840→3,488 bytes. Original static jersey rail convergence workload 21 of 22 qualified physical intervals: native frame19 executed one losing trial followed by two accepted child substeps, three total native trials/18 sweeps; max position4.858e-16m, history3.934e-16, force2.492e-15N, all original retry/substep/work counts equal. One positive-residual interval was correctly deferred to previous path, not credited. Actual current source report in native-outer-portable.json.

Each immutable posed-body sweep is now shared across all independent/coupled physical contexts on the same device, with its own retained exact topology and binary64 endpoints/bounds. Only genuine matching source revision/ordering can reuse it. A different numeric update shares immutable topology without overwriting another context's body. Actual enrolled two accepted standing frames (36,512 physical/40,714 dense faces): six native physical trials, zero fault, independent original 7,690-face fine history error0 in each, body/self/between raw intersections0; total input118.66 MB vs202.63, second-frame input4.84 MB vs9.47. Device body uploads2 full+1 numeric and3 shared reuses instead of4 full+2 numeric. Mac portable native wall timing varied with concurrent qualification (no GPU speed claim). Exact receipts in enrolled-shared-skin-portable.json. Still open: moving actuator/native outer subtree, native outer moving skin and adaptive fine/coupled article clock, projected occupancy compatibility, fully signed enrolled surface and actual CUDA/Metal operational qualification. No deployment or rental.

### Native outer moving capsule and driven attachment work

The same adaptive outer controller now interpolates original swept capsule
geometry and grip targets for each exact trial, using the original measured
handle and kinematic-work accounting. Losing child branches restore all work
counters as well as material state. The capsule broad phase retains the
original 9 mm skin and 30 um sweep expansion. Static triangle geometry
remains the outer compatibility domain; moving triangle skin still uses
the qualified native per-trial route.

Portable binary64 qualification through the actual stepCloth entry:
four adjacent fixture suites passed. Native outer certified both initial
moving hand sphere and segment frames (each six sweeps), matching exact
touch node order and measured forces 34.072 uN and 58.893 uN; maximum
position error 5.09e-21 m, work discrepancy 5.30e-23 J. Four later loaded
or release capsule trials had positive original CPU local residual and
were replayed by the established per-trial compatibility route, not
reported as new outer successes. This conservative reattempt costs extra
compute and is not a speed claim. A separate driven grip after mass
change certified 15 uJ work, 1.480893 mN force and 0.493631 um slip;
two deliberate stiff-grip rejections preserved exact full accepted state
and reused deterministic rejection without repeating native outer work.
GPU hardware execution of these new bytes is not yet qualified.

### Native outer moving signed/unsigned triangle skin

A device-local balanced BVH constructor recreates the exact authored
face and edge order for each actual interpolated skin subinterval. The
same binary64 kernels compute endpoints, primitive bounds, longest-axis
partition, stable segmented merge and leaf topology. The native CUDA
path never transfers tentative skin vertices or candidate lists out.
The original JavaScript comparison has distinct floating-point
association; a monotone-neighbour proof independently certifies all
comparisons within each actual sorted branch. Ambiguity rejects the
native outer proposal (explicit diagnostic), retaining the original
caller ordering and physical fallback rather than changing contact
order. Full original body geometry remains immutable and shared.

Portable actual entry comparison certified all six initial frames,
including two (oriented signed/unsigned) that physically advance four
subintervals with 24 sweeps and newly constructed skin orders each.
Both subdivided probes match CPU positions, history, forces, work and
ordered contact nodes exactly: force 0.831931546 mN, work 0.332772808 uJ.
Two later positive CPU-local-residual cases per orientation used
existing native per-trial compatibility; the maximum position error of
all trials is 4.09e-14 m. No false certification or speed claim.
Four actual adjacent physical suites passed; 18 guard tests passed or
skipped according to host capability (7 passed,11 Linux-only skipped).
No CUDA execution of these new bytes or real enrolled moving dense
multi-article outer route is yet verified.

### Native coupled outer acceptance

The same NativeOuter controller now drives either one article or the
existing common CoupledWorker, preserving the exact shared attachment
and all-owner contact order. Each candidate owns all article checkpoints,
actual shared handle targets, per-owner admission bounds, moving skin
and capsule sweeps, link potential, measured work, and accumulated
per-substep ordered contacts. Only accepted final state and sparse touch
observations cross the caller boundary. Independent component sweep
tracking still uses the original native per-trial compatibility route;
a discovered overlap replays the whole coupled component.

Actual portable stepCloth qualification: four certified native coupled
outer proposals (including the physical partition merge/replay). One
certified loaded two-material fixture accepted four substeps/24 sweeps
with signed moving skin, moving hand capsule, seam and grip; dyadic
fixture geometry makes the original comparator mathematically unambiguous.
Every coordinate, material history, force, work and touch order matched
the CPU exactly. The original decimal moving geometry triggers an actual
floating comparator ambiguity in native subinterval construction; safe
fallback preserved its exact original four-substep result and all
measurements rather than silently reordering. First original loaded
single interval work error 1.06e-22 J; all other measured discrepancies
zero. The positive CPU-local residual release likewise retains the
original per-trial path. Across native tests: 15 trials, zero helper
faults and zero unsupported-kernel fallbacks, one ordering fallback,
five accepted physical updates. Dense fine-history outer custody is
the next integration boundary; no CUDA hardware claim here.

### Compact fine history and tracked component outer custody

Fine constitutive state now has an accepted device buffer and shares
every exact native outer level checkpoint. Each candidate evolves from
the accepted fine history, losing branches restore it, and only final
accepted q is transferred. The ordinary consumer can explicitly opt in
to temporal-only accepted substep rows with final native fine proof;
if proof is missing, the original full geometric replay remains
authoritative. Independent diagnostic observers requesting the original
history geometry still receive it. The actual Ivory/Cloud endpoint
retains its full raw/dense body, self and interarticle checks plus swept
contact/strain-triggered adaptive refinement; native fine proof does
not bypass a single endpoint check.

Native tracked components accumulate the exact full swept envelope
(including every losing trial and actual grip destinations), returning
one union for ordinary component merge/replay. This allows the complete
native outer transaction even for initially independent components,
without removing the partition's physical acceptance authority.

Portable neutral four-substep single and coupled fine fixtures: exact
zero error in all dense q, coarse history and coordinates versus separate
CPU reconstruction, one readback per article, exact state preserved
on deliberate endpoint rejection. Three adjacent native suites green.

Actual enrolled standing fixture, same recorded accepted initial
physical snapshot and portrait pack as previous qualification:
36,512 physical / 40,714 dense faces, both outer frames accepted, raw
body/self/interarticle intersections all zero. All eight final geometry
and constitutive-history hashes across two articles/two intervals
matched the prior full exact native reconstruction run byte-for-byte.
Six native outer proposals, 36 sweeps, zero faults; two earlier custom
resident occupancy placement fallbacks remain explicit. Cumulative
input 118.70 MB vs 118.66 MB; output 7.40 MB vs 7.31 MB; warm second
interval 3.36s vs 2.73s on portable native. These particular standing
components each have one accepted substep, so outer proof metadata
adds a small overhead; no speed claim. The multi-substep neutral tests
show genuine compact fine custody, not an artificial skipped history.
New CUDA bytes have not been executed on hardware.

### Exact sampled occupancy skin, including nonlinear trial contact

The original garmentBarrier now publishes the exact valid Uint8 posed
lattice, scale/origin, active measured relative-arm sections and
generation identity. Only the original bound skinObstacle (unchanged
projection callbacks) is declarative. Native occupancy interpolation,
relative approach, clipped continuous sampling, gradient projection and
each accepted nonlinear Armijo candidate reproduce the original
algorithm in Silk coordinates. The same accepted trial normals and
normal forces are combined with exterior projection in the original
once-per-sweep Coulomb rule. Rejected line candidates do not leak
contact, force, or touch order. Ordinary rigid/capsule/triangle skin
ordering remains unchanged. An identical occupancy generation reuses
the actual resident immutable field; changed geometry or arm motion
must upload exact new bytes.

Portable neutral tests use actual garmentBarrier rasterization of a
closed arm fixture and actual stepCloth, not a replacement callback.
Six individually certified loaded scenarios include static/relative
moving arm, rejected nonlinear line probes, exterior contact and two
actual accepted nonlinear projections without external correction.
Force 1.758–15.824 mN; coordinate/history error zero, measured force,
work, contact order match CPU within the existing tolerance. Repeat
fixture exercises exact field reuse. Existing actual garment/compute
contact JS tests: 10 passed, 9 enrolled-only skipped. 19 adjacent native
and guard tests: 8 passed, 11 Linux-only skipped; other native outer,
coupled and fine fixtures also passed.

Actual enrolled paired outfit (36,512 physical / 40,714 dense faces):
eight full native outer proposals, 48 sweeps, zero fallback/fault,
both standing frames accepted with zero raw body/self/interarticle
intersections. Previously two custom resident occupancy preparation
fallbacks are gone. All final positions, previous positions, coarse
and dense constitutive histories hash-identical to the earlier actual
CPU/portable mixed route. Warm 2.57s vs prior 3.36s, cold 27.22s vs
32.33s in this run, not a controlled GPU speed claim. Actual input
123.42MB includes two exact occupancy field uploads; immutable sharing
is qualified separately. Native user-specific motion/difficult loaded
dense outfit and actual CUDA hardware still require explicit
qualification; no protected user state or rented process changed.

### Coupled cut fragments and legacy reference metrics

Removed the earlier legacy multi-article compatibility exclusion.
Native cross-owner contact now uses the actual same-root and material
chart identities, exact cross-owner authored reference clearance, and
original weighted common-chart slit rule. A different garment/root
receives full original physical thickness; coincident true cut lips
cannot be separated by an arbitrary normal. Existing boundary seam
exclusion and independent material laws are unchanged.

Actual cut() neutral qualification: six same-root real fragment or
unrelated layer cases, including nonflat inherited reference geometry.
Both approached cut-lip frames accepted two substeps after a genuine
refinement (one losing branch, additional sweeps); ordered cross-owner
touch nodes and every position/history exact. Unrelated independent
materials made 34/34 actual touch nodes without losing the full
thickness rule. Maximum position error 1.88e-24m, history 1.93e-24.
The unrelated nonflat loaded case failed original CPU energy and native
energy alike; restored exact initial states. 198 native attempts,
zero helper faults or unsupported solver fallbacks, four complete
coupled outer proposals, one tiny positive reference residual retained
in original per-trial compatibility. Actual adjacent coupled/quilt
native tests passed. No hardware CUDA claim or operational changes.

### Stable centre keys for ephemeral kinematic skin trees

The original JavaScript sort computed a centre comparison with
asymmetric floating subtraction association. It could disagree on
reversed ties and did so on an actual loaded decimal subinterval.
The correction is deliberately limited to ephemeral kinematic body
hierarchies: compare the two rounded centre keys directly, with stable
ties, on both CPU and device. Persistent material BVH construction keeps
its original convention. A broader trial changed a neutral merge/replay
geometry by 23.65 nm and history by 4.50e-8; that broader change was
discarded. The scoped correction preserves the original material
ordering and the original CPU merge/replay receipt exactly.

All four original coupled control outputs (ordered contacts, force,
work, energy, retry counts) match the previous source exactly, including
the decimal moving-body four-substep case. That formerly ambiguous
case now certifies the full native coupled outer transaction (four
substeps/24 sweeps), exact CPU geometry and history. The certified
actual enrolled standing frames still have eight native proposals,
zero fallback/fault, zero raw intersections and byte-identical prior
positions, previous positions, coarse and dense constitutive history.
Four adjacent native tests and ten physical continuity/contact tests
passed. Scope is numerical ordering correctness, not fidelity reduction
or an arbitrary fallback gate. CUDA hardware qualification still pending.

### Metal shared sampled occupancy and authored rigid contact
Actual M2: original sampled arm grid and nonlinear trial acceptance, external projection/reactions/friction,8 outer intervals/48 descents; all original CPU physical assertions pass, no fault or fallback, position/history discrepancy below 1.1e-19 m. Actual authored disk, transformed compound and sampled surface: three outer intervals/18 descents, same reference acceptance. Metal compound stack is allocated from validated actual authored hierarchy depth, not a fixed recursion cap; insufficient scratch admission retains original CPU path. Shared buffers retain original geometry and numeric bytes. This remains a partial device route, not a production enable or full device interval receipt. See `benchmarks/results/textile-device-interval-20261227/metal-rigid-occupancy.json`.

### Metal original XPBD material and dense adaptive history
Actual M2 fine history: exact source-chart tangent details, weld verification and relaxation executed on GPU. 168 GPU descents, four whole native proposals, two coupled proposals, three intentional/physical rollbacks, zero helper faults or fallback. Explicit compact fine-history and independent original dense replay assertions pass. Original XPBD cut fragments (reference-metric actual case 1) accepted one certified interval with exact position/previous coordinates, constitutive discrepancy 1.54e-33, exact energy and genuine rollback. Full six-case cut run timed out at 300s; sampled stack showed real advancing native retry/legacy/self/cross commands, not a deadlocked kernel. No claim of full Metal cut performance or all cases qualified. Exact disposable benchmark supports a case selector and cleans up its own timed-out process. See `benchmarks/results/textile-device-interval-20261227/metal-legacy-fine.json`. No production activation.

### Metal native moving skin subinterval trees
Actual signed and unsigned four-substep rendered contact source: original endpoint interpolation and stable branch merge ranks, GPU bounding tree leaves/order proof; exact original force, work, accepted circumstances and positions. Signed case 24 descents, error below 1.06e-22 for constitutive history; no fallback/fault. The six-case full skin fixture exceeded the 300s benchmark timeout (not a production limit), so exact subdivided signed/unsigned cases were individually measured. Additional loaded XPBD reference cut case3 accepted two actual substeps after three iteration retries,108 descents, exact original geometry/history/energy, zero helper fallback/fault. Reports in `metal-skin-subinterval.json` and `metal-legacy-fine.json`. No production activation.

### Metal device admission, component envelope and ordered batched sweep
Actual M2 original continuous floor proof, component swept bounds reduction, shared link reach expansion, shape masks and moving capsule intervals now execute on GPU. The common Worker uses a single command buffer per physical sweep, retaining all dependencies through explicit compute fences; coupled gather/scatter and checkpoint copies use exact device blits. Scalar failure checks remain at each completed sweep; no claim of whole-trial asynchronous acceptance yet. Actual complete outer fixture (four-substep support plus 22-step rail including genuine losing retries) passed 816 descents,22 whole native proposals,24 rollbacks,zero faults/fallback; measured GPU command wall206.46s, slower than CPU for serial software FP64 XPBD. Actual coupled fixture15 attempts/162 descents/7 native proposals/5 coupled,zero faults/fallback, exact reference assertions. No production enable, no speed claim. Reports `metal-batched-sweep.json`.

### Accepted observation compaction on the common native device
Device-resident numerical reactions and rank arrays no longer need full dense copies to construct each accepted observation. The exact node-major force summation runs on device; only actually touched sparse witness rows and scalar receipt are copied, then sorted within their original groups on host. Capacity grows only to the measured accepted hit count, never a hidden contact cap; unavailable workspace preserves exact reference gather. Portable path independently checks hit bytes, force and ordering against the original reference on every qualified observation. Actual M2 26 coupled and8 occupancy compactions, exact unchanged physical assertions, 0 fallback/fault; report `metal-compact-observations.json`. CUDA uses the same native collector; real CUDA qualification awaits scheduled existing host wake. Guard closure includes new exact header. No production activation.

### Whole candidate Metal GPU command and numerical failure gate
No host synchronization between physical sweeps. Device-side gate uses the original per-sweep failure condition for all coupled owners; actual selected line searches, narrow phase, links, contacts, and envelope reductions keep their prior ordering. GPU blits preserve coupled coordinates and accepted snapshots. Actual M2 coupled 15 command batches/15 whole trials/0 per-sweep batches,162 descents,exact reference and no helper faults/fallback. Actual sampled occupancy 48 descents and fine/coupled history168, same physical oracles. Direct actual finite degenerate shell failed on sweep1 of8; remaining seven did not execute, and a valid checkpoint recovered exactly eight successful sweeps in a second GPU command. No false success or relaxed threshold. `metal-whole-trial.json` includes exact evidence. Scalar work/acceptance boundary remains host-owned by common NativeOuter; device-driven link work and local operational qualification remain next. No production activation.

### Complete numerical Metal interval receipt (benchmark-only)
Device-driven native attachment motion and positive/signed work, final link potential, whole candidate sweeps, material/contact history, coherent checkpoint copies and actual sparse touched observations all use the common numerical GPU worker. NativeOuter retains exact scalar adaptive work/rollback authority, never invents physical acceptance. A new backward-compatible receipt bit marks full-device numerical coverage only when all candidates and accepted observation collection ran on device; it survives ordinary host endpoint validation and only increments the new `metalFullIntervals` at actual external commit. Actual M2 5 complete coupled,8 occupancy,2 fine-history commits, no fallback/fault, unchanged force/geometry/history/energy assertions. Existing benchmark policy does not increment production `deviceIntervals`; an exact qualified local policy may only do so for complete committed receipts. Actual enrolled long-run and production local manifest remain unqualified, serial software binary64 legacy workload is slow. See `metal-full-numerical.json`.

### Exact parallel original XPBD material dependency layers
Only rows with disjoint mutable nodes execute in parallel; every shared vertex preserves original forward/reverse Gauss-Seidel order, every multiplier remains row-private. The immutable topology plan independently verifies order and disjointness, falls back to the exact serial GPU path if its real workspace cannot be admitted. No constitutive/precision/contact/mesh changes. Actual M2 22-step rail/outer fixture: 80.20s device command wall vs206.46s earlier (61.2% reduction; earlier run included brief concurrent neutral measurement), 84 whole trials,816 actual descents,24 rollbacks,22 complete numerical commits, no fault/fallback. Same physical checks. Loaded cut case3 exact all coordinates/history/energy; device wall5.22s vs6.26s earlier. Additional exact order proof passed the same cut again. Same shared CUDA ordered-layer source, actual hardware pending regular wake. Report `metal-legacy-layers.json`.

### Metal existing ordered continuous self-contact workspace
Metal executes the same existing CUDA candidate count/actual continuous possible-impact proof, exact prefix, material conflict layers, ordered row reduction and exact device overflow traversal. No truncation or approximate candidate geometry. Actual M2 direct pressured sewn contact (4 VF+1 EE) serial/parallel/forced-overflow positions, previous state and force exactly identical; integrated seven-contact shell error5.42e-20m, history2.65e-22, energy2.65e-20J. Full 22-step rail/outer physical fixture 61.74s device command wall vs80.20s after prior material layering (23.0% further reduction), 816 descents/84 actual whole trials/24 rollbacks/22 complete numerical commits, zero faults/fallback. Actual coupled physical fixture 5 complete numerical commits, unchanged assertions. Report `metal-contact-layers.json`. No production enable.

### Native cross-owner dependency layers and actual local-channel migration
Frozen cross-owner candidate order is unchanged; only disjoint mutable vertices project in parallel, and real touch masks are published in the original pair/node order afterwards. Actual M2 direct six touch ranks, geometry and receipts bitwise identical in serial, layered and forced overflow. Shared CUDA source uses the same plan, exact serial device fallback if workspace cannot be admitted. Actual integrated coupled five whole commits and loaded cut two substeps, all original geometry/history/contact/work assertions, zero fault/fallback; measured loaded cut wall4.21s device vs5.22s prior (same original trajectory). Report `metal-cross-layers.json`.

Actual existing trusted local MetalChannel through original textile session/2 transport: isolated neutral folded asset, fresh two intervals accepted, one complete GPU due two preexisting contact-order preparation fallbacks. Actual warm CPU→GPU transfer of the already accepted immutable checkpoint retained exact initial hash, two subsequent folded/grip-release intervals complete GPU with 60 trials/360 descents, zero faults/fallbacks. Final independent CPU geometry discrepancy8.48e-16m, sensory3.70e-15; simulated demand eviction returned to CPU with EXACT accepted state and geometry bytes. 97.50s end-to-end wall for those two intervals, so this workload remains slower on M2 and default automatic placement stays CPU. No active qualification/catalog install. Actual source/binary/asset IDs and measurements in `metal-local-channel.json`, fixture `benchmarks/device-metal-session.py`.

### Metal ordered numerical term tiling
Port existing CUDA policy: calculate/load actual per-node and hinge terms in parallel, then add or maximize in the unchanged serial reference order over threadgroup raw binary64 tiles. No floating reassociation; preserve skipped pinned terms. Actual M2 rail/outer 55.80s command wall vs61.74s prior (overall73.0% lower than206.46s serial legacy baseline), same816 descents/84 trials/24 rollbacks/22 complete device commits and original physical assertions. Coupled and occupancy exact complete receipts and no fault/fallback; direct finite degenerate first-sweep rejection and valid eight-sweep next checkpoint stable. Report `metal-ordered-tiles.json`.

### Fresh topology: exact original first-contact order without CPU physical fallback
A missing persistent material hierarchy is no longer a reason to solve a physical interval on CPU. The native device computes exact actual first-contact swept primitive bounds after its real numerical prediction/descent. One bounded-by-actual-topology metadata request returns only these bounds; existing JS V8 material comparator creates the original stable hierarchy and returns validated leaf permutations. No changed material comparator, speculative state acceptance, per-sweep exchange or direct coordinate readback. Only missing trees are initialized, existing partial order preserved; invalid metadata publishes no new cache. Actual portable normal stepCloth single, coupled and partial-tree fixture: six accepted intervals, exact original geometry/history and complete original traversal permutation bitwise, four initializations (one per missing article) and zero next-frame requests, zero fallback/fault. 18 adjacent actual portable tests pass. Metal shader compiles; actual hardware fixture pending ongoing enrolled run. No production activation. Report `fresh-order-portable.json`.

### Actual enrolled paired standing outfit, full M2 numerical execution

At native source a18e2191464299a18c28c3da3373a20f899976d0, the exact enrolled
36,512 physical / 40,714 dense triangles ran two actual physical intervals
on portable and Metal via the common body/pattern/controller entry point.
The independent cloned raw/unsigned swept/static checks were zero for both
backends on first frame. Second frame both reference and Metal retain four
subnanometer cloth thickness deficits (0.697 nm maximum), no raw crossings
or positive body witnesses. This is NOT a second strict zero-deficit pass or
a closed-solid containment test. Metal completed 8 numerical proposals,
48 descents, 3 full committed native intervals including substeps,
one rollback, zero fallbacks/faults. Matched first dense coordinates bitwise,
history <=3.47e-18; second dense geometry <=6.94e-18m, history <=2.26e-17.
Wall including independent audit: portable49.26/23.92s, Metal201.62/108.17s.
Do not automatically select this much slower M2 route, or claim loaded
enrolled, realtime, or actual CUDA qualification from these receipts.
Reproduce with `benchmarks/device-enrolled-native.py --state <frozen-state>
--pack <enrolled-pack> --device portable|metal --checkpoint <private-temp-prefix>`.
Only aggregate receipt is committed; private numeric checkpoints stay local.

### Ordered moving skin contact on both GPU backends

Frozen swept hierarchy candidates preserve all three original query
orders (cloth vertex/skin face, cloth edge/skin edge, skin vertex/cloth
face). Layers depend on every potentially writable cloth node; immutable
skin remains read-only. Independent projections compute in parallel,
then return reaction/work/touch rank receipts in original serial order.
Workspace overflow or measured allocation admission failure takes the
exact existing serial device path, never drops contact.
Actual Apple M2 direct serial/layer/overflow coordinates, reactions,
signed work and rank order were bitwise identical (3 ranks,120.858N,
0.0532065254J work). Real signed and unsigned moving surface each used
all four substeps and 24 descents, 0 fallback/fault and exact position,
force, work, touch; history error1.06e-22. Fresh order actual M2 six
full numerical intervals, four one-time metadata requests, no repeats
or fallback/fault, max 8.67e-19 error. CUDA source is common but new
hardware run remains pending scheduled regular availability.

Actual enrolled moving-skin layer comparison at 29fa543a uses the same
frozen state/pack and reference as a18e219 above. Two physical intervals
accepted, three full device substep commits, eight proposals/48 descents,
no fallback/fault, exact same independent witness counts. Dense
positions/history exactly the same errors as prior Metal (first
coordinates bitwise, second 6.94e-18m; history max2.26e-17).
Cold total66.46s vs201.62s (-67.0%); next52.64s vs108.17s (-51.3%).
The second independent audit took28.14s, concurrently running a portable
loaded fixture, so wall comparison is conservative rather than an
isolated speed benchmark. Native solve 35.31/23.18s; actual cumulative
kernel time202.07/296.11s prior vs72.22/91.22s current. Peak retained GPU
buffer bytes303.8MB prior vs414.7MB current. Existing first zero-deficit
guard passed; second same four baseline 0.697nm thickness deficits.
The M2 remains slower than portable and no automatic deployment/backend
selection is made from these two standing receipts.

### Actual enrolled controlled load and release, exact current skin-layer source

Same frozen actual body/fit and dense adaptive outfit as above, source
29fa543a, actual native fingertip radii and shared handContact kernel.
Portable selects one actual clear material address (clearance6.67mm
to the body) and Metal reuses it. Controlled two 1mm tangential probe
displacements then release, not autonomous hand reach. Both portable
and Apple M2 completed two standing, two loaded and one release
intervals (six full Metal numerical commits including accepted substeps,
14 proposals/84 descents), no rejection/fallback/fault. Both pulls
retain three actual handles, five actual touched hand nodes, bitwise
identical per-handle force, slip and capacity (0.0269568/0.00735058N
total capacity); release zero handles and hand contact.
Dense coordinate errors <=1.11e-16m. Actual raw body/self/inter-article
crossings zero and unresolved work0; small positive independent swept
reference deficits remain on both: maximum body0.0303µm, cloth0.000339µm,
so this is not a strict zero-positive-thickness result. Mac portable
wall7.35/6.57/7.67s loaded/release versus Metal21.70/22.78/25.99s.
Reproduce exact `benchmarks/device-enrolled-native.py --loaded
--probe-address <private-temp-address> --reuse-probe` on the Metal run
after the matching portable run (omit reuse when selecting). Original
physical state/pack and raw numeric arrays remain local. Actual
autonomous grasp/reach and operational production device selection are
not inferred from the controlled material load. No active deployment.

### Native device scalar adaptive trial acceptance receipt

The original NativeOuter still owns the recursive checkpoint/rollback
branch, while numerical energy and actual link/skin/capsule work are
now reduced in exact owner order on the numerical device. Driven
attachment work is enqueued before the candidate without a separate
result download; final link potential and per-owner reaction/energy
terms produce one scalar residual receipt after the candidate. No
per-sweep host checks or coordinate readbacks; no change to the actual
branch/tolerance/accepted geometry. Portable reference suite passed.
Actual M2 coupled5, fine2, sampled occupancy8 complete numerical
intervals passed all original physics assertions, zero faults/fallbacks.
Whole trial commands15/20/8, scalar receipt batches14/16/8, actual
per-sweep batches0 in all three. Scalar receipt batches are separately
reported rather than falsely counted as sweep synchronization. The
existing neutral CUDA guard now permits only its exact fresh-order
fixture and existing skin/cut case selectors, with unchanged pinned
source/primary-resource fence. No new GPU use during scheduled sleep.
Reports metal-outer-scalar-{coupled,fine,occupancy}.json. The host
adaptive recursion/control and physical acceptance at the existing
JS boundary remain explicit; no assertion of fully GPU-owned scene.

### Colocated actual renderer callback custody

The existing signed/unsigned surface and adaptive fine callback is
reconstructed from its exact current authored topology/geometry and
Float64 history on the same execution host. Its ordinary endpoint
validator remains the authority: device result is provisional until
actual renderer verification and matching commit receipt. A deliberately
rejected trial restores its exact prior checkpoint; no speculative
accepted sensory or material evidence. Native numerical proof is
required, otherwise exact CPU fallback remains available. No local
callback asset or single dependent request is permitted in the ordinary
WAN batch route. The isolated local-only HTTP parser now uses the
existing declared numerical channel allocation (one quarter), rather
than the unrelated 32 MiB WAN envelope. A 49 MiB compressed/decoded
neutral input passes the actual parser with a 512 MiB reservation;
the original WAN limit rejects the same message.

Actual M2 neutral browser callback: one rejected and one accepted
candidate, original endpoint validation, bitwise CPU geometry, actual
reaction/work, four native substeps/24 descents, no fallback/fault.
Actual enrolled renderer body.updateAsync and shared garment callback,
two accepted material/body intervals after the first coarse candidate
was genuinely rejected and rolled back by the original geometry
validator. Complete wall 83.24/37.93 s, zero native fallback/fault;
raw body/self/inter-article crossings zero, body thickness deficits
zero; second interval same four subnanometer cloth deficits as earlier
canonical CPU witness (maximum 0.6974 nm). Dense render faces 40,714;
physical 36,512 once accepted. Initial exact local asset 49.46 MB,
replacement full affected chart 38.83 MB, steady input 9.55 MB.
All helper processes retired. The previous exact MetalChannel neutral
warm two-step fixture also passed with a single fresh-order init,
zero fallback/fault, exact demand eviction. See local-callback-*,
local-browser-*, metal-fresh-local-channel.json. This is explicit
qualified whole-host configuration only, not production auto
selection; it does not yet cover the legacy wardrobe callback and
room/wardrobe cross-clock outer interaction. No actual new CUDA test
or active catalog change during scheduled sleep.

### Actual sampled wardrobe and room/wardrobe cross-clock execution

The original sampled skin lattice, moving arm sweep and particle
projection now share one implementation between the enrolled renderer
and the same-host worker. Only the exact measured occupancy bytes and
arm sections are serialized; arbitrary callback code remains prohibited.
The actual legacy wardrobe async body path and room sceneSolver both
invoke the existing local candidate custody. The host's verified
numerical allocation subtracts the device reservation; no arbitrary
WAN transport deadline is used for colocated Metal work, but the
existing primary-demand/resource watch still revokes it immediately.

Actual neutral sampled arm fixture: M2 one rejected/one accepted,
geometry error 5.05e-29 m, force 0.0109142059 N, no fault or fallback.
Actual enrolled legacy Pink fixture: two full Metal intervals and
original renderer acceptance, 230.63/55.71 s vs CPU 4.30/4.00 s.
This older wardrobe geometry is *not* independently body-clear:
raw body/self counts match exactly (1435/284,1389/323), body-thickness
counts569/369 and maximum depth matches within 4.72e-11 m; cloth
positive-witness counts differ (CPU535/544, Metal545/579), maxima
match to about 1e-16 m. No claim of repaired legacy geometry or identical
tiny witness distribution. Original physical callback/fallback retained.

Cross-clock correction now uses the common native cross-owner contact
law, exactly ordered VF/EE traversal and actual device-side early stop.
It does NOT advance time, apply gravity, or change strain/elastic state.
Only exact initial material-order metadata is exchanged; all six possible
ordered physical passes run in one device batch, with no per-pass
readback. The actual original CPU law's contact-only scalar receipt,
touch ranks and independent two-owner rollback remain intact. Portable
and M2 three neutral cases: bitwise position, previous position and
history, exact positive contact counts 135VF+14EE and 365VF+858EE,
identical impulse/max correction/energy, two passes, zero faults.
Rejected writeback restores both physical participants. The existing
renderer-owned two-phase local HTTP route now accepts cross-clock only
with a separate truthful native receipt and elapsedSeconds=0, preserving
the actual shared wardrobe tactile/contact dictionary identities. Actual
sceneSolver room cut+wardrobe fixture: cross-clock 102VF+114EE with exact
impulse and energy; full geometry difference 1.33e-23 m, actual accepted
and rejected body writeback tested. One ordinary room interval requires
original CPU fallback after native outer rejection; the next ordinary
room interval and both cross-clock candidates complete on M2. No false
claim of full device-resident room integration for that first trial.
The underlying accepted-state delta now hashes immutable pinned bytes:
mutable contact maps no longer corrupt checkpoint/delta bases, and
restoration copies contact/material records, including dense history.
49 Python tests (40 pass,9 platform skips),59 JS (51 pass,8 skips);
reports local-browser-{occupancy,legacy-enrolled,room-cross}-metal and
metal-cross-clock. CUDA diagnostic adds only exact pinned neutral
cross-clock fixture; no waking the scheduled rental.

The actual native wardrobe world-space adapter owns a separate
worldStart sweep. The local contact-only codec accepts it only when
every original measured worldStart vector is exactly the temporary
previous endpoint already installed by coupleSurfacesSteps. It does
not transfer or synthesize a second sweep; the ordinary WAN asset
continues to reject externally owned sweeps. The actual sceneSolver
fixture now exercises that same worldStart ownership, with unchanged
cross-clock geometry/positive-contact/rejected-writeback evidence.

The first ordinary room candidate was not a physical failure: original
CPU and native measured the identical 1.703933154338533e-32 J positive
roundoff residual (initial6.564e-32/end8.268e-32), within the existing
1e-8 J signed full-interval work tolerance. Native had added an exact
zero local-residual admission/commit predicate not present in the
actual original CPU acceptance. The native receipt now carries the
real local unresolved sum, and the original caller's existing net
work, reconstruction, exhausted-resolution and independent endpoint
checks are unchanged; no energy tolerance increased. Both ordinary
room intervals and both separate contact-only corrections now produce
genuine Metal receipts, retain the actual positive residual exactly,
and match the CPU's geometry and measured contact/energy. Rejected
ownership remains independent and draws no accepted physical state.
Ten focused Python tests and actual existing M2 outer regression
also pass with zero faults/fallbacks. Exact report updated.

### Explicit same-host qualified device trial

The owner's existing automatic placement remains the default. Style/Fit
offers a separately persisted physics-device trial, independent from
image/LoRA/rental settings. It never starts/rents a provider, and a
long in-flight physical trial retains its current owner and endpoint;
the next physical boundary sees the new preference. Only the trusted
local renderer route can ask for numerical candidates. The exact
verified same-host device source/binary and primary/resource guard
still control actual admission. A trusted host binds each dynamic
geometry asset's actual SHA at session admission, rather than
incorrectly demanding the initial benchmark asset hash for every
future pose. The ordinary automatic qualification/asset policy and WAN
batch protocol stay unchanged; a separate local-only catalog contains
the device trial, not the active rental catalog. Actual device receipts,
candidate rejection and CPU fallback are distinct owner status.

A real existing MetalChannel (not the unguarded native benchmark
harness) admitted the dynamic neutral signed moving skin asset and
completed one genuine rejection/rollback and one actual full Metal
interval with original endpoint custody. Exact positions and previous
positions, history difference 1.059e-22, same contact nodes and force,
raw body/self/between crossings0, both CPU and Metal have exactly two
positive signed thickness witnesses with identical max11.553760119nm;
cloth deficits0 both. As the original reference has those exact same
residuals, the explicit-only qualification admits parity without an
invented absolute-zero barrier; existing automatic strict policy is
unchanged. Actual elapsed775.2ms vs CPU21.4ms, measured helper RSS
26,951,680 bytes during this neutral fixture,512MiB native allocation
reservation and1GiB host reserve,4GiB existing total allocation. No
fault/fallback, all helpers retired. This is not a performance claim
or general guarantee against every physical failure. Verified original
native callbacks and CPU fallback remain the authority.

### Guarded target NVIDIA qualification entry

The existing retained-rental neutral device guard now admits only
three exact fixed colocated-native case selectors (unsigned skin,
signed skin, dense constitutive history). It invokes the *actual*
worker's shared protocol dispatcher and checks exact accepted-state
delta bytes, rejection/rollback, repeated candidate hash, stale
receipt denial, true full-device interval and original independent
CPU reference. All three portable cases passed bitwise geometry and
fine history (where applicable), no fallback/fault. The same fixed
guard supports two explicitly owner-authorized actual enrolled
physical-only packet selectors by exact manifest digest, not arbitrary
file/path or caller program. This numeric packet contains only the
necessary current material/topology/skin/fine history and matched CPU
accepted reference, not portrait assets or user content. The actual
NVIDIA test is separately qualified on the retained device. No claim
of hardware completion from portable results.
