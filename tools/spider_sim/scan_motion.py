"""Supported scan poses and their achieved sensor trajectory.

Only the eight servo targets are driven. Body pose, contact, drift and capture
readiness come from the existing free-body/carpet model. A scan target is not
evidence that the optical head reached that attitude. The forward optical
mount is an explicit modeling prior until the physical rig is calibrated.
"""

import argparse
import json
import math
from pathlib import Path

import numpy as np

from gaits import PLANT, STAND
from maneuvers import Body
from playback import sample_program, validate_program


# Optical (right, down, forward) -> body (forward, left, up).
NOMINAL_BODY_FROM_OPTICAL = np.array([[0., 0., 1.], [-1., 0., 0.], [0., -1., 0.]])
DEFAULTS = dict(hip_deg=26., fold_deg=22., support_deg=-20.,
                transition_ms=400, hold_ms=400)
LIMITS = dict(hip_deg=(0., 26.), fold_deg=(12., 54.), support_deg=(-28., -6.),
              transition_ms=(400, 1200), hold_ms=(400, 1200))


def program(robot, params=None):
    """A finite 3 x 3 serpentine body sweep, with capture holds and stand return.

    Hip and knee values are joint targets, not requested body yaw/elevation.
    Every candidate preserves the same scan layout so search cannot win by
    silently deleting an inconvenient pose. Heading changes for a complete
    room are separate locomotion actions.
    """
    p = dict(DEFAULTS, **(params or {}))
    if set(p) != set(LIMITS) or any(type(p[k]) not in (int, float) or
            not math.isfinite(p[k]) or not lo <= p[k] <= hi
            for k, (lo, hi) in LIMITS.items()):
        raise ValueError("Scan parameters outside the declared search space")
    transition = int(round(p["transition_ms"] / 20)) * 20
    hold = int(round(p["hold_ms"] / 20)) * 20
    rows = [np.rint(STAND).astype(int).tolist() + [500]]
    waypoints = []
    elapsed = 500
    for band, (front, rear) in enumerate(((p["fold_deg"], p["support_deg"]),
                                         (-10., -10.),
                                         (p["support_deg"], p["fold_deg"]))):
        hips = (-p["hip_deg"], 0., p["hip_deg"])
        if band % 2:
            hips = hips[::-1]
        for hip in hips:
            angles = PLANT.copy()
            for leg in robot["legs"]:
                h, k = leg["channels"]
                angles[h] += hip
                angles[k] += leg["lift_sign"] * (front if leg["pivot_mm"][0] > 0 else rear)
            gpio = np.rint(angles).astype(int).tolist()
            rows.extend([gpio + [transition], gpio + [hold]])
            elapsed += transition
            waypoints.append(dict(band=band, hip_target_deg=hip,
                                  front_knee_target_deg=front, rear_knee_target_deg=rear,
                                  hold_start_ms=elapsed, hold_end_ms=elapsed + hold))
            elapsed += hold
    rows.extend([np.rint(STAND).astype(int).tolist() + [900],
                 np.rint(STAND).astype(int).tolist() + [500]])
    result = dict(frames=rows, loop=0, frame_ms=20,
                  provenance="supported_mapping_sweep_candidate", params=p,
                  waypoints=waypoints, action="mapping_sweep")
    validate_program(result)
    if sum(r[8] for r in rows) > 30000:
        raise ValueError("Scan action exceeds the firmware 30-second limit")
    return result


