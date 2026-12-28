# Single-host Room deployment and recovery

**28 December 2026 · PR [362](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/362) · Release candidate.** The live LaunchAgent on the Mac is unchanged. The enrolled qualification did not establish sustained physical progress, a successful hand operation or an NVIDIA transfer. No renderer, inference process, GPU instance or catalog was installed or restarted on the rental.

[Exact deployment inputs](benchmarks/results/execution-host-manifest-20261228.json) · [Measurements](benchmarks/results/execution-host-20261228.json) · [Supported NVIDIA image and probes](EXECUTION_GRAPHICS.md) · [Journal and previous runs](EXECUTION_HOST.md)

## What runs where

The previous whole-host implementation at `300118f43ed5c4fb049520304725647e50616764` provided a director and an isolated browser. The installed Mac process was still launching `server.py` without the hosted option from `portrait-updates/studio-1836/release-mdhaf0sd/source/providers/room-resident`. The live renderer returned the persisted Float64 quilt and enrolled outfit. Its separate numerical runtime manifest omitted CUDA. The functioning CUDA experiments and the production service used different artifacts.

| Component | With a remote owner | With a local owner |
|---|---|---|
| Physical writer | One private Room process, native World and a sandboxed Chromium scene on the admitted Linux host | Same World and browser on the Mac with the full CPU path |
| Numerical and contact work | Browser and colocated Node session use the existing variational CUDA child, endpoint validation and contact receipts. The portable sparse path is available where Apple Accelerate is absent. | Same constitutive model, topology, native contact and acceptance rules. Mac sparse solves can use Accelerate. |
| Body, quilt, garments and interactions | The owner retains all active simulation and WebGL state. A drain includes the current pose, fit controller, active operation, garment history, topology, contacts and material clocks. | The same snapshot is imported and read back before eligibility. |
| Viewer and observer | Mac proxy forwards camera controls and requested JPEG frames. Each viewer has its own epoch and input sequence. An observer can move while the body is busy. | Same interface over loopback |
| Perception | A consumer on the same verified lease uses the private loopback endpoint. Other consumers use the authenticated controller route. Sensory reads validate epoch, body frame, revision, content and age. | Local readers use loopback. An off-host reader gets a checked observation. |
| Control and persistence | Mac retains the owner API, local Quinn, memory, Android bridge, media records, enrolled asset, placement logic and the durable recovery journal. The resident's primary inference service stays under its existing controller. | Same control plane, plus the physical process |

The live service starts explicitly in hosted mode. It suppresses its legacy physical renderer and vision watcher. Local clock processing continues for phone and administrative work. Committed physical fields are projected back to the Mac. The mirror never integrates a second copy of the body. A pending input is separate from admission and from the eventual native effect. Legacy Mac scene mutations are refused while a hosted owner exists. Physical owner operations use the execution API below.

The numerical interface is loopback. The remote process gets the code bundle and private rig at launch. It sends metadata, requested views, sensor observations and periodic checkpoints. After one full transfer, unchanged compressed array ranges can reference the previous confirmed snapshot by digest. The Mac reconstructs a complete snapshot, validates it, and atomically replaces the SQLite head with matching receipts. The local writer never waits on a WAN reply for each integration interval. Changed arrays, whole snapshots after lost delta parents, and handoff bytes still use bandwidth.

## Release and qualification

Pin implementation commit `1610d3dc2877c8a294fa524df3fbfaf6d6896a6a`, Git tree `392c0fa4dc1971de2975a1e49f2ff8a82e27c2f2`. The shipped host hashes to `c47ed0075f47b96b9fdb0d0550dc80604e8b45e4017853559c4a40da608a4962`. The manifest includes per-file SHA-256 values for the 174 staged files and 96 additional inputs including the native sources, browser code, package lock, installer dependencies and container recipe. The manifest checker is a separate reporting tool. Run it from this documentation revision against the pinned implementation files. A later branch head can change the deployed bytes.

Use a private full checkout for the Mac controller, including the BiomeRTE Python packages. From `providers/room-resident` run the following before changing the LaunchAgent.

```sh
umask 077
export PYTHONPATH=.
npm ci --no-fund --no-audit
python3 -B -m benchmarks.execution_manifest --check benchmarks/results/execution-host-manifest-20261228.json
python3 -B execution_graphics.py
python3 -B -m benchmarks.execution_replay --arms remote local --workloads quilt garment --seconds 180 --drain-timeout 600 --progress
python3 -B -m benchmarks.execution_sensory --timeout 180
```

An empty graphics inventory means there is no eligible running primary in the existing rental inventory. A successful CUDA profile alone cannot supply Chromium, the NVIDIA graphics libraries, sandbox support, render-node access or room for both workers. See [the graphics contract](EXECUTION_GRAPHICS.md). The saved manifest leaves the missing remote image and qualified CUDA binary digests null. The deployed CPU catalog cannot supply those digests.

