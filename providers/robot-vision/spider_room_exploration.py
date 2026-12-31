"""Frontier exploration and LiDAR translation updates for the carpet-anchored spider."""
from collections import deque
from math import ceil, cos, hypot, radians, sin

import numpy as np
from scipy.spatial import cKDTree


# Planning envelope per finite gait. Actual gait displacement is estimated from ranges.
MAX_STEP = .24
ROBOT_RADIUS = .14  # covers the nominal 17 x 16 cm footprint
CELL = .16
VIEW_SPACING = .85
CARDINAL = ((1, 0), (-1, 0), (0, 1), (0, -1))


def translation_match(views, patches, start):
    """Register overlapping planes, keeping gravity and heading supplied by the BNO085.

    The frozen reference contains only already localized views. Floor patches and
    parallel walls cannot independently determine two horizontal coordinates.
    """
    if not patches or not views:
        return None
    target, normals = np.array(list(patches.values())).transpose(1, 0, 2)
    near = ((np.abs(normals[:, 2]) < .6)
            & (np.linalg.norm(target[:, :2] - start, axis=1) < 4.6))
    target, normals = target[near], normals[near]
    source, directions = [], []
    for view in views:
        keep = (np.linalg.norm(view.normals, axis=1) > .9) & (np.abs(view.normals[:, 2]) < .6)
        source.extend(view.relative[keep])
        directions.extend(view.normals[keep])
    if min(len(source), len(target)) < 10:
        return None
    source, directions = np.asarray(source), np.asarray(directions)
    # Repeated time samples of one patch do not make an independent constraint.
    _, unique = np.unique(np.floor(source / .055).astype(int), axis=0, return_index=True)
    source, directions = source[unique], directions[unique]
    if len(source) < 10:
        return None
    tree = cKDTree(target)

    def align(seed):
        xy = seed.copy()
        for _ in range(10):
            pts = source + [*xy, 0.]
            distance, ids = tree.query(pts, k=4, distance_upper_bound=.34)
            valid = ids < len(normals)
            idx = np.minimum(ids, len(normals)-1)
            valid &= np.abs(np.sum(normals[idx] * directions[:, None, :], axis=2)) > .92
            dist = np.where(valid, distance, np.inf)
            choice = np.argmin(dist, axis=1)
            rows = np.arange(len(pts))
            nearest = dist[rows, choice]
            order = np.argsort(nearest)
            order = order[np.isfinite(nearest[order])]
            ref = idx[order, choice[order]]
            _, use = np.unique(ref, return_index=True)
            row, ref = order[use], ref[use]
            if len(row) < 10:
                return None
            n = normals[ref]
            residual = np.sum(n * (pts[row]-target[ref]), axis=1)
            weight = np.sqrt(np.minimum(1., .025 / np.maximum(abs(residual), 1e-7)))
            step, _, rank, _ = np.linalg.lstsq(n[:, :2]*weight[:, None], -residual*weight, rcond=.08)
            if rank < 2 or np.linalg.norm(xy + step - start) > MAX_STEP + .025:
                return None
            xy += step
            if np.linalg.norm(step) < .0015:
                break
        else:
            return None
        inliers = abs(residual) <= .035
        if sum(inliers) < 10 or np.mean(inliers) < .65:
            return None
        singular = np.linalg.svd(n[inliers, :2], compute_uv=False)
        if singular[1] < max(1.4, .14 * singular[0]):
            return None
        err = float(np.sqrt(np.mean(residual[inliers]**2)))
        if err > .025 or np.linalg.norm(xy-start) > MAX_STEP:
            return None
        return xy, dict(inliers=int(sum(inliers)), rms_m=round(err, 4),
                        weakest_axis=float(singular[1]), observable_xy=2)

    # A second initialization can expose a competing fit on repetitive geometry.
    first = align(np.array(start, dtype=float))
    if first is None:
        return None
    offset = first[0] - start
    direction = offset / max(np.linalg.norm(offset), .01)
    for seed in (start - .07*direction, start + .08*np.array([-direction[1], direction[0]])):
        other = align(seed)
        if other and np.linalg.norm(other[0]-first[0]) > .04:
            return None
    return first


def cell(xy):
    return tuple(np.floor(np.asarray(xy)/CELL + .5).astype(int))


