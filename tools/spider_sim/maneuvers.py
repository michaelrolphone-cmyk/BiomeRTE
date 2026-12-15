"""Maneuver generators and independent physical acceptance tests for the spider lab."""

import math

import mujoco as mj
import numpy as np

from gaits import STAND, PLANT, HZ, swing_curve, support_shift
from physics import Arena, forward_objective
from clearance import CarpetContact, FootClearance, ground_height_mm

# Hip rotation about +Z moves an outward foot tangent to its radius.
# Ordered FR, RR, FL, RL in local joint space, independent of GPIO order.
SIGNS = {
    "forward": (1, 1, -1, -1),
    "back": (-1, -1, 1, 1),
    "left": (1, -1, 1, -1),
    "right": (-1, 1, -1, 1),
    "ccw": (1, 1, 1, 1),
    "cw": (-1, -1, -1, -1),
}
# Frozen original six-parameter controller for navigation/recovery regression
# fixtures. Its old displacement score never established carpet foot clearance.
LEGACY_WALK = dict(
    stride=(18, 48, 36), lift=(13, 40, 25), period=(0.62, 1.24, 0.8),
    duty=(0.51, 0.76, 0.62), offset=(-0.12, 0.12, 0), sweep=(0, 6, 2),
)

WALK = dict(
    stride=(18, 48, 36),
    lift=(36, 58, 48),
    period=(2.4, 3.6, 3.2),
    duty=(0.76, 0.84, 0.82),
    offset=(0.21, 0.29, 0.25),
    sweep=(0, 6, 2),
    lift_share=(0.22, 0.38, 0.30),
    lower_share=(0.18, 0.30, 0.24),
    weight_shift_deg=(4, 18, 18),
)
JUMP = dict(
    crouch=(13, 36, 27),
    extension=(12, 29, 24),
    thrust=(0.08, 0.22, 0.12),
    tuck=(0, 24, 12),
    soften=(0.08, 0.28, 0.16),
)

# Keep the original five-parameter jump available as a negative control. The
# new search can hold the tucked feet during flight and time the landing
# independently; no body force or kinematic launch is added.
JUMP_CLEARANCE = {
    "crouch": (15, 40, 28), "extension": (15, 35, 24),
    "thrust": (.04, .28, .12), "tuck": (25, 60, 48),
    "soften": (.12, .40, .24), "tuck_time": (.04, .18, .08),
    "flight_hold": (.02, .22, .08),
    "extension_hold": (.0, .30, .12),
}


def initial(bounds):
    return {k: v[2] for k, v in bounds.items()}


def gait(name, p, cycles=4):
    if name == "jump":
        # All four lift joints share the same physical angle. There is no
        # force, velocity reset, keyframed base motion or simulated launch.
        t = np.arange(130 if "flight_hold" in p else 80) / HZ
        end = 0.5 + p["thrust"]
        if "flight_hold" in p:
            release = end + p.get("extension_hold", 0)
            tucked = release + p["tuck_time"]
            landing = tucked + p["flight_hold"]
            times = [0, .32, .5, end]
            angles = [-10, p["crouch"], p["crouch"], -p["extension"]]
            if release > end:
                times.append(release)
                angles.append(-p["extension"])
            pitch = np.interp(t,
                times + [tucked, landing, landing + p["soften"], 2.1],
                angles + [p["tuck"], p["tuck"], -10, -10])
        else:
            pitch = np.interp(
                t,
                [0, 0.32, 0.5, end, end + 0.06, end + 0.06 + p["soften"], 1.35],
                [-10, p["crouch"], p["crouch"], -p["extension"], p["tuck"], 3, -10],
            )
        return np.stack(
            (np.zeros((len(t), 4)), np.tile(pitch[:, None], (1, 4))), axis=2
        ).reshape(-1, 8)
    stride = p["stride"]
    ticks = round(p["period"] * HZ)
    t = np.arange(ticks * cycles) / ticks
    offset = p["offset"]
    if "lift_share" in p:
        phases = np.array([0, .5 + offset, .25, .25 + offset])
        phi = (np.maximum(0, t[:, None] - .26) + phases) % 1
    else:
        phases = np.array([0, 0.5 + offset, 0.5, offset])
        phi = (t[:, None] + phases) % 1
    swing = np.maximum(0, (phi - p["duty"]) / (1 - p["duty"]))
    if "lift_share" in p:
        free_stroke, lift, rock = swing_curve(swing, p["lift_share"], p["lower_share"])
    else:
        free_stroke = -0.5 * np.cos(math.pi * swing)
        lift = np.sin(math.pi * swing) ** 2
        rock = np.maximum(0, np.sin(2 * math.pi * swing)) ** 2
    hip = np.where(phi < p["duty"], 0.5 - phi / p["duty"], free_stroke) * stride
    hip -= p["sweep"] * rock
    knee = p["lift"] * lift
    ramp = np.minimum(1, t[:, None] / 0.26)
    hip = hip * SIGNS[name]
    if "lift_share" in p:
        hip += support_shift(phi, p["duty"], p["weight_shift_deg"])
    return np.stack(
        (ramp * hip, ramp * (knee + 10) - 10), axis=2
    ).reshape(-1, 8)


