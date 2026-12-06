# Driving rover replacement

The driving rover retains robot ID `rover`, the vision resource and the existing survey and range world. Use the Rover GUI to drive it. The C3 joins Wi-Fi using its USB-provisioned credentials and accepts motor commands only through the authenticated BiomeRTE output stream. It keeps the wheels stopped while waiting for a drive session. The C3 owns the differential mixer. The stream uses logical masks 0 stop, 1 forward, 2 reverse, 4 left and 8 right. The C3 converts combined throttle and turn masks to the fitted sides. Both wheels on each side share their motor output.

The S3 receiver `rover-gimbal-s3` pushes JPEGs on `/camera` and VL53L5CX grids on `/sensors`. The two WebSocket channels share a provisioned token. The authenticated sensor connection records the current LAN address. The vision provider uses that address and the head's private HTTP credentials for light, exposure and pan/tilt calls. `robot.gimbal.set:1` accepts both `pan_deg` (−60 to +60, right positive on the installed head) and `tilt_deg` (−30 to +30, down positive on the installed head). `robot.gimbal.scan:1` accepts a Boolean `enabled`. `robot.gimbal.status:1` returns commanded angles and scan/settle state.

## Installation

The USB provisioner produces an owner-only JSON profile on the Mac. Stop the driving rover's vision service and provider before applying the host migration. The command can preview while services run.

```sh
python providers/robot-vision/migrate_rover_gimbal.py \
  --profile "$HOME/Library/Application Support/BiomeRTE/rover-replacement/provision.json" --apply
```

Run the rover vision service, provider and paired native bridge from the replacement software release. Older measurement files remain available for historical maps. The migration selects the two-instrument model, makes the next local submap start with new camera calibration, and retains the existing world database path and UUID. Repeating it preserves the active replacement submap.

## Stationary room scan

Park the rover anywhere and press **Start scan**. Keep the chassis still through the sweep. Starting creates a durable local submap in metres with its origin on the chassis, X forward, Y left and Z up. When a surveyed or localized pose still has a verified neutral C3 motion epoch, the mapper can reuse that anchor. Without a reachable C3, the scan records the operator's stationary assumption. Applied drive motion, a head reboot or a loss of head observations ends the hold. **Stop scan** preserves the points. Starting again at another location creates a separate local map.

The native mapper aligns overlapping JPEGs in a rotation-only camera pose graph, anchored to the neutral (0°, 0°) view. It pairs accepted optical orientations with the independently settled range captures in the same head boot and scan session. A later visual fix also updates the earlier rays from that direction in a new range revision. `visual_keyframe_count` reports how many range viewpoints have camera support; any remaining views use their recorded servo angles. The LiDAR provides all metric ranges.

Each of the 25 viewpoints contributes only qualified, settled range returns. Later sweeps can fill missing zones. The Local view receives up to 2,000 measured endpoints per submap for the most recent eight submaps. The complete, revision-pinned local cloud is also available through `robot.map.obstacles:2` in `lidar_surface.points`. Follow `next_cursor` through the pages. A survey anchor or independently verified geometric match can place a scan in the shared world.

## Survey and mounting

Park at the measured start facing the surveyed heading and press **Zero to surveyed start**. The range mapper records the native submap's transform into surveyed ENU. The GUI receives the room, landmarks and registered range surfaces through its normal world snapshot stream. For an ambiguous pose after a carry, zero starts a separate submap and preserves prior surveyed surfaces. At a surveyed or scan-matched pose, the mapper can hold the chassis pose across a raster even when a single wall gives too few geometric constraints. It brackets each retained viewpoint's acquisition interval with authenticated, challenge-bound readbacks from the C3. The physical motor mask must be neutral, the boot ID and motion epoch must agree, and the preceding readback must cover the start of the exposure. Any motor output change between the reads advances the motion epoch. A new epoch requires an independent LiDAR fix or a new surveyed zero to anchor another stationary sweep. The hold assumes the rover stays on the surface and is not moved by hand while the motors are off. Scan matching handles the moving chassis when enough geometry overlaps.

Each range grid carries the commanded pan and tilt at its own device timestamp. The current firmware reports I²C read completion; the host conservatively covers the entire 300 ms maximum qualified read interval at the 5 Hz nominal rate. Only settled acquisitions with matching angle and range timestamps enter the pose graph. The pose graph rotates the optical rays (right, down, forward) about pan then tilt into chassis axes (forward, left, up). Live camera images remain available while the range mapper tracks the chassis. On this head increasing pan points right and increasing tilt points down. The direction of static scene features in upright camera frames confirmed both signs. Horizontal ToF columns increase toward optical right and vertical rows increase toward optical up. Bearing and elevation use servo commands; servo position has no independent encoder feedback.

The default assumes the pivot and LiDAR optical center coincide, with zero body-frame offset. This gives local metric scans a nominal origin. Absolute height and close-object registration depend on measuring the installed head. To enter measurements, copy `rover-gimbal-model.json` to the rover state's `robot-model.json` with the same `model_id`. Fill in the `gimbal` vectors in metres. `pivot_body_m` is the pan-axis origin in chassis axes measured from the floor reference, `tilt_axis_from_pan_m` runs from pan to tilt in the neutral pan frame, and `lidar_from_tilt_m` runs from tilt to the LiDAR optical center in the neutral head frame. Update `offset_qualification` with the measurement provenance. Previously collected scans retain their acquisition geometry.


A local scan stores its projection convention beside its keyframes. To correct a retained scan from the first stationary-mapping release, stop the scan and run `reproject_stationary.py` with the rover state directory, exact map and session IDs, and the submap's last updated range revision. Preview the affected keyframes, then add `--apply` to append the corrected projection. The original acquisition remains available at the source revision. The replay accepts only original, unregistered frames from that single enrolled head and session.
