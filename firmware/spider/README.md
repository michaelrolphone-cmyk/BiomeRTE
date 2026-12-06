# LAFVIN quadruped firmware

The LAFVIN B0H699465L kit uses an ESP8266 and eight MG90 servos. The custom ESP8266 motion firmware runs the kit’s motion tables and connects directly to the SpiderBot actuator WebSocket over Wi-Fi. The ESP32-S3-CAM independently publishes camera and BNO085 observations. It also supports the optional 8×8 ToF sensors.

## Build

Use PlatformIO from this directory.

```sh
cp include/actuator_config.example.h include/actuator_config.h
# Set the existing LAN credentials, listener, actuator token and control secret.
pio run -e lafvin-motion
# The rear-camera firmware and its private sensor-push configuration are
# provisioned separately. spider-camera is the earlier UART-host build.
```

The ESP8266 target uses the NodeMCU ESP8266 4 MB flash profile. The optional `spider-camera` UART-host target uses a Freenove-compatible ESP32-S3-CAM/OV2640 pin map and octal PSRAM. Check the module markings and header pinout before flashing or wiring. The wireless actuator requires its token and control secret before opening its session. Use a distinct random control secret of at least 32 bytes and an ingress token of at least 32 bytes. Keep the configured header and its resulting binary private.

## Wireless motion controller

Configure the ESP8266 with its own actuator ingress token and the listener’s
motion-signing secret. The firmware opens `/actuator` and publishes
`spider_actuator.v1` at up to 20 Hz with actuator session, joint targets, finite
motion state, command acknowledgements, and the active calibration. The server
binds each command to the current actuator session and its device-clock
deadline. A walk requires timely renewals. A confirmed socket disconnect starts the return to stand. Walking also stops
when the signed command expires. The controller samples on 50 ms device-clock slots. If TCP cannot admit a complete
frame, it skips that slot and sends a newly sampled state when capacity returns.
Clock replies have reserved space. The stream sequence counts elapsed slots,
including skips.

The initial eight trims come from factory EEPROM bytes 0–7 and survive a
program-only flash. Console calibration uses physical **Servo1–Servo8** order;
those labels correspond to GPIO **5, 16, 12, 14, 4, 2, 13, 15**.
Joint targets and custom poses retain gait-table GPIO order
**14, 12, 13, 15, 16, 5, 4, 2**. During idle, the signed command
`mode=calibration, action=save` accepts eight integers in `offsets_deg`
from −45 to +45. The signature appends the eight signed integers as a
comma-separated line. Confirmation is the matching device acknowledgement and
the reported offsets. The ESP8266 applies the trims once to each joint target.

For replacement hip servos with a specified pulse range, define
`SPIDER_HIP_PULSE_MIN_US` and `SPIDER_HIP_PULSE_MAX_US` in the private wireless
`actuator_config.h` or as build flags. The limits apply to physical Servo1,
Servo3, Servo5 and Servo7. The default factory pulse range is 400–2,400 µs
and the ESP8266 servo library repeats the pulse every 20 ms (50 Hz). The
output limits clip the trimmed target and the reported joint angle before
the first startup pulse and during operation. Choose limits for the actual
servo variant. Verify horn alignment and joint clearance on a supported
chassis before running a gait with the replacements.

The manual **Carpet** profile uses all six directions when the actuator advertises
`carpet_gait_v2`. Older `carpet_gait_v1` boards support forward and reverse.
A tap sends `mode=carpet_gait` and one direction. As each stepping foot starts
its 35° lift, its hip sweeps 3° opposite its upcoming swing in the first 60 ms.
It then advances toward its landing position while raised. Supporting feet keep
their factory push strokes. Forward, reverse and lateral cycles take eleven
200 ms phases (2.2 s). Turns take eight (1.6 s). A tap returns to stand after
one cycle. Hold, release and Stop follow the timed-gait controls. The contact
mask and servo angles are targets. Actual foot clearance depends on the
linkage, load and carpet.

The optional `lafvin-motion-uart` build retains the earlier wired S3-to-ESP8266
topology. UART wire assignments and UART commissioning details below apply to
that alternate target.

