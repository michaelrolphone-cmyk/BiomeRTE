# Ordered CUDA capsule CCD qualification

## Scope

Current Room source, existing PR #362. The target is the retained RTX 2080 Ti (SM75), binary64 numerical worker. The Mac remains on its existing CPU path. This is a physical numerical packet benchmark, not a claim of real-time whole-host rendering or operational GPU selection.

The original target crashed all three coupled/outer/enrolled paths in `kCapsules` with an illegal device memory access. Diagnostic source 46c697a9 established the exact failing kernel. The native compiler identified the mixed integer/double host-only `hypot` overload in the work-bound expression; 79576fd0 selects the actual binary64 CUDA overload with `1.0` and retains the mathematical objective. Actual target previously failing paths then passed without warnings or numerical discrepancies.

The measured device bottleneck was serial capsule broad phase, not actual close-contact projection: two exact locally accepted enrolled wardrobe state packets had 58 capsule inputs, 12 physical sweeps and zero broad-phase pairs. Yet the old device scanned each capsule against all cloth faces/edges on one thread. New source 9105fe9f does not change physics or collision volume:

- Freeze the same swept cloth point bounds and original primitive order.
- Compute each original 128-primitive contiguous tile's exact conservative bound and skip disjoint tiles.
- Compact broad-phase candidates in deterministic capsule, face/edge and endpoint order entirely on the device.
- Evaluate exact existing dynamic endpoint proximity, CCD, Coulomb projection and elastic contact against the actual preceding Gauss–Seidel positions.
- Execute only disjoint mutable-vertex candidates in each conflict layer in parallel, preserving dependencies.
- Reduce actual reaction, work and tactile rank receipts in the original order, retaining binary64 and the unchanged outer acceptance/rollback.
- If candidate workspace cannot hold the complete set or cooperative launch is unavailable, run the original exact ordered device path; no truncated contact set or false success.

The optional guarded profile reports separate broad/schedule/apply/reduction events and actual candidate/overflow/serial counts. No per-sweep CPU round-trip or added synchronization is required. Diagnostic launch blocking is separate from real timing. Portable layer-reference compilation is qualification-only; ordinary Mac CPU execution is unchanged.

## Actual enrolled idle workload

Both old and new are the same previously accepted numerical packets, with the same body/garment topology, physics, dense material history, exact state verification and 1/240 s accepted time. No user avatar images, portrait pack or unrelated content were transferred. Both optimized target frames passed exact position/previous/history/fine state and contact receipts, two native proposals and 12 sweeps each, no fallback/fault, no candidate overflow and no serial capsule path.

| Metric | Frame 0 old | Frame 0 new | Frame 1 old | Frame 1 new |
|---|---:|---:|---:|---:|
| Physical faces | 19,316 | 19,316 | 36,636 | 36,636 |
| Capsule stage (ms) | 1440 | 10.943 | 3021 | 19.064 |
| Total CUDA device (ms) | 2075 | 641 | 4484 | 1456 |
| Unprofiled proposal wall (s) | 9.689 | 9.608 | 13.411 | 10.519 |
| Profiled proposal wall (s) | 9.364 | 7.814 | 13.948 | 10.441 |
| Native-call JS wall, inclusive (s) | 4.976 | 3.605 | 8.745 | 4.556 |
| Peak sampled device memory (MiB; old debug run, new profile run) | 422 | 456 | 548 | 620 |

Capsule stage: 132×/158× faster; complete measured CUDA device interval: 3.24×/3.08× faster. Profile scopes are inclusive and nested, not additive. Host call time includes device time. Remaining measured device bottlenecks: skin pair projection 574.6/601.0 ms and self pair projection 9/769.9 ms. The packed physical worker proposal remains slower than the same exact Mac portable binary64 CPU packet proposal 3.740/4.062 s (full fresh helper+decode+independent verification+commit totals 5.831/6.131 s), so this does not select GPU automatically or claim browser FPS.

## Actual loaded enrolled geometry

The same enrolled outfit was initialized in an isolated native body fixture with 36,636 physical faces and original dense visual detail. The native measured opposed fingertip radii were 9.84 and 7.968 mm, the controlled probe location retained 6.71 mm skin clearance; two 1 mm tangential pulls then release established three bounded native contact handles for each pull, none after release. This is controlled physical contact, not autonomous reach or an inferred successful task.

