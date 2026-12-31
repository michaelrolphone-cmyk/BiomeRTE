# Native articulated contact and energy recovery

PR [362](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/362) · [exact source inventory](benchmarks/results/native-skin-inventory.json) · [prior M2 trial](ATTENTION_LOD.md)

**The three-per-second goal was missed.** One accepted 22.22 ms update took 936 s in the four-lane run and 1,226 s in the single-lane diagnostic run. Neither produced a completed warm interval by the first collection. The M2 measurements below separate restored clothing from the small moving-surface control. The active resident was never used as a test driver. No live catalog was installed.

## Which state was measured

The 60 mm trial in the prior report started at quilt sequence 177323 and wardrobe digest `6bafef6f…`. The complete 3,496.805 s attempt accepted zero intervals. The first chart had a 1.219e-7 J local residual with zero body, self and interarticle crossings. The dense rejection recorded 11,122 attempts and 158,490 sweeps. The receipt has no per-owner energy attribution. It cannot identify which article caused either rejection. Dividing those seconds by the number of proposals would give a misleading update rate.

The [independent shutter audit](CAPTURE_MAC_RECOVERY.md) at that digest found 10,293 thickness violations, up to 76.045 μm, despite zero raw crossings. A pre-existing offset corrected as actual motion incurs a kinetic cost proportional to the squared correction divided by the squared interval. Shortening the interval can therefore make convergence worse. The shutter's static reconstruction is isolated from live motion. We did not substitute it for a step. It establishes that the original boundary had a geometric deficit, but does not apportion the failed dynamic work between garments.

The [new read-only Mac backup](benchmarks/results/native-skin-m2-support.json) had an idle clock and digest `f16b01fad30f3c669b610388b31666d185a7d2af0c44dfd5612539cec25e8a3f`. Its enrolled support measurement below uses the same 60 mm request. Each column counts distinct vertices for that cause. Causes overlap.

| Article | Protected / authored | Strain | Direct skin | Extra ring | Motion | Fold | Boundary | Reduced faces / authored |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Ivory | 2,391 / 4,198 | 1,263 | 1,493 | 198 | 0 | 407 | 480 | 5,094 / 7,920 |
| CloudSweaterShorts | 16,944 / 17,279 | 16,711 | 5,869 | 495 | 420 | 1,869 | 384 | 33,914 / 34,176 |

This checkpoint protects 98.06% of shorts vertices. On 21,466 extending and 7,947 compressing interior edges, the current length differed from its rest chart by more than half a material thickness. Both endpoints receive protection. Strain alone accounts for 9,225 vertices. Direct contact alone accounts for 64, and extra support alone for two. The set includes measured deformation, even if a uniform strained region might eventually admit accurate coarse representation. A candidate box by itself does not set a contact rank. The audit supplied no gaze or manual target. It added no velocity protection. Maximum previous-sample mapping error was 0.052 mm. Setup took 804 ms for Ivory and 1,411 ms for the shorts in this single pass. These are preparation times at a different checkpoint from the 99.2% result.

## Enrolled qualification boundary

The [enrolled M2 receipts](benchmarks/results/native-skin-enrolled-m2.json) come from two isolated runs of the same 60 mm request, each asking for three real updates from the same private backup. Both passed the first endpoint and advanced the material checkpoint by 1/45 second. The first update includes retry costs and excludes restore. The two low-priority processes overlapped. There was no completed match against the installed CPU catalog on the same frozen state. These rows cannot measure thread scaling or establish a speedup against the earlier rejected digest.

| First physical update | 5cc8a81 · four threads | 1df8905 · one thread, energy trace |
|---|---:|---:|
| Wall seconds | 935.902 | 1,225.890 |
| Simulated seconds per wall second, first only | 0.00002374 | 0.00001813 |
| Unresolved J | 0 | 0 |
| Body / self / interarticle crossings | 0 / 0 / 0 | 0 / 0 / 0 |
| First rejected proposal, attempts / sweeps | 4,450 / 59,514 | 4,450 / 59,514 |
| Skin solve in rejected proposal, seconds | 407.085 | 519.222 |
| Skin preparation in rejected proposal, seconds | 14.519 | 22.654 |
| Successful local proposal, attempts / sweeps | 1,307 / 16,686 | 1,307 / 16,686 |

