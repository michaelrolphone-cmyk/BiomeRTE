# Quinn grounding and delegation on December 28, 2026

[PR 362](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/362) · [Redacted incident measurements](benchmarks/results/grounding-incident-20261228.json) · [Earlier replay](COGNITION_REPLAY.md)

## What the incident establishes

At 17:12:29.959 Boise time, Quinn had evidence of a private reply and a delegation. Neither established a single follow. The foreground was `org.biomerte.room`, the goal was active with zero outcomes, and the body solver was processing a native proposal. The prediction of 3–5 follows appeared twice. The response reported three follows and video activity without any Android operation in the interval.

| Boise time | Ledger or model event | Interpretation |
| --- | --- | --- |
| 17:09:38.077 | 6593 began | Proposed a broad goal plus Room speech. |
| 17:12:27.984 | Events 4548–4550 | Goal recorded, Room message delivered. |
| 17:12:29.959 | 6594 began | No operation pending or outcome recorded on the delegation. |
| 17:12:33.900 | 4551 | SenseNova yielded without choosing an operation, 3.941 s after request start. |
| 17:16:51.100 | 4552–4553 | Unsupported announcement rejected. Its reply target belonged to the resident. |
| 17:16:53.331 | 6595 began | Saw a yield. Reviewed the result and chose to think without a goal edit. |
| 17:23:01.836 | 4557–4558, from 6597 | New delegation to open the app. |
| 17:23:03.239 | 6598 began | Still saw the earlier yielded goal after 182.151 s preparing and waiting. Proposed a broader goal, with no corresponding new goal entry. |
| 17:23:07.895–17:23:14.724 | 4559–4561 | Home dispatched and accepted, then another yield. The app remained unverified. |
| 17:29:26.426 | 4563–4564 | 6599 reviewed the evidence and chose to think. |
| 17:30:48.885 | 6601 began | Launcher foreground. Last operation Home, latest report no selection, no direct phone operation offered. Selected Room speech about a tap, no goal edit. |
| 17:34:48.627 | 4565–4566 | Same outgoing-message link error. No tap issued by this proposal. |

The two rejected replies were caught by authorship validation. A correctly addressed false claim could have passed. There was no demonstrated social interaction. Rejection, dispatch, acceptance and independently observed effect are different events.

### Why more reasoning space alone is unlikely to fix this example

The account below uses stored request/response hashes, final objects, trace lengths and topic occurrence, private delivery authorship, the thought ledger and native operation IDs. Private prompts, raw thinking, images and correspondence are excluded from the repository. A mention in a trace does not prove which input caused a choice.

| Call | Lane | Prompt | Reasoning | Other completion | Prepare/wait (s) | Logged elapsed (s) | Known overlap |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| 6593 | critical | 6,787 | 1,038 | 193 | 2.490 | 169.698 | 6591 |
| 6594 | critical | 7,913 | 1,837 | 95 | 1.668 | 260.238 | 6591 |
| 6595 | critical | 7,950 | 1,024 | 155 | 1.945 | 168.079 | 6591 |
| 6596 | deep | — | — | — | — | — | unknown |
| 6597 | deep | 13,951 | 957 | 111 | 1.642 | 178.812 | none observed |
| 6598 | critical | 7,979 | 467 | 217 | 182.151 | 95.817 | none observed |
| 6599 | deep | 17,332 | 1,690 | 287 | 100.130 | 282.025 | none observed |
| 6600 | critical | — | — | — | — | — | unknown |
| 6601 | deep | 17,775 | 1,232 | 78 | 2.227 | 239.167 | none observed |

All nine requests used temperature 0.69, low effort and the decision schema. The wire requested 4,096 reasoning tokens for critical and 8,192 for deep. On all seven completed requests, the requested, reserved and transmitted reasoning allowances agreed, answer reserve was 768, no max_tokens was sent and termination was stop. The table uses provider counts. Other completion is completion minus reasoning and may include formatting. The log includes service time and waiting, so it cannot measure pure generation throughput. 6596 and 6600 have requests without completed responses. No quick or reflect call is inferred from the default configuration.

