# Dedicated GPU Z-Image LoRA benchmark

This opt-in benchmark uses an isolated Vast lease and the Room's native, pinned
MFLUX CUDA training stack. It does not resume or update the source job. The only
source-job inputs copied into the bundle are the frozen training settings and
histograms of image header dimensions and caption word counts. Original media,
captions, adapter, optimizer and credentials are not sent. The runtime creates
its 128 neutral fixture images on the rental.

Preflight without renting:
`python -B coordinator.py prepare <benchmark-id> --source-job <source-id> --prepare-dir /tmp`

The explicit `run` command creates one lease, using a fresh lowest eligible
single dedicated GPU offer under the existing admission lock. Supply the
highest currently authorized offer rate with `--max-rate`. The independent
guardian handles the shared $1 floor and the benchmark releases its lease on
exit. Use `--allow-concurrent` only when concurrent spending is authorized. Shared
admission reserves for active peers and preserves the same $1 floor.

Compare baseline batch 1, disabling the low-memory loop, releasing frozen
components, checkpointing off when headroom is measured, then batch
1/2/4/8/16/32 with checkpointing on. Each point gets a new native training
process; installed model and frozen encoding cache are shared. The runner
records real native optimizer step counters, excludes warmups, and saves
wall time and MLX and nvidia-smi memory data. No production checkpoint is
modified; only output checkpoint writes are suppressed for neutral trials.
The benchmark cannot infer training quality or a tensor-vectorized forward
from native MFLUX's per-example loss mean. Results do not imply equal
optimizer-update counts for equal image exposure at different batch sizes.

### Recover a verified B16 executable-graph cache abort

For an existing eligible lease, an exact native `MLX_CUDA_GRAPH_CACHE_SIZE`
thrash error retries that one native batch point in a clean process with
`MLX_USE_CUDA_GRAPHS=0`. Earlier attempts and timing receipts are preserved.
No other error triggers this retry, and an already graph-off failure is
terminal. The environment switch changes CUDA scheduling, not model
precision, gradient checkpointing, or the native optimizer.

When the original lease already released, `--from-graph-cache-benchmark ID`
requires a prior B16 cache-failure receipt, unchanged native code and
neutral fixture metadata, and the same dedicated GPU model. That preflight
can run in `prepare` mode without renting. A later authorized `run` starts
directly at B16 without repeating the known failing graph-enabled arm.
