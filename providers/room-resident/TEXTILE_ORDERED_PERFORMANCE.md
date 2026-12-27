# Ordered contact and attachment performance

December 27, 2026 · [PR 362](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/362) · [Linux runs and physical readings](benchmarks/results/textile-order-linux.json)

The physical reference is `4c13831a0839b94d13dfef5bf59a792963f83082`. It includes the earlier [performance report](TEXTILE_PERFORMANCE.md), the [wardrobe migration](UNIFIED_TEXTILES.md), actual posed triangle queries, generator-based adaptive trials and the [native sparse path](NATIVE_CONTACT_METRIC.md). The production pair in `b1470d5c30bafb11d5d2edd39da1e3481a9b72b6` was applied over `09187e87`. The intervening cognition commit changed neither solver. The earlier 35.6%, 27.1% and 5.5% gains have different denominators. Do not add them to these figures.

## Changes in the shared solver

* The streaming search keeps a preorder Float64 array for trees of at least 128 leaves. Each record stores the six exact bounds, original subtree order and escape offset. Refits update all six coordinates. Leaf IDs still refer to the original feature objects. Traversal emits contacts immediately in the original order. Querying the second direction still uses the updated positions for narrow phase. The conservative list and its exact overflow traversal remain available. Each packed binary tree adds 64 bytes and an object reference per node plus array overhead. A 190,000-face tree alone adds about 23.2 MiB of numeric storage. This cost also matters when a static surface is used for only one query.
* One capsule can test the swept leaves once in their original order. This avoids visiting every internal node to refit, traversing the tree and sorting the hits. The first topology build is retained because its original ordering also determines subsequent self-contact order. Faces are still refitted before capsule response and edges after the first face pass. Multi-capsule searches retain the shared hierarchy.
* A simple grip or sewn link stores its ordered list of node indices, source weight indices and reusable gradient vectors on its temporary binding. Repeated indices retain the last weight and the first insertion order. Each compliance calculation refreshes the live direction. Displacement consumes that same gradient. Detailed surface bindings recompute the gradient from current triangles, including the second endpoint after the first moves. No solver scratch is added to serialized meshes or handles.

The topology still owns the hierarchy. A different mesh, face array or material gets its own cached structure. A fixed posed body requires the existing sweep revision to change whenever its endpoints change. Geometry-dependent normal directions, sliding, history, closure speed and accepted work cannot be copied from a failed trial. The previous separating plane at time zero helps only while the start geometry and pair identity agree. Even then the closing rate must be evaluated again. The existing list bounds, trial slots and dense fallback remain in force. No change to the material law, metric, force order, thickness, contact tolerances, rollback, subdivision limits, geometry, garment selection or controls.

## Retry investigation

The diagnostic instruments the actual generator at trial, winner and rollback boundaries. The grasp spans 90 updates at 45 Hz. The skirt spans three updates. The diagnostic computes a shadow predictor and never controls the result. In both trees every non-time field in the trial accounting matched.

| Measurement | Grasp | Pleated skirt |
|---|---:|---:|
| Starting intervals from remembered refinement | 5,932 | 193 |
| Temporal splits | 958 | 157 |
| Additional iteration retries | 0 | 7 |
| All attempts | 7,848 | 510 |
| Discarded attempts | 958 | 164 |
| Accepted intervals | 6,890 | 346 |
| Accepted at depth 7 | 5,640 | 336 |
| Accepted above work tolerance | 0 | 279 |

The previous frame seeds an already fine partition. The held portion caused 952 of the grasp splits. Six more occurred after release. The rejected attempts exceeded the positive work allowance. The skirt rolled back four provisional children, leaving 193 + 157 − 4 accepted intervals. Its positive residual is 0.0005816623 J. The depth limit and coarser fallback still admit positive residuals. Neither trace contained a complete restart or a replay of a winning trial. Skipping first attempts whenever the previous partition was finer would bypass 126 winning grasp attempts, including 124 after release. Neither replay caching nor this predictor qualified.

## Controlled replays on Linux

