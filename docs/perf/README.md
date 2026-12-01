# Managed runtime performance

Run from the BiomeRTE checkout with Python, aiohttp and OpenSSL installed. Place the companion BiomeRTE-Heorku-Gateway-Stream checkout next to it or set `GATEWAY_SOURCE`. The command writes a JSON result after each completed mode.

```sh
deploy/managed-load --out docs/perf/replay.json
```

The load uses signed requests over the HTTPS controller-runtime endpoint, the authority WebSocket, SQLite, both checkpoint helpers and the gateway replication code. Every listener uses loopback and each mode starts with fresh private keys and databases. The gateway uses its in-process checkpoint high-water store. D1 latency and physical device response require live measurements.

Each mode starts with one presigned status read followed by twenty concurrent presigned reads across four operation types. The mixed burst then issues twenty concurrent clients plus four parallel acquire/release pairs on distinct exclusive resources. Vision and AHRS status requests use persistent leases and the real invoke, claim, result and status lifecycle with synthetic status data. The four reservation clients release locally committed leases when an acquire returns 202. The report counts a missing release after a failed acquire separately through the number of observed release calls.

| Mode | Injection in the isolated runtime |
| --- | --- |
| `pi-online` | Both helpers connected and serving requests. |
| `pi-slow` | Two seconds of delay for every incoming Pi helper RPC, including chunk and root messages. |
| `pi-offline` | Pi helper disconnected before the measured burst. |
| `heroku-stall` | Hold incoming gateway HTTP requests for the remainder of a single ten-second stall. |

Use `--mode` for one condition. Use `--lan` on builds supporting peer TLS to advertise authenticated helper listeners. With LAN disabled, payloads use the normal relay. `BIOME_RUNTIME_SOURCE` selects a separate controller checkout for historical measurements. `GATEWAY_SOURCE` selects the companion checkout. Reports record the tracked HEAD, modification flag and a digest of the imported Python source tree. To replay the historical reports, use controller commits `bd712cf` and `1945974` with gateway `f6553c4`.

## Observed comparison

All three online runs completed the same 46 managed RPCs. The first two used gateway `f6553c4`. The tested candidate pairs controller `e06f015` with gateway `2a817eb`. The merged controller commit `4ebf781b252150cef96390529806a45a9f534f6c` carries the same Git tree `723458765ac1c381c4929a13449d28401b6a6e4b`. Every number in the table comes from the corresponding checked-in JSON, with an in-memory gateway high water and LAN disabled.

