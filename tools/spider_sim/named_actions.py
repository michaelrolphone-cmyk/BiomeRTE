"""Finite poses and gestures with measured, action-specific acceptance.

The builders produce sparse integer MB01 targets. These are designed search
candidates, not successful physical motions. Factory tables remain available
as explicit references; assembly-calibration ``zero`` is reference-only.
"""
import ast
import math
from pathlib import Path

import numpy as np

from clearance import ground_height_mm
from gaits import PLANT, STAND, support_shift
from maneuvers import Body
from playback import sample_program, validate_program

NAMES = ("stand", "lie", "sleep", "hello", "fighting", "pushup",
         "dance1", "dance2", "dance3")
REFERENCE_ONLY = ("zero",)
POSES = {
    "stand": [[60, 90, 90, 120, 120, 90, 90, 60, 500]],
    "lie": [[110, 90, 90, 70, 70, 90, 90, 110, 500]],
    "sleep": [[90, 90, 90, 90, 90, 90, 90, 90, 500],
              [60, 90, 90, 120, 120, 90, 90, 60, 500],
              [30, 90, 90, 150, 150, 90, 90, 30, 500],
              [30, 45, 135, 150, 150, 135, 45, 30, 500]],
    "zero": [[135, 45, 135, 45, 45, 135, 45, 135, 500]],
}
_RELEASE = dict(lift_deg=(46., 60., 54.), weight_shift_deg=(18., 28., 26.))
_BOUNDS = {
    "stand": dict(transition_ms=(500., 1400., 800.)),
    "lie": dict(knee_deg=(20., 38., 28.), transition_ms=(800., 1800., 1200.)),
    "sleep": dict(splay_deg=(20., 36., 28.), extension_deg=(20., 36., 28.),
                  tempo_ms=(400., 700., 550.), **_RELEASE),
    "hello": dict(sweep_deg=(14., 26., 20.), tempo_ms=(400., 800., 600.), **_RELEASE),
    "fighting": dict(sweep_deg=(12., 22., 16.), tempo_ms=(400., 700., 550.), **_RELEASE),
    "pushup": dict(knee_deg=(18., 32., 24.), tempo_ms=(600., 1200., 900.)),
    "dance1": dict(knee_span=(18., 30., 24.), tempo_ms=(350., 700., 500.)),
    "dance2": dict(hip_deg=(18., 28., 22.), knee_span=(16., 28., 22.),
                   tempo_ms=(400., 700., 550.), **_RELEASE),
    "dance3": dict(hip_deg=(18., 28., 22.), knee_span=(16., 28., 22.),
                   tempo_ms=(400., 700., 550.), **_RELEASE),
}


def bounds(name):
    if name not in NAMES:
        raise ValueError("Unknown designed named action; zero is an assembly-calibration reference")
    return dict(_BOUNDS[name])


def initial(name):
    return {k: v[2] for k, v in bounds(name).items()}


def reference_program(name):
    """Return original firmware/provider rows without claiming floor success."""
    if name in POSES:
        rows = POSES[name]
    else:
        path = Path(__file__).resolve().parents[2] / "providers/robot-vision/spider_factory_routines.py"
        rows = None
        for node in ast.parse(path.read_text()).body:
            if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "ROUTINES" for t in node.targets):
                rows = ast.literal_eval(node.value).get(name)
                break
        if rows is None:
            raise ValueError("Unknown factory reference action")
    return {"frames": [list(row) for row in rows], "loop": 0,
            "provenance": "factory_reference_not_learned",
            "qualification_scope": "supported_assembly_calibration" if name == "zero" else "unqualified_reference"}


def _gpio(robot, q):
    out = PLANT.copy()
    for i, leg in enumerate(robot["legs"]):
        hip, knee = leg["channels"]
        out[hip] += q[i, 0]
        out[knee] += leg["lift_sign"] * q[i, 1]
    return np.rint(out).astype(int).tolist()


