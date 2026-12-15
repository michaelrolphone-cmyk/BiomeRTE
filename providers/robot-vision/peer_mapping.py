"""Capture-time peer tracking and *candidate* registration for cooperative scans.

All distances are metres. Body axes are forward/left/up; optical axes are
right/down/forward. ``T_A_B`` maps B into A. Times must already be expressed in
one explicitly named acquisition clock; receiver wall time is not a substitute.

This module does not identify robots in images or send commands. An observation
requires a uniquely bound identity and a measured 3-D position with uncertainty.
An unclassified ToF blob or bearing alone can guide a search elsewhere, but is not
a metric peer fix. The camera-equipped rover can provide an identified fix of
the camera-free spider. Synthetic evidence is labelled by its caller.

PeerTracker keeps bounded sufficient statistics, not raw sensor recordings.
Unknown cross-correlation is handled conservatively by covariance intersection.
Loss of the peer requests reacquisition; it does not disable local mapping.
Map candidates need independently checked room surfaces before atlas admission.
"""
from __future__ import annotations

from collections import OrderedDict, deque
from itertools import combinations
import hashlib
import json
import math

import numpy as np

from navigation_frames import rigid_transform


def _number(value, name, low=None, high=None):
    if (type(value) not in (int, float) or not math.isfinite(value)
            or (low is not None and value < low) or (high is not None and value > high)):
        raise ValueError(name)
    return float(value)