The wireless target also listens to the factory D3 (GPIO0) infrared receiver.
The directional keys walk or sidestep, 1 and 2 turn, OK selects zero, * selects
sleep, 3 selects lie and # stops/stands. A held walk lasts up to 220 ms after its
last valid NEC frame. An IR press takes immediate control. For 250 ms following
a local key, socket movement requests receive no acceptance. A signed socket
stop always takes effect and cancels NEC repeat handling until the next full
key frame. The reported `control_source` identifies the most recently accepted
physical intent.

## Wiring

The deployed wireless rear camera uses GPIO38 for BNO085 reset. Its USB port is
for programming. The following table is **only for the optional earlier
UART-host build**, which assigns GPIO38 to UART TX and GPIO46 to BNO085 reset.
Keep these two profiles distinct.

### Earlier UART-host wiring

In this earlier profile the camera host forwards motion commands over its 3.3 V UART.

| Connection | ESP32-S3-CAM GPIO | Other end |
| --- | ---: | --- |
| Motion UART TX | 38 | ESP8266 RX / GPIO3 |
| Motion UART RX | 39 | ESP8266 TX / GPIO1 |
| UART ground | GND | ESP8266 GND |
| ToF I²C SDA / SCL | 41 / 42 | Forward VL53L5CX SDA / SCL |
| Unpopulated / forward ToF LPn | 1 / 21 | Enable pin on the second harness port |
| BNO085 SPI SCK / MISO / MOSI | 14 / 47 / 2 | SCL / SDA / ADD |
| BNO085 SPI CS / INT / RST | 40 / 3 / 46 | CS / INT / RST |
| BNO085 VCC / GND | 3.3 V / GND | Power / common ground |

UART is 3.3 V logic, 115200 baud, 8N1. The LAFVIN kit uses the same RX/TX for the factory ultrasonic sensor and the onboard CP2102 USB bridge. Leave the factory ultrasonic sensor unplugged. Verify that the CP2102 TX cannot drive GPIO3 while the S3 TX is attached. Isolate the bridge TX if the board connects it directly. Disconnect the S3 UART leads for ESP8266 USB flashing and reconnect the bridge TX when flashing requires it. Use the kit's servo supply and an appropriately rated supply for the camera and sensors, with a shared ground.

The spider has one forward VL53L5CX on the second harness port, at `0x2b` on the direct bus. The first port remains disabled. An optional TCA9548A selects the module at `0x29` on channel 1. An absent module receives at most three initialization attempts per boot. The driver preserves the native zone order. Set both BNO085 mode pins, PS0 and PS1, high for SPI. GPIO46 is also an ESP32-S3 boot strap and must be low during reset to enter serial download mode. Keep the SD slot empty. Debug logs use USB CDC.

The servo output order is GPIO14, 12, 13, 15, 16, 5, 4, 2. The motion target reads the factory EEPROM trim bytes at offsets 0–7 on boot. Use the factory calibration procedure with the legs supported before bench testing a gait. Flash a build with the same EEPROM layout and skip a full erase if you need to retain factory trim. A blank trim region uses zero trim. The boot pose is the factory calibration zero. The normal resting and stop pose is `stand`.

- Walking actions are `forward`, `backward`, `shift_left`, `shift_right`, `turn_left` and `turn_right`.
- Poses are `stand`, `lie`, `sleep` and calibration `zero`.
- On the wireless board, a console or IR direction press plays one complete factory gait. Forward, backward and sidesteps use eleven 200 ms frames. Turns use eight. Holding the direction authorizes another cycle at its boundary. Releasing the button finishes the current cycle and returns to stand. Stop interrupts immediately.
- A legacy leased walk renews the current gait when the direction stays the same. On lease expiry, explicit stop or 250 ms without valid UART traffic during motion, the controller interrupts the gait and transitions to stand. A completed static pose is held until the next command.

The gait and pose values come from the vendor's `0.SpiderBot/actionarray.h` distributed with the [LAFVIN tutorial resources](https://lafvin-quadruped-spider-robot.readthedocs.io/en/latest/Introduction.html#resource-download). For original firmware recovery or calibration, see the [LAFVIN flash guide](https://lafvin-quadruped-spider-robot.readthedocs.io/en/latest/Programmingprogram.html).

