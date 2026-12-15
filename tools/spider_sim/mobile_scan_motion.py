"""Servo-driven mobile scan trajectories, retaining one physical body per mission.

The room planner chooses where to look and which complete gait to execute. This
module supplies the resulting free-body motion; it never sets a chassis pose
after initialization. A cached macro library is an explicitly approximate
planning model, not a substitute for replaying a complete stateful mission.
"""

import argparse
from concurrent.futures import ProcessPoolExecutor
import gzip
import hashlib
import itertools
import json
import math
from pathlib import Path

import mujoco as mj
import numpy as np

from clearance import FootClearance, ground_height_mm
from gaits import PLANT, STAND, support_shift
from maneuvers import Body
from playback import compress_program, maneuver_program, sample_program, validate_program
from scan_motion import CaptureObservation, NOMINAL_BODY_FROM_OPTICAL


HERE = Path(__file__).parent
TRAVEL_ACTIONS = ("forward", "backward", "shift_left", "shift_right", "turn_left", "turn_right")
SENSOR_POSITION_BODY_M = (.046, 0., .032)
POSE_GRID = (-35., -10., 15., 40., 60.)
DEFAULT_SCAN_POSES = {
    "scan_level": dict(front_knee_deg=-10., rear_knee_deg=-10., hip_deg=0.),
    "scan_up": dict(front_knee_deg=-35., rear_knee_deg=60., hip_deg=0.),
    "scan_down": dict(front_knee_deg=60., rear_knee_deg=-35., hip_deg=0.),
}
MOBILE_TRANSLATION_PARAMS = dict(stride_deg=40., lift_deg=60., period_s=4.68, duty=.82,
    rear_phase=.25, sweep_deg=3., front_ratio=1., side_bias=0., stance_deg=0.,
    lift_share=.38, lower_share=.30, weight_shift_deg=26., support_dwell=.03,
    plant_knee_deg=-12.)


def candidate_mobile_bank(robot, qualified_bank, *, params=None, support_knee_deg=None,
                          duration_scale=1.):
    """Model candidate extending supporting knees before loaded translations.

    The original bank is preserved. Composition exposed failures that fresh
    standing-start tests did not: this separate candidate needs its own full
    qualification. Rotations and the nine finite actions retain exact bytes.
    """
    bank = dict(qualified_bank)
    parameters = dict(MOBILE_TRANSLATION_PARAMS if params is None else params)
    if (not isinstance(duration_scale, (int, float)) or not math.isfinite(duration_scale)
            or duration_scale <= 0):
        raise ValueError("Duration scale must be positive and finite")
    if support_knee_deg is not None and (not math.isfinite(support_knee_deg) or not -40 <= support_knee_deg <= 65):
        raise ValueError("Support knee target exceeds the modeled mechanical envelope")
    for name in TRAVEL_ACTIONS[:4]:
        raw = maneuver_program(robot, name, parameters)
        if support_knee_deg is not None:
            # Extend the physical search beyond the old trainer's -12-degree
            # plant bound while retaining its exact lift phase and intro. The
            # existing mechanical/GPIO bounds still validate every target.
            for i, row in enumerate(raw["frames"]):
                intro_weight = min(1., i / raw["loop"])
                if intro_weight:
                    for leg in robot["legs"]:
                        knee = leg["channels"][1]
                        old = (row[knee] - PLANT[knee]) * leg["lift_sign"]
                        lift = np.clip((old + 10 * (1 - intro_weight) - intro_weight * parameters["plant_knee_deg"]) /
                                       (intro_weight * (parameters["lift_deg"] - parameters["plant_knee_deg"])), 0, 1)
                        new = old + (support_knee_deg - parameters["plant_knee_deg"]) * intro_weight * (1 - lift)
                        row[knee] = int(round(PLANT[knee] + leg["lift_sign"] * new))
        if duration_scale != 1:
            elapsed, previous_tick = 0, 0
            for row in raw["frames"]:
                elapsed += row[8]
                tick = int(math.floor(elapsed * duration_scale / 10 + .5)) * 10
                row[8] = tick - previous_tick
                previous_tick = tick
        validate_program(raw)
        program = compress_program(raw, max_error_deg=2)
        program["provenance"] = "mobile_composition_candidate_not_deployed"
        program["params"] = parameters
        program["support_knee_override_deg"] = support_knee_deg
        program["duration_scale"] = duration_scale
        bank[name] = program
    return bank


