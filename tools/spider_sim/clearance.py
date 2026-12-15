"""Measure achieved foot release independently of chassis travel or servo targets.

Targets identify a requested swing; world-space toe motion and contact determine
whether it succeeded. Thresholds are declared experimental requirements, not
measurements of the owner's carpet. A brief high point is insufficient.
"""

from collections import deque

import numpy as np


DEFAULT_REQUIREMENTS = {
    "margin_mm": 3.0,
    "min_clear_ms": 100.0,
    "min_swings": 2,
    "max_low_clearance_motion_fraction": 0.25,
    "min_advance_deg": 8.0,
}


def ground_height_mm(xy, scene):
    """Top of the actual plane/seam geometry below each toe (excluding pile)."""
    xy = np.asarray(xy)
    height = np.zeros(len(xy))
    radius = scene.get("ridge_mm", 0.0)
    if radius:
        # The same 15 transverse capsules as physics.build; capsule end caps
        # matter too, so distance is to each finite segment, not an infinite line.
        for i in range(1, 16):
            dx = xy[:, 0] * 1000 - i * 95
            dy = np.maximum(np.abs(xy[:, 1]) * 1000 - 1000, 0)
            height = np.maximum(height, np.sqrt(np.maximum(0, radius**2 - dx**2 - dy**2)))
    return height