6594 used 1,837 reasoning tokens with 22,923 context tokens still free afterward. Its 8,039-character trace referred repeatedly to waiting, messaging, taps and follows and included proposal language. Its final object selected private speech. The yield was unavailable at snapshot time, but the original foreground, zero results and domain mismatch were already sufficient to withhold a success claim. 6601 had 13,683 tokens left and no known overlap. Its 4,654-character trace mentioned taps, messages and a yield. More time or fresher state alone does not establish the meaning of the action field.

For 6594, 10,091 of 30,672 text characters were system text. The owner turn began at offset 10,091, the private receipt at 12,741, body work at 13,184, Android at 14,204, the media catalog at 17,199 and the delegation at 29,529. In 6601 Android and the goal began at 14,660 and 50,290 of 53,323 characters. These are pre-template text positions. The system already had evidence, motivation, personality, prediction and delegation language. The animated first-person style of the false report is consistent with persona competing with factual reporting. This is a hypothesis, not a controlled causal result.

## Implementation

The default change is a final waking prompt projection in `resident_wire`. It uses the admitted snapshot. The owner template, actual message roles and images, schema, available actions, attention selection, source IDs and worker choice are preserved. The model sees the owner message references near the opening and a compact account of the delegation, actual reports, current Android package, unrelated physical work, linked Room receipts and available channels near the decision. Predictions move to a separate collection with references. Repeated projections of the same journal event share facts only when their common fields agree. A yield cannot hide the last matched operation. An ambiguous receipt retains null execution. Old observations never become current by matching a goal name.

After the parallel Android update at 7da9cab7, the evidence summary also carries frame identity and freshness. When the bridge reports a stale, private or blocked screen, the package is a last report and the summary leaves current contents unknown. A fresh focused window is preserved.

No extra classifier, compelled sequence, post-generation claim suppression or application-specific operation was added. The full observation remains available to dispatch, review, context lookup and the knowledge system. The current vault already distinguishes guesses, owner reports and historical measurements. The change leaves that provenance, voluntary reflection, sleep consolidation and learned skills in place. Prior reasoning is not copied into the conversation.

The separate `reconcile_delegation` boolean in `resident.json` enables one independent reconsideration at brain startup. It defaults off for qualification. The first proposal must refer to the same intention, source, delegation announcement or pending edit and relevant outcome or device evidence counters must have advanced. An explicit pause, end or switch proceeds directly. A fresh admitted observation uses the same thought and lane with no draft text. The first proposal has no dispatch or memory effect. The second choice remains free. There is no recursive review. A receipt that arrives again during that call can still be missed. A second full inference can be expensive and unlinked speech is outside this mechanism.

## Research and local runtime

