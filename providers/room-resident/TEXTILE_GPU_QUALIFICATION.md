# Resident interval transport and GPU qualification

PR [362](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/362) · 27 December 2026, Boise

**Keep CPU selection for the measured workloads.** Grouping intervals removes the per-step network dependency. Metal and CUDA both ran inside the real contact solver and reproduced the CPU trajectories. Neither forced backend lowered mean wall time in the final comparisons. No live runtime, installed catalog, GPU allocation policy or rental was changed by this work.

The [second M2 CPU report](TEXTILE_SECOND_M2.md) at 2ac9a9ed already covers the initial enrolled trials, placement, saved quilt, accepted simulation, cuts, grips, seams and shell investigation. Its comparisons and the older ordered-scan measurements use different numerical baselines. This follow-up measures the incremental transport and device paths separately.

## Transport

The starting head was `1c55ab70029806692c6de6045c82439f2d578d8e`. A parallel worker supplied the coherent transport in 42401de3, integrated through 097146d5. This assignment verified that implementation and added the following changes.

- `089af844920584a9b97ece37752179662f8b1d62` closes the per-step path at the service, owner channel and rented guard. It also requires the exact parent body frame, state hash and accepted physical report. Legacy single-frame callers use local compute or fail closed on a remote-only channel.
- `08e325710844aa9cfc8cb7af59e82242279636b4` removes the renderer step sender and handles passive workshop and quilt motion together. It uses the actual catch-up clock, disposable tool state and interpolated collision geometry. Only the shared known prefix is eligible. Changing commands, dependent grips or local feedback stay local. Each receipt is checked against the still-live ownership, preceding material state, current input, contact order and cross-clock swept overlap before application. Accepted intermediate presentation remains available.
- The real renderer test advances one local frame and two three-frame batches, with a moving limb, a tool, a workshop article and a quilt. All seven frames match local outcomes. The worker receives one plan and one commit per batch, four calls after initialization. An independent six-frame test reduced 12 sequential protocol exchanges to **two**, preserving all six physical receipts, tactile readings and final geometry. A lost acknowledgment keeps the owner checkpoint unchanged. The first rejection ends a plan and cannot earn elapsed physical time.

The owner still receives ordered, lossless intermediate deltas in one response, for exact adoption, interruption and recovery. Bytes can scale with plan length. The remaining two exchanges are a candidate and a fenced group acknowledgment. The test measures call count. The device experiments below exclude WAN time. Neither establishes a live frame rate or a WAN speedup.

The parallel [transport measurement](benchmarks/results/textile-batch-transport-20261227.json) added in edaf0e75 supplies a separate WAN comparison. For 12 accepted intervals (0.266667 simulated seconds), the existing rental fell from 24 to two exchanges and 19.802 to 8.176 seconds wall time, a 58.7% reduction. Direct Mac CPU execution took 4.306 seconds. That still makes local execution preferable for this interactive workload. The separate renderer acceptance receipt stays on Mac loopback and adds no worker round trip.

## Numerical implementation

`d8d4afe9ab40cbb25f0733cb0b96976eb61dbbc1` adds a persistent device process with one shared native protocol. A dispatch carries the swept point and edge queries and their ordered triangle and edge trees together. The helper retains its pipeline, streams and high-water buffers across dispatches. The solver keeps the material state on the host and refreshes bounds for each query batch. Metal uses shared buffers. CUDA uses a low-priority stream, pinned host memory and reusable device allocations.

Both implementations transform finite Float64 bounds to monotone integer keys. The mapping normalizes signed zero, reverses the negative ordering and drops low bits. Ties can admit extra candidates. All returned bounds undergo the original Float64 overlap and incidence checks before contact. Overflow repeats that entire query on the CPU. Projected contact, material and seam evaluation, integration, acceptance, retry order, energy accounting and tactile forces still use the original CPU solver.

`1a29aa9aad2ad5e85ad8269952fc5568c32718a9` adds full gap checks before any mutation and completes guarded placement. An injected, well-formed empty result on a warm scan previously escaped a sampled audit and altered the accepted state. The final adapter proves every skipped subtree disjoint or order-excluded. It disables a faulty device and repeats the untouched traversal locally. Ten warm-response fault and overflow scenarios reproduce the CPU state through commit and final geometry. The two hardware smoke tests each exercised 944 queries, 157 overflow rows, 4,838 exact hits and six conservative extras.

