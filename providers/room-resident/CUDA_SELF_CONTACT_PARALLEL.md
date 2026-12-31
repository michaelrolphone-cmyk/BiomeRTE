# Exact self-contact reachability acceleration on RTX 2080 Ti

This is an isolated benchmark of the existing same-lease SM75 solver, not a production placement change. The native model, conservative frozen broad phase, binary64 swept contact, dynamic Gauss-Seidel ordering and physical acceptance are unchanged.

The earlier ordered graph projected 612,252 conservative candidates in the loaded frame-2 fixture. A serial exact reachability proof established 563,586 no-effect rows (92.1%), 48,666 potentially reachable and 19,358 actual narrow tests, with identical physical and sensory outputs; its rank-one scan was slower. The final source `0e82666c2460430afe4415c99744c8ddd0672be2` computes the same earliest-mutation fixed point with monotone device atomic minima and whole-grid convergence. Every candidate that may observe an earlier mutation retains its exact ordered narrow-phase dependency. A frozen negative test may be reused only while all incident vertices remain unchanged. No contact count or physical tolerance is reduced.

The portable proof compares randomized asynchronous convergence to the serial reachability oracle and original ordered projections on 28,800 candidates. The actual CUDA fixed-point profile matched all reachability counts: 156 convergence waves over six candidate windows, 267 application frontiers, maximum ready frontier 12. Reachability cycles fell from 2,123,727,157 to 7,567,483 (281x); graph/apply cycles remained comparable. Independent loaded frame 2 self phase 1237.5→142.7 ms, total native kernel 1676.5→590.8 ms.

| Warm accepted interval | Earlier graph | Parallel proof | Reduction |
|---|---:|---:|---:|
| Pull 2 complete update | 3.080 s | 1.722 s | 44.1% |
| Release complete update | 2.982 s | 2.149 s | 27.9% |
| Mean complete update | 3.031 s | 1.935 s | 36.2% |
| Pull 2 self phase | 1073.8 ms | 152.6 ms | 85.8% |
| Release self phase | 1046.2 ms | 244.3 ms | 76.7% |

Each interval accepts 1/240 s of physical time. Complete update excludes one-time init and includes input, numerical solve, independent verification and commit. It is not a rendering FPS benchmark. All three frame state/sensory hashes match the earlier qualified persistent trajectory exactly, max reference geometric error 6.78e-21 m, force/work within previously measured floating-point parity, zero numerical fallback/fault. Same primary PID's allocation and total free GPU memory remain unchanged before/after each completed guard; helper peak 620 MiB. No inference overlap deliberately forced. The guard monitors actual primary request receipts and resource pressure, and refuses busy admission.

Prior large transfers encountered intermittent provider SSH transport failures before any GPU launch. The final 136 MB exact source/physical fixture archive was losslessly compacted to 14.64 MB and transferred with independently checked 256 KiB chunks and resumable partial-prefix checks, throttled 256 KiB/s while primary status remained ready. Later solver iterations transferred only a 59,015-byte source overlay. All original fixture hashes verified. The retained lease was not replaced, stopped or restarted.

The next measured bottlenecks are skin application and independent accepted-state verification, not self-contact graph construction. No claim of complete production GPU integration, whole-host renderer qualification or real-time frame rate is made.

Machine-readable evidence: `benchmarks/results/cuda-self-contact-parallel-20261228.json`.
