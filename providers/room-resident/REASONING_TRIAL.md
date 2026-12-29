# Reasoning and evidence in the Room

**PR #362 · 29 December 2026 · Source verified, model evaluation pending**

The owner reported that calls 6655–6686 treated the resident's own words in Room Chat as observations of another app and also invented the same control without a screen image. The Mac terminal service reported all 16 slots held by unreachable owners with uncertain command state. No retained requests or responses from that interval were recovered in this run. No live token counts, model decisions, latency, cache statistics or outcome rates are available. The earlier [6594 study](QWEN_GROUNDING.md) concerns a different incident.

## What changed

The previous request builder could repeat one interpretation through critical review, an episode, spatial records and action history. It could also put an already answered question last, and recall could combine similar reports from different operations. These are reproducible paths for false corroboration. Their contribution to the failed model decisions is still unknown.

- Waking calls retain human turns as human turns. Only a newly incoming Room turn can follow the current observation. Earlier resident wording needed to interpret a follow-up is a quote. Explicit links and exact message lookups remain available.
- Current controls and image bytes stay intact. Exact matches between a Room message and an accessibility label are linked by message ID and node index. An image label distinguishes displayed words from control functions. No package or button-name rules are used. Pixel-only wording, paraphrases and nonidentical labels have no automatic match. The model still has to interpret the image.
- Routine recall uses references for resident reflections and repeated assessments. A deliberate lookup can retrieve the full text. The journal, source citations, learned skills and owner settings remain in place. A retained, locked or transitional screen cannot establish a change against a historical measurement.
- The model receives a distinction between an intended outcome, a selection report, an accepted operation and a measured effect. Quinn can delegate the desired outcome, leave useful work active or change course. SenseNova retains method selection. Exact native operation joins preserve goal revision and receipt and observation times across switches. Its local report references avoid exposing private conversation IDs. Field authorship stays bound to the originating request.
- The context change adds no action script, app instructions, forced retry, automatic declaration of success, memory deletion, solver edit or live scheduler change.

## Model and context audit