## Final paired comparisons

Each row uses fresh CPU, GPU, GPU, CPU processes on one host. Time is the mean per full plan including the first device dispatch, packing, communication with the local helper, synchronization, receipt validation and commit. Initialization before the plan is recorded separately. The fifth arm is a single adaptive scan-policy observation with the device made available for the experiment. It is excluded from the paired means. Capacity admission and WAN transfer are outside this clock.

| Workload | CPU ms | GPU-assisted ms | Change in wall time | CPU → GPU accepted seconds per wall second | Adaptive ms |
|---|---:|---:|---:|---:|---:|
| [M2 folded grip and release](benchmarks/results/textile-gpu-20261227/metal-verified.json) | 2,202.85 | 2,301.20 | +4.46% | 0.06053 → 0.05794 | 1,955.20 |
| [M2 moving sewn layers](benchmarks/results/textile-gpu-20261227/metal-layers-verified.json) | 335.27 | 413.35 | +23.29% | 0.26513 → 0.21505 | 301.56 |
| [2080 Ti host folded grip and release](benchmarks/results/textile-gpu-20261227/cuda-verified.json) | 2,709.28 | 3,163.80 | +16.78% | 0.04921 → 0.04214 | 3,172.00 |
| [2080 Ti host moving sewn layers](benchmarks/results/textile-gpu-20261227/cuda-layers-verified.json) | 524.84 | 851.05 | +62.15% | 0.16936 → 0.10445 | 708.90 |

The neutral folded twill has 578 vertices and 1,056 faces. Six accepted intervals advance 0.133333 s. The two layered sleeves have 336 vertices, 576 faces and two seams. Four accepted intervals advance 0.088889 s. Across all five arms of the four final comparisons, the worker accepted 100 frames and the adapter checked 289,737 queries. All per-frame physical and final state hashes matched within each host and workload. Exact cross-architecture bitwise equality is not assumed.

### Accepted interval compute latency

Nearest-rank p50 / p95 / p99 in ms for worker computation, pooled across the two forced arms per backend. With fewer than 20 accepted intervals per cell the last two ranks both describe the observed maximum. These timings exclude owner transfer and do not estimate long-run tail latency. The plan comparison captures elapsed time. Per-process CPU and allocation breakdowns were unavailable for these device arms.

| Raw run prefix | Intervals per backend | CPU | GPU-assisted |
|---|---:|---:|---:|
| metal | 12 | 310.8 / 605.2 / 605.2 | 312.8 / 714.2 / 714.2 |
| metal-layers | 8 | 37.6 / 206.9 / 206.9 | 54.4 / 241.9 / 241.9 |
| cuda | 12 | 393.4 / 586.7 / 586.7 | 446.8 / 807.4 / 807.4 |
| cuda-layers | 8 | 43.5 / 222.7 / 222.7 | 57.0 / 583.8 / 583.8 |

On the folded test the mean Metal kernel took 3.00 ms across all dispatches, while packing through return and verification cost 389.02 ms. CUDA took 1.75 ms and 461.61 ms respectively. The largest remaining acceleration opportunity is reducing those boundaries and doing more work per transfer. The adaptive Metal sample was faster than the CPU mean on both workloads. Shared load, cold compilation and the small sample preclude a reliable speed claim.

The [raw directory](benchmarks/results/textile-gpu-20261227) retains ten earlier diagnostic comparisons, including 12-frame tests and repeats. These used the earlier sampled check and must be kept separate. The initial M2 layered measurement changed from 35.2% lower wall time to 71.6% higher on repetition. The original CUDA 12-frame result was 4.75% lower. Neither is a final qualification result.

## Selection and operational boundaries

