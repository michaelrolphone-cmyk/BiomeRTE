# Physical convergence and contact qualification

December 27, 2026 · PR #362 · implementation `87243817fe72003906be8493b2b56ce02a4d9aed`

**Partial result.** The saved narrow cut fragment no longer gains energy at the 32 tested endpoints. The enrolled hand can capture, lift and release a thin swatch. The persisted quilt still fails the physical work test. Do not replace the live material state with the experimental inverse solution. No service, resident state, model, deployment or transport setting was changed.

## Persisted quilt and enrolled body

The continuity repair retained the 1.87 m approach in operation `d9310bcba22341719ac8561213170b6b`. Its rejected grasp remains a failure. The present test freezes the measured enrolled pose. It neither repeats the walk nor demonstrates pickup of this quilt.

The installed runtime attestation identified `c00f5713562b20376f9f629c9b9d2385a8ddc07b`. The pair used the earlier performance work at `99d3d383f6d1f3e579562f37cafe01a03af606f9`. The branch audit started at `d4c843011b68759da799cc8e7ba3e0517132b148`. The final implementation preserves the collider and contact-order changes in `f05f75f2d39225ceebad6164f29dc8c3dccd4646` and the remote client changes through `ba5d3be04001020785817e3ad798105785c078e0`.

| Isolated M2 fixed replay | Sequence | Accepted / rejected | Trials | Wall s | Simulated s per wall s |
|---|---:|---:|---:|---:|---:|
| Prior installed receipt | 176480 | 0 / 3 | 456 | 16.967 | 0 |
| Prior optimized receipt | 176480 | 0 / 3 | 456 | 29.102 | 0 |
| Fresh optimized control | 176607 | 0 / 3 | 456 | 17.660 | 0 |
| Combined candidate with static audits | 176607 | 0 / 3 | 456 | 19.551 | 0 |

The earlier private fixture had already been removed. The fresh read-only capture used the actual persisted material, its two Float64 samples and its constitutive memory, with no initialized replacement. The trajectory hash and starting energy match the previous receipts. The resident pose and fixture bytes can differ. Timings include shared machine load and differing diagnostic overhead.

| SHA-256 identity | Digest |
|---|---|
| Enrolled portrait pack | `8217023186a8bc60c26cd415f688132441ea8857e9c6b67a1b523ff371b315ce` |
| Earlier 176480 envelope | `d06747700b9fbf1f45fb097c0a5072ea7c797e6da68be33283cad7399286736e` |
| Fresh 176607 envelope | `672d0cd921b386e1afefe6007a351f39b11a9e5cca97557057f27ac7cb767516` |
| Fresh dynamics, 29,328 bytes | `04fa603e32422a86e450b22ae6b60f4ce29e15e2f824c89f37ce0b28e764d9c1` |
| Three rejected intervals | `37648995ef0c72e3f14f88b3728130f018ecd75d4f6c66aef2d8422df0c4620b` |

### Where the rejected energy comes from

A static audit on independent owners found **258 crossing triangle pairs** and 254 edge/face hits. These count different primitives. At a 10 nm tolerance there were 310 self-contact deficits up to 15.350 mm and 621 capsule deficits up to 110.222 mm. No starting vertex was inside the measured solid proxies. The 2.13165 kg sheet has 20 mm nominal thickness. Its reference geometry includes narrower local elements. One triangle with vertices 289, 290 and 306 already carried 102.326 J of membrane energy. An already intersecting surface has no unambiguous previous exterior side. Projection against the body drives further stretch and shear. The bedside table, hair clip and rug also constrain motion during restoration. A reduced replay omitting these obstacles led to different endpoints.

The reported 1,805.76 J and 18 retries on 176480 describe an attempted net energy increase after the permitted work bound. They are separate from the stored 623.06 J. A per-term split for that exact old pose is unavailable. The following measurements are from 176607 immediately before rollback. The first attempt used the stored refinement hint, then restarted with a deeper budget.

