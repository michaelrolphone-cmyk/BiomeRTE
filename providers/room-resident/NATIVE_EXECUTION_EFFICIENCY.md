# The Room native execution measurements

## Qualification status

The implementation is in `62a41c64caa4f56a5163a13fcd7712843d8e56dd`, published over PR #362 at `2763220abf3d47f21fa145e1e532eb3c60db9305`. The runtime diff applies without conflicts to both the paired interactive material snapshot `97a8d9b` and binary custody snapshot `da21dbd`. The deployment uses a combination of runtime revisions. Keep the installed body, interactive integrator, paired material coverage and checkpoint codecs together.

| Requested measurement | Enrolled Mac CPU | Existing NVIDIA host |
| --- | --- | --- |
| Startup, warm accepted intervals and simulated time | Unmeasured | Unmeasured |
| Five largest warm stages | Unmeasured | Unmeasured |
| Three accepted updates per wall second | Unverified | Unverified |

All 16 native terminal slots on the Mac had unresolved older commands. The available rental CPU service cannot run the GPU workload. No active Room container was present in the Mac Docker listing. There was no access to an enrolled checkpoint in the build environment. No new rental, preemption of SenseNova, live binary replacement or migration was performed.

The deployed interactive branch can run the garment projection in JavaScript, bypassing the variational device. Check the native interval counters before attributing a change in wall time to CPU or CUDA kernels. The resolution, passes, numerical law, acceptance thresholds, placement and capture policy are unchanged.

## Runtime changes

All paths are relative to `providers/room-resident`.

| Files | Reused work and invalidation |
| --- | --- |
| `native/textile_gpu/solver.cpp`, `ordered_contact.hpp` | Portable self-contact reuses ordered candidate neighborhoods only while all swept points stay covered. It checks exact current boxes and live narrow-phase coordinates. A changed initial pose invalidates separating witnesses. Capacity exhaustion returns to ordinary traversal. Prediction reads accepted buffers directly on portable CPU and CUDA. |
| `native/textile_gpu/kinematic_contact.hpp`, `capsule_parallel.hpp` | CPU capsule queries share material bounds for one frozen sweep. CUDA counts and emits from the same lane masks when scratch fits. |
| `native/textile_gpu/ordered_parallel.hpp`, `outer_interval.hpp` | Reuse only evaluated first-window collision probes before any coordinate changes. Avoid redundant paired gathers. |
| `web/textile_contact.js`, `web/textile_local_trial.js` | Retain the matching accepted parent traversal order across adoption and rollback. Defer refitting until the new coordinates are installed. Equal swept boxes can reuse the streamed hierarchy, while continuous collision tests still see the actual direction of motion. |
| `web/textile_shell.js` | Reuse hinge gradients and angles at identical previous coordinates and hinge indices. Recalculate loads, timestep terms and diagonal entries on every prediction. |
| `web/textile_kinematic_surface.js`, `web/textile_device_solver.js`, `textile_gpu.mjs` | Reuse closure proofs and checked permutations with the same dependencies. Re-evaluate orientation on current coordinates and refresh changed dense histories and topology. |
| `textile_session_worker.mjs`, `textile_session.py` | Reuse stable contact-order serialization, unchanged sweep endpoints, fine inputs and the verified immutable parent bytes. Only an approved commit promotes a new parent. Every reconstructed candidate still has its digest checked. Retain the existing checkpoint formats and same-host pipes. |

## Portable regression controls

The figures below characterize an authored quilt with the standard rigid room and saved arm supports on Linux x86-64, Intel Xeon Platinum 8573C. They cannot establish resident throughput. This was a paired native binary comparison during development, before the final browser predictor change. The controls used the same driver and geometry on both sides. Each cell has two runs of four accepted updates in candidate, baseline, baseline, candidate order. The first update of each run is excluded. Six warm updates per cell advance 0.133333 s. All four cells together advance 0.533333 s per build across independent replays.

| Workload | Baseline median ms | Revised median ms | Baseline mean self-contact ms | Revised mean self-contact ms |
| --- | ---: | ---: | ---: | ---: |
| Passive, full | 290.55 | 205.28 | 37.70 | 18.64 |
| Passive, 60 mm | 292.04 | 183.26 | 37.49 | 10.48 |
| Release, full | 221.48 | 181.02 | 40.73 | 18.38 |
| Release, 60 mm | 304.20 | 108.83 | 37.28 | 9.48 |

Mean exclusive time in the five largest revised **native scopes** across the 24 warm attempts per binary was as follows. Input and output include pipe waiting.

