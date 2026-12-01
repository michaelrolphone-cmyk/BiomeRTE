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

All three online runs completed the same 46 managed RPCs. The first two used gateway `f6553c4`. The tested candidate pairs controller `6c7eb0c` with gateway `2a817eb`. Every number in the table comes from the corresponding checked-in JSON, with an in-memory gateway high water and LAN disabled.

| One mixed burst, Pi online | `bd712cf` | `1945974` (#299) | Candidate |
| --- | ---: | ---: | ---: |
| Total HTTP requests observed at gateway, including 46 ingress calls | 1,109 | 1,030 | 52 |
| Coordinator validation requests | 584 | 566 | 0 |
| Coordinator status GETs | 267 | 226 | 0 |
| Full checkpoint status requests | 17 | 0 | 0 |
| Single-block uploads / bulk uploads | 161 / 0 | 160 / 0 | 0 / 2 |
| Root commits requested | 17 | 16 | 2 |
| Highest per-band p95 during the 20-client read-only wave | 156.0 ms | 132.6 ms | 67.0 ms |
| Acquire p95, including witness wait | 190 ms | 176 ms | 1,085 ms |
| Release p95, including witness wait | 127 ms | 149 ms | 1,070 ms |

The one-second debounce makes witnessed operations slower in this low-latency online fixture. With two seconds of delay per Pi message, both original versions returned 15 HTTP 503s among the first 24 calls. The candidate completed the full lifecycle with 38 HTTP 200s and eight HTTP 202s for the four committed acquires and their releases. With the Pi offline, all 46 RPCs completed with HTTP 200. A ten-second gateway stall delayed cloud-route calls on all versions, including the candidate. The authority-side timing starts when a message arrives at its WebSocket.

To isolate the remaining read overhead, `status-read-comparison.json` runs three presigned comparisons at each boundary. Both variants verify every caller's original signature and return twenty distinct replies through the real authority WebSocket. The updated runtime groups identical, simultaneous `cap.status` result lookups only within one committed SQLite snapshot and signed actor/address/arguments. Later callers open a fresh snapshot.

| Pi online, median across three trials | Individual transactions | Shared status snapshot |
| --- | ---: | ---: |
| Direct authority WebSocket, complete 20 replies | 18.53 ms | 5.09 ms |
| Direct WebSocket, wave time / solo time | 11.43× | 3.31× |
| Inside authority, receive first request to send final reply | 17.12 ms | 3.97 ms |
| Gateway HTTPS, complete 20 replies | 28.80 ms | 10.71 ms |
| Gateway HTTPS, wave time / solo time | 11.37× | 4.83× |

The measured wave-to-solo ratios exceed the 1.5× target. The direct-socket comparison removes HTTPS routing while retaining 20 independent frames, signature checks and replies. The signature profile measured p95 of 5.37 ms via CLI and 0.040 ms for the in-process verifier. These waves query a completed telemetry result; the mixed burst separately drives the complete synthetic telemetry provider lifecycle.

## Reading measurements

- `authority_socket` measures message receipt through reply transmission inside the actual dispatcher. `calls` includes the local gateway hop. Sensor `.roundtrip` includes the complete provider lifecycle. Count individual wire operations when calculating RPC totals.
- `stage_times_ms` captures completed `StageTimes` stage durations by activity, including fast requests below the daemon warning log threshold.
- Histograms use nearest-rank quantiles. Each report includes sample counts, status counts and successful-only latency. Compare repeated runs on matched hardware when assessing percent-level changes.
- `observed_http_requests` counts requests at the gateway, including ingress. `observed_lan_requests` counts application requests seen at the peer listener. `observed_publication_attempts` counts entry into full controller publication. The transport includes real SQLite and TLS, a frozen coordinator lease clock during the burst and no production supervisor heartbeat traffic.
- Older binaries lack the new counters. The harness observes those versions at socket, dispatcher, publication and HTTP boundaries. Enqueued requests and dispatched batch sizes can exceed simultaneous DB transactions. `daemon_metrics_process_snapshot` is cumulative across roles in the single-process fixture, including startup. Use the observed per-burst counters for comparisons.
- In deployment each private helper/authority serves authenticated `GET /metrics` with its existing helper bearer credential. Capture each process before and after a burst and subtract its cumulative counters. `queue_wait_ms.counts` are per-band disjoint buckets defined by `upper_bounds`, with a final overflow bucket. This timer ends at band admission. `writer_queue_wait_ms` separately measures time between write submission, including per-key FIFO wait, and the start of the writer thread transaction. `replication_lag_s` measures oldest dirty local state awaiting witness publication.

## Production baseline

The live `bd712cf-live.json` report was captured through cloud MCP. Connector queuing is included in the sample durations. Check its setup records and follow-up operation states when interpreting a 404 or ambiguous 503. Its component release includes the running app commit. The two historical replica reports contain measurements from the specified Git trees. A live probe of PR #299 is still required to qualify its production behavior.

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

The history test checks responses against every real-time-compatible serialization within each independent resource window, then verifies guard and lease rows. It runs under a fixed placement at the transaction boundary. The failover test stops both processes on the owner one second after a local write following a witnessed release, continues the standby's one-second heartbeats, then verifies release generation and an older local write on the promoted node. The batch test verifies fifty independently stored blocks on the destination, first through advertised peer TLS and then after taking that listener offline. The signature profile measures one hundred identical OpenSSL-generated signatures with each verifier in serial and on sixteen threads.


The fresh telemetry probe runs six trials with four signed HTTP calls per operation (`cap.invoke`, `provider.claim`, `provider.result`, `cap.status`). Each sensor returns its own action and resource ID. The probe measures one fresh sample, four on one lease, and twenty spread over five exclusive leases. It runs three trials with zero sensor delay, then three with a controlled 100 ms delay, and reports actual simultaneous sensor work and every RPC status. See `telemetry-fresh.json` for individual samples.
