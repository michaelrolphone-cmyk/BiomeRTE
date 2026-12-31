# Procedural motion memory and qualification

27 December 2026 · BiomeRTE PR #362 · source and isolated tests only

## Starting point

Read-only inspection of the Mac launch agent's `release-mdhaf0sd` and SQLite state found 50 skill records. Of those, 46 contained networks, 32 came from observation and 22 included detail tracks. The 32 observed records comprised 17 movements, eight expressions, six routines and one pose. Every observed record had zero recorded runs. None of the 50 had a `nativeMotion` model. No `motion_head` table existed. No data from the live database was written back.

A later sample of the moving database contained 778 native measurements with skeletal and tactile fields, and 198 outcomes (146 measured, 52 failed). The action mix was 193 phone operations, two changes, two fabric grasps and one object movement. The first read had 772 samples and 197 outcomes. These totals measure instrumentation. They cannot establish goal attainment.

There were 25 distinct encoded body weight sets among the 32 observed records. The deployed decoder evaluated at 21 equally spaced phases with neutral feedback had mean absolute quaternion norm deviation 0.001901 and maximum 0.17181 before normalization. Some close-ups share a neutral compatibility body. Neither a weight count nor a well-conditioned quaternion measures imitation accuracy. The store lacked paired demonstrations and voluntary executions for an honest historical execution score.

Source digests matched the observation, imitation, motor, network, Swift worker, evidence and world files at `b1470d5`. The deployed articulation and native fitter matched `7550c2a`, the body renderer matched `c544ddb`, and the deployed tree lacked the branch's standalone catalog. The branch already had subsequent work. The first integration commit `efa8ddd` extends the integrated tree at `133c6e5`. It preserves the existing radial-basis fitter, rig, solver, observation worker, action receipt store and reasoning lanes. Commit `9f3b2be` integrates the physical contact changes at `1a51a17` and adds same-solve telemetry, clock bounds and the panel test.

## Where the paths diverged

The deployed observer could fit a visual body and details. Observed movements and explicitly reviewed native operations used different identifiers and execution paths. Native policy selection required an articulation label. Recording a native episode did not associate it with a particular visual revision or update that prior. A stored title, style routine, compatibility body, model prediction and verified task effect carried different evidence. The old eight visual feedback inputs did not constitute measured finger contact. The branch catalog primitive was disconnected from normal world persistence.

## What changes when this source runs

* **Observe.** The existing awake, paired, held-phone display path accepts recognized media/feed surfaces. It excludes blocked, sensitive, stale, editing and manual views. Apple Vision supplies estimates. Multiple detected subjects interrupt the track. Independent 2D confidence masks estimated 3D landmarks. Per-channel fitting excludes gaps. The observer stores root-relative rotations, normalized phase, support counts, quality, source fingerprints and partial joint tracks. A cropped limb can support an unsigned bend estimate without defining a local frame. Compatible observations align over time. Incompatible variants and incomplete fragments retain their own histories. Image-plane proximity to a classified region remains a hypothesis. It cannot assert a physical grip.
* **Recall by choice.** Quinn can retrieve `motion:<words>` with a continuation reference and use `review_experience` with `nameMotion`, `combineMotion` or `learnMotion`. The last option takes completed native operation IDs. Composition pins two compatible visual revisions and shares phase across body and detail. Neither parent transfers claims about performance. SenseNova sees a contextual menu, with exact identity and current physical availability checked again at dispatch. Deep review and sleep can retrieve evidence without running a motion. The catalog distinguishes fragments, visual estimates, fitted tracks and measured outcomes. No observation schedules a rehearsal.
* **Act.** Enrolled visual priors use the native `learned_motion` route. Legacy expression placeholders cannot command the torso. Current measured posture, model revision and rig compatibility constrain admission. Per-step local rotations use shortest arcs. Phase advancement requires a fresh generation and is bounded by the elapsed simulation clock and one eighth of the sequence per acknowledgment. The decoder cannot write world position, create a hold or apply an object force. It relies on the existing physical admission and solver paths. Root navigation, reaching and task-specific effects still require actual actions and receipts.
* **Measure.** Each retained transition pairs prior sensation and the admitted request with the next measured response. Inputs can include support, range, hand-relative distance, tactile proxy clearance, material and flex readings. An accepted workshop reading carries action, solver epoch, sequence, hand, held/lost state and available gap and slip. A stale or rejected reading cannot recycle an earlier hold. Measured rigid opposition, obstruction, surface gaps and displacement come from the physical controller at the matching sample clock. Bedding reports are asynchronous and separately identified. A proxy overlap and a solver force estimate never count as measured skin pressure.
* **Refine.** Terminal evidence is idempotent and linked to the attempted revision. A compatible, complete, unconstrained control trial may fit a bounded tracking correction in joint, facial or local rotation coordinates. Other attempts can teach forward response prediction. Intermittent pad responses use consecutive observed pairs only. Loss, uncertainty and failed attempts cannot promote an inverse correction. The previous kinematic prior and history remain accessible. Explicit review pools eligible measured episodes, holds out a new operation when possible, selects the sensory or phase predictor and then refits on eligible data. Validation describes the pre-refit candidate. Online correction validation holds out transitions within one operation and is a weaker test. Off-domain feedback can cause abstention or phase-only inference.
* **Persist.** The first catalog attachment checks the legacy payloads against reconstructed values. The normal transactional world save stores a catalog marker, immutable revisions and deduplicated weight blobs in the same database. Existing unbound entries retain that provenance. New measured refinements bind to the enrolled rig. Aliases, labels, sensory terms and family metadata are indexed. Prompt pages and the observation shortlist are bounded. Retention has no count-based eviction. Back up the complete database before any future rollout. Older readers require materializing the catalog through the export path before removing the marker.