| One mixed burst, Pi online | `bd712cf` | `1945974` (#299) | Candidate |
| --- | ---: | ---: | ---: |
| Total HTTP requests observed at gateway, including 46 ingress calls | 1,109 | 1,030 | 52 |
| Coordinator validation requests | 584 | 566 | 0 |
| Coordinator status GETs | 267 | 226 | 0 |
| Full checkpoint status requests | 17 | 0 | 0 |
| Single-block uploads / bulk uploads | 161 / 0 | 160 / 0 | 0 / 2 |
| Root commits requested | 17 | 16 | 2 |
| Highest per-band p95 during the 20-client read-only wave | 156.0 ms | 132.6 ms | 23.9 ms |
| Acquire p95, including witness wait | 190 ms | 176 ms | 1,068 ms |
| Release p95, including witness wait | 127 ms | 149 ms | 1,057 ms |

The independent stage capture (`dispatch-stages.json`) shows that on `bd712cf`, the result publication of a request batch took 63.85 ms at p50 and 95.04 ms at p95 on loopback. Executing the batch operations took 16.34 ms at p50 and 42.08 ms at p95. PR #299 still had a 99.55 ms p95 result publication. The candidate removes both publication stages from reads.

The one-second debounce makes witnessed operations slower in this low-latency online fixture. With two seconds of delay per Pi message, both original versions returned 15 HTTP 503s among the first 24 calls. The candidate completed the full lifecycle with 38 HTTP 200s and eight HTTP 202s for the four committed acquires and their releases. With the Pi offline and no independent byte archive provisioned, 38 calls returned HTTP 200. All four acquires and their releases returned HTTP 202 durability pending. The runtime withheld a durability acknowledgement while the only up-to-date bytes remained on the owner. A ten-second gateway stall delayed cloud-route calls on all versions, including the candidate. The authority-side timing starts when a message arrives at its WebSocket.

To isolate the remaining read overhead, `status-read-comparison.json` runs three presigned comparisons at each boundary. Both variants verify every caller's original signature and return twenty distinct replies through the real authority WebSocket. The updated runtime groups identical, simultaneous `cap.status` result lookups only within one committed SQLite snapshot and signed actor/address/arguments. Later callers open a fresh snapshot.

| Pi online, median across three trials | Individual transactions | Shared status snapshot |
| --- | ---: | ---: |
| Direct authority WebSocket, complete 20 replies | 18.53 ms | 5.09 ms |
| Direct WebSocket, wave time / solo time | 11.43× | 3.31× |
| Inside authority, receive first request to send final reply | 17.12 ms | 3.97 ms |
| Gateway HTTPS, complete 20 replies | 28.80 ms | 10.71 ms |
| Gateway HTTPS, wave time / solo time | 11.37× | 4.83× |

The measured wave-to-solo ratios exceed the 1.5× target. The direct-socket comparison removes HTTPS routing while retaining 20 independent frames, signature checks and replies. The signature profile measured p95 of 5.37 ms via CLI and 0.040 ms for the in-process verifier. These waves query a completed telemetry result; the mixed burst separately drives the complete synthetic telemetry provider lifecycle.

The original candidate's new concurrency check in `provider.claim` also scanned completed actions while looking for a competing claim. On a lease with 4,000 completed actions, the single claim executed at least 100,000 SQLite instructions. The corrected check begins at the existing active-state index and completed the same query and claim in fewer than 1,000 instructions; a stale index entry still enforced the read cap. Reproduce with `python -m unittest tests.test_bounded_lifecycle.BoundedLifecycle.test_read_claim_uses_active_index_and_still_observes_dirty_siblings`.

## Reading measurements

- `authority_socket` measures message receipt through reply transmission inside the actual dispatcher. `calls` includes the local gateway hop. Sensor `.roundtrip` includes the complete provider lifecycle. Count individual wire operations when calculating RPC totals.
- `stage_times_ms` captures completed `StageTimes` stage durations by activity, including fast requests below the daemon warning log threshold.
- Histograms use nearest-rank quantiles. Each report includes sample counts, status counts and successful-only latency. Compare repeated runs on matched hardware when assessing percent-level changes.
- `observed_http_requests` counts requests at the gateway, including ingress. `observed_lan_requests` counts application requests seen at the peer listener. `observed_publication_attempts` counts entry into full controller publication. The transport includes real SQLite and TLS, a frozen coordinator lease clock during the burst and no production supervisor heartbeat traffic.
- Older binaries lack the new counters. The harness observes those versions at socket, dispatcher, publication and HTTP boundaries. Enqueued requests and dispatched batch sizes can exceed simultaneous DB transactions. `daemon_metrics_process_snapshot` is cumulative across roles in the single-process fixture, including startup. Use the observed per-burst counters for comparisons.
- In deployment each private helper/authority serves authenticated `GET /metrics` with its existing helper bearer credential. Capture each process before and after a burst and subtract its cumulative counters. `queue_wait_ms.counts` are per-band disjoint buckets defined by `upper_bounds`, with a final overflow bucket. This timer ends at band admission. `writer_queue_wait_ms` separately measures time between write submission, including per-key FIFO wait, and the start of the writer thread transaction. `replication_lag_s` measures oldest dirty local state awaiting witness publication.

## Production baseline

The live `bd712cf-live.json` report was captured through cloud MCP. Connector queuing is included in the sample durations. Check its setup records and follow-up operation states when interpreting a 404 or ambiguous 503. Its component release includes the running app commit. The two historical replica reports contain measurements from the specified Git trees. The `1945974-live.json` probe ran after PR #299 was deployed and verified in the Mac authority and both checkpoint helpers. The signed runtime itself reported commit `1945974`. The following table uses twenty concurrent cloud reads for each release. Both runs included two separate read-only sensor setup submissions, each of which returned 503.

| Production cloud MCP | `bd712cf` | `1945974` (#299) |
| --- | ---: | ---: |
| Successful reads / HTTP 503 / missing sensor results (404) | 14 / 3 / 3 | 10 / 3 / 7 |
| All outcomes p50 / p95 | 56.37 s / 120.67 s | 94.64 s / 109.67 s |
| Successful reads p50 / p95 | 55.17 s / 119.73 s | 101.55 s / 110.62 s |

After deploying `4ebf781`, the same twenty cloud connector reads all returned 200. P50 was **11.574 s** and p95 was **20.743 s**, including connector scheduling. Of the eight sensor-result lookups, one returned a completed vision result and seven still showed queued actions. Successful status reads alone do not establish fresh sensor throughput. Setup for the two sensor actions returned 202 durability pending. Both helpers were online, the Mac held the controller grant, and both of its SQLite databases used WAL. The 600 ms cloud target remains open on this route. Individual calls, band timings and overlapping activity appear in `4ebf781-cloud-live.json`.

Connector scheduling contributes to these durations. The sensor setup and subsequent action lookups preserve the original action IDs so that a lost reply can be distinguished from a visible committed result.

The canonical action events later confirmed success on both sensors. The Rover vision action spent 32.829 s between queueing and completion, and the Spider AHRS action spent 32.920 s. Four additional AHRS actions on the same held Spider lease completed with a peak of two provider claims in flight. The test released that lease and left the unrelated Rover reservation in place. See `4ebf781-action-results.json` and `4ebf781-two-robot.json`.

The raw enrolled Mac benchmark used its existing signed `provider.auth_status` scope. Twenty concurrent native cloud HTTP calls completed with p95 **721.317 ms**, versus **451.190 ms** solo. Authority and helper counters showed zero additional outbound Heroku calls, zero publications and at most 1 ms admission wait for the concurrent reads. This benchmark runs a different operation and client from the connector mix. The separate legacy Mac OAuth client stopped locally with an expired access token and a pending refresh marker, so its attempt contributes no HTTP latency samples. See `4ebf781-machine-native.json` and `4ebf781-mac-live.json`.

On an enrolled host, the live mode uses the installed provider's OAuth client, requests fresh vision and AHRS status results, then starts twenty concurrent managed reads. Supply the actual resource identifiers discovered on the target. To include the reservation component, add `--echo-resources` and four different test resources offering `core.echo:1`.

```sh
deploy/managed-load --live --telemetry-resources "$VISION_RESOURCE" "$AHRS_RESOURCE" --out docs/perf/live.json
```

## Consistency and replication qualification

```sh
export PYTHONPATH="$PWD"
export GATEWAY_SOURCE="$PWD/../BiomeRTE-Heorku-Gateway-Stream"
python tests/load/lease_history.py --ops 10000 --seed 712 --out docs/perf/lease-history.json
python tests/load/failover.py --out docs/perf/failover.json
python tests/load/replication.py --out docs/perf/replication-batch.json
python tests/load/signature_profile.py --out docs/perf/signature-profile.json
python tests/load/telemetry.py --out docs/perf/telemetry-fresh.json
```

The history test checks responses against every real-time-compatible serialization within each independent resource window, then verifies guard and lease rows. On the merged controller tree, seeds 712 and 2489 each completed 10,000 operations across three resources with zero violations. `lease-history.json` includes both trials. It runs under a fixed placement at the transaction boundary. The failover test stops both processes on the owner one second after a local write following a witnessed release, continues the standby's one-second heartbeats, then verifies release generation and an older local write on the promoted node. The batch test verifies fifty independently stored blocks on the destination, first through advertised peer TLS and then after taking that listener offline. The signature profile measures one hundred identical OpenSSL-generated signatures with each verifier in serial and on sixteen threads.


The fresh telemetry probe runs six trials with four signed HTTP calls per operation (`cap.invoke`, `provider.claim`, `provider.result`, `cap.status`). Each sensor returns its own action and resource ID. The probe measures one fresh sample, four on one lease, and twenty spread over five exclusive leases. It runs three trials with zero sensor delay, then three with a controlled 100 ms delay, and reports actual simultaneous sensor work and every RPC status. On the final source, all 600 individual signed RPCs completed. With a 100 ms simulated sensor, all four calls on one lease overlapped in each trial. Across five leases, 17–18 samples overlapped and twenty completed in 302–323 ms versus 117–127 ms solo (2.38–2.76×). Both the single-fresh-result and twenty-fresh-result trials retained full action and receipt histories. See `telemetry-fresh.json` for individual samples.


With the Pi offline and a recoverable archive present, the separate `r2-archive-failover.json` run exercised the production Python helper and Cloudflare Worker protocol over loopback TLS, with a filesystem R2 binding and SQLite D1 binding. Twenty-one witnessed writes had a 1.078 s p95. The owner was lost 1.002 s after release; the promoted standby restored the release at generation 22. The placement deadline was advanced in this test. The linked standby test in `failover.json` killed the only other helper with no archive configured. The Pi served the previously witnessed released lease in 31.14 s of actual elapsed time, including 30.07 s of failure detection. It retained the older local commit and lost the write from the final local window.

## Isolation across logical services

Run `python tests/load/service_bulkheads.py --report docs/perf/service-bulkheads.json`
with the same gateway checkout. The test holds 64 vision RPCs open and alternates
solo and loaded relay6ch and site-controller requests over real registered sockets.
All 24,800 healthy-service measurements succeeded across both runs. In the longer
run, relay6ch p95 was 0.493 ms solo and 0.472 ms loaded. Site-controller p95 was
0.470 ms solo and 0.467 ms loaded. The shorter run measured a 0.039 ms increase
on relay6ch. The report includes each service's independent 429 capacity check.

## Stationary spider sensor qualification

The physical spider sent three fresh 64-zone frames from its one forward head on the rear-wired board (I²C address 43). Each frame in the first capture contained 15 positive driver-accepted ranges of 1–9 mm. None passed the mapper’s 20 mm metric threshold. The front sonar independently measured about 0.70 m. The record does not establish the cause of the short LiDAR returns.

After the descriptor change, the live provider reported `lidar.front` with `streaming: true`, `ready: false`, `qualified_zones: 0` and `reason: no_qualified_ranges`. Its frame was 0.235 s old, the front sonar measured 0.701 m, and the BNO085 reported angular accuracy of 1.80 radians. The surveyed body transform remains unmeasured. The original capture, post-filter observation, and corrected live descriptor are in `spider-stationary-lidar.json`, `spider-stationary-lidar-qualified.json`, and `spider-live-qualified-readiness.json`. The actuator reported the same command and joint targets before and after the captures.

## Restarting a populated authority

The first planned Raspberry Pi promotion exceeded its four-minute preparation deadline. The Pi held the independently witnessed root at sequence 47775, comprising 4,217 shards and 202,643,860 bytes. Its 317 MB site database contained 75,852 canonical rows. A read-only sample of 2,124 rows across 111 shards matched the signed input after the failed preparation. The sample in `pi-cold-restore.json` breaks out hashing, decoding, re-encoding and SQLite comparisons. Its extrapolations describe raw scan work and exclude write and checkpoint costs.

A second full scan occurred when a new controller process discarded its previously durable shard index. `tests/load/authority_restart.py` starts a fresh Python process for each phase, preserves its SQLite database, and checks the complete canonical roots before and after each restart. The deterministic fixture has 24,576 records of 8 KiB, with insert, update and delete operations in the dirty trial. Run with `PYTHONPATH=.` and a scratch directory large enough for the database. `--seed-source` exercises migration from an older checkout.

| Local authority initialization and first snapshot | Previous behavior | Reused index |
| --- | ---: | ---: |
| Clean restart | 2.103 s, 202.1 MB rebuilt | 0.0072 s, zero bytes rebuilt |
| Restart after three changed records | 2.050 s, 202.1 MB rebuilt | 0.027 s, 2.60 MB rebuilt |
| Next clean restart | 2.012 s, 202.1 MB rebuilt | 0.0063 s, zero bytes rebuilt |

The one-time legacy index migration took 1.771 s in the same Linux fixture. Wall times include the authority constructor and first snapshot with a warm operating-system file cache. `checkpoint-restart-comparison.json` records the source revisions, per-phase bytes and root digests. Physical owner-loss detection, promotion and storage restore are separate measurements.

The verified-shard restore compared every stored SQLite value to signed canonical bytes and rehashed all input blocks. On the physical Pi, an unchanged 1,598-row, 93-block sample restored in 0.344–0.395 s versus 1.081–1.139 s on `4ebf781`. With one local edit, the ranges were 0.331–0.376 s and 1.060–1.280 s respectively. Empty-store wall times varied and the unchanged-store improvement cannot be applied to total promotion time. The shaped desktop fixture used 75,852 rows and 4,565 blocks, with 2.785 s to 1.035 s for the unchanged comparison. See `pi-restore-tmpfs-strict.json`, `restore-pi-shape-strict.json` and the actual deployment transitions in `production-rollout.json`.

## Standby disk use while the witness advances

```sh
python -m tests.load.replica_storage --report docs/perf/replica-staging-scale.json
```

The disposable Linux run stored 4,608 fsynced blocks and advanced sixteen signed roots, changing 82 blocks per root. Five transfers stopped partway and the store reopened four times. The final verified head occupied 270 MiB of allocated chunk blocks. An independent upload burst filled the 64 MiB uncommitted allowance, received the native storage refusal (status 507), and remained blocked after reopening the store. After a simulated 601 seconds of idle time, cleanup had removed all surplus blocks from the preceding interrupted transfers.

The allowance covers uncommitted staging outside retained manifests and the exact authenticated pull currently in progress. The receiver reserves another 64 MiB of free space and admits at most four outstanding replica roots, including the retained head. The authenticated helper metrics expose free space, accounted staging bytes and the active pull’s block count. SQLite can reuse pages in its checkpoint database after deleting old manifests. The report records the SQLite file size separately.

## Production cloud routing and independent archive

Twenty already-enrolled managed calls previously issued 60 configuration reads, 20 schema statements and 20 insert attempts against the same Cloudflare database. The request handler now checks the current site and saved declaration together. The same SQLite run issued 20 reads and no writes. A changed enrolled identity still returns 409. External bearer validation reads the token, owner and expiry in one joined query. See `cloudflare-d1-incident.json`.

On a 4,598-block root, compact membership changed 131 logical SQLite rows per unchanged new seal compared with 4,600 previously. A single-block change cost 251–269 row changes, and replaying the exact seal cost zero. Preserving the independent archive after collection was tested by retrieving, decrypting and hashing every block. An older collector preserves compact packs, but older readers cannot authorize block reads on compact-only roots. Rollbacks therefore need a Worker build containing the compact reader. See `archive-membership-writes.json`.

On the physically deployed 4ebf781 controller, a later mixed cloud wave measured client p95 of 16.546 seconds. Eighteen of those twenty calls matched a Worker event by timing, with Worker p95 of 1.072 seconds. Eight of the twenty lookups referred to expired historical sensor actions and returned 404. Timing correspondence cannot identify where the remaining delay occurred. The original successful twenty-call production wave and the time-matched wave are separate reports.

## Deployed source with controlled failures

The isolated run used controller `df10a0ff` and gateway `65985af2`, with pinned LAN, real SQLite, TLS, authenticated sockets and signed operations. Each scenario completed 46 calls.

| Scenario | HTTP 200 | Committed HTTP 202 | HTTP 503 |
| --- | ---: | ---: | ---: |
| Both peers online | 46 | 0 | 0 |
| Add 2 seconds to each Pi RPC | 38 | 8 | 0 |
| Pi disconnected, fixture without independent archive | 38 | 8 | 0 |
| Stall Heroku for 10 seconds | 46 | 0 | 0 |

The separate Pi-offline fixture with independent archive custody completed 21 witnessed lease operations at p95 1.106 seconds. Killing the owner 1.002 seconds after the release recovered released generation 22 from the matched R2-backed D1 head. The coordinator expiry clock was advanced for this test, so it does not measure physical RTO. See `df10a0f-isolated-four-mode.json` and `df10a0f-isolated-r2-failover.json`.

## Production measurement at df10a0f

The Mac authority and both checkpoint helpers ran merged `df10a0f` on December 1. The enrolled OAuth client submitted 20 reads and four virtual one-slot acquire/release pairs together. The separate Mac machine client signed its own 20 HTTP requests to `provider.auth_status`. Each workload used its normal authentication path. All four test leases were released and all four temporary offers were withdrawn.

| Boundary | Result |
| --- | --- |
| Connected MCP mixed reads | 20/20 HTTP 200. Client p50 7.846 s, p95 26.733 s, maximum 37.460 s. |
| Enrolled Mac native HTTP | 20/20 scope-verified HTTP 200. Concurrent p50 504 ms, p95 579 ms. Solo p95 379 ms. |
| Production lease durability | One of eight mutations returned a witnessed 200 and seven returned committed 202. Local receipt to connector reply on those seven ranged from 5.155 to 5.202 s. |
| Sensor completion | The submitted Rover vision result completed in 19.334 s and Spider AHRS in 15.368 s. The completed vision status response was 408,872 bytes. Status lookups also returned queued and claimed states earlier in the wave. |
| Online independent custody | Five later live background roots took 4.07–4.57 s from publication start to prior-root pruning. Local source preparation generally finished within one 250 ms sample. Archive missing, encrypted upload, seal and remote witness ran in sequence. |
| Exact-source controlled faults | No read-triggered publication or request 503 under online, two-second Pi RPC, offline Pi, and a ten-second gateway stall. Offline without an archive returned 202. A separate offline run with encrypted R2 custody witnessed 21 mutations at p95 1.106 s and recovered released generation 22 after owner loss. |

`df10a0f-cloud-live.json` contains each outcome and all end-to-end boundaries. `df10a0f-witness-stages.json` joins original request IDs to local transaction receipts. `df10a0f-witness-phase-probe.json` records protected process counters sampled against a later burst of natural publications. Process counters spanning a live wave include concurrent production activity. The connected platform stripped Worker response timing metadata, and the narrow raw HTTP interval had no independently identifiable Worker log events. `df10a0f-isolated-four-mode.json` contains the reproducible controlled four-mode comparison.