def center(c):
    return np.asarray(c, float)*CELL


def doorway_cells(patches):
    """Find walk-through gaps between tall, coplanar wall sections in the map.

    A candidate needs both low and high wall returns on both jambs. The inferred
    threshold bounds exploration only; its cells are never inserted as occupied rays.
    """
    if not patches:
        return set()
    xyz, normals = np.array(list(patches.values())).transpose(1, 0, 2)
    keep = (abs(normals[:, 2]) < .2) & (xyz[:, 2] > .16)
    walls = {}
    for p, n in zip(xyz[keep], normals[keep]):
        angle = int(np.rint(np.degrees(np.arctan2(n[1],n[0])) / 5)) % 36
        axis = np.array([cos(radians(angle*5)), sin(radians(angle*5))])
        lateral = np.array([-axis[1], axis[0]])
        key = angle, round(float(p[:2] @ axis)/CELL)
        bins = walls.setdefault(key, {})
        u = round(float(p[:2] @ lateral)/CELL)
        flag = 1 if p[2] < .60 else (2 if p[2] > .80 else 0)
        bins[u] = bins.get(u,0) | flag
    thresholds = set()
    for (angle, offset), bins in walls.items():
        occupied = sorted(bins)
        theta = radians(angle*5)
        n = np.array([cos(theta),sin(theta)])
        tangent = np.array([-n[1],n[0]])
        for a,b in zip(occupied,occupied[1:]):
            if not .60 <= (b-a)*CELL <= 1.30:
                continue
            # Evidence for extended wall on each side, not a gap in a sparse scan.
            flanks = ([bins.get(a-i,0) for i in range(4)], [bins.get(b+i,0) for i in range(4)])
            if all(all(side) and side.count(3)>=2 for side in flanks):
                for u in np.arange(a+.5, b, .45):
                    thresholds.add(cell((n*offset+tangent*u)*CELL))
    return thresholds