| Energy term, J | Initial | First change | Restart change |
|---|---:|---:|---:|
| Membrane | 617.518150 | +2021.443069 | +2830.588830 |
| Bending | 0.149731 | +0.002442 | −0.000041 |
| Kinetic | 0.178444 | +8.449380 | +1.580019 |
| Gravitational potential | 5.218616 | −0.169367 | −0.130640 |
| **Total** | **623.064941** | **+2029.725524** | **+2832.038168** |

No hand actuator, link or moving capsule supplied work here. The first attempt reported 20 retries. Its membrane increase accounts for 99.59% of the net gain. The restart is worse. A finite displacement correction over a shorter step has a kinetic cost proportional to the inverse squared timestep. Temporal subdivision cannot infer a valid contact side. All three rejected receipts retained the exact material bytes, timestep and refinement. A rejection publication records a verdict without advancing material time. The legacy aggregate unresolved field sums accepted substeps only. Use `peakRejectedGainJ`, `intervals[].balances` and the rejection details as well.

Ordinary contact still uses relative Coulomb slip. Link potentials use the existing tensile law including force-limited slip. Reported signed handle work uses the potential difference between the actuator endpoints at fixed material coordinates. This includes first grip and machine feed origins. Seam elastic energy stays internal. Capsule work uses the projection impulse dotted with support travel divided by the interval. The separate positive safety bound counts the cone bound once. Replacing a refined branch removes both signed estimates from its lost children. These are discrete estimates. They do not establish exact work for topology creation, thread insertion, skin motion or sliding contacts.

The rejected isolated sheet has no linked seam and no shared initial witness trial. Static and inverse queries use frozen coordinate owners and refit current positions for every candidate. No frame-to-frame cache was needed to reproduce the failure. The lower-garment worker owns seam coupling, dressing and the separate garment witness issue. This commit leaves that code and material parameters intact.

### Isolated inverse experiment

Only the offline replay requests `reconstruct`. The ordinary driver never requests it. A free, highly strained component with verified crossings and no driven link, seam, moving capsule or coupled body callback can be evaluated on a private copy. Coarse neighborhood geometry estimates ambiguous sides. It never supplies replacement positions. The solver uses the existing anisotropic mass and stiffness metric, active distance gradients, repeated solid sweeps and a constitutive relaxation pass. It checks nonlinear contacts and crossings again, applies closing and friction impulses, separates the spurious centre-of-mass velocity of the reconstruction, and reports signed work and momentum defects. It cannot recover a unique continuous trajectory through corrupt historical geometry.

The Mac probe used the performance adapter with candidate contact, physics, quilt and workshop sources, before the final remote client merge. At 359 iterations the candidate eliminated all crossing pairs and measured clearance deficits above 10 nm. Maximum vertex displacement was **350.24 mm**. Energy fell to 261.977 J. Viscosity accounted for 128.775 J, constitutive relaxation for 8.912 J, and normal and sliding impulses for 1.066 J. **222.335 J of the drop remains unassigned** by that physical loss budget. Endpoint linear momentum closed to 1.86e−15 N·s after accounting for gravity, drag and support impulse. The endpoint stress approximation alone has a 712.958 J discrepancy against the potential change. Including inertia and translation defects leaves a 528.585 J discrepancy under that alternative discrete work calculation. Neither calculation certifies the missing history. The benchmark counts this reconstruction separately and gives it zero simulated seconds. No inverse state was written back to the resident.

| Subsequent interval | Endpoint J | Largest self deficit nm | Largest body deficit nm | Estimated support N |
|---|---:|---:|---:|---:|
| 1 | 158.796 | 0 | 0 | 861.31 |
| 2 | 127.076 | 0 | 0 | 992.00 |
| 3 | 113.626 | 0 | 0 | 913.01 |
| 4 | 103.354 | 4.27 | 9.62 | 954.20 |

