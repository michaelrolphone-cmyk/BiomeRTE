# Checkpoint publication outcome diagnostics

The authenticated runtime metrics snapshot exposes `checkpoint_stages`. Each
stage retains its existing `count`, `last_ms`, and `max_ms` fields. These remain
statistics over **all completed observations**, including failures, timeouts and
cancellations. A stage count is not a success count.

Each stage also has an `outcomes` object with four fixed keys:

| Outcome | Meaning at this measurement boundary |
| --- | --- |
| `success` | The measured scope returned normally. |
| `error` | An exception other than a timeout or cancellation escaped the scope. |
| `timeout` | `TimeoutError` escaped the scope, including `asyncio.TimeoutError`. |
| `cancelled` | `asyncio.CancelledError` escaped the scope. |

HTTP errors represented by `Fault`, including HTTP 504, are `error`; they are
not reclassified from status codes or exception messages. The original exception
continues unchanged. An observed timeout does not establish that a remote
witness failed to commit.

## Operation boundaries

| Stage | Measures | Interpretation |
| --- | --- | --- |
| `publication_membership` | Initial `publication_workers()` or required-all `status()` call | Includes any cache lookup, discovery and validation performed by that call. Absent when workers were supplied explicitly. |
| `replicate_chunks` | Replica byte transfer, including its existing ordinary-peer deadline | Does not include the subsequent witness request. |
| `membership_refresh` | Forced `publication_workers(..., refresh=True)` after a failed attempt | Distinguishes discovery/refresh failure from the preceding transfer or witness failure. |
| `archive_seal` | The actual `archive.seal()` operation | Includes block staging and exact-root seal validation; observed before an error is translated into `CustodyPending`. Covers foreground fallback and speculative archive probes. |
| `replicate_request` | The witness transport request | Success means a response was received. The exact durable acknowledgement is checked later. |
| `witness_validation` | The existing post-response authority validation, exact head/binding/checkpoint/epoch and replica ACK checks, peer bookkeeping and archive witness-marker check | Success means these checks passed. Local `store.published()` follows this stage and can still fail. |
| `replicate_attempt` | The existing initial or retry transfer/request operation | Allows a joining-peer deadline to be observed outside its cancelled child operation. Does not include the later receipt validation. |
| `ensure_remote_custody` | Existing custody selection or fallback wait | May return without contacting the archive. Its success must not be used as an archive success count. |
| `local_checkpoint` | Existing local checkpoint creation scope | Existing measurement boundary retained. |
| `publish_controller` | Existing enclosing authority-to-helper publication scope | Includes the helper's result, including local publication/retention failure. |
| `other` | Unknown stage names | Fixed overflow dimension; the supplied name is not retained. |

The previously uninstrumented scoped-service fallback witness request also
contributes to `replicate_request`. The old fields retain their meaning while
this fallback gains complete request accounting.

## Latency distributions and bounds

Every outcome has its own `count`, `last_ms`, `max_ms`, and
`latency_ms: {upper_bounds, counts}`. For example, the timeout row is at:

```text
checkpoint_stages.replicate_chunks.outcomes.timeout
```

Latency bounds, in milliseconds, are:

```json
[1, 5, 10, 25, 50, 100, 250, 500, 1000, 1500, 2000, 4000,
 5000, 10000, 15000, 16000, 17000, 20000, 30000, 60000, null]
```

Bins are **noncumulative** and have inclusive upper bounds. The first bin is
0–1 ms, the next is greater than 1 through 5 ms, and `null` is the overflow bin
above 60,000 ms. Bucket placement uses the unrounded monotonic duration;
`last_ms` and `max_ms` are rounded to two decimals. Outcomes without samples
have zero count and zero duration summaries.

For every stage, the sum of outcome counts equals the legacy count. For every
outcome, the sum of histogram bins equals that outcome's count. Snapshots own
their nested objects and arrays; later updates and consumer mutation cannot
change another snapshot or the live metrics.

The stage allowlist contains 11 names, including `other`; there are four outcomes
and 21 bins. At most **924 histogram counters** are retained. No sample history,
peer identity, checkpoint digest, URL, exception message or request ID is stored
in these dimensions. Rows are allocated when first observed. Accounting uses
the existing short mutex, fixed counter updates and one histogram-bin increment;
it adds no network I/O, persistent writes or per-operation logging.

## Interpreting a retry sequence

Eight simulated 16,000 ms transfer timeouts followed by a 3 ms success produce:

| Observation | Count | Last / maximum duration |
| --- | ---: | --- |
| Legacy `replicate_chunks` | 9 | 3 / 16,000 ms |
| `outcomes.timeout` | 8 | 16,000 / 16,000 ms |
| `outcomes.success` | 1 | 3 / 3 ms |
| `outcomes.error` / `outcomes.cancelled` | 0 each | No observations |

All eight timeout samples occupy the timeout bin ending at 16,000 ms. This is a
deterministic regression example, not a retrospective attribution of the eight
production retries described in PR #318.

A transfer timeout followed by archive success preserves both observations.
An archive failure followed by successful peer custody similarly retains the
archive error. When a joining-peer attempt reaches its existing outer deadline,
`replicate_attempt.timeout` accompanies cancellation of the active inner
transfer or request. External cancellation remains `cancelled` at the affected
boundaries. Cancelling an unused archive probe records cancellation only if its
seal was still in flight; completed seals are not counted twice during cleanup.

Scopes nest and archive probes can overlap replica work. Do not add their counts
as if each represented a different publication, or add their durations as if
all work were sequential. Compare snapshot deltas for each operation/outcome.
Only completed scopes are counted; these are process-local metrics that reset
when the process restarts. They attribute observed operation outcomes, not
individual checkpoint or peer identities.

## Durability and validation

The instrumentation preserves publication control flow. In particular, the
ordinary-peer transfer budget still ends before the witness request, the
joining-peer budget remains in its original location, membership refresh and
archive/peer retry decisions are unchanged, and invalid durable receipts still
fail outside the retry block before local publication. No witness deadline,
quorum rule or archive custody requirement is changed.

The regression suites are `tests/test_runtime_metrics.py` and
`tests/test_checkpoint_publication_metrics.py`. The latter exercises the real
publication method with controlled transport/clock fixtures. The existing
publication, archive, checkpoint retention, helper responsiveness, supervision,
block-transfer and pull-window suites provide integration coverage.

Run the combined gate with a disposable companion gateway checkout pinned to
the revision in `.github/workflows/ci.yml`:

```bash
GATEWAY_SOURCE=/path/to/gateway-fixture python3 -m unittest \
  tests.test_runtime_metrics tests.test_checkpoint_publication_metrics \
  tests.test_service_daemon tests.test_checkpoint_archive \
  tests.test_checkpoint_helper_event_loop tests.test_service_checkpoint \
  tests.test_supervised_publication tests.test_checkpoint_chunks \
  tests.test_checkpoint_pull_window -v
```

The recorded local gate passed 158 tests, including 22 new diagnostic tests,
with companion revision `65985af2321e5761815192dead1f6b3498617d8a`.
It exercised local TLS/WebSocket fixtures and the actual archive/witness
handlers without contacting or restarting production. Source hashes, the
command and the local overhead measurement are in
[`perf/checkpoint-outcome-validation.json`](perf/checkpoint-outcome-validation.json).