These are x86-64 Node 24.24.0 results, with three 0.180.0. Run order was AB then BA in separate processes. For each case the table compares arithmetic mean total measured milliseconds per trajectory. Positive reduction means less elapsed time. The small trajectories share the replay process with the skirt, in the same order in each build. Ranks in the JSON use nearest rank. A three-step p95 or p99 equals the maximum. Cold means the first update of that trajectory and can include JIT or initialization. Host load and start time were captured for each process. The host was shared.

| Trajectory | Reference ms | Candidate ms | Reduction |
|---|---:|---:|---:|
| 936-site pleated skirt, three steps | 22,627 | 14,180 | 37.3% |
| Two-pad grip, stretch, release, 90 steps | 1,835 | 1,381 | 24.8% |
| Two sewn layers, three steps | 337 | 299 | 11.2% |
| Quilt with folded fringe on a rail, three steps | 142 | 135 | 4.8% |
| 32 separated scraps, 90 steps | 1,272 | 1,533 | −20.5% |
| Floor slide, 90 steps | 49 | 67 | −36.4% |
| Recorded stitched cut, 100 steps | 18,158 | 20,392 | −12.3% |
| Cut and sewn wristband, 47 steps | 3,000 | 2,208 | 26.4% |
| Bedroom quilt drape, 30 steps | 8,717 | 7,345 | 15.7% |
| Active bedroom quilt pull and release, 30 steps | 5,040 | 7,470 | −48.2% |

The separate search-only experiment retained the original attachment implementation. It averaged a 17.5% reduction on the skirt, 9.2% on the recorded cut and an 18.7% increase on the grasp. The two full skirt pairs and both full grasp pairs improved. The search-only and combined runs were separate campaigns, so subtracting their gains would not isolate a causal contribution.

Four more alternating pairs rechecked all four apparent regressions. Median total solve time across those runs changed from 8,017 to 5,980 ms on the active quilt, 1,145 to 805 ms on scraps, 74.7 to 56.9 ms on sliding, and 20,571 to 18,180 ms on the cut. Median child CPU seconds changed from 10.61 to 9.06 for the pull, 3.25 to 2.67 for the two loose tests together and 22.60 to 20.08 for the cut. The first repeat pull overlapped a short smoke test. Reported load varied from about 2 to 5 during these repeats. Both directions of change are in the raw file. These four cases are inconclusive. The ungripped tiny panels rarely enter either new fast path.

### A folded sheet under load

A separate ABBA replay used a continuous 578-node, 1,056-triangle twill panel folded back along two crease lines. The flat rest metric stayed intact. A grip raised the upper edge for six updates and released it for six more. Reference runs took 15,219 and 11,207 ms, candidate runs 6,288 and 5,653 ms. Mean measured time fell 54.8%. The four digests matched, including 320 accepted intervals and 95 retries. The endpoint triangle audit found zero proper or coplanar crossings in both states. Peak grip error was 15.59 µm and peak strain was 4.15%. These are local measurements. Even the faster run took over five seconds for 0.267 s of motion.

### Physical comparisons

The retained measurements compare all non-timing physical outputs in each pair. The replay digest covers each input, intermediate accepted mesh, material history, contact, seam, handle, energy and tactile output. The cut conserved material and retained one seam, 8,462 accepted component intervals, 1,266 retries, peak strain 0.545032 and 0.001146905 J positive residual. The separate full step receipts match for all 100 cut steps and all 47 band steps. The band kept six joins, 39 contact frames, 1.23225 mm peak separation, 31.791 mm lift and 182.995 mm drop.

The synthetic grip recorded 244 tactile probe overlaps, peak force 1 N, peak slip 0.619 mm and strain decreasing from 8.83% peak to 0.151% final. The sliding panel stopped after moving 9.878 mm. The skirt had peak strain 3.220%, final strain 2.563% and zero measured capsule vertex depth. The active quilt reached 8.959 mm maximum grip error and 21.28% peak extension. Its settle detector did not trigger within the window. Vertex depth alone is insufficient to certify triangle clearance. The 36 fixed-body differential calls checked 3,177 contacts across six sweep revisions. Another 32 mixed capsule/self-contact calls and 480 seeded sweep comparisons matched. The corresponding reference suite passed 111 tests. The candidate passed those plus both new stencil tests. The Python packet test passed locally and three Accelerate-only checks skipped on Linux.

