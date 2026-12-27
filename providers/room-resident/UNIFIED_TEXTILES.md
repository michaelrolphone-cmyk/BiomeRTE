# Room textile migration and qualification

**Hold deployment.** All five enrolled outfits tested at `6520d97` exceeded plausible local extension on the first update. The worst case reached 1,226%. The isolated cut-and-sew band passed passive wear and removal. The enrolled rig fastened a two-panel tag and opened the fingers. The joined panels failed the work check 14 steps later. Quilt overlap and the linear bending reference improved, with a substantial regression in update time.

This PR candidate was tested in disposable databases and isolated M2 source trees. The running resident was left untouched. The reference is gold `9853180426217bfa6579515bf1b1efaad7525737`. Thirteen physics, material and integration files matched the running server's source byte for byte. The deployed Python room-fabric adapter lacked newer reach diagnostics in gold. The candidate keeps those diagnostics and incorporates concurrent lighting, observer and ordered contact-cache changes.

## Mechanics and controls

Each surface has a material chart, triangle connectivity, current and previous positions, an accepted velocity interval and element history. A shaped reference supplies rest area, grain and signed dihedrals. A flat panel uses pattern coordinates. Cutting carries material coordinates and parent history into fragments. The quilt keeps its four-point grip and authored trim. A measured import correction clears initial overlaps with the bed.

The workshop and quilt share the 45 Hz room step. The wardrobe adapts native patterns and render bindings to the same membrane, bending, relaxation, grip, seam and contact kernels on the resident clock. The clocks exchange mass-weighted contact corrections without applying gravity twice. The sweep retains the start of the complete interval even when velocity history only spans the last adaptive substep. Separate clocks still introduce splitting error. Cross-clock work appears in `rigContact.energyChangeJ` outside the within-clock retry check.

Touch sets include accepted subintervals only. Telemetry reports deformed centres, velocities, peak strains, kinetic and elastic energy, mass, thickness, friction and contacts. Native probes query posed triangles including the quilt. Solver forces remain estimates. A contact ID alone cannot establish successful manipulation. Voluntary motion learning still uses observed trajectories.

A permanent stitch registers an assembly before fitting. **Fit all stitched panels** applies the selected dimensions and anchor setting to its connected panels. It defaults off to preserve individual alterations. Clips do not merge garments. Fitting checks the held UV, joint and reach. A single offset is established at fastening. The wearer can release the fasteners through any sewn panel while preserving the stitches. The 190 mm threshold remains unchanged.

Fabricated pieces keep their workshop IDs and deformed geometry while worn. A fitted attachment is an explicit optional constraint. A fitted tag cannot establish passive retention of a form-fitting garment. The original inventory, closet presentation and body renderer still have different ownership and serialization paths. Direct cutting of authored outfits and quilt trim requires a topology-aware remapping of the render bindings. The rack previews and outfit transitions have not qualified as free-hanging articles.

## M2 controls

Numbers refer to the indicated revisions. Wall times include concurrent load and exclude rendering unless indicated. Mechanical controls and enrolled rig trials are separate.

### Quilt against the catalogue bed

Both runs used the same 323 nodes, 576 triangles, 2.132 kg and a common reference for diagnostic energy. Maximum vertex overlap against the padded support geometry does not bound penetration at face interiors.

| M2 measurement | Gold | Shared step at 6e76fc5 |
| --- | ---: | ---: |
| Drape, 110 steps, peak overlap | 25 mm | <0.001 mm |
| Peak axial extension | 175.27% | 17.05% |
| Peak bending energy | 6.725 mJ | 2.340 mJ |
| Terminal kinetic energy | 4.21 µJ | 7.84 µJ |
| Final total energy, initial 11.028 J | 575.051 J | 10.692 J |
| 12 consecutive quiet steps | >2.44 s | >2.44 s |
| Drape median / p95, ms | 3.98 / 8.87 | 197.87 / 545.17 |
| Pull, 180 mm target, 45 steps, peak lift | 178.10 mm | 175.52 mm |
| Peak grip error | 2.00 mm | 6.67 mm |
| Peak axial extension during pull | 175.18% | 32.62% |
| Pull median / p95, ms | 4.16 / 20.80 | 108.54 / 1906.87 |

