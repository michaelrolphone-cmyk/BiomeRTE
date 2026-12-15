# Spider mapping sweep and cooperative scan model

The selected `mapping_sweep` is a finite, 9.1-second body scan with nine held viewing poses. It uses 21 integer keyframes and returns to stand. It passed 26 modeled terrain/load/resolution checks, plus four three-cycle repetitions preserving physical state. It is the best feasible candidate in the declared 25-candidate direction-coverage-per-time search. This is a bounded model result, not a global optimum or a hardware qualification.

Open [Spider-Mapping-Sweep.html](Spider-Mapping-Sweep.html) for the interactive body replay, two-robot room point cloud/mesh and comparison results. It is self-contained and makes no network requests.

## Results and the important tradeoff

The factory fighting motion and the recently trained fighting action are different. The factory gesture rocks the body through a useful optical envelope; the trained action waves the front feet. This study compares against the factory body sweep.

The dedicated scan produces 12 eligible 5 Hz captures, including every one of nine requested viewpoints. Its actual sensor-axis span is 25.79–27.58 degrees of yaw and 12.27–13.35 degrees of elevation. The nominal sensor FoV is 45 by 45 degrees. The geometric envelope is approximately the same as factory fighting. The improvement is deliberate capture timing and lower modeled foot displacement, not a claim of a wider local view.

For capture eligibility, the model requires four contacts, angular speed no greater than 5 degrees/second and translation no greater than 20 mm/second throughout the preceding 200 ms. Factory fighting has zero captures under that particular stability rule during its six-second execution. That does not imply that its physical ranges are all unusable. Better exposure timing, compensation or a terminal pause would change the comparison.

The room study does **not** discard factory moving frames: it reconstructs them and measures their error. Both methods receive 150 seconds per robot at two supplied scan sites. There are three room fixtures, three seeds, three read-lag assumptions, and two methods: 54 cases. Range noise is 8 mm and 15 percent of readings are missing. A surface cell is a 15 cm bin with reconstruction error at most 5 cm.

| Assumed read lag | Factory mean RMSE | Dedicated mean RMSE | Factory accurate cells | Dedicated accurate cells |
| --- | ---: | ---: | ---: | ---: |
| 0 ms | 8.43 mm | 8.40 mm | 2,706 | 1,564 |
| 50 ms | 44.95 mm | 8.41 mm | 2,391 | 1,527 |
| 100 ms | 88.57 mm | 8.45 mm | 1,818 | 1,549 |

The dedicated scan materially reduces modeled timing distortion. Factory fighting still records more distinct accurate cells in this budget, particularly with perfect synchronization. A blanket claim that the new scan maps more area would be unsupported. These counts are not a whole-room completeness percentage.

The lag is a synthetic 0/50/100 ms read-time offset, with interpolation of recorded 5 Hz physics poses. It is not a measured hardware latency distribution. The room geometry is known only to the ray caster and evaluator. The planner receives observations and reachable candidate views. Known fixture peer silhouettes supply occlusion masks in this comparison; tracker uncertainty is tested separately. Both sensors use the same modeled sweep in this controlled comparison; the real peer gimbal has different mechanics.

## Cooperative behavior

The existing console already implements joint route selection and alternating mover/observer slots. Its source was recovered and inspected at `5087bdfda5e8dc552b7fdac3a59b36668ddbbad2` (console version 183). This study does not replace or redeploy it.

`cooperative_sweep.py` adds station-level choices. It scores both views together for expected angular novelty per unit time, subtracts redundant predicted view volume, and can prioritize shared geometry when alignment needs verification. It emits explicit scanner/observer phases. Positions must be in the same named frame and epoch; candidate reachability comes from the existing navigation planner, not an assumption that unknown space is clear. A saturated station requests a frontier. It never declares the room complete merely because a panorama ended.

The room benchmark is concurrent stationary coverage modeling. It does not execute the mover/observer phases or claim travel to the supplied sites. The live execution intent is sequential: prepare/turn the scanner, keep the partner available to watch, perform the scan, use fresh captures and acknowledged completion, then exchange roles. The four-second peer update value is a requested observer target, not an achieved refresh rate; a 9.1-second action requires the observer pipeline to maintain it.

`peer_mapping.py` handles capture-time body/sensor transforms, explicit timing uncertainty, identity, sensor boot/sequence, conservative correlated uncertainty, prediction, loss and reacquisition. A moving robot and the rays occluded by it are removed from static fusion. Nearer obstacles are retained. Local mapping continues after peer loss.

The adapter consumes the existing console's actual `peer_fusion.Fix(xy,error,visual,hits)`. Its XY is already in the observer's local frame. Its scalar error is heuristic; its geometry is a silhouette centroid. The adapter retains those limitations, requires the existing exclusive acknowledged/completed motion slot and consistent capture evidence, and does not invent heading or a body-origin pose. No fiducial tag is required by the existing motion-slot association.

