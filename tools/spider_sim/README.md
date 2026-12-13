# Spider gait lab

Train and compare forward walking and independent mobility skills on a free LAFVIN quadruped in MuJoCo. The only inputs to the dynamics are eight position servos. There is no commanded chassis velocity, scripted displacement, network access, or firmware write path.

## Run on a Mac or Linux workstation

Use Python 3.12 and a C++17 compiler for the optional reference check. In this directory run

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
./verify-reference.sh
./spider-lab test
./spider-lab train runs/lafvin-v1 --seed 73 --population 24 --generations 16 --workers 4
./spider-lab status runs/lafvin-v1
./spider-lab replay runs/lafvin-v1 --case rug-loaded --mode trained
./spider-lab report runs/lafvin-v1 --case rough-loaded
open runs/lafvin-v1/report.html
```

The installed Mac launcher is `~/.local/share/biome-spider-sim/spider-lab`. It resolves relative run paths from that installation directory. Use `SPIDER_PYTHON` to point the repository launcher at another pinned interpreter. Supply the run directory immediately after `train`. Keep each experiment in its own directory. No background job is required.

## Maneuvers, navigation and recovery

The second experiment runs independently of the original forward search. The installed Mac launcher is in `~/.local/share/biome-spider-sim`. In that directory, the complete experiment is reproducible with these commands.

```bash
./spider-lab skills runs/skills-v2 --population 16 --generations 8 --workers 4
./spider-lab qualify runs/skills-v2 --workers 4
./spider-lab inspect-skills runs/skills-v2
open runs/skills-v2/skills.html
```

For a new experiment, use a new directory. To continue, increase the total generation count while retaining the seed, profiles and population. The trainer saves one record per generation and atomically replaces the checkpoint after that generation. Run qualify and inspect-skills again after changing the winner. Tools read no live hardware and issue no physical commands.

### Training contract

- `skills.py` fits independent distributions for turn, strafe and hop. Each turn and strafe is tested in both directions. The state, per-generation candidate scores, source fingerprints and paired results stay in the run directory. Input profiles are selected by `--robot` and `--suite`. See profiles/maneuvers.json.
- `maneuvers.py` applies the same servo, torque and slew constraints as the forward model. Four cycles must turn more than 35° with under 60 mm of drift, or move laterally more than 65 mm with less than 15° of yaw and forward deviation below 35% of lateral progress. Both require the body to stay upright. These are classification thresholds, not measured hardware tolerances.
- A jump is a vertical hop from rest. A passing attempt needs 20 ms without ground contact, at least 2 mm of minimum-toe clearance at the best instant and 2 mm of center-of-mass rise above standing during the same flight, followed by stable four-foot support. It must pass at both 1 and 2 ms. This test uses flat surfaces without raised seams. No navigation policy treats a hop as reliable traversal.
- `navigation.py` adds solid obstacles to the physics model and synthesizes noisy 8×8 range samples with missing returns. A sparse 25 mm occupancy grid stores observed free and occupied cells. A* plans through the grid with a 175 mm margin around occupied cells and an extra cost for unknown space. The agent faces its route for forward scans, executes short gait segments and replans. It uses inertial yaw, motion priors measured in a separate nominal simulation and projected range changes. Simulator position is used for rendering sensor data, contact dynamics and independent scoring. The controller never reads the actual route or the obstacle list.
- `recovery.py` constrains a single toe with a passive horizontal spring until the toe rises clear. The trigger uses unexpected yaw or insufficient progress from range changes. It does not read the spring state or assume a working foot sensor. The controller unloads alternating pairs, lifts and sweeps, then retries. A permanent constraint must not count as escape. The mission limits repeated recoveries. Elastic holds are only a proxy for snagged carpet.
- `qualify.py` compares map-based navigation with direct travel on the same rooms and random seeds. The goal tolerance is 160 mm. It also compares unaided retries and recovery on all four feet, three surfaces and two release heights. The local map is a simulated 2D navigation product. It does not modify the persistent Rover atlas, perform live SLAM, or localize the physical robot. The small set of synthetic rooms exercises behavior without establishing real-world reliability.
- `skill_report.py` replays the first evaluation condition, checks it against saved distances, yaw and scores, and embeds the results and sample trajectories in an offline report. The map shows occupied returns for one seed per room. Only the benchmark output and selected simulation traces are retained. The forward run and its original report stay separate.

For new layouts, copy profiles/rooms.json and pass `--rooms PATH` to qualify. Distances in the layout are meters. Use one rectangle per solid object with coordinates [xmin, ymin, xmax, ymax]. Frame origin is the starting pose, +X forward, +Y left. The optional snag index is in FR, RR, FL, RL order. Test new settings in a separate run directory to preserve the original benchmark.

## Continue a forward experiment

```bash
./spider-lab resume runs/lafvin-v1 --more 8 --workers 3
```

Each completed generation saves its candidate parameters and scalar case results. An atomic state file stores the next generation, sampling distribution and incumbent. A file lock prevents simultaneous writers. Random samples derive from seed and generation. Interrupted work restarts from the last complete generation. Repeating the original train command targets a total generation count. Resume adds generations and rebuilds the benchmark and report. Use `--more 0` to regenerate a missing benchmark after a completed generation. Changing training inputs, engine code or numerical package versions requires a fresh run. The source hashes in config.json identify the original modules. Keep the source version together with the run.

- `config.json` contains both input profiles, package versions, search settings and hashes.
- `gen-*.json` and `state.json` retain the search and its winner. No raw sensor streams are collected.
- `benchmark.json` contains the controls, paired trials and the 1 ms sensitivity rerun. A pass only ranks simulated gaits. No result initiates hardware activity.
- `stress.json` reports a separate motor scale sweep outside the training range.
- `report.html` is a portable, self-contained comparison. Select Foot lift for a close side view.
- `replay.json` is regenerated on request. Positions are in world mm, first the chassis, then hip and knee pairs in profile order, then four toes. Commands are in GPIO array order. Joint angles are relative to the planted frame in hip/lift pairs. Replay checks final distance to 0.01 mm in the same environment.

## How the experiment works

The factory and carpet references come from the actual motion engine at 20 ms intervals. The first 110 samples start from stand and the next 110 capture the steady loop. The reference omits transport delays and per-unit trim errors. The CSV uses the GPIO order from factory_keyframes.h. After an intentional firmware change, compile reference.cpp against that revision, inspect both cycles, update reference.csv and the profile revision together, and rerun the tests. The standalone installed bundle can use the CSV without a firmware checkout.

The candidate generator varies eight bounded parameters. It assigns diagonal pairs a stance and swing phase, allows a rear timing offset and uses a smooth lift with a short reverse sweep. Cross-entropy search refits the sampling distribution to the best fifth of each generation and reserves samples for exploration. Fitness combines 55% mean and 45% worst training score. Each score uses sustained forward speed with deductions for lateral excursion, final heading error and peak tilt. Collapse, excessive tilt and chassis contact terminate a trial. Integration warnings invalidate the experiment. No holdout observations update the distribution.

At evaluation the trained gait needs forward progress without falls at 2 ms and 1 ms, better aggregate scores than both baselines, wins over both in a majority of cases, and under 5 mm passive drift in the stand check. Review the actual drift, heading, saturation and fine-step differences separately. Keep a new blind test suite when tuning after inspecting these results.

## Extend and calibrate

- Copy profiles/lafvin.json and use `--robot PATH`. Keep the four legs in FR, RR, FL, RL order. The body frame is +X forward, +Y left and +Z up. Link offsets, neutral yaw, mass distribution, motor limits, rate limits and zero offsets are editable. Nominal dimensions include drawing estimates. The original calibration header has blank vectors. Enter measured residual offsets at the planted reference after trim compensation. Applying EEPROM trims again would double count mechanical alignment.
- Copy profiles/suite.json and use `--suite PATH`. Define terrain friction and contact response time, then unique cases for train and holdout. Cases may override terrain settings, payload_g, power, link_scale, bias_deg, splay_deg and ridge_mm. Power scales torque and slew together. Ridges are transverse rounded seams at 95 mm intervals. Use separate measurements for real voltage effects.
- Extend gaits.py for new controllers and physics.py for linkage or contact models. Keep positive forward progress tied to base translation. For turning or sideways tasks, change the objective and its tests together. The original train command optimizes straight walking only.
- Before trusting physical predictions, compare independent body displacement, heading and tilt over identical commands on multiple floor patches. First reproduce observed stalls. Identify uncertain parameters on one set of trials, then test on separate runs. Keep the input estimates and measured corrections in separate versioned profiles.

The model uses compliant Coulomb contact, idealized capsules and spheres, a rigid plate, and torque-limited position servos. It omits fiber entanglement, detailed gear backlash, servo supply coupling, asymmetric battery placement and leg-to-leg collisions. Reported work is a sampled mechanical estimate. The search can favor fast motion at the edge of the configured bounds. A simulator score does not qualify servo timing or power draw on hardware.
