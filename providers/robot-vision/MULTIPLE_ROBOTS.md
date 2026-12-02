# Run multiple robots

Each robot has an instance ID, a body profile, and its own vision state directory.
The current Rover defaults to ID and profile `rover`. Its relay contract and
provider resource keep their existing addresses. Each additional robot gets a
separate resource, stream lease, calibration, atlas, SLAM state and LiDAR store.
Clients select a robot by its provider resource and can read
`robot.body.model:1` and `robot.control.model:1` on that resource.

## LAFVIN quadruped

The [body model](spider-body-model.json) uses metres and body axes forward,
left and up, with the origin at the chassis center.

| Quantity | Value | Source |
| --- | --- | --- |
| Catalog envelope | 170 × 160 × 90 mm | Catalog dimensions. The pose and axis assignment are unspecified. |
| Legs and actuation | 4 legs, 2 MG90S servos per leg | LAFVIN assembly and factory source. |
| Standoffs | 25 mm | LAFVIN assembly hardware. |
| Body plate | Approximately 112 × 83 mm | Overhead assembly drawing scaled by the nominal MG90S flange span. |
| Hip spacing | Approximately 85 mm fore–aft and 71 mm lateral | Same overhead drawing. |
| Side-view projections | Approximately 32 mm hip to lift joint and 38 mm lift joint to foot | Side drawing scaled by the nominal MG90S case length. |