At collection on December 29 at 01:53:37 UTC both runs had only a policy and one accepted update recorded. Neither had returned its second interval. The one-thread replay had been running for about 64 minutes, including startup and recovery. Warm ms per acceptance and warm simulated seconds per wall second were **not measurable** from that partial window. No unfinished attempt was credited. Peak reported extension was 0.1860 for the upper garment and 0.7536 for the lower. The observed high strain requires separate fit review even though this endpoint passed the existing energy and crossing tests.

### Where the time and energy went

Across 15,921 logged trials up to collection, 15,832 ran on upper-garment charts (5,130–7,920 faces) and 89 on lower-garment charts (33,722–34,176 faces). This includes work on the incomplete next update. The 5,130-face top alone consumed 4,450 trials. Vertex protection on the shorts does not explain this retry volume. These face counts describe the actual changing charts. The idle support measurement above had no dynamic focus or current-motion demand.

The top's first six-pass trial on the first 1/32 of the interval gained 33.264 J beyond work. Membrane energy increased 33.256 J. Face 482 alone increased 33.28 J, partly offset elsewhere, and all three of its vertices had skin contact ranks. Its peak stress component reached 345,567 N/m. The maximum hinge increment was 0.000238 J at hinge 779. Kinetic energy increased 0.00746 J, gravity changed by −0.0000231 J and skin work was bounded by 0.0000561 J. Skin reaction was 75.1 N. Seam and grip potential changes were zero in that trial. A welded seam can still carry membrane stress.

Twelve passes left +29.574 J and 24 left +31.743 J. Halving the interval still left +26.566 J. These first retries used zero cached prefix sweeps. The maximum observed rejected-trial excursion reached +14.02 MJ on the same chart, with +6.48 MJ on face 197, again with three skin-ranked vertices. This is numerical divergence. These forces and energies are rejected internal states, never reported as accepted sensation. The evidence identifies an unstable local membrane response coincident with contact. It cannot distinguish a bad contraction from a particular projection or constraint ordering, or attribute the historic 177323 failure. The rejected skin stage alone took 42% of the entire one-thread update. The largest opportunity is to avoid repeatedly projecting the unstable chart.

| Behavior | Checked here | Outstanding |
|---|---|---|
| Current fit and idle standing | Isolated M2 restore path, per-cause support and trial instrumentation | Repeated accepted intervals and a current-source matched control |
| Original and resized fit, walking, bending | Construction, fit and checkpoint tests where assets were available | Enrolled before/after motion with exact matching fit and history |
| Hand, grip, release and layers | Moving skin, capsule, seam, slip and work tests below | Enrolled gesture, tactile location and freshness across a real change of grasp |
| Sleep, attention and capture | Focused regression tests and unchanged visual consumers | Full room wake from incidental contact in both detail policies |
| Execution hosts | Portable Linux and Mac, CPU scheduling equivalence | Device-resident CUDA parity and warm timing on an available host |

Re-run with a private pre-action backup for each scenario. The driver samples the retained trajectory and rejects a mismatched digest, clock, epoch, action, numerical fallback or positive local residual. A resize requires its own physically accepted material state. Reusing the old state with a different fit would invalidate the comparison. Never interpret an exhausted trial or a UI refresh as progress.

### Follow-up geometry check

Inspection after the trace showed that the reduction caller supplied the accepted positions but the reducer ignored them. A collapse could satisfy the flat reference check while cutting across a crease. In 286186b, a contraction must preserve the orientation of each surviving draped face. It must also reconstruct the removed point within half the physical layer thickness in material coordinates. Interior diagonal flips check the draped orientation as well. This test uses the same physical distance scale as the history check and leaves the published chart and velocities intact on rejection. A flat chart still reduces, a displaced crease retains its site, and a reversing contraction must select a safe alternative. These regressions passed locally. **No M2 timing or cure of the measured instability is claimed for this later guard.**

## Native changes