class FootClearance:
    """Observe each swing through physical replant and completion of hip advance.

    Lowering the knee target does not end a swing. A planted foot must also
    settle at its commanded hip endpoint, or start a confirmed reverse stance
    stroke. Reverse-stroke samples are buffered so normal planted propulsion
    is not charged to the preceding free-foot repositioning.
    """

    GOAL_TOLERANCE_DEG = 1.0
    GOAL_CONFIRM_MS = 100.0
    GOAL_MOTION_SPAN_DEG = 0.5
    REVERSE_CONFIRM_MS = 20.0
    REVERSE_DISTANCE_DEG = 0.25
    REVERSE_TARGET_DEG = 0.5

    def __init__(self, names, scene):
        self.names = list(names)
        self.requirements = {**DEFAULT_REQUIREMENTS, **scene.get("qualification", {})}
        self.gap_mm = scene.get("pile_mm", 0.0) + self.requirements["margin_mm"]
        self.events = [[] for _ in names]
        self.current = [None for _ in names]
        self.requested_active = [False] * len(self.names)
        self.time = 0.0

    def _accumulate(self, event, hip, gap, touching, dt):
        motion = abs(hip - event["last_hip"])
        event["last_hip"] = hip
        event["duration_ms"] += 1000 * dt
        event["hip_motion_deg"] += motion
        event["peak_mm"] = max(event["peak_mm"], gap)
        clear = not touching and gap >= self.gap_mm
        event["clear_run_ms"] = event["clear_run_ms"] + 1000 * dt if clear else 0.0
        event["longest_clear_ms"] = max(event["longest_clear_ms"], event["clear_run_ms"])
        if not clear:
            event["low_clearance_motion_deg"] += motion
        if event["requested_end_s"] is not None:
            event["post_lower_motion_deg"] += motion
        if event["replant_contact_s"] is not None:
            event["post_contact_motion_deg"] += motion

    def _flush_reverse(self, event):
        for sample in event["reverse_buffer"]:
            self._accumulate(event, *sample)
        event["reverse_buffer"] = []

    def _observe_goal(self, event, hip, goal, dt):
        # Convergence can occur during the raised plateau or lowering. Waiting
        # for another stationary interval after touchdown would misclassify a
        # completed foot's subsequent body-support transfer as swing drag.
        if goal != event["goal_reference"] or abs(hip - goal) > self.GOAL_TOLERANCE_DEG:
            event["goal_window"].clear()
            event["goal_window_ms"] = 0.0
            event["goal_reference"] = goal
        if abs(hip - goal) <= self.GOAL_TOLERANCE_DEG:
            window = event["goal_window"]
            window.append((hip, 1000 * dt))
            event["goal_window_ms"] += 1000 * dt
            while window and event["goal_window_ms"] - window[0][1] >= self.GOAL_CONFIRM_MS:
                event["goal_window_ms"] -= window.popleft()[1]
            if (event["goal_window_ms"] + 1e-8 >= self.GOAL_CONFIRM_MS
                    and max(sample[0] for sample in window) - min(sample[0] for sample in window)
                    <= self.GOAL_MOTION_SPAN_DEG):
                event["proven_goal"] = goal
                event["goal_proven_s"] = self.time

    def observe(self, lift_deg, hip_deg, gap_mm, contact, dt, *, hip_goal_deg):
        """Hip goals and achieved hips share physical coordinates, including trim."""
        self.time += dt
        for i, (lift, hip, gap, touching, goal) in enumerate(
                zip(lift_deg, hip_deg, gap_mm, contact, hip_goal_deg)):
            hip, gap, goal = float(hip), float(gap), float(goal)
            active = lift > 2.0
            event = self.current[i]
            if event is not None and active and not self.requested_active[i]:
                # A new command cannot hide the previous foot's failed replant
                # by merging two requested swings into one long clear interval.
                self._flush_reverse(event)
                self._accumulate(event, hip, gap, touching, dt)
                event["closure"] = "interrupted by next requested swing"
                self.events[i].append(event)
                self.current[i] = event = None
            self.requested_active[i] = active
            if active and event is None:
                event = self.current[i] = dict(
                    start_s=self.time - dt, peak_mm=float(gap), clear_run_ms=0.0,
                    longest_clear_ms=0.0, hip_motion_deg=0.0,
                    low_clearance_motion_deg=0.0, last_hip=hip, duration_ms=0.0,
                    first_hip=hip, first_goal=goal, last_goal=goal, last_seen_hip=hip,
                    requested_end_s=None, endpoint_goal=None, advance_sign=0.0,
                    replant_contact_s=None, reverse_buffer=[],
                    goal_reference=goal, goal_window=deque(), goal_window_ms=0.0,
                    proven_goal=None, goal_proven_s=None,
                    post_lower_motion_deg=0.0, post_contact_motion_deg=0.0,
                    closure=None,
                )
            if event is None:
                continue
            if active:
                event["last_goal"] = goal
            elif event["requested_end_s"] is None:
                event["requested_end_s"] = self.time - dt
                event["endpoint_goal"] = event["last_goal"]
                event["advance_sign"] = float(np.sign(event["last_goal"] - event["first_goal"]))

            delta = hip - event["last_seen_hip"]
            event["last_seen_hip"] = hip
            self._observe_goal(event, hip, goal, dt)
            had_contact = event["replant_contact_s"] is not None
            if not active and touching and not had_contact:
                event["replant_contact_s"] = self.time

            sign = event["advance_sign"]
            reverse = (
                not active and touching and had_contact and sign != 0
                and sign * (goal - event["endpoint_goal"]) <= -self.REVERSE_TARGET_DEG
                and sign * delta <= 1e-4
                and (bool(event["reverse_buffer"]) or sign * delta < -1e-4)
            )
            if reverse:
                event["reverse_buffer"].append((hip, gap, touching, dt))
                reverse_ms = 1000 * sum(sample[3] for sample in event["reverse_buffer"])
                reverse_distance = -sign * (hip - event["last_hip"])
                if (reverse_ms + 1e-8 >= self.REVERSE_CONFIRM_MS
                        and reverse_distance >= self.REVERSE_DISTANCE_DEG):
                    # The buffer belongs to planted stance, not free advance.
                    event["closure"] = "contact and confirmed stance reversal"
                    self.events[i].append(event)
                    self.current[i] = None
                    continue
            else:
                self._flush_reverse(event)
                # This includes the first real contact sample and any continued
                # forward hip motion after the target has already lowered.
                self._accumulate(event, hip, gap, touching, dt)

            converged = (
                not active and touching
                and event["proven_goal"] is not None
                and abs(event["proven_goal"] - event["endpoint_goal"]) <= self.GOAL_TOLERANCE_DEG
                # A historical visit to the endpoint is insufficient if the
                # joint has since wandered away from both it and its goal.
                and min(abs(hip - goal), abs(hip - event["endpoint_goal"]))
                    <= self.GOAL_TOLERANCE_DEG
            )
            if converged:
                self._flush_reverse(event)
                event["closure"] = "contact and hip goal convergence"
                self.events[i].append(event)
                self.current[i] = None

    def result(self):
        r = self.requirements
        legs = []
        for i, (name, history) in enumerate(zip(self.names, self.events)):
            events = [(event, event["closure"] == "interrupted by next requested swing")
                      for event in history]
            if self.current[i] is not None:
                events.append((self.current[i], True))
            swings = []
            for e, partial in events:
                if partial and e["reverse_buffer"]:
                    e = e.copy()
                    # Unconfirmed reversal remains part of an unfinished swing.
                    self._flush_reverse(e)
                motion = e["hip_motion_deg"]
                advance = abs(e["last_hip"] - e["first_hip"])
                fraction = e["low_clearance_motion_deg"] / motion if motion > 1e-9 else 1.0
                passed = (
                    not partial
                    and e["peak_mm"] >= self.gap_mm
                    and e["longest_clear_ms"] + 1e-8 >= r["min_clear_ms"]
                    and advance >= r["min_advance_deg"]
                    and fraction <= r["max_low_clearance_motion_fraction"]
                )
                quality = min(
                    1.0, max(0.0, e["peak_mm"] / self.gap_mm),
                    e["longest_clear_ms"] / r["min_clear_ms"],
                    advance / r["min_advance_deg"],
                    max(0.0, 1 - fraction),
                )
                if e["closure"] == "interrupted by next requested swing":
                    quality = 0.0
                swings.append({
                    "peak_mm": round(e["peak_mm"], 4),
                    "clear_ms": round(e["longest_clear_ms"], 4),
                    "hip_motion_deg": round(motion, 4),
                    "achieved_advance_deg": round(advance, 4),
                    "low_clearance_motion_fraction": round(fraction, 6),
                    "passed": bool(passed), "quality": float(quality),
                    "partial": partial,
                    "coverage": "observed portion only" if partial else "complete requested swing",
                    "exclusion": ("stopped before measurable advance"
                                  if partial and motion < 1 and e["closure"] is None else None),
                    "closure": e["closure"],
                    "hip_goal_at_lowering_deg": e["endpoint_goal"],
                    "hip_goal_proven_s": e["goal_proven_s"],
                    "replant_contact_s": e["replant_contact_s"],
                    "post_lower_motion_deg": round(e["post_lower_motion_deg"], 4),
                    "post_contact_motion_deg": round(e["post_contact_motion_deg"], 4),
                })
            completed = sum(event["closure"] != "interrupted by next requested swing" for event in history)
            enough = completed >= r["min_swings"]
            considered = [s for s in swings if not s["exclusion"]]
            legs.append({
                "leg": name, "swings": swings, "completed_swings": completed,
                "passed": bool(enough and all(s["passed"] for s in considered)),
                "quality": min(1, completed / r["min_swings"]) * min(
                    (s["quality"] for s in considered), default=0.0),
                "unfinished_swing": self.current[i] is not None,
            })
        return {
            "required_gap_mm": self.gap_mm, "requirements": r, "legs": legs,
            "passed": all(leg["passed"] for leg in legs),
            "closure_measurement": {
                "hip_goal_tolerance_deg": self.GOAL_TOLERANCE_DEG,
                "goal_confirmation_ms": self.GOAL_CONFIRM_MS,
                "goal_motion_span_deg": self.GOAL_MOTION_SPAN_DEG,
                "stance_reversal_confirmation_ms": self.REVERSE_CONFIRM_MS,
                "stance_reversal_distance_deg": self.REVERSE_DISTANCE_DEG,
                "stance_reversal_target_deg": self.REVERSE_TARGET_DEG,
            },
            "quality": (0.5 * min((leg["quality"] for leg in legs), default=0.0)
                        + 0.5 * float(np.mean([leg["quality"] for leg in legs]))),
        }