No proper crossings appeared at those four endpoints. Support estimates sum projection impulses and are implausibly high relative to the sheet weight. Positive substep residuals totalled 0.84460 J. On the fifth interval the corrected endpoint gained 5.07745 J with zero work. Five attempts rejected and rolled back unchanged, including retries with finer spatial solves. The diagnostic run recorded 4,281 ordinary trials, 252 accepted substeps, 0.08889 s over 196.106 s or 0.0004533 simulated s per wall s. Its trajectory digest was `ae035e244de4bad29af8490f9245d578ee661c28449dc3c842f29e005eecf89d`. These are results conditional on the inverse endpoint. They **do not qualify physical recovery or settling** of the original saved state. Further work needs a valid preceding noncrossing state or a constrained continuation with measured reaction work and a verified path. The additional endpoint checks apply to the isolated free case only. Linked assemblies and moving bodies retain normal integration.

### Replay commands

Run from `providers/room-resident` with the provider dependencies and Node supporting module hooks. The Mac used Node v25.9.0. Supply the exact private state and matching enrollment from an authorized snapshot. The replay requires a valid material sequence, clock, objects, silk state and portrait digest. A room without a workshop may omit textiles. The capture, motor samples, raw portrait and state were kept out of Git. The earlier pair can only be independently rerun if its original envelope is available.

```bash
export PORTRAIT_PACK=/path/to/private-enrolled-pack.gz
STATE=/path/to/private-room-checkpoint.json
PHYSICAL_AUDIT=1 node benchmarks/physical_replay.mjs "$STATE" 4 fixed
PHYSICAL_RECONSTRUCT=1 node benchmarks/physical_replay.mjs "$STATE" 11 fixed
node benchmarks/textile_impact_series.mjs
node --test tests/textile-{impact,convergence,transport-contract,remote-client}.test.mjs
```

## Passive refinement at the saved resolution limit

A previously successful step can end at a smaller timestep than its seven-level saved hint can encode. On the next interval the former solver dropped the deeper refinement and could accept finite energy growth. For a free passive component at that limit, the new code restores the outer checkpoint, tries finer temporal and spatial resolution together, and rejects if the replacement fails either the net or positive-substep work test. It does not change triangle geometry, mass, friction, contact skin or the force law. On the M2 the same 16-step series passed for each support. Plane and disk rates were 0.09465 and 0.03097 simulated s per wall s. Maximum vertex penetration was 0.9584 nm and zero respectively. The seven focused impact and convergence tests also passed on the Mac.

### Independent Linux controls before the final remote client merge

I compared the candidate (SHA-256 prefixes `ff250462` for textile_physics.js and `35782134` for textile_contact.js) to `d4c843011b68759da799cc8e7ba3e0517132b148` under Node 24.24.0 and Three 0.180.0. Both ran the same 208 outer intervals without a rejection. A second, instrumented run counted 8,695 internal trials. The seven trajectories matched at every sampled step, including vertex positions, velocity history, material history and force estimates. The grip control also matched on tactile readings. These controls exercise the established paths. The authored quilt control is distinct from the private folded replay.

Rates are simulated seconds per second inside the solver. The two processes ran concurrently on shared Linux CPUs, so these are single paired observations with variable contention. The last column sums positive substep residuals after the existing work bound. Retries are internal subdivisions.

| Control | Intervals | Trials | Substeps | Retries | Baseline rate | Candidate rate | Residual J |
|---|---:|---:|---:|---:|---:|---:|---:|
| Sliding panel | 45 | 45 | 45 | 0 | 10.56 | 12.98 | 0 |
| 32 offcuts | 45 | 1,440 | 1,440 | 0 | 1.386 | 2 | 3.05e-20 |
| Grip and release | 45 | 3,730 | 3,226 | 504 | 1.38 | 1.955 | 0 |
| Authored quilt | 8 | 35 | 25 | 10 | 0.216 | 0.3811 | 0 |
| Sewn layers | 8 | 11 | 10 | 1 | 0.124 | 0.1607 | 0 |
| Pleated skirt | 8 | 912 | 739 | 166 | 0.005628 | 0.007537 | 0.000723 |
| Stitched cut | 49 | 2,522 | 1,934 | 498 | 0.3443 | 0.2587 | 0.000634 |