## Evidence by experiment

| Experiment | Result | What the comparison establishes |
| --- | --- | --- |
| Sparse visual observation | A hidden leg produced a fragment. A compatible later view used it after reload. A missing digit excluded five of 20 targets. | Visibility and provenance survive gaps. Observation initiated zero actions. |
| New camera angle and proportions | Mean of the worst joint angle at 23 held-out times fell from 11.878° to 8.839°. Encoded weight SHA-256 prefixes changed from `d373e146e69206c6` to `a87e8591e7752304`. | Synthetic biased views at 0.4 and 1.2 radians, scored at 0.6 radians and 0.95 scale. No camera calibration claim. |
| Finger prediction on an unseen translated trial | RMSE 0.769° with prior slip, 2.695° without it, 3.608° with displaced readings. | Synthetic causal signal and an independent held-out episode. |
| Held-out sitting posture | Head-control RMSE on another sitting trial fell from 9.303° to 7.577° after reviewing seated evidence. An unseen lying posture still selected the phase fallback. | Synthetic head controls with different prior support, phase and pelvis height. The validation record distinguishes pre-refit training postures from those in the installed fit. |
| One-axis feedback on an unseen load phase | RMSE 0.247° with aligned feedback, 1.428° with feedback removed and 2.425° with misaligned feedback. Within 1° on 40, 13 and 8 of 40 steps respectively. | A numerical actuator fixture. A later failed trial retained the useful inverse weights. |
| Workshop textile transfer | Two successful lifts and one excluded loss fitted a 21.50–25.50 mm aperture. At three new placements the 32.5 mm comparison held 1, 0 and 0 of 25 frames. The fitted aperture held 25 each and lifted the material point by 59.987, 59.992 and 59.986 mm. Both missed at 85 mm lateral offset. | Real `Workshop` integrator with 16 mm pad radii, 0, −2 and +3 mm offsets, specified friction inputs 0.43, 0.50 and 0.56, prescribed pad path and a one-axis encoder. The test uses the fitted phase prior. It does not demonstrate avatar grasping or a tactile advantage by itself. |
| Test pads sized from enrolled measurements | Using an 8.758 mm thumb and 7.092 mm index radius, the fitter learned 11.00–13.00 mm gaps from separate demonstrations. The 16.35 mm comparison held 1, 0 and 0 frames. Learned lifts were 59.992, 59.982 and 59.984 mm with 25 of 25 held frames each. Neither held at 85 mm offset. | Radii from [physical qualification](PHYSICAL_CONTINUITY_INTEGRATION.md), with 0, −0.5 and +1 mm offsets. The panel solver uses the measured dimensions. Pad motion still comes from a fixture. |
| Renderer packet fixture | 21 accepted hand/face reports changed the response weights and advanced revision 1 to 2. The prior remained identical. Reopened SQLite used revision 2. | Authentic application receipt code with simulated measurements. Concurrent revision changes, duplicate completions and stale generations cannot overwrite a newer prior. |
| Catalog growth | 20,000 distinct synthetic tensors, 228,368,384 database bytes. Median exact keyword 0.076 ms, two terms 0.547 ms, cached 12-result page 0.059 ms, load one 0.404 ms. Reattach 0.688 ms. Metadata queries read zero weights. | Linux scratch run concurrent with tests. Respective p95 times were 5.20, 23.14, 0.35 and 10.12 ms. This is a search benchmark with synthetic tensors, separate from native frame cost. |

## Isolated Mac qualification

The independent read-only Mac audit at `4e09bb0` retained 50 of 50 legacy records with exact canonical equality after in-memory import and reattachment. All 32 observed body decoders matched their pre-import outputs exactly at each of 21 neutral-sensor phases. The dispatcher built 24 body plans and eight detail plans. Import and initial serialization took 74.85 ms. `xcrun swiftc -typecheck watch_pose.swift` passed. This confirms compilation and compatibility, without validating Apple Vision landmark quality on unseen footage.

The enrolled rig driver used `9f3b2be`, an enrolled digest verified against the portrait and silk markers, a separate checkout and private SQLite worlds. Trial selection was test-driven. A synthetic visual prior connected to the actual enrolled skeleton measures the path from the collector to native execution. It does not measure perception accuracy on natural imagery, live voluntary use, or human-rated similarity.

