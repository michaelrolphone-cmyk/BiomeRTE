# Authored article qualification

## Live quilt migration

The current source renderer advances the quilt with the same triangular shell and integration transaction as loose panels. Its four-node material grip, signed rest curvature and trim bindings remain intact. The original catalogue lists 1.83 kg for rigid handling. The shell integrates the assumed 0.55 kg/m² over the actual reference surface, giving 2.131654 kg. Neither value is a measurement. See [Room fabric](ROOM_FABRIC.md) for restart and support assumptions.

The comparison uses a cold authored grid, the catalogue supports and 45 intervals of 1/45 s on Linux with Node 24.24. The pull raises a four-node grip by 12 mm per interval for 15 intervals and releases it for the remaining 30. This is a prescribed material handle with no traction cap. It does not measure the articulated hand. Times are single runs under variable concurrent load. Each solver uses its own environment. Both use the candidate collision bounds for vertex overlap and the common shell for energy. The former grid has no branch memory, so its strain energy is evaluated with zero history. The overlap check misses face interiors, self-contact and the visible trim.

| One second | Gold 9853180 drape | Shared drape | Gold 9853180 pull | Shared pull |
| --- | ---: | ---: | ---: | ---: |
| Peak support overlap, mm | 25 | <0.001 | 25 | <0.001 |
| Peak axial extension | 174.76% | 17.05% | 175.18% | 32.62% |
| Peak bending energy, mJ | 6.725 | 2.340 | 7.396 | 4.015 |
| Final membrane energy, J | 562.221 | 0.0484 | 579.221 | 0.1362 |
| Maximum grip error, mm | — | — | 2.00 | 6.67 |
| Median interval, ms | 20.3 | 685.8 | 29.5 | 458.1 |
| p95 interval, ms | 48.1 | 2419.1 | 64.5 | 7859.2 |

The initial support correction moved a vertex at most 19.869 mm and added 0.029344 J before the first dynamic step. The subsequent drape had zero summed positive work residual. The pull reached 175.52 mm versus 178.10 mm previously and left 0.026605 J of unresolved work. Its 541 substeps and 609 bisection retries make interactive throughput a significant open issue. Neither run met the twelve-step sleep criterion by one second. Extending the shared drape to 120 intervals (2.667 s) left 9.06 μJ kinetic energy and still missed that criterion. These results do not qualify physical equilibrium or material fidelity.

Run the comparison from the candidate provider directory. Set `GOLD` to the provider directory in a separate checkout of 9853180 with its dependencies installed.

```sh
node benchmarks/unified_quilt.mjs 45 "$GOLD"
node benchmarks/unified_quilt.mjs 45
node benchmarks/unified_quilt.mjs 45 "$GOLD" pull
node benchmarks/unified_quilt.mjs 45 . pull
node benchmarks/unified_quilt.mjs 120
```

## Historical detached experiments before the live migration

The following results describe the earlier compatibility solver and support geometry. Direct cutting of the live authored trim still requires a topology-aware rendering handoff.

## Quilt

`Sheet.workshopCandidate(id, shapes)` inspects the original 17 × 19 grid and
returns a detached record only when it finds no active grip or support conflict.
It uses the stored position and previous position at 1/45 s. For the legacy
grid, the original XYZ file supplies the reference shape. The median-arc chart
addresses locations and the print. A supplied metric pattern keeps its own
chart. The original 576 triangles cover 3.875734 m² and weigh 2.131654 kg at
the assumed 0.55 kg/m². Altering width or length changes local rest dimensions
and preserves mass. The check cannot establish whether an already deformed
save has a physically correct stress history.

The previous independent shell trial had two distinct sources of artificial
work. The smallest triangle altitude at the folded fringe is 7.573 mm. A
20 mm barrier between nearby material features tried to force the mesh apart
even in the exact authored shape. The solver now evaluates the distance between
the original material features, including changes of nearest point. Connected
neighbors retain the smaller intrinsic clearance if necessary. For separate
preloaded folds the required clearance grows with opening until the full
barrier applies. The local rule prevents a short edge from being progressively
stretched to 20 mm at each impact. A self-contact test in the reference pose
went from 16 vertex–face and 15 edge–edge corrections to zero.

The bed also has overlapping collision proxies. At initial placement, the
mattress intersects 28 nodes, the bed 23, the teal pillow 15 and the two
nearby pillows four each. Some nodes occur in multiple counts. The greatest
single projection is 80.75 mm. The detached candidate refuses this placement
and leaves the original sheet and grip intact. The diagnostic below deliberately
runs a **copy** with these incompatible constraints to quantify the problem.

