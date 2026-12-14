"""Range-only local occupancy grid and goal-directed detours in physical test rooms."""

import heapq
import math
from pathlib import Path
import tempfile
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from maneuvers import Body, LEGACY_WALK, gait, initial, unload
from physics import vec
from recovery import motion_alarm, Snag

CELL = 0.025
ANGLES = np.deg2rad(np.linspace(-19.7, 19.7, 8))
GROUP = np.array([0, 0, 0, 1, 0, 0], dtype=np.uint8)


def basis(yaw):
    c, s = math.cos(yaw), math.sin(yaw)
    return np.array([[c, -s], [s, c]])


class TestRoom(Body):
    """The fixture knows the geometry. Only simulated observations leave the fixture."""

    def __init__(self, robot, terrain, env, room):
        super().__init__(robot, terrain)
        # Round-trip the unmodified v1 model so old checkpoints remain replayable.
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "model.xml")
            mj.mj_saveLastXML(path, self.model)
            root = ET.parse(path).getroot()
        x, y, x1, y1 = env["bounds"]
        walls = [
            [x - 0.03, y, x, y1],
            [x1, y, x1 + 0.03, y1],
            [x, y - 0.03, x1, y],
            [x, y1, x1, y1 + 0.03],
        ]
        for i, (a, b, c, d) in enumerate(walls + room["boxes"]):
            ET.SubElement(
                root.find("worldbody"),
                "geom",
                name="obstacle" + str(i),
                type="box",
                group="3",
                contype="1",
                conaffinity="2",
                pos=vec([(a + c) / 2, (b + d) / 2, 0.16]),
                size=vec([(c - a) / 2, (d - b) / 2, 0.16]),
            )
        self.model = m = mj.MjModel.from_xml_string(
            ET.tostring(root, encoding="unicode")
        )
        self.toes = [m.geom(leg["id"] + "T").id for leg in robot["legs"]]
        self.shell = m.geom("shell").id
        self.noise = env["noise_mm"] * 0.001
        self.dropout = env["dropout"]
        self.reset()
        if "snag" in room:
            self.snag = Snag(self, room["snag"], room.get("release_mm", 31))

    def tick(self, q, fine=None):
        super().tick(q, fine)
        if np.any(self.model.geom_group[self.d.contact.geom] == 3):
            self.obstacle_hit = self.failed = True

    def observe(self, rng):
        d = self.d
        R = d.xmat[1].reshape(3, 3)
        origin = d.qpos[:3] + R @ np.array([0.046, 0, 0.032])
        ranges = np.full((8, 8), np.nan)
        for i, el in enumerate(ANGLES):
            for j, az in enumerate(ANGLES):
                direction = R @ np.array(
                    [
                        math.cos(el) * math.cos(az),
                        math.cos(el) * math.sin(az),
                        math.sin(el),
                    ]
                )
                t = mj.mj_ray(self.model, d, origin, direction, GROUP, True, -1, None)
                if (
                    0.025 < t < 4
                    and origin[2] + direction[2] * t > 0.005
                    and rng.random() >= self.dropout
                ):
                    ranges[i, j] = (t + rng.normal(0, self.noise)) * math.cos(el)
        # Horizontal projection using valid bins only. A missing column stays unknown.
        columns = [
            np.nanmedian(col) if np.isfinite(col).any() else np.nan for col in ranges.T
        ]
        return self.yaw() + rng.normal(0, 0.006), np.array(columns)


class Grid:
    def __init__(self):
        self.votes = {}
        self.occupied = set()

    def cell(self, xy):
        return tuple(int(round(x / CELL)) for x in xy)

    def scan(self, pos, yaw, columns):
        sensor = pos + basis(yaw)[:, 0] * 0.046
        free = set()
        hits = set()
        for angle, distance in zip(ANGLES, columns):
            if not np.isfinite(distance):
                continue
            v = basis(yaw + angle)[:, 0]
            hits.add(self.cell(sensor + v * distance))
            free.update(
                self.cell(pt)
                for pt in sensor + np.arange(0.0, distance - 0.035, 0.018)[:, None] * v
            )
        for c in free - hits:
            self.votes[c] = max(-3, self.votes.get(c, 0) - 1)
            if self.votes[c] <= 0:
                self.occupied.discard(c)
        for c in hits:
            self.votes[c] = min(6, max(0, self.votes.get(c, 0)) + 3)
            self.occupied.add(c)

    def plan(self, pos, goal):
        # Inflate observed returns by the swept body radius plus registration error.
        start = self.cell(pos)
        end = self.cell(goal)
        blocked = set()
        pad = [
            (dx, dy)
            for dx in range(-10, 11)
            for dy in range(-10, 11)
            if dx * dx + dy * dy <= 100
        ]
        for x, y in self.occupied:
            blocked.update((x + i, y + j) for i, j in pad)
        frontier = [(0, 0, start)]
        cost = {start: 0}
        prev = {start: None}
        directions = [
            (1, 0),
            (0, 1),
            (0, -1),
            (-1, 0),
            (1, 1),
            (1, -1),
            (-1, 1),
            (-1, -1),
        ]
        while frontier and len(cost) < 14000:
            _, g, u = heapq.heappop(frontier)
            if g != cost[u]:
                continue
            if u == end:
                path = []
                while u is not None:
                    path.append(u)
                    u = prev[u]
                return np.array(path[::-1]) * CELL
            x, y = u
            for i, j in directions:
                nxt = (x + i, y + j)
                if nxt in blocked or (
                    i and j and ((x + i, y) in blocked or (x, y + j) in blocked)
                ):
                    continue
                unknown = 1.16 if nxt not in self.votes else 1.0
                new = g + math.hypot(i, j) * unknown
                if new < cost.get(nxt, math.inf):
                    cost[nxt] = new
                    prev[nxt] = u
                    heapq.heappush(frontier, (new + math.dist(nxt, end), new, nxt))
        return np.empty((0, 2))


