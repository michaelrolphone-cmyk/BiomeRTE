# Jump remains open

**No carpet-qualified jump replacement was selected.** The latest investigation tested 16 declared variants across 96 case/resolution observations. None passed all six screening checks, so none advanced to the 26-case qualification suite. The accompanying archive preserves every variant and result, including failures during setup. These results do not prove that the robot cannot jump.

**Delivery scope:** the comprehensive native archive was successfully built on the user's Mac. Its transfer to this workspace has not completed because the original terminal provider became unreachable. A separate local package contains the verified readbacks and source files available here, plus the native build receipt and precise references to the remaining files. The local package's `README.md` lists that coverage.

## Preserved evidence

| Investigation | Scope | Recorded outcome |
|---|---:|---|
| v7 original search | 12 generations × 24 population slots = 288 candidate evaluations | Stored winner passed 2/10 training checks and 0/8 saved holdout rows |
| v8 timing comparison | 300 parameter candidates | All rejected by the low-output 2 ms screen |
| v9 stagger comparison | 432 parameter candidates | All rejected by the low-output 2 ms screen |
| v10 preload comparison | 216 parameter candidates | All rejected by the low-output 2 ms screen |
| v16 achieved crouch and timing | 8 variants × 6 checks = 48 observations | No variant passed the complete screen |
| v17 shallower achieved crouch | 4 variants × 6 checks = 24 observations | No variant passed the complete screen |
| v18b neutral replant before crouch | 2 variants × 6 checks = 12 observations | Replant released every foot but missed its terminal geometry on low output; no qualified jump |
| v19 selected splayed preparation | 2 variants × 6 checks = 12 observations | Preparation gates passed; both timings still produced zero qualifying carpet flight |

The targeted screen used `known-v2-low-output`, `known-v2-pile14`, and `train-hard`, each at 1 ms and 2 ms integration. Candidate evaluations, parameter comparisons, and case/resolution observations are different units. The counts retain those scopes.

The comprehensive native ZIP includes the complete v7 round files and configuration/state, all v8/v9/v10 scripts and full stage results, the original v8 trace, v15 preparation script/summary/programs, all 16 targeted programs and MB01 files, full targeted results and recorded traces, and exact relevant source snapshots. Its manifest verifies 300 payload files; the manifest is the 301st archive entry. Twelve larger original v15 traces remain on the user's Mac, with each exact path, size, and SHA-256 recorded in the native archive's `baseline-v15-external-traces.json`.

## What the actual motion explains

The prepared baseline really reached a stationary 31.125° crouch after an extra 2,000 ms hold. At the initial upward-velocity peak, 104 ms after launch, the COM moved upward at 251.966 mm/s but was still 7.111 mm below its original standing height. Actual knees later reached only −13.449° against the −26° extension request. The subsequent 2.423 mm COM rise did not release the feet above the pile.

The earliest tuck reversed actual knee motion at 128 ms. Its COM apex at 138 ms remained 2.158 mm below standing. At 267 ms the feet were still 4.808 mm below the pile while the body was descending. A coarser 2 ms run briefly produced 16 ms of air, failed stability, and did not reproduce at 1 ms. It was not selected. The shallower 15° and 20° preparations also reached stationary readiness before launch and still failed every low-output flight check.

The neutral replant was a distinct physical preparation test. Each foot actually cleared at least 3 mm above pile for 1,429 ms or more, but two terminal knees remained approximately −7.9° and −7.3° instead of −24°. This left a preparation confound. The final comparison used the exact selected 20° splayed sleep sequence and retained that hip geometry through launch. It passed its declared preparation gates, including the original 8° knee tolerance, and then achieved a stationary crouch of 31.31–31.78°. Both launch timings still produced zero qualifying air on carpet at both integration steps.

These observations resolve the tested preparation and timing explanations. They do not identify a proven hardware cause or rule out a different physical controller.

## Acceptance and provenance

Flight still required at least 20 ms of continuous global contact loss above the pile, at least 2 mm of COM rise relative to the original standing state, at least 2 mm of toe clearance during flight, and a stable landing. State and carpet anchors persisted through the composed preparations. Preparatory and recovery movements could not earn flight qualification. Masses, actuator limits, contact physics, and thresholds were unchanged.

The targeted experiments used source [54a1f00](https://github.com/michaelrolphone-cmyk/BiomeRTE/commit/54a1f00b8302a106b94f67fa1ed072048fedde8b); the earlier comparisons used [104f6a](https://github.com/michaelrolphone-cmyk/BiomeRTE/commit/104f6a0845a54c6f19c9e619645c9f6b45b9fcfc). The v7 run's ten stored source hashes match the archived 104f6a files. The selected sleep originated at [1e84d118](https://github.com/michaelrolphone-cmyk/BiomeRTE/commit/1e84d118c2b7807f49f39993025c8e5071567d99), and stand recovery at [d8614e40](https://github.com/michaelrolphone-cmyk/BiomeRTE/commit/d8614e40d7a4df55f2df5e240d615b36072460a7). The later unified source [59c4bcf0](https://github.com/michaelrolphone-cmyk/BiomeRTE/commit/59c4bcf0c737c723b88bb9dd1807b15a69294b86) is not substituted for the actual diagnostic source.

Robot geometry, inertias, trims, actuator performance, and carpet interaction remain unmeasured priors. No robot motion, firmware flash, or motion-bank installation occurred during these experiments. Jump remains an explicit open item in [PR331](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/331).

Comprehensive native archive, not yet transferred: `spider-jump-failed-evidence-v20.zip`

Size: **3,226,879 bytes**

SHA-256: `3cbb7068a5d5c88943ef75fc7f46e23e9345106fa381fbaa446fcd115ae347cd`