The matched runs used Node 24 on Linux, the same authored coordinates and the
common Workshop integration at 45 Hz. Both sides test the intrinsic shell
on a detached copy. The deployed live quilt uses its compatibility solver.
Elapsed times are single process samples under variable load.

| Experiment | Gold `ac1f4f0` | Candidate |
| --- | ---: | ---: |
| Self-contact alone, final membrane energy | 202.848 J | 5.94 × 10⁻²⁸ J |
| One step in overlapping bed, excess energy | 310.480 J | 117.014 J |
| Same bed step, adaptive retries | 74 | 27 |
| Seven free steps, peak total including release | 233.926 J | 11.028 J |
| Seven free steps, retries | 804 | 0 |
| Seven free steps, elapsed time | 55.33 s | 0.197 s |

A separate 24-step drop (0.533 s simulated) retained every triangle. The
following tests used the same candidate and both started at 11.02755 J. The
rail is a static capsule with a 40 mm radius removed halfway through the run.
The floor remains present throughout.

| Support | Frames touching any support | Accepted substeps | Retries | Positive residual | Final energy | Wall time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Floor | 17 | 784 | 260 | 0 J | 2.089 J | 9.63 s |
| Rail then floor | 21 | 676 | 217 | 0 J | 3.581 J | 8.34 s |

The positive residual uses the solver's numerical tolerance. These steps are
expensive and the panel is still moving. The measurements do not establish
convergence, correct dissipation or equilibrium.

The native blade subdivision interpolates rest XYZ, print UV and both position
fields. It transfers relaxed strain to each child face. The server validates
the inherited chart against the source triangles and checks area in XYZ.
A direct Workshop cut across the complete quilt yielded two pieces, accepted
by the World and reloaded from a temporary SQLite database. Tests reject a
translated or missing reference shape. There was no articulated scissors
command in that geometry test. The current code does not rebind authored
fringe and trim to a changed grid or convert a four-node legacy grip.
Those cases still require coordinated handoff before any live migration.

## Pleated overskirt

The metric path now conserves the original unscaled dynamic node masses and
relaxation history across a resize. It changes the current offsets around the
waist, sweeps the moving fabric against the posed skin and distributes motion
of the sewn edge across the physical substeps. The native occupancy sweep
clips long paths to the bounds of the grid while retaining the original sample
spacing and first entry. A numerical test exercises both traversal directions
and a miss. This addresses a possible unbounded traversal. The original Mac
stall has no matching trace to establish its cause.

The test uses the existing 72 × 12 pleated pattern generator, CourtTennisSkirt
material and native garment barrier with a synthetic moving frustum and a
cylindrical source panel. It exercises ten 1/30 s frames per fit in order.
Only the benchmark process selects metric mechanics. The render mesh contains
1,728 triangles with a duplicate seam column.

| Width, length, depth | Minimum visible triangles, gold → candidate | Peak radius about origin, gold → candidate |
| --- | ---: | ---: |
| 1, 1, 1 | 1,728 → 1,728 | 216.5 → 216.5 mm |
| 1, 2, 1 | 1,728 → 1,728 | 192.7 → 202.4 mm |
| 0.5, 2, 0.5 | 1,725 → 1,728 | 276.3 → 187.3 mm |
| 2, 0.5, 2 | 1,728 → 1,728 | 447.9 → 523.0 mm |
| Return to 1, 1, 1 | 1,663 → 1,728 | 585.2 → 234.5 mm |

Both runs gave zero duplicate-seam gap and zero measured radial vertex
overlap inside the frustum's vertical span. This test misses face-interior
crossings and motion outside that span. The very wide fit produced a larger
peak radius and needs further work. The enrolled body, anchor toggle, garment
layering and hand pulls must still be tested before selecting this path.
The periodic seam also needs a continuous cutting chart before it can be
edited in the Workshop.

## Reproduce

From `providers/room-resident` with dependencies installed, run the following.
For the gold comparison, copy the two benchmark scripts into an isolated
checkout of `ac1f4f087d9225a4a6c46fbd7b84d3671fc8b07f` and run there.
The baseline comparison used the default argument to the first script.
The optional argument adds the dynamic floor and rail tests.

```sh
node benchmarks/authored_articles.mjs
node benchmarks/authored_articles.mjs 24
node benchmarks/garment_metric.mjs
node --test tests/authored-articles.test.mjs tests/garment-metric.test.mjs
PYTHONPATH=.:tests python3 -m unittest test_authored_articles
```
