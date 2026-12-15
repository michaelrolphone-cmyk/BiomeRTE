"""Physical entrapment fixture, and a separate range/attitude recovery controller."""

import math
import numpy as np
import mujoco as mj

from maneuvers import Body, gait, unload, initial, LEGACY_WALK


class Snag:
    """Passive breakaway spring at one toe. Vertical extraction is unconstrained."""

    def __init__(self, body, leg, release_mm=31):
        self.id = body.toes[leg]
        self.xy = body.d.geom_xpos[self.id, :2].copy()
        self.threshold = release_mm / 1000 + body.model.geom_size[self.id, 0]
        self.jac = np.zeros((3, body.model.nv))
        self.released = False
        self.peak = 0.0

    def apply(self, body):
        m, d = body.model, body.d
        d.qfrc_applied[:] = 0
        if self.released:
            return
        toe = d.geom_xpos[self.id]
        self.peak = max(
            self.peak, float(toe[2] * 1000) - m.geom_size[self.id, 0] * 1000
        )
        if toe[2] >= self.threshold:
            self.released = True
            return
        mj.mj_jacGeom(m, d, self.jac, None, self.id)
        planar = self.jac[:2]
        force = 550 * (self.xy - toe[:2]) - 2.5 * planar @ d.qvel
        d.qfrc_applied[:] = planar.T @ (force / max(1, np.linalg.norm(force) / 3.5))


def motion_alarm(before, after, expected_mm):
    # BNO yaw and plane range are observations. They cannot identify a specific toe.
    d = abs(math.remainder(after[0] - before[0], math.tau))
    if d > math.radians(14):
        return "yaw"
    if before[1] is None or after[1] is None:
        return "unknown"
    if before[1] - after[1] < expected_mm * 0.53:
        return "shortfall"
    return "clear"


def plane_reading(body, rng):
    # Front wall is perpendicular to the initial heading in this fixture.
    yaw = body.yaw() + rng.normal(0, 0.004)
    if abs(yaw) > math.radians(45):
        return (yaw, None)
    distance = (1300 - 1000 * body.d.qpos[0]) / math.cos(body.yaw()) + rng.normal(0, 3)
    return yaw, distance * math.cos(yaw)


def recovery_trial(body, leg, adaptive, release_mm=31, record=False, seed=15):
    body.reset(record)
    rng = np.random.default_rng(seed)
    snag = None if leg is None else Snag(body, leg, release_mm)
    body.snag = snag
    start = plane_reading(body, rng)
    # Retain the original entrapment/release control for this isolated fixture.
    # A changing training search space must not rewrite the negative baseline.
    commands = gait("forward", initial(LEGACY_WALK), 2)
    body.execute(commands)
    first = plane_reading(body, rng)
    alarm = motion_alarm(start, first, 60)
    first_mm = body.result()["x_mm"]
    recover = adaptive and alarm in ("shortfall", "yaw") and not body.failed
    if recover:
        body.execute(unload())
    else:
        body.execute(np.tile(body.stand, (86, 1)))
    before = plane_reading(body, rng)
    x = body.result()["x_mm"]
    body.execute(commands)
    status = motion_alarm(before, plane_reading(body, rng), 60)
    row = body.result()
    row.update(
        controller_reference="legacy-six-parameter-held-samples; recovery fixture only",
        leg=None if leg is None else body.robot["legs"][leg]["id"],
        alarm=alarm,
        attempted=recover,
        first_mm=first_mm,
        retry_mm=row["x_mm"] - x,
        released=bool(snag and snag.released),
        peak_mm=snag.peak if snag else 0,
        retry=status,
    )
    row["recovered"] = bool(
        recover
        and row["released"]
        and status == "clear"
        and row["retry_mm"] >= 30
        and not body.failed
    )
    return row
