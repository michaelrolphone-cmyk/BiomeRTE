# Spider gait lab

Train and compare walking, turning, strafing and hopping on a free LAFVIN quadruped in MuJoCo. Commands drive eight position servos; chassis travel comes from dynamics and contact. The lab has no hardware control or firmware write path.

The previously installed trained motions failed the user's carpet test: the feet did not visibly lift and the robot vibrated in place. Their earlier simulated displacement and completed controller cycles do not establish physical locomotion. This revision adds foot-release criteria, staggered swing and weight transfer, passive carpet-fiber resistance, and simulation of the exact integer motion-bank playback. These changes require new experiments. A simulation pass remains separate from physical validation.

## Current all-motion result

The [complete result and evidence](evidence/all-motion-v19/README.md) cover all sixteen dynamic actions. All six travel directions and all nine finite poses/gestures passed every one of the 26 exact-program checks per action. Stand also passed 130 preserved starting states. The separately qualified fifteen-action bank uses 461 of 512 frames. Jump passed only two hard-floor checks and remains excluded from that bank; the complete sixteen-action candidate and all failed results remain available.

The [offline report](evidence/all-motion-v19/Spider-All-Motions-Report.html) contains all sixteen verified simulation replays. The [rebuild instructions](evidence/all-motion-v19/REPRODUCE.md) use the archived source and selected inputs through the normal exporter. Source b76b605 passed all 110 simulator tests and both GitHub CI workflows. These are results on inspected model conditions with unmeasured physical parameters; the robot's carpet validation and a qualifying jump remain open.

## Start a fresh experiment