- Ordinary browser CPU execution remains available with no helper or rental. Independent eligible intervals can use a prewarmed worker. Per-topology placement compares elapsed delivery time including transfer and adoption, amortizes handoff and returns to local execution on a loss. The worker separately prices CPU traversal against full device-boundary cost by query-size bucket, periodically rechecking a slower device with increasing backoff.
- Production requires an owner-approved catalog with matching source and binary digests, exact ordered outcomes and a same-workload elapsed-time benefit. Metal admission uses the named Apple processor, a verified helper under `catalog/gpu/<sha256>` and model, image and caption demand checks. A comparable faster rental owner measurement can displace local Metal. Without comparable rental evidence the local qualified candidate takes priority. The adaptive policy checks the realized cost.
- CUDA eligibility requires an exact installed helper under the existing rental runtime's `gpu/<sha256>`, matching GPU UUID and driver, spare measured capacity and no other compute process. Shared primary preemption, deadline, process identity, RSS, thread and memory limits remain in force. An absent or losing device entry leaves the ordinary CPU worker. Both workers receive only inherited pipes. No device path is accepted from renderer input.
- The existing rental was an NVIDIA GeForce RTX 2080 Ti with a primary model resident. The isolated tests monitored spare capacity. One CUDA repeat stopped on a primary-memory change, was discarded and ran again after the lease and idle condition were rechecked. The production guard is stricter and would decline that occupied device. Measured helper virtual memory reached about 5.07 GB despite only about 109 MB RSS and 158 MiB auxiliary device memory. The current 4 GiB session ceiling also excludes that configuration. No limit was raised.
- The [source and admission record](benchmarks/results/textile-gpu-20261227/runtime.json) includes 23 staged files plus two binary identities on each host and confirmed removal of both temporary directories. The hardware snapshot used the numerical sources from d8d4afe9, the final `textile_gpu.mjs` from 1a29aa9a for the four verified runs, and the earlier `web/room_fabric.js` from 089af844. That last difference is confined to renderer scheduling. The isolated worker imports its mesh and collider routines. Current renderer adoption and the production admission guards were tested separately. Live viewport, persisted quilt throughput, garment fit and full GPU integration of the nonlinear solve remain unqualified.

## Reproduction

Run in `providers/room-resident` with the pinned Three.js dependencies. The offline checker reads all saved measurements and compares the native, source, device, acceptance and receipt records. At the measured selector revision 1a29aa9a, 189 JavaScript tests passed with nine environment skips and all 26 focused Python tests passed. The integration results below cover later work.

```bash
npm ci
python3 benchmarks/verify_textile_gpu.py
node --test --test-concurrency=3 tests/textile-*.test.mjs tests/textiles.test.mjs \
  tests/unified-quilt.test.mjs tests/{wardrobe-textiles,native-fitted-lower,paired-branch-contact,compute-contact,native-contact-client,garment-contact,lower-ring-contact,accepted-material-presentation,physical-continuity}.test.mjs
PYTHONPATH=.:tests python3 -B -Werror -m unittest test_textile_gpu_local \
  test_textile_gpu_native test_textile_gpu_guard test_textile_gpu_fallback \
  test_textile_session_endpoint test_textile_adaptive test_textile_session \
  test_textile_batch test_textile_batch_fence
```

For exact hardware replay, use a disposable source copy. The following starts at the final measured selector commit and restores the earlier renderer wrapper in that copy. Copy the two GPU benchmark scripts and numerical closure only. The recorded versions are Node 25.9.0 on the M2 and 24.22.2 on the rental with Three.js 0.180.0. Use the existing rental admission and primary-preemption supervisor for CUDA. The comparison script itself has no provider APIs. Only neutral synthetic inputs are generated.

```bash
# From repository root
tmp=$(mktemp -d)
git archive 1a29aa9a:providers/room-resident | tar xf - -C "$tmp"
git show 089af844:providers/room-resident/web/room_fabric.js > "$tmp/web/room_fabric.js"
cd "$tmp"
npm ci
src=native/textile_gpu/candidates.cpp
if [ "$(uname)" = Darwin ]; then
  xcrun clang++ -O3 -std=c++17 -x objective-c++ -fobjc-arc "$src" -framework Foundation -framework Metal -o metal
  device=metal
else
  nvcc -arch=sm_75 -O3 -std=c++17 -x cu "$src" -o cuda
  device=cuda
fi
python3 -B tests/test_textile_gpu_native.py check "$device" "./$device"
python3 -B benchmarks/textile_gpu_session.py "$device" "./$device" 6
python3 -B benchmarks/textile_gpu_layers.py "$device" "./$device"
```