### Where the time went

1. In the candidate's allocation-instrumented 49-step cut sample, 9,425,572 continuous queries were issued across 2,522 advance attempts in each build. Of 18.80 s in advance, narrow phase used 10.01 s including 8.52 s interlayer and 1.34 s self. CCD consumed 4.66 s across classes. This overlaps the pair clocks.
2. Broad phase plus dispatch used 4.75 s. Streaming the packed hierarchy helps large meshes. The cut also uses small meshes and existing coherent pair lists. Allocating a permanent manifold for every pair would grow with overlaps and would still require current witnesses at sliding contacts.
3. Shell solution used 2.50 s, including 1.58 s membrane response. Link projection took 0.131 s. The wrapper and V8 sampler strongly perturb timings. The sample estimates 2.14 GB allocated before and 2.07 GB after including instrumentation. Peak process RSS was 161,424 and 160,772 KiB. Zero delivered GC observer events during synchronous execution does not establish a GC-free run.

The native comparison runs the complete ordered candidate scan on the same double-precision bounds and verifies exact ordered IDs. In the two local rounds, the mean of the warm JS medians changed from 0.995 to 0.880 ms for 7,608 interlayer candidates and from 3.707 to 1.617 ms for 2,368 quilt candidates. Candidate native CPU medians were 0.238–0.251 and 0.424–0.637 ms. These isolate the scan after packing. The file bridge, compilation, packing, startup, filtering and process costs are separate. A production native implementation would need to keep topology resident and recover the entire boundary cost within that small margin. The existing Accelerate sparse transport is unchanged. Its [measured motion refactor reuse](NATIVE_CONTACT_METRIC.md) was 26 of 60 attempts. Changing active rows invalidate symbolic reuse and identical sparsity alone cannot validate numeric factors.

The Metal experiment uploads only dynamic bounds after initialization, uses conservative monotone integer keys, writes separate shared rows in deterministic order and verifies survivors against exact CPU bounds. A full output row triggers an exact traversal for that query. No row limit discards a candidate. The GPU interval overlaps the CPU wait. Narrow phase and impulses remain ordered on the CPU. All accelerator experiments are outside the runtime. The prior [worker and transport tests](TEXTILE_PERFORMANCE.md) still include a synchronization barrier, and this change provides no lower-latency remote architecture. The earlier SenseNova application median of 1,209 ms for 10,000 vertices would by itself exceed 54 updates at 45 Hz. The [learned-model review](LEARNED_TEXTILES.md) supplies no qualified predictor for these topology changes and tactile outcomes. The pinned HOOD and ContourCraft code licenses do not grant separate rights to the checkpoints or their dependencies. Both would require additional material, remeshing and collision verification before their cost could be credited. No off-host computation, new rental or learned substitution was used for resident physics.

## Reproduction

Use the same versions of Node and three for both checkouts. Node needs synchronous module hooks. Run in a clone with the two revisions available. The runner invokes the benchmark files from each tree. Copy the identical diagnostics into the disposable control tree. The pinned snapshot includes the new generator interface. Earlier pre-generator checkouts need their own progress hook.

