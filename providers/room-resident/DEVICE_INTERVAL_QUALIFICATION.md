# Variational GPU intervals on PR 362

**Release decision — retain the exact CPU solver for the resident.** CUDA executed accepted sewn-chart intervals on the existing 2080 Ti. There is no qualified full-room GPU release. The production kernel, renderer placement and resident data were left alone. This report supersedes the scope of the earlier [device shell experiments](TEXTILE_DEVICE_SOLVER.md) and distinguishes them from the current session path.

## Baseline and hardware

The starting point was adaptive side `d970578b0777875346a31e26202b582af7dcbf34`, gold `32f64caca3e3b0d63e4cfc3b4460ab8d188a30ba` and remote CPU kernel `fe6554fdcff0d150cb8378bc01b1435350d355950e33c97633561d54e7b66fd8`.

* [Candidate-only measurements](TEXTILE_GPU_QUALIFICATION.md) at `43fa4031` showed a folded grip and release regression from 2,202.85 to 2,301.20 ms on M2 and 2,709.28 to 3,163.80 ms on the rental. The CPU still handled the nonlinear solve.
* The enrolled comparison at `d278a085` kept 42,096 visual triangles and 20,080 resting physical triangles. The first two solve times were 3,502 and 3,207 ms dense versus 1,794 and 1,840 ms adaptive. The second complete update was 5,738 versus 3,871 ms. The controlled second loaded solve only improved from 3,138 to 3,002 ms. Probe capacity changed from 0.00175083 to 0.00191032 N. The adaptive dense body overlap reached 0.013718 mm. A low crossing count cannot certify the loaded surface.
* The co-located host measurements at `300118f4` recorded 24.572 s for a first physical update including 15.507 s for the body and 9.031 s for room materials. Sensory preparation took 1.055 s. The separate renderer took 6.751 s to draw and 1.681 s to encode. None of the new neutral panel timings measures this entire sequence or proves recovery from the reported 45-minute stall.

Only existing instance 68365294 was used. NVIDIA reported compute capability 7.5, driver 595.91.07, driver API 13020, runtime 12080 and nvcc 12.8.93. The remote build used `-arch=sm_75 -O3 --fmad=false -std=c++17 -x cu`. The auxiliary process ran through the existing admission lock, inherited pipes, restricted Node runtime, identity fences, deadline, memory accounting and temporary isolated working directory. See [the recovered hardware report](CUDA_CURRENT_RENTAL.md) for the earlier shell and 4 vertex–face plus 1 edge–edge control. The new session guard retains its original occupancy policy for legacy catalogs.

The earlier ~5.07 GB reading was virtual address space. The same helper had roughly 109 MB resident memory and 158 MiB device usage. Applying a 4 GiB physical budget as an address limit excluded it. New releases account for process mappings, measured resident memory, live solver buffers, CUDA device memory and reserved primary headroom separately. They also bind source closure, helper hash, hardware UUID, driver, session asset, positive accepted time, physical receipts and actual wall benefit. A shared release additionally needs exact primary identity, boot and lease, allocation and non-regressing measured primary p95. No such certificate was installed. Idle sampling does not establish concurrent inference latency.

## What the device owns

The persistent binary64 worker uses the variational constitutive law. It keeps welded topology, material coefficients, inverse mass, previous and current positions, per-face history, incidence lists, contact BVHs, friction workspace and candidate / accepted buffers. Velocity is implicit in the two position frames and the preceding interval. A complete interval includes prediction, membrane and signed hinge gradients, ordered node assembly, Armijo trials, fixed-stencil seam and grip projection, swept sewn self-contact, supported rigid boxes, floor friction, history and energy. Its stream uses the device's lowest priority. It sends no per-sweep readback or individual WAN requests.

The ordered tile reduction preserves the sequence of floating-point additions. The later empty-sweep check tests the full continuous collision predicate. If no pair can touch the unmodified geometry, there can be no first modifying projection. If even one pair can touch or has uncertain time of impact, the entire ordered candidate set is retained. Capacity overflow executes the exact device traversal. It never truncates candidates.

The session keeps CPU authority for input preparation, outer energy and work balance, geometry validation, subdivision and retry, reconstruction, ownership and commit. The host still receives candidate positions, previous positions, history and contact results at the interval boundary for that verification. The GPU commits only after validation. The current adapter accepts a single eligible sewn shell with established contact ordering. It falls back for multiple coupled articles, moving skin callbacks, nearby capsules and arbitrary colliders, detailed attachment samples, pinned and reference-position meshes, and unsupported refinement or retries. An absent tree first establishes traversal order on CPU. Cutting and sewing operations still rebuild topology on CPU. Adaptive reconstruction and device installation both invalidate stale state. These boundaries leave the current dynamically fitted pair, the full quilt and native hand interaction on CPU. They are the main limits on production coverage.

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

The [16,200-face run](benchmarks/results/textile-device-interval-20261227/cuda-parity-837811ba.json) took 3,374.37 ms on CPU and 1,470.84 ms on CUDA across 41.667 ms of accepted simulation. This gives 0.012348 and 0.028328 accepted seconds per wall second respectively, a 2.29× speedup. The grip arm had zero measured differences. Only the sliding support force differed, by 1.032e-11 N. This is still far below real-time simulation.

