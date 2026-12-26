# Quinn shared configuration and rented native backend (prepared, not deployed)

Current local Huihui-Qwen3.5-9B-abliterated Q4_K_M and f16 vision projector
were byte-for-byte verified against the public Hugging Face release:

- Repository: [mradermacher/Huihui-Qwen3.5-9B-abliterated-GGUF](https://huggingface.co/mradermacher/Huihui-Qwen3.5-9B-abliterated-GGUF/tree/419ca34f424adbd9276c09e0271cb6b718e8da1d), Apache-2.0, original Qwen/Huihui model attribution. [Base license](https://huggingface.co/Qwen/Qwen3.5-9B/blob/main/LICENSE).
- Model: `Huihui-Qwen3.5-9B-abliterated.Q4_K_M.gguf`, 5,627,045,248 B, SHA-256 `ea1858ef4dc4b648b8dbb44612962a0333e945060dd0545ac0f28d7c4416e4b3`.
- Projector: upstream `Huihui-Qwen3.5-9B-abliterated.mmproj-f16.gguf` (LM Studio's local filename differs), 918,166,016 B, SHA-256 `56f07ff42fc9ab24fc06a93dce5a48fb2dbe08bff1a1c6e519d50af450820148`.
- Official native CUDA inference runtime: [llama.cpp v1.2.0](https://github.com/ggml-org/llama.cpp/tree/7b923e60af99239b876f33c192b736623ab573cf), no vendor modifications, uses captured official source and CMake build. [Pinned native server API](https://github.com/ggml-org/llama.cpp/blob/7b923e60af99239b876f33c192b736623ab573cf/tools/server/README.md). Native server recognizes `thinking_budget_tokens`, `reasoning_effort`, vision media, Jinja chat templates, OpenAI JSON-schema responses and tools.

## Shared desired config, actual applied generation

`quinn-default.json` is the editable payload. `quinn_config.Store(data)` exposes
compare-and-swap `read()` / `submit(candidate, expected_generation)` and a separate
`applied.json` receipt published by the scheduler. The local scheduler and isolated rented provider preparation
use the same enumerated logical lane schema (arbitrary unique IDs and roles,
prompt references, optional instruction, context, reasoning/output budget,
enablement and existing learning/suggestion intent). The default preserves
quick, reflect, critical and deep learning lanes. A user can remove, add,
reorder or edit lanes without changing native physical slot count. An explicit
zero enabled lanes is valid. No fixed number of cognitive lanes.

Integrator contract, independent of the cognitive architecture:

1. Read a complete desired generation and validate it. Use `Lanes.reconcile`
   at a scheduling boundary with actual backend/physical slot count/context and
   attested native settings. Publish the returned applied receipt; don't claim a
   native parameter was applied when it differs or is unknown.
2. `available()` enumerates idle logical lanes; `admit(id,ticket)` freezes a
   lane and its generation for that thought. The existing context/resource
   scheduler remains authoritative. Call `native_enter(id,ticket)` only when
   admitting to a real model slot and `native_leave` when model work yields.
   Logical thinking threads may outnumber the native cache slots. Removed
   in-flight lanes drain under their original config; `settled` links their
   actual durable result receipt, and they never start new work while removed.
   Persist scheduler results in the existing cognitive store; `priorResults`
   retains their receipt IDs for display/reconciliation, not prompts.
3. Resolve the lane's `promptRef` and optional instruction via the actual
   cognitive prompt registry (not an invented task routine).
   `lane_wire(body,lane,prompt_tokens,actual_context)` preserves all existing
   messages/vision/schema/tools/roles, changes only the requested reasoning
   and output parameters. Measure native tokenizer/application input; reject
   an actual non-fitting allocation rather than silently truncate it. An
   unresolved larger requested context is visible as a native incompatibility.
4. Native server context, slots, KV formats, offload, batch, Flash Attention
   and threads require an explicit graceful server reconfiguration when
   changed; logical lane edits apply independently. No blind in-place native
   resize or auto-fit. The currently running local LM Studio remains untouched.
   The owner editor and logical scheduler share the existing resident cognitive architecture; live native backend activation remains a separately qualified operation.

## Offline preparation (no Vast request or payment)

From providers/room-resident in the qualified checkout:

`python3 -B remote_quinn.py /path/to/room-data --config quinn-default.json --dry-run`

`python3 -B remote_quinn.py /path/to/room-data --config quinn-default.json --dry-run --matrix --contexts 32768 65536 131072 --slots 1 2`

The output is the full launch/configuration/weights/guard/schedule/benchmark
manifest. It performs no file writes to room data, no remote account query, no
rent and no change to resident routing. Choose GPU(s) later with `--gpu-name`,
`--offer-id` plus approved `--max-rate`, or an explicitly chosen live cheapest
policy. `--min-gpu-mib` sets the chosen hardware requirement; full offload
default is the nominal estimate, not a verified fit or a hard price cap.

The actual GGUF metadata: context 262,144 tokens, 32 blocks, every 4th full
attention, 4 KV heads and 256-element key/value vectors. Nominal FP16 dense KV
is 32,768 bytes/token per concurrent physical slot:

| Actual context per slot | 1 slot KV | 2 slots KV | 4 slots KV |
|---|---:|---:|---:|
| 32 Ki tokens | 1 GiB | 2 GiB | 4 GiB |
| 64 Ki tokens | 2 GiB | 4 GiB | 8 GiB |
| 128 Ki tokens | 4 GiB | 8 GiB | 16 GiB |

Approx 6.096 GiB public weight/projector files, plus recurrent state, native
workspaces, GPU driver, allocator and vision activations. Native startup and
concurrent benchmark must measure actual fit; nominal file bytes plus KV are
not a hardware guarantee. FP16 is the default, other native KV types are
explicit configuration choices, not automatic quality sacrifices.

Native `--no-kv-unified --parallel N --ctx-size (N × perSlot) --fit off`
reserves independent slot context rather than misinterpreting total context
as per-lane. Verify the actual /slots receipt and reject silent reductions.
Logical lanes need not equal physical slots.

## Future explicit hardware test (NOT authorized by preparation)

After the owner chooses hardware/price and the shared guardian registry is
deployed/coordinated, invoke the pushed immutable checkout with e.g.:

`python3 -B remote_quinn.py DATA --config YOUR_CONFIG.json --start --confirm-rent --offer-id OFFER --max-rate APPROVED_RATE --benchmark`

Or use `--matrix --contexts 32768 65536 131072 --slots 1 2` for the exact
requested cases on **one leased contract**, not one rental per case. The
matrix runs isolated and concurrent synthetic long input, measures the native
chat-template tokenizer, TTFT including first reasoning token, prompt/decode
rates from native timings, total latency, schema and exact synthetic needle
correctness, observed slot concurrency, sampled GPU device memory and
rate×elapsed compute estimate. Native warmup tests both text and synthetic
vision. Actual CUDA and performance are not yet verified; loopback fixture
tests validate protocol only. Sampled GPU usage is device-level, not a
process-level attribution claim. Include real setup and idle-storage charges
from provider receipts when comparing all-in cost.

Native runtime build cache is keyed by exact runtime commit, CUDA/compiler,
CMake, CPU ABI, actual GPU architecture and build features. Installed binaries
are digest-verified. Weight cache is keyed by immutable publisher revision
and file SHA; use resumable HTTPS downloads, no transfer of user material.
Explicit matrix cases reload server only; native compilation/download is
shared. Server binds to 127.0.0.1 only, no exposed OpenAI port. Controller
authenticates SSH, verifies the public bundle and startup receipt. Real
resident requests are not included in the benchmark. The dormant
`RoutedProvider` preserves the non-stream OpenAI body and uses authenticated
SSH stdin on a future explicitly configured ready session. Before transmission,
an unavailable remote returns to the existing local provider. An ambiguous
post-submission remote failure is surfaced, not blindly replayed as another
thought. No implicit rental is ever triggered by a request.

`--pause-compute SESSION_ID` and `--resume-compute SESSION_ID` signal the
same durable retained contract, using the existing shared provider lifecycle
and financial watchdog. No new lease on resume. A completed benchmark stops
compute while retaining cache when configured. The schedule payload defaults
to 8 hours/day but **pauseStart:null**, so no automatic clock schedule is
activated now. An explicit timezone/clock yields the selected elapsed duration;
manual owner pause is not silently reversed by a schedule. A future actual
owner-selected lease starts the explicit schedule controller only if configured.

Shared Vast guard: registry includes Quinn sessions; account credit at/below
$1 stops all registered paid activity, no auto refill. $30/month remains
planning target, not an admission cutoff. No live deployment or paid
hardware start occurs by preparing this manifest.

## Offline tests

`python3 -B -m unittest discover -s tests -p test_quinn_rented.py`
`python3 -B -m unittest discover -s tests -p test_vast_compute.py`
`python3 -B -m unittest discover -s tests -p test_sensenova_compute_lifecycle.py`

Test coverage includes real loopback HTTP native-shaped protocol, stable
lane generations and draining, exact native context arguments, synthetic
benchmark matrix, resumable cache verification, explicit schedule/manual
pause custody, local preflight fallback, and shared floor discovery.


## Local logical scheduling and owner configuration

The owner Memory tab "Thinking lanes (JSON)" uses the existing authenticated
personality-instructions route. Read operation `read-quinn-config` returns the
desired generation (complete JSON and digest) and applied receipt; save
operation `save-quinn-config` takes the expected generation and complete
configuration. A conflicting save fails without replacing either draft or
configuration. No model admission, change to existing prompts or paid action
is performed by saving.

The default unsaved configuration retains the four existing cognitive roles
(quick, reflect, critical, deep/learning), native runtime context and
parallelism, and the sleep review's single independent learning pass.
Explicit saved generations define their own per-lane context, reasoning
effort, reasoning token allocation, optional combined reasoning+answer output
limit and arbitrary stable lane IDs. Built-in `promptRef` values use the
existing owner-editable layer of the system prompt; additional named prompt
references resolve through the JSON `prompts` registry with a built-in base
and supplemental instruction. Unresolved references are reported, not
silently substituted. Reasoning suggestions remain advisory when allowed by
the lane's scheduling fields.

Logical lanes are admitted up to actual native slots with fair rotation across
additional configured lanes. Removing/disabling/reordering or editing a lane
does not interrupt its current inference or change the resident's intent.
The in-flight ticket freezes its generation and selected prompt/configuration;
a durable scheduler receipt identifies its outcome separately from the
resident's actual cognitive or world-action evidence. The next admission
uses the new generation. Current owner prompts, memory, actions, goals,
sleep configuration, SenseNova routing and physical/phone custody remain
independent of the compute configuration.

The native LM Studio metadata read attests actual loaded instance context,
slots, known batch/ubatch and flash-attention settings without loading or
changing a model. Explicit per-lane requests larger than measured native
context are not silently reduced. Measured context reservations retain
requested reasoning/answer space, wait when occupied, and preserve the actual
native schema, sensory observations, existing context paging and owner
prompt. Default unbounded answers remain unbounded by arbitrary max_tokens;
a smaller explicitly selected lane context receives a derived native output
bound based on measured input. A saved explicit output cap includes both
reasoning and final response tokens.

The desired server profile, unknown native fields and changes requiring a
native restart are shown separately from active capacity. Shared settings do
not imply that the local runtime supports an unverified hot-reconfiguration;
native model/backend/launch settings await an explicit managed provider
transition and qualification. No local backend switch, native reload, rental,
or resident data transfer is implicitly triggered by editing JSON.
