# Metal arithmetic qualification

Keep full simulation on the binary64 CPU backend on the M2. Even the compensated candidate failed the constitutive history tolerance. Precision comparisons cover the variational shell only. They do not establish correct contact, hand forces, adaptive remeshing, whole-host throughput or GPU speed.

## Method

From the provider root run `python3 benchmarks/metal_precision.py` for the C++ differential test. Add `--metal` on the Mac for explicit Metal dispatch. A missing device, compilation failure, command buffer error or missing result fails that run. A CPU test alone has a null Metal device. No run updates the catalog or installs a helper.

The probe compiles the numerical functions from `native/textile_gpu/solver.cpp` directly for three arithmetic candidates and the binary64 reference. It changes scalar types and address spaces, preserving the order of membrane and signed hinge evaluation, diagonal descent, gather, Armijo search, history and energy. Each thread solves an independent two-triangle patch over two consecutive intervals with six nonlinear passes per interval.

The 144 patches combine three material responses, three world offsets, two edge lengths, four initial strains and two integration intervals. Cotton and jersey use the response laws of the shorts and top in this revision. Denim gives a stiffer comparison. These synthetic patches do not use enrolled geometry. The reference agrees exactly over 288 intervals with the native CPU worker on positions, relaxed strain, final energy, tension, accepted line counts and evaluation counts.

Float pairs retain addition and multiplication residuals with explicit fused multiply-add. The first pair method uses single-precision transcendental functions. The second method also compensates the exponential and signed angle calculations. Both use the same paired storage. Relaxed compiler arithmetic is disabled. Each arm starts from the same binary64 inputs before conversion. The native shell thresholds are 1e-12 m on positions, 1e-12 on history and 1e-10 J on energy. This test also compares the counts of accepted steps and trial evaluations after every line search. Each interval with any differing count contributes one difference.

## CPU arithmetic control

On Linux x86_64 at BiomeRTE revision `b00694b3436ec53cee729408b691705c2e74c886`, all candidates diverged from the binary64 control.

| Candidate | Maximum position error (m) | Maximum strain history error | Maximum energy error (J) | Intervals with different line counts |
|---|---:|---:|---:|---:|
| Float32 | 4.08e-6 | 1.96e-5 | 3.60e-7 | 137 / 288 |
| Float pair | 5.45e-11 | 1.65e-10 | 2.65e-13 | 70 / 288 |
| Float pair plus compensated transcendentals | 1.23e-13 | 1.19e-12 | 2.89e-14 | 71 / 288 |

With compensated transcendentals the line counts differed only on patches initialized with no strain. Most of those differences concern the number of trial evaluations near equilibrium. The history failure occurred on a separate compressed jersey patch with 5 mm edges at a world offset of 7.5 m after its second 1/60 s interval. Matching final positions and energy alone would have missed this error.

## Local coordinates

Run `python3 benchmarks/metal_precision_local.py` for the separate CPU arithmetic diagnostic. Rebase both position frames at the same patch origin before converting precision. Restore world coordinates and gravitational potential for comparison against the unshifted reference. This fixes the position, history and energy maxima for the compensated pair to 5.33e-15 m, 5.13e-14 and 4.54e-16 J respectively. Line counts still differ in 72 of 288 intervals. Even rebasing binary64 changes those counts in 48 intervals. This result isolates numerical sensitivity near equilibrium. Test coordinate consistency across shared nodes, contact features and patch boundaries before considering rebasing for a complete garment.

## Metal execution on Apple M2

The isolated command `metal362-1438b56b-01-profile` ran all three Metal compute pipelines on macOS 26.5 (25F71) at the same solver revision. The compiler emitted one deprecation warning for `fastMathEnabled`. Each command buffer completed and returned all results. Against the same-host binary64 reference, none met all shell criteria.

| Metal arithmetic | Maximum position error (m) | Maximum strain history error | Maximum energy error (J) | Intervals with different line counts |
|---|---:|---:|---:|---:|
| Float32 | 4.08e-6 | 3.19e-5 | 3.47e-7 | 135 / 288 |
| Float pair | 5.45e-11 | 1.65e-10 | 2.65e-13 | 70 / 288 |
| Float pair plus compensated transcendentals | 1.23e-13 | 1.19e-12 | 2.89e-14 | 72 / 288 |

The GPU changed 135 line histories with Float32 compared with 137 for Float32 on the Mac CPU. The compensated GPU test changed 72 compared with 71 on the CPU. This is why actual hardware execution is necessary even for a precision check. Local coordinate rebasing was tested only in the CPU diagnostic.

## Integer binary64 on the actual Apple M2

The previous float-pair gate remains a failure; it has not been relaxed.
A new experimental arithmetic backend stores the actual IEEE binary64
bits and uses integer guard/round/sticky with ties-to-even for all basic
operations. It never converts coordinates into binary32 or truncates a
mantissa. Actual Apple M2 Metal command execution compared 100,450 mixed
random/IEEE-edge pairs against the CPU for each of add, subtract,
multiply, divide, sqrt and floor, all zero bit discrepancies (NaNs
compared by class rather than payload). 602,700 operation outcomes;
the measured command wall was 1.703ms, not an end-to-end solver timing.

The same current variational kernels and exact binary64 input packets
were then dispatched on actual Apple M2 using this arithmetic, with
corresponding software exponential/atan2 series. All 288 existing
shell intervals passed the unchanged old precision gate:
max position 6.776263578034403e-21m, max history
1.734723475976807e-18, energy and tension exactly 0 error, zero differing
line paths. The same software arithmetic on the CPU reported the
identical errors. Single-precision/paired arms in the same actual
run still failed. This is a real arithmetic and shell-kernel result;
the full Metal device-resident contact, adaptive topology, runtime
transport and enrolled physical workflow are not yet qualified. No
production selector, rented instance or active room computation changed.

Reproduce with `python3 benchmarks/metal_binary64.py --metal --cases 100000`
and `python3 benchmarks/metal_precision.py --metal`.

## Benchmark-only common native worker on actual Metal

The original common Worker now has a benchmark-only Metal executable
with persistent shared buffers and a generated shader derived from the
same native C++ equations. Exact software binary64 is used throughout
the dispatched kernels: predictor, variational descent, constitutive
history, self-contact, moving capsules, signed/unsigned triangle skin,
cross-owner contact, shared material links, ordinary rotated boxes and
floor support. It validates the real CPU/Metal struct layout and maps
actual GPU addresses for every owned buffer. No source path is loaded
from a worker request. The Metal receipt explicitly identifies partial
GPU work; full deviceIntervals remain zero.

Actual Apple M2 tests through the same inherited-pipe variational-v2
entry point: adaptive rail (480 native sweeps, 22 certified outer
proposals, 21/22 certified original rail intervals; maximum position
5.56e-16m), loaded two-material moving skin/capsule/seam/grip and
four-substep native coupled outer, actual component merge/replay, and
rotated box/support/friction/release. The original custom unsupported
callback remains a real CPU compatibility case. Physical coordinate,
history, work, energy, force and ordered contact assertions retain
their previous tolerances. Four portable adjacent tests passed; the
new explicit hardware runtime test passed; current integer arithmetic
and all 288 actual Metal shell intervals still pass.

This partial runtime is not a performance or production-readiness
claim. The adaptive rail took roughly 26s with separate synchronous
shell/contact dispatches, much slower than the portable native CPU
run. General authored rigid compounds, sampled occupancy Armijo,
legacy shell, fine history, moving-body BVH construction, envelope
and complete command-chain residency are still being ported. The
benchmark selector accepts Metal only for explicit diagnostic policy.