def load_inputs():
    robot = json.loads((HERE / "profiles/lafvin.json").read_text())
    suite = json.loads((HERE / "profiles/carpet_v3.json").read_text())
    bank = json.loads((HERE / "evidence/all-motion-v19/spider-qualified-15.json").read_text())
    return robot, suite, bank


def scene_for(suite, case):
    return {**suite["terrains"][case["terrain"]], **case, "qualification": suite["qualification"]}


def _duration(value, label):
    if type(value) is not int or value < 20 or value > 5000 or value % 10:
        raise ValueError(f"{label} must be 20..5000 ms at a 10 ms servo tick")
    return value


def pose_program(robot, *, front_knee_deg=-10., rear_knee_deg=-10., hip_deg=0.,
                 roll_deg=0., transition_ms=800, hold_ms=800, return_to_stand=True):
    """Independent body pitch/roll/hip targets, checked against actual servo limits.

    Requested knee and hip angles are not the achieved optical elevation/yaw.
    No arbitrary foot displacement limit is used to shrink this search space.
    ``roll_deg`` is a differential knee target, not a requested body roll.
    """
    values = (front_knee_deg, rear_knee_deg, hip_deg, roll_deg)
    if not all(type(v) in (int, float) and math.isfinite(v) for v in values):
        raise ValueError("Pose targets must be finite numbers")
    _duration(transition_ms, "transition_ms")
    _duration(hold_ms, "hold_ms")
    gpio = PLANT.copy()
    for leg in robot["legs"]:
        hip, knee = leg["channels"]
        lift = front_knee_deg if leg["pivot_mm"][0] > 0 else rear_knee_deg
        lift += roll_deg * (1 if leg["pivot_mm"][1] > 0 else -1)
        if not -80 <= hip_deg <= 80 or not -40 <= lift <= 65:
            raise ValueError("Pose exceeds modeled mechanical joint limits")
        gpio[hip] += hip_deg
        gpio[knee] += leg["lift_sign"] * lift
    target = np.rint(gpio).astype(int).tolist()
    frames = [target + [transition_ms], target + [hold_ms]]
    if return_to_stand:
        frames += [STAND.astype(int).tolist() + [900], STAND.astype(int).tolist() + [500]]
    program = dict(frames=frames, loop=0, frame_ms=20,
                   provenance="whole_body_scan_pose_candidate",
                   pose_targets=dict(front_knee_deg=front_knee_deg, rear_knee_deg=rear_knee_deg,
                                     hip_deg=hip_deg, roll_deg=roll_deg),
                   capture_hold_ms=[transition_ms, transition_ms + hold_ms])
    validate_program(program)
    return program


def replant_program(robot):
    """Candidate all-four-foot stance recovery using the qualified support phases.

    The15-bank stand action releases only the front feet. Travel can leave rear
    hips loaded against carpet fibers as well. This candidate applies the same
    shift/lift/hold/lower sequence to all four feet, without changing that bank.
    It must be qualified in the composed mission, not assumed safe by analogy.
    """
    q = np.zeros((4, 2))
    q[:, 1] = -10
    rows = []
    def add(target, duration):
        gpio = PLANT.copy()
        for i, leg in enumerate(robot["legs"]):
            hip, knee = leg["channels"]
            gpio[hip] += target[i, 0]
            gpio[knee] += leg["lift_sign"] * target[i, 1]
        rows.append(np.rint(gpio).astype(int).tolist() + [duration])
    add(q, 500)
    for leg in (0, 1, 2, 3):
        phase = np.full((1, 4), .4)
        phase[0, leg] = .9
        support = q.copy()
        support[:, 1] = -24
        support[leg, 1] = -10
        support[:, 0] += support_shift(phase, .8, 26, [x["yaw"] for x in robot["legs"]])[0]
        support[leg, 0] = 0
        add(support, 500)
        raised = support.copy()
        raised[leg, 1] = 54
        add(raised, 900)
        add(raised, 300)
        add(support, 900)
        add(q, 500)
        add(q, 400)
    program = dict(frames=rows, loop=0, frame_ms=20,
                   provenance="candidate_all_four_foot_replant_not_existing_bank")
    validate_program(program)
    return program


def _pose(body):
    return dict(body_position_m=body.d.qpos[:3].tolist(),
                body_quaternion_wxyz=body.d.qpos[3:7].tolist(),
                R_world_body=body.d.xmat[1].reshape(3, 3).tolist(),
                heading_unwrapped_deg=math.degrees(body.heading))


