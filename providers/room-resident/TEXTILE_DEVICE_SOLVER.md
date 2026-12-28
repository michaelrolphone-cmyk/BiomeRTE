Latest [device interval qualification](DEVICE_INTERVAL_QUALIFICATION.md) covers the session adapter, real CUDA trials, still unsupported coupled scenes and release decision. The sections below are historical milestones.

# Device-resident physical solver conversion — shell milestone

The existing candidate accelerator is not a solver: it transfers ordered broad-phase candidates back to the JavaScript CPU path. The enrolled sewn wardrobe actually uses the simultaneous variational shell branch (assemblyDescent in textile_shell.js), with anisotropic calibrated stress, viscous history, signed dihedral bending and nonlinear Armijo line acceptance.

This source-only milestone ports those exact equations to a persistent binary64 native state, portable C++ and CUDA from the same source. The packed topology includes material coefficients, true welded nodes, all original rest gradients, hinges, per-face history and ordered adjacency. Each face/hinge calculates terms in parallel; each node gathers in original incidence order; deterministic device-side reductions and line acceptance do not read buffers to the CPU per trial or sweep. A physical candidate is isolated from the accepted state until explicit commit, and rejection replays the exact accepted position/velocity/history.

The neutral two-panel welded chart is compared against the actual JS variational kernel (gravity/prediction, membrane, bend, history, tension, same six sweeps) and reports exact state parity. These are native portable results, not CUDA hardware timing or complete contact acceptance. The harness intentionally does not invoke the full cloth solver's self/capsule/body/floor contact or outer work acceptance; do not activate the new protocol operationally until those paths and adaptive dense history/rollback are integrated and measured. Metal has no native binary64; no Float32 precision substitution is made.

Reproduction from the provider directory:
```sh
c++ -O3 -ffp-contract=off -std=c++17 native/textile_gpu/solver.cpp -o /tmp/room-shell
node benchmarks/device-shell-parity.mjs /tmp/room-shell 20
node benchmarks/device-shell-parity.mjs /tmp/room-shell 70
# Existing authorized RTX2080 Ti only, under normal primary preemption/lease guard:
nvcc -arch=sm_75 -O3 --fmad=false -std=c++17 -x cu native/textile_gpu/solver.cpp -o /tmp/room-shell-cuda
node benchmarks/device-shell-parity.mjs /tmp/room-shell-cuda 20
```

Next: actual ordered device contact (both vertex–face and edge–edge CCD, seam/neighbor exclusion, moving signed body surfaces, capsule/floor/Coulomb response), physical attachment constraints, adaptive constitutive substep acceptance and exact remote/local device state custody. Extend the same solver, not a second material model.

## Ordered sewn self-contact milestone

The same native session now accepts immutable exact original BVH order (the existing CPU contact order export), computes current/previous node bounds and refits every triangle and edge subtree on the device, and applies the existing continuous vertex-face and edge-edge tests in the same leaf/primitive order. This initial qualification scope is the actual sewn faceCharts material representation with no referenceP (no silent alternate material admission); no moving body, independent layer identities, capsule/box, or external attachment forces are yet claimed. There is no GPU readback of candidate geometry between sweeps.

Device workspace can count and emit all actual candidates, construct dependency layers according to earlier mutating vertices, and apply only disjoint contacts in parallel through cooperative CUDA grid synchronization. Force/contact reductions retain original order. Should the complete candidate set exceed the physically allocated workspace, the exact ordered *device* traversal runs without truncation. No new physical constraint or triangle limit.

Portable direct cross-panel fixture: 4 VF and 1 EE contacts, normal impulse 5.362657818785455e-6 Ns; state differences exactly zero; dependency-layer and workspace overflow paths match ordered traversal bitwise. A combined gravity-free native variational six-sweep interval includes 7 actual swept self-contacts at the same native check cadence; position max error 5.421010862427522e-20 m, constitutive history 2.117582368135751e-22, energy 2.652271916090028e-20 J against the existing native JS equations. This is not yet complete outer work acceptance or an actual GPU hardware result. Reproduction: build the same solver.cpp (which includes ordered_contact.hpp), and run node benchmarks/device-contact-parity.mjs /path/to/native. No operational route enabled.