## Rover socket

The deployed ESP8266 at `/actuator` signs in as `spider-actuator`. The
independent rear ESP32-S3 uses `/camera` for JPEG and `/sensors` for its
BNO085. Both connect to the listener for `robot_id=spider`. Leased console
and client commands flow to the ESP8266 through `robot.motion.stream:1`;
telemetry and mapping use the Spider vision resource. See the operational
[robot bindings and lease contract](../../providers/robot-vision/MULTIPLE_ROBOTS.md).

### Earlier UART-host socket

Point the camera at an ingress instance configured for the spider receiver ID and token. Use a dedicated instance for the spider, since the current Rover listener accepts a single front receiver ID. The firmware uses the existing Rover provider's two WebSocket paths with `Authorization: Sensor <token>`. The existing car's receiver ID can stay bound to its own instance.

| Path | Camera firmware sends | Peer sends |
| --- | --- | --- |
| `/camera` | Up to 5 Hz 1280×720 JPEG. Four big-endian bytes for metadata length, then `biome.capture.v1` JSON, then the JPEG. | Rover `clock`, `camera_ready` and `camera_ack` |
| `/sensors` | `biome.sensor_tick.v1` JSON with `lidar`, `bno085` and `spider_motion` | Rover `clock` and optional `spider_command.v1` |

The JPEG lane allows one frame awaiting acknowledgement and takes the latest frame from the camera driver. The sensor lane sends independent ticks with each reading's device-clock timestamp and freshness. Range grids carry 64 distances in millimetres and 64 ST target-status codes. BNO085 telemetry carries native-axis acceleration, gyro, magnetic field, linear acceleration and the game-rotation quaternion (WXYZ, relative yaw). It is available under `sensor_packet.bno085` and preserves the sensor frame. The Rover's existing MPU9250-specific attitude and mounting code needs a BNO085 consumer before using these readings for pose estimation.

To send motion, use the `/sensors` peer connection and wait for `spider_motion.enabled`, `spider_motion.uart_ready`, and the current `spider_motion.session`. Use Rover clock replies to express the command times in the camera's monotonic microseconds. The last `capture_monotonic_us` from a freshly received sensor tick is also a conservative issued time for a short bench command.

```json
{
  "type": "spider_command.v1",
  "receiver_id": "spider-camera",
  "session": "<from spider_motion>",
  "sequence": 1,
  "mode": "walk",
  "action": "forward",
  "issued_monotonic_us": 10000000,
  "expires_monotonic_us": 10400000,
  "signature": "<hex HMAC-SHA256>"
}
```

Sign UTF-8 fields joined by one LF in this exact order with no trailing LF.

```text
spider_command.v1
<session>
<receiver_id>
<sequence as decimal>
<mode>
<action>
<issued_monotonic_us as decimal>
<expires_monotonic_us as decimal>
```

Use the independent control secret as the HMAC key and lowercase hexadecimal for the signature. Send `mode=pose` with a pose name or `mode=stop` with `action=none`. Sequence numbers increase within each socket session. The lifetime may be at most 1,000 ms. Renew a held walk with a fresh sequence and deadline. A pose is a single accepted transition and can finish after its admission deadline. Opening a new socket invalidates the old session. Clock probes maintain the transport and cannot extend a walk.

Motion telemetry reports the last accepted socket sequence, the last sequence forwarded to UART and the last one acknowledged by the ESP8266. Status values are 0 idle, 1 walking, 2 posing and 3 returning to stand. An acknowledgement reports servo-command acceptance rather than measured joint motion. In the wireless configuration the server sends commands over the ESP8266’s own actuator connection and reports its acknowledgements independently of the camera.

## Verification

```sh
c++ -std=c++11 -Wall -Wextra -Werror -pedantic -I src tests/protocol_motion.cpp -o /tmp/spider-motion-test
/tmp/spider-motion-test
```

Before ground operation, support the chassis and verify the pinout and trim. With the Rover socket connected, check for complete JPEGs and valid, current ToF/IMU readings. Send a stand, walk renewal and stop over the sensor lane. Confirm that UART acknowledgement tracks the commands. Disconnect Wi-Fi and UART in separate trials during a supported walk and verify the return to stand.

