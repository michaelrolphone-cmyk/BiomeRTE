# Dedicated spider scan motion: physical model evidence

The selected `mapping_sweep` action makes a nine-view body sweep and returns to
standing in **9.1 seconds**, using **21 integer keyframes**. Its body pose is
produced by the existing free-body MuJoCo/contact model; no base rotation or
translation is imposed. The result is a useful local scan template, not a
complete-room scan and not a physical-hardware qualification.

## What was optimized

A fixed grid of 25 candidates was evaluated on rug, hard-floor and low-output
training conditions. The objective was the worst-case union of usable viewing
directions divided by action duration, subject to support, final pose, drift,
foot-displacement and complete-view capture checks. All nine scheduled views
had to produce a usable observation. This is the best candidate within that
bounded search, not a proof of a global optimum.

The selected joint targets use common hip offsets of −26, 0 and +26 degrees,
22-degree folding of the front or rear knee pair, and −20-degree support-knee
targets. The middle band returns both pairs to the standing knee target.
Each view has a 400 ms approach and 400 ms hold. The body achieves substantially
smaller angular excursions than the joint target angles; the room evaluator
uses the achieved rotations and translations.

## Qualification results

All **26/26** single-action conditions passed: the five training cases and
eight verification cases, each at 2 ms and 1 ms integration steps. GPIO targets
were replayed at the firmware's 10 ms update cadence, and simulated LiDAR
observations were sampled at 5 Hz.

| Observed quantity | Range across 26 conditions |
| --- | --- |
| Usable captures per action | 12 |
| Scheduled viewpoints receiving a usable capture | 9 / 9 |
| Achieved sensor-axis azimuth span | 25.79–27.58° |
| Achieved sensor-axis elevation span | 12.27–13.35° |
| Peak chassis tilt | 6.32–6.84° |
| Peak chassis displacement from its start | 5.48–8.38 mm |
| Final chassis displacement from its start | 0.001–2.69 mm |
| Final heading error | 0.002–0.79° |
| Final joint error | 0.24–0.32° |
| Fraction of time with all four foot contacts | 98.17–100% |
| Longest interval with fewer than three foot contacts | 0–4 ms |
| Greatest horizontal foot displacement from its start | 19.75–24.31 mm |

Maintaining contact does not mean the feet remain fixed in place. The scan
model permits the feet to move against the modeled carpet resistance; the
25 mm foot-displacement limit has a margin of only about 0.69 mm in the most
demanding evaluated case. These are unmeasured geometry, torque, load and
contact priors. The actual carpet result remains to be checked on the robot.

Three successive sweeps were also evaluated without resetting physical state,
joint velocities, contacts or carpet anchors between cycles. Rug and
low-output cases were checked at both integration steps: **4/4 passed**. Each
27.3-second run obtained a usable sample at all 27 requested viewpoints and
38 usable frames in total. Final displacement in these two carpet cases
remained below 0.019 mm in the model. This small repeated-cycle result must
not be interpreted as a measured physical positioning accuracy.

## Comparison with fighting

The factory fighting table and the recently trained fighting gesture are
different motions. The factory action pitches the body and oscillates common
hip targets. The trained action waves the front feet sequentially. Both exact
programs were retained as baselines.

| Fine-step rug result | Factory fighting | Trained fighting | Mapping sweep |
| --- | ---: | ---: | ---: |
| Program duration | 6.0 s | 8.9 s | 9.1 s |
| Viewing-direction union, all sampled poses | 1.214 sr | 0.626 sr | 1.211 sr |
| Usable captures during the exact program | 0 | 2 | 12 |
| Viewing-direction union, usable captures | 0 sr | 0.563 sr | 1.211 sr |

The dedicated action's geometric viewing-direction envelope is approximately
the same size as the factory fighting sweep. Its benefit is deliberate
sampling holds, lower foot displacement and a repeatable distribution of
usable viewpoints. Whole-room improvement must come from changing headings,
moving to remove occlusions and coordinating complementary observations with
the peer rover.

The zero factory count means that its continuous six-second motion had no
sample satisfying this study's conservative stability rule. It does **not**
mean that the real sensor returns no data, nor that its observations could
never be used with a validated capture-time motion-compensation method. A
pause after the action would also add standing observations; that pause is
not part of the original factory program evaluated here.

## Capture and frame conventions

Every accepted frame requires four foot contacts and an uninterrupted preceding
200 ms interval with angular speed at most 5°/s and linear speed at most
0.02 m/s, checked at every physics substep. This is a modeling acceptance
rule, not a claim that the actuator has foot-contact sensors.

The C3 source sets the forward VL53L5CX to 64 zones and 5 Hz. The existing
projection code uses a 45° × 45° optical field, both native grid axes inverted,
and axial depth. The physical rig's mounting transforms remain unmeasured in
`spider-body-model.json`. This study explicitly uses a nominal forward optical
axis and the existing navigation-model sensor offset `[0.046, 0, 0.032]` m in
the chassis frame.

`R_world_body` maps body vectors into world coordinates. Body axes are forward,
left and up. Optical axes are right, down and forward. Each `sensor_frames`
entry stores its actual body pose, full optical rotation, sensor position,
contact flags and capture eligibility. A consumer must not replace these
values with the requested servo angles or add the nominal mount offset twice.

The firmware timestamps successful LiDAR read completion, not a published
per-zone exposure interval. Stable holds reduce the error caused by that
unknown interval. No per-zone acquisition times are invented in the study.

## Runtime boundary and bank artifact

The starting scope is an **achieved stand**. The first 500 ms neutral frame
does not qualify transitions from arbitrary poses such as sleep or a splayed
dance. A mission should prepare with the previously qualified stand/replant
action when needed and then establish a stable sensor interval. That
preparation time belongs in the mission cost.

`selected-scan-program.json` contains the exact selected action. The combined
candidate bank keeps every prior program unchanged and adds `mapping_sweep`:
**16 actions, 482 frames, 5,112 packed bytes**. It has not been uploaded to a
robot. Its SHA-256 is recorded in `bank-check.json`.

## Reproduce

From the repository root, using an environment with the dependencies in
`tools/spider_sim/requirements.txt`:

```sh
OPENBLAS_NUM_THREADS=1 python tools/spider_sim/scan_motion_study.py \
  --output /tmp/spider-mapping-sweep-recheck
```

Add `--search` to rerun all 25 search candidates before qualification. The
default command reevaluates the frozen selected action across all 26 cases,
both fighting baselines on three conditions at both step sizes, and all four
persistent-state repeated runs. It records source hashes and runtime versions.

```sh
cd tools/spider_sim
python -m unittest test_scan_motion -v
```

The seven focused tests cover observation-window resets, a motion spike
between sensor frames, contact loss, spherical viewing-direction coverage,
optical-frame transforms, preservation of one physical body over repetitions,
and fit of the exact action alongside the existing 15-action bank.

`physics.json` is the frozen input to the room comparison. `physics-current.json`
is the final portable-script reproduction, including repeated-state results
and current source fingerprints. `physics-current-check.json` verifies that
both room input trajectories and all 26 original single-action result rows
are exactly unchanged. The frozen room input is retained to preserve the
comparison's original content hash.
