# Independent Room controls during physical work

PR [#362](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/362) includes the common implementation at `a6aac04` and the retained wardrobe runtime at its second parent `5440304`. The later attention runtime `c451c3b` already includes `5440304`. Its follow-up `0304d9a` rechecks a screen-free stalled view each second and displays queued capture progress.

## What blocked interaction

* The native process could run outside the Python world lock while the browser still waited on its result. A cold observer sometimes had no accepted scene to paint before the first wait. Synchronous garment fallback could also starve that browser's task queue. See [the native retry profile](NATIVE_OUTER_RETRY.md) for a prior enrolled interval that took 1,104.592 seconds including the endpoint.
* Repeated ownership checks built full world snapshots. Renderer polling transmitted material data even when it only needed invalidation fields. Reconstructing conversation links under the world lock repeated database queries per turn.
* The single activity slot caused a pending contact to exclude a separate Android input. A reply, changed goal or phone acknowledgment could arrive before the original contact receipt. Treating the latest event as evidence for every operation lost the distinction between them.

## Runtime behavior

The resident renderer hands the accepted pose to a separate display before entering long work. The display can respond to changes of camera without advancing the body. Reprojected JPEGs carry the original pose time, body clock and material-pending flag through the local and forwarded transports. Owner controls label the last accepted pose and age. A retained view cannot establish a pick, tactile evidence, fit, new video frame or shutter receipt. A new camera angle can show the same physical state.

The renderer's progress route checks the current session. A lightweight scene version and numerical ownership projection avoid the old full rebuild. Only the simulation parent reports progress. A display repaint cannot keep a dead parent alive. The JavaScript wardrobe path yields between existing units of work, preserving the trial journal. Superseded numerical work must still pass the owner, epoch, action and elapsed-time checks before publication. This change leaves the native integrator, checkpoint format and adaptive policy in place.

The body and handset have separate operation IDs and receipts. A resident input still needs possession, a compatible ongoing movement, a connected bridge and the appropriate current view. The original goal owns late outcomes even after a revision. A recovered input with uncertain delivery waits for reconciliation. It is never automatically sent a second time. Qwen can continue correspondence and revise a goal. SenseNova gets the unresolved operation and selected physical measurements without private chat content. A repeated unchanged observation does not request another motor instruction after a no-op.

## Measurements

| Experiment | Comparison or result |
| --- | --- |
| [Three cold starts per arm](benchmarks/results/observer-control-linux-20261228.json), Chromium 138, 1280×720 WebGL, simulated 1.8 s producer stall | First yaw to decoded RGB median fell from 1,899.81 to 138.85 ms. Matching camera responses during the stall went from 0/9 to 9/9. Both arms use the same publisher. The early handoff pays the child's initial setup time before the stall. |
| [Three concurrent runs](benchmarks/results/room-concurrent-http-linux-20261228.json), each with 24 checked browser wardrobe intervals | Owner chat POST and readback median 4.58 ms. Handset dispatch through acknowledgment median 418.15 ms including action delay. All 9 camera responses decoded during work, median 105.54 ms, maximum 262.41 ms. One body pose per run, zero new contact receipts. The right-hand grasp remained unresolved. |
| [Node wardrobe fallback](benchmarks/results/wardrobe-fallback-linux-20261228.json), 24 intervals per mode | Timer callbacks inside computation went from 0 to 51. The 95th percentile service gap fell from 185.96 to 78.92 ms in JavaScript and 83.43 ms when the native backend declined. All three trajectory hashes matched. Total work stayed near 1.94 s. |
| [Conversation projection](benchmarks/results/turn-projection-linux-20261228.json), SQLite, 2,001 incoming messages, 1,750 linked | 3,007 statements fell to 3. Five-run median fell from 240.396 to 7.336 ms with identical result hashes. |

A [repeat on the combined capture branch](benchmarks/results/room-concurrent-http-integrated-linux-20261228.json) at `5bfca77` returned all nine camera changes during work, median 74.92 ms. Message POST plus readback took 7.54 ms median and simulated handset dispatch through acknowledgment took 414.03 ms. The focused rerun passed 137 JavaScript tests with one enrollment skip and all 22 targeted Python tests.

The concurrent browser runs used a temporary Room service, real authenticated HTTP handlers, a test handset, a synthetic jersey and a separate accepted scene. The phone timing ends at the simulated bridge acknowledgment. It measures neither the Android OS nor an app effect. Chat readback measures persistence and delivery to the thread. Model latency is separate. These figures do not measure enrolled simulation FPS.

## Reproduction and coverage

Run in `providers/room-resident` with normal project dependencies and CHROME pointing to a Chromium executable.

```sh
python3 benchmarks/observer_control.py
python3 benchmarks/room_concurrent_http.py
node benchmarks/wardrobe_fallback.mjs
python3 benchmarks/turn_projection.py
PYTHONPATH=.:tests:android python3 -m unittest test_independent_cognition test_renderer_liveness test_retained_presentation test_resident_nova_feedback
node --test tests/{observer,observer-scene,retained-presentation,physical-scheduling,wardrobe-scheduling}.test.mjs
```

After integration with the capture changes, 405 focused Python checks and four capture tests passed. The subsequent deadline change passed all five stream tests again. With attention changes through `02684a0`, 136 JavaScript tests passed and the optional enrolled presentation case skipped. The retained-runtime application passed its separate 18 camera and notice tests. Additional checks outside those counts exposed existing support-foot and generated-quilt fixture failures on the earlier baseline. Two optional WebRTC checks could not establish ICE in the Linux sandbox on either revision. JPEG delivery is measured separately.

## Activation and verification

At 21:34 UTC the [Mac service](benchmarks/results/room-installed-mac-20261228.json) was unpaused, holding its phone, with a pending fabric grasp. Installed source was a mixture. The server and application matched `a6e296a`, while the brain, resident Nova and observer module matched `b8e1357`. The world and LAN files differed from both. Comparing only the Git branch name would miss that distinction.

For the retained installation, verify installed files against the delta from `8a65266` to `5440304`, then incorporate the later deadline adjustment on top of the attention changes. When upgrading the older byte-image path, verify the imports for `inference_observations.py`, `execution_observations.py` and `observation_transport.py` together. The local fallback in `inference_observations.eye` continues to read the existing service camera. Merge world and LAN hunks against the actual installation. Preserve any later native, capture and attention changes, including the installed renderer progress journal. Do not overlay the whole-host tree onto the durable wardrobe deployment. The integration owner should take a single checkpointed boundary, verify the same action, accepted elapsed time, quilt sequence, body and wardrobe marker, handset ownership and goal revision, and retain pending delivery records. A warm browser scene and new material acceptance require separate observations.

On the Mac, `python3 benchmarks/room_concurrent_live.py` uses the local owner credential, an independent viewer and a read-only database connection. It discards transcript and screen bodies. Match the returned camera pose, inspect accepted timestamps and check for a still-pending physical operation across the run. HTTP 200 alone cannot prove new motion, actual Android input or a resident reply.

An optional `python3 benchmarks/room_pending_receipts.py` report aggregates only records since the current action started. It counts explicit message links, logged model calls and observed Android receipts among the latest 3,000 experience events. An empty count may mean evidence has aged out of a retained window.

For a separate inference probe, pipe `PYTHONPATH=.:tests python3 benchmarks/room_concurrent_question.py` into `python3 benchmarks/run_cognition_probes.py` on the existing inference host. It builds the production prompt with a temporary unresolved grasp and a generic duration comparison. It only queries the already loaded model and never applies the proposal to the saved resident.