| Native scope | Baseline ms | Revised ms |
| --- | ---: | ---: |
| Constitutive descent | 37.82 | 28.95 |
| External projection | 44.51 | 27.96 |
| Input | 21.51 | 26.74 |
| Self-contact | 38.30 | 14.25 |
| Output | 9.51 | 8.84 |

The remaining wall time outside all native scopes averaged 111.41 → 69.83 ms. Total mean interval was 276.99 → 184.94 ms. Buffer copies across those intervals fell from 1,008 to 752 and from 9,650,304 to 7,665,792 bytes. The first intervals ranged from 702 to 1,493 ms for baseline and 418 to 758 ms for revised. The quilt control excludes process initialization. An earlier unbalanced full release run regressed from 156.2 to 347.2 ms. Shared executor scheduling and small sample sizes limit interpretation. Repeat measurements on the target hardware before assigning a speedup.

The portable comparison matched all 1,117 ordinary and 73 strict coupled trial records and returned states. Capsule and skin qualification completed with zero fallbacks. The integrated focused suites passed 74 Node tests, including the parallel capture changes, and 32 Python tests. The CUDA 13.0 compiler built and linked the sm_75 solver with FMA contraction disabled. This is compile coverage only. Individual control samples and binary digests are in [the local qualification data](benchmarks/results/native-efficiency-quilt-controls.json).

## Same-host qualification and activation

1. Stage the runtime changes over the current **deployed** provider in an isolated copy. Some PR merge commits attest deployment snapshots while preserving another tree. A checkout missing `body.wardrobeCheckpoint`, interactive stepping or the checkpoint's codec is unsuitable. Retain the original live provider and catalog for fallback. Each side needs the matching Node dependencies.
2. On the Mac, build a fresh physical catalog with `textile_cpu_install.py`, preserving the running release's `--memory-bytes` and `--checkpoint-frames`. Set `--source` to the staged provider, `--output` to a new catalog and `--source-commit` to the exact revision staged. Keep its source closure and manifest together. On the already enrolled NVIDIA host, give primary SenseNova priority. Recompile `native/textile_gpu/solver.cpp` for the actual device with C++17, optimization and FMA contraction disabled. Refresh the existing variational-v2 binary identity and qualification. Use no rental provisioning or per-step network transport.
3. Run the new benchmark from the same provider directory on each host with its matched Python modules on `PYTHONPATH`, the installed environment, and a local consistent copy of the enrolled data. The old and new binaries must match their own source directories. For the portable path, omitting both binaries requests local builds outside the measured interval.

```sh
PYTHONPATH=. python3 benchmarks/accepted-interval.py --whole-room --count 12 \
  --data "$PRIVATE_DATA" --device portable --side "$BEFORE" "$AFTER" \
  --binary "$CPU_BEFORE" "$CPU_AFTER"
PYTHONPATH=. python3 benchmarks/accepted-interval.py --whole-room --count 12 \
  --data "$PRIVATE_DATA" --device cuda --side "$BEFORE" "$AFTER" \
  --binary "$CUDA_BEFORE" "$CUDA_AFTER"
```

The paired driver reads one consistent SQLite boundary, checks portrait and wardrobe identity and retained quilt sequence, and uses the same measurement code on each side. Confirm the selected boundary is the folded quilt during ordinary activity. Full and interactive checkpoints, including binary deltas with a separate base, use the installed codec. Temporary copies stay on that host. The replay uses a persistent body, bedroom and solver process over local file descriptors. It times physical updates through adoption in memory, excluding rendering, output logging, database publication and live controller traffic. The private replay never commits to the live world.

Read `snapshot.ms`, `startupMs` and `firstAttemptMs` separately. Only subsequent attempts enter `warm`. Failed attempts contribute wall time and zero simulation time. A checked, advancing body must match the requested frame. An awake quilt must accept its attempted steps. A sleeping quilt adds no material time. Check `warm.advancedS`, `warm.acceptedPerS`, `quiltSteps`, `topWall` and `topDeviceInclusive`. Nested CUDA timings overlap the wall clock. Never sum them with host totals. Require `allBodiesNative` for a native body rate. A row with `bodyBackend=interactive-js` indicates the installed policy bypassed native body integration. It measures the selected physical path only.

Repeat in reverse order from the same saved boundary and compare identities, acceptance, contact and material receipts and hardware counters. Validate checkpoint recovery, fallback and separate full-fidelity capture before switching the provider, renderer and qualified catalog together at an accepted boundary. The live data and host routing remain untouched by this change.