def program(robot, name, params=None):
    limits = bounds(name)
    p = initial(name) if params is None else dict(params)
    if set(p) != set(limits) or any(not math.isfinite(p[k]) or not lo <= p[k] <= hi
                                  for k, (lo, hi, _) in limits.items()):
        raise ValueError("Named-action parameters outside declared search space")
    q = np.zeros((4, 2))
    q[:, 1] = -10
    rows = []

    def add(target, ms):
        rows.append(_gpio(robot, target) + [max(20, int(round(ms / 20)) * 20)])

    def shifted(base, leg):
        phases = np.full((1, 4), .4)
        phases[0, leg] = .9
        out = base.copy()
        out[:, 0] += support_shift(phases, .8, p["weight_shift_deg"],
                                   [x["yaw"] for x in robot["legs"]])[0]
        # This deliberate bound reserves room inside every GPIO hip limit.
        out[:, 0] = np.clip(out[:, 0], -42, 42)
        return out

    def relocate(leg, hip):
        nonlocal q
        t = p["tempo_ms"]
        raised = shifted(q, leg)
        add(raised, t)
        raised[leg, 1] = p["lift_deg"]
        add(raised, 1.5 * t)
        raised[leg, 0] = hip
        add(raised, t)
        raised[leg, 1] = -10
        add(raised, 1.5 * t)
        q[leg, 0] = hip
        add(q, t)

    def wave(leg):
        t = p["tempo_ms"]
        raised = shifted(q, leg)
        add(raised, t)
        raised[leg, 1] = p["lift_deg"]
        add(raised, 1.5 * t)
        add(raised, .5 * t)  # A real unloading dwell before any waving stroke.
        for sign in (-1, 1, -1, 1):
            raised[leg, 0] = sign * p["sweep_deg"]
            add(raised, t)
        raised[leg, 0] = 0
        add(raised, t)
        raised[leg, 1] = -10
        add(raised, 1.5 * t)
        add(q, t)

    if name == "stand":
        add(q, p["transition_ms"])
    elif name == "lie":
        add(q, 500)
        q[:, 1] = p["knee_deg"]
        add(q, p["transition_ms"])
        add(q, 400)
    elif name == "sleep":
        add(q, 500)
        for leg, sign in enumerate((-1, 1, 1, -1)):
            relocate(leg, sign * p["splay_deg"])
        q[:, 1] = -p["extension_deg"]
        add(q, 2 * p["tempo_ms"])
    elif name in ("hello", "fighting"):
        add(q, 500)
        for leg in ((2,) if name == "hello" else (2, 0)):
            wave(leg)
    elif name == "pushup":
        add(q, 500)
        for _ in range(3):
            q[:, 1] = p["knee_deg"]
            add(q, p["tempo_ms"])
            q[:, 1] = -10
            add(q, p["tempo_ms"])
        add(q, 500)
    elif name == "dance1":
        add(q, 500)
        # The factory corner dance begins crouched. Extending a corner from
        # neutral barely changes its height near the leg's longest reach.
        q[:, 1] = 12
        for _ in range(2):
            for leg in (0, 1, 3, 2):
                pose = q.copy()
                pose[leg, 1] = -p["knee_span"]
                add(pose, p["tempo_ms"])
                add(q, p["tempo_ms"])
        q[:, 1] = -10
        add(q, 500)
    else:
        add(q, 500)
        signs = (-1, 1, 1, -1) if name == "dance2" else (-1, -1, 1, 1)
        for leg, sign in enumerate(signs):
            relocate(leg, sign * p["hip_deg"])
        for _ in range(3):
            for side in (0, 1):
                pose = q.copy()
                pose[:, 1] = 0
                if name == "dance2":
                    pose[[0, 1] if side == 0 else [2, 3], 1] = p["knee_span"]
                else:
                    pose[[0, 2], 1] = p["knee_span"]
                    pose[1 if side == 0 else 3, 1] = p["knee_span"]
                add(pose, p["tempo_ms"])
                add(q, p["tempo_ms"])
        add(q, 500)
    result = {"frames": rows, "loop": 0, "frame_ms": 20,
              "provenance": "designed_named_candidate", "timing": "sparse_integer_keyframes"}
    validate_program(result)
    if sum(row[8] for row in rows) > 30000:
        raise ValueError("Named action exceeds the firmware 30-second limit")
    return result