The shared drape used 2,128 substeps and 328 retries. Initial placement moved a vertex up to 19.87 mm and added 29.34 mJ. The subsequent checked drape had zero summed positive residual. The pull left 26.61 mJ unresolved. The old solver had no comparable work ledger. The increase in solve cost and grip error are regressions.

### Material response

Gold and `6829897` ran the same 6% extension, hold and release tests. Settling is the first sustained RMS speed below 1 mm/s within two seconds. This is free recovery at 45 Hz in zero gravity.

| Material | First-step residual strain, gold → candidate | Settling time, gold → candidate |
| --- | ---: | ---: |
| Plain woven | 0.2304% → 0.5575% | 89 → 89 ms |
| Twill | 0.5154% → 1.6407% | 111 → 111 ms |
| Jersey | 1.9819% → 1.9819% | 111 → 111 ms |
| Elastane | 1.3020% → 1.3020% | 89 → 89 ms |

All four reached less than 0.0004% residual span strain at two seconds. Both 45 and 90 Hz runs reported zero excess energy. Static work return changed from 100% to 65.6505% and 63.2706% in the two plain-weave directions, and 57.8605% and 62.0708% for twill. These are fits to published KES targets. Predicting the second direction from the first missed by 2.87–4.77 percentage points. Jersey and elastane are assumed materials. Numerical free recovery cannot validate knit hysteresis or long holds.

The independent linearized plate gave a worst angular discrepancy of 4.37538° on gold and 0.00120° with the bending predictor across eight small-deflection trials. The single-warp, four-cell jaw case went from 4.237° to 1.182°. Agreement with the sparse reference does not resolve the discrepancy with the FAST criterion of 41.5° under a different measurement protocol. See [material measurements](TEXTILE_MATERIALS.md) for specimen provenance, force curves, assumptions and failed transfer tests.

The 40 mm jersey sphere control ran 90 checked steps at 45 Hz. Both trajectories gave 0.02795 mm maximum sphere overlap, zero floor overlap, zero positive residual, 905 substeps, 139 retries and 6.59 nJ final kinetic energy. Median / p95 rose from 7.98 / 16.78 to 8.29 / 27.43 ms. No trained accelerator replaced contact. There is no demonstrated GPU gain for this workload. [Learned model evaluation](LEARNED_TEXTILES.md) records prior applicability tests.

### Fabrication and manipulation

The original M2 enrolled fixture stitched two 75 × 145 mm layers, cut them into four pieces and reloaded the SQLite state. The opposed grip missed the target by 0.638 mm with a 21.196 mm gap. The selected point was 218.53 mm from the spine at the attempted fastening. The 281 updates through that failure took 88.58 s with median / p95 of 7.74 / 661.83 ms. A second approach using the measured displacement reached 176.67 mm. It fastened, then rejected a release step with 1.447 J unexplained. That intermediate trial failed.

The controlled scene test makes a two-layer stitch, cuts both sheets, grasps a surviving stitched point using opposing pad coordinates and enables a fitted fastener. It opens the grip and moves the support by 24 mm. It requires more than 18 mm lift, less than 2 mm seam separation, a successful reload and removal via the opposite panel with the seam intact. It uses synthetic pads and a joint transform. No action policy was added to the resident.

At `8aa5a49` the M2 native needle test verified a stitch, 18 samples and 17 consecutive motion pairs. After SQLite reload the fitted direct and body-pose networks, two panels, one seam and 24 triangles were present. The 80 instrumented observations found geometric probe overlaps with cloth, the needle, scissors and worktable. Tactile query median / p95 was 86.39 / 224.90 ms. The enclosing articulation call took 91.89 / 228.87 ms. This was an isolated supervised fixture, without live learning or a resident planner.