def unload():
    """Back off, fold each diagonal high and sweep clear, then replant."""
    q = np.zeros((86, 8))
    for i, sign in enumerate(SIGNS["forward"]):
        j = 0 if i in (0, 3) else 38
        q[:, 2 * i] = sign * np.interp(
            np.arange(86) - j, [0, 8, 18, 28, 38], [0, -9, -9, 10, 0]
        )
        q[:, 2 * i + 1] = np.interp(
            np.arange(86) - j, [0, 8, 18, 28, 38], [-10, -6, 52, 46, -10]
        )
    return q


class Body(Arena):
    """State persists between actions. Truth is used by the evaluator and sensor model."""

    def reset(self, record=False):
        self.d = d = mj.MjData(self.model)
        self.stand = (STAND - PLANT)[self.channels] * self.sign
        d.qpos[7:] = d.ctrl[:] = np.deg2rad(self.stand + self.bias)
        mj.mj_step(self.model, d, nstep=HZ * self.substeps // 2)
        mj.mj_forward(self.model, d)
        self.origin = d.qpos[:3].copy()
        self.heading = self.last_yaw = self.yaw()
        self.failed = False
        self.max_tilt = 0.0
        self.trace = [] if record else None
        self.snag = None
        self.carpet = CarpetContact(self)
        self.feet = FootClearance([leg["id"] for leg in self.robot["legs"]], self.scene)
        self.obstacle_hit = False
        self.time = 0.0
        return self

    def yaw(self):
        return math.atan2(self.d.xmat[1, 3], self.d.xmat[1, 0])

    def tick(self, q, fine=None, dt=1 / HZ, measure_feet=True):
        m, d = self.model, self.d
        goal = np.deg2rad(q + self.bias)
        slew = self.slew * HZ * dt
        d.ctrl[:] += np.clip(goal - d.ctrl, -slew, slew)
        steps = round(dt / m.opt.timestep)
        if steps < 1 or abs(steps * m.opt.timestep - dt) > 1e-9:
            raise ValueError("Servo sample time must be a multiple of integration timestep")
        if self.snag or fine is not None or measure_feet or self.scene.get("pile_mm", 0):
            for _ in range(steps):
                mj.mj_forward(m, d)
                d.qfrc_applied[:] = 0
                if self.snag:
                    self.snag.apply(self)
                self.carpet.apply(m, d)
                mj.mj_step(m, d)
                if fine is not None or measure_feet:
                    mj.mj_forward(m, d)
                if fine is not None:
                    fine.observe(self)
                if measure_feet:
                    toe = d.geom_xpos[self.toes]
                    gap = 1000 * (toe[:, 2] - m.geom_size[self.toes, 0])
                    gap -= ground_height_mm(toe[:, :2], self.scene)
                    contact = [bool(np.any(d.contact.geom == geom)) for geom in self.toes]
                    self.feet.observe(q[1::2], np.rad2deg(d.qpos[7:])[::2],
                                      gap, contact, m.opt.timestep,
                                      hip_goal_deg=q[::2] + self.bias[::2])
        else:
            mj.mj_step(m, d, nstep=steps)
        mj.mj_forward(m, d)
        self.time += dt
        self.max_tilt = max(
            self.max_tilt, math.degrees(math.acos(np.clip(d.xmat[1, 8], -1, 1)))
        )
        yaw = self.yaw()
        self.heading += math.remainder(yaw - self.last_yaw, math.tau)
        self.last_yaw = yaw
        if self.max_tilt > 45 or self.shell in d.contact.geom or d.qpos[2] < 0.018:
            self.failed = True
        if any(w.number for w in d.warning) or not np.all(np.isfinite(d.qpos)):
            raise ArithmeticError("Invalid physics state")
        if self.trace is not None:
            self.trace.append(
                np.round(
                    1000 * np.vstack((d.xpos[1:], d.geom_xpos[self.toes])), 2
                ).tolist()
            )

    def execute(self, commands, fine=None, settle=20):
        if not np.isfinite(commands).all() or np.max(abs(commands)) > 65:
            raise ValueError("Invalid joint trajectory")
        for q in commands:
            if self.failed:
                return
            self.tick(q, fine)
        for _ in range(settle):
            if self.failed:
                return
            self.tick(self.stand, fine)

    def result(self):
        x, y, z = (self.d.qpos[:3] - self.origin) * 1000
        foot_clearance = self.feet.result()
        foot_clearance["measurement_interval_ms"] = self.model.opt.timestep * 1000
        return dict(
            case=self.scene["id"],
            x_mm=float(x),
            y_mm=float(y),
            yaw_deg=math.degrees(self.heading),
            tilt_deg=self.max_tilt,
            seconds=self.time,
            failed=self.failed,
            foot_clearance=foot_clearance,
            carpet_engagements=self.carpet.engagements,
            carpet_releases=self.carpet.releases,
        )


class Flight:
    """Observe continuous contact loss, COM rise relative to stand, and landing."""

    def __init__(self, body):
        self.rest = body.d.subtree_com[1, 2]
        self.run = self.longest = self.peak = self.clearance = self.landed = 0.0
        self.air_rise = self.air_gap = 0.0
        self.peak_com_rise = self.peak_upward_velocity = 0.0
        self.peak_min_gap = -float("inf")
        self.previous_com = self.rest
        self.dt = body.model.opt.timestep

    def observe(self, body):
        d = body.d
        toe = d.geom_xpos[body.toes]
        local_ground = ground_height_mm(toe[:, :2], body.scene) / 1000
        pile = body.scene.get("pile_mm", 0) / 1000
        gap = float(np.min(toe[:, 2] - body.model.geom_size[body.toes, 0] - local_ground - pile))
        com = float(d.subtree_com[1, 2])
        self.peak_com_rise = max(self.peak_com_rise, com - self.rest)
        self.peak_upward_velocity = max(self.peak_upward_velocity, (com - self.previous_com) / self.dt)
        self.previous_com = com
        self.peak_min_gap = max(self.peak_min_gap, gap)
        if d.ncon == 0 and gap > 0:
            self.run += self.dt
            self.landed = 0.0
            self.air_rise = max(self.air_rise, float(d.subtree_com[1, 2] - self.rest))
            self.air_gap = max(self.air_gap, gap)
            if self.run > self.longest:
                self.longest, self.peak, self.clearance = (
                    self.run,
                    self.air_rise,
                    self.air_gap,
                )
        else:
            self.run = self.air_rise = self.air_gap = 0.0
            self.landed = self.landed + self.dt if d.ncon else 0.0

    def evaluate(self, body):
        d = body.d
        stable = (
            self.landed >= 0.25
            and np.linalg.norm(d.qvel[:6]) < 0.1
            and not body.failed
            and abs(d.qpos[2] - body.origin[2]) < 0.004
            and body.max_tilt < 20
            and set(body.toes).issubset(set(d.contact.geom.flatten()))
        )
        ok = (
            stable
            and self.longest >= 0.020
            and self.peak >= 0.002
            and self.clearance >= 0.002
        )
        return dict(
            air_ms=1000 * self.longest,
            rise_mm=1000 * self.peak,
            gap_mm=1000 * self.clearance,
            stable=bool(stable),
            passed=bool(ok),
            peak_com_rise_mm=1000 * self.peak_com_rise,
            peak_upward_com_velocity_mm_s=1000 * self.peak_upward_velocity,
            peak_min_toe_gap_mm=1000 * self.peak_min_gap,
        )


def trial(body, name, p, record=False, cycles=4, program_override=None):
    from playback import maneuver_program, sample_program
    body.reset(record)
    flight = Flight(body) if name == "jump" else None
    program = maneuver_program(body.robot, name, p) if program_override is None else program_override
    sampled = sample_program(program, cycles=None if flight else cycles,
                             repeat=name != "jump", tick_ms=10)
    for i, row in enumerate(np.asarray(sampled["targets_deg"])[:-1]):
        if body.failed:
            break
        q = (row - PLANT)[body.channels] * body.sign
        # Finish measuring the last swing through the firmware's return; its
        # achieved lowering motion must not disappear at the walking boundary.
        body.tick(q, flight, dt=0.01)
    # Finite actions hold their last pose; bounded walks have already returned
    # to stand. Never add a landing command that the firmware does not execute.
    final_target = (np.asarray(sampled["targets_deg"][-1]) - PLANT)[body.channels] * body.sign
    for _ in range(25):
        if body.failed:
            break
        body.tick(final_target, flight)
    return score_trial(body, name, flight)


def score_trial(body, name, flight=None):
    """Acceptance shared by trainer and the exact exported program evaluator."""
    r = body.result()
    x, y, yaw = r["x_mm"], r["y_mm"], r["yaw_deg"]
    if flight:
        r.update(flight.evaluate(body))
        score = (
            2 * r["rise_mm"]
            + r["gap_mm"]
            + 0.1 * r["air_ms"]
            - r["tilt_deg"]
            + (30 if r["passed"] else 0)
        )
        if not r["passed"]:
            # Even grounded attempts retain measured preflight information.
            # A flat zero for every buried-foot attempt gives the optimizer no
            # way to discover a useful push-off. Acceptance stays unchanged.
            score += (.5 * float(np.clip(r["peak_min_toe_gap_mm"], -30, 30))
                      + .02 * min(r["peak_upward_com_velocity_mm_s"], 300))
    elif name in ("cw", "ccw"):
        turn = yaw * (1 if name == "ccw" else -1)
        drift = math.hypot(x, y)
        score = (turn - 1.2 * drift) / body.time
        r.update(
            passed=turn > 35 and drift < 60 and not body.failed,
            turn_deg=turn,
            drift_mm=drift,
        )
    else:
        if name in ("forward", "back"):
            progress = x * (1 if name == "forward" else -1)
            cross = abs(y)
        else:
            progress = y * (1 if name == "left" else -1)
            cross = abs(x)
        score = (progress - 1.5 * cross - 1.5 * abs(yaw)) / body.time
        r.update(
            passed=progress > 65
            and cross < 0.35 * progress
            and abs(yaw) < 15
            and not body.failed,
            lateral_mm=progress,
            speed_mm_s=progress / body.time,
        )
        objective = forward_objective(
            raw_score=score - .35 * r["tilt_deg"], speed=progress / body.time,
            yaw=yaw, cross_ratio=cross / max(progress, 1e-9),
            foot_result=r["foot_clearance"], failed=body.failed,
            minimum_speed=body.scene.get("qualification", {}).get("minimum_progress_mm_s", 8.0))
        r.update(objective)
        return r
    if not flight:
        score -= .35 * r["tilt_deg"]
        r["passed"] = bool(r["passed"] and r["foot_clearance"]["passed"])
        if not r["foot_clearance"]["passed"]:
            score = -250 + 100 * r["foot_clearance"]["quality"] + float(np.clip(score, -20, 20))
        elif not r["passed"]:
            # Genuine release must not hide travel in the wrong direction,
            # excess yaw or insufficient progress. Keep feasibility tiers
            # separate so a faster slipping trial cannot win the search.
            score = float(np.clip(-90 + score, -110, -50))
        else:
            score = float(np.clip(score, -40, 200))
    r["score"] = -500.0 if body.failed else float(score - (.35 * r["tilt_deg"] if flight else 0))
    return r
