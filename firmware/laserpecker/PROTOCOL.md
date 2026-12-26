# First-generation LaserPecker protocol evidence

This implementation targets an external ESP32 controller speaking Bluetooth LE
to an existing engraver. It does not replace the engraver's firmware.

## What was actually observed

The primary evidence is a public recording of an original LaserPecker L1 talking
to its Android application:

- Repository: <https://github.com/racarla96/LaserPecker-L1---Bluetooth-BLE-Debug>
- Pinned source commit: `3292b59e62b49c8d45aad0f5c0930218ea354e51`.
- Capture: `btsnoop_hci_240404_173223.log` (the separate phone bug report was not
  needed or inspected).
- Capture SHA-256: `3750fc78e1167a7ba860153378a30be46a2b555e2c3f12624e4864f37cccc62b`.
- Capture README identifies the device as L1. Its BLE name in the capture is
  `LaserPecker-043863`; the version reply reports software `102` and hardware
  `0x0122b130`.

The HCI log was decoded independently as btsnoop records, HCI ACL packets, L2CAP
channel 4 and ATT requests/notifications. Only the connection to that engraver
was used. `tests/capture_vectors.h` contains selected protocol observations,
including the complete set of 342 engraving line records. It does not copy any
third-party controller source code or include unrelated phone data.

**This is evidence from an L1, not a hardware test on the user's LP1 Pro.**
Discovery and a successful version/status exchange must precede commissioning.
Geometry, line interpretation and parameter meanings described as inferred
remain subject to a small supervised engraving test on the actual machine.

## BLE service

| Purpose | UUID | Properties in capture |
|---|---|---|
| Service | `00001000-0000-1000-8000-00805f9b34fb` | Primary |
| Commands | `00001001-0000-1000-8000-00805f9b34fb` | Read, write, write without response |
| Replies | `00001002-0000-1000-8000-00805f9b34fb` | Read, notify |

The Android client enables notifications, requests ATT MTU 517, and receives MTU
251. It then sends ordinary commands; no application authentication exchange is
present in this connection. This does not establish that every firmware variant
has identical requirements.

The captured writes use ATT Write Command, without response. Application replies
arrive as notifications. A 225-byte file packet requires ATT MTU at least 228 to
fit in one write. Smaller-MTU packet fragmentation is unverified; uploads should
report that limitation instead of silently truncating a packet.

## Frame format

Frames have `AA BB length function payload checksum_hi checksum_lo`. The length
counts function, payload and the two checksum bytes. The checksum is the unsigned
16-bit sum of function and payload bytes, in big-endian order. The maximum payload
representable by the one-byte length is 252 bytes.

Queries use function zero and five payload bytes. The captured request tag follows
the query selector. Replies do not repeat the query selector. A settings reply and
a version reply can have the same length; requests must be serialized and replies
interpreted in the context of the outstanding request. `parseVersion()` checks
the captured shape, not an independent identity tag.

| Operation | Captured full request |
|---|---|
| Status | `aabb080000060000000006` |
| Version | `aabb0800030b000000000e` |
| Settings | `aabb0800020c000000000e` |
| Stop engraving | `aabb08ff16000000000115` |
| Stop before upload | `aabb08ff2000000000011f` |
| Close completed packet upload | `aabb08ff19000000000118` |

The version response is `aabb0a0000660122b13003016d`. Its first payload field is
the big-endian software version, followed by a four-byte hardware version. Status
reports mode 6 while idle, mode 2 during preview and mode 1 during engraving in
this recording. No completed engraving is captured: it is stopped explicitly.

Stop is a software request over Bluetooth, not a guaranteed emergency power
disconnect. Some captured preview stops take approximately 1.4–1.6 seconds to
receive a response.

## Preview

The captured rectangle request is:

`aabb11020200c80066019001c1600402000002eb`

Its 14 payload bytes are state 2, width16, height16, x16, y16, tag `60`, step `04`,
power `02`, and two zero bytes. All multi-byte fields are big-endian. The inferred
units are 0.1 mm, consistent with the later documented command family. That makes
the observed rectangle 20 × 10.2 mm at x = 40 mm, y = 44.9 mm. The command starts
laser output; it is not merely an image preview in the browser.

The provisional work area is 100 × 100 mm. This limit belongs to this model
profile, not the generic frame encoder. It must change if actual model evidence
requires a different coordinate space.

## Packet file transfer

The recorded job consists of 11 packets. The sequence is:

1. Send the preparation stop and wait for its matching echo.
2. Announce packet count with function `05` and payload
   `[01, count_hi, count_lo, 20, 00]`.
3. Wait for `aabb080501000000000006`. The ready reply on this legacy device has a
   zero in the position called `rev` by newer LDS documentation. Requiring 1 here
   is incorrect for this recording.
