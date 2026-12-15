"""Metric, revisioned range submaps. Each ray stays in its keyframe's body frame."""
import json
import math
import sqlite3
import threading
from collections import Counter, OrderedDict, defaultdict
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from navigation_frames import rigid_transform


def transform_points(pose, points):
    pose = np.asarray(pose)
    return np.asarray(points).reshape(-1,3) @ pose[:3, :3].T + pose[:3, 3]


SURFACE_VOXEL_M = .04


def surface_voxels(frames, world_from_submap=None):
    """Keep one measured LiDAR endpoint per display voxel in the requested frame."""
    cells = {}
    for frame in frames:
        if not len(frame["ends"]) or frame.get("angular_status") == "awaiting_visual_orientation":
            continue
        pose = np.asarray(frame["pose"])
        if world_from_submap is not None:
            pose = world_from_submap @ pose
        points = transform_points(pose, frame["ends"])
        for key, xyz in zip(np.floor(points / SURFACE_VOXEL_M).astype(int), points):
            cells[tuple(key)] = xyz
    return cells.values()


def encoded(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False)


def fit_lidar_submap(source, target, *, holdout=False):
    """Match metric point neighbourhoods, then verify distinct planar rigid hypotheses."""
    a, b = np.asarray(source), np.asarray(target)
    if min(len(a), len(b)) < 24:
        return None
    # Keep one return per voxel so repeated scans cannot vote for a transform.
    a = a[np.unique(np.floor(a / .04), axis=0, return_index=True)[1]]
    b = b[np.unique(np.floor(b / .04), axis=0, return_index=True)[1]]
    if min(len(a), len(b)) < 24:
        return None
    a, b = a[::max(1, math.ceil(len(a) / 1200))], b[::max(1, math.ceil(len(b) / 1200))]
    da = cKDTree(a).query(a, k=9)[0][:, 1:]
    db = cKDTree(b).query(b, k=9)[0][:, 1:]
    diff, idx = cKDTree(db).query(da, k=2)
    inverse = cKDTree(da).query(db)[1]
    selected = np.flatnonzero((diff[:, 0] < .10) & (diff[:, 0] < .85 * diff[:, 1]) &
                              (inverse[idx[:, 0]] == np.arange(len(a))))
    if holdout:
        # Use the full local neighborhood to describe the shape around each beam.
        # These reserved beam centers never vote for the transform.
        withheld = np.random.default_rng(59371).permutation(len(a))[:len(a)//4]
        selected = selected[~np.isin(selected, withheld)]
    if len(selected) < 16:
        return None
    src, dst = a[selected], b[idx[selected, 0]]
    best = []
    rng = np.random.default_rng(7402)
    for _ in range(96):
        i, j = rng.choice(len(src), 2, replace=False)
        u, v = src[j, :2] - src[i, :2], dst[j, :2] - dst[i, :2]
        if min(np.linalg.norm(u), np.linalg.norm(v)) < .25:
            continue
        angle = np.arctan2(v[1], v[0]) - np.arctan2(u[1], u[0])
        pose = np.eye(4)
        c, s = np.cos(angle), np.sin(angle)
        pose[:2, :2] = [[c, -s], [s, c]]
        pose[:3, 3] = dst[i] - pose[:3, :3] @ src[i]
        distances = np.linalg.norm(transform_points(pose, src) - dst, axis=1)
        mask = distances <= .055
        if sum(mask) >= max(16, .60 * len(src)):
            best.append((int(sum(mask)), float(np.mean(distances[mask] ** 2)), pose, mask))
    if not best:
        return None
    count, mse, pose, mask = min(best, key=lambda p: (-p[0], p[1]))
    if np.linalg.svd(src[mask, :2] - src[mask, :2].mean(0), compute_uv=False)[1] < .35:
        return None
    if any(n >= .9 * count and np.max(np.abs(t - pose)) > .12 for n, _, t, _ in best):
        return None
    result = dict(T_world_submap=pose.tolist(), inliers=count, rms_m=math.sqrt(mse),
                  method="lidar_neighbourhood_rigid_fit", matches=len(src))
    if holdout:
        result["withheld_points"] = a[withheld]
    return result


def occupancy_from_frames(frames, resolution):
    """Integrate each original range observation in the requested metric frame."""
    counts = defaultdict(lambda: [0, 0, 0])
    for pose, frame in frames:
        # A keyframe contributes one hit/miss per cell regardless of beam density.
        hit, miss = set(), set()
        ends = transform_points(pose, frame["ends"])
        origins = transform_points(pose, frame["origins"])
        for start, end in zip(origins, ends):
            cell = tuple(np.floor(end / resolution).astype(int))
            hit.add(cell)
            steps = max(1, math.ceil(np.linalg.norm(end - start) / (.5 * resolution)))
            for point in start + np.arange(steps)[:, None] / steps * (end-start):
                miss.add(tuple(np.floor(point / resolution).astype(int)))
        # Sonar contributes endpoint evidence; a broad echo cone alone cannot certify clearance.
        sonar_clear = set()
        for ray in frame.get("sonar", ()):
            start, end = transform_points(pose, [ray["origin"], ray["end"]])
            steps = max(1, math.ceil(np.linalg.norm(end-start) / (.5*resolution)))
            hit.add(tuple(np.floor(end/resolution).astype(int)))
            for point in start + np.arange(steps)[:,None]/steps * (end-start):
                sonar_clear.add(tuple(np.floor(point/resolution).astype(int)))
        for cell in sonar_clear - hit - miss:
            counts[cell][1] += .25
        for cell in hit:
            counts[cell][0] += 1
        for cell in miss - hit:
            counts[cell][1] += 1
            counts[cell][2] += 1
    rows = []
    for index, (hits, misses, lidar_free) in sorted(counts.items()):
        log_odds = float(np.clip(hits * .95 - misses * .70, -8, 8))
        probability = 1 / (1 + math.exp(-log_odds))
        rows.append(dict(index=[int(v) for v in index], occupied_probability=round(probability, 4),
                         state="occupied" if probability >= .65 else "free" if probability <= .35 else "uncertain",
                         free_space_certified=probability < .15 and lidar_free >= 3,
                         hits=hits, misses=misses))
    return rows


class RangeWorld:
    def __init__(self, path, world_id, resolution=.10, *, read_only=False):
        if not isinstance(world_id, str) or not world_id or not .03 <= resolution <= .30:
            raise ValueError("invalid_range_world_configuration")
        self.world_id, self.resolution = world_id, resolution
        self.lock = threading.RLock()
        path = Path(path)
        if read_only:
            self.db = sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=5,
                                      check_same_thread=False,isolation_level=None)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            self.db = sqlite3.connect(path, timeout=5, check_same_thread=False, isolation_level=None)
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS range_meta(world TEXT PRIMARY KEY,resolution REAL,revision INTEGER);
                CREATE TABLE IF NOT EXISTS range_frames(world TEXT,robot TEXT,map TEXT,key INTEGER,rev INTEGER,data TEXT,
                    PRIMARY KEY(world,robot,map,key,rev));
                CREATE TABLE IF NOT EXISTS range_links(world TEXT,robot TEXT,map TEXT,rev INTEGER,data TEXT,
                    PRIMARY KEY(world,robot,map,rev));
                CREATE TABLE IF NOT EXISTS places(world TEXT,id TEXT,rev INTEGER,data TEXT,PRIMARY KEY(world,id));
                CREATE TABLE IF NOT EXISTS range_runs(world TEXT,robot TEXT,id TEXT,run TEXT,pending INTEGER DEFAULT 0,
                    PRIMARY KEY(world,robot,id));
            """)
            self.db.execute("INSERT OR IGNORE INTO range_meta VALUES(?,?,0)", (world_id, resolution))
        row = self.db.execute("SELECT resolution FROM range_meta WHERE world=?", (world_id,)).fetchone()
        if row is None or (not read_only and row[0] != resolution):
            self.db.close()
            raise ValueError("shared_world_resolution_mismatch")
        self.resolution = row[0]
        self._cached_grid = None
        self._cached_surfaces = None
        self._local_surfaces = OrderedDict()
        self._display_frames = OrderedDict()
        self._surface_lock = threading.RLock()

    @property
    def revision(self):
        with self.lock:
            return self.db.execute("SELECT revision FROM range_meta WHERE world=?", (self.world_id,)).fetchone()[0]

    def _write(self, operation):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                revision = self.revision + 1
                operation(revision)
                self.db.execute("UPDATE range_meta SET revision=? WHERE world=?", (revision, self.world_id))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            return revision

    def frames(self, revision, robot=None, map_id=None):
        args = [self.world_id, revision]
        query = "SELECT robot,map,key,data,MAX(rev) FROM range_frames WHERE world=? AND rev<=?"
        if robot is not None:
            query += " AND robot=? AND map=?"
            args.extend([robot, map_id])
        # Each (robot,map,key,rev) is unique. SQLite takes data from the row that supplies MAX(rev).
        query += " GROUP BY robot,map,key ORDER BY robot,map,key"
        with self.lock:
            return {(r, m, k): json.loads(d) for r, m, k, d, _ in self.db.execute(query, args)}

    def submaps(self, revision):
        with self.lock:
            return list(self.db.execute("SELECT robot,map,COUNT(DISTINCT key),MAX(rev) FROM range_frames "
                       "WHERE world=? AND rev<=? GROUP BY robot,map ORDER BY robot,map",(self.world_id,revision)))

    def _geometry_frames(self, robot, map_id, revision):
        """Read only changed frame versions, releasing the writer lock before decoding sensor history."""
        with self._surface_lock:
            with self.lock:
                versions = list(self.db.execute(
                    "SELECT key,MAX(rev) FROM range_frames WHERE world=? AND robot=? AND map=? AND rev<=? "
                    "GROUP BY key ORDER BY key", (self.world_id,robot,map_id,revision)))
            result = []
            for frame_key,frame_revision in versions:
                key = robot,map_id,frame_key,frame_revision
                if key not in self._display_frames:
                    with self.lock:
                        data, = self.db.execute(
                            "SELECT data FROM range_frames WHERE world=? AND robot=? AND map=? AND key=? AND rev=?",
                            (self.world_id,*key)).fetchone()
                    full = json.loads(data)
                    frame = {name:full[name] for name in ("pose","ends","origins","sonar","angular_status","observed_at",
                             "parked_view","archive_replay","projection","sensor","boot","capture_us",
                             "receiver_id","sequence","zones","capture_monotonic_us") if name in full}
                    frame["zone_counts"] = Counter(v["status"] for v in full.get("zone_selection",{}).values())
                    frame["camera_source"] = (full.get("camera_rotation") or {}).get("source")
                    self._display_frames[key] = frame
                    if len(self._display_frames) > 1024:
                        self._display_frames.popitem(last=False)
                self._display_frames.move_to_end(key)
                result.append(self._display_frames[key])
            return result

    def local_surface(self, robot, map_id, revision):
        """Return measured voxel endpoints in the chassis frame of this submap's origin."""
        with self._surface_lock:
            key = robot, map_id, revision
            if key not in self._local_surfaces:
                frames = self._geometry_frames(robot, map_id, revision)
                points = surface_voxels(frames)
                visual = sum(f["camera_source"] == "camera_pure_rotation" for f in frames)
                response = sum(f.get("angular_status") == "calibrated_head_response" for f in frames)
                withheld = sum(f.get("angular_status") == "awaiting_visual_orientation" for f in frames)
                gimbal = sum(bool(f.get("parked_view")) for f in frames)
                evidence = Counter()
                for frame in frames:
                    evidence.update(frame["zone_counts"])
                source = "range_pose"
                if gimbal:
                    source = ("camera_and_calibrated_response" if visual and response else
                              "camera_rotation" if visual else "calibrated_head_response" if response else
                              "awaiting_visual_orientation" if withheld else "commanded_gimbal")
                earlier = {f.get("archive_replay",{}).get("provisional_revision") for f in frames}
                provisional = earlier.pop() if len(earlier) == 1 else None
                captured_at = max((f.get("observed_at",0.) for f in frames),default=0.)
                supported = sum(bool(f.get("ends")) and f.get("angular_status") != "awaiting_visual_orientation" and
                    (bool(f["camera_source"]) or bool(f["zone_counts"]["consistent"])) for f in frames)
                for old in list(self._local_surfaces):
                    if old[:2] == key[:2]:
                        del self._local_surfaces[old]
                self._local_surfaces[key] = dict(provisional_revision=provisional,captured_at=captured_at,
                    supported_keyframe_count=supported,points=[point.round(4).tolist() for point in points],
                    visual_keyframe_count=visual, keyframe_count=len(frames), pose_source=source,
                    zone_evidence_counts=dict(evidence), response_keyframe_count=response, withheld_keyframe_count=withheld)
                if frames and frames[0].get("projection") and all(f.get("projection")==frames[0]["projection"] for f in frames):
                    self._local_surfaces[key]["projection"] = frames[0]["projection"]
                if len(self._local_surfaces) > 16:
                    self._local_surfaces.popitem(last=False)
            self._local_surfaces.move_to_end(key)
            return self._local_surfaces[key]

    def local_surface_points(self, robot, map_id, revision):
        return self.local_surface(robot,map_id,revision)["points"]

    def display_surfaces(self, revision, submaps):
        """Publish registered returns separately from navigation's hit/miss occupancy."""
        cached = self._cached_surfaces
        if cached and cached[0] == revision:
            return cached[1]
        placed = sorted((s for s in submaps if s["T_world_submap"] is not None),
                        key=lambda s: (-s["updated_revision"], s["robot_id"], s["map_id"]))
        remaining = 32000  # Bound the additional geometry in the live map packet.
        surfaces = []
        for index, submap in enumerate(placed):
            frames = self._geometry_frames(submap["robot_id"], submap["map_id"], revision)
            transform = np.asarray(submap["T_world_submap"])
            cells = list(surface_voxels(frames, transform))
            count = min(len(cells), remaining // (len(placed) - index))
            sample = [cells[i * len(cells) // count].round(4).tolist() for i in range(count)]
            remaining -= count
            surfaces.append(dict(robot_id=submap["robot_id"], map_id=submap["map_id"],
                                 voxel_count=len(cells), points=sample))
        recent = sorted(submaps, key=lambda s: -s["updated_revision"])[:8]
        local = []
        remaining = 25000
        for index,item in enumerate(recent):
            cloud = self.local_surface(item["robot_id"], item["map_id"], item["updated_revision"])
            points = cloud["points"]
            # Reserve short previews for older submaps, with room for all 169×64
            # returns of the newest stationary raster. Full archives remain paged.
            reserved = 2000 * (len(recent)-index-1)
            count = min(len(points),remaining-reserved)
            remaining -= count
            sample = [points[i * len(points) // count] for i in range(count)]
            local.append(dict(robot_id=item["robot_id"], map_id=item["map_id"], keyframe_count=item["keyframe_count"],
                              visual_keyframe_count=cloud["visual_keyframe_count"],pose_source=cloud["pose_source"],
                              zone_evidence_counts=cloud["zone_evidence_counts"],provisional_revision=cloud["provisional_revision"],
                              response_keyframe_count=cloud["response_keyframe_count"],
                              withheld_keyframe_count=cloud["withheld_keyframe_count"],
                              point_count=len(points), preview_point_count=count, preview_complete=count==len(points),
                              voxel_count=len(points), points=sample, resolution_m=SURFACE_VOXEL_M,
                              coordinate_frame="submap", coordinate_convention="x_forward_y_left_z_up", units="m",
                              captured_at=cloud["captured_at"],supported_keyframe_count=cloud["supported_keyframe_count"],
                              updated_revision=item["updated_revision"]))
            if cloud.get("projection"):
                local[-1]["projection"] = cloud["projection"]
        # Reprojection advances a revision but does not change when a scan was taken.
        # Favor a range acquisition supported across directions over a one-look diagnostic.
        preferred = {}
        for s in sorted(local,key=lambda s:(s["supported_keyframe_count"] >= 2,s["keyframe_count"] >= 2,
                                           s["captured_at"],s["updated_revision"])):
            if s["point_count"]:
                preferred[s["robot_id"]] = s["map_id"]
        result = dict(coordinate_frame="world", voxel_m=SURFACE_VOXEL_M, submaps=surfaces, local_submaps=local,
                      preferred_local_map_ids=preferred,preferred_local_map_id=preferred.get("rover"))
        self._cached_surfaces = (revision, result)
        return result


    def links(self, revision):
        with self.lock:
            return {(r, m): json.loads(data) for r, m, data in self.db.execute(
                "SELECT robot,map,data FROM range_links WHERE world=? AND rev<=? ORDER BY rev",
                (self.world_id, revision))}

    def survey_zero_applied(self, robot, request_id, survey_revision):
        with self.lock:
            return self.db.execute(
                "SELECT 1 FROM range_links WHERE world=? AND robot=? AND json_extract(data,'$.zero_id')=? "
                "AND json_extract(data,'$.survey_revision')=? LIMIT 1",
                (self.world_id, robot, request_id, survey_revision)).fetchone() is not None

    def anchor_submap(self, robot, map_id, transform, survey_revision, request_id):
        def write(revision):
            data = dict(T_world_submap=rigid_transform(transform), method="gimbal_surveyed_start_enu",
                        survey_revision=survey_revision, zero_id=request_id, revision=revision)
            self.db.execute("INSERT INTO range_links VALUES(?,?,?,?,?)",
                            (self.world_id, robot, map_id, revision, encoded(data)))
        return self._write(write)

    def put_frames(self, robot, map_id, frames, anchor=None, *, allow_first_origin=True):
        def write(revision):
            links = self.links(revision)
            evidence = None
            if (robot, map_id) not in links and anchor is not None:
                if (anchor.get("robot_id"),anchor.get("map_id"),anchor.get("world_id")) != (robot,map_id,self.world_id):
                    raise ValueError("survey_anchor_identity_mismatch")
                if not anchor.get("survey_revision") or not anchor.get("zero_id"):
                    raise ValueError("survey_anchor_provenance_required")
                evidence = dict(T_world_submap=rigid_transform(anchor["T_world_submap"]), method="survey_pose_zero",
                                survey_revision=anchor["survey_revision"], zero_id=anchor["zero_id"], revision=revision)
            elif not links and allow_first_origin:
                evidence = dict(T_world_submap=np.eye(4).tolist(), method="first_range_submap", revision=revision)
            if evidence is not None:
                self.db.execute("INSERT INTO range_links VALUES(?,?,?,?,?)",
                                (self.world_id, robot, map_id, revision, encoded(evidence)))
            self.db.executemany("INSERT INTO range_frames VALUES(?,?,?,?,?,?)", [
                (self.world_id, robot, map_id, row["key"], revision, encoded(row)) for row in frames])
        return self._write(write)

    def try_link(self, robot, map_id):
        revision = self.revision
        links = self.links(revision)
        if not links or (robot, map_id) in links:
            return
        target, source = [], []
        maps = [(robot,map_id),*links]
        for r,m,f in ((r,m,f) for r,m in maps for f in self._geometry_frames(r,m,revision)):
            if f.get("angular_status") == "awaiting_visual_orientation":
                continue
            if (r, m) == (robot, map_id):
                source.extend(transform_points(f["pose"], f["ends"]))
            elif (r, m) in links:
                pose = np.asarray(links[r, m]["T_world_submap"]) @ f["pose"]
                target.extend(transform_points(pose, f["ends"]))
        evidence = fit_lidar_submap(source, target)
        if evidence is None:
            return
        def write(rev):
            if (robot, map_id) not in self.links(rev):
                self.db.execute("INSERT INTO range_links VALUES(?,?,?,?,?)",
                                (self.world_id, robot, map_id, rev, encoded(dict(evidence, reference_revision=revision))))
        self._write(write)

    def _grid(self, revision, robot=None, map_id=None):
        cache_key = revision, robot, map_id
        if self._cached_grid and self._cached_grid[0] == cache_key:
            return self._cached_grid[1]
        links = self.links(revision)
        maps = links if robot is None else [(robot,map_id)]
        def observations():
            for r,m in maps:
                for frame in self._geometry_frames(r,m,revision):
                    if frame.get("angular_status") == "awaiting_visual_orientation":
                        continue
                    pose = np.asarray(frame["pose"])
                    if robot is None:
                        pose = np.asarray(links[r,m]["T_world_submap"]) @ pose
                    yield pose, frame
        rows = occupancy_from_frames(observations(), self.resolution)
        self._cached_grid = cache_key, rows
        return rows

    def occupancy(self, revision=None, robot=None, map_id=None, offset=0, limit=500):
        latest = self.revision
        rev = latest if revision is None else revision
        if type(rev) is not int or not 0 <= rev <= latest or type(offset) is not int or offset < 0:
            raise ValueError("invalid_range_revision_or_cursor")
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("invalid_range_page_limit")
        rows = self._grid(rev, robot, map_id)
        return dict(world_id=self.world_id, revision=rev, resolution_m=self.resolution, units="m",
                    frame="world" if robot is None else "submap", cells=rows[offset:offset+limit],
                    cell_count=len(rows), next_cursor=f"{rev}/{offset+limit}" if offset+limit < len(rows) else None)

    def save_place(self, place):
        rigid_transform(place["T_world_pose"])
        self._write(lambda rev: self.db.execute("INSERT OR REPLACE INTO places VALUES(?,?,?,?)",
                    (self.world_id, place["id"], rev, encoded(place))))
        return place

    def places(self):
        with self.lock:
            return [json.loads(value) for value, in self.db.execute(
                "SELECT data FROM places WHERE world=? ORDER BY id", (self.world_id,))]

    def save_run(self, robot, run, pending=False):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO range_runs VALUES(?,?,?,?,?)",
                            (self.world_id, robot, run["run_id"], encoded(run), int(pending)))

    def get_run(self, robot, id):
        with self.lock:
            row = self.db.execute("SELECT run FROM range_runs WHERE world=? AND robot=? AND id=?",
                                  (self.world_id, robot, id)).fetchone()
            return json.loads(row[0]) if row else None

    def unfinished(self, robot):
        with self.lock:
            return [json.loads(data) for data, in self.db.execute(
                "SELECT run FROM range_runs WHERE world=? AND robot=? AND json_extract(run,'$.state')='running'",
                (self.world_id, robot))]

    def pending_event(self, robot):
        with self.lock:
            row = self.db.execute("SELECT run FROM range_runs WHERE world=? AND robot=? AND pending=1 ORDER BY rowid LIMIT 1",
                                  (self.world_id, robot)).fetchone()
            return json.loads(row[0]) if row else None

    def acknowledge_event(self, robot, run_id):
        with self.lock:
            self.db.execute("UPDATE range_runs SET pending=0 WHERE world=? AND robot=? AND id=?",
                            (self.world_id, robot, run_id))

    def close(self):
        with self.lock:
            self.db.close()
