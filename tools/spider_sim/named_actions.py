"""Finite poses and gestures with measured, action-specific acceptance.

The builders produce sparse integer MB01 targets. These are designed search
candidates, not successful physical motions. Factory tables remain available
as explicit references; assembly-calibration ``zero`` is reference-only.
"""
import ast
import math
from pathlib import Path

import numpy as np

from clearance import FootClearance, ground_height_mm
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
    "stand": dict(transition_ms=(500., 1400., 500.)),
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

    def relocate(leg, hip, terminal_knee=-10):
        nonlocal q
        t = p["tempo_ms"]
        raised = shifted(q, leg)
        add(raised, t)
        raised[leg, 1] = p["lift_deg"]
        add(raised, 1.5 * t)
        raised[leg, 0] = hip
        add(raised, t)
        raised[leg, 1] = terminal_knee
        add(raised, 1.5 * t)
        q[leg, 0] = hip
        # Keep an already replanted leg in its terminal geometry while the
        # next leg unloads. Sleep must not extend all four loaded knees last.
        q[leg, 1] = terminal_knee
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
        # A neutral target alone leaves a loaded front knee stalled after
        # splayed poses. Extend the supporting knees while each front foot
        # releases, then hold its returned contact before shifting support.
        # These sparse phases are qualified from the preceding physical pose;
        # no reset or command acknowledgement establishes a completed stand.
        for leg in (0, 2):
            phase = np.full((1, 4), .4)
            phase[0, leg] = .9
            support = q.copy()
            support[:, 1] = -24
            support[leg, 1] = -10
            support[:, 0] += support_shift(phase, .8, 26,
                                           [x["yaw"] for x in robot["legs"]])[0]
            support[leg, 0] = 0
            add(support, 500)
            raised = support.copy()
            raised[leg, 1] = 54
            add(raised, 900)
            add(raised, 300)
            add(support, 900)
            add(q, 500)
            add(q, 400)
    elif name == "lie":
        add(q, 500)
        q[:, 1] = p["knee_deg"]
        add(q, p["transition_ms"])
        add(q, 400)
    elif name == "sleep":
        add(q, 500)
        for leg, sign in enumerate((-1, 1, 1, -1)):
            relocate(leg, sign * p["splay_deg"], -p["extension_deg"])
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


