"""Measure achieved foot release independently of chassis travel or servo targets.

Targets identify a requested swing; world-space toe motion and contact determine
whether it succeeded. Thresholds are declared experimental requirements, not
measurements of the owner's carpet. A brief high point is insufficient.
"""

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
    """Score every complete requested swing on every leg, without averaging away a bad leg."""

    def __init__(self, names, scene):
        self.names = list(names)
        self.requirements = {**DEFAULT_REQUIREMENTS, **scene.get("qualification", {})}
        self.gap_mm = scene.get("pile_mm", 0.0) + self.requirements["margin_mm"]
        self.events = [[] for _ in names]
        self.current = [None for _ in names]
        self.time = 0.0

    def observe(self, lift_deg, hip_deg, gap_mm, contact, dt):
        self.time += dt
        for i, (lift, hip, gap, touching) in enumerate(zip(lift_deg, hip_deg, gap_mm, contact)):
            active = lift > 2.0
            event = self.current[i]
            if active and event is None:
                event = self.current[i] = dict(
                    start_s=self.time - dt, peak_mm=float(gap), clear_run_ms=0.0,
                    longest_clear_ms=0.0, hip_motion_deg=0.0,
                    low_clearance_motion_deg=0.0, last_hip=float(hip), duration_ms=0.0,
                    first_hip=float(hip),
                )
            if event is None:
                continue
            if active:
                motion = abs(float(hip) - event["last_hip"])
                event["last_hip"] = float(hip)
                event["duration_ms"] += 1000 * dt
                event["hip_motion_deg"] += motion
                event["peak_mm"] = max(event["peak_mm"], float(gap))
                clear = not touching and gap >= self.gap_mm
                event["clear_run_ms"] = event["clear_run_ms"] + 1000 * dt if clear else 0.0
                event["longest_clear_ms"] = max(event["longest_clear_ms"], event["clear_run_ms"])
                if not clear:
                    event["low_clearance_motion_deg"] += motion
            else:
                self.events[i].append(event)
                self.current[i] = None

    def result(self):
        r = self.requirements
        legs = []
        for i, (name, complete) in enumerate(zip(self.names, self.events)):
            events = [(event, False) for event in complete]
            if self.current[i] is not None:
                events.append((self.current[i], True))
            swings = []
            for e, partial in events:
                motion = e["hip_motion_deg"]
                advance = abs(e["last_hip"] - e["first_hip"])
                fraction = e["low_clearance_motion_deg"] / motion if motion > 1e-9 else 1.0
                passed = (
                    e["peak_mm"] >= self.gap_mm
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
                swings.append({
                    "peak_mm": round(e["peak_mm"], 4),
                    "clear_ms": round(e["longest_clear_ms"], 4),
                    "hip_motion_deg": round(motion, 4),
                    "achieved_advance_deg": round(advance, 4),
                    "low_clearance_motion_fraction": round(fraction, 6),
                    "passed": bool(passed), "quality": float(quality),
                    "partial": partial,
                    "coverage": "observed portion only" if partial else "complete requested swing",
                    "exclusion": "stopped before measurable advance" if partial and motion < 1 else None,
                })
            enough = len(complete) >= r["min_swings"]
            considered = [s for s in swings if not s["exclusion"]]
            legs.append({
                "leg": name, "swings": swings, "completed_swings": len(complete),
                "passed": bool(enough and all(s["passed"] for s in considered)),
                "quality": min(1, len(complete) / r["min_swings"]) * min(
                    (s["quality"] for s in considered), default=0.0),
                "unfinished_swing": self.current[i] is not None,
            })
        return {
            "required_gap_mm": self.gap_mm, "requirements": r, "legs": legs,
            "passed": all(leg["passed"] for leg in legs),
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
