# Ivory and CloudSweaterShorts, construction 1

**Qualification remains open.** The enrolled state and authored assets are unchanged. This PR adds one opt-in construction for `Custom~Ivory~CloudSweaterShorts`. No other selection requests the patterns. The enrolled Mac accepted six standing frames with no crossings. The first took 13.11 seconds and the next five took 17.36 seconds in total for just 25 ms of simulated time across all six. Walking, sitting and adjustment timed out well before completion. Rendered frame rate was not measured.

## Reversible selection

Use `withOutfitPattern(savedState)` from `web/ivory-cloud.js` on a copy of the saved state for an offline replay. Pass `false` as the second argument to remove that selection. The function preserves unrelated attributes and all fit entries. It refuses a different outfit or an unknown version. Removing the version restores the original meshes, sources, render materials and solver inventory. An outfit change or staged layer change leaves this construction. Existing save files need no conversion. The selection is a state-level interface. No control or new default was enabled in the live room.

The saved posture was standing, with no additional native pose array in the snapshot. Width, length and depth were (1, 0.5, 1) for Ivory and (1, 1, 1) for the shorts. The dressing block is captured on first enrollment and reused across changes of pose and scale. First enrollment from a different initial posture remains unqualified. Regrading starts a new assembly. No trajectory or force comes from the fitting controls.

## Source diagnosis

The owner counted 3,215 body crossings at the preferred length, 2,761 away from the transition. At full length these rose to 3,419 and 3,004. The counts rule out the half-length choice as a sufficient explanation. They are retained as supplied. The new all-face audit counts intersecting triangle pairs and does not apply a transition mask.

* The source consists of a 4,480-face tank with two 640-face bound edges and two 240-face tapes. Using the highest side extent as an armhole puts material into the upper arm. The first measured recut crossed the enrolled body 403 times before gravity. In a controlled armhole sweep, moving the side join down by 0, 15, 25 and 35 mm from the lowest tape attachment produced 198, 107, 12 and 0 crossings. The final cut derives that depth from twice the tape width, leaving the original length reference independent. Measuring the front length vertically alone also underestimates the distance over the bust.
* The slate bottom maps through Blush to the native Lime chart. Its two 96-column, 64-row leg grids extend to the waist, with separate 192-face hem strips and a 4,896-face band. Each leg has 12,096 faces. The source cross-leg sewing changes along the medial arc. The fitted chart and sparse binding hazards are documented in [LOWER_CONTACT.md](LOWER_CONTACT.md). Treating both legs as complete tubes above the crotch duplicates the inner walls. The new block uses a single joined seat above a four-panel fork. A first draft that already cleared the skin stored 28.80 J of membrane energy and peaked at 152% extension. A sharp change in longitudinal and transverse distances near the fork was still loading the material.
* After correction, contact can still inject local work or require repeated subdivision. We report these failures separately from initial crossings. No runtime path for this version removes triangles, masks a seam neighbourhood, applies a body anchor or corrects the display after the fact.

## Pattern and joining

![Eighteen metric pattern charts in the half-length standing grade](ivory-cloud-pattern.svg)

The outlines come directly from each panel's boundary edges in the flat material chart. These describe simulation seam lines. Printing them for fabrication would require seam allowances, grain and notch markings, and a physical fitting.

All measurements below are in the local enrolled rig frame. Cut dimensions, station data, seam lengths, material readings and check receipts are in [the measurement record](benchmarks/results/ivory-cloud.json). It contains no portrait, database or vertex dump.

| Standing tape | Girth in mm |
| --- | ---: |
| Chest at underarm | 722.16 |
| Waist at casing | 607.54 |
| Hip at middle height | 785.49 |
| Leg openings on body | 457.11 and 456.87 |

The pattern interface returns panels, flat metre coordinates, initial 3D placement, material identity and explicit paired stitch paths. The body is measured in horizontal and sagittal sections. Depth and width grade the corresponding contributions to tape length. Length grades the cut from its retained datum. A change in posture never replaces a face's material chart.