* The same authored skin tree serves all garments in an immutable body interval. Each cloth point, cloth edge and reverse skin point keeps an ordered span of possible leaves. A query can reuse its span only while the current box fits. Reverse queries reopen where a changed cloth triangle can introduce a candidate. Each candidate still needs an exact swept overlap. A query margin of one quarter of the collision radius controls reuse only. Repeated queries reuse their assigned slots. A saturated buffer grows before projection if the numerical budget permits. Otherwise the independent ordered traversal handles the whole sweep.
* A time-zero contact caches its normal and barycentric coordinates within a matching start sample. A body revision, subinterval change, material start change, signedness, orientation or radius change invalidates that reuse. Travel, sliding friction, depth, reaction, work, touch rank and moving time of impact are evaluated on the current trial. No prior force or tactile report is replayed.
* CPU and CUDA use the same SkinPair addresses, projection and dependency rule. A later constraint must wait for each earlier writer on a common movable cloth node. The CPU can project independent runs with a persistent pool. Ranks and binary64 work still fold in the original order. The existing CUDA device queue and ownership protocol stay in place. No new network exchanges, kernel offload service or rental. Four CPU threads sometimes cost more than one, so an unset ROOM_SKIN_THREADS selects one. The CUDA path was not timed here.
* Native attempts can extend the same spatial solve when the previous sweep prefix is identical. A pass-dependent contact schedule, deferred ordering or lost pending state forces replay. Rewinding restores the saved boundary. A rejected candidate is never the next accepted clock. A deepest leaf no longer repeats its identical completed search.
* For preferred spatial retries with skin on every sweep, the Mac launcher enables a per-vertex positive directional block after the first measured positive residual. It keeps mass and hinge stiffness, projects membrane stiffness into each incident face's current tangent plane and solves the 3×3 system. A nonfinite or non-descent direction falls back to the scalar path. The original energy, line search, subdivision, external work and endpoint checks decide acceptance. Reusing a factor across a changed tangent frame would be unjustified.
* The binding search skips groups whose UV bounds cannot contain the query, preserving triangle order at ties. A [synthetic dense chart](benchmarks/results/sewn-chart-query-linux.json) gave the same binding digest and median setup 1,659 → 116 ms. Visual topology, refined captures, sleeping island ownership, resident decisions and Android control are untouched.

## Portable checks

[Full moving-patch results](benchmarks/results/native-skin-coherence-linux.json) use changing endpoints, a local motion outside the query margin, changed starts, radius changes and moving body intervals. Each window is 18 sweeps. Cold storage allocation is separate. The table gives medians over six subsequent windows. The SHA-256 digest covers every binary64 point, touch rank, force, work and signed work across all seven windows. All three execution policies matched at each pitch.

| Body cells per side | Ordered ms | Cached one thread ms | Cached four threads ms | Ordered → cached tree visits | Initial projections reused |
|---|---:|---:|---:|---:|---:|
| 24 | 45.94 | 38.18 | 46.44 | 824,792 → 344,555 | 28,665 |
| 48 | 63.79 | 61.10 | 68.42 | 1,274,192 → 463,540 | 44,459 |
| 96 | 131.44 | 127.00 | 119.06 | 2,556,874 → 1,095,629 | 71,570 |

The densest one-thread run spent 92.39 ms in projection and 33.59 ms in search. No cached case fell back. These measurements include neither a full constitutive solve nor physical clock acceptance.

[Strict Linux release](benchmarks/results/skin-release-profile-linux.json) used the original f435113 worker and the revised worker on identical 32-face sewn patches, signed and unsigned moving skin and two self-contact schedules. Cold impact state matched. The baseline first release failed each time at +5.6347264e-9 J local unresolved after 2,888 trials and 27,912 sweeps, despite zero crossings. All four runs stopped there. Warm attempts took 3.752 s with zero acceptances. The revised first releases took two trials, 12 or 18 sweeps. Eight of eight warm steps passed in 34.199 ms, averaging 4.275 ms per acceptance and 0.975 simulated seconds per wall second at 1/240 s per step. Every accepted step had zero unresolved work and zero raw crossings. The 0.000922 N contact on nodes 7, 12 and 13 cleared on release. This tiny fixture cannot establish a room update rate.

For the signed, every-pass first release, the original recorded 60 buffer allocations and 24,460 bytes. The candidate recorded 11 allocations and 1,988 bytes, 1,020 queries, 935 cache hits, 60 exact candidates, 36 edge pairs and 24 reverse pairs. The nested native profiler reported the following costs in ms. Parent inclusive costs overlap child costs.