That revision also completed the scissor cut and intermediate SQLite reload. Grip error was 0.565 mm at a 21.190 mm opening. Translation of the stitched panel failed at step 763 with a 92.46 mJ gain on 49.32 mJ initial energy. Through the failed attempt, 262 updates took 683.99 s. Median / p95 was 1,186 / 9,557 ms including coupled quilt work. Two of 838 steps were rejected. This fixture predates replacement of the native wardrobe path.

### Acceleration and error handling

The candidate uses persistent ordered swept-pair caches and recomputes separation and friction. It skips a capsule endpoint only if its swept sphere cannot meet the current triangle after earlier projections. In two reversed-order Linux comparisons against `8aa5a49`, all 23 states per run were identical to the control. With four warm-up steps and 19 timed, this endpoint optimization alone saved 9.5–11.9% contact time and 2.2–11.0% solver CPU. These are small samples under concurrent load.

The M2 repeat on `324cb18` passed 25 contact, scene and quilt tests. Peak extensions, grip error, final kinetic energy and work residuals reproduced. Drape and pull medians were 265 and 213 ms under concurrent load. The updated harness reads the persistent shell history directly, resulting in terminal drape energy of 10.680 J. These results do not demonstrate a Mac wall-time speedup. A separate attempt at a coarser scheduling policy raised peak pull extension from 32.62% to 44.42% and was discarded. The long desk and bedroom checks timed out at 600 s.

An unbounded or nonfinite wardrobe trial restores the pre-step state and reports the failed work test. Rig coupling cannot apply an unmatched reaction to other articles on that step. The observer can inspect the last accepted geometry, while the rejected surface is omitted from the motion learner. A finite step can still have physically unreasonable local extension. Finite coordinates and positive masses are necessary checks only.

### Passive wear and removal

`benchmarks/sewn_band.mjs` is a controlled cut-to-wear case. The workshop cuts one flat jersey pattern into two panels. A forming jig supplies the initial fold, preserving both flat rest charts. Six actual needle joins close the two halves. A swept 32 mm radius forearm enters the band and supports it under gravity. The fixture reloads the article, lifts the limb by 32 mm, grasps a seam with opposed pads during withdrawal, then releases it. There is no body anchor or inverse-mass pin. This is a mechanical fixture using the real workshop, geometric contact and hand-opposition checks. It does not exercise autonomous sewing or the full enrolled rig.

The 47-step Linux and M2 runs both retained all six joins and 1.843 g of fabric. Centre lift was 31.79 mm, followed by 182.99 mm of free drop. There were 39 intervals of forearm contact. Maximum stitch separation was 1.232 mm, peak axial extension was 19.13%, and the summed positive work residual was 4.10 × 10⁻¹⁰ J. Two M2 isolated band runs took 1.83 and 1.72 s for 47 steps. With no opposing grip the band followed the withdrawing forearm by friction. The fixture measures the effect of an independent grasp during removal.

### Native wardrobe

The enrolled loader extracts the pattern when the private constructor publishes it. The adapter supplies metric triangles for rings, tapes, hosiery, shaped fitted pieces, sleeves and pleats. Permanent joins transfer tension between parts. Material, per-axis factors, history and deformed positions remain distinct when catalogue identities reuse the same particle buffer. Reuse is local to the loaded rig. Native per-vertex dynamics are not persisted across a cold restart. Saved sizing and the workshop and quilt checkpoints are separate.

On the M2, `d62a120` passed 33 contact, scene, wardrobe and quilt tests. A 50-frame moving frustum swept five fits including doubled length, halved width and depth, and doubled width and depth. Both gold and the shared skirt kept all 1,728 triangles, with zero radial vertex overlap and zero seam gap. The shared run took 36.24 s. This isolates a pleated panel on a moving support. It cannot bound skin overlap on an articulated body.

Cold enrolled frame measurements exposed a placement error. The occupancy raster and posed skin use different coordinate systems. Retaining metric skin coordinates fixed one error. A second failure occurred when neighbouring vertices chose opposite exits from the skin. A 13.84 mm tape edge reached 74.53 mm and a 22.16 mm waistband edge reached 88.28 mm. The subsequent code compares sweeps from exterior neighbours and relaxes initial placement only while deformation energy decreases. These operations apply to newly enrolled material. The full dynamic workload remains a qualification risk.

