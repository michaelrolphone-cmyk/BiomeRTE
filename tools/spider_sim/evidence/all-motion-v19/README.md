# Spider all-motion carpet qualification

**Fifteen of the sixteen requested motions pass the exact exported-playback simulation. Jump remains unqualified.** The delivered MB01 bank contains the fifteen passing motions. The complete sixteen-motion candidate, including the failed jump, remains available for inspection. **Performance on the physical spider is unverified.**

The work covers forward, backward, both sideways directions, both turns, and all nine finite poses and gestures. Travel now has measured foot release, achieved advance, and completed replants through lowering and the firmware return. Sleep and stand use explicit support and replant sequences. Acceptance measures the actual motion of the simulated robot, including contact between servo updates.

## Delivered files

| File | Contents |
|---|---|
| [Spider-All-Motions-Report.html](Spider-All-Motions-Report.html) | Offline report for all sixteen motions, including the failed jump and verified motion replays |
| [spider-qualified-15.mb01](spider-qualified-15.mb01) | Exact simulation-qualified bank; jump is absent |
| [spider-qualified-15.json](spider-qualified-15.json) | Readable definitions of those fifteen programs |
| [spider-qualified-15.qualification.json](spider-qualified-15.qualification.json) | Exact bank digest, coverage, source/runtime binding, and retained passing case results |
| [spider-all16-candidate.json](spider-all16-candidate.json) | Complete unqualified candidate, including the historical jump |
| [spider-all16-qualification.json](spider-all16-qualification.json) | Complete current qualification, including all failures |
| [Spider-All-Motions-Evidence.zip](Spider-All-Motions-Evidence.zip) | Current inputs, results, source archive, test receipts, and available historical evidence |

[REPRODUCE.md](REPRODUCE.md) gives the commands for the normal exporter and the exact saved source and selections. The all-sixteen export is expected to reject jump and produce no installable sixteen-motion bank.

## Coverage and outcome

Each action was checked on **13 declared conditions at both 1 ms and 2 ms integration**, with a 10 ms servo tick: five training conditions and eight verification conditions, for 26 checks per action. Conditions vary pile, friction, payload, actuator output, joint bias, geometry, and seams. These conditions were inspected during selection; this is regression qualification on reused conditions, not blind validation.

| Motion | Frames | Checks passed | In qualified bank |
|---|---:|---:|---|
| `forward` | 50 | 26/26 | Yes |
| `backward` | 50 | 26/26 | Yes |
| `shift_left` | 50 | 26/26 | Yes |
| `shift_right` | 50 | 26/26 | Yes |
| `turn_left` | 49 | 26/26 | Yes |
| `turn_right` | 49 | 26/26 | Yes |
| `jump` | 14 | **2/26** | **No** |
| `stand` | 13 | 26/26; **130/130 starts** | Yes |
| `lie` | 3 | 26/26 | Yes |
| `sleep` | 22 | 26/26 | Yes |
| `hello` | 11 | 26/26 | Yes |
| `fighting` | 21 | 26/26 | Yes |
| `pushup` | 8 | 26/26 | Yes |
| `dance1` | 18 | 26/26 | Yes |
| `dance2` | 33 | 26/26 | Yes |
| `dance3` | 34 | 26/26 | Yes |

The complete report contains **416 action/condition-resolution rows**. The fifteen-action bank retains **390 passing rows**, unchanged from that report, after checking identical source, runtime, robot, suites, programs, and stand-start dependencies. Stand's four additional starting postures are nested within each of its 26 rows. They are counted separately below. The compiled `zero` pose remains a supported-leg assembly-calibration reference and is outside the sixteen floor motions.

### Travel: measured progress and clearance

The six travel programs were evaluated through four cycles, their actual intro and bounded return, and the final hold. Each number below is the worst result for that measure across all 26 checks; the extrema can come from different conditions.

| Translation | Minimum signed progress | Minimum speed | Maximum cross/progress | Maximum absolute yaw |
|---|---:|---:|---:|---:|
| Forward | 148.182 mm | 9.238 mm/s | 0.33614 | 14.561° |
| Backward | 148.182 mm | 9.238 mm/s | 0.33614 | 14.561° |
| Left | 130.590 mm | 8.224 mm/s | 0.31696 | 14.744° |
| Right | 130.590 mm | 8.224 mm/s | 0.31696 | 14.744° |

Translation acceptance requires at least **8 mm/s** in the requested direction, absolute yaw below **15°**, cross/progress below **0.35**, successful foot clearance, and no failure. The speed and heading margins are modest, especially sideways. Both turns achieved at least **116.814°** in their requested direction with at most **22.204 mm** of drift; their gates are more than 35° and less than 60 mm of drift.

All **2,496 requested travel swings** completed and passed, with no excluded or unfinished swing. Across all six directions:

- The shortest continuous contact-free interval at least 3 mm above pile was **279 ms**, against the 100 ms requirement.
- The smallest height among the individual swing peaks was **22.457 mm above pile**. This is a peak statistic, not a claim that a foot stayed that high throughout its swing.
- The largest fraction of hip motion occurring below the clearance condition was **18.1677%**, below the 25% limit. Measurement continues through achieved lowering and replant.
- The smallest achieved hip advance was **35.9568°**, above the 8° requirement.