def _event(events, value):
    if value is not None and (not events or events[-1] != value):
        events.append(value)


def _alternation(value, threshold):
    return 1 if value >= threshold else -1 if value <= -threshold else None


def _subsequence(events, expected):
    cursor = iter(events)
    return all(any(actual == wanted for actual in cursor) for wanted in expected)


class Observation:
    """Actual joints and contact at every physics substep, not GPIO intentions."""
    def __init__(self, body):
        self.initial_height = float(body.d.qpos[2])
        self.minimum = np.full((4, 2), np.inf)
        self.maximum = np.full((4, 2), -np.inf)
        self.free_run = np.zeros(4)
        self.free_longest = np.zeros(4)
        self.free_min = np.full(4, np.inf)
        self.free_max = np.full(4, -np.inf)
        self.free_span = np.zeros(4)
        self.free_events = [[] for _ in range(4)]
        self.wave_crossings = np.zeros(4, dtype=int)
        self.lift_active = np.zeros(4, dtype=bool)
        self.lift_motion = np.zeros(4)
        self.lift_low_motion = np.zeros(4)
        self.last_hips = None
        self.corner_events, self.side_events, self.rear_events, self.height_events = [], [], [], []
        self.low_support_run = self.low_support_longest = self.max_tilt = 0.
        self.height_min = self.height_max = self.initial_height
        self.final_contacts = 0
        self.contacts = np.zeros(4, dtype=bool)
        self.final_speed = float("inf")
        self.q = np.zeros((4, 2))

    def sample(self, q, gaps_mm, contacts, height, tilt, speed, dt, commanded_knees=None):
        self.q = np.asarray(q, dtype=float).reshape(4, 2)
        command = self.q[:, 1] if commanded_knees is None else np.asarray(commanded_knees)
        movement = np.zeros(4) if self.last_hips is None else np.abs(self.q[:, 0] - self.last_hips)
        self.last_hips = self.q[:, 0].copy()
        self.contacts = np.asarray(contacts, dtype=bool)
        self.minimum = np.minimum(self.minimum, self.q)
        self.maximum = np.maximum(self.maximum, self.q)
        self.height_min, self.height_max = min(self.height_min, height), max(self.height_max, height)
        self.max_tilt = max(self.max_tilt, tilt)
        self.final_contacts, self.final_speed = sum(contacts), speed
        self.low_support_run = self.low_support_run + dt if self.final_contacts < 2 else 0.
        self.low_support_longest = max(self.low_support_longest, self.low_support_run)
        for i, (gap, contact) in enumerate(zip(gaps_mm, contacts)):
            if command[i] > 10:
                self.lift_active[i] = True
            if self.lift_active[i]:
                self.lift_motion[i] += movement[i]
                if gap < 3 or contact:
                    self.lift_low_motion[i] += movement[i]
                if command[i] <= 0 and contact and self.q[i, 1] <= 10:
                    self.lift_active[i] = False
            if gap >= 3 and not contact:
                self.free_run[i] += dt
                self.free_longest[i] = max(self.free_longest[i], self.free_run[i])
                self.free_min[i] = min(self.free_min[i], self.q[i, 0])
                self.free_max[i] = max(self.free_max[i], self.q[i, 0])
                if self.free_run[i] >= .1:
                    self.free_span[i] = max(self.free_span[i], self.free_max[i] - self.free_min[i])
                _event(self.free_events[i], _alternation(self.q[i, 0], 8))
                self.wave_crossings[i] = max(self.wave_crossings[i], len(self.free_events[i]))
            else:
                self.free_run[i] = 0
                self.free_min[i], self.free_max[i] = np.inf, -np.inf
                self.free_events[i] = []
        knee = self.q[:, 1]
        leg = int(np.argmin(knee))
        if knee[leg] < np.median(knee) - 10:
            _event(self.corner_events, leg)
        _event(self.side_events, _alternation(float(np.mean(knee[:2]) - np.mean(knee[2:])), 10))
        _event(self.rear_events, _alternation(float(knee[1] - knee[3]), 10))
        delta = height - self.initial_height
        _event(self.height_events, -1 if delta < -.006 else 1 if delta > -.002 else None)

    def observe(self, body):
        d, m = body.d, body.model
        toe = d.geom_xpos[body.toes]
        gaps = 1000 * (toe[:, 2] - m.geom_size[body.toes, 0])
        gaps -= ground_height_mm(toe[:, :2], body.scene) + body.scene.get("pile_mm", 0)
        contacts = [bool(np.any(d.contact.geom == geom)) for geom in body.toes]
        q = (np.rad2deg(d.qpos[7:]) - body.bias).reshape(4, 2)
        tilt = math.degrees(math.acos(float(np.clip(d.xmat[1, 8], -1, 1))))
        self.sample(q, gaps, contacts, float(d.qpos[2]), tilt,
                    float(np.linalg.norm(d.qvel[:6])), m.opt.timestep,
                    (np.rad2deg(d.ctrl) - body.bias)[1::2])


