# Fabric and sewing in The Room

[Current qualification results and reproduction](#qualification-follow-up-on-pr-362)

## Using the workshop

In an enrolled Room, open Wardrobe → Fabric & sewing supplies. Choose **Complete worktable**, select a material, dimensions, colour and pattern, then choose **Supply items**. Existing saves start with no extra furniture. Supply the complete table once and add individual pieces or tools as needed. A new table uses the same initial location. The **Sheet over mattress** option uses the mattress's current transform. It leaves the existing quilt in place.

The **Inspect** menu lists every panel, tool and join by ID. Details include computed mass, topology, parent, stretch, contacts, article membership, holding hands, seam extension, available thread and tape readings. Owner **Fabric Grab** ray-picks the nearest visible mesh. Its temporary drag ends on release. A resident grip is independent. The owner can adjust width, length, depth, overall scale and attachment on the selected piece. **Change fabric on selected piece** replaces that fragment’s material. The edit keeps the print, fit, geometry, velocity, strain history, grips and sibling pieces. Mass changes in proportion to the new areal density. Future cuts inherit their immediate owner’s material.

The resident can select two material points on a sheet with different hands. A subsequent command must identify the hand when the same panel has two grips. Tools require one hand. Failure to reach an item, lost contact, missing thread or a stroke away from fabric can leave the requested result unachieved.

| Native action | Inputs and physical result |
| --- | --- |
| `take_textile` | Select an ID and hand. For cloth, choose an original material coordinate in metres. A grip requires opposed solved pads near that point. |
| `move_textile` | Target hand XYZ in room metres and optional yaw in radians. The tool rotates with the measured pad axis. A slipping grip can be lost. |
| `release_textile` | Fingers open. Gravity and remaining grips or joins continue acting. |
| `operate_tool` | Request 0–1 closure. Measured pad spacing drives actual travel. Check the resulting events, including misses. |
| `wear_textile` | Bring a held point near a selected joint to fit the article. Other vertices remain dynamic. Permanent joins determine which pieces share a wardrobe entry. |
| `remove_textile` | Clear the fitting while holding the piece. Seams and inventory identity survive. |

These are native action arguments. There is no production garment recipe. Reference images can be examined through existing vision facilities. A motion label and selected measured operations can train the existing native motion learner. The model supplies movement estimates. A subsequent physical attempt must still establish its own grip and effects.

## Physical state and ownership

- `textiles.py` issues supply IDs and epochs, resolves commands, exposes measured state, and validates renderer packets before updating the World. The renderer reports the current action ID, epoch, room revision and increasing step. SQLite checkpoints and capture frames preserve the mesh, previous integration positions, grips, seam references and tool state. Owner supply and fitting changes invalidate older renderer packets.
- `web/textile_mesh.js` stores reference coordinates in metres, triangle connectivity, current and previous positions, and persistent ancestry. The cutting plane intersects deformed faces over a finite interval. A stroke resolves adjacent endpoints to one material thickness in the reference chart. Nearby samples reuse the corner or split edge without moving existing particles. Sub-thickness cuts may merge. Interpolated UV and both position fields preserve material location and local velocity. Split vertex fans open the slit. An actual blade crossing a solved thread segment severs the stitch. Nearby joins remain bound to their own material points. A thread cut alone is recorded separately from a panel cut. The largest connected component retains its ID. Disconnected children acquire new IDs. Per-root reference area and mass are checked before accepting a save.
- [Material definitions and measurements](TEXTILE_MATERIALS.md) specify construction, unit conventions, provisional assumptions, fitting, independent tests and errors. `textile_materials.py` generates `web/textile_presets.js`. The render material uses fibre-scale repeat pitch and surface roughness separately from the print and mechanical mesh.
- `web/textile_shell.js` uses the reference chart to calculate triangle strains, area-weighted mass, coupled stress and its tangent. Block XPBD updates solve all three strain components together. A symmetric Cholesky solve and a trust region on the material gradient reduce numerical cancellation on narrow elements. Dihedral hinges use directional bending stiffness and local area. Elastic storage, viscous dissipation and time-dependent relaxation are distinct. A cut transfers each child triangle's internal state from the source face.
- `web/textile_physics.js` advances workshop cloth at 45 Hz independently of drawing, normally with six sweeps. It scales velocity by the previous accepted interval and uses exponential velocity decay. If contact adds excess energy to a checked step, it rolls back geometry and internal strain and bisects time up to seven levels. The check includes gravity, motion, stretch, bending, seam and clamp work. When smaller intervals increase cumulative positive energy error, it retries the parent interval with up to four times the original sweeps and selects the lower residual. The report gives interval retries, iteration retries, accepted substeps, check coverage and the residual positive increments in joules. For moving capsules, the solver allows work bounded by the largest endpoint speed and the normal impulse with its friction cone. This is an estimate. A fixed grip contributes its capped spring potential. The change in prescribed target between steps remains external work. After the last retry, a finite positive residual is reported. The renderer caps per-update elapsed time at 180 ms, so a sustained overload can slow simulated time.
- `web/textile_contact.js` refits swept bounds for vertex–face and edge–edge pairs. Conservative advancement finds candidate contacts, then distributes normal and tangential corrections by inverse mass. Layers and recut pieces refresh contacts on every sweep. At a new slit the barrier grows with the actual separation of opposing edges up to the full thickness. Capsule endpoints and axes interact with triangle interiors and edges. Relative motion supplies static and sliding friction. Reach and overlap use the native pose. Body capsules, sampled clothing and quilt surfaces are still geometric proxies. Furniture uses the Room's 9 mm box margin. The finite solver can miss contacts created during a projection. An exhausted advancement search can constrain motion conservatively without a verified touch.
- The [quilt](ROOM_FABRIC.md) shares area density, damping, friction, continuous self-contact and swept body support. An explicit metric pattern enables shell mechanics. The old draped mesh has no such pattern and keeps authored rest lengths. Flattening those rows introduced about 900 J of artificial initial strain. Preserving the original metric removed the initial error but an experimental full-shell rollout still gained about 509 J in 250 steps and failed the desk and resident tests. The compatibility path retains the old grid with five passes. In the manual pull test, displacement from the comparison surface fell from 212 mm RMS after disturbing the sheet to 69 mm after straightening. A 20 mm sphere between nodes previously penetrated by more than 15 mm, and now clears the edge and triangle-interior checks. Neither measurement is a laboratory drape test.
- `web/garments.js` can convert the pleated overskirt's periodic shaped rest surface to local isometric triangle charts, retaining the sewn waist and native body barrier. The catalogue option `bottomMechanics: "metric"` is experimental. The Mac stress run stopped progressing during undersized garment testing. The isolated test process was stopped, and all existing looks keep the native fit, particle, shoulder, damped contact and swept arm logic by default. The catalogue supplies upper and lower material identities, roughness and relative damping. These fitted pieces still have native constitutive behavior and their existing visibility handling. They have no inferred flat pattern or new hidden attachments.
- `web/textile_shop.js` tests finite blade travel during closure. A needle stroke samples physically adjacent layers, consumes thread including the run from the preceding puncture, and creates breakable material-space links. Pad closure limits traction. A displaced material point can lose contact. Release requires the pads to open at the held point. The previous progress gate checked after the fingers had already opened. Seam and support forces are uncertain solver estimates, separate from the measured geometry. A clip makes reversible temporary links. A seam ripper removes a nearby stitch. The machine advances its phase with handle pressure and feeds contacting material after a threaded penetration. A spool transfers thread to a nearby needle or machine. Tape reports distance between two contact locations.
- `web/textile_view.js` owns the authoritative workshop in the source scene. The independent observer receives its current snapshot with the body pose. Captures carry workshop topology changes through `web/film.js` and `cycles_scene.py`. Geometry replacement is scoped to workshop objects.
- `web/body_tactile.js` tests native hand probes against actual visible triangles. `articulation.py` and `native_motion_learning.py` expose measured textile feedback alongside body evidence. `fabric_grounding.py` supplies the material footprint, vertex landmarks and continuous world projections for SenseNova. The physical effect receipt is independent of command admission.

### Materials

Owner POST requests to `/api/textiles` accept `kind` of `kit`, `panel`, `bedding`, `roll`, an individual tool name or `fit`. Panel dimensions and optional individual supply centres use metres. `quantity` is an integer. Seven original workshop responses remain estimates. Two wool-blend specimens have published loading data. The [full matrix format](TEXTILE_MATERIALS.md) is recommended for new materials. The following older nine-field input remains supported.

```json
{
  "kind": "panel", "material": "cotton twill", "color": "#3b6974",
  "pattern": "check", "width": 0.42, "length": 0.32, "quantity": 2,
  "properties": {
    "density": 0.24, "thickness": 0.00065, "warp": 0.93, "weft": 0.83,
    "shear": 0.52, "bend": 0.08, "friction": 0.52, "damping": 0.035,
    "roughness": 0.8
  }
}
```

Density is kg/m². Thickness is in metres. In this legacy input only, the other coefficients are dimensionless solver or surface responses from 0 to 1. Width and length fitting change constraint rest dimensions, while depth scales the local fitting offset. Neither changes reference mass.

## Qualification

Run from `providers/room-resident` with project dependencies installed. The native checks use a temporary database, a local enrolled `PORTRAIT_PACK` and isolated manual commands. They do not run the resident planner or alter her live memories.

```sh
export PYTHONPATH=.:tests
node --test --test-concurrency=2 tests/{closet*,garment*,clothing,room-fabric,textile*,body-tactile*,observer*,owner-quilt}.test.mjs
python3 -m unittest test_closet test_direct_articulation test_native_motion_learning test_room_fabric test_room_fabric_feedback test_owner_garment_return test_observer test_textiles test_textile_materials test_learned_textiles
node benchmarks/textile_drape.mjs jersey .04 45 1
node benchmarks/textiles.mjs
python3 tests/qualify_textile_view.py
python3 tests/qualify_textiles_native.py
python3 tests/qualify_textiles_native.py --fabricate
python3 tests/qualify_textiles_native.py --learn
python3 tests/qualify_textiles_native.py --needle-only
```

Set `CHROME` and `BLENDER` if needed. The viewer check uses the live bedroom WebGL code in a local Chromium fixture. It reads pixels, cuts and separates material, then compares two 320 × 240 frames. CPU Cycles renders the isolated workshop geometry for both frames. Use `--web-only` to run only the WebGL part. The enrolled test prints elapsed time for pose, collider generation, solving and scene synchronization. Those frame costs exclude drawing, transport, tactile queries and model inference. The learning run separately times the tactile query and the enclosing articulation call.

## Limits and further qualification

The constraints approximate cloth. Material presets need physical calibration. Fast sliding, thin folds, near-coincident cuts and deep stacks need further stress testing. Body barriers use capsules and sampled clothing. Contact probes measure geometric overlap. They cannot measure force. Tool motion approximates yaw and closure, with simplified gravity and support. The machine models phase, thread consumption and feed without full lockstitch, tensioner or bobbin mechanics. The tape measures straight-line distance. Patterns are procedural. Large sheets and accumulated scraps increase both contact work and checkpoint size.

Constructed pieces stay in a separate physical collection alongside the original outfits. Fitting currently provides one optional local attachment per piece. Existing authored Silk outfits and the original quilt cannot be cut directly. The qualification fixtures test physical operations and model fitting independently of autonomous design. A finished outfit designed, sewn, fitted and worn independently by the resident remains unverified.

## Qualification follow-up on PR #362

**Release status** — Candidate only. The enrolled Room has not been upgraded in this follow-up. The starting tree was gold `ac1f4f087d9225a4a6c46fbd7b84d3671fc8b07f`, with the textile implementation from `9601138e8efd69b36c0b87728dacc215dac57e04`. The control is the installed runtime side `fe6eb18fd6f05d7c42ac9ae15038fa0dc968f31b`. The local control and the Mac's installed `web/textile_physics.js` both hashed to SHA-256 `ed8669d3ef5d77cfb701f341d3fdd1b2f33ed9c5ca4a4c62794830c4aab51abd`. Results below supersede the earlier runs for these particular fixtures. Hardware, video presentation and solver timings are separate measurements.

### Matched Linux controls

Node 24.24.0, elapsed wall time, nearest-rank p50 / p95 / p99 / max in ms. These are samples on shared hardware. Repeats share host load and JIT state, so small differences and extreme ranks have substantial uncertainty. No speed increase is presumed outside a measured case.

| Sphere, 270 steps per material and revision | Deployed source | First candidate 55a24f7 | Peak penetration, both |
| --- | --- | --- | --- |
| Cotton | 36.83 / 80.44 / 244.13 / 323.28 | 34.27 / 63.34 / 202.10 / 262.52 | 0.01415 mm |
| Jersey | 15.69 / 42.34 / 66.73 / 72.60 | 14.48 / 47.62 / 65.04 / 85.09 | 0.02795 mm |

Three 90-step captures per material and revision at 45 Hz, 40 mm pitch. The full serialized piece fields agreed at all 91 states in each matched run. The median run's mean cost fell from 44.16 to 41.63 ms for cotton and 17.98 to 17.39 ms for jersey. Two simulated seconds therefore took 3.75 and 1.57 solver seconds on the candidate. Jersey p95 and maximum got worse. Each cotton run had 2,682 accepted intervals and 412 bisection retries, each jersey run 905 and 139. Final kinetic energy was 1.51 µJ and 0.00659 µJ respectively. This reproduces the fine-contact result against the current control. The much earlier coarse collision method was not reinstated.

The cutting control reloaded a single serialized pair of 75 × 145 mm cotton panels with a stitch and four previous strokes. Fixture digest `9a06dc987525d0d21a72d1088919a0e831630d416acfc2579700f0f971688fce`. Each case uses two warmups then 24 resets and one additional blade sweep per reset. Each timed solve advances 22.22 ms. The final two ranks coincide at this sample size. These panels are separate from the enrolled rig below.

| Stitched cutting test | Deployed source | Components and witness reuse, 680d692 |
| --- | --- | --- |
| Alone | 289.42 / 420.67 / 462.79 / 462.79 | 208.91 / 388.61 / 409.18 / 409.18 |
| Two distant scraps | 355.33 / 471.31 / 520.35 / 520.35 | 231.46 / 262.65 / 268.20 / 268.20 |
| One touching and one distant | 12.71 / 36.77 / 56.11 / 56.11 | 10.14 / 15.02 / 17.87 / 17.87 |
| 32 distant | 1,014.42 / 1,367.15 / 1,374.43 / 1,374.43 | 248.31 / 430.34 / 434.77 / 434.77 |
| Two distant, one gripped | 9.61 / 15.23 / 16.02 / 16.02 | 259.64 / 375.45 / 397.57 / 397.57 |

The gripped control omitted the work check globally. Its stitched output digest began `b6b980da`. The candidate keeps that work check on both components and the stitched output matches the isolated result `9b93a8d5`. These digests cover positions, previous positions and relaxed strain. The other four comparisons matched across versions, including the distinct interacting result `cea5edd0`. Mass was checked at every cut. The isolated pair used two accepted intervals, seven bisection retries, 12 sweep-count retries and 1.042 × 10⁻⁸ J of positive residual. The touching case needed only one interval and no retry. Adding obstacles can change the numerical workload in either direction.

At 55a24f7, before caching initial contact witnesses, medians were 280.90 ms alone and 300.91 ms with 32 scraps. The isolated p95 rose to 690.75 ms in that run. With the cache, 1,224 ordered piece candidates across all sweeps for the pair rose to 1,288 with 32 independent scraps. Only the witness at the unchanged start of a single trial is reusable. Every trial, retry and new topology re-evaluates its own geometry. Mass, friction, tangential travel and projected gaps are recomputed even on a cache hit.

| Isolated stitched pair, 680d692 | p50 | p95 | p99 | Max |
| --- | ---: | ---: | ---: | ---: |
| Blade topology edit, outside solve | 0.60 | 1.82 | 2.32 | 2.32 |
| Membrane | 10.20 | 20.98 | 21.91 | 21.91 |
| Bending | 3.14 | 6.73 | 9.30 | 9.30 |
| Grip and seam constraints | 1.12 | 5.49 | 10.12 | 10.12 |
| Contact | 188.97 | 336.59 | 362.77 | 362.77 |

Costs include discarded trials. Component-wise percentiles need not sum to total percentiles. Capsule sweeps and self-contact still dominate. No solver stage was offloaded. Spare compute and round-trip bandwidth to the SenseNova host remain unverified.

### Integration and convergence

The solver joins swept, thickness-expanded bounds, grip destinations and seam connections. It audits predicted and projected positions, restores the outer step and merges groups if an actual projection reaches another component. A component retains its own adaptive history. Trial selection stops evaluating a losing pair of child intervals only once its accumulated positive residual already exceeds the parent. A failed step restores positions, velocity history, internal strain, refinement, tools, joins, grips and the pre-cut topology. Failure is reported explicitly. The work balance includes bounded traction energy at a fixed target and estimates an upper bound for moving capsule work. Target changes between ticks, initial capture and physical pad compliance remain unmeasured. Pressure and force estimates are distinct from solved geometry.

The old supported slide applied a full step's velocity loss to travel, even on the last partial step before rest. On an entirely supported, unlinked, uncut sliding panel the solver now integrates drag and Coulomb deceleration to the stopping time and stores terminal velocity separately from mean travel. In nine one-second jersey tests at 45, 90 and 180 Hz with 40, 30 and 20 mm pitches, travel was 9.87771 mm in every case, matching the constitutive prediction with no positive substep drift. This is an internal law check. The friction coefficient still lacks independent experimental validation.

Across the same grid the hanging reaction ranged from 0.067988 to 0.068005 N. The recess centre gap varied from 16.91 to 23.67 mm. The cylinder centre gap ranged from 1.34 to 8.89 mm, with up to 4.73 µJ of summed positive drift. At 45 Hz alone, the 40 / 30 / 20 mm cylinder results were 8.89 / 4.38 / 1.34 mm. The finer solution was still moving. These are transient gaps, with insufficient evidence for mesh-independent drape. In fixed-time-resolution cotton controls, peak penetration at 1 × 6, 1 × 24, 4 × 6, 16 × 8 and 32 × 8 intervals × sweeps was 0.466, 0.775, 0.978, 0.118 and 0.031 mm respectively. Peak energy at 1 × 6 was 16.40 J for 0.0192 J initial energy. At 32 × 8 it stayed at 0.0192 J. Extra sweeps alone do not guarantee convergence. Neither the fixed nor adaptive rollouts qualify as ground truth for training.

See [material measurements](TEXTILE_MATERIALS.md) for the failed held-out recovery and hold tests, [authored articles](AUTHORED_TEXTILES.md) for the intrinsic quilt metric, remaining bed interference and garment regression, and [learned dynamics](LEARNED_TEXTILES.md) for verified assets and the blocked official runs. No wardrobe or bedding compatibility solver was disabled.

### Two opposing grips

`benchmarks/textile_pull.mjs` loads a 120 × 80 mm jersey panel in free space. Two gripped points begin 80 mm apart. Prescribed targets move 3 mm each over 0.2 s and then release for 0.2 s. Each point uses 3,000 N/m stiffness and a 1 N slip limit. These inputs exercise the model, without assuming that a real hand applies 1 N. Work is the change of the link potential at the current geometry when targets move, including removal of stored link energy at release.

The 18 adaptive cases on 5653a05 used 45, 90 and 180 Hz, six or 12 sweeps and 40, 20 or 10 mm pitch. All conserved mass, with no positive outer-frame energy residual. The largest summed positive internal error was 19.89 µJ. At 180 Hz and 12 sweeps, peak mean axial resultant in N/m was 8.270, 4.312 and 3.163 in descending order of pitch. Peak final-substep grip reaction estimates were 1.000, 0.516 and 0.338 N. The final spans were 80.108, 80.151 and 80.176 mm. On the finest mesh, changing from 6 to 12 sweeps at 180 Hz changed the mean peak from 3.385 to 3.163 N/m. At 45, 90 and 180 Hz with 12 sweeps it was 3.175, 3.150 and 3.163 N/m. Target work decreased from 3.218 to 1.602 mJ across these three rates. The 180 Hz fixed-step control showed 2.214 mJ of positive outer-frame error at the finest pitch with 12 sweeps. The point-load response is mesh dependent. These checks cannot establish physical traction, local stress convergence or a decomposition of all losses into material and numerical dissipation.

### Enrolled M2, isolated from production

The enrolled portrait ran inside a new temporary World with its own database. The deployed copy and two independent checkouts were kept separate. These are the measured before/after results for **fe6eb18 and 55a24f7**. The latter includes additional timing probes and work checking, and precedes the contact witness cache and cut conditioning. Host load averages at start were 7.33 / 7.72 / 7.90 and 6.81 / 7.54 / 7.83. One earlier installed-copy run of this same grip test measured 4.40 / 42.39 ms for median / p95. This variation matters.

| Per enrolled update, 205 samples, ms | Deployed p50 / p95 / p99 / max | 55a24f7 p50 / p95 / p99 / max |
| --- | --- | --- |
| Textile update | 4.96 / 26.64 / 79.47 / 161.99 | 5.75 / 130.00 / 292.52 / 440.18 |
| Pose | 0.022 / 0.059 / 0.154 / 115.65 | 0.022 / 0.064 / 0.124 / 14.92 |
| Shape preparation | 0.441 / 1.189 / 2.407 / 6.899 | 0.447 / 1.430 / 3.784 / 4.433 |
| Solve | 4.07 / 25.98 / 58.37 / 152.32 | 4.89 / 128.90 / 291.70 / 438.57 |
| Scene sync | 0.165 / 0.574 / 1.790 / 2.914 | 0.176 / 0.457 / 0.728 / 1.003 |
| Membrane | Uninstrumented | 0.736 / 31.959 / 68.817 / 73.013 |
| Bending | Uninstrumented | 0.296 / 15.492 / 31.522 / 83.238 |
| Contact | Uninstrumented | 1.207 / 67.748 / 146.507 / 281.807 |
| Grip and seam | Uninstrumented | 0.002 / 0.421 / 1.824 / 16.036 |
| Topology, including missed blade attempts | Uninstrumented | 0 / 0 / 0.201 / 1.323 |

Both tests took 661 fixed steps, or 14.689 simulated seconds, in 39.45 and 44.49 seconds of whole-fixture wall time. Both exercised the native grip, move, release and scissors miss. On the candidate all 661 work checks ran, with 3,817 accepted intervals and 796 retries, zero iteration retries and zero accumulated positive residual. Substeps per update were 3 / 100 / 192 / 255 and retries 0 / 27 / 63 / 80. Missing control counters cannot be interpreted as zero. The enrolled tail regressed. The independent scrap gains do not establish an overall Room speedup.

The needle-only trial returned **18 verified samples and 17 consecutive pairs** on each version. Both direct and body-pose models trained and were restored with two pieces, one join and 24 triangles. In the installed copy the 80 tactile queries took 46.91 / 127.12 ms median / p95, with 49.90 / 128.96 ms for articulation including the query. The candidate's 94 updates took 7.11 / 81.67 / 129.71 / 129.71 ms. The acquisition run took 35.01 seconds for 6.42 simulated seconds. The tactile signal is overlap between solved probes and geometry. The result is evidence for that recorded motion only.

The matched observer test read the Room once, removed private fields and reused the same snapshot, with separate local upload and playback. Each requested window was eight seconds. The rate measurements span 6.58–7.26 seconds between retained samples.

| Observer metric | Deployed | 55a24f7 |
| --- | ---: | ---: |
| Draws/s | 18.84 | 17.63 |
| Encoded frames/s | 11.85 | 15.81 |
| Receiver frames/s | 11.99 | 14.47 |
| Presentation callbacks/s | 9.68 | 7.74 |
| Dropped/s | 2.31 | 6.73 |
| Presentation gap median / max, ms | 97.9 / 302.3 | 124.8 / 516.8 |
| Simulation and sensing updates/s | 1.52 | 1.10 |

More frames arrived but fewer were presented. This was a real observer measurement. It does not qualify the final revision or demonstrate 30 FPS. The later observer harness reports per-sample timings where available. Browser submission time does not measure completion on the GPU. Upload round-trip time includes local request handling. WebCodecs frame-to-output latency applies only when that path is active.

### Native cutting failure and saved controls

The installed M2 run verified the stitch at seq 193, release at 235, scissor grip and both moves. The right pad gap at acquisition was 36.124 mm with a 0.633 mm target error. This is the scissors grip in this run, a different measurement from the earlier panel targeting comparison. The first two cuts at seq 517 and 520 affected both panels. At 522 the computed join reaction reached 20.568 N against an assumed 12 N strength. The seam broke, the third stroke at 523 failed to cut, and the tool was released at 562. At 616 the update still returned finite numbers, with 90 accepted substeps, 50 bisections, 37 iteration retries and **6.084 × 10¹⁴² J** of unexplained positive residual. This is numerical divergence. The earlier nonfinite exception was not required to reproduce failure. On 55a24f7 the combined fixture also lost its seam and failed its assertion. The 191 updates took 545.18 wall seconds for 13.69 simulated seconds. Textile update time was 8.15 / 16,900.22 / 24,852.48 / 29,002.07 ms. A confirmed blade stroke alone is inadequate evidence of a successful article.

The new fixture `benchmarks/fixtures/stitched-cut.json` saves the pre-slice panels, exact tool poses, seam, material names and three blade intervals from that temporary World. It omits the body and hand controls. At entry both panels had table and resident contact, 49.35% and 50.01% peak extension and a combined 9.691 J of membrane energy. This is already a highly strained initial state. In a separate reduced replay retaining solved fingertip positions, tools and the table but omitting the rest of the body, the stitch survived. This narrows the investigation to the missing contact and motion history. It does not prove which collider caused the defect.

| Tool and table only, 100 steps, 2.222 simulated s | Installed source | 5653a05 |
| --- | --- | --- |
| Lower panel, step p50 / p95 / p99 / max, ms | 128.60 / 183.96 / 222.25 / 233.30 | 34.81 / 56.88 / 98.21 / 178.68 |
| Both panels, step p50 / p95 / p99 / max, ms | 282.16 / 483.21 / 591.08 / 629.51 | 261.34 / 480.65 / 567.97 / 622.67 |
| Lower panel, solver s / retries | 8.26 / 6,604 | 2.60 / 1,716 |
| Both panels, solver s / retries | 24.12 / 1,281 | 22.67 / 1,266 |

The single layer separated into two pieces with 14 and 12 triangles. Both panels separated into four pieces with one retained stitch, 0.02175 m² and 3.48 g. Final motion and history digests matched the control on both tests. With both layers, 8,462 accepted intervals left 1.147 mJ of positive drift. The reduced tests establish neither successful articulated cutting nor an enrolled cut-to-wear demonstration.

Two further cases address separate failure mechanisms. A nearly collinear second stroke generated an 8.485 µm altitude in a 25-face sheet. Flipping an unconstrained diagonal within one parent face raised the minimum to 1.675 mm while retaining both slit tips, all vertices, faces, mass, history and velocity. This improvement does not establish that slivers caused the Mac failure. An additional rejection checks whether unexplained finite energy growth exceeds the starting energy plus bounded external work. Rigid-solid overlap at entry is estimated separately by projecting a copy of the saved pose. The full positive residual stays visible. This protects against extreme numerical divergence, without asserting that smaller residuals are acceptable physical error. The test with an invalid projection rolls back an in-progress split, reports failure and can subsequently close the blade successfully.

For the nine steps containing all three recorded strokes, repeating with no extra pieces, two distant scraps and two scraps with one touching gave 432, 468 and 792 candidate pair visits on 5653a05. The active panels had the same digest with distant scraps, with one checked interval per active component per tick and zero retries or positive residual. The contacting scrap joined the active group and the blade cut it as well. In this variant the digest first changed at the second stroke. Replacing only the new cut triangulation with 680d692 in an isolated copy reproduced the old digest. The alternate diagonal changes the coupled response even though reference area and mass agree. There is no independent physical reference for choosing between those trajectories.

### Reproduction

Use the Room provider directory in each checkout. For a control that predates a harness, copy just that benchmark and its fixture. Generate the synthetic component fixture once and use the same file for both checkouts. Inputs from an enrolled rig and observer snapshots belong in private temporary storage. Keep the same `PORTRAIT_PACK` and initial private state across comparisons.

```sh
scratch=$(mktemp -d)
PRINT_FIXTURE=1 node benchmarks/textile_components.mjs 1 > "$scratch/stitched.json"
node benchmarks/textile_components.mjs 24 "$scratch/stitched.json"
DETAIL=1 node benchmarks/textile_strokes.mjs --single
DETAIL=1 node benchmarks/textile_strokes.mjs
SCRAPS=2 LAST=525 DETAIL=1 node benchmarks/textile_strokes.mjs --interact
node benchmarks/textile_pull.mjs
node benchmarks/textile_pull.mjs --adaptive
for material in cotton jersey; do
  node benchmarks/learned_rollout.mjs convergence "$material"
  for run in 1 2 3; do
    node benchmarks/learned_rollout.mjs capture "$material" sphere 90 .04 > "$scratch/$material-$run.jsonl"
    node benchmarks/learned_rollout.mjs summary "$scratch/$material-$run.jsonl"
  done
done
for pitch in .04 .03 .02; do
  for hz in 45 90 180; do
    node benchmarks/textile_drape.mjs jersey "$pitch" "$hz" 1
  done
done
export PYTHONPATH=.:tests TEXTILE_TIMING=1
python3 tests/qualify_textiles_native.py
python3 tests/qualify_textiles_native.py --needle-only
python3 tests/qualify_textiles_native.py --single
mkdir "$scratch/trace" "$scratch/replay"
TEXTILE_TRACE="$scratch/trace" python3 tests/qualify_textiles_native.py --fabricate
TEXTILE_TRACE="$scratch/replay" node tests/room-fabric-driver.mjs < "$scratch/trace/input.ndjson" > "$scratch/replay/results.ndjson"
python3 benchmarks/live_observer.py --snapshot "$scratch/private.json" --seconds 10
```

The optional trace saves each input before updating. `events.ndjson` records retry intervals, gains, blade geometry, face counts, minimum chart altitudes, masses, seam bindings, grips and accepted or rejected steps. It deliberately adds I/O overhead. Never include a private trace in a public benchmark. For the ordinary untraced runs the existing broad Linux suites at 5653a05 passed 111 JavaScript and 92 Python tests, including the 390 px owner browser test, with 16 and eight skips respectively. WebGL 2 rendered 12,997 triangles and changed 6,123 pixels. CPU Cycles produced distinct 320 × 240 frames. Neither render test measures viewport rate.

## Earlier mechanical checks on December 26, 2026

The earlier six-pass workshop applied scalar link corrections and per-step damping. Changing pass count changed the effective stiffness. A diagonal distance could not independently express shear, axial coupling or bending moments. Repeated projection also stored large amounts of artificial energy in a new stiff shell. In the cotton impact test, a late contact pass raised membrane energy from 3.14 J to 59.56 J on a drop with only 0.0192 J available. This motivated adaptive physical stepping. See the [ablation, convergence, archived checkpoint and inference results](LEARNED_TEXTILES.md). No pretrained predictions enter production or touch receipts.

[Baraff and Witkin](https://publications.ri.cmu.edu/large-steps-in-cloth-simulation) motivate comparing a global implicit solve when local iterations require many small timesteps. [C-IPC](https://ipc-sim.github.io/C-IPC/) supplies a reference for thickness, strain limits and continuous contact. The current solver uses local implicit constraint updates and swept projections. It has neither a global barrier solve nor a guarantee of intersection-free motion. No head-to-head timing with either implementation has been established.

The jersey control uses a 240 × 160 mm sheet, 40 mm grid pitch, 35 nodes, 45 Hz and one second of simulated time. The hanging fixture gave a total clamp reaction estimate of 0.06801 N against 0.06781 N weight, 0.45% maximum axial extension and 0.005 mm/s final RMS speed. It required 1,436 accepted substeps. The patch sliding at 0.35 m/s came to rest after moving 6.16 mm on the floor. These are checks against numerical or analytical expectations with assumed parameters.

| Support | Gap from centre to closest support, mm | Area within 1 mm of support, cm² | Final RMS speed, mm/s |
| --- | ---: | ---: | ---: |
| Two rails above a recess | 17.92 | 42.67 | 14.39 |
| Cylinder | 8.89 | 32.00 | 0.21 |
| Table edge | 0 | 320.00 | 4.76 |

Area uses three reference-area probes per triangle. Proximity does not measure pressure. The 1 s samples include moving fabric. Exact folded area, equilibrium, silhouette, measured friction and independent physical force curves still require instrumented swatches. The [calibration report](TEXTILE_MATERIALS.md) records loading, recovery and bending failures, uncertainty and the repeatable measurement protocol.

### Mesh and timestep sensitivity

At 20 mm pitch and 180 Hz, the early solver in `d02ee5e` ejected the swatch from the cylinder. In frame 15 the excess work rose from 0.207 mJ to 103.20 mJ as the time interval was halved seven times. Removing a residual overlap by a position correction Δx adds a velocity of Δx/Δt. A shorter step can thus amplify the kinetic error. Twelve sweeps at the original interval avoided that jump on the recorded input. Commit `180e2e9` adds the iteration retry described above and a regression test for both supports. The cylinder peak fell from 65.24 to 6.44 mJ and the recess peak from 17.30 to 6.44 mJ, both at 6.44 mJ initial energy. The cylinder still accumulated 4.73 µJ of positive substep residual. The solver does not enforce exact energy conservation.

Run `node benchmarks/textile_drape.mjs jersey PITCH RATE 1` for each pair with pitch in metres. The table reports reference-coordinate centre gaps in mm at 1 s for 45 / 90 / 180 Hz. None of the 45 reruns exceeded its initial energy at the recorded frame boundaries. Motion, gap and supported area are still sensitive to the mesh. These are transient comparisons.

| Pitch | Vertices | Recess gap, mm | Cylinder gap, mm | Edge proximity area, cm² |
| --- | ---: | --- | --- | --- |
| 40 mm | 35 | 17.92 / 16.91 / 22.56 | 8.89 / 8.87 / 8.79 | 320 / 320 / 320 |
| 30 mm | 63 | 18.54 / 18.63 / 21.71 | 4.38 / 4.42 / 4.40 | 356 / 356 / 312 |
| 20 mm | 117 | 23.39 / 23.67 / 22.91 | 1.34 / 1.42 / 1.43 | 337 / 335 / 335 |

All three meshes slid 6.16, 7.78 and 8.87 mm at the three increasing rates. With the preset's assumed kinetic friction 0.58 and drag b = 2.214 s⁻¹, integrating `dv/dt = −b v − μ g` until v reaches zero predicts 9.88 mm. The 40 mm mesh at 360, 720 and 1440 Hz slid 9.37, 9.62 and 9.75 mm. The 45 Hz calculation thus stops about 38% short even under its own assumed law. The position projection applies the end-of-step displacement. Increase rate for friction qualification and compare against independent slip tests before using this model to infer grip force.

### Cut and grip failures found during integration

On a two-layer enrolled scissors trial, axial extension grew above 11 before a nonfinite frame. In a reduced replay, near-duplicate blade samples were only about 5 µm apart. The previous Newton system lost precision on poorly conditioned faces, a full barrier could inject energy at a fresh slit, and resolving layers only twice per step left large final corrections. Increasing iterations without interleaving support and layer contacts did not fix the stack test. The revised implementation was tested with six successive cuts on two sewn 75 × 145 mm swatches. At a 0.52 mm starting gap the peak extension stayed below 0.01% and per-step positive increments stayed below 10 nJ. With 20 µm initial overlap the first step showed 11.5 µJ positive residual in the development trial. A finite result alone does not establish a physically accurate crack-tip force.

The enrolled needle approach on `6b487ae` displaced the two panels by 204 mm in step 50 and ultimately carried them more than 3 m from the bench. The needle's collision box had inherited the furniture margin, making it a 21 mm obstacle. The step added about 0.26 J of excess energy. In `39da710` the solver sweeps the needle and scissor shafts at 1 mm and 7 mm radii respectively. The needle's 8 mm puncture stroke is a separate closure-driven operation. Replaying the recorded approach left the two centres 0.5 mm apart vertically at the original bench location and produced a stitch. Peak extension was 4.7 × 10⁻⁶ and cumulative positive residual was 7.83 × 10⁻¹⁰ J. This reduced fixture isolates tool contact. It cannot qualify the hand or learned control.

### Mac and renderer qualification

The controller ran isolated committed worktrees on the M2 with the enrolled rig, a temporary World and no autonomous commands. The baseline is `1dcf55f`. The bench and enrolled manipulation timings use `180e2e9` with another isolated sewing test running concurrently. The previous `39da710` run gave 4.90 / 26.89 ms for the enrolled update. This was a shared host, so the measured costs include contention. The observer comparison uses `6b487ae` before the reach and shaft corrections. The observer test reads a fresh Room snapshot on each run. The 8 s windows, shared host load and changing snapshots prevent attributing every difference to mechanics.

| Scope | Baseline median / p95, ms | Candidate median / p95, ms |
| --- | ---: | ---: |
| 63 nodes, worktable, 220 steps | 0.545 / 1.362 | 0.686 / 2.101 |
| 97 nodes, two pieces, 220 steps | 0.648 / 2.153 | 2.876 / 7.739 |
| Enrolled textile update, 205 samples | 3.19 / 8.18 | 5.89 / 52.62 |
| Pose | 0.018 / 0.063 | 0.019 / 0.060 |
| Collider preparation | 0.387 / 1.574 | 0.428 / 1.833 |
| Solve | 2.485 / 7.268 | 4.970 / 51.487 |
| Scene synchronization | 0.171 / 0.473 | 0.158 / 0.566 |

An enrolled update included a median of three 45 Hz steps. The fixed material target at the start of a reach missed by 19.63 mm in the changed dynamics. Reading the latest accepted position of the same material coordinate reduced the gap to 3.85 mm. The enrolled hand took the panel, moved it and opened from 21.20 to 24.77 mm to release it. Scissors closed away from the fabric correctly failed to cut.

The two-panel enrolled run on `39da710` verified the needle grip, movement, a stitch, release, scissor grip and two moves. The initial 300 s trial, an extended 760 s repeat and a 300 s trial on `180e2e9` timed out awaiting the scissors closure result. The separate 63-node worktable cut took 2.48 ms on `180e2e9`. It has no articulated body, second layer or stitch, so it does not establish latency in the enrolled case.

A one-second process sample during the stall showed frequent Map lookups. In a separate reproducer, a trial position with x = 2⁵⁵ m hung the clothing surface lookup because adding one to a floating-point grid index no longer changed it. This is a deliberately invalid numerical input. Commit `d3305c5` bounds the search by local offsets, ignores unrepresentable indices and leaves the failed position for integration checks. The test also covers both signs, both horizontal axes, nonfinite trials and ordinary support. On the same M2 the final `d3305c5` combined trial again recorded the stitch, release and both scissor moves, then exceeded 290 s before a cut receipt. The grid guard fixes the isolated lookup defect. The combined test still fails. Profiling must capture the last accepted cut inputs, per-face subdivision and solver retries before attributing this stall to a specific mechanism. There is no successful end-to-end multilayer cutting claim on this revision.

The separate needle-only control stops after needle release and calls the same motion learner and SQLite checks. On the M2 it observed 18 verified samples and 17 consecutive pairs spanning phase 0.06 to 1.00. Both direct and body-pose models trained and reloaded with two panels, one join and 24 triangles. Across 80 frames, tactile queries took 59.39 / 157.09 ms median / p95. The enclosing articulation call took 62.02 / 172.86 ms including tactile work. Tool and cloth signals report proxy overlap. A single labelled trajectory cannot establish independent reproduction or force accuracy.

| 720 × 1280 observer | Original | Candidate |
| --- | ---: | ---: |
| Observer draws/s | 26.11 | 22.04 |
| Encoder frames/s | 23.69 | 13.17 |
| Receiver frames/s | 24.13 | 13.12 |
| Presentation callbacks/s | 13.99 | 8.70 |
| Median / maximum presentation gap, ms | 76 / 175 | 118.6 / 428.8 |
| Simulation updates/s | 2.25 | 2.05 |
| Median update / sense, ms | 279.5 / 97.2 | 416.75 / 97.5 |

The candidate produced 4 eye and 4 lens packets during 8.13 s. Wall-clock replay includes unmodified capture and playback. A separate heavily loaded run dropped to 5.44 receiver frames/s, and the baseline replay under load also fell to 6.38 frames/s with one AVC HTTP 409. No 30 fps guarantee follows. Larger batches, GPU kernels and remote offloading remain unqualified. The [pretrained report](LEARNED_TEXTILES.md) explains why inference and transfer times remain unknown.

At [`d3305c5` on PR #362](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/362/commits/d3305c5ec5c21105707312896341feb08edfd529) the two Linux suite commands above reported 93 JavaScript passes and 16 skips, 77 Python passes and 8 skips, with zero failures. These counts exclude the Mac experiments and physical comparisons. At the earlier `39da710` all seven jobs in the [platform qualification run](https://github.com/michaelrolphone-cmyk/BiomeRTE/actions/runs/52035570361) passed.

WebGL 2 saw 12,997 triangles and 6,123 changed pixels in the Linux cut fixture. Blender CPU Cycles rendered distinct 320 × 240 RGB frames with 134 then 135 objects. Mac garment coverage included scaled outfits, shoulder support and dancing trouser hems. The long pull on Blush reached 245.44 mm against a 280 mm threshold on both `1dcf55f` and `7517b38`. This pre-existing failure remains. The interrupted extreme-fit run cannot establish full coverage. No garment visibility or clearance tolerance was loosened.

## Earlier workshop qualification on December 26, 2026

The isolated M2 run used the enrolled rig at `9ff7330d966b5e41d19e7549a82c26185e064401`. All 19 selected JavaScript tests and nine textile Python tests passed. The selected JavaScript suites cover textiles, closet looks, closet rail and tactile probing. No production service or paid GPU was needed.

The fixture supplied two 75 × 145 mm panels. The articulated right hand picked up a needle, placed a stitch through both layers, released it, picked up the scissors and made a partial cut. SQLite reload recovered two panels with 48 triangles and one join. The negative control closed the scissors away from cloth with no cutting effect. Separate topology tests split fully disconnected pieces, preserved both grips through a split and checked repeated curved cuts and material balance. Three-layer tests checked thread exhaustion and depth ordering.

The enrolled tactile measurements included needle and join overlap. The first attempt yielded 17 samples and missed the learner's onset coverage. Sampling the onset twice yielded 18 verified samples and 17 consecutive pairs spanning phase 0.06 to 1.00. The temporary World trained and reloaded version 1 of the labelled direct-control and body-pose models. This tests data acquisition, fitting and persistence on one stroke. Independent reproduction on unseen materials remains to be tested.

| M2 scope | Median | 95th percentile |
| --- | ---: | ---: |
| 63 vertices and supplied worktable, 220 fixed steps | 0.306 ms | 1.184 ms |
| Two free pieces, 97 vertices total, 220 fixed steps | 0.475 ms | 0.986 ms |
| Enrolled textile update, 205 samples | 1.760 ms | 4.840 ms |
| Solver portion of enrolled update | 1.274 ms | 4.194 ms |
| Room and garment collision shape preparation | 0.301 ms | 0.878 ms |
| Mesh synchronization | 0.105 ms | 0.283 ms |

A single split took 2.262 ms. The enrolled fixture advanced 72 ms of simulated time per update with a median of three fixed steps. Constraint and contact solving dominated the measured cost. The source shares the current solved pose and uses conservative capsule and garment bounds to skip distant contacts. Earlier measurements used different stances, sample counts and host loads. These figures cannot establish end-to-end frame rate or a controlled speedup.

Chromium WebGL 2 changed 6,123 pixels in the fixture on both Linux and the M2. Blender 4.3.2 CPU Cycles rendered distinct frames on Linux with the workshop object count changing from 134 to 135. The wider Python selection on Linux ran 118 tests with 105 passes, nine skips, three failures and one error. The same four cases were present before the textile changes. They concern two practice-world expectations, peer video and a SenseNova object destination. A separate silent-encoder fallback test also failed in this Chromium environment and reproduced on its unmodified parent `498bf4d`.
