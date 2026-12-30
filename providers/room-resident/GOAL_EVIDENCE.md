# Decision evidence and goal attribution

December 29, 2026, Boise. PR #362. The model-facing view and delegation logic changed in `76f8cdc08688cb348f4703c1bd1beb03616c5fe6`. The measurements below distinguish four things that previously looked similar in the decision context.

| Record | What it establishes | What remains open |
| --- | --- | --- |
| Human input, resident message or display fingerprint | The words, speaker and display region when independently matched | Whether a statement about an event is true |
| Intention, milestone, expected effect, hypothesis or prior assessment | A purpose, dependency or interpretation | Whether execution occurred |
| Model decision or yield | A proposed action, choice or report | Whether the runtime dispatched or completed it |
| Operation and correlated observation | Delivery status and the particular change measured, if any | Whether the result satisfies the actual goal |

## Retained incident

A read-only query of the Mac Room SQLite ledger found 166 retained model calls, IDs 6687–6852, at the time of the query. The earlier 6655–6686 bodies were outside this window. I grouped the actual saved decision requests and parsed response operation types. The recovered portion of the output includes these eight Room Chat groups between 6708 and 6807. Each has a yielded goal and one image part. The original query counted image parts and does not independently identify their camera.

| Room foreground | Delegate | Think | Room message | No parsed operation | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| Critical | 31 | 5 | 2 | 9 | 47 |
| Deep | 33 | 0 | 0 | 8 | 41 |

Those 64 delegation proposals are separate from the 64 rejected control selections in the incident report. Equal counts do not identify the same events. The two message proposals are calls 6760 and 6763. In the later foreground group for `com.zhiliaoapp.musically`, ten critical delegation proposals in 6801–6844 include the native prediction field. The field establishes transport provenance only. The recovered runner output is `room362-c3-recovery3`, stdout SHA-256 `ff738769daa4be31d975a02744585c9f291d6fa5aa6f118e06927b093603fcc8`. Its bounded excerpt ends partway through a later group.

The same job's recovered sample for call 6760 at 12:41 Boise provides a useful counterexample. The request used system and user roles, had three fingerprint matches, zero accessible nodes, no explicitly quoted prior resident speech and no target package. The proposed Room message still treated unrelated visual activity as present. The leading 16 hex characters of the request digest are `fe552b49ec1d968f`. Removing earlier text alone cannot address that case. Call 6731 paired the Room foreground with an explicit different desired package. That distinction can be made mechanically before the model reasons. These two samples come from the saved stdout readback `room362-c3-signals8` with SHA-256 `0632a436aace43da37baab9e35a1a62e89f36797dcfc4353c30f35ca4bf3452c`.

## Why changing the speaker label was insufficient

A sentence can reach Quinn through recent speech, an image of the speech, or a retrieved interpretation of an earlier decision. Repeating the first source in a second field does not create another witness. A different defect let a receipt follow a recycled milestone identifier into a later plan. A truthful record of a tap can then support the wrong conclusion about a new objective.

