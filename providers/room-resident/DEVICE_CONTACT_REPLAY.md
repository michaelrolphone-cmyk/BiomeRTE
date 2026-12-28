# Matched full physical updates

Run from `providers/room-resident` in disposable copies of PR #362. Keep the Mac CPU authoritative and use only a currently admitted existing CUDA lease. No catalog installation, production activation or renderer change is needed. The reference solver at `708b0c7fd3f9a05b933c86b11421bb7e10e75f04` includes the profiling and capsule changes at `4b156808` and `9105fe9f`. Keep the exact baseline and candidate commits, compiler version and flags alongside the results.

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
