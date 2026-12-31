# Learning movement from observation and touch

See [procedural motion qualification](MOTION_QUALIFICATION.md) for the current implementation, migration behavior, measured results and limits on PR #362. This earlier design describes the starting system and evaluation goals.

## Starting system

Apple Vision supplies visual landmarks for body, face and hands. Keep it. The observer retargets visible movement, aligns demonstrations of different timing, and fits a compact phase-conditioned radial-basis model. This is a set of weights, not just recorded frames. A source signature in the existing collection hashes cleaned UI caption text: a signature is neither a verified distinct video nor a different performer. The expression-only neutral body is a compatibility placeholder, **not** an observed motion of the torso.

There are eight feedback features in the old fitter. Video fitting supplies zeros in those eight slots. Even perfect imitation of positions in a video gives no evidence of grip force, hidden contact, object mass or the coordinates of occluded joints. Native body practice feeds stance drift, root pose and optional image disagreement back to the old motion network; this is not finger/object touch. Old body progress follows a wall clock. Face/hand practice can adjust detail tracks. The validators check interpolation quality and fidelity, but adjacent held-out video frames do not establish that a movement succeeds under contact.

Older rigid-object grasping in `grasp.py::_learn` tests a pressure command and increases it until its simulated slip probe passes; once the saved command is already sufficient, it does not explore a lighter one. Its Coulomb-model capacity in newtons is **modeled available traction**, not an achieved normal force, a pressure at the skin or a measured tactile goal. Keep these sources distinguishable.

## Faculties, not a behavioral script

1. **Watch:** opportunistically derive a proposal. Store motion identity, source provenance, timestamps, rig/coordinate convention, visible channels, uncertainty, and the demonstrator-to-resident mapping. Do not require a practice action, wake the brain, or decide what Sophia should do because of an observation. Keep distinct hypotheses if footage admits multiple motions; an OCR tag is evidence, not an instruction or ground truth.
2. **Act by choice:** when Sophia, or someone giving her a goal, chooses a motion, fetch that prior by stable ID. A novel SenseNova attempt is equally valid and need not have a prior video. Use generic articulated controls and the current rig's real joint limits. Actual control values and the physical response are different records.
3. **Name the episode:** allow a resident-authored label or an assistant-assisted label on an identified episode, with author, time and source. A label does not imply successful outcome. Multiple labels can refer to one episode, and different variants can share a display name; do not merge tensor histories on a name alone.
4. **Refine:** when selected, train/evaluate against native evidence. Keep observations, attempted commands, verified physical effects, task judgments and accepted model revisions separate. New evidence can update a prediction of how physics responds even when the task failed. It does not turn a failure into a target trajectory. A skill can stay provisional indefinitely without being evicted or triggering an automatic rehearsal.

## Transition contract

Align previous observation, applied command, and next observation on the same monotonic physics tick and operation/episode ID. Store capture time and readout latency explicitly. Use stable signed axis and surface IDs, units, reference frame and rig/solver/schema version. Preserve the commanded controls, clamping/contact constraints, local achieved orientations, and achieved global landmark positions. For native face channels distinguish requested blendshape weights, measured deformation, and an actually visible expression.

For each relevant body/object or body/body contact pair, distinguish **unobserved**, **measured no contact**, **contact**, and **uncertain**. Record opposing pad positions, closest surface point, signed clearance if available (or unsigned distance, labeled), surface normal, relative pose and orientation, and temporal changes. A geometric near miss is not load-bearing contact. Report the sensor coverage: sampling hand probes does not prove that the rest of the body is out of contact. Account for surface/material motion: relative tangential velocity/slip requires time-aligned contact points on both bodies or cloth, not wrist movement in the room. Pressure needs actual force and contact area; impulse divided by physics timestep can estimate average normal force if the solver exposes it with units. Never convert a gap, bool, commanded angle, friction limit or overlap to measured newtons. Where unavailable, record unknown with a provenance tag. An excessive command, excessive deformation, and excessive measured force are different claims.

Use sparse channels, validity masks, and confidence/covariance. Absence is not zero; video-only data cannot label a touch channel. The measured goal/outcome belongs to the **subsequent** observation; avoid leaking a verdict into features from before the decision. Evidence should be durably linked to skill versions without copying private media or transcript contents.

## Compact initial policy on the M2

Keep the legacy weights, rig binding and decoder unchanged as a nominal kinematic prior. Start a new, zero-initialized correction head per skill/rig version. With no qualifying correction it must reproduce the old output, including detail channels. Compose rotational corrections in a joint's local rotation tangent space (then compose/normalize), not by blindly adding quaternion components. Limit output through the same native joint/physics interface regardless of model. Keep feedback-driven phase advancement separate from wall time: elapsed time on its own cannot establish that a contact transition has occurred.

Start with a regularized linear/local radial-basis head on sparse proprioception, relative motion and synchronous touch, including interaction with phase and short causal history; allow contacts/objects to repeat without assuming a fixed-length ordered list. This is cheap, inspectable, and compatible with what already works. Estimate the effects of a change in controls from varied self-chosen trials using a forward model of next state conditioned on state and applied action. For exploration/refinement use the chosen goal/outcome to score candidate corrections; alternatively fit to corrected demonstrations when those targets genuinely exist. For task-conditioned inference, differentiating between *reach*, *rest*, *release* or a new unlabeled goal cannot be inferred from identical input geometry alone; supply the actual goal or selected skill, not an object-to-action table.