`check_peer_bridge.py` ran the actual console `sight()` producer through the adapter, tracker, scan planner, peer/occlusion mask and derived coverage. It also tested that a lost peer requests reacquisition while local scanning remains available. See `peer-bridge-compatibility.json` for exact hashes, inputs and results. This was synthetic execution, not a live camera observation.

At least three distinct, time-paired native peer body-origin measurements spanning 25 cm can propose a planar alignment. Centroid-only bridge fixes cannot supply those body-origin constraints. The candidate still must pass the unchanged `room_overlap` checks: independent surfaces, unused verification points, observable geometry and rejection of repeated-room ambiguity. The real `RoomAtlas` integration test uses the existing `LocalRoomReference.save` path; both robot readers expose one common product, while the older unplaced revision remains readable. No second map or raw-stream store is created by these helpers.

## Mesh behavior

`scan_surface_mesh.py` derives adjacent-zone triangles only in an already registered frame. It leaves missing zones open, removes peer/occluded geometry and rejects large observed depth discontinuities. Small or unsampled openings cannot be guaranteed. It preserves triangle winding, source attribution and revision binding. A changed source registration or conflicting exposure reconstruction requires a rebuild rather than leaving two differently transformed copies in the mesh.

This is an open surface-patch visualization, not a watertight reconstruction. The native `RangeWorld`/`RoomAtlas` archives are not modified by mesh generation. Point and face previews in the HTML are bounded; the complete stored example meshes are in `room-comparison.json`.

## Exact bank and physical boundaries

The candidate bank preserves all 15 previously qualified programs byte-for-byte at the program level and adds `mapping_sweep`: **16 actions, 482/512 frames, 5,112 bytes**.

SHA-256: `a4ca67cf68c043f627469db3ffcab0919b485ff8254ac5c1784dcda7ac78f846`.

Jump remains outside the bank. No bank installation, firmware flash, physical motion or provider/console deployment occurred. This model request did not activate an always-on mission.

The scan starts from achieved stand. Its initial neutral command does not replace the existing stand/replant program when recovering from sleep or a splayed pose. Actual contact does not mean zero foot motion: worst horizontal foot displacement was 24.31 mm, only 0.69 mm below this study's 25 mm bound. Peak body displacement was at most 8.38 mm; final displacement at most 2.69 mm. Four-foot contact occupied at least 98.17 percent of time. See `PHYSICS.md` for details and all boundaries.

Geometry, actuator dynamics, carpet parameters and sensor extrinsics remain unmeasured priors. Camera identification, real peer observation quality, full-room travel, energy use and hardware success were not established. Wider room coverage requires the existing navigation layer to reposition the robots when occlusion/range makes further stationary scanning unproductive.

## Reproduce

Run from the repository root with Python 3.12 and the pinned simulator requirements. Provider registration tests also require SciPy, as existing room registration already does.

```bash
python -m pip install -r tools/spider_sim/requirements.txt
python tools/spider_sim/scan_motion_study.py --output /tmp/scan-study --search
python tools/spider_sim/mapping_sweep.py --physics /tmp/scan-study/physics.json --output /tmp/scan-study/room-comparison.json
python tools/spider_sim/mapping_report.py --evidence /tmp/scan-study
python tools/spider_sim/check_peer_bridge.py --console /path/to/biome-rover-console --output /tmp/scan-study/peer-bridge-compatibility.json
PYTHONPATH=providers/robot-vision:providers/robot-vision/tests python -m unittest test_cooperative_sweep test_peer_mapping test_room_atlas test_room_relocalization
PYTHONPATH=tools/spider_sim python -m unittest discover -s tools/spider_sim -p test_scan_motion.py
```

The frozen `physics.json` is the original room input. `physics-current.json` is a fresh run of the portable final source; `physics-current-check.json` verifies exact equality of the room trajectories and all 26 original condition metrics. Four repeated-cycle checks preserve physical state rather than resetting between sweeps.

The initial room study exposed a station-binning defect: a small body movement across a spatial grid boundary could make old directions appear new. It was corrected by clustering nearby origins, with a regression. The superseded diagnostic remains in `room-comparison-before-station-fix.json`.

Existing validated motion sources were unchanged. The working branch also incorporates upstream mapping improvements from main `c38cce3f794bcceb289bebb9a0f020bda078c140`; the prior gait delivery parent is `34a2b12f996d02ecc9ed1d3ecb08c6b4ff7eddfb`. Final source, runtime and validation receipts are in `validation.json` and `manifest.json`.

## Technical references

- [ST VL53L5CX product and manufacturer documentation](https://www.st.com/en/imaging-and-photonics-solutions/vl53l5cx.html): 8×8 zones, nominal 45° horizontal/vertical FoV (65° diagonal); modeled current firmware rate is 5 Hz.
- [Development PR 331](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/331).
