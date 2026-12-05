"""LiDAR/inertial mapping for a bounded rotation at a named carpet station."""
from bisect import bisect_left
from collections import defaultdict
from math import atan2, cos, degrees, radians, sin

import numpy as np
from scipy.spatial.transform import Rotation, Slerp

from lidar_fusion import vl53l5cx_optics, zone_points
from local_lidar_slam import plane_normals, register_scan
from range_world import RangeWorld, transform_points

UP = np.array([0., 0., 1.])
OPTICAL_UP = np.array([0., -1., 0.])
OPTICS = vl53l5cx_optics()
FLOOR_TRIPLES = np.random.default_rng(845).random((180, 3))
SOURCE = "spider-c3-14639391a430"


def rotation(row):
    q = np.asarray(row["q"], float)
    if q.shape != (4,) or not .95 < np.linalg.norm(q) < 1.05:
        raise ValueError("invalid attitude quaternion")
    return Rotation.from_quat(q[[1, 2, 3, 0]])


def paired(scans, attitudes, source=SOURCE):
    """Use the sensor acquisition clock for both streams, within one reference epoch."""
    by_boot = defaultdict(dict)
    for q in attitudes:
        if (q.get("src") == source and q.get("accuracy", 0) >= 1
                and 0 <= q.get("age_ms", 1000) <= 300 and q.get("epoch")):
            by_boot[q["boot"]][q["us"]] = q
    times = {boot: sorted(rows) for boot, rows in by_boot.items()}
    seen = set()
    for r in scans:
        key = r.get("boot"), r.get("us")
        if (r.get("src") != source or key in seen or key[0] not in times
                or not 0 <= r.get("age", 10) <= .45):
            continue
        seen.add(key)
        ticks = times[key[0]]
        i = bisect_left(ticks, key[1])
        neighbors = [by_boot[key[0]][u] for u in ticks[max(0, i-1):i+1]]
        q = min(neighbors, key=lambda v: abs(v["us"] - key[1]))
        if abs(q["us"] - key[1]) > 125000 or any(v["epoch"] != q["epoch"] for v in neighbors):
            continue
        rot = rotation(q)
        if len(neighbors) == 2 and neighbors[1]["us"] - neighbors[0]["us"] <= 320000:
            rot = Slerp([v["us"] for v in neighbors],
                        Rotation.concatenate([rotation(v) for v in neighbors]))(key[1])
        elif np.linalg.norm(q.get("gyro") or [10.]) * abs(q["us"]-key[1]) / 1e6 > radians(2):
            continue
        yield r, q, rot


def cloud(scan):
    raw = dict(valid=True, resolution=64, distance_mm=scan["d"], target_status=scan["status"],
               observed_monotonic_us=scan["us"])
    rows = [p for p in zone_points(raw, OPTICS, scan["us"]) if p["depth_m"] <= 4.]
    return (np.asarray([p["xyz_sensor_m"] for p in rows], float).reshape(-1, 3),
            [p["zone"] for p in rows])


def floor_plane(points):
    """Find a broad, near-horizontal, below-head plane in native optical coordinates."""
    if len(points) < 9:
        return None
    a,b,c = points[(FLOOR_TRIPLES * len(points)).astype(int)].transpose(1, 0, 2)
    n = np.cross(b-a, c-a)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-10)
    n[n @ OPTICAL_UP < 0] *= -1
    h = -np.sum(n*a, axis=1)
    plausible = (n @ OPTICAL_UP > cos(radians(50))) & (h > .04) & (h < .35)
    if not plausible.any():
        return None
    errors = abs(n[plausible] @ points.T + h[plausible, None])
    mask = errors[np.argmax((errors < .014).sum(axis=1))] < .014
    if mask.sum() < max(9, len(points)*.25):
        return None
    patch = points[mask]
    mean = patch.mean(axis=0)
    _, s, v = np.linalg.svd(patch-mean, full_matrices=False)
    normal = v[-1] if v[-1] @ OPTICAL_UP > 0 else -v[-1]
    height = float(-normal @ mean)
    if (s[1] / np.sqrt(len(patch)) < .024 or normal @ OPTICAL_UP < cos(radians(50))
            or not .04 < height < .35 or s[-1] / np.sqrt(len(patch)) > .011):
        return None
    return normal, height