For an isolated bench socket, install `websockets>=14` in the host's Python environment, set `SPIDER_ROVER_SENSOR_TOKEN` and run `python tests/rover_peer.py`. Point the camera at that host and port. The peer prints live JPEG, ToF, BNO085 and UART observations. With the chassis supported, set `SPIDER_ROVER_CONTROL_SECRET` and add `--action stand` to send one signed pose and check its UART acknowledgement. A walking action sends a single 400 ms lease.

## Joint tracking and servo-only odometry

The ESP8266 samples all eight **trimmed PWM targets** at 50 Hz and sends them with the actuator boot ID, uptime, motion state, and current keyframe. The wireless controller integrates these samples locally and reports the latest state in `spider_motion` on `/actuator`. In the earlier UART topology the S3 did this processing on the sensor lane. The stock servos do not expose their measured joint angle or load.

| Field | Meaning |
| --- | --- |
| `joints` | Eight transmitted targets in factory GPIO order, actuator uptime and boot, camera receipt time, and motion keyframe. Keyframe 255 means idle. |
| `legs_body_mm` | Hip, lift joint, and foot coordinates for each leg. The body frame starts at the chassis center with X forward, Y left, and Z up. |
| `servo_odometry` | Pose `x_mm`, `y_mm`, and `heading_rad` relative to the origin, integrated path length, straight-line displacement, assumed support masks, fit residual and continuity. Heading is positive counterclockwise from above. |

Copy `include/leg_calibration.example.h` to `include/leg_calibration.h` and enter the geometry of the assembled chassis before building the camera. Use the center of the chassis as the origin and mark which end is forward. For each leg, measure the hip pivot and both shaft-axis directions in the body frame. At the chosen reference PWM targets, measure the vector from the hip pivot to the lift shaft, then from that shaft to the rubber contact point. Record the reference **trimmed** targets and the sign of each servo rotation about its axis. Use a unit vector for each axis. A calibration revision identifies that linkage setup. The firmware sends raw targets before these measurements and withholds metric coordinates until the calibration is valid.

The estimator aligns the same two or more presumed planted feet between samples. It uses the lowest modeled feet as candidates unless a custom pose or optional calibrated factory phase supplies the stance mask. To define factory masks, use six rows in forward, backward, shift-left, shift-right, turn-left, turn-right order. Each row has eleven entries, one per target keyframe. The entry describes support during the transition **to** that keyframe. Use 255 for the height-based default and mask bits 1, 2, 4, and 8 for front right, rear right, front left, and rear left. The last three columns of each turn row are unused.

Too few shared feet, inconsistent fitted foot positions, gaps, and actuator reboots break continuity. Subsequent valid samples can resume accumulation, with `continuous_from_origin` remaining false until reset. The residual tests consistency among feet. It cannot detect feet that slide together, servo stalls, or actual ground contact. This is planar dead reckoning using commanded geometry. Confirm the geometry against foot marks with the robot supported, then compare repeated straight runs, side steps, in-place turns, and return-to-origin paths on the intended floor before relying on accumulated distance. The latest valid increment is also available in the preceding body frame under `latest_body_delta`. The Rover sensor lane can skip intermediate actuator samples, so use the cumulative pose, origin epoch and rejection count for interval comparison. Camera, LiDAR, and IMU readings remain available for a future correction layer.

Send the signed command `mode=origin, action=zero` to reset the odometry reference without actuating the servos. The bench peer accepts `--action zero_origin`. This is distinct from `mode=pose, action=zero`, which moves the legs to the assembly-calibration pose.

## Authoring poses

Add named poses to a JSON file like [poses.example.json](tests/poses.example.json). The eight angles are in factory GPIO order. Each command interpolates to the target in 400–5,000 ms and holds the completed position. The ESP8266 checks each axis against the existing factory gait and pose envelope. A pose can declare which feet are expected to support the body during the move and final hold. Omit `stance_mask` or use 0 when support is unknown. A manipulation routine can send successive poses to approach, reach and retract without adding firmware actions.

