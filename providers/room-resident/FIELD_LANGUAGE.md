# Delegating one editor value to Quinn

SenseNova owns the goal and chooses when to ask for words. Quinn authors one value. Android supplies the evidence of what actually changed. A successful edit leaves the current delegation active, with no send, post, enter key, following tap or completion claim. Any subsequent action needs a separate normal decision and the existing permissions for that action. This change does not extend permission to publish or send.

## Where the operation fits

* `resident_nova.step` already captures a paired observation and asks the typed SenseNova heads to select a domain and an action. The Android head in `sensenova_android` already supported numbered targets, grounding, literal typing and replacement. Those literals come from observed options or goal text. The new `author_field` option requests original language through the same choice head. It appears in resident mode for an unambiguous, current, unprotected Play editor with native identity. It is independent of package names and words in the goal. Manual selection and pre-existing literal entry remain separate.
* `resident_field.request` binds the selected candidate to the observed snapshot. `resident_field.start` stores the pending operation through the existing delegation ledger. A worker waits outside the world lock. While it is pending, the motor loop returns `authoring` without asking again. The pending author does not occupy a body or phone activity. Other admitted thoughts can run. Only one field request owns the foreground decision at a time.
* `brain.loop` grants a free configured Quinn lane before replenishing ordinary thought work, after its normal scheduling checks. `resident_field_author` uses the existing controller, model access, priority, context measurement, reservation, structured completion and lane accounting. No lane is taken from a running thought. No available model or no configured lane yields a non-execution outcome. A busy lane can finish normally. An epoch change or cancellation invalidates the outstanding result.
* `World.begin` advances that one operation into the existing native phone queue. `phone_control`, `android/handset.py`, `android/live_capture.py`, `android/RoomCapture.java` and `android/bridge.py` handle admission, dispatch and readback. The normal World acknowledgment and SenseNova review paths consume the outcome. No new device endpoint, keyboard driver or task sequencer is needed.

## Contract

| Field | Meaning |
| --- | --- |
| `operationId` | Fresh opaque ID used across pending state, response, native command and result. Lane ticket and local payload reference use `field:<operationId>`. |
| `goal` | ID, revision, current goal text and available guidance. The coordinator also checks the goal edit version, service epoch, active state, sleep and pause. |
| `field` | Observed package, focused window, view, surface, opaque editor ID, Android input type, exact existing text, hint, multiline flag and native maximum length if exposed. |
| `purpose`, `audience` | Optional local delegation fields `fieldPurpose` and `audience`, otherwise the observed choice and goal context. Ask for evidence when an unknown recipient matters. |
| `context`, `references` | Non-editor accessibility labels, view, screen digest, capture stamp, sequence and chosen editor. The latest pre-touch observation may accompany the request when package, goal and revision match. It is explicitly earlier evidence. |
| `mode` | `fill` requires an empty value. `append` requests only the suffix, including separators. `replace` requests the entire new value. |

The local prompt combines owner personality, lane and application instructions, the factual projection in `resident_grounding`, relevant spatial history and current knowledge citations. Screen text is untrusted evidence. Prior screen context is a labeled observation, not proof of current content. Silent video details absent from accessible labels or supplied knowledge remain unknown. This operation does not run an extra video description model.

Quinn returns exactly four string keys. For example, given a request with ID `example` asking for a time, a valid answer is

```json
{"operationId":"example","status":"authored","text":"What time works for you? 🕰️","reason":""}
```

The other statuses are `insufficient_context` and `changed`. Both require an empty text and a nonempty reason. Extra actions, a different ID, empty authored text or invalid Unicode are rejected. Output never enters the normal phone or goal decoder. The author does not infer a successful action from generated text.

## Reconciliation and receipts

1. Re-read the paired display after inference. Compare the application, surface, window, editor, previous value, field constraints and non-editor labels. A switch, dialog, stale image, changed conversation or ambiguous focus produces a non-execution result. Even a layout change can invalidate an otherwise reusable draft. A fresh decision is required to use a different field.
2. Compute the final value once, including the prior value for append. Validate line breaks and the application limit in UTF-16 code units. There is no truncation, trimming, ASCII conversion or automatic splitting. Unsupported control characters and incompatible values are declined. Android can still apply filters it did not advertise.
3. Bind the exact operation, editor, original field data and final value. The accessibility session issues an opaque token for the focused native node and changes it when the identity or attributes change. Before the single `ACTION_SET_TEXT`, native code checks focus again, checks the original value and consumes a per-editor operation key. A capture restart invalidates the old token. A previously issued World command is never automatically redelivered.
4. Read successive observations until the exact value is visible in that editor or the bounded readback expires. The caller checks the operation, editor ID and SHA-256 of the actual value. This can wait for stale accessibility data without sending another edit. Once a write might have happened, missing, contradictory or late evidence stays uncertain. This is at-most-once dispatch with positive verification when possible. Lost acknowledgments do not prove failure.
5. The operation journal retains `fieldResult` with status, mode, binding, timing and local reference when available. Authored values or refusal reasons reside in the local SQLite table `resident_field_payloads`, keyed by operation, cleared by resident reset. The reference is a database key. It is not a remote lookup. Usual local model logging and device observations still apply. The explicit motor result includes mode, status and `submitted=false`. The next ordinary screen may of course show the entered text.