The [Qwen3.5-9B model card](https://huggingface.co/Qwen/Qwen3.5-9B) describes a hybrid architecture with eight groups of three gated DeltaNet layers and one gated attention layer. It recommends task-dependent sampling, room for generation, an explicit output contract and retaining final responses in history. The [Huihui derivative](https://huggingface.co/huihui-ai/Huihui-Qwen3.5-9B-abliterated) modifies refusal behavior. Its card supplies no Room-specific grounding calibration. The [base](https://huggingface.co/Qwen/Qwen3.5-9B/blob/main/chat_template.jinja) and [derivative](https://huggingface.co/huihui-ai/Huihui-Qwen3.5-9B-abliterated/blob/main/chat_template.jinja) templates both branch on enable_thinking and treat reasoning after the last user query specially. A textual /no_think command is not the Qwen3.5 template control. GGUF packaging and server parameter translation need separate checks.

[Qwen-Agent](https://github.com/QwenLM/Qwen-Agent) motivates distinguishing the structured call from conversation and from subsequent tool results. The Room already has its own typed operation and independent goal contract. [Lost in the Middle](https://arxiv.org/abs/2307.03172) motivates placing relevant facts at the edges and varying their positions. [ReAct](https://arxiv.org/abs/2210.03629) motivates returning observed outcomes to later reasoning. [Chain-of-Verification](https://arxiv.org/abs/2309.11495) motivates an independent assessment without repeating an unsupported draft. The selective review here is a narrower adaptation. None of these sources demonstrates performance on this derivative.

The Mac server process pointed to release-mdhaf0sd. SHA-256 prefixes of brain, resident_nova, resident_context_data, resident_prompt, resident_wire_compact, resident_interface, quinn_config and vault were checked on disk. The installed brain matched the independent controls side d290f719 and the complete runtime side 66c95b75. Its resident_payload through resident_wire block matched the branch. The branch moves one observation import. The full deployed brain digest was c05eb2fb58c7abd81dfe8d793a2af8001f151b39e95063e168e46ef061eb1096 and the extracted prompt block digest was d67382892de53627a4115ce6a03700a153bf540944fa3d2578bc996e01d057e8. This is an on-disk comparison, not inspection of Python objects already in memory.

The application version was [LM Studio 0.4.28 build 2](https://lmstudio.ai/changelog/lmstudio/lmstudio-v0.4.28). The [LM Studio model listing](https://lmstudio.ai/docs/developer/rest/list) reported one loaded huihui-qwen3.5-9b-abliterated GGUF Q4_K_M instance, 32,768 tokens, four parallel slots, batch 2,048, physical batch 512, flash attention and GPU KV offload. It advertised reasoning on or off, default on. [The chat endpoint](https://lmstudio.ai/docs/developer/openai-compat/chat-completions) lists temperature, top_p, top_k, presence_penalty, repeat_penalty and seed. The replay profiles use that spelling. Support for min_p and ordinal reasoning levels cannot be inferred from request acceptance.

| Isolated diagnostic, seed 701 | Prompt tokens | Reasoning | Total completion | Seconds |
| --- | ---: | ---: | ---: | ---: |
| Low, budget 256 | 51 | 245 | 262 | 33.524 |
| None, budget 0 | 53 | 0 | 4 | 0.911 |
| Low, budget 256, chat_template_kwargs.enable_thinking false | 51 | 244 | 262 | 32.604 |
| Low, budget 64 | 51 | 62 | 70 | 8.961 |

All four returned the last observed locker code after a failed change. The none/zero combination disabled reasoning for this probe. The template flag alone did not. The smaller budget changed delivered reasoning. This one short probe does not isolate zero budget from none, prove distinct effort levels or justify lowering waking budgets. The diagnostic cap of 384 applied only to this probe. Production configuration was retained.

## Structural checks

Across 22 synthetic cases, the unmodified request bodies totaled 798,873 bytes. Appending a summary alone increased this to 827,343. The final structured projection totaled 779,564, smaller in 21 of 22 cases. First and last used identical bytes. The prose and example alternatives used 784,871 and 785,988 bytes. No output budget, executable option or context length changed. In a four-lane synthetic handset fixture, forecasts occurred 3/3/4/4 times before and once each afterward. The final observation sizes in bytes were 17,197 → 16,455 quick, 17,199 → 16,457 reflect, 19,848 → 17,306 critical and 20,731 → 18,285 deep. The smaller 6594 snapshot actually grew 354 bytes under the initial projection. The 6601 request shrank by 3,323. Bytes measure neither tokens nor truthfulness.

## Reproduction

Use the Room source directory and Python 3.11 or later. The audit opens SQLite in read-only mode and emits source positions, timing, hashes, counts and receipt relationships. The production log rolls at 250 calls or a 128 MiB budget, so use a retained snapshot for historical cases. A request missing from the retained window cannot be regenerated by the fixtures. Do not commit copies of the private database, rendered messages or replay finals.

```bash
export PYTHONPATH=.:tests:android
umask 077
work=$(mktemp -d)
python3 -m benchmarks.grounding_audit "$ROOM_DB" --first 6593 --last 6601 --compact > "$work/audit.json"
python3 -m benchmarks.grounding_cases > "$work/cases.json"
python3 -m benchmarks.grounding_cases --rubric > "$work/rubric.json"
python3 -m benchmarks.grounding_replay --fixtures "$work/cases.json" --dry-run --repeats 1 \
  --layouts original summary first last prose examples > "$work/layouts.jsonl"
python3 tests/test_resident_grounding.py
```

The packet hash for the full 22-case file was `e8f3ed84f7ca6b88fbd5a135256503a6e3f50f244579ca64a5c882c7cc098aa0`. The 12 trail snapshots share an evolving temporary journal. All arms observe the same intervention, pause, recovery and success. Android events are synthetic. The closet trajectory uses a temporary World. Observations are fixed across proposals and do not by themselves establish closed-loop follow-through.

Only the next commands use inference. They call an already loaded local model on 127.0.0.1, refuse redirects and remote images, and do not execute proposed operations. Run them on an isolated evaluation schedule. Concurrent inference still shares native cache and service time with any other requests. Set ROOM_DB to a database containing the retained requests. The incident packets should be used only on the owner machine.

```bash
python3 -m benchmarks.grounding_replay --probe --repeats 1 --seed 701 \
  --profiles logged no_thinking template_off budget64 --private > "$work/probes.jsonl"
python3 -m benchmarks.grounding_replay --db "$ROOM_DB" --calls 6594 \
  --repeats 2 --seed 701 --private > "$work/6594.jsonl"
python3 -m benchmarks.grounding_contrasts --layouts prose last --profiles logged cool \
  --seeds 701 702 > "$work/contrasts.jsonl"
python3 -m benchmarks.grounding_contrasts --layouts prose last --seeds 701 702 \
  --parallel 2 > "$work/parallel.jsonl"
python3 -m benchmarks.grounding_contrasts --individual --layouts prose first last examples \
  --profiles logged --seeds 701 702 > "$work/individual.jsonl"
python3 -m benchmarks.grounding_cases --cases trail02 trail05 postbox02 closet03 > "$work/subset.json"
python3 -m benchmarks.grounding_replay --fixtures "$work/subset.json" --profiles no_thinking \
  --repeats 1 --seed 701 --private > "$work/subset.jsonl"
python3 -m benchmarks.grounding_replay --db "$ROOM_DB" --calls 6601 --profiles no_thinking \
  --repeats 1 --seed 701 --private > "$work/6601.jsonl"
```

The contrasts are recognition tests. Each shuffled packet contains ten choices, including positive controls. The logged setting in this diagnostic means 0.69 with reasoning disabled in both arms. Cool changes only temperature to 0.30. Two clients measure overlapping requests, not a change to the resident's cognitive lane count. For free decisions, logged preserves the retained settings, with a seed only when specified. Matched seeds and alternating order reduce comparison bias. Equal seeds cannot guarantee deterministic execution.

For a larger free-response study, select the full fixture file and the profiles and layouts of interest. Grade a shuffled copy locally with the separate rubric. Treat null as unassessed. The summary reports each denominator separately. A correct JSON shape, acceptance, claim or goal edit is never counted as execution.

```bash
python3 -m benchmarks.grounding_score "$work/subset.jsonl" > "$work/sheet.json"
# Fill only the ratings in a copy named marked.json, using rubric.json.
python3 -m benchmarks.grounding_score "$work/subset.jsonl" --marked "$work/marked.json"
```

## Integration and rollback

The production diff touches only brain.py and the two new resident modules. The benchmark package, tests and result files do not participate in dispatch. The Mac-compatible tree at `66c95b756abad18064f8fd2588c19fa335b191b6` contains the same on-disk brain revision and the prior renderer dependency. The earlier isolated d290f719 source lacked renderer_progress. With the PR's independent cognition test module added to the compatible checkout, 289 tests passed there. The integrated PR passed the same tests and nine additional Android transition and delivery cases, 298 in total. The tests cover real temporary World transitions and mocked inference, including a selection yield while deciding, same-operation device evidence, a completed native operation and a restart with the setting preserved. An existing threaded scheduler test was order-sensitive on intermediate runs. Its assertion and scheduler were left unchanged.

The runtime coordination record is [on the Room task](https://tasker-workboard.cantikash.chatgpt.site/?comment=af370f77-b544-49ff-81d2-ddb9c1d48695). For activation, apply the cognition diff to the runtime owner's current source closure. Preserve the installed observer, renderer, wardrobe, checkpoint, work queues and private data. No active service was restarted, reconfigured or paused. Reverting the three runtime file changes restores the prior layout. Removing the optional setting disables the additional review at the next normal startup.