Use Python 3.12 and a C++17 compiler for the native firmware reference and playback tests. From this directory:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
./verify-reference.sh
./spider-lab test
./spider-lab train runs/carpet-clearance-v5 --suite profiles/carpet_v3.json --seed 73 --population 24 --generations 16 --seconds 11 --benchmark-seconds 11 --workers 4
./spider-lab status runs/carpet-clearance-v5
./spider-lab replay runs/carpet-clearance-v5 --case v3-loaded-pile9 --mode trained
./spider-lab report runs/carpet-clearance-v5 --case v3-loaded-pile9
open runs/carpet-clearance-v5/report.html
```

The installed Mac launcher is `~/.local/share/biome-spider-sim/spider-lab`. It resolves relative run paths from that installation directory; when selecting a profile explicitly with that launcher, use `--suite current/profiles/carpet_v3.json` or an absolute path. The commands above run directly from the source directory. Set `SPIDER_PYTHON` to use another pinned interpreter with the repository launcher. Supply the run directory immediately after `train` and keep each experiment in a separate directory. The current default suite is `carpet_v3.json`. A different profile or source revision needs another directory.

The current forward search evaluates at least three full gait cycles, so the actual trial duration can exceed `--seconds`. This supplies enough complete swings to assess slower candidates. No background job is required.

### Versioned carpet suites

`profiles/carpet_v2.json` retains the initial pile-release uncertainty suite. Its inspected holdout exposed failures at 14 mm pile and at the low-output corner. `profiles/carpet_v3.json` explicitly moves those known failure conditions into training and declares eight new holdout combinations. The old cases are no longer blind validation for v3. The first Mac v3 search also selected clear but sub-minimum-speed walking; the subsequent v4 run uses the corrected feasibility objective. Its reused v3 verification suite is retained evidence, not a newly blind experiment. V4 exposed systematic heading drift during exact bank replay despite passing foot clearance. V5 adds differential stride and retains the same declared verification conditions. Keep suite versions and run directories distinct; preserve the earlier failures when interpreting new results. A suite file or a runnable command is not evidence that a candidate has passed it.

## What counts as useful walking

`clearance.py` measures achieved world-space toe gaps, contact and actual hip motion. The commanded lift identifies when a swing was requested; it cannot itself satisfy clearance. Gaps are measured from the top of the local plane or finite seam geometry, including toe radius. The current carpet suites declare these experimental requirements:

| Requirement | Current value |
| --- | --- |
| Gap above the modeled pile | At least 3 mm beyond the declared pile height |
| Clear interval in the observations | At least 100 ms of consecutive sufficiently clear observations without toe contact |
| Completed requested swings | At least two on every leg |
| Achieved hip advance during a swing | At least 8° between its first and last observed hip positions |
| Hip travel performed without sufficient clearance | At most 25% of total swing hip travel |

Every considered swing on every leg must pass. A brief clearance spike, a stationary lifted knee, repeated hip oscillation without net advance, or one good leg cannot hide another leg's failure. The observed portion of an unfinished swing is included once it has measurable movement; stopping before advance does not supply a completed swing. These thresholds are declared requirements, not measurements of the user's carpet.

The forward search observes feet at its 10 ms servo sample intervals. It cannot prove that contact never occurred between those observations. Maneuver and exact-export evaluation observe foot gap, contact and achieved hip position at each 1 ms or 2 ms physics integration step, including return and settling. Use that finer evidence for export qualification; do not describe the search score alone as proof of continuous physical clearance.

Forward acceptance also requires stable progress of at least 8 mm/s, less than 15° final yaw and peak lateral deviation below 35% of positive forward displacement per case. Separate fitness ranges rank fallen, dragging, clear-but-insufficient, and qualified motion in that order. An additional all-cases feasibility tier prevents a large gain in one condition from compensating for a failure elsewhere. Only within a feasible tier does the optimizer compare speed, drift, heading and tilt. The benchmark checks the trained candidate at both 2 ms and 1 ms physics integration steps, compares aggregate scores and paired wins with the factory and carpet controls, and checks that stand drifts less than 5 mm. Holdout cases do not update the search distribution. Inspect per-leg swing evidence, lateral drift, heading, saturation and timestep sensitivity alongside the aggregate result.

### Staggered swing and weight transfer

The forward generator in `gaits.py` has twelve parameters:

| Parameter | Role |
| --- | --- |
| `stride_deg` | Hip stroke |
| `lift_deg` | Requested knee lift |
| `period_s` | Full gait period |
| `duty` | Planted share of the cycle |
| `rear_phase` | Rear timing offset within the staggered schedule |
| `sweep_deg` | Short reverse sweep during unloading and lift |
| `front_ratio` | Front-to-rear stride ratio |
| `stance_deg` | Front/rear stance offset |
| `lift_share` | Swing share spent raising the foot |
| `lower_share` | Swing share spent lowering the foot |
| `weight_shift_deg` | Supported-leg hip motion intended to unload the swinging foot |
| `side_bias` | Differential right/left stride to correct systematic heading drift |

The swing sequence raises the foot, advances it while the requested lift remains on a plateau, then lowers it with the stroke held at its endpoint. Four phase offsets stagger the swing requests. Supporting hips also shift the body away from the foot scheduled to lift. This weight transfer is a command; contact simulation must establish whether it actually unloads the foot. Current forward search bounds use 2.4–4.8 s periods, 36–60° requested lifts and 4–28° weight-shift amplitudes. These are search bounds, not hardware recommendations.

Cross-entropy search refits its sampling distribution to the best fifth of a generation while retaining exploratory samples. Fitness combines 55% mean and 45% worst training score within the feasibility tiers. The original eight-parameter family and the eleven-parameter clearance family remain evaluable unchanged. The twelve-parameter starting pose comes from a faster, foot-clearing training candidate with systematic yaw; differential stride lets the search correct that yaw. These are training-derived initialization values, not independent validation.

## Carpet model and its limits

`CarpetContact` adds a bounded passive horizontal hold below a declared pile height. Each toe gets an anchor at its position when it enters the pile. A spring and velocity-opposing damping resist horizontal movement; vertical extraction above the release height removes the anchor and discards its stored energy. The force is applied through the toe Jacobian. It does not propel the body or prescribe a toe trajectory. Recorded engagement and release counts help explain a run.

The terrain profile controls `pile_mm`, `fiber_force_n`, `fiber_stiffness_n_m`, optional `fiber_damping_n_s_m` and `fiber_release_margin_mm`, alongside friction and contact compliance. The bounded spring and damping use separate shares of the total force cap. Carpet suites vary pile height, force, geometry, load, servo output and seams across training and holdout cases.

These values are **unmeasured uncertainty priors**. They are not fitted material properties or an identified explanation of the physical failure. The simulator still uses idealized capsules and spheres, a rigid plate, compliant Coulomb contact and torque-limited position servos. Detailed fiber entanglement, gear backlash, servo supply coupling, actual mass asymmetry and leg-to-leg collisions remain unmodeled. Motor-output sweeps are sensitivity studies, not a battery-voltage model. A modeled toe-release pass does not establish reliable walking on the real carpet.

## Complete motion catalog

The current search and exporter cover sixteen dynamically replaceable actions:

| Group | Action names |
| --- | --- |
| Travel | `forward`, `backward`, `shift_left`, `shift_right`, `turn_left`, `turn_right` |
| Hop | `jump` |
| Poses | `stand`, `lie`, `sleep` |
| Gestures | `hello` (the `wave` alias), `fighting`, `pushup`, `dance1`, `dance2`, `dance3` |

`zero` remains the exact compiled assembly-calibration pose, intended for supported legs. It is explicitly represented as a reference and does not consume one of the sixteen bank slots. Transport/control operations such as stop, finish, origin and calibration save are not learned motion names.

Each travel direction has its own parameter distribution. New fourteen-parameter searches hold the support direction before a foot lifts, throughout its swing and lowering, and for an explicit `support_dwell` after lowering. They also select the planted knee angle independently of the peak lift. Support transfers only during the remaining commanded four-foot stance interval. The phase-spacing check rejects overlapping protection intervals; actual contact and clearance still require physical simulation. Earlier twelve-parameter Gaussian and thirteen-parameter dwell trajectories remain replayable without changed targets. The planted knee adjustment is applied before startup interpolation, so the first target remains the exact compiled stand pose and peak lift does not increase accidentally. Backward and lateral travel rotate the entire physical-joint cycle, including leg order, lifting and support transfer, before destination GPIO mapping. Counterclockwise turning reflects the complete clockwise cycle. Each is still evaluated against the actual rectangular model and uncertainty cases; geometric symmetry is a seed, not qualification. All translations require at least 8 mm/s, less than 15° yaw and cross-axis displacement below 35% of progress, as well as every-foot clearance. Turns require more than 35° in four cycles with less than 60 mm drift and the same release criteria.

New skills searches optimize exact compressed integer programs at both 2 ms and 1 ms integration steps for every action. `--max-error-deg` defaults to 1° (`0` requests lossless compression), and `--frame-ms` defaults to 20 ms. Those choices are stored in the immutable run configuration. Earlier dense-program searches remain historical evidence; their scores do not qualify a compressed candidate. A final composed bank still needs its own complete export check, including stand transitions from the actual selected pose programs.

Finite poses and gestures have separate achieved-motion contracts in `named_actions.py`. A stationary pose cannot substitute for a wave, pushup or dance. Repositioned feet must remain clear during their actual hip motion through lowering and replanting. Release windows are derived from the exact target sequence; constant-hip planted body rocking is not mislabeled as a free-foot sweep. Stand is trained from actual lie/sleep trajectories and qualified from the composed bank's lie, sleep and dance terminal poses without resetting the physical state. Other action qualification starts from stand; arbitrary direct pose-to-motion transitions are not claimed.

Train the complete catalog in one source-pinned directory, or use disjoint action runs so independent searches can proceed in parallel:

```bash
./spider-lab skills runs/travel --suite profiles/carpet_v3.json --seed 613 --population 16 --generations 8 --workers 4 --forward-seed runs/carpet-clearance-v5 --actions forward backward shift_left shift_right turn_left turn_right jump
./spider-lab skills runs/named --suite profiles/carpet_v3.json --seed 614 --population 12 --generations 6 --workers 4 --actions stand lie sleep hello fighting pushup dance1 dance2 dance3
python export_bank.py runs/carpet-clearance-v5 runs/complete.mb01 --skills runs/travel runs/named --max-error-deg 1
./spider-lab motion-report runs/complete.mb01
./spider-lab bundle-motions runs/complete.mb01 runs/complete-evidence.zip --runs runs/travel runs/named
```

The exporter requires the complete set by default when skills runs are supplied. Missing or ambiguous actions are errors. Use `--actions` only to request an explicit subset. Per-action training source, configuration digest, search generation and suite remain in the qualification receipt when combining runs. Old navigation/recovery fixtures are independent controls; they do not qualify a new motion bank.

To replace an independently retrained action, include its new run and select it explicitly, for example `--skills runs/travel runs/named runs/jump-v7 --action-source jump=runs/jump-v7`. There is no implicit last-file-wins rule. The combined bank still requires fresh qualification of every requested action.

The offline motion report always lists the complete catalog, including failed or missing actions. It shows separate training and verification counts at normal and fine integration, with a case-group selector for the physical measurements. Older verification-only reports remain explicitly incomplete. Its optional animation reruns the exact stored frames and is included only if the selected case agrees with the saved qualification metrics. Select a training replay with `motion-report BANK --group training --case CASE_ID`; add `--resolution fine` to replay its saved fine-step result. The viewer labels the prepared replay's group, case and integration step independently of the table selection. The evidence bundle includes source-pinned run configurations, search generations, per-case results and a checksum manifest. A failed export bundles its unqualified candidate; it cannot accidentally include an older successful bank left at the same output path.

Selected runs also retain their selection record, original training configuration and state, exact selected programs, and source-bound qualification. Supply `bundle-motions BANK OUTPUT --runs RUNS --evidence PATHS` to include explicit files or directories containing bounded selection attempts, rejected trials, or other diagnostics. The bundle preserves their directory layout and checksums every included file. Its manifest distinguishes the packaging checkout from the source fingerprint and runtime that actually qualified the motion programs.

The survey/recovery consumer uses the same learned → carpet → factory gait priority. An installed finite gesture is a single named command with one acknowledgment, rather than the streamed factory frame sequence. Its completion check binds the command, bank and action and observes actual idle completion. Observation bounds follow the firmware's admitted durations: up to 30 s plus 2 s observation for a named program, and up to 5 s plus 500 ms return and 2 s observation for one learned gait. Timeout or an interrupted return to stand never becomes a successful named completion. These consumer changes require normal provider publication; creating a simulation bank does not deploy them or operate the robot.

### Jump

A jump is a vertical hop from rest. A passing attempt needs at least 20 ms without ground contact, at least 2 mm of minimum-toe gap above the local surface and pile at the best instant, and at least 2 mm of center-of-mass rise above standing during that flight, followed by stable four-foot support. The evaluator retains pile resistance while removing raised seams from jump cases. The simulated jump criteria must pass at both 1 ms and 2 ms integration. No navigation policy treats a hop as reliable traversal.

The revised jump search independently controls push-off duration, extension dwell, tuck duration, airborne hold and landing softness. The extension dwell lets a slew-limited servo reach the push-off before the target reverses. Failed attempts also report peak COM rise, upward COM velocity and minimum-toe gap; these provide search gradients without changing the flight or landing requirements. The original five- and seven-parameter trajectories remain replayable as historical controls.

The trainer atomically checkpoints each completed action within a generation and retains completed action results for exact resumption. To continue a skills run, increase the total generation count while retaining its seed, profiles, selected actions and population. A changed source needs a new run; `--warm-start` records earlier winners only as initialization. Requalify after changing any winner.

## Exact motion-bank playback and export

Training candidates use `playback.py` to construct integer GPIO targets and replay the firmware `MotionEngine` semantics before contact simulation. This includes interpolation with C++ truncation toward zero, the one-time introduction, loop entry, cycle counts, the four-frame catch-up limit for late ticks, named-action completion and the compiled 500 ms return to stand. `playback_reference.cpp` provides the native engine oracle for parity tests. Its returned GPIO targets are commands, not sensed servo positions.

Motion-bank frame durations are explicitly selectable at 20 ms or 40 ms; playback is sampled at the controller's 10 ms write ticks. The physics integration step is independent. Selecting another frame resolution changes the artifact and requires qualification of those exact frames again. The exporter uses the shared forward and maneuver generators, quantizes their periods, validates the firmware's angle/duration limits, and packs MB01 bytes.

The complete set uses explicit bounded-error keyframe compression rather than dropping actions. `--max-error-deg 1` preserves timing, startup and loop boundaries and verifies at most 1° target difference at every integer millisecond of regular-clock playback. Compressed rows have variable durations; `frame_ms` records the original sampling resolution. Native tests separately verify the compressed program's late-tick behavior. The resulting bytes, not the dense source trajectory, must pass physical simulation again. Capacity remains 16 actions, 255 frames per action and 512 frames overall. A failed action or overflow rejects the whole requested bank and retains candidate JSON plus the failed evidence.

An explicit `--action-error forward=2` overrides the default compression tolerance for that included action only. Multiple entries are allowed with distinct names. Each tolerance is recorded with the program, and every changed artifact must pass the same physical acceptance checks. An angle-error bound alone establishes neither foot clearance nor walking performance.

`export_bank.py` is a Python CLI, separate from the `spider-lab` launcher. To inspect a historical or new candidate without creating an installable bank:

```bash
.venv/bin/python export_bank.py runs/carpet-clearance-v5 runs/carpet-clearance-v5/forward.mb01 --frame-ms 20 --inspect-only
```

This writes `forward.candidate.json` with `qualified: false`. To evaluate and conditionally export the exact forward bank:

```bash
.venv/bin/python export_bank.py runs/carpet-clearance-v5 runs/carpet-clearance-v5/forward.mb01 --frame-ms 20 --actions forward
```

To include trained turn and strafe actions, provide the compatible skills run:

```bash
.venv/bin/python export_bank.py runs/carpet-clearance-v5 runs/complete.mb01 --skills runs/travel runs/named --frame-ms 20 --max-error-deg 1
```

The default skills export includes all sixteen names, including backward and jump. The compatibility option `--include-jump` still requires skills input; it is unnecessary for a complete catalog. `--actions forward turn_left` selects an explicitly labeled subset. Such a subset cannot be reported as the complete motion set.

`exported_qualification.py` replays every selected action's exact integer program in free-body simulation on every declared training and verification condition at both integration resolutions. Their group labels remain separate in the receipt. The current carpet suite therefore requires 26 passing trials per action (5 training plus 8 verification conditions at 2 ms and 1 ms). Historical training scores cannot replace these checks: compression can change a known training case even when every verification case passes. Walking actions execute four cycles and return to stand; jump executes once. An exported forward bank must meet the shared progress/alignment and per-foot criteria for that exact replay, which is a separate check from the forward search benchmark. Return and settling remain part of the observed physical sequence, so a final dragging swing is not discarded at the end of the walking state.

The walking observer keeps a requested swing open after the knee target lowers. It measures actual hip motion through touchdown until the hip settles at its intended endpoint or begins a confirmed reverse stance stroke. The contact sample and continued forward servo lag remain in the drag fraction. Confirmed planted propulsion belongs to the subsequent stance. A new lift before the prior replant completes records a failed interrupted swing; two requests cannot merge into one apparently successful event. Goal confirmation and reversal measurements are retained in each qualification receipt. Earlier command-window measurements remain historical evidence and do not qualify a bank under this observer.

A successful export requires complete passing coverage for every selected action and matching packed-byte digest, qualification source fingerprint and Python/NumPy/MuJoCo versions. It writes the bank, its frame JSON and a `.qualification.json` report. A rejected evaluation writes the failure report and leaves any existing bank untouched. A previous bank's existence does not indicate that the latest candidate passed. The report carries `hardware_status: unverified`; this CLI performs no upload, activation or reflash.

## Navigation and recovery regression fixtures

Navigation and recovery preserve their original six-parameter held-sample walking controller as `LEGACY_WALK`. Results label it `legacy-six-parameter-held-samples` and identify the fixture. This freezes earlier behavior for regression comparisons. A navigation success or recovery escape from these fixtures does not qualify the current staggered motion bank or the physical robot.

- `navigation.py` adds solid obstacles and noisy 8×8 range samples with missing returns. A sparse 25 mm occupancy grid records observed free and occupied cells. A* uses a 175 mm obstacle margin and a cost for unknown space. The controller uses inertial yaw, separately simulated motion priors and projected range changes; it does not read the true route or obstacle list.
- `recovery.py` holds one toe with a passive horizontal spring until it rises clear. The controller triggers on unexpected yaw or insufficient progress from range changes, unloads alternating pairs, lifts and sweeps, then retries. A permanent constraint cannot count as escape. This is an explicit snag fixture, separate from the per-toe pile model used in current locomotion qualification.
- `qualify.py` compares mapped navigation with direct travel on shared rooms/seeds and uses a 160 mm goal tolerance. It also compares retries and recovery across feet, surfaces and release heights. These are synthetic navigation products and behavior checks. They do not update the Rover atlas, perform live SLAM or localize the physical robot.

To test another layout, copy `profiles/rooms.json` and pass `--rooms PATH` to `qualify`. Coordinates are meters; solid objects are rectangles `[xmin, ymin, xmax, ymax]`. The start is the origin, +X is forward and +Y is left. Snag indices use FR, RR, FL, RL order. Preserve the original benchmark in its existing run directory.

## Resume and retain reproducible evidence

```bash
./spider-lab resume runs/carpet-clearance-v5 --more 8 --workers 3
```

Each completed generation saves candidate parameters and scalar case evidence. An atomic state file retains the next generation, sampling distribution and incumbent; a file lock prevents simultaneous writers. Random samples derive from seed and generation, and interrupted work resumes from the last complete generation. Repeating `train` targets a total generation count; `resume --more` adds generations. `--more 0` rebuilds a missing benchmark without adding training.

The configuration stores both input profiles, search settings, source hashes and numerical-package versions. Forward resume/replay and skills reads reject mismatched source or dependencies. Preserve the old source with old runs such as `runs/lafvin-v1`; use a fresh directory after changes to controllers, clearance, playback, profiles or physics. The exporter may inspect a historical winner under current code, but it must qualify the newly generated bytes under the current source before export. Historical training provenance remains in its report.

| Artifact | Evidence retained |
| --- | --- |
| `config.json` | Forward input profiles, source/dependency versions and search configuration |
| `gen-*.json`, `state.json` | Completed forward generations and search state |
| `benchmark.json` | Factory/carpet/stand controls, trained trials, foot evidence and fine integration rerun |
| `stress.json` | Separate motor-output sensitivity sweep outside nominal training ranges |
| `skills-config.json`, `round-*.json`, `skills-state.json` | Maneuver inputs, source hashes, generations and independent family winners |
| `maneuvers.json` | Per-action holdout and fine-integration results |
| `report.html`, `skills.html` | Offline comparisons and selected simulation replays |
| `replay.json` | Requested trace including world positions, commanded GPIO targets, achieved joint angles, toe gaps and contact |
| `*.qualification.json` | Exact export outcome, action evidence, packed-byte digest, source/runtime identity and unverified hardware status |

Replay checks its result against the saved benchmark. It does not silently replace the original evidence when source or results disagree. No raw physical sensor streams are collected.

## Extend and calibrate

The factory and carpet reference CSV comes from the actual motion engine at 20 ms intervals: the first 110 samples start from stand and the next 110 capture the steady loop. It omits transport delays and per-unit trim errors, and uses the GPIO order in `factory_keyframes.h`. After an intentional firmware change, compile `reference.cpp` against that revision, inspect both cycles, update `reference.csv` and the profile revision together, and rerun the tests. The installed simulator can use the CSV without a firmware checkout; native playback verification and export fingerprinting also need the corresponding firmware headers.

- Copy `profiles/lafvin.json` and pass `--robot PATH`. Keep legs in FR, RR, FL, RL order, with +X forward, +Y left and +Z up. Link offsets, neutral yaw, mass distribution, motor limits, slew limits and zero offsets are editable estimates. Enter measured residual offsets at the planted reference after trim compensation; applying EEPROM trims again would double-count alignment.
- Copy the chosen suite and pass `--suite PATH`. Keep unique case IDs and separate training/holdout sets. Cases can override terrain, pile/force settings, payload, power, link scale, bias, splay and seam height. Power scales torque and slew together. Seams are transverse rounded capsules at 95 mm intervals. Preserve these assumptions separately from measured corrections.
- Extend `gaits.py` or `maneuvers.py` for new controllers and update the objective, exported replay and acceptance together. Add a named action's physical criterion before allowing it through export qualification.
- Calibration needs independent achieved displacement, heading, tilt and foot clearance from repeated commands on multiple floor patches. First reproduce the reported stall, then fit uncertain parameters on one set of trials and evaluate separately. A good simulation score, export hash or completed controller cycle cannot replace that physical evidence.
