# Managed runtime performance

Run from the BiomeRTE checkout with Python, aiohttp and OpenSSL installed. Place the companion BiomeRTE-Heorku-Gateway-Stream checkout next to it or set `GATEWAY_SOURCE`. The command writes a JSON result after each completed mode.

```sh
deploy/managed-load --out docs/perf/replay.json
```

The load uses signed requests over the HTTPS controller-runtime endpoint, the authority WebSocket, SQLite, both checkpoint helpers and the gateway replication code. Every listener uses loopback and each mode starts with fresh private keys and databases. The gateway uses its in-process checkpoint high-water store. These runs measure neither D1 latency nor physical device response.

Each mode starts with one presigned status read followed by twenty concurrent presigned reads across four operation types. The mixed burst then issues twenty concurrent clients plus four parallel acquire/release pairs on distinct exclusive resources. Vision and AHRS status requests use persistent leases and the real invoke, claim, result and status lifecycle with synthetic status data. The four reservation clients release locally committed leases when an acquire returns 202. The report counts a missing release after a failed acquire separately through the number of observed release calls.

| Mode | Injection in the isolated runtime |
| --- | --- |
| `pi-online` | Both helpers connected and serving requests. |
| `pi-slow` | Two seconds of delay for every incoming Pi helper RPC, including chunk and root messages. |
| `pi-offline` | Pi helper disconnected before the measured burst. |
| `heroku-stall` | Hold incoming gateway HTTP requests for the remainder of a single ten-second stall. |

Use `--mode` for one condition. Use `--lan` on builds supporting peer TLS to advertise authenticated helper listeners. With LAN disabled, payloads use the normal relay. `BIOME_RUNTIME_SOURCE` selects a separate controller checkout for historical measurements. `GATEWAY_SOURCE` selects the companion checkout. Reports record the tracked HEAD, modification flag and a digest of the imported Python source tree. To replay the historical reports, use controller commits `bd712cf` and `1945974` with gateway `f6553c4`.

## Reading measurements

- `authority_socket` measures message receipt through reply transmission inside the actual dispatcher. `calls` includes the local gateway hop. Sensor `.roundtrip` includes the complete provider lifecycle. Do not sum these synthetic summary rows into RPC counts.
- Histograms use nearest-rank quantiles. Each report includes sample counts, status counts and successful-only latency. Compare repeated runs on matched hardware when assessing percent-level changes.
- `observed_http_requests` counts requests at the gateway, including ingress. `observed_lan_requests` counts application requests seen at the peer listener. `observed_publication_attempts` counts entry into full controller publication. The transport includes real SQLite and TLS, a frozen coordinator lease clock during the burst and no production supervisor heartbeat traffic.
- Older binaries lack the new counters. The harness observes those versions at socket, dispatcher, publication and HTTP boundaries. Enqueued requests and dispatched batch sizes can exceed simultaneous DB transactions. `daemon_metrics_process_snapshot` is cumulative across roles in the single-process fixture, including startup. Use the observed per-burst counters for comparisons.
- In deployment each private helper/authority serves authenticated `GET /metrics` with its existing helper bearer credential. Capture each process before and after a burst and subtract its cumulative counters. `queue_wait_ms.counts` are per-band disjoint buckets defined by `upper_bounds`, with a final overflow bucket. `replication_lag_s` measures oldest dirty local state awaiting witness publication.

## Production baseline

The live `bd712cf-live.json` report was captured through cloud MCP. Connector queuing is included in the sample durations. Check its setup records and follow-up operation states when interpreting a 404 or ambiguous 503. Its component release includes the running app commit. The two historical replica reports contain measurements from the specified Git trees. `1945974-replica.json` does not establish a production deployment of PR #299.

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
```

The history test checks responses against every real-time-compatible serialization within each independent resource window, then verifies guard and lease rows. It runs under a fixed placement at the transaction boundary. The failover test stops both processes on the owner one second after a local write following a witnessed release, continues the standby's one-second heartbeats, then verifies release generation and an older local write on the promoted node. The batch test verifies fifty independently stored blocks on the destination, first through advertised peer TLS and then after taking that listener offline.
