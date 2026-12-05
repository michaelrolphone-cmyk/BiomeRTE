"""Capture-time LiDAR/inertial mapping in the carpet-origin frame."""
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from math import atan2, cos, degrees, radians, sin

import numpy as np
from scipy.spatial.transform import Rotation, Slerp

from lidar_fusion import vl53l5cx_optics, zone_points
from local_lidar_slam import plane_normals, register_scan
from range_world import RangeWorld, transform_points
from spider_room_exploration import RoomExplorer, translation_match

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
        relative = (q.get("attitude_basis") == "gyro_gravity_relative" and q.get("gyro") is not None
                    and q.get("accel_ms2") is not None and "survey-relative" in (q.get("epoch") or []))
        if (q.get("src") == source and (q.get("accuracy", 0) >= 1 or relative)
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


def zero_pose(pairs, previous_floor=None):
    if len(pairs) < 4 or pairs[-1][0]["us"] - pairs[0][0]["us"] < 650000:
        raise ValueError("awaiting paired stationary C3 scans")
    q0 = pairs[0][2]
    epoch = pairs[0][1]["epoch"]
    if any(q["epoch"] != epoch or np.linalg.norm(q.get("gyro") or [10]) > .10
           or (rot * q0.inv()).magnitude() > radians(2) for _, q, rot in pairs):
        raise ValueError("awaiting a stationary zero")
    attitude = Rotation.concatenate([p[2] for p in pairs]).mean()
    common = dict(receiver=pairs[0][0]["src"], boot=pairs[0][0]["boot"], epoch=epoch,
                  q_xyzw=attitude.as_quat().tolist(),start_us=pairs[0][0]["us"],zero_end_us=pairs[-1][0]["us"])
    if previous_floor:
        up=Rotation.from_matrix(previous_floor["R_imu_optical"]).inv().apply(attitude.inv().apply(UP))
        return dict(common,optical_up=up.tolist(),height_m=previous_floor["height_m"],
                    carpet_reference="surveyed floor and fitted rigid IMU/LiDAR mount")
    planes = [p for r, _, _ in pairs if (p := floor_plane(cloud(r)[0])) is not None]
    if len(planes) < 3:
        raise ValueError("awaiting a visible carpet plane at zero")
    up = np.median([p[0] for p in planes], axis=0)
    up /= np.linalg.norm(up)
    height = float(np.median([p[1] for p in planes]))
    if np.mean([n @ up > cos(radians(5)) and abs(h-height)<.02 for n,h in planes]) < .75:
        raise ValueError("carpet plane is changing at zero")
    return dict(common,optical_up=up.tolist(),height_m=height)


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


@dataclass
class View:
    scan: dict
    points: np.ndarray
    optical: np.ndarray
    height: float
    normals: np.ndarray
    relative: np.ndarray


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
        self.explorer = RoomExplorer()
        self.station_xy = np.zeros(2)
        self.heading_offset = 0.
        self.reference_patches = None
        self.path = [dict(xy_m=[0., 0.], source="carpet_zero")]
        self.sectors = {}
        self.scans = self.returns = self.matches = self.unobserved_xy = 0
        self.observations = []
        self.last_fit_count = 0
        self.last_tick = -1

    def project(self, pair):
        r, q, rot = pair
        if r["boot"] != self.zero["boot"] or q["epoch"] != self.zero["epoch"]:
            raise ValueError("C3 boot or attitude reference changed")
        if r["us"] < self.zero["start_us"]:
            return False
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
        optical = yaw(self.heading_offset) @ optical
        height = self.zero["height_m"]
        if plane is not None:
            surface = points[np.abs(points @ plane[0]+plane[1]) < .016]
            levels = -surface @ optical[2]
            if len(levels) >= 6:
                level = float(np.median(levels))
                if (np.quantile(abs(levels-level), .8) < .012 and abs(level-height) <= .09):
                    height = level
        normals = plane_normals(points, zones, [8]*len(points), ["front"]*len(points)) @ optical.T
        relative = points @ optical.T + [0., 0., height]
        return View(r, points, optical, height, normals, relative)

    def add(self, pair):
        """Legacy stationary recordings retain their original scan-match behavior."""
        if pair[0]["us"] <= self.last_tick:
            return False
        self.last_tick = pair[0]["us"]
        view = self.project(pair)
        if not view:
            return False
        pose = np.eye(4)
        pose[:3, :3] = view.optical
        pose[:3, 3] = [*self.position[:2], view.height]
        source = "in_place_rotation_prior"
        if len(self.patches) >= 12:
            refs, normals = np.array(list(self.patches.values())).transpose(1,0,2)
            fit = register_scan(view.points, pose, refs, normals)
            if fit and fit[1]["observable_dof"] == 3 and np.linalg.norm(fit[0][:2,3]-pose[:2,3]) < .08:
                if np.linalg.norm(fit[0][:2,3]-self.station_xy) > .28:
                    raise ValueError("unexpected translation in a stationary recording")
                pose, source = fit[0], "lidar_scan_match"
        self.write([self.frame(view, pose, source)])
        return True

    def locate(self, views):
        reference = self.patches if self.reference_patches is None else self.reference_patches
        return translation_match(views, reference, self.station_xy)

    def confirm_position(self, fit):
        self.station_xy, evidence = fit
        self.path[-1]["pose_check"] = dict(xy_m=self.station_xy.tolist(), **evidence)

    def admit(self, views, fit=None):
        """Commit an entire settled viewpoint only after its position is established."""
        if not views:
            return
        if fit is not None:
            xy, evidence = fit
            self.station_xy = xy.copy()
            self.path.append(dict(xy_m=xy.tolist(), capture_us=views[-1].scan["us"],
                                  source="lidar_station_match", **evidence))
        source = "lidar_station_match" if fit is not None else "settled_station_prior"
        frames = []
        for view in views:
            pose = np.eye(4)
            pose[:3, :3], pose[:3, 3] = view.optical, [*self.station_xy, view.height]
            frames.append(self.frame(view, pose, source))
            self.explorer.observe(self.station_xy, view)
        self.write(frames)

    def write(self, frames):
        self.world.put_frames("spider", self.map_id, frames, anchor=dict(robot_id="spider",
            map_id=self.map_id, world_id=self.world.world_id, survey_revision="carpet-station-v1",
            zero_id=self.map_id, T_world_submap=np.eye(4).tolist()))

    def frame(self, view, pose, source):
        r, points = view.scan, view.points
        self.position = pose[:3,3].copy()
        xyz = transform_points(pose, points)
        local_normals = view.normals @ view.optical
        normals = local_normals @ pose[:3,:3].T
        for x, n in zip(xyz, normals):
            if np.linalg.norm(n) > .9:
                self.patches[tuple(np.floor(x/.07).astype(int))] = (x, n)
        frame = dict(key=self.scans, pose=pose.tolist(), ends=points.tolist(),
                     origins=np.zeros_like(points).tolist(), normals=local_normals.tolist(),
                     sensor="lidar.front", capture_us=r["us"], sequence=r.get("seq"), boot=r["boot"],
                     xy_source=source, station=len(self.path)-1)
        rays = points @ pose[:3,:3].T
        axis = pose[:3,2]
        pitch = degrees(atan2(axis[2], np.linalg.norm(axis[:2])))
        bearings = np.floor((np.degrees(np.arctan2(rays[:,1],rays[:,0])) % 360)/30).astype(int)
        elev = np.degrees(np.arctan2(rays[:,2],np.linalg.norm(rays[:,:2],axis=1)))
        for sector in np.unique(bearings):
            lo,hi = np.min(elev[bearings==sector]), np.max(elev[bearings==sector])
            old = self.sectors.get(int(sector), (pitch, pitch, lo, hi))
            self.sectors[int(sector)] = (min(old[0],pitch), max(old[1],pitch), min(old[2],lo), max(old[3],hi))
        self.scans += 1
        self.returns += len(points)
        self.matches += source in ("lidar_scan_match", "lidar_station_match")
        self.unobserved_xy += source in ("in_place_rotation_prior", "settled_station_prior")
        return frame

    def report(self):
        sectors = self.sectors
        pitched = [i for i,(lo,hi,_,_) in sectors.items() if hi-lo >= 4.]
        elevation = [float(a) for v in sectors.values() for a in v[2:]]
        path = np.array([p["xy_m"] for p in self.path])
        return dict(map_id=self.map_id, confirmed_steps=len(path)-1,
                    travel_m=round(float(np.linalg.norm(np.diff(path, axis=0), axis=1).sum()), 3),
                    furthest_from_zero_m=round(float(np.linalg.norm(path, axis=1).max()), 3),
                    last_localized_xy_m=self.station_xy.round(3).tolist(), **self.explorer.coverage, revision=self.world.revision, scans=self.scans,
                    returns=self.returns, lidar_xy_matches=self.matches, in_place_prior_scans=self.unobserved_xy,
                    azimuth_sectors=len(sectors), pitched_sectors=len(pitched), missing_pitch_sectors=sorted(set(range(12))-set(pitched)),
                    elevation_deg=[round(min(elevation),1), round(max(elevation),1)] if elevation else [],
                    mount=self.mount)