| Function | Calls | Inclusive | Exclusive |
|---|---:|---:|---:|
| Outer interval | 1 | 0.842 | 0.006 |
| Trial | 2 | 0.835 | 0.004 |
| Self contact | 12 | 0.537 | 0.527 |
| Constitutive descent | 12 | 0.238 | 0.085 |
| Line search | 12 | 0.153 | 0.153 |
| Skin contact | 12 | 0.030 | 0.030 |

Self contact led this successful small release. The old rejected M2 trial spent 2,006.765 s in native skin. It would be incorrect to extrapolate the new dominant cost on that machine from this release alone.

### M2 control on identical moving patches

The [M2 release receipt](benchmarks/results/skin-release-profile-m2.json) uses the active CPU numerical source fb7aeaf for the control and 1df8905 for the candidate. The same JavaScript driver stopped each sequence at the first rejected step. Initial impact states were identical. The work was low priority and overlapped an isolated enrolled replay. The wall times are descriptive.

| 32-face release test | Active source | Candidate |
|---|---:|---:|
| Initial impact range, ms | 2.749–30.751 | 1.536–20.664 |
| Warm steps accepted / attempted | 0 / 4 | 8 / 8 |
| Total warm wall, ms | 2,420.964 | 16.186 |
| Warm ms per acceptance | Undefined | 2.023 |
| Simulated seconds per wall second | 0 | 2.059 |
| Last sequence, first release trials / sweeps | 2,888 / 27,912 | 2 / 12 |
| Same release, unresolved J | 5.635e-9 | 0 |

For that candidate release, self contact took 0.1495 ms inclusive and 0.1374 ms exclusive in 12 calls. Descent took 0.0898 / 0.0586 ms in 12 calls. Each of 12 line searches and skin calls contributed to totals of 0.0312 and 0.0194 ms respectively. The control took 753.2603 ms inside 2,888 solves. These are full **patch** timings. They do not include the enrolled body, authored garment or room update.

### Coupled seam, hand and layer checks

Two eight-face layers with an articulated hand capsule, moving closed skin, seam and slipping grip were tested at seven incoming velocities and two seam slacks. Every continued result matched its full restart under the **same** descent policy. The comparison included preceding and current positions, material history, contact owners and indices, link reactions, all trial energies and the final proposal. Only prefix and sweep counters were excluded. Across all trials the largest energy accounting discrepancy was 6.78e-21 J.

| Policy | Trials | Full restart sweeps | Continued sweeps | Positive residuals / 14 |
|---|---:|---:|---:|---:|
| Scalar | 2,081 | 3,919 | 2,445 | 7 |
| Directional retry | 1,117 | 2,574 | 1,478 | 6 |

A positive local residual still fails the work criterion. No warm room time was credited for these proposals.

## Reproduction

Run inside providers/room-resident with pinned dependencies and a C++17 compiler. The old tree is used for the control only. The driver always executes the same current JS endpoint checks.

```sh
ref=$(mktemp -d)
git -C ../.. archive f435113:providers/room-resident native/textile_gpu | tar -xf - -C "$ref"
python3 benchmarks/skin-release-profile.py --baseline-source "$ref"
python3 benchmarks/native-skin-coherence.py
node benchmarks/sewn-chart-query.mjs 96 5
PYTHONPATH=.:tests python3 -m unittest test_native_coupled_retry test_native_skin_lod test_native_skin_islands test_native_spatial_retry test_native_retry_custody test_native_outer_receipt test_native_contact_sparse test_native_ordered_graph test_device_outer test_device_interval_guard test_textile_gpu_guard
node --test --test-concurrency=2 tests/{body-tactile,body-tactile-spatial,physical-sleep,physical-attention,sewn-drape-reduction,capture-contact,capture-material,native-contact-client,retained-capture-source,accepted-capture-boundary,sewn-chart-query,physical-lod,adaptive-checkpoint,adaptive-garment,native-outer-retry,paired-branch-contact,garment-contact,garment-metric,native-fitted-lower,wardrobe-textiles,wardrobe-fit-native,ivory-cloud,ivory-pattern,ivory-current-enrollment,cloud-shorts-pattern}.test.mjs
```