def zero_pose(pairs):
    if len(pairs) < 4 or pairs[-1][0]["us"] - pairs[0][0]["us"] < 650000:
        raise ValueError("awaiting paired stationary C3 scans")
    q0 = pairs[0][2]
    epoch = pairs[0][1]["epoch"]
    if any(q["epoch"] != epoch or np.linalg.norm(q.get("gyro") or [10]) > .10
           or (rot * q0.inv()).magnitude() > radians(2) for _, q, rot in pairs):
        raise ValueError("awaiting a stationary zero")
    planes = [p for r, _, _ in pairs if (p := floor_plane(cloud(r)[0])) is not None]
    if len(planes) < 3:
        raise ValueError("awaiting a visible carpet plane at zero")
    up = np.median([p[0] for p in planes], axis=0)
    up /= np.linalg.norm(up)
    height = float(np.median([p[1] for p in planes]))
    if np.mean([n @ up > cos(radians(5)) and abs(h-height)<.02 for n,h in planes]) < .75:
        raise ValueError("carpet plane is changing at zero")
    return dict(receiver=pairs[0][0]["src"], boot=pairs[0][0]["boot"], epoch=epoch,
                q_xyzw=Rotation.concatenate([p[2] for p in pairs]).mean().as_quat().tolist(),
                optical_up=up.tolist(), height_m=height,
                start_us=pairs[0][0]["us"], zero_end_us=pairs[-1][0]["us"])


def fit_mount(observations):
    """Match floor normals to BNO gravity, using distinct poses and held-out samples."""
    if len(observations) < 5:
        return None
    # Near objects can imitate the carpet. Find a common rigid transform across
    # separated attitudes; a long stationary recording gets only one vote.
    a, b = np.array(observations).transpose(1, 0, 2)
    if np.max(np.linalg.norm(b-b[0], axis=1)) < .16:
        return None
    candidates = np.linspace(0, len(a)-1, min(70,len(a)), dtype=int)
    best, best_score = [], (0, 0.)
    for ii, i in enumerate(candidates):
        for j in candidates[:ii]:
            if b[i] @ b[j] > .98 or abs(b[i] @ b[j] - a[i] @ a[j]) > .08:
                continue
            fit = Rotation.align_vectors(b[[i,j]], a[[i,j]])[0]
            dots = np.sum(b*fit.apply(a), axis=1)
            keep = []
            for k in np.argsort(-dots):
                if dots[k] < cos(radians(4.5)):
                    break
                if all(b[k] @ b[l] < cos(radians(2.5)) for l in keep):
                    keep.append(k)
            score = (len(keep), sum(dots[keep]))
            if score > best_score:
                best, best_score = keep, score
    observations = [(a[k], b[k]) for k in best]
    diverse = []
    for optical, imu in observations:
        if all(imu @ b < cos(radians(1.5)) for _, b in diverse):
            diverse.append((optical, imu))
    if len(diverse) < 5:
        return None
    a, b = np.array(diverse).transpose(1, 0, 2)
    if min(np.linalg.svd(v, compute_uv=False)[1]/np.sqrt(len(v)) for v in (a,b)) < .065:
        return None
    errors = []
    for i in range(len(a)):
        keep = np.arange(len(a)) != i
        fit = Rotation.align_vectors(b[keep], a[keep])[0]
        errors.append(degrees(np.arccos(np.clip(b[i] @ fit.apply(a[i]), -1, 1))))
    if np.quantile(errors, .8) > 4 or max(errors) > 8:
        return None
    fit = Rotation.align_vectors(b, a)[0]
    return dict(R_imu_optical=fit.as_matrix().tolist(), independent_poses=len(a),
                held_out_max_error_deg=round(max(errors), 2))


def basis(up):
    forward = UP - up * up[2]  # optical +Z projected on the carpet
    forward /= np.linalg.norm(forward)
    return np.array([forward, np.cross(up, forward), up])


def delta_heading(rot, origin):
    m = (rot * origin.inv()).as_matrix()
    return degrees(atan2(m[1,0] - m[0,1], m[0,0]+m[1,1]))


def yaw(deg):
    c, s = cos(radians(deg)), sin(radians(deg))
    return np.array([[c,-s,0], [s,c,0], [0,0,1.]])