Peak floor and capsule overlap at the vertices was zero in the six parity cases. This measurement excludes edge interiors and self-contact. The prescribed grip reached 1 N, registered 124 probe overlaps and relaxed from 8.77% peak tensile strain to 0.26% after release. Probe overlap counts do not measure force accuracy on the enrolled rig. The moving capsule did 6.23 µJ of signed work on the layers and 440.45 µJ on the skirt. Peak seam extension on the layers was 0.1535 mm.

The saved cut replay from sequence 517 through 565 retained 3.48 g of material, four pieces and one stitch. Its maximum gap was 1.0605 mm including 1 mm slack. The last support estimate was 0.034139 N, consistent with its weight. The skirt and cut controls retain positive residuals.

I repeated the original `tests/textile-impact.test.mjs` step 16 times per stationary support, retaining the mesh and refinement after each 1/45 s interval. The fixture was the saved M2 cut fragment at step 1233, SHA-256 `4b6c625937e78678cd92d9589198b810e37f591df6bb73741b28c77b288afcf6`. Both builds accepted all 32 intervals with zero external work. Total energy started at 603.27 µJ. On the disk, the first five candidate endpoints were 395.76, 260.50, 135.89, 98.92 and 95.36 µJ. Maximum sampled vertex penetration on either support stayed below 1 nm.

| Support | Energy increases before → after | Largest baseline rise (µJ) | Final energy before → after (µJ) | Positive residual before → after (J) | Substeps before → after | Rate before → after |
|---|---:|---:|---:|---:|---:|---:|
| Plane | 3 → 0 | 62.74 | 202.58 → 201.46 | 0.00214 → 8.12e-7 | 1,407 → 8,630 | 0.822 → 0.114 |
| Disk | 4 → 0 | 191.06 | 63.00 → 61.97 | 0.00286 → 6.32e-11 | 3,578 → 10,607 | 0.416 → 0.0556 |

After the first tick reached refinement level 7, the candidate retried all 15 following intervals with finer steps and 24 passes. This removed the observed endpoint increases at substantial cost. These paired rates include per-interval energy, overlap and state checks.

The moving frustum control retained all 1,728 visible triangles and reported zero seam gap and radial overlap over 50 samples at five fit settings. The controlled wrist sweep reported 0.026559 N·s impulse and a 0.34764 J work bound. Chromium 138 using SwiftShader matched CPU occupancy on all five dispatches. The enrolled rig remained unavailable for the Linux controls.

The separate desk-removal assertion failed on both the baseline and the first candidate. The maximum sampled height after removal was 0.49867 m against a 0.45 m limit. Inspection of 55 post-removal samples on the instrumented build found no desk contact, a descending highest sample at the endpoint, and continuing contact with the chair, backpack and floor. Positive substep residuals summed to 0.72844 J during that interval. The desk result remains open.

The main Node suite passed 211 tests, including the five transport checks, skipped 19 enrolled tests and failed none. Three separate room-fabric checks passed for fast crossing, garment support and mesh replay. The long drape test passed separately on both the baseline and the initial candidate. The merged build was checked with the shorter room tests.

Run in `providers/room-resident` with Three installed. For the optional WebGPU control, supply Playwright, set `ROOM_COMPUTE_BROWSER` to Chromium and set `ROOM_COMPUTE_SOFTWARE=1` to reproduce the software path.

```bash
node benchmarks/textile_parity.mjs 45 8
node benchmarks/textile_parity.mjs 45 8 --profile
LAST=565 node benchmarks/textile_strokes.mjs
node benchmarks/garment_metric.mjs
node benchmarks/textile_impact_series.mjs
node --test --test-concurrency=2 tests/{bedroom,body-tactile*,compute-contact,garment-contact,garment-metric,hands,lower-ring-contact,native-fitted-lower,objects,observer-scene,owner-quilt,paired-branch-contact,physical-*,textile-*,textiles,tug-contact,unified-quilt,wardrobe-fit-native,wardrobe-textiles}.test.mjs
node --test tests/room-fabric.test.mjs
```