```sh
python tests/rover_peer.py --pose-file tests/poses.example.json --pose low_stance
python tests/rover_peer.py --action zero_origin
```

For a custom target set `mode=joint_pose` and `action=custom` on the sensor socket. Include `duration_ms`, `stance_mask`, and `angles_deg`. Append those same values to the signed message as three additional LF-separated lines in that order. Sign the duration and mask as decimal integers and the angles as eight comma-separated decimal integers with no spaces or trailing LF. New authored poses can be used without reflashing either board. Flash both updated targets once to enable the new joint reports and custom pose commands.

```sh
c++ -std=c++11 -Wall -Wextra -Werror -pedantic -I src tests/leg_odometry.cpp -o /tmp/spider-odometry-test
/tmp/spider-odometry-test
```

### OTA updates for the wireless actuator

On the Mac, use the existing private project containing `include/actuator_config.h`.
Run `python3 tools/actuator_ota.py enroll` once to create the device's persistent
RSA signing key and upload password. Back up the Mac's
`~/.local/share/biome-spider-vision/actuator-ota` directory privately.
For each release run the following in the private firmware project:

```sh
python3 tools/actuator_ota.py configure --project . --release RELEASE_ID
pio run -e lafvin-motion
python3 tools/actuator_ota.py upload .pio/build/lafvin-motion/firmware.bin
```

The first OTA-capable build is installed by USB. Subsequent uploads use
`spider-actuator.local` or `--host ADDRESS` on the actuator LAN. After upload
verify a new boot ID, the requested `spider_motion.ota_release`, the stored
trims, and a ready actuator socket. Firmware accepts password-authenticated,
signed updates independently of the camera and control connection.

If the controller has lost the actuator's address, run
`python3 tools/actuator_ota.py locate --mac ENROLLED_MAC --last-address LAST_IPV4`
on the Mac or Pi. This probes the last address, checks the neighbor's hardware
address and follows address changes advertised on the LAN. Use the reported
address with `upload --host` and verify the new boot as above.

Session-counted walks require the `lafvin-motion` actuator image that
advertises `spider_motion.bounded_walk_cycles_v1` and publishes
`spider_motion.completed_walk_cycles`. The counter increases
once per completed factory walking program and resets with the actuator
boot. Signed `walk_counted_start` and `walk_counted_renew` commands carry
the same absolute target. At that cycle boundary the board returns to stand,
reports `reached_walk_target`, and rejects stale renewals. Inspect
`robot.motion.status` after enrollment for this feature flag, counter,
`joints.actuator_boot`, the current motion session, fresh telemetry, and
the expected signed `ota_release`. Test a short bounded walk on the
qualified rig and compare its final counter and stop receipt to
`robot.run.status`. The provider withholds counted walks when the
feature flag or counter is absent. The ESP32 camera/BNO085 image supplies independent
orientation and range telemetry and has its own build and qualification.


Managed control on the wireless board uses the HMAC-signed `spider_command.v2`.
The authenticated payload includes the controller service ID, boot epoch and grant
generation. The actuator stores a higher placement with an atomic LittleFS rename
before applying a new owner's command. A reconnect or reboot preserves this floor.
Commissioning accepts v1 commands before the first managed placement. Afterward,
local infrared control and authenticated emergency stop remain available, and the
operator's control stream supplies its verified placement for normal motion.
An existing filesystem that cannot be mounted or a damaged fence record blocks
remote motion. The firmware initializes a filesystem only on a fully erased partition.
Inspect `spider_motion.controller_placement_v1` for readiness and
`controller_placement_managed` for prior adoption. Camera/UART forwarding uses v1.

The host test exercises the production admission and persistence code across
reordered grants, an interrupted write and a reboot with a temporary filesystem.

```sh
c++ -std=c++11 -Wall -Wextra -Werror -pedantic -Itests/placement -Isrc tests/placement/store.cpp -o /tmp/spider-placement-test
/tmp/spider-placement-test
```


Factory routines live in the provider's `spider_factory_routines.py`. After a
button press the sender waits for each joint frame to finish on the ESP8266
before starting the next. The actuator advertises `factory_frame_v1` for the
200 ms transitions and GPIO16 range used by the factory routines. Manual joint
poses retain their own limits.