For a qualified, already running lease, the Mac reads `data/vast-compute/textile-session-runtime/{release,manifest}.json`. It requires the exact [variational-v2 qualification](TEXTILE_REMOTE_SESSION.md), verified source, binary, enrolled asset, GPU identity and driver. The primary reserve is at least 16 GiB. Allow 2 GiB VRAM and 4 GiB host RAM in addition to the declared numerical allocation. The check includes actual CPU load, threads, available memory, driver visibility, budget stop, lease identity and deadline. Only after admission can the existing installer stage missing pinned numerical artifacts. It runs while the CPU owner is still working.

With an eligible host, a serving primary and the legacy enrolled origin still available, the following command creates a private placement record. These are example observation and amortization windows in seconds. It issues advisory visual checks and tests the isolated simulation. It never dispatches an action to the live resident.

```sh
python3 -B -m benchmarks.execution_calibrate --seconds 180 --timeout 600 --horizon 1800
```

The command replays identical initial state for garment adjustment and a right-hand quilt grasp. It checks fresh eye, body and tactile receipts, visible camera response, accepted seconds, native operation success, actual GPU activity and primary answer timing. It then requires Mac → rental → Mac, deliberate interruption of the isolated auxiliary service, and recovery on the Mac. Each leg checks the loaded SHA-256, clock, sequence, ownership epoch, accepted advancement and stale inputs. Only a net gain including drain and load costs can publish `data/execution/trials.json` atomically. The primary comparison includes the eye wait. The two interaction samples screen for regressions. A longer run is needed to characterize tail latency.

## Activation and operation

Keep the existing service on its last known good release until enrolled qualification succeeds. Preserve the launch configuration and a consistent private backup of the data directory. Quiesce legacy physical activity first. A cold origin requires an enrolled model, the persisted Float64 quilt, no in-flight action and no grip. It cannot recover browser-only history absent from the legacy save. Subsequent migrations use the full host checkpoint. Never seed from a preview, a replay journal or a partial legacy operation.

```sh
python3 -B install_mac.py --execution-host
```

The installer remembers this option on subsequent updates and checks any prior journal before replacing the process. It verifies the static listeners and waits for the hosted owner and mirrored boundary. The equivalent process arguments are `python3 -B -u server.py --execution-host`. Run only one service for the enrolled data. The supervisor initially starts locally and considers eligible measured placements at 60-second intervals. Source, enrolled model, outfit or release drift invalidates the selection. Before a planned move the Mac drains, then acquires a new epoch. Startup failure, device fallback, primary preemption or impending lease expiry returns ownership to the Mac. After a partition the previous grant must expire unless a verified process-tree shutdown allows earlier release.

The paired owner dashboard uses `/view`. The viewer sends its epoch with the independent camera sequence. The controller does not send the private rig or solver payload to the viewer. Use the existing owner authentication for these routes.

| Request | Meaning |
|---|---|
| GET `/api/execution` | Current authority and sequence, observed state, unresolved inputs and placement errors |
| POST `/api/execution` with `id`, `epoch`, increasing owner `revision` and `payload` | Queue an immutable physical decision or a fit, supply or fabric command |
| POST `/api/execution` with just `id` | Check the durable admission receipt and any native effect |
| POST `/api/pause` with a boolean `paused` | Queue owner pause or resume. Its HTTP 202 receipt identifies the pending command. |
| POST `/api/execution` with `epoch`, `id`, `resolve` and `evidence` | Owner reconciliation after an uncertain delivery. Use `not_executed` only with affirmative evidence. Use `retire` to preserve an unknown outcome without replay. |

## Rollback

1. Withdraw `data/execution/trials.json` by renaming it privately. The active supervisor drains back to the Mac. Check that `authority.host_id` is `local`, the new epoch is current and the observed sequence matches the durable head. A controller restart also begins with the Mac. Leave the primary and its rental alone.
2. If the remote vanished, wait for verified shutdown or expiration. Inspect unresolved IDs, the last accepted material counter and pending operation before admitting more actions. A planned handoff must read back the exact boundary. An abrupt loss can recover only the last durable checkpoint. Unreplicated work and unconfirmed actions remain uncertain.
3. For a code rollback, stop the single writer and preserve the full private data, journal and SQLite sidecars using a consistent backup. Restore the exact source and dependencies matching that journal. Do not downgrade a newer physical snapshot into an incompatible release. To undo a first installation before new work, restore the saved legacy LaunchAgent and its matching data backup together. A legacy restore after new work would discard that progress. Prefer the current release in local-only mode.
4. For the checks recorded here, no live rollback is needed. The scratch journals were disposable. The original Mac remained the only live writer.