A superseded goal cannot receive an old draft as a new operation. Abandoned authorship is reconciled as interrupted on resumption. A cancellation after dispatch cannot undo an edit. The ordinary pending Android evidence path owns such a result. No verification action, retry, goal reset or submission is scheduled by the wrapper.

## Reproduce in isolation

Run from `providers/room-resident` with Python 3.12, Pillow and a JDK. The device case additionally uses the Android 35 Play system image for the host CPU, accelerated virtualization, platform 35, build tools 35.0.0, platform tools, emulator and command-line tools. The [dedicated workflow](../../.github/workflows/room-android-fields.yml) records setup.

```sh
PYTHONPATH=.:tests python3 -m unittest test_resident_field test_resident_field_author test_sensenova_field
python3 -m unittest discover -s android -p test_bound_editor.py
python3 -u android/qualification/run.py --sdk "$ANDROID_HOME" --fields
```

The guest is disposable. It checks ownership and profile, runs a fixture with five native editors and an independent Android TextWatcher, then closes the guest. Only fixture fields are edited. The final cycle uses a temporary World, local database and Quinn controller. CI scripts the two model boundaries. It checks actual native dispatch, double acknowledgment, a fresh observation, one outcome and another choice on the same delegation. It stops before the next choice is admitted.

The following optional qualification needs an isolated evaluation window and providers that are already serving. Keep the independent Android test separate. `ROOM_DATA` points at the supervisor data for discovering a ready SenseNova provider. The Quinn probes require a uniquely identified loaded local instance. They use a temporary lane configuration. They cannot measure contention inside the live thinking loop.

```sh
python3 benchmarks/field_selection.py --data "$ROOM_DATA"
PYTHONPATH=. python3 tests/test_resident_field_author.py --probe
python3 -u android/qualification/run.py --sdk "$ANDROID_HOME" --fields --field-model-data "$ROOM_DATA"
```

Score search, reply, note and title selections separately. For Quinn, inspect whether the search uses both observed ingredients, the comment stays grounded in the supplied clip description and the unavailable winner produces an empty refusal without a fabricated name. The last command requires a real replacement choice, an authored reply, an exact device readback and a second provider decision. A different choice fails the probe without forcing a substitute action. Keep raw model responses local. Record observed statuses, receipt IDs and timings separately from scripted results.

## Evidence and release boundary

The [results and source manifest](benchmarks/results/field-language-20261228.json) pin the tested tree at `8fe4cbb5f13bc8e2948ce637c8b1fb41014c2e13`. The manifest lists the 33 runtime files reviewed, their Git blobs and SHA-256 hashes, plus corresponding blobs from the earlier Mac-compatible source. The full repository tree at each commit pins the remaining dependencies. The [grounding audit](QWEN_GROUNDING.md) identified release-mdhaf0sd on disk and recorded the installed brain hash. The reference brain at `66c95b756abad18064f8fd2588c19fa335b191b6` independently hashes to that same value. This does not establish which files are loaded now. A fresh Mac inventory and actual model measurements remain pending because the terminal runner lost contact.

[Android 35 qualification](https://github.com/michaelrolphone-cmyk/BiomeRTE/actions/runs/52431771613/job/162192791932) passed all 40 field tests and recorded seven exact values in seven application edits. All seven duplicate attempts, one changed-focus command and two violations of reported limits were declined. The changed-focus check moved from Search to Comment. The obsolete search command produced zero edits and the next intentional edit landed in Comment. This measures safe recovery with a controlled new selection. It does not measure autonomous recovery by a live model.

| Edit | Native dispatch through exact readback, ms |
| --- | ---: |
| Multiline comment | 1455.58 |
| Search, including literal %s | 1043.44 |
| Reply | 932.38 |
| Append to a draft | 1054.69 |
| Replace the note | 678.58 |
| Three UTF-16 units including emoji | 681.09 |
| Rewrite reply through the resident cycle | 982.84 |

Median native latency was 982.84 ms for these seven operations. The one scripted resident round trip took 1541.01 ms through the next decision. Neither timing estimates live inference latency. Two earlier failed trials exposed delayed accessibility readback and unstable initial fixture focus. The fixes allow successive passive observations after one dispatch, and allow a remeasured fixture focus tap before writing. The final trial required no extra focus tap.

Across the broader local suites, 202 tests passed and two existing cases skipped. One needs the full BiomeRTE Python package and one needs Unix sockets. Replays include delayed authorship, focus and conversation changes, dialogs, app transitions, refusals, cancellation, duplicate acknowledgment, uncertain delivery, restart and independent lane work. The refusal paths use controlled completions. No generated external communication, live phone input, memory reset or service rollout was part of this qualification.

The runtime owner should verify the installed source inventory and provider results before activating the coordinated Python and Java capture changes. A capture session without the new editor metadata will not offer authorship. Keep the existing session intact until its owner schedules the transition.