def evaluate(body, name, observation, final_target):
    """Evaluate the requested gesture without substituting travel for success."""
    if name not in NAMES:
        raise ValueError("No floor qualification for this reference/control action")
    o = observation
    span = o.maximum - o.minimum
    low_fraction = o.lift_low_motion / np.maximum(o.lift_motion, 1e-6)
    final_error = float(np.max(np.abs(o.q.reshape(8) - final_target)))
    checks = dict(no_fall=not body.failed, supported=o.low_support_longest <= .05,
                  stable_finish=o.final_contacts >= 3 and o.final_speed < .1,
                  bounded_tilt=o.max_tilt < 30, achieved_final_pose=final_error <= 10)
    quality = [min(1., 10 / max(10., final_error)), min(1., .1 / max(.1, o.final_speed))]
    if name == "stand":
        checks["standing_joints"] = bool(np.max(np.abs(o.q[:, 1] + 10)) <= 8)
    elif name == "lie":
        checks["lowered_body"] = o.initial_height - o.height_min >= .008
        checks["folded_all_knees"] = bool(np.min(o.q[:, 1]) >= 15)
        quality.extend([min(1., (o.initial_height - o.height_min) / .008), min(1., float(np.min(o.q[:, 1])) / 15)])
    elif name == "sleep":
        signed = o.q[:, 0] * (-np.array([1, -1, -1, 1]))
        checks["splayed_extended_pose"] = bool(np.min(signed) >= 15 and np.max(o.q[:, 1]) <= -16)
        checks["released_repositioning"] = bool(np.all(o.free_longest >= .1) and np.all(o.free_span >= 10))
        quality.extend([min(1., float(np.min(signed)) / 15), min(1., float(np.min(o.free_span)) / 10)])
    elif name in ("hello", "fighting"):
        legs = [2] if name == "hello" else [2, 0]
        checks["released_waving_feet"] = bool(np.all(o.free_longest[legs] >= .3))
        checks["achieved_repeated_wave"] = bool(np.all(o.free_span[legs] >= 24) and np.all(o.wave_crossings[legs] >= 4))
        checks["wave_lowering_and_return"] = bool(np.all(o.contacts[legs]) and not np.any(o.lift_active[legs])
                                                   and np.max(np.abs(o.q[legs, 1] + 10)) <= 10)
        checks["wave_motion_clear_of_pile"] = bool(np.all(low_fraction[legs] <= .25))
        quality.extend([min(1., float(np.min(o.free_longest[legs])) / .3), min(1., float(np.min(o.free_span[legs])) / 24),
                        min(1., float(np.min(o.wave_crossings[legs])) / 4)])
    elif name == "pushup":
        checks["all_knees_worked"] = bool(np.min(span[:, 1]) >= 18)
        checks["three_achieved_body_cycles"] = _subsequence(o.height_events, [-1, 1] * 3)
        quality.extend([min(1., float(np.min(span[:, 1])) / 18), min(1., max(0, len(o.height_events) - 1) / 6)])
    elif name == "dance1":
        checks["four_corner_sequence"] = _subsequence(o.corner_events, [0, 1, 3, 2] * 2)
        checks["achieved_corner_motion"] = bool(np.min(span[:, 1]) >= 15 and o.max_tilt >= 3)
        quality.extend([min(1., len(o.corner_events) / 8), min(1., float(np.min(span[:, 1])) / 15),
                        min(1., o.max_tilt / 3)])
    else:
        signs = np.array([-1, 1, 1, -1] if name == "dance2" else [-1, -1, 1, 1])
        checks["achieved_hip_stance"] = bool(np.min(o.q[:, 0] * signs) >= 12)
        checks["released_repositioning"] = bool(np.all(o.free_longest >= .1) and np.all(o.free_span >= 10))
        events = o.side_events if name == "dance2" else o.rear_events
        checks["alternating_body_sequence"] = _subsequence(events, [1, -1] * 3)
        checks["achieved_dance_motion"] = bool(np.min(span[:, 1]) >= 15 and o.max_tilt >= 3)
        quality.extend([min(1., len(events) / 6), min(1., float(np.min(o.free_span)) / 10),
                        min(1., o.max_tilt / 3)])
    passed = all(checks.values())
    quality = max(0., min(quality))
    score = -500. if body.failed else 20. + 10 * quality - .05 * getattr(body, "time", 0) if passed else -100. + 80 * quality
    result = body.result()
    result.update(passed=bool(passed), score=float(score), named_action=name,
                  named_checks={k: bool(v) for k, v in checks.items()},
                  named_evidence=dict(final_joint_error_deg=final_error,
                    joint_range_deg=span.tolist(), max_tilt_deg=o.max_tilt,
                    body_height_range_mm=1000 * (o.height_max - o.height_min),
                    final_contact_count=int(o.final_contacts), final_speed=o.final_speed,
                    maximum_low_support_ms=1000 * o.low_support_longest,
                    longest_clear_ms=(1000 * o.free_longest).tolist(),
                    clear_hip_span_deg=o.free_span.tolist(), wave_crossings=o.wave_crossings.tolist(),
                    lift_low_clearance_motion_fraction=low_fraction.tolist(),
                    unfinished_lifts=o.lift_active.tolist(),
                    corner_events=o.corner_events, side_events=o.side_events,
                    rear_events=o.rear_events, height_events=o.height_events,
                    measurement_interval_ms=body.model.opt.timestep * 1000),
                  hardware_status="unverified")
    return result