The model links the exact assembly revision, views and scale references. The drawing
estimates support visualization. The vendor files omit calibrated joint axes, full
3D offsets, servo zero offsets and the positions of the add-on camera, LiDAR and
BNO085. Save measured geometry as a higher revision of the model in
`STATE/robot-model.json`, retaining the `lafvin-spider` profile. This metadata
and the firmware's leg calibration have separate consumers. Use the
[firmware calibration procedure](https://github.com/michaelrolphone-cmyk/BiomeRTE/pull/262)
to qualify servo-based foot positions and displacement.

## Bind a spider instance

1. Create a new state directory and put this `config.json` in it. Use the
   receiver ID configured in the ESP32-S3 firmware.

   ```json
   {
     "robot": {"id": "spider", "model": "lafvin-spider"},
     "camera": {"source_id": "rear-c40f3104291c", "capture_transport": "websocket_push"}
   }
   ```

2. In the same directory, set up the private `sensor-push.json` with that
   `receiver_id`, a LAN-facing `listen` address, an unused `port` and a
   dedicated `token` matching the firmware. Point the firmware at this
   listener's `/camera` and `/sensors` paths. For the installed Spider camera transport set
   `camera_role` to `rear`. The separate ESP8266 connects to `/actuator` on
   the same listener. Set `motion_enabled` to true, `actuator_receiver_id`
   to `spider-actuator`, and provision its dedicated `actuator_token` and
   signing `motion_secret` in the custom firmware and private receiver
   configuration. Use distinct credentials of at least 32 bytes.
3. Set up `STATE/env` and the native SLAM dependencies as in the
   [vision setup](README.md). Shared pySLAM source can be specified as the
   absolute `slam.pyslam_root` path. On the Mac, give this instance's provider
   identity to the existing gateway configuration and start it with
   `python providers/robot-vision/install_provider.py --state STATE --install --start`.
   The installer prints the resource, which ends in `.spider` for this example.
   Additional robots on the same Mac inherit its Rover provider’s local router
   route. To set it explicitly, pass `--stream-router ws://127.0.0.1:8751`.
   On a separate host, `--stream-router descriptor` selects the public endpoint.
   Reinstalling preserves the instance’s selection.
   For later robots, use a different instance ID, state directory, receiver ID,
   port and token. Each new model can be supplied in its own `robot-model.json`
   with the corresponding profile.
4. The Spider has one forward-facing camera and one forward-facing VL53L5CX.
   Their inherited firmware uses the wire role `rear`. The body profile publishes
   both as `front` and ignores the unpopulated LiDAR input. Each valid zone can
   appear in the live room overlay using the stored zero, current BNO085 attitude
   and a nominal forward optical mount. When translation cannot be observed,
   the overlay uses the last known body position. The measured room is unchanged.
   For metric mapping, measure the camera and LiDAR extrinsics and save the
   rigid transforms in the robot model and sensor rig.

   When the owner confirms identical optics and the capture mode matches a
   measured camera, the Spider can use a receiver-bound intrinsic prior for
   relative monocular tracking. The active camera calibration records the
   source calibration ID, both receiver IDs, source image size, and evidence
   for the match under `intrinsic_transfer`. Its `validated` flag stays
   false until the Spider camera has its own calibration. Metric depth,
   ground projection, and camera-to-body pose retain their measurement
   requirements.

   Each body profile declares a `robot.sensor-rig/2` list of mounted instruments with
   physical identities, facing, qualified body transforms and a stable sensor ID.
   The forward spider LiDAR uses I²C address 43 on the rear board. Camera
   intrinsics and receiver IDs remain tied to the hardware. Body orientation
   comes from the target profile. Existing explicitly calibrated version 1
   projection files remain readable.
   Use `STATE/sensor-rig.json` or `robot.vision.rig.configure:1` for a measured
   mapping mount. The ESP8266 independently publishes front HC-SR04 readings
   on its actuator socket, including timeouts and the original sample age.

## Measuring motion and orientation

`robot.odometry:1` returns the latest cumulative planar pose and body-frame delta
in metres and radians. Check `epoch`, `continuity`, `observed_monotonic_s` and
`covariance` before using a delta. Missing uncertainty remains null until measured.
Servo odometry uses firmware kinematics and assumed stance. The wheel estimator
integrates acknowledged relay-mask intervals that match measured pulse buckets.

For wheel calibration, mark the chassis reference point and heading on the floor.
Repeat straight runs for each direction and applied pulse duration. Count the
pulses and measure the signed travel along the starting heading. For turns, trace
the midpoint trajectory and measure arc length and cumulative yaw on each side.
Capture at least two independent trials per condition. Record these fields in a JSON file:

```json
{
  "robot_id": "rover",
  "provenance": "example only, replace with the date, floor and tape log",
  "straight": [
    {"direction": "forward", "applied_pulse_ms": 200, "pulses": 5, "distance_m": 0.99},
    {"direction": "forward", "applied_pulse_ms": 200, "pulses": 5, "distance_m": 1.01}
  ],
  "turn": [
    {"side": "left", "arc_length_m": 0.90, "yaw_rad": 3.14},
    {"side": "left", "arc_length_m": 1.00, "yaw_rad": 3.14}
  ]
}
```

Run `python measure_locomotion.py --state STATE --trials MEASURED.json` and restart the
provider to load the updated model. Fit reports include the trial count, variance
and provenance. Check independent 2 m and 360° runs on the intended floor.
For a legged profile, replace `straight` and `turn` with `gaits`. For each action,
record at least two trials containing `action`, `cycles`, `forward_m`, `lateral_m`,
`yaw_rad` and `elapsed_s`. These fit stride, lateral travel, yaw and period per
cycle and their empirical slip covariance. Wheel trials can additionally record
lateral displacement and yaw to estimate a body-frame covariance for straight
travel. Programmed gait periods remain available before measurement.

For `robot.ahrs.align:1`, collect a stationary up vector and the gyro axis of a
known left turn in native IMU coordinates. Include a measured body-forward axis
or use the previously configured mount for that axis. A level turn and gravity
alone do not resolve the forward direction. The provider stores the fitted rotation
and measurement provenance in the robot state. Magnetic heading quality comes from
the active sensor report and remains independent of this rigid mounting transform.

## Send a walk or pose

Use `robot.motion.command:1` on the spider's provider resource. When the actuator reports `timed_gaits: true`, send `mode: "gait"` with a direction for one full factory cycle. Renew while held to repeat at the cycle boundary. Send `mode: "gait", action: "finish"` to withdraw repetition, or `mode: "stop", action: "none"` to interrupt immediately. A legacy leased walk request
uses `{"robot_id":"spider","mode":"walk","action":"forward"}`. Query
`robot.control.model:1` for additional gait names, named poses and joint limits.
A custom pose uses `mode: "joint_pose"`, `action: "custom"`, and the fields
`angles_deg`, `duration_ms` and optionally `stance_mask`. The array follows
the advertised `gpio_order`. For origin zeroing use `mode: "origin"` and
`action: "zero"`. A stop uses `mode: "stop"` and `action: "none"`.

Read `robot.motion.status:1` or the live `spider_motion` telemetry for accepted
and acknowledged sequences, joint targets and servo odometry. The command reply
reports queue acceptance. Servo odometry and raw `bno085` readings retain
their own frames and qualification. The mapping pipeline associates valid BNO085
rotation vectors with camera exposures by receiver, boot, reference reset and
device timestamp. A matched `bno085_observation` contains the quaternion in
sensor axes and the elapsed time since measurement. A relative orientation
prior for visual tracking also needs an aligned sensor mount and a visual
anchor. Applications can compare them with the
spider's visual and LiDAR map without treating servo targets as measured angles
or an uncalibrated BNO085 heading as a qualified compass bearing. The installed
camera module reports the absolute SH-2 rotation vector in sensor-body axes.

## Lease the Spider from another client

Use the authenticated controller to discover each contract with `cap.discover`.
The Spider's base resource offers `robot.vision.stream:1` on the `vision` and
`map` lanes. The resource with the suffix `.motion` offers
`robot.motion.stream:1` on `control`.

Acquire a separate subscription for each contract. This example uses `call`
for an authenticated controller operation and a unique task ID for this client.
It shares the provider reservation with the Rover console.

```javascript
const subscription = await call("cap.acquire", { task, contract, resource })
let lease = subscription
while (lease.state !== "bound") {
  if (!["queued", "fencing", "held"].includes(lease.state)) {
    throw new Error("Subscription " + lease.state)
  }
  await new Promise(resolve => setTimeout(resolve, 500))
  lease = await call("cap.lease", { lease: subscription.id })
}
const session = await call("stream.open", { lease: subscription.id })
const attach = () => call("stream.attach", {
  session: session.id, role: "server", lease: subscription.id
})
```

Before a vision stream grant expires, extend it with
`stream.open({lease: subscription.id, renew: true, ttl_seconds: 3600})`.
Pass your own subscription ID even when another client owns the shared parent.
An active grant keeps its ID, epoch and generation. `cap.lease` reports the
reservation and its current generation.

For a discrete sensor read, send `cap.renew({lease: lease.id, generation: lease.generation})`
before the idle deadline. Use a new request ID for each heartbeat and reuse
that ID for transport retries. A bound read on the same offer registration keeps
its guard and generation. After re-registration or the first renewal of a legacy
lease, wait for the new provider fence to bind before issuing the next read.

Call `attach()` for a fresh credential when connecting or reconnecting. Open
a WebSocket at the returned `url` plus `/<lane>` with the header
`Authorization: Stream <attachment_credential>`. The session's `lease` is the
shared reservation. Keep `subscription.id` for this client's reconnects and
for `cap.release({lease: subscription.id})` at shutdown.

A telemetry client can receive immediately. On `control`, a `stream_status`
reports the provider connection. Each `actuator_state` carries
`state.motion.joints.targets_deg`, `state.motion.calibration.offsets_deg` and
`state.motion.servo_odometry`. Check `state.motion_sample_fresh` and
`state.command_route_ready` separately. The eight target angles are commanded
positions, in servo order. The `vision` lane carries sensor ticks and JPEG
frames with a four-byte big-endian JSON-metadata length, the metadata, then the
payload. Check `camera_id` for the camera and `bno085.quaternion` for the
rotation vector. The `map` lane supplies the current `world_snapshot` for a
new subscriber.

For an on-demand status reply, send a JSON record of type `desired` with the
attachment's `authority`, `epoch` and `generation`, an increasing integer
`sequence`, Unix `issued_at` and `expires_at` in seconds and the following
`outputs` object.

```json
{"type":"spider.status","id":"read-1","robot_id":"spider"}
```

Give each request a new ID and a deadline at most one second after issue.
The ACK echoes the ID in `response.id`. A `spider.result` contains the
provider's result, and a `spider.error` gives the reason. To issue a motion
command, use `type: "spider.command"` in `outputs` and include the mode and
action described above. To save servo calibration use `mode: "calibration"`,
`action: "save"`, and eight signed `offsets_deg` in servo order. Compare
the queued receipt's session and sequence with fresh actuator feedback to
confirm board application.

## Selecting a robot

Call `biome_discover` with `{"section":"robots"}` to see all published robot
descriptors, including offline robots and motion faults. To select a free robot
with current LiDAR and localization, use:

```json
{"section":"robots","requirements":{"sensors":["lidar"],"locomotion":"any","localized_in":"house"},"goal":{"world_id":"house","x_m":2.5,"y_m":1.2}}
```

The controller uses the actual session lease and the provider's latest
descriptor. After 45 seconds an observation expires. A filtered request
requires working motion and an available session resource. Required sensors
can be named by type or declared ID. A goal ranks matching robots by known
planar distance in the same world and then by known battery percentage.
Unknown distance or battery stays null. A continuation preserves the query.

`biome_session_acquire` accepts `robot`, `task`, `purpose`, an optional
`ttl_s` and the caller's `request_id`. Keep the returned session ID and
generation for the renew and release tools. `biome_session_status` reads
the provider acknowledgement. Reuse a mutation's request ID only with the
original arguments.