class MobileScanMotion:
    """Incremental executor of actual servo targets on a persistent MuJoCo Body.

    ``initial_placement`` is (world x metres, world y metres, yaw degrees) and
    applies once at simulation initialization. Physics truth is explicitly
    labeled: use it for raycasting/evaluation, never as the mapper's estimate.
    """

    def __init__(self, robot, scene, bank, *, substeps=10, initial_placement=(0., 0., 0.),
                 sensor_position_body_m=SENSOR_POSITION_BODY_M, body_from_optical=None):
        self.robot, self.scene, self.bank = robot, scene, bank
        self.offset = np.asarray(sensor_position_body_m, dtype=float)
        self.rotation = np.asarray(NOMINAL_BODY_FROM_OPTICAL if body_from_optical is None
                                   else body_from_optical, dtype=float)
        placement = np.asarray(initial_placement, dtype=float)
        if (self.offset.shape != (3,) or self.rotation.shape != (3, 3) or placement.shape != (3,)
                or not np.isfinite(self.offset).all() or not np.isfinite(self.rotation).all()
                or not np.isfinite(placement).all()
                or not np.allclose(self.rotation.T @ self.rotation, np.eye(3), atol=1e-6)
                or not math.isclose(float(np.linalg.det(self.rotation)), 1., abs_tol=1e-6)):
            raise ValueError("Initial placement and sensor mount must be finite rigid transforms")
        self.body = Body(robot, scene, substeps).reset(False)
        if np.any(placement):
            b = self.body
            yaw = math.radians(placement[2]) / 2
            quat = np.empty(4)
            mj.mju_mulQuat(quat, np.array([math.cos(yaw), 0., 0., math.sin(yaw)]), b.d.qpos[3:7].copy())
            b.d.qpos[:2] += placement[:2]
            b.d.qpos[3:7] = quat
            b.d.qvel[:] = 0.
            mj.mj_forward(b.model, b.d)
            b.origin = b.d.qpos[:3].copy()
            b.heading = b.last_yaw = b.yaw()
        self.initial_placement = placement.tolist()
        self.observation = CaptureObservation(self.body)
        self.last_targets = STAND.astype(int).tolist()
        self.tick_ms = 0
        self.sensor_frames, self.segments = [], []
        self.initial_pose = _pose(self.body)
        self.active_action = "initial"

    def _frame(self):
        b, obs = self.body, self.observation
        R = b.d.xmat[1].reshape(3, 3)
        optical = R @ self.rotation
        axis = optical[:, 2]
        toes = b.d.geom_xpos[b.toes]
        gaps = 1000 * (toes[:, 2] - b.model.geom_size[b.toes, 0]) - ground_height_mm(toes[:, :2], self.scene)
        return dict(time_s=self.tick_ms / 1000, action=self.active_action,
                    pose_source="physics_truth_for_raycast_and_validation_only", **_pose(b),
                    R_world_optical=optical.tolist(),
                    sensor_position_m=(b.d.qpos[:3] + R @ self.offset).tolist(),
                    optical_axis_world=axis.tolist(),
                    azimuth_deg=math.degrees(math.atan2(axis[1], axis[0])),
                    elevation_deg=math.degrees(math.asin(float(np.clip(axis[2], -1, 1)))),
                    capture_ready=bool(obs.capture_ready), stable_interval_ms=obs.stable_run * 1000,
                    contacts=obs.contacts.tolist(), toe_gap_mm=gaps.tolist(),
                    angular_speed_deg_s=math.degrees(float(np.linalg.norm(b.d.qvel[3:6]))),
                    linear_speed_m_s=float(np.linalg.norm(b.d.qvel[:3])),
                    gpio_target_deg=self.last_targets.copy())

    def execute_program(self, name, program, *, repeat=False, cycles=1, end_hold_ms=0,
                        measure_feet=False):
        """Replay exact integer GPIO targets; never reset physical or carpet state."""
        if self.body.failed:
            raise RuntimeError("Cannot continue a physically failed mission")
        if type(end_hold_ms) is not int or end_hold_ms < 0 or end_hold_ms % 10:
            raise ValueError("end_hold_ms must be a nonnegative multiple of 10")
        sampled = sample_program(program, repeat=repeat, cycles=cycles if repeat else None,
                                 tick_ms=10, start_angles=self.last_targets)
        if any((b - a) != 10 for a, b in zip(sampled["times_ms"], sampled["times_ms"][1:])):
            raise ValueError("Mobile programs require complete 10 ms servo ticks")
        self.active_action = name
        start, first_frame = _pose(self.body), len(self.sensor_frames)
        start_ms = self.tick_ms
        local = CaptureObservation(self.body)
        global_observation = self.observation
        class Both:
            def observe(inner, body):
                global_observation.observe(body)
                local.observe(body)
        observer = Both()
        # Replacing an observer is not a reset of the body or contact model.
        self.observation = global_observation
        if measure_feet:
            self.body.feet = FootClearance([leg["id"] for leg in self.robot["legs"]], self.scene)
        for row in sampled["targets_deg"][:-1] + [sampled["targets_deg"][-1]] * (end_hold_ms // 10):
            if self.body.failed:
                break
            self.last_targets = list(map(int, row))
            q = (np.asarray(row) - PLANT)[self.body.channels] * self.body.sign
            self.body.tick(q, observer, dt=.01, measure_feet=measure_feet)
            self.tick_ms += 10
            if self.tick_ms % 200 == 0:
                self.sensor_frames.append(self._frame())
        if not self.body.failed:
            self.last_targets = list(map(int, sampled["targets_deg"][-1]))
        end = _pose(self.body)
        R0 = np.asarray(start["R_world_body"])
        delta = np.asarray(end["body_position_m"]) - start["body_position_m"]
        new_frames = self.sensor_frames[first_frame:]
        hold = program.get("capture_hold_ms")
        held = [f for f in new_frames if f["capture_ready"] and
                (hold is None or hold[0] <= f["time_s"] * 1000 - start_ms <= hold[1])]
        final_q = (np.asarray(self.last_targets) - PLANT)[self.body.channels] * self.body.sign
        joint_error = float(np.max(abs(np.rad2deg(self.body.d.qpos[7:]) - self.body.bias - final_q)))
        requested_s = (sampled["times_ms"][-1] + end_hold_ms) / 1000
        result = dict(action=name, repeat=repeat, cycles=cycles, start_s=start_ms / 1000,
                      end_s=self.tick_ms / 1000, duration_s=(self.tick_ms - start_ms) / 1000,
                      requested_duration_s=requested_s, initial_pose=start, final_pose=end,
                      delta_world_m=delta.tolist(), delta_body_m=(R0.T @ delta).tolist(),
                      delta_yaw_deg=end["heading_unwrapped_deg"] - start["heading_unwrapped_deg"],
                      no_fall=not self.body.failed, completed=not self.body.failed,
                      hard_valid=not self.body.failed,
                      max_tilt_deg=local.max_tilt, minimum_contact_count=local.min_support,
                      longest_low_support_ms=local.max_unsupported * 1000,
                      all_four_contact_fraction=local.all_four_s / max(local.elapsed, 1e-9),
                      max_foot_displacement_mm=local.max_toe_drift * 1000,
                      final_contact_count=int(local.contacts.sum()), final_joint_error_deg=joint_error,
                      final_linear_speed_m_s=float(np.linalg.norm(self.body.d.qvel[:3])),
                      final_angular_speed_deg_s=math.degrees(float(np.linalg.norm(self.body.d.qvel[3:6]))),
                      stable_capture_count=len(held), capture_count=len(new_frames),
                      achieved_hold_elevation_deg=float(np.mean([f["elevation_deg"] for f in held])) if held else None,
                      achieved_hold_azimuth_deg=float(np.mean([f["azimuth_deg"] for f in held])) if held else None,
                      pose_targets=program.get("pose_targets"), sensor_frames=new_frames)
        if measure_feet:
            feet = self.body.feet.result()
            swings = [s for leg in feet["legs"] for s in leg["swings"] if not s["exclusion"]]
            result["foot_clearance"] = feet
            result["all_observed_swings_clear"] = bool(swings and all(s["passed"] for s in swings))
            result["observed_swing_count"] = len(swings)
        self.segments.append(result)
        return result

    def execute_action(self, name, *, cycles=1, end_hold_ms=500):
        if name not in self.bank:
            raise ValueError(f"Unknown qualified action: {name}")
        if type(cycles) is not int or cycles < 1 or name not in TRAVEL_ACTIONS and cycles != 1:
            raise ValueError("Only walking actions accept a positive repeat count")
        return self.execute_program(name, self.bank[name], repeat=name in TRAVEL_ACTIONS,
                                    cycles=cycles, end_hold_ms=end_hold_ms,
                                    measure_feet=name in TRAVEL_ACTIONS)

    def execute_pose(self, *, name="scan_pose", **params):
        return self.execute_program(name, pose_program(self.robot, **params))

    def execute(self, command):
        """One planner action: {'action': name, 'cycles': n} or a pose command."""
        command = dict(command)
        action = command.pop("action")
        if action == "replant":
            return self.execute_program("replant", replant_program(self.robot), **command)
        if action in DEFAULT_SCAN_POSES:
            return self.execute_pose(name=action, **(DEFAULT_SCAN_POSES[action] | command))
        if action == "scan_pose":
            return self.execute_pose(**command)
        return self.execute_action(action, **command)

    def execute_sequence(self, commands):
        for command in commands:
            self.execute(command)
            if self.body.failed:
                break
        return self.result()

    def result(self, *, include_frames=True):
        obs = self.observation
        travel = [s for s in self.segments if s["action"] in TRAVEL_ACTIONS]
        result = dict(schema="mobile-scan-motion-v1", case=self.scene["id"],
                      physical_resets=1, actuator_source="exact_integer_GPIO_programs",
                      motion_source="MuJoCo_free_body_contact_no_imposed_base_motion",
                      hardware_status="unverified_model_priors",
                      initial_placement=self.initial_placement, initial_pose=self.initial_pose,
                      final_pose=_pose(self.body), duration_s=self.tick_ms / 1000,
                      hard_valid=not self.body.failed, max_tilt_deg=obs.max_tilt,
                      minimum_contact_count=obs.min_support,
                      longest_low_support_ms=obs.max_unsupported * 1000,
                      all_four_contact_fraction=obs.all_four_s / max(obs.elapsed, 1e-9),
                      travel_all_observed_swings_clear=bool(travel and all(s["all_observed_swings_clear"] for s in travel)),
                      travel_observed_swing_count=sum(s["observed_swing_count"] for s in travel),
                      capture_count=len(self.sensor_frames),
                      stable_capture_count=sum(f["capture_ready"] for f in self.sensor_frames),
                      integration_ms=self.body.model.opt.timestep * 1000, servo_tick_ms=10,
                      sensor_hz=5, sensor_mount=dict(position_body_m=self.offset.tolist(),
                          R_body_optical=self.rotation.tolist(), qualification="explicit_unmeasured_model_prior"),
                      capture_rule=dict(min_contacts=4, stable_window_ms=200,
                          max_angular_speed_deg_s=5, max_linear_speed_m_s=.02,
                          time_basis="simulation_sample_with_preceding_stable_interval",
                          hardware_timing="read_completion_is_not_calibrated_exposure_midpoint"),
                      hard_constraints=dict(no_shell_ground_contact=True, min_body_z_m=.018,
                          max_tilt_deg=45, mechanical_joint_and_GPIO_limits=True),
                      objective_metrics_not_hard_constraints=["foot_displacement", "body_translation", "yaw_change", "execution_time"],
                      segments=[{k: v for k, v in s.items() if k != "sensor_frames"} for s in self.segments])
        if include_frames:
            result["sensor_frames"] = self.sensor_frames
        return result


def compile_macro_library(robot, scene, bank, *, substeps=10, cycles=1, poses=None):
    """Independent measured macros for fast *approximate* planner rollouts.

    Calibrating actions independently cannot qualify their composition. Replay
    the selected mission with ``MobileScanMotion.execute_sequence`` as well.
    """
    macros = {}
    for name in (*TRAVEL_ACTIONS, "stand"):
        run = MobileScanMotion(robot, scene, bank, substeps=substeps)
        segment = run.execute_action(name, cycles=cycles if name in TRAVEL_ACTIONS else 1)
        macros[name] = segment
    for name, params in (DEFAULT_SCAN_POSES if poses is None else poses).items():
        run = MobileScanMotion(robot, scene, bank, substeps=substeps)
        macros[name] = run.execute_pose(name=name, **params)
    return dict(schema="mobile-macro-library-v1", case=scene["id"],
                approximation="Independent rest-start macros; composition requires persistent-body validation",
                source_bank_sha256=hashlib.sha256(json.dumps(bank, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
                sensor_position_body_m=list(SENSOR_POSITION_BODY_M), macros=macros)


def broad_pose_search(robot, scene, bank, *, hip_values=(-35., 0., 35.), substeps=10):
    """Declared 75-point mechanical pose grid; no fighting-pose geometry prior."""
    rows = []
    for front, rear, hip in itertools.product(POSE_GRID, POSE_GRID, hip_values):
        params = dict(front_knee_deg=front, rear_knee_deg=rear, hip_deg=hip)
        run = MobileScanMotion(robot, scene, bank, substeps=substeps)
        result = run.execute_pose(**params)
        result.pop("sensor_frames")
        result["params"] = params
        result["stationary_scan_feasible"] = bool(result["hard_valid"] and result["stable_capture_count"] > 0
                                                   and result["final_contact_count"] == 4
                                                   and result["final_joint_error_deg"] <= 8)
        rows.append(result)
    return dict(grid=dict(front_knee_deg=POSE_GRID, rear_knee_deg=POSE_GRID, hip_deg=hip_values),
                case=scene["id"], rows=rows,
                constraints="Existing actuator envelope, body no-fall, achieved stable capture and supported stand return",
                reported_costs="duration and foot displacement; neither artificially hard bounded")


def qualification_sequence(turns=16, *, recovery="none"):
    """A full bearing circuit with pitch and all six travel families in one Body."""
    commands = []
    for i in range(turns):
        commands.extend([dict(action="scan_up"), dict(action="scan_down"), dict(action="turn_left")])
        if i in (2, 5, 8, 11):
            commands.append(dict(action=("forward", "shift_left", "backward", "shift_right")[(i - 2) // 3], cycles=4))
    commands += [dict(action="turn_right", cycles=2), dict(action="scan_level")]
    if recovery not in ("none", "translation", "all_travel"):
        raise ValueError("Unknown stand recovery policy")
    if recovery != "none":
        corrected = []
        for command in commands:
            if command["action"] in (TRAVEL_ACTIONS if recovery == "all_travel" else TRAVEL_ACTIONS[:4]):
                corrected.append(dict(action="stand"))
            corrected.append(command)
        commands = corrected
    return commands


def mission_metrics(result):
    """Physical reach/coverage diagnostics; these are not mapper pose estimates."""
    frames = result["sensor_frames"]
    ready = [f for f in frames if f["capture_ready"]]
    bearings = np.deg2rad(np.arange(360))
    directions = np.stack([np.cos(bearings), np.sin(bearings), np.zeros(360)], axis=1)
    seen = np.zeros(360, dtype=bool)
    for frame in ready:
        optical = directions @ np.asarray(frame["R_world_optical"])
        seen |= ((optical[:, 2] > 0) &
                 (np.abs(optical[:, 0]) <= math.tan(math.radians(22.5)) * optical[:, 2]) &
                 (np.abs(optical[:, 1]) <= math.tan(math.radians(22.5)) * optical[:, 2]))
    locations = np.asarray([f["body_position_m"][:2] for f in frames])
    bbox = np.ptp(locations, axis=0) if len(locations) else np.zeros(2)
    elevations = [f["elevation_deg"] for f in ready]
    headings = [f["heading_unwrapped_deg"] for f in frames]
    return dict(heading_span_deg=float(np.ptp(headings)) if headings else 0.,
                stable_view_bearings_covered_360=int(seen.sum()),
                stable_elevation_min_deg=min(elevations, default=0.),
                stable_elevation_max_deg=max(elevations, default=0.),
                body_position_extent_xy_m=bbox.tolist(),
                no_fall=result["hard_valid"],
                actual_swing_clearance_passed=result["travel_all_observed_swings_clear"],
                stable_full_horizontal_ring=bool(seen.all()))


def _qualify_case(payload):
    robot, scene, bank, substeps, output_dir, recovery = payload
    commands = qualification_sequence(recovery=recovery)
    result = MobileScanMotion(robot, scene, bank, substeps=substeps).execute_sequence(commands)
    result["mission_commands"] = commands
    result["stand_recovery_policy"] = recovery
    result["mission_metrics"] = mission_metrics(result)
    path = Path(output_dir) / f'mission-{scene["id"]}-{20 // substeps}ms.json.gz'
    encoded = (json.dumps(result, separators=(",", ":"), allow_nan=False) + "\n").encode()
    path.write_bytes(gzip.compress(encoded, mtime=0))
    summary = {k: v for k, v in result.items() if k not in ("sensor_frames", "segments")}
    summary["trace_file"] = path.name
    summary["trace_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    summary["passed"] = bool(result["hard_valid"] and result["travel_all_observed_swings_clear"]
                             and result["mission_metrics"]["stable_full_horizontal_ring"])
    return summary


def qualify_suite(robot, suite, bank, output_dir, *, workers=4, recovery="none", cases=None):
    """Run complete persistent-body compositions in all13 cases at1 and2 ms."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    bank_bytes = (json.dumps(bank, indent=2, allow_nan=False) + "\n").encode()
    (output_dir / "bank-used.json").write_bytes(bank_bytes)
    selected_cases = [case for case in suite["train"] + suite["holdout"]
                      if cases is None or case["id"] in cases]
    if not selected_cases:
        raise ValueError("No qualification cases selected")
    payloads = [(robot, scene_for(suite, case), bank, steps, str(output_dir), recovery)
                for case in selected_cases for steps in (10, 20)]
    sources = [HERE / name for name in ("mobile_scan_motion.py", "physics.py", "maneuvers.py", "gaits.py",
                                       "playback.py", "clearance.py", "scan_motion.py", "profiles/lafvin.json",
                                       "profiles/carpet_v3.json", "evidence/all-motion-v19/spider-qualified-15.json")]
    hashes = {str(path.relative_to(HERE)): hashlib.sha256(path.read_bytes()).hexdigest() for path in sources}
    (output_dir / "motion-source-snapshot.py").write_bytes((HERE / "mobile_scan_motion.py").read_bytes())
    with ProcessPoolExecutor(max_workers=workers) as executor:
        rows = []
        for row in executor.map(_qualify_case, payloads):
            rows.append(row)
            print(json.dumps(dict(case=row["case"], integration_ms=row["integration_ms"],
                                  passed=row["passed"], mission_metrics=row["mission_metrics"])), flush=True)
            (output_dir / "qualification.json").write_text(json.dumps(dict(rows=rows), indent=2) + "\n")
    result = dict(schema="mobile-scan-qualification-v1", source_sha256=hashes,
        bank_used_sha256=hashlib.sha256(bank_bytes).hexdigest(),
        mission_commands=qualification_sequence(recovery=recovery), stand_recovery_policy=recovery,
        passed=sum(row["passed"] for row in rows),
        total=len(rows), rows=rows)
    (output_dir / "qualification.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case", default="train-rug-release")
    parser.add_argument("--substeps", type=int, default=10)
    parser.add_argument("--search", action="store_true")
    parser.add_argument("--macros", action="store_true")
    parser.add_argument("--mission", action="store_true")
    parser.add_argument("--qualify", action="store_true")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--recovery", choices=("none", "translation", "all_travel"), default="none")
    parser.add_argument("--cases", nargs="*")
    parser.add_argument("--mobile-candidate", action="store_true")
    parser.add_argument("--support-knee-deg", type=float)
    parser.add_argument("--duration-scale", type=float, default=1.)
    parser.add_argument("--bank", type=Path, help="Replay an exact stored candidate bank")
    args = parser.parse_args()
    robot, suite, bank = load_inputs()
    if args.bank:
        bank = json.loads(args.bank.read_text())
    if args.mobile_candidate:
        bank = candidate_mobile_bank(robot, bank, support_knee_deg=args.support_knee_deg,
                                     duration_scale=args.duration_scale)
    case = next(c for c in suite["train"] + suite["holdout"] if c["id"] == args.case)
    scene = scene_for(suite, case)
    if args.qualify:
        result = qualify_suite(robot, suite, bank, args.output, workers=args.workers,
                               recovery=args.recovery, cases=args.cases)
        print(json.dumps(dict(passed=result["passed"], total=result["total"])))
        return
    if args.search:
        result = broad_pose_search(robot, scene, bank, substeps=args.substeps)
    elif args.macros:
        result = compile_macro_library(robot, scene, bank, substeps=args.substeps)
    else:
        result = MobileScanMotion(robot, scene, bank, substeps=args.substeps).execute_sequence(qualification_sequence(recovery=args.recovery))
        result["mission_commands"] = qualification_sequence(recovery=args.recovery)
        result["mission_metrics"] = mission_metrics(result)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k not in ("sensor_frames", "segments", "macros", "rows")}))


if __name__ == "__main__":
    main()