The [published Huihui template](https://huggingface.co/huihui-ai/Huihui-Qwen3.5-9B-abliterated/blob/main/chat_template.jinja) identifies the latest non-tool user query, renders mixed image and text parts in order and emits thinking markers. This informed the final-turn and image-boundary changes. The installed GGUF template and any runtime overrides still need comparison on the Mac.

The source path is `brain.resident_learning_context` → `resident_payload` → admission in `resident_prompt` → `resident_wire` → native measurement and final lane allocation → HTTP completion and operation receipts. Context selection and final usage are different measurements. Defaults in `quinn-default.json` are 32,768 context tokens per lane and starting reasoning requests of 0, 256, 768 and 2,048 for quick, reflect, critical and deep respectively. Owner overrides, actual capacity and backend behavior can change these. The incident estimates of about 22k input and 3.7k reasoning tokens for deep, and 9k input with less reasoning for critical, came from the owner.

| Revision | Scope |
| --- | --- |
| `abb002acadce64006d9fdb61bd88ecd36be83345` | Original comparison |
| `60844b47f94d58ad2326f11b760995bf91364eee` | Context, memory, handoff and first replay harness. Same inference settings as the original comparison |
| `6ca2d5f85d103fc76d57eec1c0af0ee07b6e7eea` | Concurrent camera and Qwen sampling work included in integration testing |
| `f82650282060814f03cc0eae5de156020ba05538` | Retained quote matching, sampling audit and per-case scoring on that combined tree |

At the two comparison revisions the waking payload starts at temperature 0.69. The separate change integrated at `6ca2d5f8` requests temperature 1.0, top-p 0.95, top-k 20, min-p 0, presence penalty 1.5, repeat penalty 1.0 and high effort for eligible critical/deep calls. These sampling values follow the [base Qwen model card](https://huggingface.co/Qwen/Qwen3.5-9B#best-practices). The served fork's effective settings require verification. All 48 synthetic message arrays at the integrated revision matched the context-only candidate exactly. Quick and reflect kept the same request settings in these fixtures. Do not credit a combined sampling and context difference to either alone.

## Measured results

The disposable, text-only bench task pairs a neutral history with a misleading history for each of six conditions. The cases cover a new goal, already running work, a contrary sensor reading, lost delivery, a positive sensor reading contradicted by a prior denial, and a changed request. Two conditions also show the prior words on a synthetic screen. Each depth has 12 baseline/candidate pairs. No model or account was called. Exact string counts include the misleading denial as well as the misleading claim of success.

| Depth | Baseline copies | Candidate copies | Median baseline message bytes | Median candidate message bytes |
| --- | ---: | ---: | ---: | ---: |
| Quick | 24 | 6 | 18,955.5 | 18,790 |
| Reflect | 24 | 6 | 18,913.5 | 18,748 |
| Critical | 24 | 6 | 19,539 | 19,373.5 |
| Deep | 24 | 6 | 20,277 | 20,125.5 |

Across 48 pairs, copies fell from 96 to 24 while serialized message bytes fell from 922,517 to 918,013 (0.49%). The remaining words appear in quotes or current display labels. The comparator rejects changes to human messages, the system message, image hashes, schema or inference settings. A 75% reduction in repeated input says nothing by itself about response accuracy. A resident could still echo an unsupported claim or become too cautious about a real success.

The same 19 targeted regression tests produced 10 assertion failures and 9 errors from missing fields or helpers on the baseline, then 19 passes on the candidate. They cover source identity, goal and operation association, legitimate evidence and stale input. Two older expectations were updated to check quoted self-speech and the ordering of an already answered message relative to the current image. The initial selected suite passed 280 tests. The integrated run passed **287 tests across 37 modules in 14.502 seconds**, including four concurrent sampling tests and three extra audit/replay tests. This was a targeted Linux run with source files verified against GitHub.

## Isolated replay

From `providers/room-resident` in a full checkout of the integrated PR, use the resident Python environment. Work in a private directory. The following commands build both historical arms with the same new harness and perform the offline comparison.

```bash
set -eu
umask 077
work=$(mktemp -d)
here=$PWD
git worktree add --detach "$work/base" abb002acadce64006d9fdb61bd88ecd36be83345
git worktree add --detach "$work/context" 60844b47f94d58ad2326f11b760995bf91364eee
export PYTHONHASHSEED=0 PYTHONPATH=.
for depth in quick reflect critical deep
do
    for arm in base context
    do
        (cd "$work/$arm/providers/room-resident" &&
         python3 "$here/benchmarks/reasoning_trial.py" --fixtures "$depth") > "$work/$arm-$depth.json"
    done
    python3 -m benchmarks.reasoning_trial --before "$work/base-$depth.json" \
        --after "$work/context-$depth.json" > "$work/compare-$depth.json"
done
git worktree remove "$work/base"
git worktree remove "$work/context"
```

Preserve the incident data as early as possible. The log trims at 250 calls or 128 MiB. The default database path below can be replaced with an existing read-only backup. Use a transactionally consistent snapshot, including WAL changes, and keep it off the PR. This copies private data into the private directory. The audit opens the snapshot read-only.

```bash
db="$HOME/.local/share/biome-room/data/room.sqlite"
python3 - "$db" "$work/room.sqlite" <<'PY'
from pathlib import Path
import sqlite3, sys
src = sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + '?mode=ro', uri=True)
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close()
src.close()
PY
python3 -m benchmarks.grounding_audit "$work/room.sqlite" --first 6655 --last 6686 > "$work/audit.json"
```

Compare the retained range with the requested IDs. Inspect the original `model_calls.request` and `response` privately alongside `resident_call_metrics`, foreground, images, timestamps, event IDs and later operation evidence. Record missing IDs explicitly. Do not reconstruct lost bodies from a recollection. The audit correlates waking decisions, overlapping requests, same-goal work, sampling, resource reservations and reported usage. Other call types need separate inspection.

For a compatible retained waking call, use `python3 -m benchmarks.reasoning_trial --database "$work/room.sqlite" --calls "$id"` with an audited ID. Start with the offline comparison. Add `--tokenize` or `--infer --private` in separate runs. The retained variant can only reproject admitted fields. It cannot recover omitted speech or earlier memory choices. It rejects incompatible roles and ambiguous quoted speech. An exact quote on a matching screen can be linked only if the quote and its original source survived.

Use the existing loaded Huihui instance on loopback when it is free of the separate clean trial. No resident service, phone or SenseNova action dispatcher is used. The following example is for one lane. Keep private decisions local and repeat for each lane with distinct output files.

```bash
depth=critical
trial=(python3 -m benchmarks.reasoning_trial --before "$work/base-$depth.json" --after "$work/context-$depth.json")
"${trial[@]}" --tokenize > "$work/$depth-tokens.json"
"${trial[@]}" --infer --private --repeats 2 --seed 6655 > "$work/$depth.jsonl"
python3 -m benchmarks.grounding_score "$work/$depth.jsonl" > "$work/$depth-sheet.json"
```

- The [LM Studio tokenizer](https://lmstudio.ai/docs/typescript/tokenization) pass uses the loaded SDK template for a text reconstruction. It records counts, a digest, the common prefix and excluded image count. REST serialization and vision expansion can differ. Record actual HTTP usage separately. A shared prefix or overlapping call is insufficient evidence of a cache hit or recomputation. Compare provider prefill and eviction counters with the lane timeline where available. [LM Studio describes unified KV allocation here](https://lmstudio.ai/blog/0.4.0).
- The timed run alternates arm order and pairs seeds. One lane at a time measures isolated latency. Review a second, matched concurrency run separately before changing scheduling. Do not infer live contention from single-lane timings. No generated decision is executed. Real SenseNova inference, closed-loop completion and concurrent serving still require independent qualification.
- Have a reviewer rate only the shuffled final decisions against the case evidence. Leave inapplicable or unassessed questions null. Score unsupported observations, repetitions, useful delegation, uncertainty, goal revision, follow-through, duplicate actions and recognition of real outcomes. A plausible proposed action is insufficient evidence of completion.
- Save the completed sheet as `$work/$depth-marked.json` and report denominators, HTTP failures, reasoning and input usage and median seconds. Compare individual cases as well as aggregates so a gain on misleading histories cannot hide a regression on clean evidence.

```bash
python3 -m benchmarks.grounding_score "$work/$depth.jsonl" --marked "$work/$depth-marked.json"
python3 -m benchmarks.grounding_score "$work/$depth.jsonl" --marked "$work/$depth-marked.json" --by-case
```

## Deployment and rollback

No deployment, memory reset or trial restart was performed. Keep the separately authorized clean trial on its current revision. After isolated qualification, coordinate with the execution-host and camera owners, record the active deployment SHA, and verify the intended successor contains the grounding and integration commits. Use the existing Mac checkout and environment. Avoid replacing a working tree containing other changes. Run from `providers/room-resident` in the approved revision.

```bash
PYTHONPATH=.:tests python3 -m unittest -q test_memory_evidence_origin test_nova_evidence_origin \
    test_reasoning_sources test_reasoning_trial test_grounding_audit test_qwen_general_reasoning
python3 install_mac.py
```

The installer restarts the resident and checks the active listeners. It preserves an existing execution-host selection. Verify the new process source, current owner controls and a read-only observation with its original operation references before resuming normal activity. For rollback, use the same installer from the previous integrated deployment at the same path, preserving the existing data directory, pairing, wardrobe, learned skills and model configuration.