4. Send packet zero, then wait for the matching packet acknowledgement before
   advancing. Repeat for each packet.
5. After the final packet acknowledgement, send the upload exit and wait for its
   matching echo. Upload completion does not itself start engraving.

A data frame is always 225 bytes:

`AA BB DE D0 index_hi index_lo useful_length data[216] checksum_hi checksum_lo`

The last packet is padded with zero bytes. Its useful-length byte excludes that
padding, while the checksum covers the entire padded payload. Acknowledgements
use function `D0` and payload `[index_hi, index_lo, useful_length, 00, 00]`.

The captured client waits roughly 0.11–0.13 seconds after each acknowledgement
before the next packet. Received packet acknowledgements arrive about 0.05–0.08
seconds after the writes. These are observations, not negotiated speed limits.
There is no retry in this capture; duplicate-packet retry behavior is unverified.

Packet zero contains a **216-byte header**, not the 64-byte header used by the
newer desktop raw-upload path. Its observed fields are:

| Offset | Bytes | Meaning |
|---|---|---|
| 0 | 1 | Type `40`, line/fill data |
| 1 | 2 | Width, 200 |
| 3 | 2 | Height, 102 |
| 5 | 4 | File ID, `0006d65d` |
| 9 | 4 | Number of lines, 342 |
| 13 | 203 | Zero-filled in this capture |

The remaining ten packets contain 2,052 bytes: 342 six-byte records. The last
packet has 108 useful bytes. Every record consists of three big-endian 16-bit
values interpreted as x, y and horizontal run length. Rows increase in y; even
rows traverse left to right, odd rows right to left. The final vertical stem
alternates `(108, even_y, 6)` and `(114, odd_y, 6)`, supporting a left boundary on
even rows and a right exclusive boundary on odd rows.

All 342 intervals are disjoint, in bounds, and reproduce exactly when reconstructed
as a binary raster and run-encoded using that convention. This establishes
consistency with the complete captured file; visual alignment on an actual Pro
remains an integration test. Browser pixels use zero for burn and nonzero for
skip. No unverified grayscale or type `10` raster command is sent.

The 4,850-packet cap is reported for the Android application's packet-transfer
path in the protocol research linked below. This caps line-record data at 174,564
records plus the header. A detailed dithered image can exceed that size even when
it fits the physical area; reject such a job before sending an announcement.

## Starting a stored job

The captured start request is:

`aabb140101641e0006d65d019001c11a0101000003032f`

The 17-byte payload is state 1, power 100, wire-speed byte 30, file ID32, x16,
y16, tag `1a`, pass count 1, and the four captured bytes `01 00 00 03`. The full
meaning of those last fields is unresolved. They are retained as the first-
generation profile's captured values; newer model start commands are not
substituted. The exact user-interface mapping of speed/depth is also unverified
for this L1 recording. Calling the wire byte a tested physical speed would be
incorrect.

The start acknowledgement is `aabb080101641e00000084`. A later status response
reports engraving mode, working state 1, power 100, wire-speed 30 and the same
file ID. The capture then contains an explicit stop and its echo.

Only a deliberate start action should send this command. Reconnecting, receiving
an acknowledgement, restoring a saved UI, or rebooting the ESP32 must not start
or repeat a job.

## Additional references and limits

- Modern protocol research, useful for comparison but not a substitute for the
  first-generation capture:
  <https://github.com/nerdocs/pyrograph/blob/main/docs/protocol.md>.
  Its hardware evidence is primarily LP2 and LP5; the Android packet section
  describes the separate `D0` transfer family.
- Manufacturer software compatibility matrix:
  <https://support.laserpecker.net/hc/en-us/articles/9793175374735-Firmware-Compatibility>.
  It distinguishes original LP1, LP1 Pro and LP1 Plus; model names are not
  interchangeable.

The public capture repository provides no code license. This project independently
implements the observed wire facts and includes factual test vectors, not its
archives or a third-party program. Pyrograph's GPL source was not copied into this
implementation.

## Reproduce software validation

From this directory:

```sh
g++ -std=c++11 -Wall -Wextra -Werror -pedantic \
  -fsanitize=address,undefined -fno-omit-frame-pointer \
  tests/test_protocol.cpp -o /tmp/lp1_protocol_tests
/tmp/lp1_protocol_tests
```

If the runtime runs under a tracer, LeakSanitizer itself cannot start. In that
case `ASAN_OPTIONS=detect_leaks=0 /tmp/lp1_protocol_tests` retains address and
undefined-behavior checks while disabling the unsupported leak checker.

The tests check external captured request/reply bytes, every captured line,
every split point of a captured reply, coalesced replies, checksum corruption,
overflow, incomplete frames, maximum frame length, range validation and stale or
mismatched packet acknowledgements. Passing these tests establishes software
behavior against recorded traffic; it does not establish a completed hardware
commissioning test.
