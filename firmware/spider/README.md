# LAFVIN quadruped firmware

The LAFVIN B0H699465L spider runs its legs on the ESP8266 and its forward
VL53L5CX LiDAR and BNO085 IMU on the ESP32-C3 SuperMini. Both boards use
the spider listener over Wi-Fi. The C3 publishes on `/sensors`. The ESP8266
receives motion commands and publishes joint, gait and sonar feedback on
`/actuator`.

The [ESP32-C3 wiring and installation guide](C3.md) covers first-time USB
flashing, private provisioning and subsequent Wi-Fi updates.

## Build

Use PlatformIO from this directory.

```sh
cp include/actuator_config.example.h include/actuator_config.h
# Set the listener, WLAN credentials, actuator token and control secret.
pio run -e lafvin-motion
pio run -e spider-sensors-c3
```

The actuator uses the NodeMCU ESP8266 4 MB flash profile. Give it a distinct
random control secret and ingress token of at least 32 bytes each. Keep the
configured header and its resulting binary private.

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

Use `pio run -e lafvin-motion-mg90d-270` when physical Servo1, Servo3, Servo5 and
Servo7 are HOOYIJ MG90D-270 units. The servo travels 270° across 500–2,500 µs
and centers at 1,500 µs. The build maps the spider's logical hip angles 1–180°
to 841–2,167 µs and applies it at startup, during movement and after OTA
recovery. The knee outputs use the factory 400–2,400 µs mapping. The ESP8266
repeats all pulses at 50 Hz. [HOOYIJ specifications](https://www.amazon.com/dp/B0D5YBL2JX)

For a different hip model, a custom build can specify `SPIDER_HIP_PULSE_AT_1_US`
and `SPIDER_HIP_PULSE_AT_180_US`. The controller applies the existing trims in
logical angle units before translating to pulses. Check connector polarity,
horn indexing and unloaded joint clearance before running a gait.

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

The wireless target also listens to the factory D3 (GPIO0) infrared receiver.
The directional keys walk or sidestep, 1 and 2 turn, OK selects zero, * selects
sleep, 3 selects lie and # stops/stands. A held walk lasts up to 220 ms after its
last valid NEC frame. An IR press takes immediate control. For 250 ms following
a local key, socket movement requests receive no acceptance. A signed socket
stop always takes effect and cancels NEC repeat handling until the next full
key frame. The reported `control_source` identifies the most recently accepted
physical intent.

## ESP8266 wiring and gait

In the wireless build the front HC-SR04 uses GPIO1 for trigger and GPIO3 for
echo. For benches with an external wired controller the `lafvin-motion-uart`
ESP8266 target uses those pins for its 115200-baud UART instead. Disconnect
the ultrasonic module and isolate the onboard USB bridge’s TX before attaching
an external 3.3 V UART transmitter to GPIO3.

The servo output order is GPIO14, 12, 13, 15, 16, 5, 4, 2. The motion target reads the factory EEPROM trim bytes at offsets 0–7 on boot. Use the factory calibration procedure with the legs supported before bench testing a gait. Flash a build with the same EEPROM layout and skip a full erase if you need to retain factory trim. A blank trim region uses zero trim. The boot pose is the factory calibration zero. The normal resting and stop pose is `stand`.

- Walking actions are `forward`, `backward`, `shift_left`, `shift_right`, `turn_left` and `turn_right`.
- Poses are `stand`, `lie`, `sleep` and calibration `zero`.
- On the wireless board, a console or IR direction press plays one complete factory gait. Forward, backward and sidesteps use eleven 200 ms frames. Turns use eight. Holding the direction authorizes another cycle at its boundary. Releasing the button finishes the current cycle and returns to stand. Stop interrupts immediately.
- A legacy leased walk renews the current gait when the direction stays the same. On lease expiry, explicit stop or 250 ms without valid UART traffic during motion, the controller interrupts the gait and transitions to stand. A completed static pose is held until the next command.

The gait and pose values come from the vendor's `0.SpiderBot/actionarray.h` distributed with the [LAFVIN tutorial resources](https://lafvin-quadruped-spider-robot.readthedocs.io/en/latest/Introduction.html#resource-download). For original firmware recovery or calibration, see the [LAFVIN flash guide](https://lafvin-quadruped-spider-robot.readthedocs.io/en/latest/Programmingprogram.html).

## Rover socket

The ESP8266 signs in on `/actuator` as `spider-actuator`. Leased console
and client commands use `robot.motion.stream:1`; the C3’s LiDAR and IMU use
the spider vision resource. See the [robot bindings and lease contract](../../providers/robot-vision/MULTIPLE_ROBOTS.md).

## Verification

```sh
c++ -std=c++11 -Wall -Wextra -Werror -pedantic -I src tests/protocol_motion.cpp -o /tmp/spider-motion-test
/tmp/spider-motion-test
```

Before ground operation, verify the pinout and trim with the chassis supported.
Check the ESP8266 actuator session and its acknowledgements to a stand and a
stop command. Verify advancing LiDAR and IMU timestamps on the C3 sensor
connection.

## Joint tracking and servo-only odometry

The ESP8266 samples all eight **trimmed PWM targets** at 50 Hz and sends them with the actuator boot ID, uptime, motion state, and current keyframe. The wireless controller integrates these samples locally and reports the latest state in `spider_motion` on `/actuator`. The stock servos do not expose their measured joint angle or load.

| Field | Meaning |
| --- | --- |
| `joints` | Eight transmitted targets in factory GPIO order, actuator uptime, boot ID and motion keyframe. Keyframe 255 means idle. |
| `legs_body_mm` | Hip, lift joint, and foot coordinates for each leg. The body frame starts at the chassis center with X forward, Y left, and Z up. |
| `servo_odometry` | Pose `x_mm`, `y_mm`, and `heading_rad` relative to the origin, integrated path length, straight-line displacement, assumed support masks, fit residual and continuity. Heading is positive counterclockwise from above. |

Copy `include/leg_calibration.example.h` to `include/leg_calibration.h` and enter the geometry of the assembled chassis before building the ESP8266 actuator firmware. Use the center of the chassis as the origin and mark which end is forward. For each leg, measure the hip pivot and both shaft-axis directions in the body frame. At the chosen reference PWM targets, measure the vector from the hip pivot to the lift shaft, then from that shaft to the rubber contact point. Record the reference **trimmed** targets and the sign of each servo rotation about its axis. Use a unit vector for each axis. A calibration revision identifies that linkage setup. The firmware sends raw targets before these measurements and withholds metric coordinates until the calibration is valid.

The estimator aligns the same two or more presumed planted feet between samples. It uses the lowest modeled feet as candidates unless a custom pose or optional calibrated factory phase supplies the stance mask. To define factory masks, use six rows in forward, backward, shift-left, shift-right, turn-left, turn-right order. Each row has eleven entries, one per target keyframe. The entry describes support during the transition **to** that keyframe. Use 255 for the height-based default and mask bits 1, 2, 4, and 8 for front right, rear right, front left, and rear left. The last three columns of each turn row are unused.

Too few shared feet, inconsistent fitted foot positions, gaps, and actuator reboots break continuity. Subsequent valid samples can resume accumulation, with `continuous_from_origin` remaining false until reset. The residual tests consistency among feet. It cannot detect feet that slide together, servo stalls, or actual ground contact. This is planar dead reckoning using commanded geometry. Confirm the geometry against foot marks with the robot supported, then compare repeated straight runs, side steps, in-place turns, and return-to-origin paths on the intended floor before relying on accumulated distance. The latest valid increment is also available in the preceding body frame under `latest_body_delta`. The actuator connection can skip intermediate samples, so use the cumulative pose, origin epoch and rejection count for interval comparison. The C3 publishes independent LiDAR and IMU readings.

Send the signed command `mode=origin, action=zero` to reset the odometry reference without actuating the servos. This is distinct from `mode=pose, action=zero`, which moves the legs to the assembly-calibration pose.

## Authoring poses

Add named poses to a JSON file like [poses.example.json](tests/poses.example.json). The eight angles are in factory GPIO order. Each command interpolates to the target in 400–5,000 ms and holds the completed position. The ESP8266 checks each axis against the existing factory gait and pose envelope. A pose can declare which feet are expected to support the body during the move and final hold. Omit `stance_mask` or use 0 when support is unknown. A manipulation routine can send successive poses to approach, reach and retract without adding firmware actions.

For a custom target set `mode=joint_pose` and `action=custom` on the actuator connection.
Include `duration_ms`, `stance_mask`, and `angles_deg`. For the signature,
append the duration and mask as decimal integers and the angles as eight
comma-separated decimal integers, each field on its own line with no
trailing LF.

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
signed updates.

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
feature flag or counter is absent. The ESP32-C3 supplies independent
orientation and range telemetry.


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
`controller_placement_managed` for prior adoption.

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

## Archived S3 firmware

The deployed wireless S3 source is preserved on the `archive/spider-s3-camera-20261204`
branch. [Production source at the archived revision](https://github.com/michaelrolphone-cmyk/RiscRTE-System-Apps/tree/a7ce86dcd1da6710b516abd00223bbc65dd187a8/firmware/esp32cam-rear-lidar)

The earlier UART-host example, build profile, bench peer, and pinout are
preserved on the `archive/spider-s3-uart-camera-20261204` branch.
[UART source at the archived revision](https://github.com/michaelrolphone-cmyk/BiomeRTE/tree/613faa13cac14b49f157923ec42ea81b990584c5/firmware/spider)

## Swappable motion banks (MB01, wireless ESP8266)

Use the matching robot-vision provider and the signed MG90D actuator build.
A normal firmware OTA preserves the existing LittleFS partition, placement fence
and EEPROM trims. Never use a filesystem image upload for a motion update.
First boot without a selector uses the original controller. The sensor C3 and
the legacy UART build do not manage banks.

A bank is a **complete manifest of overrides**. Keep the JSON in version control
and merge edits into it before packing. Omitted names use their original routines.
Example from the repository root, with the simulation environment active:

```sh
runs="$HOME/.local/share/biome-spider-sim/runs"
python tools/spider_sim/export_bank.py "$runs/lafvin-v1" floor.mb --skills "$runs/skills-v2"
python firmware/spider/tools/motion_bank.py floor.json revised.mb
```

The exporter converts the saved forward winner and optional left/right turns and
strafes to 50 Hz integer GPIO targets. It rounds the forward period to a whole
tick and skips the entry ramp on repeated cycles. Add `--include-jump` for
the experimental hop. Playback verification checks targets and timings only.
The original hop passed 5 of 12 held-out simulation cases per seed. Neither
navigation nor learned recovery logic runs in the actuator.

For new actions, add an entry such as the following to the JSON and repack.
Rows contain eight logical degrees in GPIO order 14,12,13,15,16,5,4,2 followed
by milliseconds. Trims and pulse mapping are applied on the actuator.

```json
{"look_up":{"frames":[[65,90,90,120,115,90,90,60,400],[60,90,90,120,120,90,90,60,400]]}}
```

- 1–16 names, each 1–15 lowercase letters, digits or underscores starting with
  a letter. Control words are reserved. Each action contains 1–255 frames,
  with at most 512 frames total. Each frame lasts 20–5000 ms. Direction
  programs are limited to 5 seconds and other programs to 30 seconds.
  The optional zero-based `loop` index applies only to walking directions.
- Use `forward`, `backward`, `turn_left`, `turn_right`, `shift_left`, `shift_right`
  for walk, counted walk and gait. Explicit carpet gait remains independent.
  Pose keys are `stand`, `lie`, `sleep`, `zero`. Stop, disconnect and lease
  expiry always return moving actions to the compiled stand. The factory wave
  key is `hello` (routine alias `wave`). Other factory routine keys are
  `dance1`, `dance2`, `dance3`, `fighting`, `pushup`.

### Biome transfer and readback

1. Obtain managed Spider control as usual. Inspect `robot.motion.status:1`
   and require current idle motion, `state=0`, and `motion_bank_v1`. Let the
   controller provide placement and session credentials.
2. Supply the generated `.request.json` as inputs to `robot.motion.command:1`.
   This stages data and selects it without moving. The provider splits it into
   signed 320-byte chunks. Each step waits for the exact device sequence ACK.
   A queued reply only means the transfer started. Check fresh status until
   `motion.bank_transfer.state` is `active`. Compare `motion.motion_bank_v1`
   to the printed CRC32 interpreted as an unsigned integer and verify
   `motion.motion_names`. After timeout or interruption read the actual bank
   before retrying. The alternative JSONL messages must be delivered sequentially
   with an unchanged placement and an ACK between each, as in the install helper.
3. Invoke a new action with inputs
   `{"robot_id":"spider","mode":"named","action":"look_up"}` or use its
   existing walk, gait, pose or routine command. New names play once.
   Observe `motion_name` during playback. A high-level caller must still
   enforce its own spatial constraints and account for changed cycle times.
4. To restore the previous selection, send
   `{"robot_id":"spider","mode":"motion_bank","action":"rollback"}`.
   To disable every override use action `factory` and verify bank ID 0 with
   no active names. Check the matching device acknowledgement in both cases.

Binary layout is MB01 followed by 16 directory entries of little-endian
`<16sBB` (NUL-padded name, frame count, loop index) then contiguous `<8BH`
frames. Sequence, expiry, actuator session and placement are HMAC-bound.
CRC32 detects corruption. An upload stays in RAM until complete. The actuator
validates and reads back a spare file before atomically replacing the selector.
The previous file survives even a failed selector write. Corrupt data on boot
falls back to the previous bank, then to compiled motions. A corrupt selector
uses factory motions. Selection never starts a motion.

Run `python firmware/spider/tests/test_motion_bank.py` from the repository
root and `PYTHONPATH=.:tests python -m unittest test_motion_banks test_factory_routines test_wireless_actuator`
from providers/robot-vision in the streaming environment.