class CaptureObservation:
    """Require a complete 200 ms stable interval, observed at every substep."""

    def __init__(self, body, *, window_s=.2, angular_limit_deg_s=5., linear_limit_m_s=.02):
        self.window_s = window_s
        self.angular_limit_deg_s = angular_limit_deg_s
        self.linear_limit_m_s = linear_limit_m_s
        self.origin = body.d.qpos[:3].copy()
        self.toes = body.d.geom_xpos[body.toes].copy()
        self.elapsed = self.stable_run = self.unsupported_run = self.max_unsupported = 0.
        self.all_four_s = 0.
        self.min_support = 4
        self.contacts = np.ones(4, dtype=bool)
        self.max_drift = self.max_toe_drift = self.max_tilt = 0.
        self.max_angular_speed = self.max_linear_speed = 0.

    def observe(self, body):
        d, dt = body.d, body.model.opt.timestep
        self.contacts = np.array([bool(np.any(d.contact.geom == toe)) for toe in body.toes])
        support = int(self.contacts.sum())
        angular = math.degrees(float(np.linalg.norm(d.qvel[3:6])))
        linear = float(np.linalg.norm(d.qvel[:3]))
        self.elapsed += dt
        self.all_four_s += dt * (support == 4)
        self.min_support = min(self.min_support, support)
        self.max_angular_speed = max(self.max_angular_speed, angular)
        self.max_linear_speed = max(self.max_linear_speed, linear)
        self.max_tilt = max(self.max_tilt, math.degrees(math.acos(float(np.clip(d.xmat[1, 8], -1, 1)))))
        self.max_drift = max(self.max_drift, float(np.linalg.norm(d.qpos[:2] - self.origin[:2])))
        self.max_toe_drift = max(self.max_toe_drift,
                               float(np.max(np.linalg.norm(d.geom_xpos[body.toes, :2] - self.toes[:, :2], axis=1))))
        self.unsupported_run = self.unsupported_run + dt if support < 3 else 0.
        self.max_unsupported = max(self.max_unsupported, self.unsupported_run)
        good = support == 4 and angular <= self.angular_limit_deg_s and linear <= self.linear_limit_m_s
        self.stable_run = self.stable_run + dt if good else 0.

    @property
    def capture_ready(self):
        return self.stable_run + 1e-9 >= self.window_s


def angular_coverage(frames, *, resolution_deg=3., fov_deg=45., accepted_only=True):
    """Union of modeled optical frusta on a sphere, independent of room claims.

    This is viewing-direction coverage, not measured surface area. A room ray
    caster must separately account for finite range, occlusions and missing
    zones. Cell areas are integrated in sine(elevation), avoiding a pole bias.
    """
    if not 0 < resolution_deg <= 10 or not 0 < fov_deg < 180:
        raise ValueError("Invalid angular sampling or field of view")
    ne, na = math.ceil(180 / resolution_deg), math.ceil(360 / resolution_deg)
    elev_edges = np.linspace(-math.pi / 2, math.pi / 2, ne + 1)
    az_edges = np.linspace(-math.pi, math.pi, na + 1)
    elevations = (elev_edges[:-1] + elev_edges[1:]) / 2
    azimuths = (az_edges[:-1] + az_edges[1:]) / 2
    az, el = np.meshgrid(azimuths, elevations)
    directions = np.stack((np.cos(el) * np.cos(az), np.cos(el) * np.sin(az), np.sin(el)), axis=-1).reshape(-1, 3)
    weights = np.repeat(np.diff(np.sin(elev_edges)) * 2 * math.pi / na, na)
    covered = np.zeros(len(directions), dtype=bool)
    bound = math.tan(math.radians(fov_deg) / 2)
    for row in frames:
        if accepted_only and not row["capture_ready"]:
            continue
        rotation = np.asarray(row["R_world_optical"], dtype=float)
        rays = directions @ rotation
        covered |= ((rays[:, 2] > 0) & (abs(rays[:, 0]) <= bound * rays[:, 2]) &
                    (abs(rays[:, 1]) <= bound * rays[:, 2]))
    return dict(solid_angle_sr=float(weights[covered].sum()), angular_cells=int(covered.sum()),
                resolution_deg=resolution_deg, fov_deg=fov_deg,
                scope="optical_direction_union_not_room_completion")


