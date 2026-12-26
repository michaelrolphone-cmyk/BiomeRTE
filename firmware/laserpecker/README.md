# ESP32 Bluetooth controller for LaserPecker LP1 / LP1 Pro

This firmware turns an ESP32 into a local Wi-Fi controller for a first-generation
LaserPecker. Open its browser interface, connect the ESP32 to the engraver over
Bluetooth LE, prepare an image, transfer it, and explicitly start the job. The
LaserPecker keeps its existing firmware; the ESP32 needs only USB power and its
initial USB firmware installation. No GPIO wiring to the engraver is required.

**Status: experimental LP1-family implementation, awaiting commissioning on the
owner's LP1 Pro. No board has been flashed and no physical engraving test has
been performed as part of this implementation.** Software tests use an actual
original-L1 Bluetooth recording, including a complete transferred job. That
recording is not a test on a Pro. [PROTOCOL.md](PROTOCOL.md) identifies the pinned
capture, observed commands, inferred fields, and exact limits of the evidence.

## Hardware and build targets

The firmware uses Wi-Fi and BLE without display, camera, external RAM or GPIO
requirements. Each target uses a 4 MiB flash layout with two application slots
for OTA updates and a partition for the staged image.

| PlatformIO environment | Board profile | Intended hardware | USB bootloader offset |
|---|---|---|---|
| `lp1-c3` | `esp32-c3-devkitm-1` | ESP32-C3, including a compatible C3 Super Mini | `0x0` |
| `lp1-s3` | `esp32-s3-devkitc-1` | ESP32-S3 development board with at least 4 MiB flash | `0x0` |
| `lp1-esp32` | `esp32dev` | Original ESP32 development board with at least 4 MiB flash | `0x1000` |

Choose the environment for the actual chip. A C3, S3 and original ESP32 image
are not interchangeable. The C3 and S3 targets enable native USB CDC logging;
the original ESP32 target normally uses its board's USB-to-UART bridge.

The implementation recognizes the legacy GATT service `1000` with command
characteristic `1001` and notification characteristic `1002`. It enables the
LP1 command profile only after receiving firmware in the configured LP1 or
LP1 Pro-family ranges. LP1 Plus and other models remain unsupported. Additional
ISSC, FFF0 and ABF0 profiles can be discovered for diagnostics, without enabling
their engraving commands. A device name alone never establishes compatibility.

## Build and package

From this directory:

```sh
python -m pip install platformio==6.2.0
export PLATFORMIO_SETTING_ENABLE_TELEMETRY=no
python -m platformio run -e lp1-c3
python tools/package_firmware.py --environment lp1-c3
```

Replace `lp1-c3` with the selected environment. Dependencies are pinned in
[platformio.ini](platformio.ini): Espressif32 platform 6.10.0, NimBLE-Arduino
2.3.6 and ArduinoJson 7.4.2. The packager uses esptool 4.5.1 from that platform.

The default package directory is `.pio/release/<environment>/`. It contains:

| File | Purpose |
|---|---|
| `firmware-usb.bin` | Combined initial/recovery image, flashed at offset `0x0` for every target |
| `firmware-ota.bin` | Application-only image for the browser firmware update form |
| `firmware.bin` | Original application image; identical to the OTA image |
| `bootloader.bin`, `partitions.bin`, `boot_app0.bin` | Individual flash components |
| `manifest.json` | Chip/board, component offsets, file sizes and SHA-256 hashes, source snapshot, qualification status |
| `SOURCE.txt` | Git checkout commit used when packaging |
| `README.md`, `PROTOCOL.md` | Installation guidance and protocol evidence |

The packager checks image chip IDs, the partition layout and application size,
and verifies every segment byte at its expected offset after merging. For a
local package made before committing, the manifest records
`working_tree_dirty: true` and hashes the actual project files. CI builds the
checked-out revision immediately before packaging. Generated binaries and
`.pio/` contents are excluded from Git.

Optional arguments include `--build-dir`, `--output-dir`,
`--platformio-core-dir`, `--esptool` and `--boot-app0`. For example:

```sh
python tools/package_firmware.py --environment lp1-c3 --output-dir /tmp/lp1-c3-release
```

## Initial USB installation

For a board connected to your development computer, PlatformIO can install the
build and its component images:

```sh
python -m platformio run -e lp1-c3 -t upload --upload-port PORT
python -m platformio device monitor --port PORT --baud 115200
```

Substitute the actual serial port for `PORT`. Alternatively, install the packaged
combined image with esptool 4.5.1:

```sh
python -m esptool --chip esp32c3 --port PORT write_flash 0x0 firmware-usb.bin
```

Use `esp32s3` or `esp32` for the other targets. This combined image already places
the original ESP32 bootloader at `0x1000`; do not shift the entire combined image.
Its filled gaps overwrite NVS, resetting saved Wi-Fi credentials and the browser
password. Use the application-only OTA file for routine updates that retain
settings. The combined image is not a complete device backup.

## Provisioning and connection

At boot the ESP32 creates a password-protected network named
`LP1-Bridge-<device suffix>`. It generates a random 16-character password on first
boot, stores it in NVS and prints the access details to the serial console at
115200 baud. If USB CDC becomes available after the boot message, send `info`
or `?` followed by a newline to print those details again.

1. Join the displayed ESP32 Wi-Fi network using its generated password.
2. Open `http://192.168.4.1/`.
3. Sign in with username `admin` and the same generated password.
4. Optionally enter your home/workshop Wi-Fi under **Network and firmware**.
   The setup access point remains available. The connection panel displays the
   current station address when the ESP32 joins that network.
5. Close the LaserPecker phone app if it holds the engraver's Bluetooth
   connection. Use **Find engravers**, select the actual device and connect.