```bash
set -eu
work=$(mktemp -d)
base=4c13831a0839b94d13dfef5bf59a792963f83082
candidate=b1470d5c30bafb11d5d2edd39da1e3481a9b72b6
for rev in "$base" "$candidate"; do
  mkdir "$work/$rev"
  git archive "$rev:providers/room-resident" | tar -xf - -C "$work/$rev"
  (cd "$work/$rev" && npm ci)
done
a="$work/$base"
b="$work/$candidate"
git show HEAD:providers/room-resident/benchmarks/textile_folded.mjs > "$b/benchmarks/textile_folded.mjs"
cp "$b"/benchmarks/textile_*.mjs "$b"/benchmarks/textile_broadphase.mm \
   "$b"/benchmarks/unified_quilt.mjs "$a"/benchmarks/
cd "$b"
node --test --test-concurrency=1 tests/textile-*.test.mjs tests/unified-quilt.test.mjs \
  tests/wardrobe-textiles.test.mjs tests/native-fitted-lower.test.mjs tests/paired-branch-contact.test.mjs
node benchmarks/textile_differential.mjs "$a"
node benchmarks/textile_sweep_differential.mjs "$a"
for dir in "$a" "$b" "$b" "$a"; do
  (cd "$dir" && node benchmarks/textile_folded.mjs 12)
done
python3 benchmarks/textile_compare.py "$a" "$b" "$work/primary.jsonl" --rounds 2
python3 benchmarks/textile_compare.py "$a" "$b" "$work/confirm.jsonl" --rounds 4 --only pull loose cut
python3 benchmarks/textile_compare.py "$a" "$b" "$work/diagnostic.jsonl" --rounds 1 --only allocation retry
for dir in "$a" "$b"; do
  (cd "$dir"
   LAST=616 node --import ./benchmarks/textile_receipts.mjs benchmarks/textile_strokes.mjs
   node --import ./benchmarks/textile_receipts.mjs benchmarks/sewn_band.mjs)
done
```

For the intermediate search-only pair, replace just `web/textile_physics.js` in a fresh disposable candidate with its control copy. The original collection scripts gained process CPU reporting, explicit pair checks and the separate opt-in surface audit during review. Those changes leave the tested production files intact. The runner retains nonzero exits and timeout rows. Inspect diagnostics before interpreting an empty or incomplete group. The first step of each enrolled run includes installation. Never pool that frame with subsequent updates. The total latency and fit disposition of each frame are in the raw JSONL. An 8-frame request has only seven potential warm observations. Use longer runs for tail qualification.

On the enrolled Mac, use the local model and the resident's existing Python environment. Run the surface audit and timing pass separately because exact mesh intersection diagnostics are expensive. The independent audit snapshots the control surfaces before and after the solve, using posed body triangles. It counts triangle crossings and self/interlayer intersections, including coplanar overlap. The skin-projection timer covers the occupancy adapter while the step runs. Neither the timer nor crossing counts certify absence of embedded vertices or correct signed clearance. A failing initial crossing count and a large pre-relaxation energy implicate placement. Only an accepted, independently validated placement can isolate residuals of subsequent integration under the same trajectory.

```bash
export PORTRAIT_PACK="$HOME/.local/share/biome-room/data/models/portrait.gz"
export PYTHONPATH=.:tests TEXTILE_TIMING=1
python3.11 benchmarks/textile_compare.py "$a" "$b" "$work/mac.jsonl" --rounds 1 --timeout 110 \
  --only Pink replay cut band bed pull layered longShirt longSkirt allocation PinkProfile
for dir in "$a" "$b"; do
  (cd "$dir"
   node benchmarks/textile_broadphase.mjs 100
   for fit in Pink layered longShirt longSkirt; do
     TEXTILE_AUDIT=1 node --import ./benchmarks/textile_progress.mjs benchmarks/textile_enrolled.mjs "$fit" 1
   done)
done
(
  trap 'rm -f "$work/private-state.json"' EXIT
  for dir in "$a" "$b"; do
    (cd "$dir" && python3.11 benchmarks/textile_mac.py python3.11 benchmarks/live_observer.py \
       --seconds 45 --snapshot "$work/private-state.json") || echo "Inspect viewport failure in $dir"
  done
)
```

The isolated observer uses a read-only state snapshot, the real renderer and a local receiver. It checks 720 × 1280 playback. Report a steady-state rate only after the receiver warmup succeeds. AGX utilization and VM counters in the Mac wrapper are machine-wide. Child CPU and peak RSS include sampling overhead. Do not publish the private state or enrolled geometry.
