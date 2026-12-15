"""Observation-driven sensor, peer and shared-map adapter for a moving pair.

The fixture is deliberately separate from the estimator.  ``SensorFixture``
knows physical poses solely to generate range/RGB/IMU measurements and evaluate
them. ``FusionSession`` receives measurements and uncertain local motion
increments. It never accepts a fixture-to-map transform or a known peer mask.

The real console ``peer_fusion.sight`` producer is imported from a pinned local
checkout. Identity is acquired from a completed exclusive motion slot and
coherent before/after range changes. A silhouette fix remains a centroid prior;
only the existing independent room-geometry admission can place a native map.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
VISION = HERE.parent.parent / "providers/robot-vision"
if str(VISION) not in sys.path:
    sys.path.insert(0, str(VISION))
from peer_mapping import PeerTracker, bridge_fix_observation, peer_return_mask
from range_world import RangeWorld, transform_points
from room_atlas import RoomAtlas
from room_relocalization import room_overlap, _independent_support
from scan_surface_mesh import ScanSurfaceMesh
from cooperative_surface_overlay import CurrentSurfaceOverlay


CLOCK = "cooperative-mission-acquisition"
H = math.tan(math.pi / 8) / 4
ZONE_RAYS = np.array([[1., (i % 8 - 3.5) * H, (i // 8 - 3.5) * H] for i in range(64)])


def yaw_rotation(angle):
    c, s = math.cos(angle), math.sin(angle)
    return np.array([[c, -s, 0.], [s, c, 0.], [0., 0., 1.]])


def head_rotation(pan_deg=0., tilt_deg=0.):
    """Actual console convention: pan left, tilt down, axial depth forward."""
    p, t = np.radians([pan_deg, tilt_deg])
    c, s = math.cos(t), math.sin(t)
    return yaw_rotation(p) @ np.array([[c, 0., s], [0., 1., 0.], [-s, 0., c]])


def pose_matrix(x=0., y=0., z=0., yaw=0.):
    result = np.eye(4)
    result[:3, :3] = yaw_rotation(yaw)
    result[:3, 3] = [x, y, z]
    return result


@dataclass(frozen=True)
class SensorProfile:
    robot: str
    has_camera: bool
    has_imu: bool
    head_offset_m: tuple
    body_half_extents_m: tuple
    initial_body_height_m: float
    camera_above_tof_m: float = .0254
    pan_limit_deg: float = 0.
    tilt_limit_deg: float = 0.
    geometry_qualification: str = "fixture_dimensions_not_measured_mount_extrinsics"


PROFILES = {
    "spider": SensorProfile("spider", False, True, (.046, 0., .032), (.13, .13, .055), .0562),
    # The owner reported a 7 x 3 inch board, with motors beyond its edges and a
    # head at one edge. Motor envelope/head height remain explicit fixture
    # assumptions; the source model itself still has unmeasured mount offsets.
    "rover": SensorProfile("rover", True, False, (.0889, 0., .10), (.12, .105, .06), .06,
                           pan_limit_deg=60., tilt_limit_deg=30.),
}


def _bridge_module(path=None):
    path = Path(path) if path else HERE.parents[2] / "biome-rover-console" / "bridge"
    if path.name != "bridge":
        path = path / "bridge"
    source = path / "peer_fusion.py"
    if not source.is_file():
        raise FileNotFoundError("Pass console_bridge_path pointing to biome-rover-console/bridge")
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
    name = "_mission_console_peer_fusion"
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module, dict(path=str(source), sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                        dependency_sha256={name: hashlib.sha256((path/name).read_bytes()).hexdigest()
                            for name in ("frontier.py", "search_map.py", "point_labels.py")},
                        producer="biome-rover-console/bridge/peer_fusion.py:sight")


def _box_depth(origin, rays, body, half_extents):
    """Fixture-only oriented box intersection; rays keep axial parametrization."""
    body = np.asarray(body, float)
    local = (np.asarray(origin) - body[:3, 3]) @ body[:3, :3]
    direction = np.asarray(rays) @ body[:3, :3]
    inv = np.divide(1., direction, out=np.full_like(direction, np.inf), where=abs(direction) > 1e-12)
    a, b = (-np.asarray(half_extents) - local) * inv, (np.asarray(half_extents) - local) * inv
    near, far = np.minimum(a, b).max(axis=1), np.maximum(a, b).min(axis=1)
    return np.where((far >= np.maximum(near, .025)) & (near > .025), near, np.inf)


def _rigid_planar(source, target, weights):
    """Weighted XY/yaw + independent height fit; gravity stays measured."""
    weights = weights / weights.sum()
    a, b = weights @ source[:, :2], weights @ target[:, :2]
    covariance = (source[:, :2]-a).T @ ((target[:, :2]-b)*weights[:, None])
    u, _, vt = np.linalg.svd(covariance)
    R = vt.T @ u.T
    if np.linalg.det(R) < 0:
        vt[-1] *= -1
        R = vt.T @ u.T
    T = np.eye(4)
    T[:2, :2] = R
    T[:2, 3] = b-R@a
    T[2, 3] = np.median(target[:, 2]-source[:, 2])
    return T


def _geometry_search_seeds(training, target, tree):
    """Coarse translation/yaw search using only observed geometry.

    A room floor is not an XY landmark: weight its near-horizontal height
    band less while proposing transforms. It still participates normally in
    the final independent support/observability checks.
    """
    sample = training[::max(1, math.ceil(len(training)/260))]
    source_floor, target_floor = np.quantile(sample[:, 2], .05), np.quantile(target[:, 2], .05)
    weights = np.where(sample[:, 2] < source_floor+.045, .18, 1.)
    center_b = np.median(target, axis=0)
    extent = max(np.ptp(training[:, :2], axis=0).max(), np.ptp(target[:, :2], axis=0).max())
    radius = max(.6, min(4., extent/2))
    offsets = np.arange(-radius, radius+.05, .20)
    grid = np.array([(x, y) for x in offsets for y in offsets])
    scored = []
    for yaw in np.radians(np.arange(0, 360, 15)):
        R = yaw_rotation(yaw)
        rotated = sample @ R.T
        initial = center_b-np.median(rotated, axis=0)
        initial[2] = target_floor-source_floor
        shifts = np.tile(initial, (len(grid), 1))
        shifts[:, :2] += grid
        moved = rotated[None, :, :] + shifts[:, None, :]
        distance, _ = tree.query(moved.reshape(-1, 3))
        distance = distance.reshape(len(grid), len(sample))
        scores = np.sum(np.exp(-(distance/.11)**2)*weights[None, :], axis=1)/weights.sum()
        for index in np.argsort(scores)[-5:]:
            T = np.eye(4)
            T[:3, :3], T[:3, 3] = R, shifts[index]
            scored.append((float(scores[index]), T))
    scored.sort(key=lambda row: -row[0])
    # Preserve multiple basins for symmetry rejection, including alternatives
    # at remote translations. Never seed a result with fixture coordinates.
    seeds = []
    for _, T in scored:
        if all(np.max(abs(T-prior)) > .14 for prior in seeds):
            seeds.append(T)
        if len(seeds) == 32:
            break
    return seeds


def _icp_proposals(training, target, *, seeds=None):
    """Candidate generation only; it cannot qualify a map or see held-out rays."""
    if len(training) < 48 or len(target) < 64:
        return []
    tree = cKDTree(target)
    if seeds is None:
        seeds = _geometry_search_seeds(training, target, tree)
    result = []
    for seed in seeds:
        T = np.asarray(seed).copy()
        for iteration in range(45):
            moved = transform_points(T, training)
            distance, indices = tree.query(moved)
            radius = .55 if iteration < 12 else .25 if iteration < 26 else .12
            valid = distance < radius
            if valid.sum() < max(32, .35*len(training)):
                break
            # Robust fit reduces occlusions/unshared furniture influence without
            # removing the independent validation's 60% support requirement.
            cutoff = max(.025, min(radius, np.quantile(distance[valid], .85)))
            valid &= distance <= cutoff
            if valid.sum() < 24:
                break
            weight = np.minimum(1., .04/np.maximum(distance[valid], 1e-6))
            next_T = _rigid_planar(training[valid], target[indices[valid]], weight)
            shift = float(np.max(abs(next_T-T)))
            T = next_T
            if iteration >= 26 and shift < 2e-5:
                break
        distance, _ = tree.query(transform_points(T, training))
        mask = distance <= .055
        if mask.sum() < max(32, math.ceil(.60*len(training))):
            continue
        result.append(dict(T_world_submap=T.tolist(), inliers=int(mask.sum()),
            rms_m=float(np.sqrt(np.mean(distance[mask]**2))), matches=len(training),
            method="observed_geometry_full_yaw_robust_icp_proposal"))
    result.sort(key=lambda row: (-row["inliers"], row["rms_m"]))
    return result


def geometry_overlap(source, reference, *, reference_is_derived_surface=False):
    """Keep existing admission guards, broaden the observable candidate search.

    Heterogeneous sparse ToF sampling may have no matching neighborhood
    descriptors even for the same walls. The fallback searches full yaw from
    observed cloud centroids and robustly fits training rays. It uses exactly
    the existing withheld-support/observability validator, checks competing
    placements, and repeats the disjoint-reference ambiguity veto. Neither a
    peer centroid nor fixture pose is used as a transform or correspondence.
    """
    evidence = room_overlap(source, reference)
    if evidence:
        return evidence
    a, b = np.asarray(source, float), np.asarray(reference, float)
    if any(p.ndim != 2 or p.shape[1:] != (3,) or not np.isfinite(p).all() for p in (a, b)):
        return
    a, b = (p[np.unique(np.floor(p/.04).astype(int), axis=0, return_index=True)[1]] for p in (a, b))
    if min(len(a), len(b)) < 64:
        return
    a = a[::max(1, math.ceil(len(a)/2400))]
    # Reference density helps the unchanged unique-target/normal validation.
    limit = 24000 if reference_is_derived_surface else 6000
    b = b[::max(1, math.ceil(len(b)/limit))]
    held = np.random.default_rng(59371).permutation(len(a))[:len(a)//4]
    keep = np.ones(len(a), bool)
    keep[held] = False
    train, withheld = a[keep], a[held]
    proposals = _icp_proposals(train, b)
    if not proposals:
        return
    accepted = []
    for candidate in proposals:
        if candidate["inliers"] < .9*proposals[0]["inliers"]:
            continue
        T = np.asarray(candidate["T_world_submap"])
        stats = _independent_support(T, withheld, b)
        if stats:
            accepted.append(dict(candidate, **stats))
    if not accepted:
        return
    candidate = accepted[0]
    T = np.asarray(candidate["T_world_submap"])
    if any(np.max(abs(np.asarray(other["T_world_submap"])-T)) > .12 for other in accepted[1:]):
        return
    # The original admission's repeated-instance test: a second placement on
    # geometrically disjoint reference returns vetoes otherwise good overlap.
    away = cKDTree(transform_points(T, a)).query(b)[0] > .12
    if away.sum() >= 64:
        alternatives = _icp_proposals(train, b[away])
        if any(_independent_support(np.asarray(alt["T_world_submap"]), withheld, b[away])
               for alt in alternatives):
            return
    return dict(candidate, candidate_search="full_yaw_observed_clouds",
                registration_uses_fixture_or_peer_pose=False,
                holdout_split="disjoint_source_beam_centers_25_percent")


class SensorFixture:
    """Generate actual heterogeneous sensor packets; expose truth separately.

    ``scene.cast(origin, directions)`` returns axial metres along arbitrary
    non-unit directions. ``bodies`` is private plant truth supplied only here.
    Packet images are ephemeral 180 x 320 grayscale camera observations.
    The rover has no invented IMU: its heading must come from the motion/range
    estimator, while the spider packet carries a noisy BNO orientation.
    """
    def __init__(self, scene, *, seed=1, profiles=None, range_noise_m=.006, dropout=.04,
                 imu_noise_deg=.3):
        self.scene, self.rng = scene, np.random.default_rng(seed)
        self.profiles = dict(PROFILES if profiles is None else profiles)
        self.range_noise_m, self.dropout = range_noise_m, dropout
        self.imu_noise_rad = math.radians(imu_noise_deg)
        self.sequence = {robot: 0 for robot in self.profiles}

    def sample(self, robot, at_s, bodies, *, pan_deg=0., tilt_deg=0.):
        profile = self.profiles[robot]
        if abs(pan_deg) > profile.pan_limit_deg or abs(tilt_deg) > profile.tilt_limit_deg:
            raise ValueError("sensor_head_angle_outside_actual_robot_capability")
        body = np.asarray(bodies[robot], float)
        head = body[:3, :3] @ head_rotation(pan_deg, tilt_deg)
        origin = body[:3, 3] + body[:3, :3] @ profile.head_offset_m
        rays = ZONE_RAYS @ head.T
        static = np.asarray(self.scene.cast(origin, rays), float)
        depths = static.copy()
        peer_hits = np.zeros(64, bool)
        for peer, other in bodies.items():
            if peer == robot:
                continue
            hit = _box_depth(origin, rays, other, self.profiles[peer].body_half_extents_m)
            peer_hits |= hit < depths
            depths = np.minimum(depths, hit)
        valid = np.isfinite(depths) & (depths >= .04) & (depths <= 4.)
        valid &= self.rng.random(64) >= self.dropout
        measured = depths + self.rng.normal(0, self.range_noise_m, 64)
        self.sequence[robot] += 1
        packet = dict(robot=robot, at_s=float(at_s), sequence=self.sequence[robot],
            sensor_id=robot+"-tof", sensor_boot_id=robot+"-fixture-boot", clock_id=CLOCK,
            time_uncertainty_s=.002, depths_mm=[float(d*1000) if good else None for d, good in zip(measured, valid)],
            pan_deg=float(pan_deg), tilt_deg=float(tilt_deg), image_gray=None,
            acquisition_qualification="modeled_exposure_clock_not_live_firmware_read_completion")
        if profile.has_imu:
            noise = self.rng.normal(0, self.imu_noise_rad, 3)
            # Noisy yaw/tilt/roll measurement, not a perfect mapper body matrix.
            c, s = math.cos(noise[2]), math.sin(noise[2])
            roll = np.array([[1., 0., 0.], [0., c, -s], [0., s, c]])
            packet["imu_rotation"] = (yaw_rotation(noise[0]) @ head_rotation(0., math.degrees(noise[1]))
                                        @ roll @ body[:3, :3]).tolist()
        if profile.has_camera:
            packet["image_gray"] = self._camera(robot, bodies, origin, head, profile)
        finite = np.where(np.isfinite(depths), depths, 0.)
        evaluation = dict(origin=origin, rays=rays, depths_m=depths, valid=valid,
                          endpoints=origin + finite[:, None]*rays, peer_hits=peer_hits & valid)
        return packet, evaluation

    def _camera(self, robot, bodies, origin, head, profile):
        image = np.full((180, 320), 55, np.uint8)
        camera = origin + head[:, 2]*profile.camera_above_tof_m
        for peer, other in bodies.items():
            if peer == robot:
                continue
            other = np.asarray(other, float)
            center = other[:3, 3] - camera
            local = center @ head
            if local[0] <= .10:
                continue
            blocking = np.asarray(self.scene.cast(camera, np.array([center])), float)[0]
            if blocking < .97:
                continue
            half = np.asarray(self.profiles[peer].body_half_extents_m)
            corners = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]) * half
            corners = (corners @ other[:3, :3].T + other[:3, 3] - camera) @ head
            corners = corners[corners[:, 0] > .05]
            if not len(corners):
                continue
            # Same native mirror and calibrated 1724.535 px focal model as
            # point_labels.pixel; output is reduced by four as in the bridge.
            x, y = corners[:, 1]/corners[:, 0], -corners[:, 2]/corners[:, 0]
            f = 1724.5350956809066*(1+.04833522707912969*(x*x+y*y))
            u, v = (639.5+f*x)/4, (359.5+f*y)/4
            x0, x1 = max(0, int(np.floor(u.min()))), min(320, int(np.ceil(u.max())))
            y0, y1 = max(0, int(np.floor(v.min()))), min(180, int(np.ceil(v.max())))
            if x0 < x1 and y0 < y1:
                image[y0:y1, x0:x1] = 180
        return image


@dataclass
class LocalPose:
    """Independent local gauge, driven by estimated increments and measured IMU."""
    robot: str
    height_m: float
    T: np.ndarray = field(default_factory=lambda: np.eye(4))
    covariance: np.ndarray = field(default_factory=lambda: np.diag([.012**2, .012**2, math.radians(.8)**2]))
    imu_zero_yaw: float | None = None
    stamp: float = 0.
    version: int = 0

    def __post_init__(self):
        self.T[2, 3] = self.height_m

    def update(self, *, body_delta_m=(0., 0., 0.), yaw_delta_rad=0., imu_rotation=None,
               at_s=0., translation_sigma_m=.0, yaw_sigma_rad=.0, body_height_m=None):
        delta = np.asarray(body_delta_m, float)
        if delta.shape != (3,) or not np.isfinite(delta).all() or at_s < self.stamp:
            raise ValueError("invalid_local_pose_increment")
        self.T[:3, 3] += self.T[:3, :3] @ delta
        self.T[:3, :3] = self.T[:3, :3] @ yaw_rotation(float(yaw_delta_rad))
        self.covariance += np.diag([translation_sigma_m**2]*2 + [yaw_sigma_rad**2])
        if imu_rotation is not None:
            R = np.asarray(imu_rotation, float)
            if R.shape != (3, 3) or not np.allclose(R.T@R, np.eye(3), atol=1e-5):
                raise ValueError("invalid_measured_imu_orientation")
            yaw = math.atan2(R[1, 0], R[0, 0])
            if self.imu_zero_yaw is None:
                self.imu_zero_yaw = yaw
            self.T[:3, :3] = yaw_rotation(-self.imu_zero_yaw) @ R
            self.covariance[2, 2] = max(math.radians(.3)**2, yaw_sigma_rad**2)
        if body_height_m is not None:
            self.T[2, 3] = float(body_height_m)
        self.stamp, self.version = float(at_s), self.version+1
        return self.record(at_s)

    def record(self, at_s):
        return dict(robot_id=self.robot, frame_id=self.robot+"-native", frame_epoch="mission-1",
            clock_id=CLOCK, observed_at_s=float(at_s), time_uncertainty_s=.002,
            T_frame_body=self.T.tolist(), covariance_xy_yaw=self.covariance.tolist(),
            evidence_id=f"{self.robot}-native-estimate-{self.version}",
            qualification="local_motion_and_sensor_estimate_no_fixture_registration")


@dataclass
class Exposure:
    robot: str
    packet: dict
    pose: dict
    origins_body: np.ndarray
    ends_body: np.ndarray
    origins: np.ndarray
    ends: np.ndarray
    valid: np.ndarray
    rays: np.ndarray
    head_rotation_local: np.ndarray
    admitted: bool = False
    static_mask: np.ndarray | None = None

    @property
    def at_s(self):
        return self.packet["at_s"]

    @property
    def exposure_id(self):
        return f"{self.robot}:{self.packet['sensor_boot_id']}:{self.packet['sequence']}"


class FusionSession:
    """Native estimates -> real peer producer -> tracks -> native maps -> atlas."""
    def __init__(self, root, *, console_bridge_path=None, profiles=None, max_keyframes_per_robot=1000):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.profiles = dict(PROFILES if profiles is None else profiles)
        self.bridge, self.producer_source = _bridge_module(console_bridge_path)
        self.poses = {r: LocalPose(r, p.initial_body_height_m) for r, p in self.profiles.items()}
        self.worlds = {r: RangeWorld(self.root/(r+".db"), r+"-native") for r in self.profiles}
        self.map_ids = {r: "mission-"+r for r in self.profiles}
        self.overlays = {r: CurrentSurfaceOverlay(w, r, self.map_ids[r]) for r, w in self.worlds.items()}
        self.trackers = {r: PeerTracker(r, r+"-native", "mission-1", CLOCK,
                                      max_age_s=8., process_accel_mps2=.08) for r in self.profiles}
        self.atlas = None
        self.peer_events, self.registration_attempts = [], []
        self.identity_bindings, self.tracking_events = {}, []
        self.pose_corrections = []
        self.max_keyframes_per_robot = int(max_keyframes_per_robot)
        if not 1 <= self.max_keyframes_per_robot <= 10000:
            raise ValueError("invalid_native_keyframe_evidence_bound")
        self.keyframe_state = {}
        self.raw_sequences = {}
        self.counters = dict(raw_captures=0, keyframe_redundant=0, keyframe_backpressure=0,
            unsettled=0, peer_fixes=0, visual_peer_fixes=0, continuity_attempts=0, continuity_fixes=0,
            native_pose_corrections=0)
        self.accepted_exposures = set()
        self.masked_zones = 0
        self.slot_number = 0

    def update_pose(self, robot, **inputs):
        """Inputs must be calibrated/noisy measured increments, never plant truth."""
        return self.poses[robot].update(**inputs)

    def make_scan(self, packet):
        robot, stamp = packet["robot"], packet["at_s"]
        identity = packet["sensor_boot_id"], packet["sequence"]
        if self.raw_sequences.get(robot) != identity:
            self.counters["raw_captures"] += 1
            self.raw_sequences[robot] = identity
        profile = self.profiles[robot]
        pan, tilt = packet.get("pan_deg", 0.), packet.get("tilt_deg", 0.)
        if abs(pan) > profile.pan_limit_deg or abs(tilt) > profile.tilt_limit_deg:
            raise ValueError("sensor_head_angle_outside_actual_robot_capability")
        if packet.get("imu_rotation") is not None:
            if not profile.has_imu:
                raise ValueError("robot_has_no_imu")
            self.poses[robot].update(imu_rotation=packet["imu_rotation"], at_s=stamp)
        pose = self.poses[robot].record(stamp)
        T = np.asarray(pose["T_frame_body"])
        depths = np.array([float(d)/1000 if d is not None else 0. for d in packet["depths_mm"]])
        if depths.shape != (64,):
            raise ValueError("expected_8x8_axial_depth_grid")
        valid = np.isfinite(depths) & (depths >= .04) & (depths <= 4.)
        R = head_rotation(pan, tilt)
        rays = ZONE_RAYS @ R.T
        origins = np.tile(profile.head_offset_m, (64, 1))
        ends = origins + np.where(valid, depths, 0.)[:, None]*rays
        return Exposure(robot, dict(packet), pose, origins, ends, transform_points(T, origins),
                        transform_points(T, ends), valid, rays @ T[:3, :3].T, T[:3, :3] @ R)

    def track_guided_aim(self, observer, peer, at_s):
        track = self.trackers[observer].predict(peer, at_s)
        if not track.get("valid"):
            return dict(valid=False, reacquire=True, local_mapping_allowed=True, track=track)
        pose = self.poses[observer]
        delta = np.asarray(track["position_m"]) - pose.T[:3, 3]
        horizontal = max(.01, np.linalg.norm(delta[:2]))
        yaw = math.atan2(pose.T[1, 0], pose.T[0, 0])
        bearing = math.atan2(delta[1], delta[0])-yaw
        bearing = math.atan2(math.sin(bearing), math.cos(bearing))
        uncertainty = math.atan2(3*track["sigma_m"], horizontal)
        return dict(valid=True, bearing_deg=math.degrees(bearing), range_m=float(horizontal),
                    elevation_deg=math.degrees(math.atan2(delta[2], horizontal)),
                    half_width_deg=math.degrees(uncertainty), reacquire=track["reacquire"], track=track)

    def refine_motion(self, before, after, *, commanded_body_delta_m):
        """Correct a forward/reverse motion prior using the actual range producer.

        Call before admitting ``after``. Lateral/turning motion stays uncertain
        when the current producer does not observe it; no plant delta is
        substituted. The returned exposure uses the corrected native pose.
        """
        if before.robot != after.robot or after.admitted:
            raise ValueError("range_motion_correction_requires_unadmitted_same_robot_scan")
        robot = after.robot
        delta = np.asarray(commanded_body_delta_m, float)
        result = dict(accepted=False, source="biome-rover-console/bridge/peer_fusion.py:gait_delta")
        if delta.shape != (3,) or abs(delta[0]) < .01 or abs(delta[1]) > .3*abs(delta[0]):
            return after, dict(result, reason="motion_not_observable_by_forward_range_contraction")
        if any(abs(before.packet.get(k, 0.)-after.packet.get(k, 0.)) > .25 for k in ("pan_deg", "tilt_deg")):
            return after, dict(result, reason="sensor_head_changed_during_odometry_pair")
        angle = lambda e: math.atan2(e.head_rotation_local[1, 0], e.head_rotation_local[0, 0])
        change = math.atan2(math.sin(angle(after)-angle(before)), math.cos(angle(after)-angle(before)))
        b, a = list(before.packet["depths_mm"]), list(after.packet["depths_mm"])
        for exposure, cells in ((before, b), (after, a)):
            # A level sensor translating over a floor sees the same floor
            # depth. Those rays measure height, not forward displacement.
            for i, point in enumerate(exposure.ends):
                if point[2] < .025:
                    cells[i] = None
            for peer in self.profiles:
                if peer == robot:
                    continue
                track = self.trackers[robot].predict(peer, exposure.at_s)
                mask = peer_return_mask(exposure.origins, exposure.ends, track,
                    frame_id=robot+"-native", frame_epoch="mission-1", clock_id=CLOCK, at_s=exposure.at_s,
                    radius_m=max(self.profiles[peer].body_half_extents_m[:2])+.06,
                    height_m=2*self.profiles[peer].body_half_extents_m[2])
                for i, valid in enumerate(mask["static_mask"]):
                    if not valid:
                        cells[i] = None
        measured = self.bridge.gait_delta(b, a, change)
        if measured is None:
            return after, dict(result, reason="insufficient_consistent_static_range_motion")
        if abs(measured-delta[0]) > max(.12, .8*abs(delta[0])):
            return after, dict(result, reason="range_motion_conflicts_with_command_prior", measured_m=measured)
        pose = self.poses[robot]
        prior = max(.015**2, float(np.linalg.eigvalsh(pose.covariance[:2, :2])[-1]))
        # The sensor producer is a heuristic contraction, not wheel odometry.
        # Its conservative uncertainty never collapses from reused wall rays.
        measurement_var = .025**2
        weight = prior/(prior+measurement_var)
        correction = (measured-delta[0])*weight
        pose.T[:3, 3] += np.asarray(before.pose["T_frame_body"])[:3, 0]*correction
        pose.covariance[:2, :2] = np.eye(2)*max(measurement_var, prior*(1-weight))
        pose.version += 1
        corrected = self.make_scan(after.packet)
        return corrected, dict(result, accepted=True, measured_m=float(measured),
                               correction_m=float(correction), sigma_m=math.sqrt(measurement_var))

    def refine_native_pose(self, exposure, *, max_translation_m=.12, max_yaw_deg=4.):
        """Use older native range surfaces to correct observable pose drift.

        Candidate motion is bounded by the uncertain odometry prior. Plane
        normals come from previous measured endpoints; a disjoint quarter of
        this exposure validates improvement. Null directions of the normal
        Jacobian are left unchanged. This is local odometry, not shared-map
        admission, and never receives fixture poses or a peer origin.
        """
        if exposure.admitted:
            raise ValueError("native_pose_correction_requires_unadmitted_scan")
        robot, world = exposure.robot, self.worlds[exposure.robot]
        result = dict(accepted=False, source="observed_native_point_to_plane")
        reference = self.overlays[robot].points()
        if reference.ndim != 2 or len(reference) < 120:
            return exposure, dict(result, reason="native_reference_not_yet_observable")
        valid = exposure.valid.copy()
        for peer in self.profiles:
            if peer == robot:
                continue
            track = self.trackers[robot].predict(peer, exposure.at_s)
            mask = peer_return_mask(exposure.origins, exposure.ends, track,
                frame_id=robot+"-native", frame_epoch="mission-1", clock_id=CLOCK, at_s=exposure.at_s,
                radius_m=max(self.profiles[peer].body_half_extents_m[:2])+.06,
                height_m=2*self.profiles[peer].body_half_extents_m[2])
            valid &= mask["static_mask"]
        points = exposure.ends[valid]
        if len(points) < 24:
            return exposure, dict(result, reason="insufficient_static_pose_observations")
        tree = cKDTree(reference)
        body = np.asarray(exposure.pose["T_frame_body"])
        pivot = body[:3, 3]
        heading_free = not self.profiles[robot].has_imu
        radii = np.linalg.norm(points[:, :2]-pivot[:2], axis=1)
        radius = max(.35, float(np.sqrt(np.mean(radii**2))))

        def planes(moved):
            distance, indices = tree.query(moved, k=9)
            use, normals, centers = [], [], []
            for i, (d, ix) in enumerate(zip(distance, indices)):
                if d[0] > .24 or d[-1] > .55:
                    continue
                patch = reference[ix]
                center = patch.mean(axis=0)
                _, singular, axes = np.linalg.svd(patch-center, full_matrices=False)
                if singular[1] < .018 or singular[2] > .30*singular[1]:
                    continue
                use.append(i)
                normals.append(axes[-1])
                centers.append(center)
            return np.asarray(use, int), np.asarray(normals), np.asarray(centers)

        order = np.random.default_rng(exposure.packet["sequence"]+8191).permutation(len(points))
        withheld, train = order[:len(order)//4], order[len(order)//4:]
        initial_ix, initial_n, initial_c = planes(points[withheld])
        if len(initial_ix) < 6:
            return exposure, dict(result, reason="no_independent_pose_validation_surfaces")
        initial_residual = np.sum((points[withheld][initial_ix]-initial_c)*initial_n, axis=1)
        initial_rms = float(np.sqrt(np.mean(initial_residual**2)))
        delta, rank = np.zeros(4), 0
        for _ in range(8):
            R = yaw_rotation(delta[3])
            moved = (points[train]-pivot) @ R.T + pivot + delta[:3]
            ix, normals, centers = planes(moved)
            if len(ix) < 16:
                return exposure, dict(result, reason="insufficient_planar_pose_support")
            rel = moved[ix]-pivot-delta[:3]
            yaw = (-normals[:, 0]*rel[:, 1]+normals[:, 1]*rel[:, 0])/radius
            if not heading_free:
                yaw[:] = 0.
            J = np.column_stack([normals, yaw])
            residual = np.sum((moved[ix]-centers)*normals, axis=1)
            weights = 1./np.sqrt(1.+(residual/.035)**2)
            A, b = J*weights[:, None], -residual*weights
            u, singular, vt = np.linalg.svd(A, full_matrices=False)
            supported = singular > max(.5, .10*singular[0])
            rank = int(supported.sum())
            if rank < 2:
                return exposure, dict(result, reason="pose_direction_unobservable")
            increment = vt[supported].T @ ((u[:, supported].T@b)/singular[supported])
            increment[3] /= radius
            delta += increment
            if np.linalg.norm(delta[:3]) > max_translation_m or abs(delta[3]) > math.radians(max_yaw_deg):
                return exposure, dict(result, reason="native_pose_candidate_outside_odometry_bound")
            if max(abs(increment)) < 1e-5:
                break
        R = yaw_rotation(delta[3])
        moved = (points[withheld]-pivot) @ R.T+pivot+delta[:3]
        ix, normals, centers = planes(moved)
        if len(ix) < max(6, math.ceil(.7*len(initial_ix))):
            return exposure, dict(result, reason="native_pose_candidate_lost_withheld_support")
        rms = float(np.sqrt(np.mean(np.sum((moved[ix]-centers)*normals, axis=1)**2)))
        if initial_rms < .006 or rms > min(.04, .80*initial_rms):
            return exposure, dict(result, reason="native_pose_correction_not_independently_better",
                                  before_rms_m=initial_rms, after_rms_m=rms)
        pose = self.poses[robot]
        pose.T[:3, 3] += delta[:3]
        if heading_free:
            pose.T[:3, :3] = R @ pose.T[:3, :3]
        # The native map and odometry share errors; do not collapse covariance
        # by counting its correlated surfaces as independent absolute fixes.
        pose.covariance += np.diag([.001**2, .001**2, math.radians(.01)**2])
        pose.version += 1
        corrected = self.make_scan(exposure.packet)
        result.update(accepted=True, correction_xyz_m=delta[:3].tolist(),
                      correction_yaw_deg=math.degrees(delta[3]), observable_rank=rank,
                      withheld_rays=len(ix), before_rms_m=initial_rms, after_rms_m=rms,
                      source_revision=world.revision, uncertainty="correlated_native_map_covariance_retained")
        self.pose_corrections.append(result)
        self.pose_corrections[:] = self.pose_corrections[-512:]
        self.counters["native_pose_corrections"] += 1
        return corrected, result

    @staticmethod
    def _clusters(points, indices, radius=.24):
        groups, remaining = [], set(indices)
        while remaining:
            selected = {remaining.pop()}
            todo = list(selected)
            while todo:
                i = todo.pop()
                near = {j for j in remaining if np.linalg.norm(points[i, :2]-points[j, :2]) < radius}
                remaining -= near
                selected |= near
                todo.extend(near)
            groups.append(sorted(selected))
        return groups

    @staticmethod
    def _appearance(exposure, zones):
        image = exposure.packet.get("image_gray")
        if image is None:
            return None
        from point_labels import pixel
        samples = []
        background = float(np.median(image))
        for zone in zones:
            depth = exposure.packet["depths_mm"][zone]
            if not depth:
                continue
            u, v = pixel(int(zone), float(depth)/1000)
            x, y = int(round(u/4)), int(round(v/4))
            if 2 <= x < image.shape[1]-2 and 2 <= y < image.shape[0]-2:
                samples.append(float(np.median(image[y-2:y+3, x-2:x+3]))-background)
        return float(np.median(samples)) if len(samples) >= 2 else None

    def acquire_slot(self, observer, peer, before, after, *, started_at_s, completed_at_s,
                     max_displacement_m=.65, slot_id=None, command_acknowledged=True,
                     completed=True, moving_peers=None):
        """Discover a peer from measured changes, then use the real sight producer.

        No peer pose or direction is required. Changed-zone proposals are only
        search basins; the existing range/RGB producer still qualifies a fix.
        More than one coherent moving object is ambiguous and is not identified.
        """
        self.slot_number += 1
        slot_id = slot_id or f"motion-slot-{self.slot_number}"
        event = dict(slot_id=slot_id, observer=observer, peer=peer, at_s=after.at_s, accepted=False)
        if before.robot != observer or after.robot != observer or observer == peer:
            raise ValueError("peer_slot_identity_mismatch")
        # Both camera and producer require a held sensor during the motion slot.
        held = np.linalg.norm(before.origins[0]-after.origins[0]) < .012
        held &= np.max(abs(before.head_rotation_local-after.head_rotation_local)) < .025
        if not held:
            return self._event(event, "observer_moved_during_peer_slot")
        b = np.array([d if d is not None else 0. for d in before.packet["depths_mm"]])
        a = np.array([d if d is not None else 0. for d in after.packet["depths_mm"]])
        visual = self.bridge.changed_zones(before.packet.get("image_gray"), after.packet.get("image_gray"))
        origin = after.origins[0]
        axis = after.head_rotation_local[:, 0]
        yaw = math.atan2(axis[1], axis[0])
        tilt = -math.degrees(math.atan2(axis[2], np.linalg.norm(axis[:2])))
        observer_pose = [origin[0], origin[1], yaw]
        # The producer assumes a level observer with yaw/tilt. A held roll adds
        # uncertainty rather than being supplied as perfect peer geometry.
        vertical = (after.ends[:, 2]-origin[2])
        plausible = after.valid & (a < 3300) & (a > 165) & (vertical > -.105) & (vertical < .13)
        changed = (b > 0) & ((b-a > 55) | ((abs(a-b) > 30) & np.isin(np.arange(64), list(visual))))
        groups = self._clusters(after.ends, np.flatnonzero(plausible & changed))
        vacated = np.flatnonzero(before.valid & after.valid & (a-b > 65))
        proposals = []
        for group in groups:
            end = np.median(after.ends[group, :2], axis=0)
            direction = end-origin[:2]
            end += .08*direction/max(.01, np.linalg.norm(direction))
            starts = []
            old = before.ends[group, :2]
            plausible_old = np.linalg.norm(old-end, axis=1) <= max_displacement_m+.20
            if plausible_old.any():
                start = np.median(old[plausible_old], axis=0)
                d = start-origin[:2]
                starts.append(start + .08*d/max(.01, np.linalg.norm(d)))
            for vg in self._clusters(before.ends, vacated):
                start = np.median(before.ends[vg, :2], axis=0)
                d = start-origin[:2]
                start += .08*d/max(.01, np.linalg.norm(d))
                if .035 < np.linalg.norm(end-start) <= max_displacement_m+.20:
                    starts.append(start)
            for start in starts:
                if not .035 < np.linalg.norm(end-start) <= max_displacement_m+.20:
                    continue
                fix = self.bridge.sight(before.packet["depths_mm"], after.packet["depths_mm"],
                    observer_pose, start, end, pan=0., tilt=tilt, visual=visual, uncertainty=.30)
                if fix is not None:
                    proposals.append((fix, start, end))
        if not proposals:
            return self._event(event, "no_supported_peer_motion_in_sensor_view")
        centers = np.array([fix.xy for fix, _, _ in proposals])
        if np.max(np.linalg.norm(centers-centers[0], axis=1)) > .30:
            return self._event(event, "ambiguous_moving_clusters")
        fix, start, end = max(proposals, key=lambda row: (row[0].visual, row[0].hits, -row[0].error))
        bounds = lambda scan: [max(0., scan.at_s-scan.packet["time_uncertainty_s"]),
                               scan.at_s+scan.packet["time_uncertainty_s"]]
        slot = dict(slot_id=slot_id, observer_id=observer, peer_id=peer,
            moving_peers=[peer] if moving_peers is None else moving_peers,
            observer_stationary=bool(held), command_acknowledged=command_acknowledged, completed=completed,
            clock_id=CLOCK, started_at_s=started_at_s, completed_at_s=completed_at_s,
            evidence_ids=[slot_id+":ack", slot_id+":completed"])
        capture = dict(sensor_id=after.packet["sensor_id"], sensor_boot_id=after.packet["sensor_boot_id"],
            sequence=after.packet["sequence"], clock_id=CLOCK, bounds_s=bounds(after),
            before=dict(sensor_boot_id=before.packet["sensor_boot_id"], sequence=before.packet["sequence"],
                        bounds_s=bounds(before)))
        # Height remains a model prior for an observed silhouette, not a known
        # fixture body center. Its uncertainty includes the full chassis band.
        z = self.profiles[peer].initial_body_height_m
        h = self.profiles[peer].body_half_extents_m[2]
        adapted = bridge_fix_observation(fix, after.pose, slot=slot, capture=capture,
                                         height_interval_m=(max(-.05, z-h), z+h))
        if not adapted["valid"]:
            return self._event(event, adapted["reason"])
        result = self.trackers[observer].observe(adapted["observation"], after.pose, now_s=after.at_s)
        event.update(accepted=bool(result.get("accepted", False)), reason=result.get("reason", "observed_peer"),
            measurement=adapted["observation"], track=result, visual=bool(fix.visual), hits=int(fix.hits),
            measured_start_xy=np.asarray(start).tolist(), measured_end_xy=np.asarray(fix.xy).tolist(),
            identity_method=adapted["observation"]["identity"]["method"],
            eligible_for_body_origin_alignment=False)
        if result.get("accepted", False):
            close = (np.linalg.norm(after.ends[:, :2]-np.asarray(fix.xy), axis=1) < .22) & plausible
            self.identity_bindings[observer, peer] = dict(evidence_id=slot_id,
                sensor_boot_id=after.packet["sensor_boot_id"], established_at_s=after.at_s,
                camera_contrast=self._appearance(after, np.flatnonzero(close)))
            self.counters["peer_fixes"] += 1
            self.counters["visual_peer_fixes"] += int(fix.visual)
            # The exact after exposure has just been identified from real
            # motion evidence. Earlier vacated returns are associated only
            # where a farther later ray actually witnesses their disappearance.
            identified_after = after.valid & plausible & changed & (
                np.linalg.norm(after.ends[:, :2]-np.asarray(fix.xy), axis=1) < .23)
            identified_before = before.valid & after.valid & (a-b > 65) & (
                np.linalg.norm(before.ends[:, :2]-np.asarray(start), axis=1) < .23)
            for exposure, selected, phase in ((before, identified_before, "observed_vacated_before"),
                                               (after, identified_after, "identified_after")):
                self.overlays[observer].identify_exposure(exposure.packet["sequence"], np.flatnonzero(selected),
                    slot_id=slot_id, observation_id=adapted["observation"]["id"], at_s=after.at_s, phase=phase)
        self.peer_events.append(event)
        self.peer_events[:] = self.peer_events[-512:]
        return event

    def track_observed_peer(self, observer, peer, exposure):
        """Refresh a bound peer from actual range clusters during a long motion.

        This is tracking after an exclusive-slot identification, not a second
        identity producer. Missing, old, rebooted or ambiguous evidence requests
        reacquisition; it never creates a position at the prediction itself.
        """
        event = dict(observer=observer, peer=peer, at_s=exposure.at_s, accepted=False)
        self.counters["continuity_attempts"] += 1
        def reject(reason):
            event.update(reason=reason, reacquire=True, local_mapping_allowed=True)
            self.tracking_events.append(event)
            self.tracking_events[:] = self.tracking_events[-512:]
            return event
        if exposure.robot != observer:
            raise ValueError("tracking_exposure_observer_mismatch")
        binding = self.identity_bindings.get((observer, peer))
        track = self.trackers[observer].predict(peer, exposure.at_s)
        if (not binding or not track.get("valid") or track.get("age_s", math.inf) > 1.5
                or track.get("sigma_m", math.inf) > .45):
            return reject("identified_peer_requires_motion_slot_reacquisition")
        if exposure.packet["sensor_boot_id"] != binding["sensor_boot_id"]:
            return reject("peer_identity_continuity_sensor_reboot")
        center = np.asarray(track["position_m"])
        origin = exposure.origins[0]
        points = exposure.ends.copy()
        directions = points[:, :2]-origin[:2]
        lengths = np.maximum(.01, np.linalg.norm(directions, axis=1))
        points[:, :2] += .08*directions/lengths[:, None]
        profile = self.profiles[peer]
        radius = min(.70, max(profile.body_half_extents_m[:2])+.08+3*track["sigma_m"])
        # Reject the supporting floor and points well above the chassis. This
        # is an explicit chassis-height prior, not a known fixture silhouette.
        height = 2*profile.body_half_extents_m[2]
        valid = (exposure.valid & (points[:, 2] > .012) &
                 (points[:, 2] < center[2]+height+.035) &
                 (np.linalg.norm(points[:, :2]-center[:2], axis=1) < radius))
        groups = self._clusters(points, np.flatnonzero(valid), radius=.18+max(profile.body_half_extents_m[:2]))
        candidates = []
        for group in groups:
            if len(group) < 2:
                continue
            cloud = points[group]
            location = np.median(cloud[:, :2], axis=0)
            span = np.ptp(cloud[:, :2], axis=0)
            if max(span) > 2*max(profile.body_half_extents_m[:2])+.13:
                continue
            appearance = self._appearance(exposure, group)
            if (binding.get("camera_contrast") is not None and appearance is not None
                    and abs(appearance-binding["camera_contrast"]) > 45.):
                continue
            error = .065+.045*np.linalg.norm(location-origin[:2])
            covariance = np.asarray(track["covariance_xy_m2"])+np.eye(2)*error**2
            residual = location-center[:2]
            score = float(residual @ np.linalg.solve(covariance, residual))
            if score <= 9.:
                candidates.append((score, location, float(error), group))
        if not candidates:
            return reject("no_observed_cluster_within_peer_prediction")
        candidates.sort(key=lambda row: row[0])
        best = candidates[0]
        if any(np.linalg.norm(other[1]-best[1]) > .16 and other[0] <= best[0]+4.
               for other in candidates[1:]):
            return reject("ambiguous_peer_continuity_clusters")
        _, xy, error, group = best
        point = np.r_[xy, center[2]]
        T = np.asarray(exposure.pose["T_frame_body"])
        covariance = np.diag([error**2, error**2, track["z_variance_m2"]])
        observation = dict(id=exposure.exposure_id+":peer:"+peer, observer_id=observer, peer_id=peer,
            sensor_id=exposure.packet["sensor_id"], sensor_boot_id=exposure.packet["sensor_boot_id"],
            sequence=exposure.packet["sequence"], clock_id=CLOCK, observed_at_s=exposure.at_s,
            time_uncertainty_s=exposure.packet["time_uncertainty_s"], coordinate_frame="body",
            position_reference="observed_centroid", position_m=(T[:3, :3].T@(point-T[:3, 3])).tolist(),
            covariance_m2=(T[:3, :3].T@covariance@T[:3, :3]).tolist(),
            identity=dict(confirmed=True, candidates=[peer], evidence_id=binding["evidence_id"],
                          method="continuous_range_cluster_after_exclusive_motion_slot"),
            dependencies=[binding["evidence_id"], *track["evidence_ids"][-2:]],
            producer="cooperative_mission:track_observed_peer",
            uncertainty_qualification="observed_range_centroid_with_bounded_identity_continuity")
        result = self.trackers[observer].observe(observation, exposure.pose, now_s=exposure.at_s)
        event.update(accepted=bool(result.get("accepted", False)), reason=result.get("reason", "observed_peer_continuity"),
                     track=result, hits=len(group), measurement=observation,
                     eligible_for_body_origin_alignment=False)
        self.tracking_events.append(event)
        self.tracking_events[:] = self.tracking_events[-512:]
        self.counters["continuity_fixes"] += int(event["accepted"])
        return event

    def _event(self, event, reason):
        event["reason"] = reason
        self.peer_events.append(event)
        self.peer_events[:] = self.peer_events[-512:]
        return event

    def admit_scan(self, exposure, *, capture_ready=True):
        if not capture_ready:
            self.counters["unsettled"] += 1
            return dict(accepted=False, reason="sensor_not_settled", exposure=exposure)
        if exposure.exposure_id in self.accepted_exposures:
            return dict(accepted=False, reason="duplicate_exposure", exposure=exposure)
        robot = exposure.robot
        count = sum(row[2] for row in self.worlds[robot].submaps(self.worlds[robot].revision) if row[0] == robot)
        if count >= self.max_keyframes_per_robot:
            self.counters["keyframe_backpressure"] += 1
            return dict(accepted=False, reason="native_keyframe_evidence_backpressure", exposure=exposure)
        static = np.ones(64, bool)
        masks = []
        for peer in self.profiles:
            if peer == robot:
                continue
            track = self.trackers[robot].predict(peer, exposure.at_s)
            mask = peer_return_mask(exposure.origins, exposure.ends, track,
                frame_id=robot+"-native", frame_epoch="mission-1", clock_id=CLOCK, at_s=exposure.at_s,
                radius_m=max(self.profiles[peer].body_half_extents_m[:2])+.06,
                height_m=2*self.profiles[peer].body_half_extents_m[2])
            static &= np.asarray(mask["static_mask"])
            masks.append(mask)
        use = exposure.valid & static
        self.masked_zones += int(np.sum(exposure.valid & ~static))
        if not use.any():
            return dict(accepted=False, reason="no_static_valid_returns", exposure=exposure, masks=masks,
                        valid=use, peer_mask=~static, origins=exposure.origins[use], ends=exposure.ends[use])
        previous = self.keyframe_state.get(robot)
        fresh_view = True
        if previous is not None:
            distance = float(np.linalg.norm(exposure.origins[0]-previous["origin"]))
            rotation = previous["rotation"].T @ exposure.head_rotation_local
            angle = math.degrees(math.acos(float(np.clip((np.trace(rotation)-1)/2, -1., 1.))))
            fresh_view = distance >= .02 or angle >= 3.
            new_zones = bool(np.any(use & ~previous["valid_union"]))
            heartbeat = exposure.at_s-previous["at_s"] >= 5.
            if not (fresh_view or new_zones or heartbeat):
                self.counters["keyframe_redundant"] += 1
                return dict(accepted=False, reason="unchanged_view_keyframe_filtered", exposure=exposure,
                            valid=use, peer_mask=~static, masks=masks)
        packet = exposure.packet
        frame = dict(key=packet["sequence"], pose=exposure.pose["T_frame_body"],
            origins=exposure.origins_body[use].tolist(), ends=exposure.ends_body[use].tolist(),
            zones=np.flatnonzero(use).tolist(), observed_at=exposure.at_s,
            sensor=packet["sensor_id"], boot=packet["sensor_boot_id"],
            capture_us=round(exposure.at_s*1e6), sequence=packet["sequence"],
            angular_status="modeled_acquisition_orientation", acquisition_id=exposure.exposure_id,
            depths_m=[float(packet["depths_mm"][i])/1000 for i in np.flatnonzero(use)],
            pose_uncertainty=exposure.pose["covariance_xy_yaw"],
            projection_qualification="modeled_native_sensor_exposure_not_hardware_calibration")
        native_revision = self.worlds[robot].put_frames(robot, self.map_ids[robot], [frame])
        invalidated = self.overlays[robot].observe_frame(frame, native_revision)
        self.accepted_exposures.add(exposure.exposure_id)
        self.keyframe_state[robot] = dict(origin=exposure.origins[0].copy(),
            rotation=exposure.head_rotation_local.copy(), at_s=exposure.at_s,
            valid_union=use.copy() if fresh_view else previous["valid_union"] | use)
        exposure.admitted, exposure.static_mask = True, static
        self._ensure_atlas()
        return dict(accepted=True, exposure=exposure, origins=exposure.origins[use],
                    ends=exposure.ends[use], valid=use, peer_mask=~static,
                    local_frame_id=robot+"-native", masks=masks,
                    current_surface_invalidations=len(invalidated),
                    current_surface_overlay_revision=self.overlays[robot].revision)

    def _ensure_atlas(self):
        if self.atlas is not None or self.worlds["rover"].revision == 0:
            return
        manifest = dict(world_id="cooperative-room", resolution_m=.10,
            sources=[dict(robot_id=r, world_id=w.world_id, world_db=str(self.root/(r+".db")),
                          registration="local_reference") for r, w in self.worlds.items()],
            local_reference=dict(robot_id="rover", world_id="rover-native", map_id=self.map_ids["rover"],
                                 revision=self.worlds["rover"].revision))
        path = self.root/"room.json"
        path.write_text(json.dumps(manifest, indent=2))
        self.atlas = RoomAtlas(path, "rover", self.root/"rover.db", "rover-native")

    def try_register(self, robot="spider"):
        self._ensure_atlas()
        if self.atlas is None:
            return dict(qualified=False, reason="reference_has_no_observations")
        mid = self.map_ids[robot]
        existing = self.atlas.submap_transform(robot, mid)
        if existing is not None:
            return dict(qualified=True, reason="already_qualified", T_room_native=existing)
        world = self.worlds[robot]
        source = self.overlays[robot].points().tolist()
        revision, reference = self.atlas.reference_surface((robot, mid))
        current_reference = []
        for owner, overlay in self.overlays.items():
            if owner == robot:
                continue
            placed = self.atlas.submap_transform(owner, self.map_ids[owner], revision)
            if placed is not None:
                current_reference.extend(transform_points(placed, overlay.points()).tolist())
        reference = current_reference
        # The original descriptor proposal is cheap and can qualify dense
        # matching observations immediately. Sparse heterogeneous grids use
        # their independently observed surface patches before spending a full
        # correlative search on endpoint sampling that cannot meet the gate.
        evidence = room_overlap(source, reference)
        patch_evidence = None
        if evidence is None and len(source) >= 64 and len(reference) >= 64:
            patches, patch_evidence = self.reference_patches(exclude_robot=robot)
            if len(patches) >= 64:
                evidence = geometry_overlap(source, patches, reference_is_derived_surface=True)
                if evidence is not None:
                    evidence["independent_reference_surface"] = patch_evidence
            if evidence is None:
                evidence = geometry_overlap(source, reference)
        result = dict(robot=robot, source_revision=world.revision, reference_revision=revision,
                      source_points=len(source), reference_points=len(reference), qualified=bool(evidence))
        if patch_evidence is not None:
            result["derived_reference_surface"] = patch_evidence
        if not evidence:
            result["reason"] = "independent_geometry_not_yet_qualified"
        else:
            evidence["reference_sources"] = self.atlas.reference_witnesses(revision, (robot, mid))
            if not evidence["reference_sources"]:
                result.update(qualified=False, reason="independent_reference_missing")
            else:
                evidence["peer_tracking_support"] = [e["measurement"]["id"] for e in self.peer_events if e["accepted"]]
                evidence["peer_centroids_did_not_supply_registration"] = True
                evidence["current_surface_overlay_revisions"] = {r:o.revision for r,o in self.overlays.items()}
                self.atlas.local_frame.save(robot, mid, world.revision, revision, evidence)
                placed = self.atlas.submap_transform(robot, mid)
                result.update(qualified=placed is not None, evidence=evidence, T_room_native=placed,
                              reason="independent_geometry_qualified" if placed is not None else "admission_deferred")
        self.registration_attempts.append(result)
        return result

    def reference_patches(self, *, exclude_robot, spacing_m=.035, max_points=80000):
        """Densify only observed, locally planar adjacent independent zones.

        This is a reference surface representation, not invented observations.
        Four measured neighboring rays must agree on a plane. Missing zones,
        large edges and depth discontinuities leave holes. Raw source holdouts
        are never interpolated or used to create their own reference patches.
        Original native source revisions are retained as admission witnesses.
        """
        cells, patterns, revisions = {}, {}, {}
        quads = frames = rejected = 0
        if self.atlas is None:
            return np.empty((0, 3)), dict(points=0, quads=0)
        for robot, world in self.worlds.items():
            if robot == exclude_robot:
                continue
            registration = self.atlas.submap_transform(robot, self.map_ids[robot])
            if registration is None:
                continue
            revisions[robot] = world.revision
            for frame in self.overlays[robot].frames():
                points, depth, valid = np.zeros((64, 3)), np.zeros(64), np.zeros(64, bool)
                zones = np.asarray(frame["zones"], int)
                points[zones] = transform_points(np.asarray(registration) @ np.asarray(frame["pose"]), frame["ends"])
                depth[zones], valid[zones] = frame["depths_m"], True
                accepted_frame = False
                for row in range(7):
                    for column in range(7):
                        a = row*8+column
                        ids = [a, a+1, a+8, a+9]
                        if not valid[ids].all():
                            continue
                        quad, z = points[ids], depth[ids]
                        longest = max(np.linalg.norm(quad[i]-quad[j]) for i in range(4) for j in range(i))
                        _, singular, axes = np.linalg.svd(quad-quad.mean(axis=0), full_matrices=False)
                        plane_error = np.max(abs((quad-quad.mean(axis=0)) @ axes[-1]))
                        if (longest > .8 or np.ptp(z) > .12+.18*min(z) or singular[1] < .008
                                or plane_error > .018+.005*min(z)):
                            rejected += 1
                            continue
                        quads += 1
                        accepted_frame = True
                        for tri in (quad[[0, 1, 2]], quad[[1, 3, 2]]):
                            n = max(1, math.ceil(longest/spacing_m))
                            if n not in patterns:
                                patterns[n] = np.array([(i/n, j/n) for i in range(n+1) for j in range(n+1-i)])
                            uv = patterns[n]
                            samples = tri[0]+uv[:, :1]*(tri[1]-tri[0])+uv[:, 1:]*(tri[2]-tri[0])
                            keys = np.floor(samples/spacing_m).astype(int)
                            for key, point in zip(keys, samples):
                                identity = tuple(key)
                                if len(cells) < max_points or identity in cells:
                                    cells.setdefault(identity, point)
                frames += int(accepted_frame)
        evidence = dict(method="adjacent_measured_zone_planar_reference_patches", points=len(cells),
            quads=quads, native_frames=frames, rejected_discontinuous_or_nonplanar_quads=rejected,
            source_revisions=revisions, spacing_m=spacing_m, source_holdouts="actual_uninterpolated_beam_centers",
            current_surface_overlay_revisions={r:self.overlays[r].revision for r in revisions},
            missing_data_policy="leave_open", subzone_geometry="unresolved", changes_native_maps=False)
        return np.asarray(list(cells.values())).reshape(-1, 3), evidence

    def shared_snapshot(self):
        if self.atlas is None:
            return dict(available=False)
        graph = SimpleNamespace(world=self.worlds["rover"], location=lambda: dict(valid=False))
        snapshot = self.atlas.read("robot.world.read", {}, graph)
        snapshot["current_surface_overlay"] = dict(
            scope="mission_current_mesh_and_registration_selection",
            sources={r:o.summary() for r,o in self.overlays.items()}, historical_native_product_preserved=True)
        return snapshot

    def mesh(self, *, overlay_revisions=None):
        if self.atlas is None:
            return dict(available=False, faces=[], vertices=[], sources=[])
        revision = self.atlas.revision
        mesh = ScanSurfaceMesh(self.atlas.world_id, self.atlas.survey_revision)
        for robot, world in self.worlds.items():
            placed = self.atlas.submap_transform(robot, self.map_ids[robot], revision)
            if placed is None:
                continue
            requested = None if overlay_revisions is None else overlay_revisions.get(robot, 0)
            for frame in self.overlays[robot].frames(overlay_revision=requested):
                # Retain full original zone
                # indices so no triangles bridge missing or peer-masked rays.
                zones = np.asarray(frame["zones"], int)
                points, depths, valid = np.zeros((64, 3)), np.zeros(64), np.zeros(64, bool)
                points[zones] = transform_points(np.asarray(placed) @ np.asarray(frame["pose"]), frame["ends"])
                depths[zones], valid[zones] = frame["depths_m"], True
                mesh.add(points=points, depths=depths, valid=valid, peer_mask=np.zeros(64, bool),
                    registration=dict(status="qualified", source_id=robot, frame_id=self.atlas.world_id,
                                      epoch=self.atlas.survey_revision, revision=world.revision),
                    exposure_id=frame["acquisition_id"])
        result = mesh.export()
        result["room_revision"] = revision
        result["current_surface_overlay_revisions"] = {
            r:o.revision if overlay_revisions is None else overlay_revisions.get(r,0) for r,o in self.overlays.items()}
        return result

    def summary(self):
        return dict(producer_source=self.producer_source, peer_slots=self.slot_number,
            **self.counters,
            static_exposures=len(self.accepted_exposures), masked_zones=self.masked_zones,
            native_revisions={r: w.revision for r, w in self.worlds.items()},
            current_surface_overlays={r:o.summary() for r,o in self.overlays.items()},
            registration_attempts=self.registration_attempts,
            initial_gauges="independent_local_origins_no_fixture_alignment",
            native_keyframe_policy=dict(translation_m=.02, rotation_deg=3., new_valid_zones=True,
                heartbeat_s=5., maximum_per_robot=self.max_keyframes_per_robot,
                retained_peer_events=len(self.peer_events), retained_tracking_events=len(self.tracking_events),
                raw_rgb_archived=False, previous_accepted_frames_unchanged=True),
            peer_identity="exclusive_completed_motion_slot_range_rgb",
            mapping_admission="existing_room_overlap_held_out_geometry_and_ambiguity_checks")

    def close(self):
        if self.atlas:
            self.atlas.close()
        for world in self.worlds.values():
            world.close()