The key tradeoff: maximizing successful holds alone cannot distinguish an adequate grip from a needlessly strong one. Real evidence that a lower-effort command achieves the same supported hold through perturbations, or demonstrably lower deformation without extra slips, supplies the missing comparison. Treat expected task success and effort as separate results, not a fixed global mandate to minimize force. Do not claim a physical quantity the simulator cannot distinguish. Do not extrapolate out of range when the observations do not identify a correction; uncertainty is an output.

A probabilistic motion primitive can preserve distinct and variable pose paths if demonstrators differ; it does not create tactile knowledge. A compact recurrent/shared model is an option if held-out trials show that the short history cannot distinguish states. A large diffusion or reinforcement-learning job is not the first experiment with zero verified native practice for observed skills. Use CPU batch fitting initially; neither budget nor a rental is needed for this qualification. Expensive training is a decision after live evidence, not a prerequisite.

## Storage and rollout

Before the December 27 integration, the entry-cap fix was separate from storage activation. `motor_catalog.py` is an additive SQLite store primitive: immutable revisions and parent links, deduplicated float weight blobs, content-verified reads, compare-and-swap writes, metadata paging and exact legacy import/export. The current branch connects this store to the world lifecycle. The live database remains on its prior implementation until an authorized rollout.

A safe switch requires: build catalog in the same transaction as current state, check legacy names and all payloads exactly, compare old/new outputs at representative phases and sensors, then select the new reader/writer atomically. Do not drop the old representation as proof of migration. Keep a verified explicit rollback/export path; protect the latest model and lineage if selected memory categories are reset. Replace the hot world-save JSON dump of all model weights, the observation worker's full-book copy, and all-model UI/prompt expansion. Use targeted metadata selection by kind/duration/label and geometric motion descriptors, reliable similarity lookup that can retrieve unlabeled matches, and a paged browse/search UI. Query/active-cache budgets may bound one interaction without removing knowledge or hiding later pages. Keep older weights, rejected candidates and evidence distinct.

For native integration, a candidate operation's evidence must flow through the normal learned-model execution path: measured episode → fit candidate → voluntary recall on another occasion → actual renderer sees new controls → next actual contact/pose and task result are collected. Numeric fit quality by itself is not that proof.

## Acceptance and falsification

* Existing models including unpracticed ones survive crossing former limits, process restart, undo/rollback, and selected cognitive memory reset. Only the explicitly targeted skill changes. New source IDs/label aliases are not silently cut off. Empty/null channels round-trip, and numbers retain their units.
* Demonstration without native practice remains marked as such. Watching an image, providing a label or importing a catalog must not start practice. Never replace unobserved anatomy with neutral labels while scoring.
* A fork with no learned corrections reproduces old outputs. Test native signed joint rotations, all supported face/hand channels, actual room positions, and contact quality against time-aligned measurements when the same prior is voluntarily recalled.
* Hold out entire episodes with different contact starting positions, object sizes/friction, or a new viewing angle. Compare success and measured tracking error to the unchanged prior. Include a paired disabled-touch condition and shuffled/delayed-touch controls, identical initial conditions and action budget. A credible benefit disappears when touch is scrambled; a simulator using the privileged target state or a hardcoded brush route fails the test.
* Compare inadequate grip, excessive effort, and equally stable lower effort; hold load/disturbance comparable; distinguish unobservable force. Apply also to e.g. face contact, cloth and noncontact expression without embedding any of those tasks as routines.
* On the real rig, report deadline misses and CPU/frame costs separately from model fit cost. For scale, distinguish metadata-only benchmarking and repeated weights from the storage required for genuinely unique models and revision history.

## Reproducible source-only checks

Run from `providers/room-resident` with its test environment:
```sh
python3 -m unittest discover -s tests -p 'test_motor_retention.py'
python3 -m unittest discover -s tests -p 'test_motor_catalog.py'
python3 tests/bench_motor_catalog.py --count 20000
python3 tests/bench_sensory_conditioning.py
```
The last script uses real `motor_net` fitting and a deliberately simple, synthetic, single-axis plant under two external loads. It is an ablation of the information needed to learn a feedback correction, **not an avatar grasp trial**. Catalog tests use temporary databases only.

## Primary research informing the design

- [Calandra et al., More Than a Feeling](https://arxiv.org/abs/1805.11085): an action-conditioned predictor of grasp outcomes can compare corrections from vision and touch, including the tradeoff between successful holds and applied force. The reported hardware results do not establish the Room's capabilities.
- [Johannink et al., Residual Reinforcement Learning for Robot Control](https://arxiv.org/abs/1812.03201): evidence for decomposing nominal control from a learned correction. Here the nominal reference is the resident's learned visual prior, not a hand-programmed task routine.
- [Paraschos et al., Probabilistic Movement Primitives](https://papers.neurips.cc/paper_files/paper/2013/file/e53a0a2978c28872a4505bdb51db06dc-Paper.pdf): represents variation across demonstrations rather than learning one average trajectory for mutually different actions.
