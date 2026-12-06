# Driving rover replacement

The driving rover retains robot ID `rover`, the vision resource and the existing survey and range world. Its C3 owns the differential mixer. The managed output stream uses logical masks 0 stop, 1 forward, 2 reverse, 4 left and 8 right. The C3 converts combined throttle and turn masks to the fitted sides. Both wheels on each side share their motor output.

The S3 receiver `rover-gimbal-s3` pushes JPEGs on `/camera` and VL53L5CX grids on `/sensors`. The two WebSocket channels share a provisioned token. The authenticated sensor connection records the current LAN address. The vision provider uses that address and the head's private HTTP credentials for light, exposure and pan/tilt calls. `robot.gimbal.set:1` accepts both `pan_deg` (−60 to +60, left positive) and `tilt_deg` (−30 to +30, up positive). `robot.gimbal.scan:1` accepts a Boolean `enabled`. `robot.gimbal.status:1` returns commanded angles and scan/settle state.

## Installation

The USB provisioner produces an owner-only JSON profile on the Mac. Stop the driving rover's vision service and provider before applying the host migration. The command can preview while services run.

```sh
python providers/robot-vision/migrate_rover_gimbal.py \
  --profile "$HOME/Library/Application Support/BiomeRTE/rover-replacement/provision.json" --apply
```

Run the rover vision service, provider and paired native bridge from the replacement software release. Older measurement files remain available for historical maps. The migration selects the two-instrument model, makes the next local submap start with new camera calibration, and retains the existing world database path and UUID. Repeating it preserves the active replacement submap.

## Survey and mounting

Park at the measured start facing the surveyed heading and press **Zero to surveyed start**. The range mapper records the native submap's transform into surveyed ENU. The GUI receives the room, landmarks and registered range surfaces through its normal world snapshot stream. For an ambiguous pose after a carry, zero starts a separate submap and preserves prior surveyed surfaces. Outside the marked start, range SLAM requires sufficient overlap and scene geometry to track motion.

Each range grid carries the commanded pan and tilt at its own device timestamp. Only settled acquisitions with matching angle and range timestamps enter the pose graph. The pose graph rotates the optical rays (right, down, forward) about pan then tilt into chassis axes (forward, left, up). Live camera images remain available while the range mapper tracks the chassis. Bearing and elevation use servo commands; servo position has no independent encoder feedback.

The default assumes the pivot and LiDAR optical center coincide, with zero body-frame offset. This gives local metric scans a nominal origin. Absolute height and close-object registration depend on measuring the installed head. To enter measurements, copy `rover-gimbal-model.json` to the rover state's `robot-model.json` with the same `model_id`. Fill in the `gimbal` vectors in metres. `pivot_body_m` is the pan-axis origin in chassis axes measured from the floor reference, `tilt_axis_from_pan_m` runs from pan to tilt in the neutral pan frame, and `lidar_from_tilt_m` runs from tilt to the LiDAR optical center in the neutral head frame. Update `offset_qualification` with the measurement provenance. Previously collected scans retain their acquisition geometry.