def release_plan(joint_commands, *, constant_hip_lifts=False):
    """Identify relocation intent from the exact executed integer targets.

    A raised-knee episode with a constant hip target is normally a supported
    body pose. Stand recovery explicitly replants feet without advancing them,
    so it opts those episodes in after its initial approach to neutral.
    Eligibility comes from commands; acceptance uses achieved joints/contact.
    """
    q = np.asarray(joint_commands, dtype=float).reshape(-1, 4, 2)
    active = np.zeros((len(q), 4), dtype=bool)
    endpoints = np.full((len(q), 4), np.nan)
    for leg in range(4):
        start = None
        for i in range(len(q) + 1):
            raised = i < len(q) and q[i, leg, 1] > 2
            if raised and start is None:
                start = i
            elif not raised and start is not None:
                stop = min(i + 1, len(q))
                hips = q[start:stop, leg, 0]
                if constant_hip_lifts or np.ptp(hips) >= 8:
                    active[start:stop, leg] = True
                    endpoints[start:stop, leg] = hips[-1]
                start = None
    return active, endpoints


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
        self.segment_motion = np.zeros(4)
        self.segment_low_motion = np.zeros(4)
        self.maximum_low_fraction = np.zeros(4)
        self.completed_lifts = np.zeros(4, dtype=int)
        self.cleared_replants = np.zeros(4, dtype=int)
        self.segment_clear_run = np.zeros(4)
        self.segment_clear_longest = np.zeros(4)
        self.replant_settle = np.zeros(4)
        self.endpoint = np.zeros(4)
        self.last_hips = None
        self.commanded_joint_goal = None
        self.release_intent = self.release_endpoint = None
        self.replant_expected = None
        self.premature_replant_transfer = False
        self.corner_events, self.side_events, self.rear_events, self.height_events = [], [], [], []
        self.low_support_run = self.low_support_longest = self.max_tilt = 0.
        self.height_min = self.height_max = self.initial_height
        self.final_contacts = 0
        self.contacts = np.zeros(4, dtype=bool)
        self.final_speed = float("inf")
        self.q = np.zeros((4, 2))

    def command(self, q, intent, endpoints):
        self.commanded_joint_goal = np.asarray(q, dtype=float).reshape(4, 2)
        self.release_intent = np.asarray(intent, dtype=bool)
        self.release_endpoint = np.asarray(endpoints, dtype=float)

    def sample(self, q, gaps_mm, contacts, height, tilt, speed, dt,
               commanded_knees=None, commanded_hips=None,
               release_intent=None, release_endpoints=None):
        self.q = np.asarray(q, dtype=float).reshape(4, 2)
        command = self.q[:, 1] if commanded_knees is None else np.asarray(commanded_knees)
        hip_goal = self.q[:, 0] if commanded_hips is None else np.asarray(commanded_hips)
        intent = command > 10 if release_intent is None else np.asarray(release_intent)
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
            if intent[i] and not self.lift_active[i]:
                if self.replant_expected is not None and np.any(self.lift_active):
                    self.premature_replant_transfer = True
                self.lift_active[i] = True
                self.segment_motion[i] = self.segment_low_motion[i] = 0
                self.segment_clear_run[i] = self.segment_clear_longest[i] = 0
                self.replant_settle[i] = 0
                self.endpoint[i] = (hip_goal[i] if release_endpoints is None
                                    else release_endpoints[i])
            if self.lift_active[i]:
                clear = gap >= 3 and not contact
                self.segment_clear_run[i] = self.segment_clear_run[i] + dt if clear else 0
                self.segment_clear_longest[i] = max(self.segment_clear_longest[i], self.segment_clear_run[i])
                self.lift_motion[i] += movement[i]
                self.segment_motion[i] += movement[i]
                if gap < 3 or contact:
                    self.lift_low_motion[i] += movement[i]
                    self.segment_low_motion[i] += movement[i]
                converged = (abs(self.q[i, 0] - hip_goal[i]) <= 2 and
                             (release_endpoints is None or abs(self.q[i, 0] - self.endpoint[i]) <= 2))
                settled = command[i] <= 0 and contact and self.q[i, 1] <= 10 and converged
                if self.replant_expected is not None:
                    settled = settled and abs(self.q[i, 1] - command[i]) <= 8
                self.replant_settle[i] = self.replant_settle[i] + dt if settled else 0
                if self.replant_settle[i] >= .1:
                    self.lift_active[i] = False
                    self.completed_lifts[i] += 1
                    self.cleared_replants[i] += int(self.segment_clear_longest[i] >= .1)
                    fraction = self.segment_low_motion[i] / max(self.segment_motion[i], 1e-6)
                    self.maximum_low_fraction[i] = max(self.maximum_low_fraction[i], fraction)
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
        goal = ((np.rad2deg(d.ctrl) - body.bias).reshape(4, 2)
                if self.commanded_joint_goal is None else self.commanded_joint_goal)
        self.sample(q, gaps, contacts, float(d.qpos[2]), tilt,
                    float(np.linalg.norm(d.qvel[:6])), m.opt.timestep,
                    goal[:, 1], goal[:, 0], self.release_intent, self.release_endpoint)