| M2 cold frame | Gold, ms | Intermediate d62a120, ms | Intermediate maximum extension |
| --- | ---: | ---: | ---: |
| Pink | 729 | 649 | 543% |
| Short | 505 | 1,405 | 1,677% |
| Sport | 497 | 88,190 | 1,663% |

The intermediate Sport step left 5,221.53 J unexplained. None of these cases establishes a physically fitted garment. Gold timings for Blush, Swim, Studio, Berry, CourtTennisSkirt, Ivory and Stripe were 1,596, 550, 227, 293, 329, 227 and 524 ms respectively. Timing includes the pose and garment update, with substantial system contention. Different metrics apply to a cold frame, a steady dynamic step and the full thermal workload.

### Moving grips

Before the substep change, the hand goal jumped to its final position on the first adaptive interval. The new solver samples the path of a measured grip or fastener along with the swept hand. It accounts for positive changes in the link potential at fixed material positions as input work. The adaptive test compares the result with four independent shorter moves, including force saturation, slip and work. It does not increase pad force, attachment range or solver error tolerance.

A workbench-only replay with the enrolled pre-migration body from `324cb18` isolates grasp and cut behaviour from the cost of distant bedding. With a 75 mm initial lift the first replay rejected a 103.38 mJ gain on step 757. With the moving grip update, the material lost contact at step 779. A slip remains a failed transfer. The fixture also tests putting both tools aside after use, as a rigid tool on the puncture can interfere with lifting.

The M2 quilt pull with moving goals reached 173.61 mm. Peak axial extension fell to 21.28% and summed unexplained energy fell to 0.538 mJ. Peak vertex overlap remained below 0.001 mm. Grip error increased to 8.96 mm. The 506 substeps and 403 retries took 39.41 s for one simulated second, with median / p95 of 268.9 / 4,110.5 ms. This isolated check used the updated solver and quilt on the earlier `324cb18` scene. The old scene lacked the rollback guard and failed the stale-reaction regression. The same regression passed on the integrated checkout.

### Post-placement M2 trial

The isolated enrolled cold-frame benchmark ran with the solver at `6520d97`. Different outfit ordering, caching and host contention preclude a controlled speedup claim. Maximum extension is the largest local axial strain over all active simulation triangles. It may be much higher than a garment-wide average. The large values below rule out physical qualification.

| Look | Update, ms | Contact, ms | Substeps | Retries | Positive residual, J | Peak extension |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Pink | 8,964 | 7,306 | 5 | 4 | 0 | 587% |
| Short | 16,240 | 12,820 | 11 | 12 | 56.79 | 852% |
| Sport | 58,442 | 49,658 | 23 | 44 | 1,517.99 | 1,226% |
| Swim | 70,472 | 58,483 | 63 | 95 | 12,471.35 | 306% |
| Blush | 136,541 | 118,842 | 100 | 99 | 0 | 663% |

Short and Sport had lower maximum local extension than in the earlier trial. Pink worsened even with zero total positive residual. Total energy cannot exclude a local strain concentration. Qualification still requires admissible initial geometry and seams at each layer, bounded local strain, consistent response through changes of pose and fit, and a sustained workload on the enrolled body. A 50-frame frustum result cannot substitute for a doubled shirt clearing the actual hips and legs.

The candidate intentionally retains the measured failure cases. The enrolled solver is too slow for resident operation. The test worktrees and their model inputs were isolated from the running resident. Nothing in this report authorizes deployment.

### Workbench transfer after tool withdrawal

The earlier dressing fixture released the needle and scissors on the cloth. In the revised `--wear` test the hand moves both aside before lifting. The M2 workbench run recovered four pieces and one seam (3.48 g) after restart. The grasp gap was 21.190 mm with a target error of 0.570 mm. A 75 mm lift and initial torso move succeeded. The stitched point remained 220.85 mm from the joint. During the correction, a separate offcut (`cloth-8`) gained 1.054 mJ without input work on an initial 0.603 mJ. The solver rejected step 1,233 after 64 retries, rolling back the entire action. The 396 updates took 267.94 s with median / p95 of 17.76 / 2,427.13 ms.