CPU reference geometry had zero raw body/self/inter-article triangle crossings in all three accepted steps, with actual positive signed thickness witnesses retained and measured (maximum skin 55.9 nm, cloth 24.1 nm). Actual tactile forces .0010946/.0043154/.0125151 N. Layer-reference CPU execution passed all three exact p/previous/history/fine states (max 6.78e-21 m), force error ≤2.17e-19 N, handle force/slip exact, work error ≤4.24e-22 J. Actual candidate counts 3,174/3,210/3,168 with maximum 57/57/58 dependency layers and no overflow. Original same-packet serial portable CPU proposal wall 4.438/4.188/4.379 s, total fresh worker 6.377/5.962/6.331 s.


### Actual target active-contact verification

All three loaded cases ran the exact SM75 binary cd5c78d5 on the retained existing GPU, with the fixed guarded packet verification. The actual parallel schedule processed all candidate contacts, not just the zero-candidate idle case:

| Metric | Pull 1 | Pull 2 | Release |
|---|---:|---:|---:|
| Actual capsule candidates | 3174 | 3210 | 3168 |
| Maximum ordered dependency layers | 57 | 57 | 58 |
| Capsule stage (ms) | 7.155 | 7.817 | 6.996 |
| Full CUDA device interval (s) | 1.522 | 1.677 | 1.729 |
| Self-contact (ms) | 806 | 856 | 813 |
| Skin-contact (ms) | 642 | 746 | 843 |
| Actual proposal wall (s) | 12.723 | 13.199 | 10.431 |
| Full guarded test wall (s) | 19.071 | 19.593 | 16.331 |
| Same exact serial portable Mac CPU proposal wall (s) | 4.438 | 4.188 | 4.379 |

Each accepted the full 1/240 s interval; all 12 sweeps used the layered workspace, with zero serial or overflow sweeps, native fallback or fault. Position difference ≤6.78e-21 m; observed force difference ≤2.17e-19 N; work difference ≤4.24e-22 J. Previous coordinates, constitutive history, fine history, handle force and slip exactly matched. There was no new body or cloth geometry failure. No previous loaded original-CUDA timing is available; the 132×/158× measured speedup refers specifically to the same actual enrolled idle packets, not an invented loaded speedup.

The remaining whole-host cost is not solved here. The largest remaining measured device phases are signed skin and ordered self-contact; the native-call JS boundary is inclusive, and the outer state/hash/packet/callback processing consumes substantial additional wall time. The Mac CPU path stays the default; whole-host rendering, continuous body articulation, lossless host migration and every legacy fitted wardrobe path are not qualified by these packet runs. The owner requested separate follow-up assignments for those independent scopes.

## Reproducibility and custody

- Native optimization: 9105fe9f1aaaee0424bc3ab7d9ee62e3b7243c8b.
- Fixed physical-only enrolled capture and guarded cases: 708b0c7fd3f9a05b933c86b11421bb7e10e75f04.
- The ordinary CPU reference, layered portable proof, guarded target tests, and source-only capture script are retained. The five actual packet SHA-256 values are recorded below for matched reruns; no private geometry is committed.
- Cases 0 and 1 are previously accepted standing material intervals; cases 2 and 3 are two controlled loaded pulls, case 4 release. Native capture and verification source: `benchmarks/device-enrolled-loaded-packet-capture.mjs`, `benchmarks/device-enrolled-packet.mjs`, `benchmarks/device_interval_guard.py`.

| Case | Physical packet SHA-256 |
|---:|---|
| 0 | ba3bfaaf6a078aa5e34d619e48cbd3e3e640123a69576a7e98500bc70e3e8d42 |
| 1 | 72379b231da25d3364dd2861bea923f91a46199675d9fc6be02bd916bcda8065 |
| 2 | ea045ce84e8c05c152c300dc4088a678194f9cd075c8fee95c81cc591f341a5b |
| 3 | fc3f493585359716b62c21c378cdc8f36103ffc1810a93de29035eef45c68a38 |
| 4 | 0d39a5f7fa27298bd3a5e1f4f0ce89e2ed7c5b3f1255b5af5c88227c8851aa89 |

No new rental, live simulation switch or primary model restart was needed. Actual target benchmark was separately authorized on the existing retained lease; its overnight compute stop and cleanup are owned by the rental controller.
