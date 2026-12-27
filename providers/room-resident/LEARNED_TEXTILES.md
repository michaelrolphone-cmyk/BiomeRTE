# Qualification of pretrained textile dynamics

**No learned update is enabled.** The solver remains local and authoritative. Both upstream demos have concrete blockers. This checkout includes reproducible preflight, an opt-in runner for the official examples, and offline comparison against the Room's solved workshop trajectories. It contains no external model, automatic download, device rental or training job.

## Source, assets and licensing

Inspected on 26 December 2026. Both pinned git checkouts were read directly. The code licenses below refer to the repositories. No separate grant covering the external archives was found in the repositories. Confirm the applicable model and dataset permissions before use or redistribution.

| Source | Official demo | Assets |
| --- | --- | --- |
| [HOOD 9bc1076](https://github.com/Dolorousrtur/HOOD/tree/9bc1076195979ac6c027fdd729c6e960cad62f2a), [MIT](https://github.com/Dolorousrtur/HOOD/blob/9bc1076195979ac6c027fdd729c6e960cad62f2a/LICENSE) | `Inference_from_any_pose.ipynb` with the shipped mesh config, T-shirt, `postcvpr.pth`. The README also lists `cvpr_submission.pth`, `fine15.pth` and `fine48.pth`. | [hood_data.zip](https://drive.google.com/file/d/1RdA4L6Fy50VsKZ8k7ySp5ps5YtWoHSgs/view), 604,239,517 bytes. The [actual loader](https://github.com/Dolorousrtur/HOOD/blob/9bc1076195979ac6c027fdd729c6e960cad62f2a/datasets/from_any_pose.py) also opens the configured female [SMPL](https://smpl.is.tue.mpg.de/modellicense.html) model, even with mesh inputs. That model has separate academic-use terms. |
| [ContourCraft d606432](https://github.com/Dolorousrtur/ContourCraft/tree/d606432c2f7e96b05664e6a4ffb9d1cb98705baf), [MIT](https://github.com/Dolorousrtur/ContourCraft/blob/d606432c2f7e96b05664e6a4ffb9d1cb98705baf/LICENSE) | `Inference_from_mesh_sequence.ipynb`, skirt with its authored pins, `contourcraft.pth`. [INSTALL](https://github.com/Dolorousrtur/ContourCraft/blob/d606432c2f7e96b05664e6a4ffb9d1cb98705baf/INSTALL.md) also lists `hood_cvpr.pth` and `hood_final.pth`. | [ccraft_data.zip](https://drive.google.com/file/d/1NfxAeaC2va8TWMjiO_gbAcVPnZ8BYFPD/view), 883,651,710 bytes. Its mesh loader skips body model construction. [CCCollisions](https://github.com/Dolorousrtur/CCCollisions) says the [torch-mesh-isect license](https://github.com/vchoutas/torch-mesh-isect/blob/master/LICENSE) applies. The referenced license lists noncommercial scientific research, education and artistic projects. Check its full terms before reuse. |

### Archive verification on 26 December

The public download links supplied the complete ZIPs. Both matched their Drive byte lengths and the SHA-256 values pinned in `benchmarks/learned_textiles.py`. The preflight now streams each required input to compute its hash before deserialization. It verifies the staged copies again before the upstream example can load them. The file digests below come from this download, with the outer Drive hashes providing the independent check.

| Demo input | Uncompressed bytes | SHA-256 |
| --- | ---: | --- |
| HOOD `postcvpr.pth` | 20,777,971 | `155d2dd25e54756fc04b0d27996ebca3446b2a59d3a715bb1fb73407753ce5ea` |
| ContourCraft `contourcraft.pth` | 102,452,597 | `1ab8727a26652ce2f50965b89ddef1c8e1fc361ff05c820bf5d8d86d39ccc6df` |
| Both `mesh_sequence.pkl` files | 32,245,368 each | `1ad213334bf1bdb01bcc831f3c579afc063e832f0d7b99407a6f187d07b3059a` |

The HOOD checkpoint also matches `hood_final.pth` in the ContourCraft archive. Both ZIPs contain the same `contourcraft.pth`. The demo OBJ meshes had finite coordinates and in-range triangle indices. The T-shirt had 4,424 vertices and 8,710 triangles. The skirt had 7,755 vertices and 15,231 triangles. These are different physical inputs despite the identical motion file.

The two ZIP directories contained 66 and 173 entries respectively. Neither had an apparent license, README, terms or notice file, or a ZIP comment. Neither contained `SMPL_FEMALE.pkl`. A canonical OBJ cannot supply the model parameters. Checkpoint and example asset usage rights remain unverified. No pickle was deserialized, external terms accepted or assets added to this repository.

- The [HOOD training instructions](https://github.com/Dolorousrtur/HOOD/tree/9bc1076195979ac6c027fdd729c6e960cad62f2a#training) point to the [VTO dataset](https://github.com/isantesteban/vto-dataset). Its README describes CMU motions converted through SURREAL and simulated garments. No explicit data license was evident in the repository listing or README.
- ContourCraft describes CMU sequences from AMASS for training and evaluation. The [AMASS dataset license](https://amass.is.tue.mpg.de/license.html) limits use to designated noncommercial purposes and restricts redistribution and training for commercial use. The mesh demo reads an example sequence directly. Neither training dataset is a prerequisite for running the provided mesh examples.
- The code, data, SMPL model and collision extension have separate terms. No permission to redistribute weights or incorporate them in a commercial workflow was established. The noncommercial [collision dependency terms](https://github.com/vchoutas/torch-mesh-isect/blob/master/LICENSE) also restrict training for commercial use.

The supplied Linux environments use Python 3.10. HOOD pins PyTorch 2.0.1 with CUDA 11.7, PyTorch3D 0.7.4 and PyG. ContourCraft pins PyTorch 2.5.1 with CUDA 12.4 and PyG 2.4.0, plus PyTorch3D, Warp, cuDF, cuGraph and the compiled CUDA collision extension. Both configs target `cuda:0`. An Apple M2 lacks an NVIDIA CUDA device. Enabling Metal in PyTorch would still leave the compiled CUDA graph and collision operations unresolved. A separate compatible NVIDIA host is the shortest test path. No machine was rented.

## Running the reference demos

Use isolated environments from each project's installation instructions, the pinned clean repository, trusted and licensed local inputs and a disposable working directory. From the Room source tree run either preflight independently. Add `--run` only for a trusted setup. The tool checks the snapshot, selected files, major imports and CUDA and returns status 2 with null measurements on blockers. It cannot establish license entitlement. The original demos load executable pickle data.

```sh
python3 benchmarks/learned_textiles.py hood --repo "$HOOD_PROJECT" --archive "$HOOD_ZIP" --smpl "$SMPL_FEMALE"
python3 benchmarks/learned_textiles.py contourcraft --repo "$CCRAFT_PROJECT" --archive "$CCRAFT_ZIP"
PYTHONPATH=.:tests python3 -m unittest test_learned_textiles
```

The runner compiles the pinned example cells and executes the authors' model calls unchanged. The checkout's HOOD configuration already selects the mesh example. Its repeated notebook block points at an author's local drive, so the runner uses the equivalent earlier load and rollout cells that read the configured data root. It supplies paths in memory, stages only required files and discards outputs after measurement. It seeds random material sampling, synchronizes CUDA, separates setup from sample loading through output serialization and reports PyTorch peak allocation, actual material values and predicted steps. ContourCraft's two input history states do not count as predictions. Its collision counts come from the demo's cloth triangle detector. They omit body penetration depth. Repeat in fresh processes and retain each timing. These two examples have different geometry and workloads.

The earlier M2 preflight found no CUDA device and missing graph dependencies. On Linux x86-64 with Python 3.12.16 both clean source checks and cell compilations succeeded. With both archives and all six selected entries verified, the two `--run` commands exited 2 with null measurements. No NVIDIA device was exposed. Missing common imports were `torch`, `torch_geometric`, `pytorch3d`, `smplx`, `omegaconf`, `munch` and `trimesh`. ContourCraft additionally lacked `cccollisions`, `cudf`, `cugraph`, `warp` and `torch_scatter`. HOOD still needs a licensed female SMPL model. The runner can report ContourCraft's own CUDA event time per forward call separately from the synchronized sample-to-save throughput. Neither example produced any predictions, memory or timing samples. No official or hybrid timings, tactile validity, speedup or training estimate can be inferred.

### Existing SenseNova host and live connection

A read-only sample through the Mac's already connected serving session identified an NVIDIA TITAN X (Pascal) with 5,255 of 12,288 MiB used. Five samples one second apart showed 0% device utilization. That short window says little about headroom during a decision. The host's default Python 3 could not discover torch, torch_geometric, pytorch3d, warp, cugraph, smplx or cccollisions. This observation is specific to that interpreter. The model server's environment was left intact. No new host, inference or training job was started.

Using the existing SSH connection, a single persistent echo process read 240,000 random bytes and returned the first 120,000. The Mac checked every response. This represents 10,000 float32 XYZ positions, velocities and a returned displacement field. After a 2,769.801 ms warmup, the ten wall times in ms were 2553.410, 2066.622, 1613.062, 1435.694, 1233.292, 1185.494, 930.804, 933.196, 1060.673 and 870.373. Aggregate payload throughput was 0.259 MB/s over 13.883 s. The conventional median was 1,209.393 ms, the nearest-rank p95 and p99 both 2,553.410 ms. The sequence trended down, so these samples are unsuitable for a steady-state bandwidth forecast. Even the fastest exchange took over 39 × the entire 45 Hz step before graph construction, GPU copies, inference or validation. This measures the application path including pipes, encryption and host scheduling. It cannot isolate the link capacity. There was no reason to offload authoritative tactile contact over this route.

On the M2, five shared-load AGX samples a second apart showed 99, 98, 98, 98 and 98% utilization and 8.85–8.87 GB of system memory in use by the GPU. These are system totals. The timed JavaScript solver was running on the CPU. Neither GPU was reserved for this task, and no GPU speedup or sustained spare capacity was established.

## Matched Room trajectories

```sh
node benchmarks/learned_rollout.mjs capture cotton sphere 90 .04 > native.jsonl
node benchmarks/learned_rollout.mjs summary native.jsonl
node benchmarks/learned_rollout.mjs convergence cotton
node benchmarks/learned_rollout.mjs compare native.jsonl candidate.jsonl
```

Use any preset, `drop`, `sphere`, `cut`, `layers`, `stitched` or `sweep`, the count of 45 Hz steps and material grid pitch in metres. The first line stores the initial state. Each subsequent JSON line records experiment settings, frame index, elapsed step milliseconds and the full workshop snapshot. The cut occurs before the first dynamics step. Time includes any cut, excludes scene drawing and offline snapshot export. Capture contains no private avatar data. Keep inputs and initial state identical for the candidate run. Record all transfer, inference and mechanical correction inside its step timing. The final comparison requires an independently produced Room trace. The official demos do not use those inputs.

The comparison matches identities across reordered pieces and requires identical material, UVs, faces, revisions and time. It computes mass-weighted RMS position and velocity errors, largest edge strain difference, contact and grip disagreements and support-force estimate discrepancies where available. It recomputes shell, kinetic and gravitational energy, floor clearance, and sphere depth at the closest point of every triangle. Peak energy gain is relative to release. The moving support can do external work, and its reported work bound is an estimate. Trace size describes verbose JSON storage. It says nothing about available network bandwidth. Unknown or failed runs cannot qualify for production. Diagnostics printed by the tool establish no physical acceptance tolerance.

### Dynamic and joined controls

```sh
for scene in stitched sweep
do
  node benchmarks/learned_rollout.mjs capture jersey "$scene" 450 .05 > "$scene.jsonl"
  node benchmarks/learned_rollout.mjs summary "$scene.jsonl"
done
```

For `stitched`, two panels begin 2 mm apart and a single workshop stitch joins both layers 10 mm to the side of centre. The stitch is set up before timing. For `sweep`, the sphere moves laterally with 45 mm amplitude at 1 Hz. Both its start and end coordinates are recorded on every step. Comparator checks include the motion, time continuity, tool state, fitted rest charts, attachment references, seam material points, stiffness and strength. It computes the seam extension from the solved triangles, adds tensile spring energy, compares strain history and force estimates and counts touch and grip disagreements. Touch comparisons cannot establish physical contact accuracy on their own. No model generates contact receipts.

These are newly measured cold Linux x86-64 Node 24 controls on the deployed textile source at `ac1f4f0`, using the new offline harness. Each row covers 10 simulated seconds under variable shared load. Step quantiles use nearest rank. Timing excludes drawing, serialization, transfer, sensing and inference.

| Jersey, 50 mm pitch | Wall s | Median / p95 / p99 / max ms | Accepted substeps | Interval retries | Positive residual J |
| --- | ---: | --- | ---: | ---: | ---: |
| Stitched | 5.224 | 8.10 / 22.08 / 58.01 / 264.32 | 450 | 0 | 1.25 × 10⁻⁸ |
| Moving sphere | 1.737 | 2.85 / 9.36 / 18.96 / 33.41 | 1,114 | 191 | 0 |

All 450 steps per scene reported work checks. Peak post-step seam extension was 1.78 µm with 1.18 mN estimated peak tension. The moving sphere reached 0.10053 mm peak sampled penetration and a cumulative 0.226 J external work bound. Two additional independent 45-step controls per scene agreed exactly on mass-weighted position and velocity, strain history, contact flags and seam extension where applicable. These runs used the same native solver. They provide a repeatability check, with no evidence of learned speedup or physical calibration.

For a paired candidate measurement, add a top-level `profile` on **every** post-initial row of both traces. Supply disjoint measured milliseconds for `graph`, `transfer`, `inference`, `correction`, `fallback`, `native` and `render`, plus the boolean `fell_back`. Count the entire discarded proposal and subsequent native fallback in `elapsed_ms`. Include transfer both directions and synchronize asynchronous work. Time the render separately after the solve. Use zero only for stages that genuinely did no work. Keep the hardware, workload, renderer and timing boundaries matched. The tool rejects incomplete profiles, negative costs and stage sums that exceed wall time. End-to-end savings are the reference mean minus candidate mean including rendering and failures. A positive value only describes the recorded timing difference. With no profiles, the fallback rate and savings remain null. Break-even, held-out accuracy, correction quality and long-term learned stability are still unknown.

## Solver experiments before considering supervision

The sphere case releases a flat 300 × 240 mm panel at 170 mm above the floor, centred horizontally over a sphere of radius 55 mm, centre height 50 mm. The default 40 mm maximum pitch gives 63 vertices. The assumed cotton swatch weighs 11.52 g and starts with 19.212 mJ of gravitational energy. The following fixed-step sweep covered 2/3 second each, disabling retries. Every substep is included, including the release state for peak energy.

| Substeps per 1/45 s | Iterations | Peak total energy (mJ) | Largest axial extension | Max sphere penetration (mm) |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 6 | 58,885 | 83.7% | 1.722 |
| 1 | 24 | 11,461 | 48.3% | 0.830 |
| 2 | 6 | 1,566 | 26.1% | 0.165 |
| 4 | 6 | 164.1 | 10.9% | 1.121 |
| 8 | 6 | 54.87 | 6.32% | 0.437 |
| 16 | 8 | 24.84 | 4.17% | 0.134 |
| 32 | 8 | 19.21 | 1.75% | 0.032 |

A separate instrumented run localized the energy error. At frame 6, pass 3, projecting the contacting triangles around the sphere raised membrane energy from 1.597 mJ to 2.306 J. The adjacent triangles could not accommodate that correction before the end of the step. At frame 10 the last projection raised membrane energy from 3.143 to 59.56 J, while kinetic energy decreased. Removing self-contact left the peak unchanged. Removing bending still produced 56.22 J. More iterations alone left a large error. Collision depth did not decrease monotonically with timestep.

A development build with six binary retry levels was compared with `1dcf55f` on Linux x86-64, Node 24, 90 steps each, using the same input including the preset data. For the baseline, the previous dynamics read the legacy scalar fields and the new offline diagnostic read the resulting positions. The timings are single cold runs under concurrent load. They exclude draw, serialization and networking.

| Swatch | Max sphere depth, old → adaptive (mm) | Mean workshop time, old → adaptive (ms/step) | Adaptive final kinetic energy (nJ) |
| --- | ---: | ---: | ---: |
| Cotton | 1.957 → 0.010 | 1.16 → 124.71 | 1.17 |
| Jersey | 2.807 → 0.389 | 0.97 → 40.90 | 4.92 |

Neither adaptive rollout exceeded release energy at the recorded frame boundaries. One cotton frame gained 0.179 µJ over its previous frame. The same build also completed 90-step free-drop, cut and two-layer traces for both fabrics. Final kinetic energy was below 1 pJ for each. No trained prediction participated. Running the [two fitted coupons](TEXTILE_MATERIALS.md) on the 40 mm sphere fixture for 15 frames gave worst depths of 0.0035 mm (plain) and 0.0076 mm (twill). There is no matching physical drape measurement.

Mesh refinement exposed a remaining error. On the same cotton fixture at 15 frames, maximum penetration was 0.0135, 0.0101, 0.0080 and 0.0052 mm at 60, 40, 30 and 25 mm requested pitch respectively. The finest mesh exceeded release energy by 0.553 mJ (2.88%) at six retry levels. In an otherwise identical isolated run, seven levels reduced the peak depth to 0.0039 mm with no sampled energy increase. Time rose from 1.82 to 2.21 s for 15 steps. The observed effects depend on the tested refinement policy. Retest the shipped configuration and moving, gripped and sewn cases before using trajectories as training targets.

### Seven-level reference rerun

The reference implementation at `6b487ae` reuses accepted substep resolution, tries coarser intervals every fourth step and allows seven halvings. At 40 mm pitch and 90 steps on Linux, cotton peaked at 0.01415 mm sphere penetration, averaged 51.96 ms per step and finished at 1.51 µJ kinetic energy. Jersey peaked at 0.02795 mm, averaged 17.86 ms and finished at 6.59 nJ. Neither exceeded initial energy at frame boundaries. These are individual runs under variable load. The 25 mm cotton retest over 15 steps reached 0.00236 mm penetration with no sampled rise over initial energy. The two 40 mm fitted coupons peaked at 0.01528 mm and 0.00571 mm respectively over 15 steps. Separate 90-step jersey cut and cotton two-layer traces ended at 6.53e−36 J and 1.94e−14 J kinetic energy. Low kinetic energy alone cannot tell whether friction or excess numerical dissipation caused the cloth to settle. These tests do not qualify a teacher model.

For a 10 s check at 45 Hz and 40 mm pitch, `39da710` completed all four 450-step Linux rollouts. The cotton and jersey sphere drops again peaked at 0.01415 and 0.02795 mm penetration, respectively. Their final kinetic energies were 5.27 × 10⁻¹¹ and 4.77 × 10⁻¹¹ J. The jersey cut and cotton stack finished at 2.01 × 10⁻³⁵ and 1.92 × 10⁻¹⁴ J. No sampled total exceeded release energy. The largest positive step in jersey sphere contact was 14.86 nJ. Wall times for the four solves were 33.79, 59.28, 1.69 and 2.58 s respectively. Sustained contact remains expensive relative to simulated time. These fixture timings exclude rendering, transfer, tactile sensing and inference.

### Final cold-run comparison

After the additional [rail regression and iteration retry](TEXTILES.md), the 450-step runs at `180e2e9` gave identical peak sphere depths and final kinetic energies to the figures above. All runs used the native solver. For wall time we also ran three sequential fresh Node processes per material and revision on the same Linux host. The older case used the `1dcf55f` workshop, mesh, physics and collider modules with the same preset data and offline distance diagnostic. The table shows the median of three 90-step mean solve times. The reported ranges reflect host and warmup variation. They exclude serialization, drawing, network transfer and tactile processing.

| Swatch | Peak sphere penetration, initial → final | Initial ms/step (range) | Final ms/step (range) |
| --- | ---: | ---: | ---: |
| Cotton | 1.957 → 0.01415 mm | 1.07 (0.92–2.11) | 51.48 (47.11–56.81) |
| Jersey | 2.807 → 0.02795 mm | 1.22 (1.10–1.47) | 20.83 (20.51–21.30) |

The cotton mean exceeds the 22.22 ms step budget before any sensing or drawing. The jersey mean leaves little margin. The position traces are useful for regression testing but drape and friction remain mesh- and rate-sensitive. These fixtures cannot establish generalization or learned acceleration.

## What would justify adaptation

1. Reproduce the official unmodified baseline first. [HOOD](https://arxiv.org/abs/2212.07242) propagates information over a mesh hierarchy. [ContourCraft](https://rtur.io/contourcraft/) adds cloth contact and intersection recovery. Both mesh examples use 30 Hz regular steps, scalar Lamé coefficients, density and scalar bending. Neither directly consumes the Room's coupled material matrices and strain memory. Never compare a 30 Hz demo with a 45 Hz Room step as if their physical inputs matched.
2. Once qualified, start from a frozen checkpoint. [MeshGraphNets](https://arxiv.org/abs/2010.03409) provides a comparison for changing mesh resolution and connectivity. Keep posed native triangles, moving hands and tools. Cache per-piece connectivity until a cut, remesh or new join. Encode material-frame matrices, relaxed strain, reference geometry, current positions and velocities, nearby contact geometry, external loads, grips and seam constraints. Test coarse mechanical control with a learned fine residual. A small input projection and residual head would be the first adaptation to test if the frozen network fails. No data supports a training budget yet.
3. Reject stale topology, missing material coverage, out-of-distribution strain, uncertain contacts or nonfinite results before correction. Compare the corrected result to the native path including seam extension, momentum, signed clearance, energy and independently measured tactile outcomes. Revert the whole step on any unmet tolerance. Learned motion must never create a hand receipt. Keep the local solver as sole state owner.
4. Hold out entire material families, cut patterns and contact sequences. Include long idle rollouts and disturbances. Establish tolerances with repeated physical measurements and a numerically converged reference. Count graph construction, collision correction, fallback frequency, transfers and rendering. Scoring displacement alone cannot justify adoption.
5. At 10,000 vertices, exchanging float32 XYZ position, velocity and returned displacement would already move 360 kB per step or 16.2 MB/s at 45 Hz, before colliders and protocol overhead. The [measured echo](#existing-sensenova-host-and-live-connection) exceeds the 22.22 ms contact budget. End-to-end inference cost and sustained spare GPU capacity remain unmeasured.