## Enrolled hand, release and rejected contact

The former narrowest digit pose left the unloaded thumb and index centres 21.646 mm apart in the unscaled wrist frame. Their radii summed to 15.621 mm. Even perfect aiming could not compress a 0.52 mm layer. Measuring both hands through the enrolled editor gave a 14.200 mm minimum within joint limits. Workshop cloth now requests an aperture based on thickness. Rigid tools retain the original range. The controller aims midway between opposing surfaces and checks both solved radii against the current material point. Intentional opening can unload a thin layer before the gap increases by 2 mm. On reload the controller compares the measured gap with the persisted grip at that point, without synthesizing a sweep.

Quilt reaches follow the selected UV on accepted geometry until capture. The plan stays intact. First quilt handles and machine feeds carry their actual starting material points. A rejected interval restores grip and operation state, breaks the sweep and leaves a later grasp possible. The asynchronous writer withholds provisional pad readings. Rejected workshop receipts omit effect and reactions. The receiver relies on the renderer to restore geometry and ownership. A source review confirmed failed operations stay in the evidence log and are excluded from positive trajectory fitting. Practice can still learn measured responses from failure. Both learning paths skip rejected surfaces. No live model was trained.

### Initial Mac probe

The enrolled pack had SHA-256 `8217023186a8bc60c26cd415f688132441ea8857e9c6b67a1b523ff371b315ce`. The probe ran sampled motor commands through the standing right arm, `contact15`, the textile controller and tactile measurement at 45 fixed intervals per simulated second. It used a separate 40 × 40 mm cotton panel on a table with the inherited 9 mm box clearance. Walking and the folded quilt were outside this probe.

| Zero-based frames | Accepted / rejected | Wall s | Simulated s per wall s | Held frames | Final pad gap |
| --- | ---: | ---: | ---: | ---: | ---: |
| Control reach 0–54 | 55 / 0 | 44.501 | 0.02747 | 0 | 21.948 mm |
| Candidate reach 0–54 | 55 / 0 | 34.596 | 0.03533 | 16 | 15.116 mm |
| Candidate reach, lift and release 0–164 | 165 / 0 | 105.488 | 0.03476 | 75 | 51.666 mm |

Capture at frame 39 led to a 10.00 mm lift and release at 114. Peak estimated grip reaction was 2.564 mN using assumed pad stiffness, with 0.855 µm peak slip. No grip force was reported after release. Retreating fingers still contacted the fabric through frame 140. It settled 44.87 mm from its original horizontal location. All 165 skin packets were measured. Pad feedback agreed with the controller's hold state, but the separate nearest-triangle skin channel identified both tips on the panel in only 40 of 75 held frames. Summed work bound was 1.994 mJ and summed unresolved energy 0.171 µJ. Signed work was unavailable in this probe. Wall figures sum rounded frame timings from one run per variant under shared load.

### Hand probe reproduction

Use isolated copies of `providers/room-resident` with the probe files in both. Both runs used installed `web/body.js` and `web/garments.js` (SHA-256 prefixes `712c53fbb124` and `cb41f3568687`) and pre-repair `web/textile_physics.js` (`01ed8dfa89e2`). The control used the installed bedroom adapter and baseline hand code. The candidate overlaid `web/{bedroom,hands,room_fabric,textile_shop}.js`, `room_fabric.py` and the `textiles.py` motor changes. The later receipt and checkpoint-release fixes were tested locally. A separate two-pose check with PR body and garment adapters completed just the initial pose before stopping at 306 s. Full-rate qualification remains open.