**Ivory** uses front and back jersey panels, two straps and two joined hem binding strips. Strap widths are 17.52 mm. Their flat lengths are 226.73 and 228.57 mm. The 13.08 mm binding terminates at the owner's hem height of 1.13076 m. The front balance allowance tapers to zero at the sides. The four boundary loops are the hem, neckline and armholes.

**CloudSweaterShorts** uses cotton front and rear panels on each side, four elastane casing sections and four cotton turnbacks. The rise below the band measures 167.52 mm, and the inseam measures 49.62 mm. The curved fork includes separate front and rear extensions. The waist tapers from negative ease to the eased hip seam. Nominal cotton hip and thigh allowances are 2% and 4.5%. The turnbacks fold 9 mm inward and are sewn through the panel interior with 1 mm thread spans. The three boundary loops are the waist and two legs. Slate and trim use the existing look's colors and grain. Appearance has not been checked against a live rendered view.

| Construction | Free nodes | Faces | Permanent joins | Interior thread links | Maximum paired rest-length difference |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ivory | 4,032 | 7,672 | 12 | 0 | below 0.001 mm |
| Shorts | 16,703 | 33,024 | 22 | 192 | 0.0903 mm |

Seam notches share degrees of freedom. Face-specific warp, weft, shear, density and bending data survive the join. The two sides of the folded hems remain separate interacting surfaces. A free starting loft is relaxed against the common material energy before the first gravity step. Only that starting search has a displacement budget of twice nominal thickness. It has no effect on run-time motion. Static preparation checks body, cloth and thickness contacts. The shared integrator evaluates the full inertial, rate, membrane and bending objective over all adjacent faces before accepting a simultaneous update. The existing collision, actuator, seam, work and rollback machinery remains active. The independent endpoint audit runs inside the transaction. A rejected trial cannot publish its geometry. Room-space writeback also checks the posed assembly.

## Replay and interpretation

Use an isolated checkout of the provider and its normal dependencies. Point `PORTRAIT_PACK` at the enrolled pack and `STATE_PATH` at a private JSON export of the saved pose, outfit and fit fields. The replay only reads both inputs. A process timeout is an incomplete test.

```sh
node --test tests/ivory-cloud.test.mjs tests/ivory-pattern.test.mjs tests/cloud-shorts-pattern.test.mjs tests/outfit-audit.test.mjs
node benchmarks/ivory-cloud.mjs fine
node benchmarks/ivory-cloud.mjs saved original graded
node benchmarks/ivory-cloud.mjs walk sit adjust
```

The initial update of this construction requests 1/240 s on the native clock. The fine replay requests six 1/240 s samples. The ordinary cases request 1/30 s between subsequent observations. Walking, sitting and left strap adjustment request continuous 1/240 s samples over one second with measured joint travel and hand evidence. Each case starts from the same saved fit. The harness keeps the preparation, first physically accepted geometry and subsequent accepted updates distinct. It does not measure visual FPS.

### Fixed-pose diagnostic

The diagnostic copy included the enrolled skin intersecting the entire 0.56–1.36 m garment envelope. This preserves all garment faces and the body triangles relevant to the stationary pose. It does not model new articulation, fingers or renderer timing. The saved cut and two other grades started with zero body, self and inter-article crossings and zero positive thickness witnesses. Six consecutive short intervals completed at the saved scale with zero reported unresolved work and zero endpoint crossings. That spans only 25 ms of physical time. The final interval involved 28 top and 480 shorts skin nodes. Peak axial extensions were 9.53% in Ivory, 17.33% in the cotton and 56.31% in the elastic casing. These are local maxima. Longer-run shear, drape, support and comfort remain unverified.

The eight-step cache comparison extended the stationary test to 33.33 ms. At step eight, 283 top and 1,117 shorts nodes had contacted skin. The maximum local extensions reached 12.92% in Ivory, 14.57% in the cotton and 59.93% in the elastic casing at this endpoint. The permanent seams share positions. The largest measured extension of a hem thread beyond its 1 mm span was 0.00886 mm. Zero triangle crossings alone cannot establish the comfort or long-term stability of the garment.

Both a full-length Ivory and a separate width/depth/shorts-length grade completed a first short step. A deliberate cold 1/30 s control was rejected even though the endpoints cleared the skin. It retained 55.26 microjoules of positive substep residual in Ivory. That residual remains visible despite negative net interval energy.