## Integration after the device measurements

The [test record](benchmarks/results/textile-gpu-20261227/integration.json) distinguishes the pinned hardware code, CPU control and subsequent integration. The stricter energy-work check in 5302e719 produced eight failing tests. All eight reproduced on the earlier CPU-only batch tree with just the energy-work change applied. The updated transport tests in edaf0e75 separate the overlapping support rejection from a valid trajectory. Both cases now pass. Seven failures remain in intermediate presentation, impact, refinement, stitched cutting, gravity and support, machine sewing and split grips. No physics threshold or acceptance criterion was changed here.

The new guard in `50a3e00a1738c8ece9efb7653b58569a79a24789` keeps all rows local if any needs the sewn endpoint callback introduced in 689b78d7 or local reconstruction. It also forwards the actual quilt clock through joint workshop adoption. The renderer records the adopted prefix once on loopback, including a terminal rejection when applied. Two accepted batches produced two local receipts at steps four and seven, preserving the four worker exchanges. The combined source under test has 186 JavaScript passes, nine environment skips and the seven control failures listed above. All 28 focused Python tests pass. The device measurements remain specific to their staging hashes.

A separate Linux check at 50a3e00a reran the five arms for [folded](benchmarks/results/textile-gpu-20261227/integrated-folded.json) and [layers](benchmarks/results/textile-gpu-20261227/integrated-layers.json) using the portable C++ implementation of the device protocol. All 50 accepted frame receipts and 143,763 candidate queries agreed with the CPU. This checks later solver integration without claiming device timing for the new code. The parallel sewn-shell update c2c43738 arrived after this check. Its changed kernel requires separate hardware qualification.

```bash
# In providers/room-resident at 50a3e00a with dependencies installed
c++ -O3 -std=c++17 native/textile_gpu/candidates.cpp -o /tmp/textile_candidates_integrated
python3 -B benchmarks/textile_gpu_session.py portable /tmp/textile_candidates_integrated 6
python3 -B benchmarks/textile_gpu_layers.py portable /tmp/textile_candidates_integrated
```

**Post-integration check at `94cb8a3ccf11dae2413a8a9d42f39e6420143729`.** The full JavaScript suite recorded 187 passes, nine environment skips and six failures. The concurrent impact test now checks successful refinement and work tolerance, and passes. The other six failures above all reproduce in the CPU control. The numerical changes after the device trials have no qualified GPU catalog entry.

To reproduce the control from repository root, prepare a fresh worktree and use the same Node runtime and dependencies as above.

```bash
control=$(mktemp -d)
git worktree add --detach "$control" 097146d56c3393261c4c7cddd834e9ccc6e0fc33
git diff 1a29aa9a..5302e719 -- providers/room-resident | git -C "$control" apply -
cd "$control/providers/room-resident"
npm ci
node --test --test-concurrency=2 \
  --test-name-pattern='actual room accepts intermediate|cut fragment can resolve|a stale refinement can|consecutive strokes through|live scene generator|gravity, support and material|machine needle needs|two separate grips' \
  tests/{textile-shell,accepted-material-presentation,textile-impact,textile-remote-client,textile-scene,textiles}.test.mjs
```

## Runtime inventory

Relative to the integrated batch baseline 097146d5, the complete runtime changes through 1a29aa9a are listed below. The integration follow-up touches only `web/textile_remote_client.js`, `web/textile_view.js` and `web/room_fabric.js` at runtime. The earlier batch protocol and renderer baseline are described in [TEXTILE_BATCH_TRANSPORT.md](TEXTILE_BATCH_TRANSPORT.md). The current transport benchmark keeps the serial reference local and checks two independent remote batches.

| Function | Paths under the provider root |
|---|---|
| Transport, exact authority and placement | `server.py`, `textile_session.py`, `textile_session_service.py`, `textile_session_placement.py`, `textile_session_guard.py`, `textile_session_worker.mjs` |
| Candidate kernels and supervision | `native/textile_gpu/candidates.cpp`, `textile_gpu.mjs`, `textile_gpu_local.py` |
| Ordered traversal and renderer | `web/textile_contact.js`, `web/room_fabric.js`, `web/textile_view.js`, `web/textile_remote_client.js` |
