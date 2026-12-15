"""Revisioned current-surface exclusions with original range frames preserved.

Only observed evidence creates a tombstone: an identified exclusive-motion
exposure, or two later independent native keyframes whose measured free rays
pass through an older endpoint. No fixture coordinates, latest peer position,
or unobserved volume is accepted as clearing evidence.
"""
from collections import Counter, OrderedDict
import json
import math

import numpy as np
from scipy.spatial import cKDTree

from range_world import transform_points


class CurrentSurfaceOverlay:
    def __init__(self, world, robot, map_id, *, max_tombstones=8192, max_pending=4096):
        self.world, self.robot, self.map_id = world, robot, map_id
        self.max_tombstones, self.max_pending = max_tombstones, max_pending
        self.pending = OrderedDict()
        self.entries, self.tree = [], None
        self.tree_dirty, self.cache = True, None
        self.backpressure = 0
        with world.lock:
            world.db.execute("""CREATE TABLE IF NOT EXISTS mission_surface_tombstones(
                revision INTEGER PRIMARY KEY AUTOINCREMENT, map TEXT NOT NULL,
                frame_key INTEGER NOT NULL, zone INTEGER NOT NULL, data TEXT NOT NULL,
                UNIQUE(map,frame_key,zone))""")
            rows = world.db.execute("SELECT revision,frame_key,zone,data FROM mission_surface_tombstones WHERE map=?",
                                    (map_id,)).fetchall()
        self.tombstones = {(key, zone): (revision, json.loads(data)) for revision, key, zone, data in rows}
        for frame in world.frames(world.revision, robot, map_id).values():
            self._index(frame)

    @property
    def revision(self):
        return max((value[0] for value in self.tombstones.values()), default=0)

    def _index(self, frame):
        points = transform_points(frame["pose"], frame["ends"])
        covariance = np.asarray(frame.get("pose_uncertainty", np.eye(3)*.0004))
        sigma = float(np.sqrt(np.linalg.eigvalsh(covariance[:2, :2]).max()))
        for zone, point in zip(frame["zones"], points):
            self.entries.append(dict(frame_key=frame["key"], zone=int(zone), point=point,
                at_s=frame["observed_at"], sigma_m=sigma, exposure_id=frame["acquisition_id"]))
        self.tree_dirty, self.cache = True, None

    def _write(self, records):
        inserted = []
        for key, zone, proof in records:
            identity = int(key), int(zone)
            if identity in self.tombstones:
                continue
            if len(self.tombstones) >= self.max_tombstones:
                self.backpressure += 1
                continue
            proof = dict(proof, original_frame_key=identity[0], original_zone=identity[1],
                         original_observations_preserved=True)
            with self.world.lock:
                self.world.db.execute(
                    "INSERT OR IGNORE INTO mission_surface_tombstones(map,frame_key,zone,data) VALUES(?,?,?,?)",
                    (self.map_id, *identity, json.dumps(proof, separators=(",", ":"), allow_nan=False)))
                row = self.world.db.execute(
                    "SELECT revision,data FROM mission_surface_tombstones WHERE map=? AND frame_key=? AND zone=?",
                    (self.map_id, *identity)).fetchone()
            if row is not None:
                self.tombstones[identity] = row[0], json.loads(row[1])
                self.pending.pop(identity, None)
                inserted.append(identity)
        if inserted:
            self.cache = None
        return inserted

    def identify_exposure(self, frame_key, zones, *, slot_id, observation_id, at_s, phase):
        proof = dict(reason="identified_exclusive_motion_exposure", slot_id=slot_id,
                     peer_observation_id=observation_id, at_s=float(at_s), phase=phase)
        return self._write([(frame_key, zone, proof) for zone in zones])

    def observe_frame(self, frame, native_revision):
        """Use accepted fresh rays as bounded, independently reproducible witnesses."""
        inserted = []
        if self.entries:
            if self.tree_dirty:
                self.tree = cKDTree(np.array([entry["point"] for entry in self.entries]))
                self.tree_dirty = False
            origins, ends = (transform_points(frame["pose"], frame[name]) for name in ("origins", "ends"))
            covariance = np.asarray(frame.get("pose_uncertainty", np.eye(3)*.0004))
            sigma = float(np.sqrt(np.linalg.eigvalsh(covariance[:2, :2]).max()))
            candidates = {}
            # A narrow centerline tube is intentional. An 8x8 beam's whole
            # angular cell is not a certified free cone around its center ray.
            for zone, origin, end in zip(frame["zones"], origins, ends):
                direction = end-origin
                length = float(np.linalg.norm(direction))
                if length <= .24:
                    continue
                unit = direction/length
                samples = origin+np.arange(.06, length-.12, .03)[:, None]*unit
                if not len(samples):
                    continue
                hits = self.tree.query_ball_point(samples, .026)
                indices = set(i for group in hits for i in group)
                for index in indices:
                    entry = self.entries[index]
                    identity = entry["frame_key"], entry["zone"]
                    if identity in self.tombstones or frame["observed_at"]-entry["at_s"] < .35:
                        continue
                    combined_sigma = math.hypot(sigma, entry["sigma_m"])
                    if combined_sigma > .055:
                        continue
                    delta = entry["point"]-origin
                    along = float(delta@unit)
                    perpendicular = np.linalg.norm(delta-along*unit)
                    if .04 < along < length-.12-2*combined_sigma and perpendicular < .018:
                        previous = candidates.get(identity)
                        if previous is None or perpendicular < previous[0]:
                            candidates[identity] = float(perpendicular), int(zone), entry
            records = []
            for identity, (distance, zone, entry) in candidates.items():
                proof = dict(native_revision=int(native_revision), frame_key=int(frame["key"]), zone=zone,
                    exposure_id=frame["acquisition_id"], at_s=float(frame["observed_at"]),
                    perpendicular_distance_m=distance)
                votes = self.pending.setdefault(identity, [])
                if all(v["exposure_id"] != proof["exposure_id"] and abs(v["at_s"]-proof["at_s"]) >= .15
                       for v in votes):
                    votes.append(proof)
                if len(votes) >= 2:
                    records.append((*identity, dict(reason="two_later_measured_clear_rays",
                        native_frame_id=self.robot+"-native", witnesses=votes[:2],
                        original_endpoint_native_m=entry["point"].tolist(),
                        current_only=True, beam_tube_radius_m=.018, end_margin_m=.12)))
                self.pending.move_to_end(identity)
            inserted = self._write(records)
            while len(self.pending) > self.max_pending:
                self.pending.popitem(last=False)
        self._index(frame)
        return inserted

    def filter_frame(self, frame, *, overlay_revision=None):
        revision = self.revision if overlay_revision is None else overlay_revision
        keep = [i for i, zone in enumerate(frame["zones"])
                if (frame["key"], int(zone)) not in self.tombstones
                or self.tombstones[frame["key"], int(zone)][0] > revision]
        if len(keep) == len(frame["zones"]):
            return frame
        result = dict(frame)
        for field in ("origins", "ends", "zones", "depths_m"):
            result[field] = [frame[field][i] for i in keep]
        result["current_surface_overlay_revision"] = revision
        return result

    def frames(self, *, overlay_revision=None):
        return [self.filter_frame(frame, overlay_revision=overlay_revision)
                for frame in self.world.frames(self.world.revision, self.robot, self.map_id).values()]

    def points(self):
        key = self.world.revision, self.revision
        if self.cache is None or self.cache[0] != key:
            cells = {}
            for frame in self.frames():
                for point in transform_points(frame["pose"], frame["ends"]):
                    cells[tuple(np.floor(point/.04).astype(int))] = point
            self.cache = key, np.asarray(list(cells.values())).reshape(-1, 3)
        return self.cache[1]

    def summary(self):
        reasons = Counter(proof["reason"] for _, proof in self.tombstones.values())
        return dict(revision=self.revision, excluded_ray_observations=len(self.tombstones),
            reasons=dict(reasons), pending_evidence=len(self.pending), backpressure=self.backpressure,
            maximum_tombstones=self.max_tombstones, maximum_pending=self.max_pending,
            historical_range_frames_unchanged=True, fixture_or_latest_peer_position_used=False)