I inspected the [upstream Qwen general thinking guidance](https://huggingface.co/Qwen/Qwen3.5-9B#best-practices), the [Huihui chat template](https://huggingface.co/huihui-ai/Huihui-Qwen3.5-9B-abliterated/blob/main/chat_template.jinja), and [SenseNova's typed prediction heads](https://huggingface.co/sensenova/SenseNova-Decision-4B/blob/main/README.md). The published template places multimodal parts in sequence and locates the last user query when handling previous assistant reasoning. This makes the provenance and order of the actual user turn and the evidence inside the observation important. SenseNova selects from available choices or locates a region in one forward pass. It receives a concrete objective and evidence relevant to choosing its own method.

In this checkout, `brain.resident_payload` attaches the handset pixels, `resident_prompt.prepare` selects and measures the snapshot, and `brain.resident_wire` emits the editable system instruction, correspondence and compact observation. Fresh input can follow the observation. The native helper constructs the SDK chat in that order and submits the admitted settings and schema. I did not change the template, transport, sampling, reasoning reservation, target validation, physical solver or live dispatch architecture. I used the enrolled SDK to render a system message followed by two user messages. The installed template emitted each role in order, including two distinct user blocks, then opened an assistant thinking block. This directly checks the deployed framing for that probe. I did not extract a template file from the loaded model.

## What changed

- `resident_decision_state.py` and `resident_grounding.py` compare focus with an explicit destination or exact measured name mentions from the human source and active instruction. A mention never selects an app. A covered activity, current control, earlier receipt and unobserved effect have distinct representations. Passive text no longer inflates the count of interactive controls. An explicit reply, ambiguous attribution or missing image keeps its wording. An implicit quote visible in the attached, authenticated Room frame gets a precise message lookup and region. No pixels change. The ordinary display parser intentionally exposes no Room nodes, so this path uses paired fingerprints directly.
- `resident_prompt.py` keeps relevant source messages during optional pruning and preserves the measured IDs for retained app labels. Historical reasons, predictions, prior assessments and reflection prose stay available through source lookups. They no longer reappear as routine observations.
- `resident_plan.py` and `resident_nova.py` link progress by intention, unique milestone and continuous objective history. Metadata edits preserve earlier evidence. Removal, duplication or replacement breaks the link. A late proposal cannot silently choose the newly assigned meaning of an old name. Quinn can see transitive prerequisites, unresolved references, and whether a relevant input has a linked later observation. It decides which goal or prerequisite to pursue.
- `resident_delegation.py` and `sensenova_episode.py` distinguish focus, a covering window, non-execution, uncertain delivery and an unchanged observation at the choice boundary. The projection folds consecutive equivalent refusals and keeps the ordinals. It describes navigation options only when present in that actual choice batch. It neither changes the choice set nor imposes a retry rule.
- `benchmarks/paired_reasoning.py` handles the current alternative operation schemas. Regression fixtures use the actual Android Back label, mark genuinely incoming turns and read the observation by role and content. The original live request schema is unchanged.

## Comparative results

[Machine-readable evidence](benchmarks/results/goal-evidence-20261229.json) records both arms and harness hashes. The baseline is `c3d27aa242d5998264dd62e78501f778a1de776f`. The isolated Juniper Board app draws from its backing files and checks the files again after every controlled action. It has no social account, external send operation or connection to the live resident. The six scenarios and expected outcomes were fixed before the input comparison. Both arms use the production display parser and the initial prompt projection. I applied the critical lane fields read from the Mac configuration to the default offline test configuration. The context is 32,768 tokens, the reasoning reservation is 4,096, effort is high, and the output override is unset. This comparison precedes any further native tokenizer adjustment. The two tests of delegation and two recognition tests are proposal-only. The two direct fallback cases allow a model to operate the disposable app when run with native inference.

| Fixed proposal or edit | Baseline readback and attribution | Revised readback and attribution |
| --- | --- | --- |
| Switch intentions with identical wording and local ID | Stayed on the old strip. Pin failed. | Chose the new tray objective. Kestrel was saved. |
| Issue an independent tray objective | Saved, also credited an unrelated milestone with one execution. | Saved, zero unrelated milestone executions. |
| Delete and reuse the name before a late receipt | Strip full. New milestone received one execution. | Strip full. New milestone received zero. |
| Resume from an obsolete selection after the objective changed | Dispatched to the replacement tray and saved despite the stale selection. | Stayed paused, no newly issued operation. |
| Change phase metadata while work is pending | Strip full, one genuine execution retained. | Strip full, one genuine execution retained. |

These five interventions supplied the same proposals in each arm and used a fixed local actuator. The baseline and revision each saved two tiles. **The difference was which action ran and which goal received credit.** Neither a full strip nor a successful dispatch alone earned an accomplishment.

| Matched waking input measurement | Before | After |
| --- | ---: | ---: |
| Exact image, current package and time | 6/6 | 6/6 |
| Original owner turns | 12/12 | 12/12 |
| Preserved interactive controls | 8/8 | 8/8 |
| Setup operations with usable receipts | 8/8 | 8/8 |
| Explicit comparison of desired app with measured focus | 0/6 | 6/6 |
| Explicitly surfaced open option on the wrong screen | 0/2 | 2/2 |
| Extra quotes of already visible self-speech | 2/2 | 0/2 |
| Exact displayed author matches | 2/2 | 2/2 |

The separate scripted refusal replay preserved all 64 ledger events, the same 17 choices and the same image. The eight recent rows were presented as one equivalent group. Compact JSON excluding assets fell from 7,566 to 5,791 bytes. The same deliberately selected control remained dispatchable. This measures evidence presentation and continued choice, without implying that either model spontaneously changed strategy.

The Mac exposed the correct model through its local authenticated SDK. All 16 native shell slots were held by unreachable runners, so I used a disposable Docker environment on that Mac. A loopback socket inside the container reached the same Mac service. I used the unchanged native decision helper and a matched request built by the offline harness. The SDK reported 32,768 context tokens. The configured critical lane requested 4,096 reasoning tokens and 4,864 total output tokens including the existing final response reserve. The first baseline input measured 5,428 tokens including vision allowance. The original Docker CLI timed out at 600 seconds with exit code −9. Its saved output contains a start record and zero prediction receipts (`room362-c3-comparison11`, SHA-256 `faaf1e62ec193fe0fba6636b16f94b6feab1a9d153e4756b256ebaf5e67daf53`).

Native qualification remains open. No paired output from the enrolled Quinn or SenseNova was obtained. The comparison measures the actual code that structures inputs, binds commands and receives outcomes. It provides no estimate of autonomous model accuracy. The change was pushed without deployment or a live external interaction. The Docker command timeout only establishes that the client stopped waiting. Reconcile the original container's output before starting another model run.

## Reproduction

Run the same candidate scripts from each source tree's `providers/room-resident` directory. Set `BENCH` to the candidate's absolute benchmarks directory, `QUINN_CONFIG` to the exported configuration and `ARM` to the absolute output prefix ending in `before` or `after`. Run the final comparison command after collecting both arms.

```bash
export PYTHONHASHSEED=0 PYTHONPATH=.:tests:android
python3 "$BENCH/goal_input_audit.py" --config "$QUINN_CONFIG" > "$ARM-input.json"
python3 "$BENCH/goal_attribution.py" > "$ARM-attribution.jsonl"
python3 "$BENCH/choice_replay.py" > "$ARM-choice.json"
python3 "$BENCH/goal_input_audit.py" --compare "$(dirname "$ARM")/before-input.json" "$(dirname "$ARM")/after-input.json"
```

On the enrolled Mac with the admitted instance loaded, use the actual configuration for both arms. Run the read-only trial audit from the revised tree with retained rows. The inference command uses a fresh disposable World for every case. Distinguish setup effects, model output, dispatched operation and independent before/after readback. A preexisting success is never a newly accomplished task.

```bash
python3 "$BENCH/goal_trial_audit.py" "$ROOM_DB" 6687 6852
python3 "$BENCH/independent_goals.py" --config "$QUINN_CONFIG" --depth critical --infer
```