6. Check the reported model, firmware and fresh device status. For an unfamiliar
   unit, use **Connection diagnostics → Read Bluetooth services** to inspect its
   actual GATT layout.

The HTTP interface is local and uses Basic authentication. Keep credentials out
of URLs and use it on the controller access point or a trusted local network.
There is no cloud service or public endpoint in this firmware.

## Preparing and running a job

The browser converts PNG/JPEG images locally. It offers threshold conversion for
text/logos, Floyd–Steinberg dithering for photographs, inversion, proportional
sizing, and positioning within the provisional 100 × 100 mm work area. Black
pixels represent engraving. Placement coordinates start at the top-left.

**Save image to controller** stages a 0/255 raster on the ESP32. **Transfer to
engraver** sends its encoded file over BLE. **Engrave** is a separate explicit
command. A transfer never starts a job automatically. Editing the browser image
or its placement disables transfer/start until the new image has been saved.

Transfer and engraving require **Enable experimental job commands** for the
current Bluetooth connection. This selection resets on disconnect and restart.
The toggle reflects two material uncertainties documented in
[PROTOCOL.md](PROTOCOL.md):

- The horizontal-run interpretation reproduces all 342 line records from the
  original L1 recording. Physical size, positioning, line direction and engraving
  appearance still need verification on the actual Pro.
- **Depth** accepts 1–100 and currently maps to the wire value `101 - depth`.
  That UI mapping is provisional for this first-generation protocol; it is not
  a calibrated speed or burn-time measurement on the user's machine. The start
  packet also retains four captured profile bytes whose meanings are unresolved.

Start with model/status identification, then check a small outline and Stop on
the actual machine before a small supervised engraving sample. Preview emits
laser light. The Stop control is a Bluetooth software command and reports its
confirmation state; it does not remove electrical power from the engraver.

The firmware waits for the exact acknowledgement of each packet, preserves the
captured inter-packet pacing, and requires the closing acknowledgement before
marking a file uploaded. A timeout or lost connection does not retry or resume a
job. Rebooting or reconnecting clears uploaded/experimental state. A staged image
is disposable and is removed at boot.

Uploads require negotiated ATT MTU of at least 228 bytes. The 4,850-packet model
limit can be reached by detailed dithered images even below the physical size
limit; the controller detects that before starting a transfer. Reduce the image
size or choose threshold conversion when reported.

## OTA updates

Disconnect the engraver, expand **Network and firmware**, select
`firmware-ota.bin` for the same ESP32 chip, and choose **Install firmware**.
The ESP32 checks and installs the uploaded application before scheduling its
restart. Saved network settings and the admin password remain in NVS. Reconnect
to the controller afterward. OTA updates this ESP32 bridge only; it does not
change the LaserPecker's firmware.

## HTTP API

All endpoints require HTTP Basic authentication. Every POST also requires
`X-LP-Request: 1`. The browser supplies that header automatically. Parameters use
form encoding unless the row specifies multipart. Do not put passwords in URLs.

| Method and path | Input / result |
|---|---|
| `GET /api/status` | Connection, model, version, fresh-status age, busy/action flags, operation, job and traffic diagnostics |
| `GET /api/gatt` | Discovered service and characteristic properties |
| `POST /api/scan`, `GET /api/devices` | Begin scan; read results and scanning state |
| `POST /api/connect` | `address`, `address_type` from the current scan |
| `POST /api/disconnect` | Release the Bluetooth session |
| `POST /api/query` | Request current device status/version |
| `POST /api/experimental` | `enabled=0` or `1` for the current connection |
| `POST /api/preview` | `width_tenths`, `height_tenths`, `x_tenths`, `y_tenths`, `power` (1–5) |
| `POST /api/stop` | Priority stop; wait for device confirmation |
| `POST /api/job?width=…&height=…&x=…&y=…` | One multipart file, row-major 0/255 pixel bytes; dimensions in pixels at 10 px/mm, x/y in 0.1 mm |
| `POST /api/transfer` | Transfer the staged file; does not engrave |
| `POST /api/start` | `power` 1–100, `depth` 1–100, `passes` 1–255 |
| `POST /api/wifi` | `ssid`, `password` in the request body |
| `POST /api/update` | One multipart application `.bin` file for this ESP32 chip |

An HTTP 202 response means the request was accepted; it is not evidence that
the laser has completed it. Read `/api/status`. Errors return an HTTP error
status with `{"error":"description"}`. Commands are refused when the relevant
profile, current-session transfer or fresh idle state is missing.

## Software verification and CI

```sh
g++ -std=c++11 -O1 -g -Wall -Wextra -Werror -pedantic -Iinclude \
  -fsanitize=address,undefined -fno-omit-frame-pointer \
  tests/test_protocol.cpp -o /tmp/lp1-protocol-tests
/tmp/lp1-protocol-tests
g++ -std=c++11 -O1 -g -Wall -Wextra -Werror -pedantic -Iinclude \
  -fsanitize=address,undefined -fno-omit-frame-pointer \
  tests/test_transfer.cpp -o /tmp/lp1-transfer-tests
/tmp/lp1-transfer-tests
node tests/test_ui.cjs
```

The protocol tests use external capture bytes and every recorded line. Transfer
tests exercise acknowledgements, duplicates, pacing, timeout, cancellation and
the absence of automatic Start. The dependency-free JavaScript tests exercise
controller-state gates, Stop availability, stale/unsaved state, raster conversion,
bounds and request headers. They do not claim rendered-browser testing.

The `laserpecker-esp32.yml` workflow runs those tests, builds all three targets
and publishes a separate package artifact for each target. Build and fixture
success establish software behavior; hardware commissioning remains a separate
result to record after testing the user's actual board and engraver.
