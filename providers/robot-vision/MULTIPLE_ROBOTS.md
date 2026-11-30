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
3D offsets, servo zero offsets and the positions of the add-on camera, LiDARs and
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
   listener's `/camera` and `/sensors` paths. For the Spider rear camera set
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
4. The installed Spider uses its rear camera as the primary SLAM camera.
   The ESP32-S3 publishes JPEGs and BNO085 reports over Wi-Fi. Both
   LiDAR connectors currently report invalid ranges. Keep the `lidar`
   dictionary in `STATE/sensor-rig.json` empty until the range sensors
   are fitted and their mounts measured. Raw samples and orientation are
   available independently of metric calibration.

   | Range grid ID on this camera | Physical direction in body axes | Ingress `camera_id` | `projection_camera_id` after mount calibration |
   | --- | --- | --- | --- |
   | `front` | Forward (+X) | `rear` | `null` |
   | `rear` | Rearward (−X) | `rear` | `rear` |

   Verify each connector's ID by observing a target in its field of view.
   Qualify the primary camera intrinsics at its actual resolution. For each
   measured mount, save `T_front_camera_sensor_m`, horizontal and vertical
   fields of view, `flip_x`, `flip_y`, `valid_statuses`, `distance_semantics`
   and `validated`. The historical field name `T_front_camera_sensor_m`
   denotes the transform from the sensor's right/down/forward optical
   coordinates to the primary SLAM camera's optical coordinates. On this
   Spider that reference camera faces rearward. Supply its measured
   `camera.T_robot_camera` in `STATE/robot-model.json` for body-frame poses.

   When the owner confirms identical optics and the capture mode matches a
   measured camera, the Spider can use a receiver-bound intrinsic prior for
   relative monocular tracking. The active camera calibration records the
   source calibration ID, both receiver IDs, source image size, and evidence
   for the match under `intrinsic_transfer`. Its `validated` flag stays
   false until the Spider camera has its own calibration. Metric depth,
   ground projection, and camera-to-body pose retain their measurement
   requirements.

   The rig schema is `rover.sensor-rig/1` with the instance's `robot_id`, a
   positive `revision` and a `lidar` dictionary keyed by those wire IDs.
   Use `STATE/sensor-rig.json` or the `sensor_rig` field of
   `robot.vision.rig.configure:1`. Both calibrated grids can contribute
   to the same map. Only the rearward grid overlaps the installed camera's
   view and supplies depth to its images.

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
rear module reports the absolute SH-2 rotation vector in sensor-body axes.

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