### Enrolled Mac replay at e9ca20a8

The Mac read the existing standing state and half-length Ivory selection immediately before replay. Each case loaded the enrolled portrait and started a new physical assembly in an isolated process. All four starts had zero intersecting pairs and zero positive thickness violations. Every completed update passed the full endpoint audit, energy check and display triangle count. An in-progress call at timeout has no accepted result. The table separates the first accepted update from later ones. Its time includes dressing preparation and excludes loading the portrait.

| Case | First valid frame | Later accepted updates | Motion sampled | Largest measured joint change | End skin nodes, top / shorts |
| --- | ---: | ---: | ---: | ---: | ---: |
| Standing | 13.112 s | 5 | 25.00 ms total including first | 0.007° | 26 / 459 |
| Walk | 11.736 s | 6 | 25.00 ms after first | 4.107° | 124 / 881 |
| Sit | 10.392 s | 5 | 20.83 ms after first | 0.053° | 24 / 486 |
| Left strap adjustment | 9.605 s | 5 | 20.83 ms after first | 0.851° | 26 / 459 |

The six standing updates finished in 30.47 seconds of compute time including 8.91 seconds of preparation. The last standing frame measured local peak extensions of 9.28% in Ivory, 17.35% in cotton and 56.28% in the elastic casing. The longest hem thread was 0.00748 mm over its nominal span. These are measurements before settling. They cannot establish long-term drape or elastic recovery.

The three actions each had a 48-second wall budget for one second of commanded motion. Each expired during a later solve with the upper garment undergoing fractional retries. The last recorded walking trial on that unfinished step showed 355.36 microjoules of excess energy after accounting for 0.275 microjoules of work. This trial did not become an accepted frame. The observed angles compare the two thighs, two shins and right arm with the standing start. The movement samples demonstrate the beginning of articulation only. No hand contact or grip handle registered. Skin nodes show cloth-to-body contact, with no evidence yet for a complete gait, a seated pose, a successful adjustment or the resident's interpretation of tactile signals. Qualification requires repeated physically accepted updates through these actions. The current solve cost precludes interactive use.

### Earlier full-resident controls

An earlier projected solve at 689b78d7 accepted its first 1/30 s native frame in 141.75 seconds and completed no subsequent step within a 220-second run. Peak shorts extension reached 115%. That trial motivated simultaneous material descent and separate fine-clock qualification.

On c2c43738 the first nominal fine startup still used a 1/30 s interval. The awake tactile clock had interpreted missing elapsed time as a request for elapsed wall time. The resulting frame was rejected after 178.00 seconds with 55.22 microjoules of positive substep residual and no crossings. Three 90-second action probes on af7c2ba8 expired before the initial standing solve completed. No action can be inferred from these attempts. The initial clock change at 4217c4b3 handled an absent timestamp. A 105-second native repeat still showed 1/30 s, because portrait installation had already updated the default look at time zero. The corrected selection check at e9ca20a8 starts the short physical interval when the new pattern first takes ownership, regardless of the previous look's timestamp. Later resets and ordinary elapsed time retain their prior handling.

### Cost and regression checks

On c3d40f7e, stationary retries and complete sweeps can reuse the kinematic surface's prepared hierarchy. Moving fractional intervals still receive their own endpoints. In a matched eight-step standing replay, all per-article energy and contact readings, substep counts, residuals and intersection reports were identical. A run rebuilding fractional retry hierarchies took 82.97 seconds for those eight steps, compared with 49.06 seconds with reuse. The two runs had different background load. This is a single comparison, not a hardware speed guarantee. A longer control accepted nine steps and reached the 190-second diagnostic budget during the tenth.

All 20 targeted tests passed. The 89-test selection passed 72, skipped 14 that require the native pack and failed three. The same failures reproduced in a control with the concurrent strict work check, without simultaneous material descent or the new endpoint callback. They cover a recorded narrow-face impact, stale refinement over a plane and consecutive cuts through a 0.5 mm stack. The stricter work check and those tests remain intact. No visual benchmark or live switch is included.