def evaluate(body, name, observation, final_target):
    """Evaluate the requested gesture without substituting travel for success."""
    if name not in NAMES:
        raise ValueError("No floor qualification for this reference/control action")
    o = observation
    span = o.maximum - o.minimum
    low_fraction = np.maximum(o.maximum_low_fraction,
                             np.where(o.lift_active,
                                      o.segment_low_motion / np.maximum(o.segment_motion, 1e-6), 0))
    final_error = float(np.max(np.abs(o.q.reshape(8) - final_target)))
    checks = dict(no_fall=not body.failed, supported=o.low_support_longest <= .05,
                  stable_finish=o.final_contacts >= 3 and o.final_speed < .1,
                  bounded_tilt=o.max_tilt < 30, achieved_final_pose=final_error <= 10)
    quality = [min(1., 10 / max(10., final_error)), min(1., .1 / max(.1, o.final_speed))]
    if name == "stand":
        checks["standing_joints"] = bool(np.max(np.abs(o.q[:, 1] + 10)) <= 8)
        if o.replant_expected is not None and np.any(o.replant_expected):
            legs = o.replant_expected
            checks["released_replanting_feet"] = bool(np.all(o.cleared_replants[legs] >= 1)
                                                      and np.all(o.cleared_replants[legs] == o.completed_lifts[legs]))
            checks["completed_replanting"] = bool(np.all(o.completed_lifts[legs] >= 1)
                                                   and not np.any(o.lift_active[legs])
                                                   and np.all(o.contacts[legs]))
            checks["replanted_before_next_release"] = not o.premature_replant_transfer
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
    if name in ("sleep", "dance2", "dance3"):
        checks["completed_repositioning"] = bool(np.all(o.completed_lifts >= 1)
                                                and not np.any(o.lift_active) and np.all(o.contacts))
        checks["reposition_motion_clear_of_pile"] = bool(np.all(low_fraction <= .25))
        quality.append(min(1., .25 / max(.25, float(np.max(low_fraction)))))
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
                    completed_repositions=o.completed_lifts.tolist(),
                    cleared_replants=o.cleared_replants.tolist(),
                    unfinished_lifts=o.lift_active.tolist(),
                    replant_expected=(None if o.replant_expected is None else o.replant_expected.tolist()),
                    premature_replant_transfer=bool(o.premature_replant_transfer),
                    corner_events=o.corner_events, side_events=o.side_events,
                    rear_events=o.rear_events, height_events=o.height_events,
                    measurement_interval_ms=body.model.opt.timestep * 1000),
                  hardware_status="unverified")
    return result


def reset_measurements(body, record=False):
    """Begin another observation without changing physical state or anchors."""
    if not hasattr(body, "d"):
        raise ValueError("A persistent trial requires an initialized body")
    body.origin = body.d.qpos[:3].copy()
    body.last_yaw = body.yaw()
    body.heading = 0.
    body.max_tilt = math.degrees(math.acos(float(np.clip(body.d.xmat[1, 8], -1, 1))))
    body.trace = [] if record else None
    body.feet = FootClearance([leg["id"] for leg in body.robot["legs"]], body.scene)
    body.time = 0.
    # Keep failed, qpos/qvel/ctrl, contact state, snag and CarpetContact intact.
    # Counter deltas can start afresh without discarding the retained anchors.
    body.carpet.engagements[:] = [0] * len(body.carpet.engagements)
    body.carpet.releases[:] = [0] * len(body.carpet.releases)


def trial(body, name, params=None, record=False, program_override=None,
          reset=True, start_angles=None):
    candidate = program(body.robot, name, params) if program_override is None else program_override
    if name not in NAMES:
        raise ValueError("Calibration zero is a supported-leg reference, not a carpet gesture")
    if reset:
        if start_angles is not None and list(start_angles) != list(STAND):
            raise ValueError("A non-standing start requires preserved physical state")
        body.reset(record)
        start_angles = np.rint(STAND).astype(int).tolist()
    else:
        if start_angles is None:
            raise ValueError("Persistent playback requires the previous final GPIO target")
        reset_measurements(body, record)
    sampled = sample_program(candidate, repeat=False, tick_ms=10, start_angles=start_angles)
    observation = Observation(body)
    commands = np.asarray(sampled["targets_deg"], dtype=float)
    joints = (commands - PLANT)[:, body.channels] * body.sign
    intent, endpoints = release_plan(joints)
    if name == "stand":
        # The first interpolation approaches neutral from the previous pose.
        # Its initially folded knees are not newly requested foot releases.
        begin = int(np.searchsorted(sampled["times_ms"], candidate["frames"][0][8]))
        intent[:], endpoints[:] = False, np.nan
        intent[begin:], endpoints[begin:] = release_plan(joints[begin:], constant_hip_lifts=True)
        observation.replant_expected = np.any(intent, axis=0)
    for i, row in enumerate(commands[:-1]):
        if body.failed:
            break
        q = joints[i]
        observation.command(q, intent[i], endpoints[i])
        dt = (sampled["times_ms"][i + 1] - sampled["times_ms"][i]) / 1000
        body.tick(q, observation, dt=dt)
    final_target = (commands[-1] - PLANT)[body.channels] * body.sign
    observation.command(final_target, np.zeros(4, dtype=bool), np.full(4, np.nan))
    for _ in range(25):
        if body.failed:
            break
        body.tick(final_target, observation)
    if not np.all(np.isfinite(observation.minimum)):
        observation.observe(body)
    result = evaluate(body, name, observation, final_target)
    result.update(starting_state="stand" if reset else "preserved_physical_state",
                  starting_target_deg=list(start_angles))
    return result