class RoomExplorer:
    def __init__(self, scope="room"):
        self.scope = scope
        self.open = {(0, 0)}
        self.obstacles = set()
        self.stations = []
        self.refused_edges = set()
        self.thresholds = set()
        self.last_plan = {}
        self.coverage = {}

    def observe(self, xy, view):
        ends = view.relative + [*xy, 0.]
        origin = np.array([*xy, view.height])
        # Only rays crossing the leg/body envelope give evidence for a walkable column.
        for p, normal in zip(ends, view.normals):
            distance = np.linalg.norm(p[:2]-xy)
            count = max(2, ceil(distance / (CELL*.48))+1)
            t = np.linspace(0., 1., count)[:, None]
            ray = origin + t*(p-origin)
            low = ray[(ray[:, 2] >= -.025) & (ray[:, 2] <= .20)]
            self.open.update(map(tuple, np.floor(low[:, :2]/CELL+.5).astype(int)))
            # A vertical surface above the footprint may overhang; close its
            # column conservatively. Range endpoints on the floor stay open.
            if (.035 < p[2] < .22 or (.035 < p[2] < .48 and np.linalg.norm(normal)>.9 and abs(normal[2])<.5)):
                self.obstacles.add(cell(p[:2]))

    def survey_viewpoint(self, xy, patches):
        self.stations.append(np.asarray(xy).copy())
        self.thresholds = doorway_cells(patches) & self.open if self.scope == "room" else set()

    def needs_panorama(self, xy):
        distance = min((np.linalg.norm(xy-p) for p in self.stations), default=np.inf)
        goal = self.last_plan.get("goal")
        at_frontier = goal is not None and np.linalg.norm(xy-center(goal)) < CELL
        return distance >= VIEW_SPACING*.78 or (at_frontier and distance > .55)

    def blocked_cells(self):
        radius = ROBOT_RADIUS + CELL*.5
        margin = ceil(radius/CELL)
        blocked = {(x+dx, y+dy) for x,y in self.obstacles
                   for dx in range(-margin,margin+1) for dy in range(-margin,margin+1)
                   if hypot(dx,dy)*CELL <= radius}
        return blocked | self.thresholds

    def reachable(self, start, safe):
        # Only previously observed free cells enter the path.
        parent = {start: None}
        depth = {start: 0}
        queue = deque([start])
        while queue:
            p = queue.popleft()
            for dx,dy in CARDINAL:
                q = p[0]+dx, p[1]+dy
                if q in safe and q not in parent and (p,q) not in self.refused_edges:
                    parent[q] = p
                    depth[q] = depth[p]+1
                    queue.append(q)
        return parent, depth

    @staticmethod
    def waypoint(parent, start, goal):
        route = [goal]
        while route[-1] != start:
            route.append(parent[route[-1]])
        route.reverse()
        waypoint = route[1]
        for q in route[2:]:
            if q[0] != start[0] and q[1] != start[1]:
                break
            waypoint = q
        return waypoint

    def route(self, xy, destination, saved_floor):
        start, goal = cell(xy), cell(destination)
        safe = saved_floor - self.blocked_cells()
        if goal not in safe:
            raise ValueError("destination is outside observed traversable floor")
        parent, _ = self.reachable(start, safe)
        if goal not in parent:
            raise ValueError("no remaining traversable route to destination")
        if start == goal:
            return np.asarray(destination)
        return center(self.waypoint(parent, start, goal))

    def plan(self, xy):
        start = cell(xy)
        blocked = self.blocked_cells()
        safe = self.open - blocked
        parent, depth = self.reachable(start, safe)
        frontiers, candidates = [], []
        observed = self.open | self.obstacles
        for p in parent:
            unknown = any((p[0]+dx,p[1]+dy) not in observed
                          and (p[0]+dx,p[1]+dy) not in blocked for dx,dy in CARDINAL)
            # Observe each accessible neighborhood from within range, including cells
            # already visible from far away. Prioritize frontiers revealed by occlusion.
            distance = min((np.linalg.norm(center(p)-v) for v in self.stations), default=100.)
            if unknown:
                frontiers.append(p)
            if p != start and (distance > VIEW_SPACING or (unknown and distance > .55)):
                candidates.append((p, unknown, distance))
        self.coverage = dict(reachable_cells=len(parent), frontier_cells=len(frontiers),
                             remaining_view_targets=len(candidates), surveyed_viewpoints=len(self.stations),
                             doorway_boundary_cells=len(self.thresholds))
        if not candidates:
            # A rejected approach is resolved if another clear route reaches the
            # same neighborhood. A refused crossing to unexplored floor stays open.
            reachable_without_crossing = set(parent)
            queue = deque(dst for src,dst in self.refused_edges if src in parent and dst in safe and dst not in parent)
            isolated = set(queue)
            while queue:
                x, y = queue.popleft()
                for dx,dy in CARDINAL:
                    q = x+dx, y+dy
                    if q in safe and q not in reachable_without_crossing and q not in isolated:
                        isolated.add(q)
                        queue.append(q)
            self.coverage["unresolved_approach_cells"] = len(isolated)
            self.last_plan = {}
            return None
        # Retain an active target until it is covered or movement reveals a blocked route.
        goal = self.last_plan.get("goal")
        if goal not in {p for p, _, _ in candidates}:
            goal = max(candidates, key=lambda v: (v[1], v[2]/(1+.10*depth[v[0]]), -depth[v[0]], v[0]))[0]
        waypoint = self.waypoint(parent, start, goal)
        self.last_plan = dict(goal=goal, waypoint=waypoint)
        return center(waypoint)

    @staticmethod
    def clearance(view, heading):
        """Fresh neutral frame: floor on both sides and clear full-width forward corridor."""
        along = np.array([cos(radians(heading)), sin(radians(heading))])
        left = np.array([-along[1], along[0]])
        pts = view.relative
        x, y, z = pts[:, :2] @ along, pts[:, :2] @ left, pts[:, 2]
        corridor = (x > .025) & (x < MAX_STEP+ROBOT_RADIUS+.055) & (abs(y) < ROBOT_RADIUS)
        if np.any(corridor & (((z > .035) & (z < .24)) | (z < -.035))):
            return False
        # Downward rows sample a strip of supporting floor across the route. A
        # drop or invalid beam is not a free-space observation.
        floor = (np.abs(z) < .028) & (x >= MAX_STEP) & (x < MAX_STEP+.48)
        return all(np.any(floor & (y*side > .035) & (y*side <= ROBOT_RADIUS)) for side in (-1,1))
