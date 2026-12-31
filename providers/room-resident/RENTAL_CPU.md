# CPU capacity on active GPU rentals

This is a controller-native, opportunistic, pure-computation capability, not a
second scheduler or rental client. The Mac retains all controller and Vast
credentials. A GPU host is never created, started, extended, or funded by an
auxiliary job. The existing shared rental guardian and $1 hard floor remain
authoritative. Released, retained-but-compute-stopped, unconfirmed, expired, or
unhealthy leases are not eligible. New Lease receipts are indexed before paid
admission, independent of purpose; existing receipt discovery remains intact.

## Native contract and custody

`host.rental.cpu.run:1` accepts a program, SHA-256 of its exact UTF-8 text,
JSON object input, declared total memory bytes, process/thread count, output
bytes, and optional runtime `python` (default) or `wasm`.
The controller retains the immutable request, action, lease generation,
authorization, and final result. The dedicated signed Mac provider advertises
one stable resource `rental.cpu.<provider prefix>`; exact current rental
memberships, measured CPU/RAM, runtime capabilities, availability and capacity
are published via the existing cap.offer registry. A stable pool is required
because native operation bindings cannot be silently rebound to different
resources and provider grants name exact resources (no arbitrary wildcard).
Capacity is offline when there is no qualified spare capacity. Each actual
attempt remeasures the host before starting.

The existing supervised command runner owns operation custody and heartbeat.
The adapter records a private exact attempt identity before launching a remote
process. Eviction discards intermediate computation and attempts another
currently eligible host under the same native action. A lost SSH receipt
requires exact remote group termination or confirmed lease release before
another attempt. A dead pure CPU adapter can be rearmed only after its local
custody is absent; its durable attempt receipt is reconciled before any new
placement. Results are persisted before native publication and replayed
idempotently. No external side effects, no host credentials, no private
workspace access and no GPU device use are allowed. Optional checkpoints are
not yet implemented; restart from the exact original task definition/input is
the default.

## Resource mechanisms

Read actual Linux cgroup CPU quota and parent usage, not visible host core
count. Subtract measured auxiliary usage from parent CPU use; target 80% of
actual spare, continuously recalculated. Reserve current observed primary RAM,
growth and any explicitly announced upcoming primary memory reserve. Primary
work stays outside auxiliary control; low CPU weight/nice, hard declared
memory bounds, pressure-triggered eviction and exact process identity
termination preserve precedence. `Lease.preempt_auxiliary(instance)` is the
common immediate primary demand hook, and `resume=True` clears the marker
when the primary stage permits auxiliary work again. This is independent of
GPU model or purpose. A primary caller never needs to wait for the auxiliary
computation to complete.

- Native Python requires a writable delegated cgroup v2 child (CPU, memory,
  pids, cgroup.kill), and bubblewrap with an actually qualified private
  namespace. Its task code sees only system runtime, read-only program/input,
  private /tmp and minimal /dev, without GPU nodes or network. Run through
  `/task/program.py`, read JSON at `/task/input.json`, return one JSON value
  on stdout. Aggregate cgroup quota/memory and per-job memory/pids enforced.
- Portable WASM works when cgroup accounting is readable but delegation is not.
  Wasmtime 51.0.0 is pinned, with no imports at all (not even WASI). This is a
  general arbitrary portable computation ABI, not an allowlisted task set.
  The module has one exported linear memory, `allocate(i32 bytes)->i32`,
  `run(i32 input_ptr,i32 input_bytes)->i64`. The return packs output address
  in high 32 bits and output length in low 32 bits; input/output are JSON UTF-8.
  `program` is the base64 module binary; its SHA is over exact base64 text.
  No host functions means no GPU, network, filesystem, subprocess, or system
  calls. Threads disabled, process address-space and Wasm linear-memory limits
  enforced; output size checked at the pure ABI; pidfd terminates exact process.
  CPU nice and measured duty cycle adjust to primary load, with explicit
  immediate preemption and pressure-triggered eviction. One module consumes
  at most one CPU thread; multiple native task slots use aggregate measured
  spare. No silent insecure native Python fallback.
- If neither enforceable namespace nor pinned portable runtime is available,
  host stays unavailable. No speculative guest execution.

## Scoped deployment/qualification

Use exact committed source only. Native controller requires the resource
recovery and late-result contract support in biomerte/providers.py and
biomerte/resource_recovery.py; the Mac worker uses existing supervised runner
with the CPU-specific pure recovery hook. Keep live core/source compatibility
with other authority/provider work. Do not activate until operator coordinates
the rollout.

Register contract definition through existing cap.define and dedicated provider
machine enrollment, granting exactly offer:host.rental.cpu.run:1 and
resource:rental.cpu.<provider prefix>. Existing machine-key transport stays on
Mac. Run rental_cpu_provider.py describe/run with explicit provider, data,
private state and existing Mac gateway runtime paths. No OAuth fallback.
Optional --portable-wheel points to owner-approved local pinned artifact.
The installer transfers only the exact 51.0.0 manylinux1 x86_64 wheel
SHA-256 cb4a48bae3de3c0ca99a67e05debbe4bfe48bea7f25ac71ee42fb3fd681ef93c,
verifies bytes remotely and extracts into isolated
/workspace/biome-rental-cpu-runtime/wasmtime-51.0.0, never touching primary
Python environment or network installing on a paid host. It does not retry a
failed setup blindly. The package is loaded only by auxiliary commands.
The Linux arm64 musl wheel used for disposable Docker qualification is
e830918bde48ba39c514de5e8fe4662ce2810ac9d82dc421daaf550fe7a7dd54.

Actual read-only 2080Ti Nova lease 68365294 qualification: Linux cgroup v2
read-only, no delegated controllers/bubblewrap/Wasmtime, pidfd supported.
CPU quota 8.77714 equivalents, not 64 visible CPU affinity; memory limit
98,077,507,584 bytes, current ~11.81 GB, zero pressure/OOM events. Four
0.75 s observations primary CPU 0.003–0.040 equivalents, spare target
6.990–7.019. These are sampled idle-inference measurements, not a permanent
reservation. Native namespace mode unavailable here; isolated portable
runtime must qualify before admission. No extra rental is authorized.

Rollback: stop only auxiliary provider, preempt its exact per-lease groups,
publish offline through the same native registry and preserve durable action
custody for later recovery. Never destroy or alter primary rental state or
guardian. Remove no source, primary data, or unrelated runtime.