The two body trials used a synthetic landmark sequence, followed by independent native solves. The angle metric covers visible bones against the uncorrected visual prior. Probe overlap is geometric proximity and cannot count as a grasp.

| Enrolled body | First trial | Reopened database |
| --- | ---: | ---: |
| Model revision | 1 → 2 | 2 → 3 |
| Accepted frames | 21 | 21 |
| Tactile probe readings | 1,218 | 1,218 |
| Proxy overlaps | 105 | 84 |
| Body tracking RMSE | 16.426° | 16.053° |
| Right hand travel | 2.184 m | 1.989 m |
| Minimum floor clearance | 3.81 mm | 11.72 mm |
| Frames with reported constraints | 0 | 0 |
| Response weight digest prefix | `fc972859f8f3f178` | `8ac162af87f4ff8b` |
| Mean body plus room update time | 15.05 s | 30.43 s |

Both operations were measured. Only the forward response predictor changed. The initial pose differed after reload, so this comparison does not establish that learning caused the small reduction in error. The isolated Node driver advances the room between sparse sample times and ran at reduced process priority. Those times include the synchronous body, textile and room work before sensing. They do not measure just the learner or the live display frame rate.

An independent synthetic close-up prior drove the enrolled hand and face. Both runs verified admitted endpoint controls, each with 21 native frames and 1,218 probe readings. The first fitted a response predictor. Reload preserved the weights. Repeating the trial updated evidence without changing the weights. The visual-target errors include the approach from the current posture. Neither run performed a task on an object.

| Hand and face | First trial | Reopened database |
| --- | ---: | ---: |
| Model revision | 1 → 2 | 2 → 3 |
| Visual finger target RMSE | 8.613° | 0° |
| Admitted to applied digit RMSE | 0° | 0° |
| Visual facial-weight RMSE | 0.06325 | 0.01938 |
| Response weight digest prefix | `5f34cc1cf57c7810` | `5f34cc1cf57c7810` |
| Mean body plus room update time | 68.61 s | 61.82 s |

These are simulation results from the enrolled anatomy with the full solver, distinct from the numerical ablations. The changed starting posture precludes attributing the lower tracking errors to model improvement.

## Limits

Apple Vision landmark estimates have depth, identity and occlusion uncertainty. The observer has no direct visual measurement of hidden force or contact. This work does not introduce a separate Qwen pose estimator. Similarity shortlisting can miss a distant unlabeled movement. Composition is simultaneous body plus detail, with no automatic task sequencing. Rig compatibility and bounded native proposals do not establish correctness of every underlying collision or manipulation path. There is no evidence here of spontaneous practice frequency, sustained skill mastery, transfer to arbitrary objects or independent performance of a full activity. Live cognition and behavior were deliberately left untouched.

## Reproduction and coverage

Run from `providers/room-resident` in a separate checkout. Use the project Python dependencies and run `npm ci --ignore-scripts` first. An enrolled check additionally needs a read-only `PORTRAIT_PACK` path. The tests use temporary worlds. They do not need the live server or live database.

```sh
export PYTHONPATH=.:tests
python3 -m unittest \
  test_motion_contact_transfer test_motion_continuity test_reach_planning test_rigid_contact test_resident_sensorimotor test_procedural_memory test_motion_practice test_motion_practice_enrolled test_direct_articulation \
  test_motion_observer test_observation test_imitation test_motor_net test_motor test_motor_catalog test_motion_catalog_live test_motor_retention \
  test_native_motion_learning test_resident_learning test_resident_nova test_sensenova_manual \
  test_sensenova_android test_resident_dream test_delegation_progress test_delegation_recall \
  test_resident_context_data test_portrait_versions test_resident_experience_history test_resident_reset
node --test tests/{motor-vision,motion,jaw_motion,textiles,textile-scene,wardrobe-textiles,physical-continuity,rigid-groom-contact}.test.mjs
python3 tests/bench_motion_recall.py --count 20000
```

The integrated source at `9f3b2be` passed 193 of 206 focused Python checks and 55 of 56 Node checks. After the posture coverage fix, snapshot audit and pad calibration test, 196 of 209 Python checks passed. The 13 Python skips and one Node skip require additional assets or runtime support. The Linux checkout has no enrolled portrait. During integration, rerunning the initial wider suite's reported failures at `133c6e5` and `efa8ddd` produced identical failing test identities on both trees (38 failures and 61 errors). These included unavailable media tooling, Chromium launch failures and existing wardrobe and phone assertions. An additional full discovery run before incorporating the concurrent `1a51a17` contact changes ran 1,484 tests with the same failing identities and 27 skips. The full Room suite remains red. The subsequent integration was tested with the focused commands above.


To verify a pre-migration copy, run `python3 tests/bench_motion_legacy.py /path/to/room.sqlite` with a consistent snapshot. It opens the source read-only, imports into memory, checks every canonical payload and compares the actual old and new numerical body outputs at 21 phases. It returns aggregate diagnostics without printing names. A regression test also verifies that the input file remains byte-identical.
