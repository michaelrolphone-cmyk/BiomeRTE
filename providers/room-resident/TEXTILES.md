# Fabric and sewing in The Room

## Using the workshop

In an enrolled Room, open Wardrobe → Fabric & sewing supplies. Choose **Complete worktable**, select a material, dimensions, colour and pattern, then choose **Supply items**. Existing saves start with no extra furniture. Supply the complete table once and add individual pieces or tools as needed. A new table uses the same initial location. The **Sheet over mattress** option uses the mattress's current transform. It leaves the existing quilt in place.

The **Inspect** menu lists every panel, tool and join by ID. Details include computed mass, topology, parent, stretch, contacts, article membership, holding hands, seam extension, available thread and tape readings. Owner **Fabric Grab** ray-picks the nearest visible mesh. Its temporary drag ends on release. A resident grip is independent. The owner can adjust width, length, depth, overall scale and attachment on the selected piece.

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
- `web/textile_mesh.js` stores reference coordinates in metres, triangle connectivity, current and previous positions, and persistent ancestry. The cutting plane intersects deformed faces over a finite interval. A stroke resolves adjacent endpoints to one material thickness in the reference chart. Nearby samples reuse the corner or split edge without moving existing particles. Sub-thickness cuts may merge. Interpolated UV and both position fields preserve material location and local velocity. Split vertex fans open the slit. The largest connected component retains its ID. Disconnected children acquire new IDs. Per-root reference area and mass are checked before accepting a save.
- [Material definitions and measurements](TEXTILE_MATERIALS.md) specify construction, unit conventions, provisional assumptions, fitting, independent tests and errors. `textile_materials.py` generates `web/textile_presets.js`. The render material uses fibre-scale repeat pitch and surface roughness separately from the print and mechanical mesh.
- `web/textile_shell.js` uses the reference chart to calculate triangle strains, area-weighted mass, coupled stress and its tangent. Block XPBD updates solve all three strain components together. A symmetric Cholesky solve and a trust region on the material gradient reduce numerical cancellation on narrow elements. Dihedral hinges use directional bending stiffness and local area. Elastic storage, viscous dissipation and time-dependent relaxation are distinct. A cut transfers each child triangle's internal state from the source face.
- `web/textile_physics.js` advances workshop cloth at 45 Hz independently of drawing, normally with six sweeps. It scales velocity by the previous accepted interval and uses exponential velocity decay. If contact adds excess energy to a passive step, it rolls back geometry and internal strain and bisects time up to seven levels. The check includes gravity, motion, stretch, bending, seam and clamp work. When smaller intervals increase cumulative positive energy error, it retries the parent interval with up to four times the original sweeps and selects the lower residual. The report gives interval retries, iteration retries, accepted substeps, check coverage and the residual positive increments in joules. For moving capsules, the solver allows work bounded by the largest endpoint speed and the normal impulse with its friction cone. This is an estimate. While fingers apply grip traction, the solver checks finite motion but cannot certify passivity. After the last retry, a finite positive residual is reported. The renderer caps per-update elapsed time at 180 ms, so a sustained overload can slow simulated time.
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

## Mechanical checks on December 26, 2026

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