class StationMap:
    def __init__(self, directory, zero, map_id, mount=None, *, world_file=None, resolution=.10):
        self.zero = zero
        self.map_id = map_id
        self.world = RangeWorld(world_file or directory / "range.sqlite3", "spider-carpet-station", resolution)
        self.origin = Rotation.from_quat(zero["q_xyzw"])
        self.up = np.array(zero["optical_up"])
        self.zero_basis = basis(self.up)
        self.mount = mount
        if mount and (Rotation.from_matrix(mount["R_imu_optical"]).apply(self.up)
                      @ self.origin.inv().apply(UP) < cos(radians(7))):
            self.mount = None
        self.position = np.array([0., 0., zero["height_m"]])
        self.patches = {}
        self.sectors = defaultdict(list)
        self.scans = self.returns = self.matches = self.unobserved_xy = 0
        self.observations = []
        self.last_fit_count = 0
        self.last_tick = -1

    def add(self, pair):
        r, q, rot = pair
        if r["boot"] != self.zero["boot"] or q["epoch"] != self.zero["epoch"]:
            raise ValueError("C3 boot or attitude reference changed")
        if r["us"] < self.zero["start_us"] or r["us"] <= self.last_tick:
            return False
        self.last_tick = r["us"]
        points, zones = cloud(r)
        if len(points) < 4:
            return False
        plane = floor_plane(points)
        gravity = rot.inv().apply(UP)
        if plane is not None:
            if self.mount is None and len(self.observations) < 240:
                self.observations.append((plane[0], gravity))
            if self.mount is None and len(self.observations)-self.last_fit_count >= 12:
                self.last_fit_count = len(self.observations)
                self.mount = fit_mount(self.observations)
        heading = delta_heading(rot, self.origin)
        if self.mount:
            mount = Rotation.from_matrix(self.mount["R_imu_optical"])
            optical = self.zero_basis @ (mount.inv()*self.origin.inv()*rot*mount).as_matrix()
            if plane is not None and optical[2] @ plane[0] < cos(radians(7)):
                plane = None
        elif plane is not None:
            optical = yaw(heading) @ basis(plane[0])
        elif gravity @ self.origin.inv().apply(UP) >= cos(radians(2)):
            optical = yaw(heading) @ self.zero_basis
        else:
            return False
        pose = np.eye(4)
        pose[:3,:3], pose[:3,3] = optical, self.position
        if plane is not None:
            if abs(plane[1]-self.zero["height_m"]) <= .09:
                pose[2,3] = plane[1]
        matched = False
        if len(self.patches) >= 12:
            refs, normals = np.array(list(self.patches.values())).transpose(1,0,2)
            fit = register_scan(points, pose, refs, normals)
            if fit and fit[1]["observable_dof"] == 3 and np.linalg.norm(fit[0][:2,3]-pose[:2,3]) < .08:
                if np.linalg.norm(fit[0][:2,3]) > .28:
                    raise ValueError("station translation exceeded the in-place survey")
                pose = fit[0]
                matched = True
        self.position = pose[:3,3].copy()
        xyz = transform_points(pose, points)
        normals = plane_normals(points, zones, [8]*len(points), ["front"]*len(points)) @ pose[:3,:3].T
        for x, n in zip(xyz, normals):
            if np.linalg.norm(n) > .9:
                self.patches[tuple(np.floor(x/.07).astype(int))] = (x, n)
        frame = dict(key=self.scans, pose=pose.tolist(), ends=points.tolist(),
                     origins=np.zeros_like(points).tolist(), normals=(normals @ pose[:3,:3]).tolist(),
                     sensor="lidar.front", capture_us=r["us"], sequence=r.get("seq"), boot=r["boot"],
                     xy_source="lidar_scan_match" if matched else "in_place_rotation_prior")
        self.world.put_frames("spider", self.map_id, [frame], anchor=dict(robot_id="spider",
            map_id=self.map_id, world_id=self.world.world_id, survey_revision="carpet-station-v1",
            zero_id=self.map_id, T_world_submap=np.eye(4).tolist()))
        rays = points @ pose[:3,:3].T
        axis = pose[:3,2]
        pitch = degrees(atan2(axis[2], np.linalg.norm(axis[:2])))
        for ray in rays:
            az = degrees(atan2(ray[1], ray[0])) % 360
            elev = degrees(atan2(ray[2], np.linalg.norm(ray[:2])))
            self.sectors[int(az//30)%12].append((pitch,elev))
        self.scans += 1
        self.returns += len(points)
        self.matches += matched
        self.unobserved_xy += not matched
        return True

    def report(self):
        sectors = {i: np.array(v) for i,v in self.sectors.items()}
        pitched = [i for i,v in sectors.items() if np.ptp(v[:,0]) >= 4.]
        elevation = [a for v in sectors.values() for a in (float(v[:,1].min()), float(v[:,1].max()))]
        return dict(map_id=self.map_id, revision=self.world.revision, scans=self.scans,
                    returns=self.returns, lidar_xy_matches=self.matches, in_place_prior_scans=self.unobserved_xy,
                    azimuth_sectors=len(sectors), pitched_sectors=len(pitched), missing_pitch_sectors=sorted(set(range(12))-set(pitched)),
                    elevation_deg=[round(min(elevation),1), round(max(elevation),1)] if elevation else [],
                    mount=self.mount)