def trial(body, name, params=None, record=False, program_override=None):
    candidate = program(body.robot, name, params) if program_override is None else program_override
    if name not in NAMES:
        raise ValueError("Calibration zero is a supported-leg reference, not a carpet gesture")
    sampled = sample_program(candidate, repeat=False, tick_ms=10)
    body.reset(record)
    observation = Observation(body)
    commands = np.asarray(sampled["targets_deg"], dtype=float)
    for i, row in enumerate(commands[:-1]):
        if body.failed:
            break
        q = (row - PLANT)[body.channels] * body.sign
        dt = (sampled["times_ms"][i + 1] - sampled["times_ms"][i]) / 1000
        body.tick(q, observation, dt=dt)
    final_target = (commands[-1] - PLANT)[body.channels] * body.sign
    for _ in range(25):
        if body.failed:
            break
        body.tick(final_target, observation)
    return evaluate(body, name, observation, final_target)


def evaluate_program(robot, suite, name, candidate):
    cases, fine_cases = [], []
    for substeps, results in ((10, cases), (20, fine_cases)):
        for case in suite["holdout"]:
            scene = {"qualification": suite.get("qualification", {}),
                     **suite["terrains"][case["terrain"]], **case}
            body = Body(robot, scene, substeps)
            row = trial(body, name, program_override=candidate)
            row.update(integration_ms=body.model.opt.timestep * 1000, servo_tick_ms=10)
            results.append(row)
    return dict(passed=bool(cases) and all(r["passed"] for r in cases + fine_cases),
                cases=cases, fine_cases=fine_cases, cycles=1,
                frame_ms=candidate.get("frame_ms", 20),
                assumptions=suite.get("assumptions", "Unmeasured geometry/contact/actuator priors"),
                hardware_status="unverified")