The guard maintained the same 16 GiB free reserve and 320 MiB helper limit throughout that retest. Peak sampled utilization was 19% and the helper used 228 MiB on the device, 116,289,536 bytes of resident host memory and 3,029,422,080 bytes of virtual space. Of 1,121.22 ms measured across the worker boundary, setup accounted for 535.68 ms and CUDA event time for 417.66 ms. The same hardware run accepted five box intervals and handled the unsupported custom projector on CPU. Four CUDA intervals were committed on the stiff-grip control, two candidates discarded and 168 CPU retry trials counted separately. The primary allocation was unchanged. Cleanup of both the previous aborted trial and the retest was confirmed.

For 20,000 faces at `615269c9`, the combined throughput was 0.011352 simulated seconds per wall second on CPU and 0.010396 on CUDA. The 4,008.01 ms CUDA path included 3,558.31 ms at the worker boundary, of which 676.94 ms was first-use setup and 2,638.41 ms was device event time. The remaining 242.96 ms includes packing, local pipe I/O, data copies, launches, synchronization and decoding. Those subcosts were not individually timed. The pipe carried 19,858,616 request bytes and 10,513,432 response bytes across two uploads and ten trials. These counts are local protocol traffic, not PCIe counters. The Node process used 5,542.1 CPU ms on the reference and 2,059.4 CPU ms with CUDA. Device utilization reached a sampled 73%, device usage 248 MiB, solver buffers 82,301,932 bytes, helper RSS 117,882,880 bytes and virtual address space 3,064,270,848 bytes. The primary retained 5,248 MiB and free memory returned to 16,750 MiB. Sampled utilization can miss short runs.

Grip, slip, work, history and position differences were zero on the large grip arm. On the large floor arm the maximum difference was 1.39e-17 m for previous positions, 1.33e-11 N for force and 9.81e-25 J for kinetic energy. At `837811ba` the 288-face throughput increased from 0.226794 to 0.559958 simulated seconds per wall second with 30.79 ms of device time across all ten intervals. The next 20,000-face run stopped under the protected memory guard. No timing or clearance result is credited for that arm. The original combined guard error cannot distinguish helper allocation pressure from remaining primary headroom. They are now reported separately.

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
## Reproduction and remaining work

The [measurement directory](benchmarks/results/textile-device-interval-20261227) contains per-frame times, forces, slip, work, error maxima, CPU usage, resource samples and source identities. The [earlier Metal measurements](benchmarks/results/textile-metal-precision-20261227) include M2 and CPU controls. The camera roll, model pack, private state and geometry traces are excluded.

Run the neutral tests from the provider directory with the pinned Node dependencies. The portable control is compiled from the same source as CUDA with FP contraction off.

```sh
node --test --test-concurrency=3 tests/*.test.mjs
PYTHONPATH=.:tests python3 -B -m unittest test_variational_session test_device_interval_guard test_device_rollback test_device_box test_textile_device_install test_textile_gpu_guard
c++ -std=c++17 -O3 -ffp-contract=off native/textile_gpu/solver.cpp -o /tmp/room-variational
node benchmarks/device-contact-parity.mjs /tmp/room-variational
node benchmarks/device-shell-parity.mjs /tmp/room-variational 70
```

For a supervised current-rental replay, the owner trial receives its pinned installation and budget via standard input to `benchmarks/device_interval_guard.py`. Select `fixture` from `interval`, `box` and `rollback`. For the first use `grid=12` or `grid=100` to reproduce 288 or 20,000 faces. The prior runs used the same two dimensions through the exact fixture replacement described in their receipts. A guard refusal is a failed admission. The benchmark policy is never an operational qualification. See [session staging](TEXTILE_REMOTE_SESSION.md) for the device binary, workload digest, primary identity and fallback contract.

The selected Linux test set passed 86 JavaScript tests with one private-enrollment test skipped and 45 Python tests including the renderer-only HTTP endpoint. The physical worker and runtime changes through `03b1601d` were read back from GitHub and matched the 47 expected blob IDs. The last measured device implementation is `837811ba`. Newer CPU placement, diagnostic, guard and profiling edits require a new exact release manifest and matched evidence before activation.

The release still needs the following work.

1. Port coupled moving signed skin, detailed hand probes, capsule reactions and inter-article constraints, including ordering, slip and measured work. Integrate adaptive promotion and all fine history into a persistent multi-article device session. Ensure the retry tree and accepted boundary do not require host candidate readback at every physical interval.
2. Compare the same enrolled cut, quilt, articulated motion, loaded release and cut/sew histories against CPU over identical accepted time. Verify signed clearance, swept contact, dense positions, material work, history and sensor receipts on every boundary. A failed placement, altered grip, uncertain clearance or CPU fallback cannot qualify the GPU route.
3. Measure primary demand and preemption, stable warm and cold throughput, tail latency and host synchronization in a guarded same-workload trial. Repeat hardware checks against the final release hashes. Keep the Mac as sole authority until the full hardware renderer and host-local observations pass together.
