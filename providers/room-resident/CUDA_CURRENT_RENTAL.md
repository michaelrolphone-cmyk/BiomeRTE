# Existing RTX 2080 Ti: actual CUDA compatibility and guarded shell qualification

Source ea6c4fde211b0f9a22a6a0f974ec2f45e5f808ed, guarded packet diagnostic b00694b3436ec53cee729408b691705c2e74c886, address/host accounting 04be6e1015ab8b4a25b1aabe3d96079b6683c6b7. Aggregate receipts: [cuda-current-rental-20261228.json](benchmarks/results/cuda-current-rental-20261228.json). All tests used the already running primary rental, with no purchase, model restart, device configuration change, or production accelerator activation.

The actual GPU reports compute capability 7.5, driver 595.91.07, CUDA toolkit 12.8.93, and 16,750 MiB free of 22,528 MiB before qualification. Existing SenseNova used 5,248 MiB. Its process identity and allocation were verified unchanged and free GPU memory restored after each packet. Actual compiler flags: `nvcc -arch=sm_75 -O3 --fmad=false -std=c++17 -x cu`. No cooperative-linkage workaround was needed. The neutral direct device probe kept 4,096 binary64 values resident for three kernels, obtained exact results, and measured 0.132 ms device time (32 KiB data, 158 MiB total VRAM, 102.9 MiB host RSS, 2.784 GiB virtual peak).

## Measured numerical controls

| Workload | Device wall / kernel time per interval | Mac JS reference | Numerical result |
|---|---:|---:|---|
| 1,600 faces, 861 nodes | 23.36 / 23.30 ms | 116.3, 40.5 ms | position, previous state, constitutive history bitwise exact |
| 19,600 faces, 10,011 nodes | 191.08 / 190.97 ms | 202.9, 187.6 ms | max position error 2.71e-20 m, previous 1.36e-20 m, history exact |
| Ordered sewn contact | actual device=2 | same JS oracle | 4 vertex-face + 1 edge-edge; zero position difference; dependency layers and overflow bitwise equal |
| Combined variational prediction, six sweeps, self-contact | actual device=2 | same JS oracle | 7 contacts, position 5.42e-20 m, history 2.12e-22, energy 2.65e-20 J |

The shell harness verifies discarded candidate replay before committing the next interval. The combined self-contact case does not yet port outer accepted-work/contact acceptance, moving skin, capsules, body articulation, or the full coupled interval. These are not viewport results. Device wall excludes session cold startup, SSH transfer and production authority. The small arm is faster than JS, the larger arm approximately equal; native CPU was already much faster than JS on the same shell samples and must remain a comparison arm. CUDA binary64 throughput on Turing is limited; no precision reduction or numerical acceptance relaxation is justified.

## Why the earlier GPU path was rejected

The original production guard requires an unoccupied GPU, including an otherwise idle resident primary process. It also applied the full 4 GiB session physical RSS budget as a per-process virtual address limit. A prior helper used roughly 5.07 GB virtual with far smaller physical working set. Current exact Nova itself reserved about 45.3 GiB virtual and used 1.26 GiB RSS. The diagnostic measured max 180 MiB actual device allocation, 108.2 MiB host RSS and 2.79 GiB virtual peak. The new additive qualification separates measured virtual mapping and host RSS reservation, leaving the original combined physical session ceiling and device reserve intact; legacy manifests retain their former limits.

The diagnostic is deliberately owner-only and uses the existing auxiliary lease admission lock, exact PID receipts and epoch/deadline/pressure checks. It retains 16 GiB free for the primary, at most 256 MiB GPU and 512 MiB host allocation. In two attempts, the device busy observation prevented the next packet from starting; these were admission deferrals, not numerical failures. Remaining packets ran only after a naturally idle window. The existing production GPU admission still fails closed when another process owns the device. To adopt co-resident production work, qualify an explicit primary GPU reservation/demand contract, device/process identity, immediate deterministic eviction and actual concurrent latency; do not silently remove the occupancy fence. Source and actual data prove device capability, not full solver deployment.

Chromium whole-host graphics is a separate blocker: unprivileged standard EGL/GLVND/X11/GBM/NSS libraries and Chromium are absent, the container rejects user/PID/network/mount namespaces even for root, and the unprivileged worker cannot access the DRM render node. User-space extraction alone cannot restore Chromium's normal sandbox. No package, permission, or template change was attempted. CUDA compute itself does not depend on Chromium graphics admission.