def _name(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError(name)
    return value


def _cov(value, size, name, *, semidefinite=False):
    p = np.asarray(value, dtype=float)
    if p.shape != (size, size) or not np.isfinite(p).all() or not np.allclose(p, p.T, atol=1e-10):
        raise ValueError(name)
    if np.linalg.eigvalsh(p)[0] < (-1e-12 if semidefinite else 1e-12):
        raise ValueError(name)
    return (p + p.T) / 2


def _dependencies(row):
    ids = row.get("dependencies", [])
    if not isinstance(ids, list) or len(ids) > 64:
        raise ValueError("invalid_peer_dependencies")
    return {_name(v, "invalid_peer_dependency") for v in ids}


def _pose(row):
    for key in ("robot_id", "frame_id", "frame_epoch", "clock_id", "evidence_id"):
        _name(row.get(key), "peer_pose_" + key)
    stamp = _number(row.get("observed_at_s"), "peer_pose_capture_time", 0)
    error = _number(row.get("time_uncertainty_s"), "peer_pose_clock_uncertainty", 0, 1)
    matrix = np.asarray(rigid_transform(row.get("T_frame_body")))
    p = _cov(row.get("covariance_xy_yaw"), 3, "peer_pose_covariance")
    deps = _dependencies(row) | {row["evidence_id"]}
    return matrix, p, stamp, error, deps


def _unavailable(reason):
    return dict(valid=False, status="unavailable", reason=reason,
                reacquire=True, local_mapping_allowed=True)


def project_peer(observation, observer_pose, *, now_s, mount=None,
                 max_age_s=1., max_pair_skew_s=.15, max_relative_speed_mps=1.):
    """Project one identified peer point at exposure time into the observer's map.

    Observation: id, observer_id, peer_id, sensor_id, sensor_boot_id, capture_us
    (or a boot-scoped sequence when the native timestamp is unavailable),
    clock_id, observed_at_s, time_uncertainty_s, coordinate_frame (body/optical),
    position_reference (body_origin/observed_centroid), position_m (3),
    covariance_m2 (3x3), and identity {confirmed, candidates, evidence_id, method}.
    observer_pose: robot_id, frame_id, frame_epoch, clock_id, observed_at_s,
    time_uncertainty_s, T_frame_body (4x4), covariance_xy_yaw (3x3), evidence_id.
    Optional dependencies identify evidence already used in a pose estimate.

    Optical measurements also require mount {T_body_sensor, revision,
    evidence_id, position_covariance_m2, angular_variance_rad2, dynamic}.
    A dynamic head additionally supplies clock_id and observed_at_s at this
    exposure. Angular mount uncertainty is an isotropic small-angle variance.
    The full body rotation, including a pitching spider, is applied before XY
    tracking. Unknown body height variance remains a caller's measurement bound.
    """
    try:
        now = _number(now_s, "peer_now", 0)
        speed = _number(max_relative_speed_mps, "peer_relative_speed", 0)
        max_age = _number(max_age_s, "peer_max_age", 0)
        skew_limit = _number(max_pair_skew_s, "peer_max_skew", 0)
        for key in ("id", "observer_id", "peer_id", "sensor_id", "sensor_boot_id", "clock_id"):
            _name(observation.get(key), "peer_observation_" + key)
        peer, observer = observation["peer_id"], observation["observer_id"]
        if peer == observer or observer_pose.get("robot_id") != observer:
            raise ValueError("peer_observer_identity_mismatch")
        identity = observation.get("identity") or {}
        if (identity.get("confirmed") is not True or identity.get("candidates") != [peer]
                or not identity.get("evidence_id") or not identity.get("method")):
            raise ValueError("peer_identity_ambiguous")
        _name(identity["evidence_id"], "peer_identity_evidence")
        _name(identity["method"], "peer_identity_method")
        if observation.get("position_reference") not in ("body_origin", "observed_centroid"):
            raise ValueError("peer_position_reference_unknown")
        native_counter = "capture_us" if "capture_us" in observation else "sequence"
        if type(observation.get(native_counter)) is not int or observation[native_counter] < 0:
            raise ValueError("peer_native_capture_time")
        stamp = _number(observation.get("observed_at_s"), "peer_capture_time", 0)
        error = _number(observation.get("time_uncertainty_s"), "peer_clock_uncertainty", 0, 1)
        if stamp - error > now or now - stamp + error > max_age:
            raise ValueError("peer_observation_stale_or_future")
        T, P, pose_stamp, pose_error, deps = _pose(observer_pose)
        if observer_pose["clock_id"] != observation["clock_id"]:
            raise ValueError("peer_capture_clocks_differ")
        skew = abs(pose_stamp - stamp)
        if max(0., skew-error-pose_error) > skew_limit:
            raise ValueError("peer_pose_not_paired_at_capture")
        point = np.asarray(observation.get("position_m"), dtype=float)
        if point.shape != (3,) or not np.isfinite(point).all():
            raise ValueError("peer_metric_position_required")
        covariance = _cov(observation.get("covariance_m2"), 3, "peer_position_covariance")
        deps |= _dependencies(observation) | {observation["id"]}
        if observation.get("coordinate_frame") == "optical":
            if not isinstance(mount, dict):
                raise ValueError("peer_optical_mount_required")
            if type(mount.get("revision")) is not int or mount["revision"] < 1:
                raise ValueError("peer_mount_revision_required")
            deps.add(_name(mount.get("evidence_id"), "peer_mount_evidence"))
            B = np.asarray(rigid_transform(mount.get("T_body_sensor")))
            mount_p = _cov(mount.get("position_covariance_m2"), 3,
                           "peer_mount_position_covariance", semidefinite=True)
            angular = _number(mount.get("angular_variance_rad2"), "peer_mount_angular_variance", 0)
            if type(mount.get("dynamic")) is not bool:
                raise ValueError("peer_mount_motion_unspecified")
            if mount["dynamic"] and (mount.get("clock_id") != observation["clock_id"] or
                    abs(_number(mount.get("observed_at_s"), "peer_mount_time", 0)-stamp) > 1e-6):
                raise ValueError("peer_dynamic_mount_not_at_exposure")
            q = B[:3, :3] @ point
            cross = np.array([[0., -q[2], q[1]], [q[2], 0., -q[0]], [-q[1], q[0], 0.]])
            covariance = B[:3, :3] @ covariance @ B[:3, :3].T + mount_p + angular * cross @ cross.T
            point = q + B[:3, 3]
        elif observation.get("coordinate_frame") != "body":
            raise ValueError("peer_observation_frame_unknown")
        q = T[:3, :3] @ point
        point = q + T[:3, 3]
        covariance = T[:3, :3] @ covariance @ T[:3, :3].T
        J = np.array([[1., 0., -q[1]], [0., 1., q[0]]])
        covariance[:2, :2] += J @ P @ J.T
        # A timing interval is a position bound, not proof that two devices share
        # a native monotonic counter. Their named acquisition clock must match.
        covariance += np.eye(3) * (speed * (skew + error + pose_error))**2
        return dict(schema="robot.peer.observation/1", valid=True, status="measured",
            observer_id=observer, peer_id=peer, frame_id=observer_pose["frame_id"],
            frame_epoch=observer_pose["frame_epoch"], clock_id=observation["clock_id"],
            observed_at_s=stamp, time_uncertainty_s=error+pose_error,
            position_reference=observation["position_reference"], position_m=point.tolist(),
            covariance_m2=covariance.tolist(), covariance_xy_m2=covariance[:2, :2].tolist(),
            exposure_key=[observer, observation["sensor_id"], observation["sensor_boot_id"],
                          native_counter, observation[native_counter], peer],
            evidence_id=observation["id"], dependency_ids=sorted(deps),
            identity_evidence=dict(identity), mount_revision=(mount or {}).get("revision"),
            uncertainty_qualification=observation.get("uncertainty_qualification", "caller_supplied"),
            producer=observation.get("producer"))
    except (ValueError, TypeError, KeyError, np.linalg.LinAlgError) as error:
        return _unavailable(str(error))


def bridge_fix_observation(fix, observer_pose, *, slot, capture, height_interval_m):
    """Adapt the existing console ``peer_fusion.Fix(xy,error,visual,hits)``.

    ``Fix.xy`` is already in the observer's native local map, and its scalar
    error is a range-dependent heuristic. It is a silhouette/centroid prior,
    not a measured peer body origin, orientation, or calibrated covariance.
    No tag is required: the existing producer associates range/RGB change with
    a reserved motion slot. The caller supplies evidence that this association
    was exclusive and completed, rather than labelling every moving blob a peer.

    slot: slot_id, observer_id, peer_id, moving_peers=[peer_id],
    observer_stationary=True, command_acknowledged=True, completed=True,
    clock_id, started_at_s, completed_at_s, evidence_ids (ack/completion IDs).
    capture: sensor_id, sensor_boot_id, sequence, clock_id, bounds_s=[lo,hi],
    before={sensor_boot_id,sequence,bounds_s}. Bounds use the same named host
    acquisition clock as the observer pose; receipt-minus-upper-age is only a
    lower bound. The earlier exposure precedes motion and the later one follows
    completion in the same boot. height_interval_m is the explicit silhouette
    height band in the local map. Its midpoint and width remain model priors.

    Return ``observation`` for PeerTracker.observe, with qualification retained
    for consumers. This adapter does not change or install the console bridge.
    """
    try:
        T, _, _, _, _ = _pose(observer_pose)
        value = lambda name: fix.get(name) if isinstance(fix, dict) else getattr(fix, name)
        xy = np.asarray(value("xy"), float)
        if xy.shape != (2,) or not np.isfinite(xy).all():
            raise ValueError("bridge_peer_fix_xy")
        error = _number(value("error"), "bridge_peer_fix_error", .001, 2)
        visual, hits = value("visual"), value("hits")
        if type(visual) is not bool or type(hits) is not int or not 1 <= hits <= 64:
            raise ValueError("bridge_peer_fix_support")
        peer, observer = slot.get("peer_id"), slot.get("observer_id")
        _name(peer, "bridge_peer_identity")
        if (observer != observer_pose["robot_id"] or peer == observer
                or slot.get("moving_peers") != [peer] or slot.get("observer_stationary") is not True
                or slot.get("command_acknowledged") is not True or slot.get("completed") is not True):
            raise ValueError("bridge_peer_motion_slot_unqualified")
        slot_id = _name(slot.get("slot_id"), "bridge_peer_motion_slot_id")
        evidence = slot.get("evidence_ids")
        if not isinstance(evidence, list) or not 2 <= len(evidence) <= 16:
            raise ValueError("bridge_peer_motion_slot_evidence")
        evidence = [_name(e, "bridge_peer_motion_slot_evidence") for e in evidence]
        if len(set(evidence)) < 2:
            raise ValueError("bridge_peer_motion_slot_evidence")
        clock = observer_pose["clock_id"]
        if slot.get("clock_id") != clock or capture.get("clock_id") != clock:
            raise ValueError("bridge_peer_capture_clocks_differ")
        start = _number(slot.get("started_at_s"), "bridge_peer_slot_start", 0)
        complete = _number(slot.get("completed_at_s"), "bridge_peer_slot_end", start)
        lo, hi = capture["bounds_s"]
        lo, hi = _number(lo, "bridge_peer_capture_lower", 0), _number(hi, "bridge_peer_capture_upper", 0)
        before = capture["before"]
        bl, bh = before["bounds_s"]
        bl, bh = _number(bl, "bridge_peer_before_lower", 0), _number(bh, "bridge_peer_before_upper", 0)
        if not (bl <= bh <= start <= complete <= lo <= hi and hi-lo <= 1. and lo-complete <= 1.):
            raise ValueError("bridge_peer_capture_outside_motion_slot")
        boot = _name(capture.get("sensor_boot_id"), "bridge_peer_sensor_boot")
        sensor = _name(capture.get("sensor_id"), "bridge_peer_sensor_id")
        seq, prior = capture.get("sequence"), before.get("sequence")
        if before.get("sensor_boot_id") != boot or type(seq) is not int or type(prior) is not int or not 0 <= prior < seq:
            raise ValueError("bridge_peer_exposure_continuity")
        low, high = height_interval_m
        low, high = _number(low, "bridge_peer_height_lower"), _number(high, "bridge_peer_height_upper")
        if not low < high or high-low > 1.:
            raise ValueError("bridge_peer_height_interval")
        point = np.r_[xy, (low+high)/2]
        covariance = np.diag([error**2, error**2, ((high-low)/2)**2])
        body_point = T[:3, :3].T @ (point-T[:3, 3])
        body_covariance = T[:3, :3].T @ covariance @ T[:3, :3]
        observation = dict(id=f"{slot_id}:{sensor}:{boot}:{seq}", observer_id=observer, peer_id=peer,
            sensor_id=sensor, sensor_boot_id=boot, sequence=seq, clock_id=clock,
            observed_at_s=(lo+hi)/2, time_uncertainty_s=(hi-lo)/2,
            coordinate_frame="body", position_reference="observed_centroid",
            position_m=body_point.tolist(), covariance_m2=body_covariance.tolist(),
            identity=dict(confirmed=True, candidates=[peer], evidence_id=slot_id,
                          method="exclusive_completed_motion_slot_rgb_range" if visual else "exclusive_completed_motion_slot_range"),
            dependencies=evidence,
            uncertainty_qualification="heuristic_range_silhouette_and_bounded_capture_interval",
            producer="biome-rover-console/bridge/peer_fusion.py:sight",
            producer_support=dict(hits=hits, visual=visual, error_m=error,
                                  height_interval_m=[low, high], capture_bounds_s=[lo, hi]))
        return dict(valid=True, observation=observation, position_reference="observed_centroid",
                    eligible_for_body_origin_alignment=False)
    except (ValueError, TypeError, KeyError, AttributeError, np.linalg.LinAlgError) as error:
        return _unavailable(str(error))


class PeerTracker:
    """Constant-velocity planar tracks in one fixed local frame, with bounded state."""
    def __init__(self, observer_id, frame_id, frame_epoch, clock_id, *, max_tracks=8,
                 max_history=128, max_age_s=3., reacquire_sigma_m=.35,
                 process_accel_mps2=.5, max_measurement_age_s=1., gate_chi2=16.):
        self.observer_id, self.frame_id, self.frame_epoch, self.clock_id = (
            _name(v, "peer_tracker_identity") for v in (observer_id, frame_id, frame_epoch, clock_id))
        if type(max_tracks) is not int or not 1 <= max_tracks <= 32 or type(max_history) is not int or not 1 <= max_history <= 1024:
            raise ValueError("peer_tracker_storage_bound")
        self.max_tracks, self.max_history = max_tracks, max_history
        self.max_age = _number(max_age_s, "peer_track_ttl", .01, 30)
        self.reacquire_sigma = _number(reacquire_sigma_m, "peer_reacquire_sigma", .01, 2)
        self.acceleration = _number(process_accel_mps2, "peer_acceleration", 0, 10)
        self.measurement_age = _number(max_measurement_age_s, "peer_measurement_age", .01, self.max_age)
        self.gate = _number(gate_chi2, "peer_innovation_gate", 1, 100)
        self.tracks = {}
        self.recent = OrderedDict()

    def _predict(self, track, stamp):
        dt = stamp - track["stamp"]
        if dt < 0:
            raise ValueError("peer_prediction_precedes_measurement")
        # A lost peer is not extrapolated arbitrarily far through the room.
        dt = min(dt, self.max_age)
        F = np.eye(4)
        F[:2, 2:] = np.eye(2) * dt
        G = np.vstack((np.eye(2) * dt**2/2, np.eye(2) * dt))
        return F @ track["x"], F @ track["P"] @ F.T + self.acceleration**2 * G @ G.T

    def observe(self, observation, observer_pose, *, now_s, mount=None):
        measurement = project_peer(observation, observer_pose, now_s=now_s, mount=mount,
                                   max_age_s=self.measurement_age)
        if not measurement["valid"]:
            return measurement
        if (measurement["observer_id"], measurement["frame_id"], measurement["frame_epoch"], measurement["clock_id"]) != (
                self.observer_id, self.frame_id, self.frame_epoch, self.clock_id):
            return _unavailable("peer_tracker_frame_or_clock_changed")
        key = tuple(measurement["exposure_key"])
        fingerprint = hashlib.sha256(json.dumps(measurement, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if key in self.recent:
            return dict(_unavailable("peer_exposure_already_used" if self.recent[key] == fingerprint
                                     else "peer_exposure_conflicting_reconstruction"), status="duplicate")
        peer = measurement["peer_id"]
        stamp = measurement["observed_at_s"]
        z = np.asarray(measurement["position_m"][:2])
        R = np.asarray(measurement["covariance_xy_m2"])
        track = self.tracks.get(peer)
        innovation = None
        if track and stamp <= track["stamp"]:
            return _unavailable("peer_observation_out_of_order")
        if track and track["reference"] != measurement["position_reference"]:
            return _unavailable("peer_position_reference_changed")
        if track and stamp - track["stamp"] <= self.max_age:
            x, P = self._predict(track, stamp)
            residual = z - x[:2]
            innovation = float(residual @ np.linalg.solve(P[:2, :2] + R, residual))
            if innovation > self.gate:
                return dict(_unavailable("peer_innovation_outlier"), innovation_chi2=innovation)
            # Observer poses and repeated relative fixes may share a map error.
            # CI does not shrink that unknown common error as independent votes.
            prior_info = np.linalg.inv(P)
            information = np.zeros((4, 4))
            information[:2, :2] = np.linalg.inv(R)
            vector = np.r_[np.linalg.solve(R, z), 0., 0.]
            candidates = []
            for weight in np.linspace(.1, .9, 9):
                covariance = np.linalg.inv(weight * prior_info + (1-weight) * information)
                mean = covariance @ (weight * prior_info @ x + (1-weight) * vector)
                score = np.trace(covariance[:2, :2]) + .01*np.trace(covariance[2:, 2:])
                candidates.append((score, mean, covariance))
            _, x, P = min(candidates, key=lambda item: item[0])
        else:
            x, P = np.r_[z, 0., 0.], np.zeros((4, 4))
            P[:2, :2], P[2:, 2:] = R, np.eye(2) * .25**2
            track = dict(history=deque(maxlen=16))
        track.update(x=x, P=P, stamp=stamp, reference=measurement["position_reference"],
                     z=measurement["position_m"][2], z_variance=measurement["covariance_m2"][2][2])
        track["history"].append(measurement)
        self.tracks[peer] = track
        if len(self.tracks) > self.max_tracks:
            del self.tracks[min(self.tracks, key=lambda item: self.tracks[item]["stamp"])]
        self.recent[key] = fingerprint
        while len(self.recent) > self.max_history:
            self.recent.popitem(last=False)
        return dict(self.predict(peer, at_s=now_s), measurement=measurement,
                    accepted=True, innovation_chi2=innovation,
                    fusion="covariance_intersection_unknown_cross_correlation")

    def predict(self, peer_id, at_s):
        at_s = _number(at_s, "peer_prediction_time", 0)
        track = self.tracks.get(peer_id)
        if track is None:
            return dict(_unavailable("peer_not_observed"), peer_id=peer_id, status="lost")
        try:
            x, P = self._predict(track, at_s)
        except ValueError as error:
            return _unavailable(str(error))
        age = at_s - track["stamp"]
        sigma = float(np.sqrt(np.linalg.eigvalsh(P[:2, :2])[-1]))
        lost = age > self.max_age
        reacquire = lost or sigma > self.reacquire_sigma
        return dict(schema="robot.peer.track/1", observer_id=self.observer_id, peer_id=peer_id,
            frame_id=self.frame_id, frame_epoch=self.frame_epoch, clock_id=self.clock_id,
            valid=not lost, status="lost" if lost else "tracking" if age <= .25 else "coasting",
            reacquire=reacquire, local_mapping_allowed=True,
            observed_at_s=track["stamp"], predicted_at_s=at_s, age_s=age,
            position_m=[*x[:2].tolist(), track["z"]] if not lost else None,
            last_position_m=[*track["x"][:2].tolist(), track["z"]],
            velocity_mps=x[2:].tolist() if not lost else None,
            covariance_xy_m2=P[:2, :2].tolist(), z_variance_m2=track["z_variance"],
            position_reference=track["reference"], sigma_m=sigma,
            evidence_ids=[m["evidence_id"] for m in track["history"]])


def peer_return_mask(origins, ends, track, *, frame_id, frame_epoch, clock_id,
                     at_s, radius_m=.18, height_m=.2, sigma=3., max_uncertainty_m=.5):
    """Identify peer hits and beams occluded by the peer in a scan's actual frame.

    Consumers exclude BOTH masks from static occupancy, including free-ray carving.
    A nearer obstacle remains static. Height is centered on the observed point;
    callers supply dimensions matching that position reference. Unknown/stale
    tracks request a new fix rather than masking an entire scene indefinitely.
    """
    a, b = np.asarray(origins, float), np.asarray(ends, float)
    if a.ndim != 2 or a.shape[1:] != (3,) or a.shape != b.shape or not np.isfinite(a).all() or not np.isfinite(b).all():
        raise ValueError("peer_mask_rays")
    empty = dict(peer_mask=[False]*len(a), occluded_mask=[False]*len(a), static_mask=[True]*len(a))
    if not track.get("valid"):
        return dict(empty, status="peer_unavailable", reacquire=True)
    if (frame_id, frame_epoch, clock_id) != (track.get("frame_id"), track.get("frame_epoch"), track.get("clock_id")):
        raise ValueError("peer_mask_frame_or_clock_mismatch")
    if abs(_number(at_s, "peer_mask_time", 0)-track["predicted_at_s"]) > 1e-6:
        raise ValueError("peer_mask_track_not_predicted_to_scan")
    radius = _number(radius_m, "peer_mask_radius", .001, 2)
    height = _number(height_m, "peer_mask_height", .001, 3)
    sigma = _number(sigma, "peer_mask_sigma", 0, 5)
    inflation = sigma*np.sqrt(np.linalg.eigvalsh(_cov(track["covariance_xy_m2"], 2, "peer_mask_covariance"))[-1])
    if inflation > _number(max_uncertainty_m, "peer_mask_uncertainty_bound", 0, 2):
        return dict(empty, status="peer_uncertainty_too_large", reacquire=True)
    center = np.asarray(track["position_m"], float)
    radius += inflation
    half_height = height/2 + sigma*math.sqrt(_number(track["z_variance_m2"], "peer_mask_height_variance", 0))
    peer, blocked = [], []
    for origin, end in zip(a, b):
        delta, rel = end-origin, origin-center
        qa = float(delta[:2] @ delta[:2])
        qb = float(2*rel[:2] @ delta[:2])
        qc = float(rel[:2] @ rel[:2] - radius**2)
        if qa < 1e-16:
            lo, hi = (0., 1.) if qc <= 0 else (2., -1.)
        else:
            discriminant = qb*qb - 4*qa*qc
            lo, hi = ((-qb-math.sqrt(discriminant))/(2*qa), (-qb+math.sqrt(discriminant))/(2*qa)) if discriminant >= 0 else (2., -1.)
        if abs(delta[2]) < 1e-12:
            zl, zh = (0., 1.) if abs(rel[2]) <= half_height else (2., -1.)
        else:
            zl, zh = sorted(((-half_height-rel[2])/delta[2], (half_height-rel[2])/delta[2]))
        intersects = max(0., lo, zl) <= min(1., hi, zh)
        tip_inside = np.linalg.norm(end[:2]-center[:2]) <= radius and abs(end[2]-center[2]) <= half_height
        peer.append(bool(tip_inside))
        blocked.append(bool(intersects and not tip_inside))
    return dict(peer_mask=peer, occluded_mask=blocked,
                static_mask=[not(p or o) for p, o in zip(peer, blocked)], status="masked",
                reacquire=track.get("reacquire", False), radius_with_uncertainty_m=float(radius))


def _rigid_xy(source, target, weights):
    weights = weights / sum(weights)
    a, b = weights @ source, weights @ target
    u, _, vt = np.linalg.svd((source-a).T @ ((target-b)*weights[:, None]))
    correction = np.diag([1., np.linalg.det(vt.T @ u.T)])
    R = vt.T @ correction @ u.T
    return R, b - R @ a


def peer_alignment_candidate(pairs, *, min_baseline_m=.25, max_residual_m=.12, max_pair_skew_s=.15):
    """Fit an uncertain SE(2) map candidate from distinct native peer positions.

    Each pair has ``measurement`` from project_peer (never a track prediction)
    and ``peer_pose`` in the peer's own native local map, using the pose schema
    above. At least three matched positions spanning min_baseline_m constrain
    yaw. Shared-clock intervals and disjoint evidence dependencies are required.
    This is planar; height is left to independent room surface registration.
    """
    try:
        if not isinstance(pairs, list) or not 3 <= len(pairs) <= 32:
            raise ValueError("peer_alignment_requires_3_to_32_pairs")
        baseline = _number(min_baseline_m, "peer_alignment_baseline", .01)
        residual_limit = _number(max_residual_m, "peer_alignment_residual", .001)
        skew_limit = _number(max_pair_skew_s, "peer_alignment_skew", 0)
        source, target, covariances, accepted, keys = [], [], [], [], set()
        binding, source_dependencies, target_dependencies = None, set(), set()
        for pair in pairs:
            m, pose = pair["measurement"], pair["peer_pose"]
            if m.get("schema") != "robot.peer.observation/1" or not m.get("valid") or m.get("status") != "measured":
                raise ValueError("peer_alignment_requires_raw_metric_fixes")
            if m.get("position_reference") != "body_origin" or pose.get("robot_id") != m.get("peer_id"):
                raise ValueError("peer_alignment_body_origin_required")
            T, P, stamp, error, deps = _pose(pose)
            skew = abs(stamp-m["observed_at_s"])
            if pose["clock_id"] != m["clock_id"] or max(0., skew-error-m["time_uncertainty_s"]) > skew_limit:
                raise ValueError("peer_alignment_capture_times_unpaired")
            row_binding = (m["observer_id"], m["peer_id"], m["frame_id"], m["frame_epoch"],
                           pose["frame_id"], pose["frame_epoch"], m["clock_id"])
            if row_binding[2:4] == row_binding[4:6]:
                raise ValueError("peer_alignment_already_in_same_frame")
            if binding is not None and row_binding != binding:
                raise ValueError("peer_alignment_frame_changed")
            binding = row_binding
            key = tuple(m["exposure_key"])
            if key in keys:
                raise ValueError("peer_alignment_duplicate_exposure")
            keys.add(key)
            source_dependencies |= deps
            target_dependencies |= set(m["dependency_ids"])
            source.append(T[:2, 3])
            target.append(m["position_m"][:2])
            # One metre/second is a conservative default relative-speed bound;
            # retained clock intervals enlarge the candidate instead of asserting
            # an exact alignment of device clocks.
            timed_covariance = P[:2, :2] + np.eye(2)*(skew+error+m["time_uncertainty_s"])**2
            covariances.append((_cov(m["covariance_xy_m2"], 2, "peer_alignment_target_covariance"), timed_covariance))
            accepted.append(dict(observation=m["evidence_id"], peer_pose=pose["evidence_id"]))
        if source_dependencies & target_dependencies:
            raise ValueError("peer_alignment_circular_or_shared_evidence")
        a, b = np.asarray(source), np.asarray(target)
        if min(max(np.linalg.norm(p-p[i], axis=1).max() for i in range(len(p))) for p in (a, b)) < baseline:
            raise ValueError("peer_motion_does_not_constrain_alignment_yaw")
        variances = np.array([np.trace(q+p)/2 for q, p in covariances])
        weights = 1/variances
        thresholds = np.minimum(residual_limit, np.maximum(.025, 3*np.sqrt(variances)))
        fits = []
        for i, j in combinations(range(len(a)), 2):
            if np.linalg.norm(a[i]-a[j]) < baseline/2:
                continue
            R, t = _rigid_xy(a[[i,j]], b[[i,j]], weights[[i,j]])
            residual = np.linalg.norm(a @ R.T+t-b, axis=1)
            use = residual <= thresholds
            fits.append((int(sum(use)), -float(np.sum(np.minimum(residual, thresholds)**2)), use))
        if not fits:
            raise ValueError("peer_motion_does_not_constrain_alignment_yaw")
        count, _, use = max(fits, key=lambda row: row[:2])
        if count < max(3, math.ceil(.6*len(a))):
            raise ValueError("peer_alignment_inconsistent_motion")
        R, t = _rigid_xy(a[use], b[use], weights[use])
        residual = np.linalg.norm(a @ R.T+t-b, axis=1)
        if np.max(residual[use]) > residual_limit or np.ptp(a[use], axis=0).dot(np.ptp(a[use], axis=0)) < baseline**2/2:
            raise ValueError("peer_alignment_weak_consensus")
        info = np.zeros((3, 3))
        for point, (Q, P), selected in zip(a, covariances, use):
            if selected:
                q = R @ point
                J = np.array([[1., 0., -q[1]], [0., 1., q[0]]])
                info += J.T @ np.linalg.solve(Q+R @ P @ R.T, J)
        # Repeated native poses may share correlated map drift. Do not gain
        # sqrt(N) confidence merely from sampling the same trajectory faster.
        covariance = np.linalg.inv(info)*count
        rms = float(np.sqrt(np.mean(residual[use]**2)))
        covariance[:2, :2] += np.eye(2)*rms**2
        transform = np.eye(4)
        transform[:2, :2], transform[:2, 3] = R, t
        payload = dict(schema="robot.peer.alignment-candidate/1", valid=True, status="candidate",
            observer_id=binding[0], peer_id=binding[1], target_frame_id=binding[2], target_frame_epoch=binding[3],
            source_frame_id=binding[4], source_frame_epoch=binding[5], clock_id=binding[6],
            T_target_source=transform.tolist(), covariance_xy_yaw=covariance.tolist(),
            constraints=["x", "y", "yaw"], height_observed=False,
            rms_m=rms, inliers=count, supplied_pairs=len(a),
            evidence=[row for row, keep in zip(accepted, use) if keep],
            source_dependencies=sorted(source_dependencies), target_dependencies=sorted(target_dependencies),
            correlation_policy="no_independent_sample_confidence_gain",
            eligible_for_atlas=False, required_evidence="independent_held_out_room_surfaces")
        payload["candidate_id"] = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return payload
    except (ValueError, TypeError, KeyError, np.linalg.LinAlgError) as error:
        return dict(_unavailable(str(error)), eligible_for_atlas=False)


def verify_peer_alignment(candidate, source_points, reference_points):
    """Check independent room geometry using the atlas's existing qualification.

    The peer candidate schedules a promising overlap check and bounds consistency.
    ``room_overlap`` still solves and qualifies the geometry with held-out returns,
    observability and ambiguous-copy rejection. No frame or map is written here.
    Its returned evidence can be passed to the existing room registration path,
    with that path's source revisions and reference_witnesses checks intact.
    """
    if candidate.get("schema") != "robot.peer.alignment-candidate/1" or not candidate.get("valid"):
        return dict(_unavailable("peer_alignment_candidate_required"), eligible_for_atlas=False)
    from room_relocalization import room_overlap
    evidence = room_overlap(source_points, reference_points)
    if not evidence:
        return dict(_unavailable("independent_room_overlap_unqualified"), eligible_for_atlas=False)
    actual = np.asarray(rigid_transform(evidence["T_world_submap"]))
    predicted = np.asarray(rigid_transform(candidate["T_target_source"]))
    yaw = math.atan2(actual[1, 0], actual[0, 0])-math.atan2(predicted[1, 0], predicted[0, 0])
    delta = np.r_[actual[:2, 3]-predicted[:2, 3], math.atan2(math.sin(yaw), math.cos(yaw))]
    covariance = _cov(candidate["covariance_xy_yaw"], 3, "peer_candidate_covariance")
    # Surface-fit uncertainty is bounded by the existing hold-out residual;
    # yaw has a small tolerance independent of peer trajectory precision.
    covariance = covariance + np.diag([max(.02, evidence["held_out_rms_m"])**2]*2 + [math.radians(2)**2])
    mahalanobis = float(delta @ np.linalg.solve(covariance, delta))
    if mahalanobis > 16.:
        return dict(_unavailable("peer_and_room_alignment_disagree"), eligible_for_atlas=False,
                    independent_geometry_qualified=True, innovation_chi2=mahalanobis)
    evidence = dict(evidence, peer_alignment_candidate=candidate["candidate_id"],
                    peer_candidate_consistency_chi2=mahalanobis,
                    peer_identity_evidence=[row["observation"] for row in candidate["evidence"]])
    return dict(valid=True, status="geometry_qualified", eligible_for_atlas=True,
                evidence=evidence, candidate_id=candidate["candidate_id"],
                admission_requires="current_native_revision_and_reference_witnesses")