def evaluate(robot, scene, candidate, *, substeps=10, record=False,
             body_from_optical=None, sensor_position_body_m=(0., 0., 0.), cycles=1):
    """Replay one exact finite MB01 program with nominal 5 Hz ToF captures.

    Capture timestamps are model sample times. The firmware currently stamps
    successful read completion; no undocumented exposure or per-zone times
    are invented here. The preceding stable interval is deliberately required.
    """
    if type(cycles) is not int or cycles < 1:
        raise ValueError("Scan repetition requires a positive integer cycle count")
    rotation = (NOMINAL_BODY_FROM_OPTICAL if body_from_optical is None
                else np.asarray(body_from_optical, dtype=float))
    offset = np.asarray(sensor_position_body_m, dtype=float)
    if (rotation.shape != (3, 3) or offset.shape != (3,) or not np.isfinite(rotation).all() or
            not np.isfinite(offset).all() or not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-6) or
            not math.isclose(float(np.linalg.det(rotation)), 1., abs_tol=1e-6)):
        raise ValueError("Sensor mount must be a finite rigid transform")
    body = Body(robot, scene, substeps).reset(record)
    observation = CaptureObservation(body)
    sampled = sample_program(candidate, repeat=False, tick_ms=10,
                             start_angles=np.rint(STAND).astype(int).tolist())
    program_duration = sampled["times_ms"][-1]
    if cycles > 1 and sampled["targets_deg"][-1] != sampled["targets_deg"][0]:
        raise ValueError("Persistent repeated scan must return to its starting target")
    # Repeat the same finite commands, retaining actual base/joint velocities,
    # contacts and CarpetContact anchors. There is exactly one Body.reset.
    times = [cycle * program_duration + t for cycle in range(cycles)
             for t in sampled["times_ms"][:-1]] + [cycles * program_duration]
    commands = np.asarray(sampled["targets_deg"][:-1] * cycles +
                          [sampled["targets_deg"][-1]], dtype=float)
    frames, endings = [], []
    initial_yaw = body.yaw()
    for i, row in enumerate(commands[:-1]):
        if body.failed:
            break
        q = (row - PLANT)[body.channels] * body.sign
        dt = (times[i + 1] - times[i]) / 1000
        body.tick(q, observation, dt=dt, measure_feet=False)
        tick = times[i + 1]
        if tick % program_duration == 0:
            endings.append(dict(cycle=tick // program_duration, time_s=tick / 1000,
                                body_position_m=body.d.qpos[:3].tolist(),
                                body_quaternion_wxyz=body.d.qpos[3:7].tolist(),
                                drift_from_initial_mm=1000 * float(np.linalg.norm(body.d.qpos[:2] - observation.origin[:2])),
                                yaw_from_initial_deg=math.degrees(math.remainder(body.yaw() - initial_yaw, math.tau)),
                                joint_error_deg=float(np.max(abs(np.rad2deg(body.d.qpos[7:]) - body.bias - q))),
                                contact_count=int(observation.contacts.sum())))
        if tick % 200 == 0:
            R_body = body.d.xmat[1].reshape(3, 3)
            R_optical = R_body @ rotation
            axis = R_optical[:, 2]
            position = body.d.qpos[:3] + R_body @ offset
            frames.append(dict(time_s=tick / 1000,
                               body_position_m=body.d.qpos[:3].tolist(),
                               body_quaternion_wxyz=body.d.qpos[3:7].tolist(),
                               R_world_body=R_body.tolist(), R_world_optical=R_optical.tolist(),
                               sensor_position_m=position.tolist(), optical_axis_world=axis.tolist(),
                               azimuth_deg=math.degrees(math.atan2(axis[1], axis[0])),
                               elevation_deg=math.degrees(math.asin(float(np.clip(axis[2], -1, 1)))),
                               capture_ready=observation.capture_ready,
                               stable_interval_ms=observation.stable_run * 1000,
                               contacts=observation.contacts.tolist(),
                               angular_speed_deg_s=math.degrees(float(np.linalg.norm(body.d.qvel[3:6]))),
                               linear_speed_m_s=float(np.linalg.norm(body.d.qvel[:3])),
                               gpio_target_deg=row.astype(int).tolist()))
    final = (commands[-1] - PLANT)[body.channels] * body.sign
    actual = np.rad2deg(body.d.qpos[7:]) - body.bias
    final_error = float(np.max(abs(actual - final)))
    final_speed = float(np.linalg.norm(body.d.qvel[:6]))
    drift_mm = float(np.linalg.norm(body.d.qpos[:2] - observation.origin[:2])) * 1000
    yaw_error = abs(math.degrees(math.remainder(body.yaw() - initial_yaw, math.tau)))
    ready = [r for r in frames if r["capture_ready"]]
    coverage = angular_coverage(frames)
    hold_captures = [sum(r["capture_ready"] and
                         cycle * program_duration + view["hold_start_ms"] <= r["time_s"] * 1000 <=
                         cycle * program_duration + view["hold_end_ms"]
                         for r in frames)
                     for cycle in range(cycles) for view in candidate.get("waypoints", [])]
    checks = dict(no_fall=not body.failed, supported=observation.max_unsupported <= .02,
                  bounded_tilt=observation.max_tilt < 30, bounded_peak_drift=observation.max_drift <= .025,
                  bounded_foot_displacement=observation.max_toe_drift <= .025,
                  returned_to_stand=final_error <= 8 and int(observation.contacts.sum()) == 4,
                  stable_finish=final_speed < .1, bounded_final_drift=drift_mm <= 20,
                  returned_heading=yaw_error <= 5, usable_captures=len(ready) >= 8,
                  every_requested_view_sampled=all(n >= 1 for n in hold_captures))
    passed = bool(all(checks.values()))
    angles = np.asarray([[r["azimuth_deg"], r["elevation_deg"]] for r in ready]).reshape(-1, 2)
    result = dict(case=scene["id"], passed=passed, checks=checks,
                  duration_s=cycles * program_duration / 1000,
                  program_duration_s=program_duration / 1000, cycles=cycles,
                  initial_state="standing", physical_resets=1, cycle_endings=endings,
                  executed_s=body.time, program_frames=len(candidate["frames"]),
                  integration_ms=body.model.opt.timestep * 1000, servo_tick_ms=10, sensor_hz=5,
                  capture_count=len(frames), accepted_captures=len(ready), angular_coverage=coverage,
                  all_frame_angular_coverage=angular_coverage(frames, accepted_only=False),
                  waypoint_capture_counts=hold_captures,
                  accepted_azimuth_span_deg=float(np.ptp(angles[:, 0])) if len(angles) else 0.,
                  accepted_elevation_span_deg=float(np.ptp(angles[:, 1])) if len(angles) else 0.,
                  all_four_contact_fraction=observation.all_four_s / max(observation.elapsed, 1e-9),
                  minimum_contact_count=observation.min_support,
                  longest_low_support_ms=1000 * observation.max_unsupported,
                  max_tilt_deg=observation.max_tilt,
                  max_body_drift_mm=1000 * observation.max_drift,
                  max_foot_displacement_mm=1000 * observation.max_toe_drift,
                  final_drift_mm=drift_mm, final_yaw_error_deg=yaw_error,
                  final_joint_error_deg=final_error, final_speed=final_speed,
                  capture_rule=dict(min_contacts=4, stable_window_ms=200,
                                    max_angular_speed_deg_s=5, max_linear_speed_m_s=.02),
                  sensor_mount=dict(R_body_optical=rotation.tolist(), position_body_m=offset.tolist(),
                                    qualification="explicit_model_prior_not_measured_hardware"),
                  hardware_status="unverified", sensor_frames=frames)
    if record:
        result["body_trace_mm"] = body.trace
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--robot", type=Path, default=Path(__file__).parent / "profiles/lafvin.json")
    parser.add_argument("--suite", type=Path, default=Path(__file__).parent / "profiles/carpet_v3.json")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--params", type=Path)
    args = parser.parse_args()
    robot, suite = json.loads(args.robot.read_text()), json.loads(args.suite.read_text())
    params = json.loads(args.params.read_text()) if args.params else None
    candidate = program(robot, params)
    rows = []
    for group in ("train", "holdout"):
        for case in suite[group]:
            scene = {"qualification": suite["qualification"], **suite["terrains"][case["terrain"]], **case}
            row = evaluate(robot, scene, candidate)
            row["group"] = group
            rows.append(row)
            print(json.dumps({k: row[k] for k in ("case", "passed", "accepted_captures",
                                                  "accepted_elevation_span_deg", "accepted_azimuth_span_deg")}))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(dict(program=candidate, results=rows,
                                         passed=all(r["passed"] for r in rows)), indent=2) + "\n")


if __name__ == "__main__":
    main()
