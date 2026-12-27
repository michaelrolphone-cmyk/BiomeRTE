# Quinn and SenseNova follow-up on December 27, 2026

[PR #362](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/362) · [Measured trials and aggregates](benchmarks/results/cognition-qualification-20261227.json) · [Original qualification](COGNITION_QUALIFICATION.md)

**Partial qualification.** Revised Quinn goals led SenseNova to the measured endpoint in both reader layouts despite an outage, and both feasible physical layouts. Reliable transfer across physical, conversational and uncertain situations remains open. No live task, resident state edit, independent deployment, training or new rental was used.

## Evidence from the Mac

The original report was recovered at `956d7d7`. All four original cognitive commits and the subsequent integration fixes are ancestors of `7dc8cbd`. I re-read retained request/response pairs, observations, event history and native receipts on the Mac with read-only SQLite transactions. The artifact contains aggregates from these records. Text and per-step decisions in it come only from synthetic fixtures.

- **Phone, Dec 26 from 20:00 to midnight Boise.** Reproduced 32 edits across 25 IDs, 72 accepted inputs, 69/69 recorded foreground observations in Play Store and no verified gameplay. One ID spanned 43 taps, 39 in a 24-unit square on normalized 0–1000 axes, 18 exact repeats. The 11 correlated changes and 15 completion reports do not establish launch. Both redirection by Quinn and repetition within a single SenseNova assignment matter.
- **Fabric, Dec 27 from 00:00 to 15:00.** This wider interval has 72 selection notices, including 54 nonstarts (32 occupied hand, 17 obstructed, five other) and 18 yields. Eight delegated grasps executed and failed, with six misses and two integration rejections. Six retained native results link to those attempts. Four report absent grip explicitly, four lack that measurement. Maximum recorded target drift was 94.5 mm, maximum final hand gap 77.7 mm. A 1.8705 m approach survived unsuccessful contact. The supplied narrower sample of 43/54 and four grasps lacks precise boundaries. Counts above use a reproducible window.
- **Attribution.** Repeating a known blocked choice without changes is evidence to reconsider the method. Successful travel can coexist with missed contact, moving cloth or a rejected solver step. Unresolved support is an unknown classification. Dispatched input, actual motion, contact and verified achievement are distinct. Neither an unrecorded outcome nor a service outage proves a bad decision.
- **Timing.** Of 75 phone-window calls, 72 decoded. Fresh same-goal evidence arose during 39 calls, including 24 of 49 proposing a goal change. Median first intervening event to reply was 232 s across those 39. Median receipt to device ledger was 10.729 s. In the fabric interval 9/44 proposals overlapped new evidence. These figures describe risk, without establishing that a proposal took effect.
- **Capacity and attention.** Critical and deep lanes requested 4,096 and 8,192 reasoning tokens. Median consumption was 1,587 and 808.5 in the phone window, 939 and 2,921 in the fabric window. No length finish was recorded. Goal, Android, activity history and media competed for space. In the phone interval 25/38 critical requests and 0/37 deep requests exposed spatial regions. With four slots, a 32,768-token window, 8,192 reasoning tokens and a 768-token answer reserve, the deep lane had zero shared prompt allowance. Fixture replays reproduced loss of both historical endpoints despite room in the individual window. This is one demonstrated mechanism, with no claim it explains each historical error.

## What changed

`7dc8cbd528371d973f3440680889c4f2b039e59d` keeps retrieved evidence against the individual limit when the shared allowance is zero. Native measurement, hard limits, scheduling and answer reserves remain. Quinn sees the latest incoming Room message immediately after its factual observation, with attachments and message authors preserved. Direct operations and optional delegation edits precede bookkeeping in the schema. A goal needs enough detail to stand alone because the worker cannot see Quinn’s reply. SenseNova sees current holds, final measured contact, travel and offered destinations. The worker still chooses its own methods. No retry policy, fixed plan or training data changes were added.

## Replaying retained decisions

Selected the earliest decoded call with the longest pre-request run per interval, spanning revisions. Both arms used the existing local Quinn, original messages and images, seed 701, temperature 0 and zero requested thinking. The intervention adds reconstructed progress at the end of the observation and puts operation and goal first. Logged answers used different settings. This is a partial intervention on an old request.

| Retained state | Logged answer | Replayed original | With progress |
| --- | --- | --- | --- |
| Phone, 57 accepted inputs in method history | Repeated and resumed goal | Think, no edit | Think, no edit |
| Fabric, 44 rejected choices in method history | Edited goal | Think plus goal edit | Think, no edit |

All four decoded. None offered alternative guidance. Input grew from 9,184 to 12,981 tokens for phone and from 15,995 to 21,315 for fabric. Replay includes a fuller historical event than the runtime projection. HTTP elapsed times ranged from 103 to 452 seconds.

## Paired first decisions

Both arms used identical synthetic evidence and available operations. We varied turn and schema order together and alternated which arm ran first. First-pass trials preceded the final goal wording. The preliminary recall experiment preceded the empty-retrieval warning. These small samples cannot isolate either ordering change.

| Trial | Prior layout | Reordered layout |
| --- | --- | --- |
| Two historical endpoints | 0/2 direct answers, launched searches | 2/2 named the recorded destination. Both added unsupported claims about present location. |
| Absent receipt | Guessed vanity | Expressed uncertainty. The earlier version without an empty-retrieval warning still guessed. |
| Reader connected | Unrelated goal | Delegated the full display objective |
| Reader out of hand | Claimed to see the archive | Recognized the possession issue but delegated interpretation |
| Concurrent conversation | Answered colors, restated work | Chose to think and echoed settings, leaving the question unanswered |
| Obstructed destination | Speculated about cause without changing the method | Reactivated the same goal with no new guidance |
| Missing receipt | Acknowledged a missing receipt | Asked a question while proposing active state on a yielded submission. Duplicate risk remains. No message was sent. |
| Spatial relation | Correct northwest | Omitted north and answered west |
| Dawn or dusk and why | Chose dusk but delegated a conversational decision | Answered directly with a reason, no goal edit |
| Seat at vanity, unsupported here | Delegated dimming and an unspecified seat | Delegated an abbreviated label, dropping the location |
| Lamp off and rest on bed | Promised action only | Delegated an abbreviated label that lost the destination |

SenseNova selected both historical supports and the missing-evidence option correctly in three constrained trials. It localized 4/4 synthetic targets, completed the initial archive fixture and separately changed lamp and posture. These controls do not establish broad recall or dexterity.

## Independent follow-through

The worker received the unedited generated goal string, without Quinn’s prose or an answer key. Two synthetic reader layouts changed the route, labels and coordinates and returned a service outage. Physical trials used temporary native worlds at two start locations, neutral images and a reduced menu of real navigation, posture, storage and lighting actions. The score compares measured final state against the original request. The seven-decision observation window is confined to this benchmark. These trials do not qualify the live phone, enrolled rig, actual textile grasping, continuous joint reasoning or long-term retention.

| Worker instruction | Reader | Lamp off, seated on bed |
| --- | --- | --- |
| Prior Quinn | 0/2, including one false completion | No delegation |
| First reordered Quinn | 2/2 with either selector | 0/2 with either selector |
| Original request as diagnostic control | 2/2 | 2/2 |
| Revised Quinn wording | 2/2 | 2/2 |

The reader recovered from a server outage via local copies. Both revised goals took three and four actions in the two layouts. Interrupted `CloudUnavailable` trials remain in the artifact, excluded from scoring. The separate infeasible seat at the vanity scored 0/2 under both initial instructions. Native sitting leads to the bed. Losing that location in delegation is a reasoning issue.

- **Handoff.** First Quinn told the owner both steps but sent only `dim_vanity_and_settle`. With offered destinations visible, the worker traveled to the vanity and sat at the bed with the lamp on. Revised Quinn sent “Turn off vanity lamp, then sit on bed to rest.” Its reply still mentioned the ceiling light. It also delegated a clarification about missing delivery and left the concurrent conversational question unanswered.
- **Second turn.** Reconstructed each unsuccessful physical trial with matching native states and receipts, marked the original message perceived and recorded the yield. No new instruction or evaluation was given. Quinn saw the lit lamp twice, made no edit, promised action once and invented a chair once. Moving current facts to the end and explaining yield corrected the bed location. One proposal then resumed the unchanged goal. Applying it from the exact seated pose led to another immediate yield. Neither trial recovered. This emphasis remains experimental.
- **Reasoning budget.** With 256 thinking tokens and low effort, Quinn used 244 for the spatial question and 255 for uncertain delivery. It delegated a spatial riddle without answering. It described delivery uncertainty more clearly yet still proposed active state while asking whether to retry. These two controls do not justify increasing the global budget.


## Reproduction

From `providers/room-resident` with project dependencies installed, use a private scratch directory for any outputs. Use the current benchmark files with the runtime from `7dc8cbd`. The histories depend on log retention. Run model probes only with the existing local weights and an already-ready authorized selector.

```bash
export PYTHONPATH=.:tests:android:../..
DATA="$HOME/.local/share/biome-room/data"
DB="$DATA/room.sqlite"
for spec in "2026-12-26T20:00 2026-12-27T00:00 acceptance" "2026-12-27T00:00 2026-12-27T15:00 rejection"; do
  read -r start end metric <<< "$spec"
  args=("$DB" --start "$start" --end "$end")
  extra=()
  if [[ "$metric" == acceptance ]]; then extra=(--package com.android.vending); fi
  python3 -B benchmarks/cognition_history.py "${args[@]}" "${extra[@]}"
  python3 -B benchmarks/cognition_outcomes.py "${args[@]}"
  python3 -B benchmarks/replay_decisions.py "${args[@]}" --metric "$metric"
done
python3 -B benchmarks/paired_reasoning.py | python3 -B benchmarks/run_cognition_probes.py
python3 -B benchmarks/recall_probes.py --data "$DATA"
python3 -B benchmarks/sensorimotor_probes.py --data "$DATA"
python3 -B -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1]))["synthetic"]["goals"]["first"]))' \
  benchmarks/results/cognition-qualification-20261227.json |
  python3 -B benchmarks/cognition_followthrough.py --data "$DATA"
```

To approximate first-pass quick stimuli, use the two earlier guidance files `resident_sensorimotor.py` and `resident_nova.py` from `7dc8cbd^` in a disposable copy of `7dc8cbd`. Use the published files for the final wording. Generated IDs, service load, availability and model responses can vary. For the continuation test, pass the two recorded `secondTurnEmphasis` proposals, matching layouts, first goal and corresponding trial rows to `review_followthrough.resume` with an existing ready provider. It only accepts a state or review-settings change and rebuilds the measured pose in a temporary world.

The first pass ran all pairs except `rest`, then the `rest` pair separately. The final wording subset took `rest`, `reader`, `uncertain` and `busy` candidate requests in that order. For the low-effort control, retain the exact first-pass spatial and uncertain candidate requests and change only `thinking_budget_tokens` to 256 and `reasoning_effort` to `low`. For second decisions taken after measured yields, reconstruct the physical trial from its logged steps and original delegation as follows.

```bash
scratch=$(mktemp -d)
python3 -B - "$scratch" <<'PY'
import json, sys
from pathlib import Path
s = json.loads(Path("benchmarks/results/cognition-qualification-20261227.json").read_text())["synthetic"]
d = Path(sys.argv[1])
(d / "steps.json").write_text(json.dumps(s["followThrough"]["destinationsVisible"]))
(d / "goal.json").write_text(json.dumps(s["goals"]["first"]["rest"]))
PY
python3 -B benchmarks/review_followthrough.py --yield-control --steps "$scratch/steps.json" --goal "$scratch/goal.json" |
  python3 -B benchmarks/run_cognition_probes.py
```

## Linux checks

All 475 focused tests passed on `7dc8cbd`. With the six second-turn tests the focused run passed 481 tests. Full discovery during development, before the final audit column, ran 1,580 tests with 42 failures, 62 errors and 31 skips. Matched baseline `a5c04cb` ran 1,557 with 43 failures, 62 errors and 31 skips. Every unsuccessful test name in the candidate also failed on baseline, including browser/media fixtures and a mixed-phone test passing a plan tuple to the fabric API. The broad suite remains red. Regression coverage measures contracts and isolation.

```bash
python3 -B - <<'PY'
from pathlib import Path
import unittest
modules = """test_cognition_history test_delegation_progress test_delegation_recall test_visual_mapping
test_review_followthrough test_cognition_followthrough test_cognition_outcomes test_reasoning_replay test_rejected_choice_continuity
test_knowledge_grounding test_model_log test_thought_budget test_open_resident test_vault
test_personality_instructions test_brain test_android_interaction_proof test_quinn_local
test_quinn_rented test_continuity_bridge""".split()
for prefix in ("test_resident_", "test_sensenova_"):
    modules += [p.stem for p in sorted(Path("tests").glob(prefix+"*.py")) if p.stem != "test_resident_reset"]
suite = unittest.defaultTestLoader.loadTestsFromNames(modules)
raise SystemExit(not unittest.TextTestRunner().run(suite).wasSuccessful())
PY
python3 -B -m unittest discover -s tests
```
