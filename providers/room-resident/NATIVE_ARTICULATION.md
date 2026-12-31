# Native articulation, sensing and learned motion

## Physical control
The existing enrolled Portrait/Silk rig exposes all 27 authored control groups (81 signed native offset axes) and, when the lip rig is enrolled, 54 independent native facial controls. The SenseNova connector uses its supported continuous bounding-box center as an actual coordinate on the registered control domain beside the actual first-person eye and measured body/face geometry. A model may choose any combination of axes, not a finite menu of poses. Other joint offsets are retained. Custom direct moves occur in the present supported posture; they do not insert a trip to the mirror, stand up, or put down the phone. The same typed action is available to local linguistic reasoning. Existing named movement demonstrations and the viewer controls remain separate.

The renderer reconstructs native IK and runs the actual joint, tissue, hand, garment and hair solvers. Direct offsets and fitted body targets enter before the actual native solver. Relative movement is smooth; native elbow/knee limits and actual floor/soft support capsule measurements constrain motion. Constraint projection uses actual influencing branches rather than discarding all otherwise free joints when one branch intersects a support. A held handset follows its solved hand in its established grip frame; the continuous quilt uses its already implemented physical pad/cloth feedback. Existing learned pose models are not replaced. A requested numerical coordinate is not proof a physical goal happened.

## Senses
One authenticated source renderer supplies:
- Actual unique skeletal nodes' world position/orientation and local quaternion, local pelvis position, native offset values and numerical remaining range. A control range is not assurance of collision-free motion.
- All actual evaluated facial control channels and up to the 468 authored landmarks on the currently visible enrolled face, not its hidden replacement mesh.
- Actual native palm/digit probe centers and radii, nearest triangles and normals on deformed visible body/hair/garments, proximity/overlap/uncertainty. The 58 probes are physically measured, not invented finger bones. See BODY_TACTILE.md.
- Nearest actual authored room component collision volumes and floor/soft support capsule clearance, plus native solver cloth contact counts, observed held material, and native deformable tissue/dermis strain/response coefficients.
- Actual geometry after applying the controls, measured constraints, and continuous fitted-skeleton residuals; no arbitrary pose-error threshold decides a task outcome.

This is not a full-body dynamics, internal volumetric muscle/fat, pressure, pain, joint torque, or closed-volume self-collision solver. The private enrolled model has real tissue anchors (8,029 in the qualified rig), skin/dermis response, authored skeletal/tissue-response joints, native fingers, elastic morph response, hair dynamics and cloth contact. It does not supply independent physiological muscle contraction, separate measured fat-layer pressure or force. Capsule/collider and nearest-triangle probe overlap are *geometric* contact estimates. Connected arm anatomy and covered surfaces can be ambiguous. A hand can still geometrically interpenetrate an unsupported receiver; that observation is reported rather than claiming a force law or automatically correcting all possible contacts.

SenseNova and local reasoning receive a compact geometry/range/clearance projection in explicit mm, centidegree, and quaternion scale units; full unrounded rendered measurements remain in the native evidence and per-operation receipts. The model selects a real action or none. No mandatory practice, grooming, attention target, or task-specific motion is inserted.

## Learning and recovery
Authentic active-motion samples (including constrained and failed attempts) and actual terminal receipts are independently and losslessly compressed in SQLite. Elapsed wall time is not completion evidence. Restart reconciles interrupted direct/learned motion with the most recent actual observed frame and preserves its ID, rather than fast-forwarding an offline animation. Active policy feedback is archived at each real renderer sample; ordinary state checkpoints avoid rewriting the entire learned-model catalog on every sample.

An explicitly selected cognitive review can label real operation references with review_experience.learnMotion. Fitted models are weights, not scripts or recorded frame arrays. Independent direct offset/face and 71-value skeleton models use the existing native regressor with training-only sensory relevance and held-out validation. Sensor-conditioned models win only on actual evidence; when a phase-only model fits better, say so. The current native regressor has eight fitted sensory feedback inputs; complete measured state is available when deciding the relevant inputs. Previous weights/provenance remain available. A freely chosen learned_motion operation evaluates weights on current measured state, reports its evidence domain and actual physical results, and never treats mere actuation or a body shape fit as successful pickup, brushing, or other goal. Failed/unverified contacts are not automatically positive examples. Observation/learning never schedules practice.

The actual appearance endpoint is renderer-only. Standard gzip content coding carries the full measured sensor packet over the existing renderer JSON resource envelope; uncompressed fallback is supported and no joint/probe count is clipped to the former appearance-only 64 KiB limit. Owner observer pages do not duplicate the authoritative measuring stream.

## Verification
Source-level fixtures exercise the actual enrolled neutral clothed rig and authenticated loopback renderer HTTP endpoint, with no paid inference or live user operation:
```
PORTRAIT_PACK=/path/to/enrolled/portrait.gz PYTHONPATH=$PWD:$PWD/tests \
    python3 -B -m unittest -v test_direct_articulation test_native_motion_learning
PORTRAIT_PACK=/path/to/enrolled/portrait.gz node --test tests/body-tactile.test.mjs tests/room-fabric.test.mjs
node_modules/.bin/esbuild web/app.js --bundle --format=esm --outfile=/tmp/room-articulation.js
```
Existing five legacy Silk style test failures were independently reproduced on untouched af35aedd. New neutral fixture qualifications do not prove an actual paid SenseNova model chooses useful self-touch/scratching or arbitrary gymnastics. That requires a voluntarily chosen real model trial and observed results. Direct controls expose all authored offset degrees; they do not invent a separate missing force/torque system or claim arbitrary self-contact solved by an inverse-control routine.