Linux ran 123 passing JS checks with 15 skips and 29 passing Python checks with three platform skips. Separate island checks used one, two and four lanes. Enabling the new directional method globally changes the trajectory relative to the legacy JS scalar oracle in device-skin.mjs by 3.76e-7 m at its first mismatch. The raw executable keeps scalar descent by default. The local CPU launcher enables the directional retry with existing validation. Use TEXTILE_NATIVE_BLOCK_RETRY=0 to compare scalar descent, TEXTILE_NATIVE_REPLAY_PREFIX=1 to force complete restarts and ROOM_SKIN_COHERENCE=0 for serial traversal.

## Isolated M2 procedure

Use a private frozen SQLite backup containing the accepted state, matching portrait and CPU catalog release descriptor. The browser and CPU service need the same durable source. The 0978e3a1 control uses the exact browser and native source of the earlier 177323 report. The active numerical catalog also has a separate source attestation fb7aeaf. They differ in ordered self-contact. Do not silently treat these two controls as identical.

Run these commands at the repository root on the Mac. Use an empty private work folder. Set MODULES to the installed, pinned node_modules directory and ROOM_DATA to the private backup. The procedure leaves the live owner and its data untouched.

```sh
set -eu
umask 077
work=$(mktemp -d)
base=0978e3a1154c04fca0c17e9d78956d80b96b793c
candidate=1df89056b23ec7c29012455f297439f3a6593b78
mkdir "$work/control" "$work/revised" "$work/active"
git archive "$base":providers/room-resident | tar -xf - -C "$work/control"
cp -R "$work/control/." "$work/revised/"
git archive fb7aeaf:providers/room-resident native/textile_gpu | tar -xf - -C "$work/active"
git archive "$candidate":providers/room-resident native/textile_gpu textile_gpu.mjs \
  textile_cpu_local.py textile_session_worker.mjs benchmarks/attention-support.mjs \
  benchmarks/attention-wardrobe.py benchmarks/attention-wardrobe.mjs \
  benchmarks/skin-release-profile.py benchmarks/native-spatial-retry.mjs \
  tests/test_native_spatial_retry.py | tar -xf - -C "$work/revised"
git diff 1f65611 df1f9ab -- providers/room-resident/web/physical_lod.js \
  providers/room-resident/web/wardrobe_textiles.js | (cd "$work/revised" && patch -p3)
for side in control revised; do
  ln -s "$MODULES" "$work/$side/node_modules"
  (cd "$work/$side" && PYTHONPATH=.:tests python3 benchmarks/attention-wardrobe.py \
    --data "$ROOM_DATA" --count 3 --spacing .06) > "$work/$side.jsonl" || echo "$side did not qualify" >&2
done
(cd "$work/revised" && python3 benchmarks/skin-release-profile.py --baseline-source "$work/active")
(cd "$work/revised" && PYTHONPATH=.:tests python3 - "$ROOM_DATA" <<'PYCODE'
from pathlib import Path
import sys, subprocess
import runpy
freeze = runpy.run_path('benchmarks/attention-wardrobe.py')['freeze']
saved, _, _ = freeze(Path(sys.argv[1]), 3)
subprocess.run(['node', 'benchmarks/attention-support.mjs', '.06'],
               input=saved['blob'], text=True, check=True)
PYCODE
)
```

To include the later geometry check, also apply the diff from f4dd677 to 286186b for web/wardrobe_textiles.js with the same patch command. Keep the 1df8905 path for reproduction of the enrolled trace. Use a separate diagnostic run with TEXTILE_NATIVE_HOST_PROFILE=1 and TEXTILE_NATIVE_ENERGY_TRACE=1, redirecting stderr to a private regular file. For a cumulative host row at each trial boundary, overlay native/textile_gpu/outer_interval.hpp from c97f8ca on the revised side before starting. The additional row includes open timing scopes since the last host report. Each stage lists calls, inclusive ms and exclusive ms. Subtract consecutive rows in the same window to obtain incremental costs. Each trial emits per-owner membrane, hinge, kinetic and gravity changes, peak element indices, reaction and work, seam and handle terms and line visits. A select record replaces the selection at its slot and invalidates later slots. Read the outer record before aggregating. Diagnostic traversal changes wall time. The nested host profile includes buffer allocation counts and bytes, excluding standard-library and driver allocations. The skin iteration counter is specific to signed CCD. For the latest catalog control in a full browser comparison, use its native directory with the corresponding compatible JS and Python bridge and rebuild the local catalog. Never install a test catalog over the running one.