def assess_stand(body, params=None, record=False, program_override=None,
                 start_programs=None, start_names=("lie", "sleep")):
    """Stand training includes actual supported pose-to-stand transitions."""
    candidate = program(body.robot, "stand", params) if program_override is None else program_override
    result = trial(body, "stand", record=record, program_override=candidate)
    transitions = []
    for source_name in start_names:
        if source_name not in ("lie", "sleep", "dance2", "dance3"):
            raise ValueError("Undeclared stand transition source")
        if start_programs is not None and source_name in start_programs:
            source = start_programs[source_name]
            provenance = "selected_bank_program"
        elif source_name in POSES:
            source = reference_program(source_name)
            provenance = "compiled_factory_pose_reference"
        else:
            source = program(body.robot, source_name)
            provenance = "designed_initial_pose_reference"
        prepared = trial(body, source_name, program_override=source)
        before = prepared["named_evidence"]
        stable_start = (not prepared["failed"] and before["final_contact_count"] >= 3
                        and before["final_speed"] < .1 and before["final_joint_error_deg"] <= 10)
        row = trial(body, "stand", record=record, program_override=candidate,
                    reset=False, start_angles=source["frames"][-1][:8])
        row.update(from_action=source_name, start_program_provenance=provenance,
                   preparation={"stable_terminal_pose": bool(stable_start),
                                "source_action_passed": prepared["passed"],
                                "source_failed": prepared["failed"],
                                "final_joint_error_deg": before["final_joint_error_deg"]})
        row["passed"] = bool(row["passed"] and stable_start)
        if not stable_start:
            row["score"] = -500.
        transitions.append(row)
    result["transitions"] = transitions
    result["transition_scope"] = list(start_names)
    result["passed"] = bool(result["passed"] and all(r["passed"] for r in transitions))
    result["score"] = min([result["score"]] + [r["score"] for r in transitions])
    result["named_checks"]["declared_start_transitions"] = all(r["passed"] for r in transitions)
    return result


def evaluate_program(robot, suite, name, candidate, start_programs=None):
    results = {key: [] for key in ("cases", "fine_cases", "training_cases", "training_fine_cases")}
    for group, result_key, label, substeps in (
            ("holdout", "cases", "verification", 10),
            ("holdout", "fine_cases", "verification", 20),
            ("train", "training_cases", "training", 10),
            ("train", "training_fine_cases", "training", 20)):
        for case in suite.get(group, []):
            scene = {"qualification": suite.get("qualification", {}),
                     **suite["terrains"][case["terrain"]], **case}
            body = Body(robot, scene, substeps)
            if name == "stand":
                row = assess_stand(body, program_override=candidate, start_programs=start_programs,
                                   start_names=("lie", "sleep", "dance2", "dance3"))
            else:
                row = trial(body, name, program_override=candidate)
            row.update(integration_ms=body.model.opt.timestep * 1000, servo_tick_ms=10, group=label)
            results[result_key].append(row)
    return dict(passed=bool(results["cases"]) and all(r["passed"] for rows in results.values() for r in rows),
                **results, evaluation_scope="training_and_verification", cycles=1,
                frame_ms=candidate.get("frame_ms", 20),
                starting_scope="stand plus declared pose transitions" if name == "stand" else "stand",
                assumptions=suite.get("assumptions", "Unmeasured geometry/contact/actuator priors"),
                hardware_status="unverified")