def choose(path, pos, yaw):
    # Turn into unseen routes to put them in the front sensor's field of view.
    delta = path[min(len(path) - 1, 4)] - pos
    error = math.remainder(math.atan2(delta[1], delta[0]) - yaw, math.tau)
    if abs(error) > math.radians(21):
        return "ccw" if error > 0 else "cw"
    return "forward"


def navigate(robot, env, room, champions, seed=51, avoid=True, terrain=None):
    surface = terrain or dict(id="rug", friction=1.1, contact_ms=13)
    body = TestRoom(robot, surface, env, room)
    rng = np.random.default_rng(seed)
    # Predict action displacement from an independent calibration simulation.
    nominal = Body(robot, dict(id="reference", friction=1.1, contact_ms=13))
    motions = {k: gait(k, champions["turn"]["params"], 1) for k in ("ccw", "cw")}
    # Freeze the motion plant for this planner regression. New search bounds
    # must not silently replace its original calibrated forward control.
    motions["forward"] = gait("forward", initial(LEGACY_WALK), 2)
    prior = {}
    for k, cmd in motions.items():
        nominal.reset().execute(cmd)
        prior[k] = (nominal.d.qpos[:2] - nominal.origin[:2]).copy()
    pos = np.zeros(2)
    goal = np.array(env["goal"])
    grid = Grid()
    steps = []
    interventions = 0
    scans = 0
    yaw, ray = body.observe(rng)
    for _ in range(65):
        grid.scan(pos, yaw, ray)
        scans += 1
        path = grid.plan(pos, goal) if avoid else np.array([pos, goal])
        if np.linalg.norm(pos - goal) < 0.092 or len(path) < 2:
            break
        mode = choose(path, pos, yaw)
        if mode == "forward" and not np.any(np.isfinite(ray)):
            break
        before = yaw
        old = ray
        body.execute(motions[mode])
        yaw, ray = body.observe(rng)
        # Dead reckoning has no access to the current coordinates of the base.
        delta = basis(before) @ prior[mode]
        if mode == "forward":
            # Median range change corrects forward motion on persistent surfaces.
            diff = (old - ray) * np.cos(ANGLES)
            usable = diff[np.isfinite(diff) & (abs(diff) < 0.15)]
            if len(usable) >= 4:
                delta += basis(before)[:, 0] * np.clip(
                    0.15 * (np.median(usable) - prior[mode][0]), -0.012, 0.012
                )
                # Rank inconsistent progress separately from missing evidence.
                alarm = motion_alarm(
                    (before, 0.0), (yaw, -1000 * float(np.median(usable))), 70
                )
            else:
                alarm = motion_alarm((before, None), (yaw, None), 70)
            if alarm in ("yaw", "shortfall") and not body.failed:
                if interventions >= 2:
                    break
                interventions += 1
                # A trapped foot can pivot the body. Discount the expected stride.
                delta *= 0.25
                body.execute(unload())
                yaw, ray = body.observe(rng)
                mode = "unload"
        pos += delta
        steps.append(
            dict(
                action=mode,
                estimate=pos.tolist(),
                actual=body.d.qpos[:2].tolist(),
                yaw=yaw,
            )
        )
        if body.failed:
            break
    # Truth coordinates are used only for evaluation and diagnostics.
    error = float(np.linalg.norm(body.d.qpos[:2] - goal))
    return dict(
        controller_reference="legacy-six-parameter-held-samples; navigation fixture only",
        room=room["id"],
        terrain=surface["id"],
        interventions=interventions,
        hit=body.obstacle_hit,
        passed=bool(error < 0.16 and not body.failed),
        goal_error_mm=error * 1000,
        pose_error_mm=float(np.linalg.norm(body.d.qpos[:2] - pos) * 1000),
        scans=scans,
        steps=steps,
        occupied=sorted(grid.occupied),
        free=sorted(c for c, v in grid.votes.items() if v < 0),
        cell_m=CELL,
    )