```bash
export PORTRAIT_PACK=/path/to/private-enrolled-pack.gz
node tests/pad-profile.mjs
# Control copy
PYTHONPATH=. PINCH_TEST=take python3 -B tests/enrolled_pinch.py | node tests/enrolled-pinch.mjs > control.log
# Candidate copy
PYTHONPATH=. PINCH_TEST=full python3 -B tests/enrolled_pinch.py | node tests/enrolled-pinch.mjs > treatment.log
node --test tests/hands.test.mjs tests/physical-{continuity,scheduling}.test.mjs tests/textile-{impact,pinch,scene,shell}.test.mjs tests/textiles.test.mjs
PYTHONPATH=. python3 -B -m unittest discover -s tests -p test_measured_pinch.py
```

The private timing logs had SHA-256 `01de71fb2da2f48d8eb15a0cc0401d3ff9b1d8f3cbcdd8714266a742526408d0` for control and `65edbae4e0f1d9586022aeb7dfc18b298397639418ec01a85af2bb99fb2df9bb` for treatment.


### Combined implementation on the Mac

A second full run used the exact eight files below, the merged async and transport adapters and the same installed body and garment adapters. The swatch was held on frames 39–113 and released at 114. All 165 intervals were accepted. Summed frame times were 79.548 s, giving 0.04609 simulated s per wall s. The first 55 samples took 27.301 s. Maximum lift was 10.002 mm, estimated force 2.564 mN and slip 0.855 µm. Signed handle and capsule work were +1.67993 and +0.26748 mJ. The work bound was 1.99438 mJ and the summed positive residual 0.17077 µJ. The SHA-256 of the timing log was `2bae1bf20cf2daa344a82333a61d2315bb350e261f230010ebafd7324feb2ba8`.

The skin channel measured 165 samples. The hold flag matched every controller receipt. The independent triangle channel simultaneously identified Thumb.R and Finger0.R in 40 of the 75 held samples. Its minimum reported tip clearance was −6.811 mm. Grip force was zero after release, but fingertip contact persisted through frame 140. These differences preclude a claim of calibrated tactile accuracy or collision-free manipulation. The hand measurements use an articulated standing reach on a controlled panel. No autonomous bed-making behavior was added.

## Integration inventory

All paths are relative to `providers/room-resident`. The combined run verified each of these SHA-256 hashes. Use the coherent commit with the existing module dependencies. No separate deployment, provider restart, checkpoint replacement, branch force-update or live worker switch is part of this delivery.

| Runtime file | SHA-256 |
|---|---|
| `room_fabric.py` | `06d98a853d807f98211f949e09707fb2059d7dc924b4ba52bcc8aa6537ed134a` |
| `textiles.py` | `4a9f3918595510ea1e9ca18a3d5f5ee942143894f0e87dab1a965420d6263146` |
| `web/bedroom.js` | `773af6f00e8a24d32c6a693235b426e1ab4224ca8009dd2f88bdb18f5406cab9` |
| `web/hands.js` | `37177f1235d4142ac2dfd47c20e77d2904a6906fe1cccdd2bea7e1432ff253ce` |
| `web/room_fabric.js` | `8ef29db14dcb97164a02c1ba4b41f03cc766982e8bb51a787654d981da206acb` |
| `web/textile_contact.js` | `357821347eae8c92e2e9572eaf467e3fa7559e87ff9ebb2db9f0ed589e0f2473` |
| `web/textile_physics.js` | `ff250462fdf9a4fea43fa92b7afc8aff8c1895b790f0a8f6a35c0a79d7b5813d` |
| `web/textile_shop.js` | `f870e1ca4780051efa76b96b0f90bff631446a35b0660e6de9e6b04406f5662e` |

The remaining files in the implementation commit are two replay benchmarks, tests and private-probe drivers. After integrating the remote client, the Linux run passed 213 Node tests with 19 private enrollment skips and no failures in the selected suite, including both remote-client tests and the software WebGPU check. All three Python pinch regressions passed. The separate desk check, complete PR-only enrolled garment run, validity of the quilt reconstruction and the original failed grasp remain open. CI, sustained full-rate operation, resident learning and live integration were outside these measurements.