In `8f0be7d`, when an inherited subdivision count results in a catastrophic work rejection, the integrator restores the original state and starts once at the outer interval. It can still subdivide with the original tolerances. A fixed projection over a shorter step can introduce kinetic energy proportional to the inverse square of the step size. In the 0.4 mm intrusion test, starting at 64 subdivisions caused a rejected gain of 0.53256 mJ. The retry left 0.00353 mJ in the ledger, with positions, velocities and residual identical to the cold control. A persistent failure still rolls back the scene.

The M2 isolated transfer repeated with the new integrator on the `324cb18` body adapter. It reproduced step 1,233, including an identical 1.054 mJ gain on retry. This rules out the inherited subdivision count as the sole cause of this failure. The 396 updates took 149.53 s with median / p95 of 9.59 / 1,181.32 ms. Changing host load precludes attributing the time difference to the retry. This run did not reach the fastening operation. The workbench flag removes the cost of bedding from both trials.

### Impact replay and support geometry

The last failure at step 1,233 was captured as an isolated 17-node, 16-face cut fragment. The smallest rest triangle is 7.685 mm². The fragment's only recorded support was the rug. The contact box supported it in the empty corner outside the oval. Using the transformed rim of the 96-sided polygon gives a minimum separating plane distance of 255 mm at the same positions. The new solid clips each vertex sweep against the polygon's two faces and its padded rim. Other room components still have approximate colliders.

The false support by itself did not explain the failure. Replaying the recorded state in free flight also failed at the old time resolution. With box contact, doubling the uniform subdivision count from 128 to 256, 512, 1,024 and 2,048 reduced final energy from 1,657.69 to 1,009.44, 621.90, 417.14 and 331.56 µJ respectively. All started at 603.27 µJ. These are diagnostic uniform runs without the adaptive work check.

At `b07fccc`, a failed refined step can repeat from the initial state with up to four further halvings. This preserves the work tolerance, velocity, failed-step rollback and all contact checks. The initial time grid remains bounded at the original resolution. The separate replay uses the original velocities and material history for both supports.

| Replay of the recorded impact | Gain on first failed attempt, µJ | Accepted substeps | Final energy, µJ | Sum of positive residuals, µJ | Maximum final axial extension |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original rectangular proxy | 1,054.42 | 540 | 375.26 | 0.812 | 8.15% |
| Authored disk | 1,245.92 | 431 | 395.76 | 0 | 8.79% |

The first failure matches the Mac to numerical precision. The table reports the Linux replay. Run `node --test tests/textile-impact.test.mjs` to reproduce the impact and swept support checks without the rig. Refined retries are expensive. A single accepted impact gives no guarantee of sustained convergence, recovery or a stable layered outfit.

The isolated M2 transfer with the impact and rim corrections recovered four pieces and a seam after cutting. The measured correction decreased the held point's distance from 220.85 to 177.14 mm. The grip error was 0.565 mm. At step 1,314 the explicit fastener connected `cloth-4` and `cloth-5` to the Spine joint at 177.15 mm. The test then stopped at Python packet validation. This attempt took 197.62 s for 424 updates, with median / p95 of 12.48 / 1,233.55 ms. It does not demonstrate retention after opening the fingers.

A deep retry could set the next refinement hint to 8 or 9 despite a wire range of 0–7. Both values exceed what the next normal solve can use. At `2b42ca0` the next hint stays within the accepted range while the real velocity interval and substep count remain intact. The Python test rejects a hint of 9 and accepts a hint of 7 with the exact same short interval, preserving the previous positions and interval through SQLite restart. The original rejected packet was not logged in full.