class CarpetContact:
    """Bounded passive horizontal fiber hold below a declared release height.

Anchors form on entry into the pile at the current toe position and release on
vertical extraction. The spring never commands a motion and release discards
stored energy. This is an uncertainty fixture, not a fitted carpet material.
"""

    def __init__(self, arena):
        self.scene = arena.scene
        self.toes = arena.toes
        self.anchors = [None] * len(self.toes)
        self.jac = np.zeros((3, arena.model.nv))
        self.engagements = [0] * len(self.toes)
        self.releases = [0] * len(self.toes)

    def apply(self, model, data):
        import mujoco as mj
        pile = self.scene.get("pile_mm", 0.0)
        if pile <= 0:
            return
        pos = data.geom_xpos[self.toes]
        gap = pos[:, 2] * 1000 - model.geom_size[self.toes, 0] * 1000
        gap -= ground_height_mm(pos[:, :2], self.scene)
        release = pile + self.scene.get("fiber_release_margin_mm", 1.0)
        for i, geom in enumerate(self.toes):
            if gap[i] >= release:
                if self.anchors[i] is not None:
                    self.releases[i] += 1
                self.anchors[i] = None
                continue
            if self.anchors[i] is None:
                if gap[i] > pile:
                    continue
                self.anchors[i] = pos[i, :2].copy()
                self.engagements[i] += 1
            mj.mj_jacGeom(model, data, self.jac, None, geom)
            planar = self.jac[:2]
            spring = self.scene.get("fiber_stiffness_n_m", 180.0) * (self.anchors[i] - pos[i, :2])
            limit = self.scene.get("fiber_force_n", 1.2)
            # Separate passive components have a combined force bound. Spring
            # saturation is a conservative radial potential; damping opposes
            # toe velocity. Each gets a fixed share of the declared total cap.
            spring /= max(1.0, np.linalg.norm(spring) / (.8 * limit))
            damping = -self.scene.get("fiber_damping_n_s_m", 0.6) * (planar @ data.qvel)
            damping /= max(1.0, np.linalg.norm(damping) / (.2 * limit))
            data.qfrc_applied[:] += planar.T @ (spring + damping)