These statistics come from the per-leg events in [the complete qualification](spider-all16-qualification.json), with pile height subtracted from the recorded geometric toe gap.

### Stand: all 130 preserved starting states

The 13-frame, **7,500 ms** stand sequence passed 26 checks from each of **stand, lie, sleep, dance2, and dance3**. Each non-standing start was produced by executing the selected source program. Physical state and carpet anchors persisted into the recovery; the evaluator did not substitute a reset standing pose.

All 130 trials finished with **four foot contacts**. The largest final joint error was **3.9663°**. Every expected replanting foot achieved clearance and completed its replant, with no premature support transfer or unfinished lift. The shortest qualifying clearance interval for those feet was **958 ms**. The largest recorded tilt was **7.7476°**, and the longest low-support interval was **6 ms**. The generic travel-clearance fields are not the acceptance criterion for a stationary pose; stand has its own achieved-pose, release, settled-replant, and support checks.

### Jump remains open

The historical 14-frame jump passed only `train-hard` at the two integration steps: **90 ms** and **94 ms** of qualifying air. It failed the other 24 checks, including every carpet condition. It is retained in the complete report and excluded from the qualified bank.

The preserved investigation also includes the original **288 candidate evaluations**, **300 timing**, **432 stagger**, and **216 preload** comparisons. The later targeted work tested **16 preparation/timing variants across 96 case-resolution observations**. None passed its complete six-check screen. The final targeted comparison achieved its declared splayed preparation and a stationary **31.31–31.78° crouch**, yet both launch timings still produced zero qualifying carpet flight at both integration steps.

Flight requirements remained unchanged: continuous global contact loss above pile for at least 20 ms, at least 2 mm of COM rise from the original standing reference, at least 2 mm toe clearance during flight, and a stable landing. These failures do **not** establish mechanical impossibility or identify a measured hardware cause. No qualified jump replacement was selected.

## Exact source, runtime, and validation receipts

The final qualification used commit [`b76b605ce130729d9973910042efc43f9972b24b`](https://github.com/michaelrolphone-cmyk/BiomeRTE/commit/b76b605ce130729d9973910042efc43f9972b24b), tree `033de9991fea69fd499529926875ceeea19c0c37`.

| Receipt | Recorded result |
|---|---|
| Runtime | Python **3.12.16**, NumPy **2.5.5**, MuJoCo **3.17.0** |
| Full source gate | **110 tests passed**, exit 0; 158.391 s wall time; includes native C++ MotionEngine playback parity |
| Source binding | All **19 declared source fingerprints** unchanged before/after the gate and qualification |
| Archived source | All **83 source files** independently checked against their manifest and exact b76 Git blobs |
| Portable assembly | Archived source plus saved selections regenerated all sixteen programs exactly, without a Git checkout; assembly proof only |
| Offline replays | All **16** selected `known-v2-low-output`, 1 ms replays matched their recorded metrics |
| Final run | Completed with exit 0 in **912.209 s**; source unchanged |

The final simulator run executed locally after the native Mac provider became unreachable. This environment is explicit in both qualification receipts. The selected inputs and exact programs were preserved. The complete current results, helpers, and test receipts are included under `evidence/1-final-run/` in the evidence ZIP.

| Artifact or receipt | SHA-256 |
|---|---|
| Qualified fifteen-action MB01 | `efe77a7bd2049d640c094d5a6176b72c9a4c24b92a43b074cc12af2ef42b8b98` |
| Fifteen-action qualification | `59f02e8b11c7af8034b8502b92c8483dc310e7ddce7e2f3e7b492f9d9887015c` |
| Complete sixteen-action qualification | `18b2cd1df24c31274eaec68164611b322f0b0421f2a1d6f01039f4ee5e897c52` |
| Complete candidate's packed bytes | `382f44ce8c0876bda2553f0686d68b74bcbb844f38ec976d55c85764cddd842c` |
| `unit-tests.json` | `1b6facfa3f5aef15ffccfcf796928a659d8151ab5b56fc23920d369e0f945c61` |

The qualified bank uses **461/512 frames**, leaving 51 free, and occupies **4,902 bytes**. The complete unqualified candidate uses **475/512 frames**, leaving 37 free, and would pack to **5,042 bytes**. Capacity was checked without silently removing actions or resampling the selected programs.

## Evidence scope and remaining limits

**The current exact qualification, results, selected input configurations/states, and program definitions are complete locally.** Some comprehensive historical native evidence was not fully transferred: older named optimizer round files and the full failed-jump archive remain on the Mac. The delivered local jump package identifies its available readbacks and omissions. The comprehensive native jump archive was successfully built at **3,226,879 bytes**, SHA-256 `3cbb7068a5d5c88943ef75fc7f46e23e9345106fa381fbaa446fcd115ae347cd`; that receipt is not a claim that the full archive was delivered locally.

The four-leg, eight-servo model still uses unmeasured geometry, inertia, trim, actuator-response, and carpet-contact assumptions. No robot motion, bank installation, firmware flash, or provider deployment was performed. The work establishes a reproducible fifteen-motion simulation result, while physical carpet validation and a qualifying jump remain open in [PR331](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/331).