**Final isolated M2 transfer, failed release.** With the `2b42ca0` solver, current scene adapter and the same earlier body adapter, all 10 scene and impact tests passed. The cut and seam survived the first SQLite reload. The grip, corrected approach and explicit attachment repeated. At step 1,341 the pads opened from 21.190 to 23.564 mm and the hand released the fabric. At step 1,355 the attached two-panel assembly gained 1.02663 J beyond the work bound on 0.17214 J initial energy. This time the problem involved the joined panels, not the independent offcut. The transaction rejected that step, the release action returned no measured effect, and the final worn-state reload was never reached. The receipt for fastening alone cannot establish a wearable article.

The attempt covered 432 updates, 30.933 simulated seconds and 250.97 s wall time. Median, p95 and maximum update cost were 13.02, 1,354.94 and 29,253.34 ms. Contact alone took 9.59, 1,184.95 and 27,182.69 ms at those quantiles. A follow-up needs to distinguish the moving joint fastener's work from skin contact, self-contact and seam reactions across the hand opening. No change was made to weaken rejection or count the failed action as a success.

The [separately profiled layered trial](TEXTILE_PERFORMANCE.md#enrolled-fits-after-placement-changes) used a twofold increase in top length, a skirt scaled to 80% and no body anchoring. Its 2,392 vertices and 4,286 faces reached 1,211.47% peak extension and 8,795.81 J unresolved on the first installation at `6520d97`. The second cached update timed out. The garment failed qualification regardless of the placement method.

For the full comparison of streamed and cached contact search, read [M2 textile performance](TEXTILE_PERFORMANCE.md). Its matched stitched-cut workload went from 30.814 to 20.479 s for 2.222 s of simulation. Those measurements predate the deeper impact retries and use a different trajectory from the dressing trial.

## Check coverage and open work

The local suite at `6520d97` passed 148 JavaScript and 104 Python tests with 23 and 8 skips respectively. Some require the private rig or native runtime. The concurrent hand-fit integration at `93b6e49` then passed a targeted 62 JavaScript and 25 Python tests with 10 and 8 skips. Those are overlapping suites. The later hand-fit profile requires explicit enrollment. The earlier Mac trials did not use that profile. The observer regression harness now dispatches pointer events to the viewport that captures them and measures reversal at the camera's physical elevation limit.

The next physical checks must separate skin projection, authored seam loads, layered contacts and hand movement on the exact same pose. Preserve the failed trajectories and report per-element strain alongside the global energy ledger. No result here establishes acceptable wrinkle spectra, fabric damage thresholds, a full layered clothing cycle or a natural drape time for every blanket. Knitted and elastic presets still require measured unload and hold curves. Full qualification and any decision to deploy remain open.

On the M2 checkout of `6520d97`, all 46 tests in the scene, wardrobe, component partitioning, unified quilt, contact-cache and continuous contact suites passed. The passive band results matched the Linux results to the reported precision. The band uses a controlled arm fixture. It does not imply the enrolled solver passed a clothing change.


The retry and tool changes on the hand-fit branch passed 153 JavaScript and 104 Python tests with 24 and 8 skips. A targeted rerun after integrating the concurrent dermis work at `8f0be7d` passed 41 JavaScript tests with three skips. All 50 targeted Python tests passed on this revision.

The local test run with the impact solver and disk collider passed 156 JavaScript and 104 Python tests, with 24 and 8 skips. The concurrent face and grip work integrated at `2ca8e3b` passed 41 targeted JavaScript tests with three skips and all 50 targeted Python tests. These runs overlap. Some tests that require the enrolled rig skip on Linux.

On M2, a mixed checkout with the old `324cb18` scene adapter passed the two impact tests but failed the test for withholding reaction impulses after a wardrobe failure. Changing just `web/textile_view.js` to the branch version restored 10/10 passes. This confirms the importance of the adapter change to the integrated result.

After integrating the concurrent dermis drag changes and the refinement hint correction, the combined run at `2b42ca0` passed 156 of 180 JavaScript tests and 112 of 120 Python tests. The 24 JavaScript skips and 8 Python skips are excluded from the passing totals. The Python command below includes the additional persistence test and fit stream suite. These checks are separate from physical acceptance.

## Reproduction

Run from `providers/room-resident` after installing the provider dependencies. Use the candidate harness for both quilt providers. Set `GOLD` to a separate provider checkout at `9853180`. The independent plate check requires NumPy and SciPy. Keep the enrolled model and temporary snapshots local. Use a test database, with no live resident commands.

```bash
export PYTHONPATH=.:tests
node --test --test-concurrency=3 tests/{hands,bedroom,closet*,garment*,wardrobe*,independent-wardrobe,clothing,observer*,owner-quilt,authored-articles,unified-quilt,textile*,body-tactile*}.test.mjs
python3 -m unittest test_textiles test_unified_quilt test_room_fabric test_room_fabric_feedback test_textile_history test_textile_materials test_authored_articles test_native_motion_learning test_direct_articulation test_independent_wardrobe test_wardrobe_fit test_closet test_owner_garment_return test_observer test_learned_textiles test_fit_stream
node benchmarks/sewn_band.mjs
node benchmarks/garment_metric.mjs
for provider in "$GOLD" .; do
  node benchmarks/unified_quilt.mjs 110 "$provider"
  node benchmarks/unified_quilt.mjs 45 "$provider" pull
done
tmp=$(mktemp -d)
node benchmarks/textile_release.mjs
node benchmarks/textile_calibration.mjs
node benchmarks/textile_cantilever.mjs KES ramp jaw > "$tmp/bend.jsonl"
python3 benchmarks/textile_plate.py "$tmp/bend.jsonl"
node benchmarks/learned_rollout.mjs capture jersey sphere 90 .04 > "$tmp/jersey.jsonl"
node benchmarks/learned_rollout.mjs summary "$tmp/jersey.jsonl"
```

The following require an enrolled `PORTRAIT_PACK` on the Mac. Start with one look to measure the cost of the current rig. The final workbench command isolates the manipulation scenario. It does not time whole-room physics. Earlier timings used the revisions named above.

```bash
export TEXTILE_TIMING=1
node benchmarks/wardrobe_qualification.mjs 1 Pink
node benchmarks/wardrobe_qualification.mjs 2
node --test tests/wardrobe-fit-native.test.mjs
python3.11 tests/qualify_textiles_native.py --needle-only
python3.11 tests/qualify_textiles_native.py --wear
TEXTILE_BENCH_ONLY=1 python3.11 tests/qualify_textiles_native.py --wear
```

To reproduce the isolated transfer at `8f0be7d` with the earlier body adapter, use a separate worktree with the enrolled model path exported as an absolute path. Both revisions must be available locally. Run from the repository root.

```bash
root=$(mktemp -d)
git worktree add --detach "$root/bench" 324cb18
cd "$root/bench/providers/room-resident"
git restore --source=8f0be7d -- tests/qualify_textiles_native.py tests/room-fabric-driver.mjs web/textile_physics.js web/textile_shop.js
npm ci
PYTHONPATH=.:tests TEXTILE_TIMING=1 TEXTILE_BENCH_ONLY=1 python3.11 tests/qualify_textiles_native.py --wear
```

To repeat with the new retry and support geometry, from the same clean diagnostic worktree and provider directory, also run the following. The final code includes a bisector correction for simultaneous rim hits added after the transfer run. The controlled disk test includes this correction.

```bash
git restore --source=b07fccc -- web/textile_physics.js web/textile_contact.js web/room_fabric.js
PYTHONPATH=.:tests TEXTILE_TIMING=1 TEXTILE_BENCH_ONLY=1 python3.11 tests/qualify_textiles_native.py --wear
```

For the combined rejection and impact tests, run `node --test tests/textile-impact.test.mjs tests/textile-scene.test.mjs` directly on the complete PR checkout.

For the isolated transfer with the persistence correction, retain the same worktree and replace the following files before repeating the command.

```bash
git restore --source=2b42ca0 -- web/textile_physics.js web/textile_contact.js web/textile_view.js web/room_fabric.js
PYTHONPATH=.:tests TEXTILE_TIMING=1 TEXTILE_BENCH_ONLY=1 python3.11 tests/qualify_textiles_native.py --wear
```
