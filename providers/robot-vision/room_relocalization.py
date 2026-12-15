"""Register previously unplaced range submaps against independent, surveyed room returns."""
import logging
import math
import threading

import numpy as np
from scipy.spatial import cKDTree

from navigation_frames import rigid_transform
from range_world import encoded, fit_lidar_submap, transform_points
from rover_gimbal import projection


def _independent_support(pose, withheld, reference):
    """Verify unused observations and that surface geometry constrains XY, height and yaw."""
    moved = transform_points(pose, withheld)
    tree = cKDTree(reference)
    distances, indices = tree.query(moved)
    selected = np.flatnonzero(distances <= .055)
    if len(selected) < max(16, math.ceil(.60 * len(moved))):
        return
    # Count one vote per measured target cell; a large local cluster is not many landmarks.
    _, unique = np.unique(indices[selected], return_index=True)
    selected = selected[unique]
    if len(selected) < max(16, math.ceil(.50 * len(moved))):
        return
    pts = moved[selected]
    spread = pts - pts.mean(axis=0)
    radius = np.sqrt(np.mean(np.sum(spread[:, :2]**2, axis=1)))
    if radius < .25:
        return
    distances_to_neighbors, neighbors = tree.query(pts, k=9)
    jacobian = []
    for local, points, farthest in zip(spread, neighbors, distances_to_neighbors[:, -1]):
        if farthest > .4:
            continue
        near = reference[points]
        _, singular, axes = np.linalg.svd(near - near.mean(axis=0), full_matrices=False)
        if singular[1] < .025 or singular[2] > .35 * singular[1]:
            continue
        normal = axes[-1]
        yaw = (-normal[0]*local[1] + normal[1]*local[0]) / radius
        jacobian.append([*normal, yaw])
    if len(jacobian) < 12:
        return
    info = np.linalg.svd(jacobian, compute_uv=False)
    if info[-1] < .08 * info[0]:
        return
    return dict(held_out=len(moved), held_out_inliers=len(selected),
                held_out_rms_m=float(np.sqrt(np.mean(distances[selected]**2))),
                observability_ratio=float(info[-1]/info[0]))


def room_overlap(points, target):
    """Estimate on a disjoint training set. A repeated copy elsewhere also vetoes the link."""
    a, b = np.asarray(points, dtype=float), np.asarray(target, dtype=float)
    if any(p.ndim != 2 or p.shape[1] != 3 or not np.isfinite(p).all() for p in (a,b)):
        return
    # Keep the bounded spatial sample in a reproducible order regardless of DB row order.
    a, b = (p[np.unique(np.floor(p/.04).astype(int), axis=0, return_index=True)[1]] for p in (a,b))
    if min(len(a), len(b)) < 64:
        return
    candidate = fit_lidar_submap(a, b, holdout=True)
    if not candidate:
        return
    pose = np.asarray(candidate["T_world_submap"])
    withheld = candidate.pop("withheld_points")
    stats = _independent_support(pose, withheld, b)
    if not stats:
        return
    # A second well-supported instance of the same geometry makes global placement ambiguous.
    away = cKDTree(transform_points(pose, a)).query(b)[0] > .12
    if sum(away) >= 64:
        alternative = fit_lidar_submap(a, b[away], holdout=True)
        if alternative and _independent_support(alternative["T_world_submap"], alternative["withheld_points"], b[away]):
            return
    return dict(candidate, **stats)


class _ChangedCapture(Exception):
    pass


class RoomRelocalizer:
    """Low-priority work on stable, unregistered local captures. Local sensor ingress never waits."""
    def __init__(self, service, atlas):
        self.service, self.atlas = service, atlas
        self.graph = service.range_graph
        self.robot = self.graph.robot
        self.done = threading.Event()
        self.tried = {}
        self.thread = None

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, name="shared-room-range-match", daemon=True)
            self.thread.start()

    def close(self):
        self.done.set()
        if self.thread:
            self.thread.join()

    def _run(self):
        while not self.done.is_set():
            try:
                self.check()
            except Exception:
                logging.getLogger(__name__).exception("Shared room range registration deferred")
            self.done.wait(15)

    def _enu_from_source(self, survey_revision):
        service = self.service
        world = self.graph.world
        binding = service.config.get("mapping", {}).get("surveyed_start")
        meta = service.shared_room.range_metadata(world.world_id, binding)
        room = meta["room_survey"]
        if (room["world_id"], room["survey_revision"]) != (self.atlas.world_id, survey_revision):
            return
        reg = meta.get("range_registration")
        if reg and reg["range_world_id"] == world.world_id:
            return np.asarray(rigid_transform(reg["T_enu_range"]))
        # This model's surveyed-start implementation writes native range links in ENU.
        if (service.robot_definition.get("model_id") == "rover-c3-gimbal-v1"
                and world.world_id == room["world_id"]):
            links = world.links(world.revision).values()
            def current_enu(link):
                method = link.get("method")
                if method == "shared_room_lidar_match":
                    return (link.get("room_world_id"), link.get("survey_revision")) == (room["world_id"], survey_revision)
                return method == "gimbal_surveyed_start_enu" and link.get("survey_revision") == survey_revision
            # The original range world has no invented identity origin. An old or
            # ambiguous gauge must not become ENU simply by sharing a room name.
            if all(current_enu(link) for link in links if link.get("method") != "lidar_neighbourhood_rigid_fit") and (
                    not links or any(current_enu(link) for link in links)):
                return np.eye(4)

    def check(self):
        world = self.graph.world
        revision = world.revision
        frame = getattr(self.atlas,"local_frame",None)
        saved = world.links(revision)
        if frame:
            linked = {(frame.ref["robot_id"],frame.ref["map_id"])}
        else:
            linked = {k for k,link in saved.items() if link.get("method")!="shared_room_lidar_match" or
                      not hasattr(self.atlas,"native_fit_valid") or self.atlas.native_fit_valid(*k,link)}
        maps = [(map_id,count,rev) for owner,map_id,count,rev in world.submaps(revision)
                if owner == self.robot and (owner,map_id) not in linked and count >= 2]
        if not maps:
            self.tried.clear()
            return
        self.tried = {mid:self.tried[mid] for mid,_,_ in maps if mid in self.tried}
        stationary = self.graph.stationary
        # Do not register a camera-assisted head while its live range/camera geometry changes.
        with self.graph.lock:
            active = stationary.map_id if stationary and stationary.active else None
        foreign_version = self.atlas.reference_version(exclude=(self.robot, None))
        survey_revision = foreign_version[0]
        basis = None if frame else self._enu_from_source(survey_revision)
        if basis is None and not frame:
            return
        for map_id,_,source_rev in sorted(maps, key=lambda m: -m[2]):
            token = (source_rev,foreign_version)
            if self.tried.get(map_id) == token or map_id == active:
                continue
            cloud = world.local_surface(self.robot, map_id, source_rev)
            model = self.service.robot_definition.get("gimbal")
            if model and (cloud.get("projection") != projection(model) or
                          cloud["visual_keyframe_count"] < 2):
                self.tried[map_id] = token
                continue
            ref_revision, reference = self.atlas.reference_surface(exclude=(self.robot,map_id))
            evidence = room_overlap(cloud["points"], reference)
            if self.atlas.reference_version(exclude=(self.robot,map_id)) != foreign_version:
                return
            if evidence:
                if hasattr(self.atlas,"reference_witnesses"):
                    evidence["reference_sources"] = self.atlas.reference_witnesses(ref_revision,(self.robot,map_id))
                    if not evidence["reference_sources"]:
                        continue
                if frame:
                    frame.save(self.robot,map_id,source_rev,ref_revision,evidence)
                else:
                    self._link(map_id, source_rev, ref_revision, survey_revision, basis, evidence, saved.get((self.robot,map_id)))
            self.tried[map_id] = token
            return  # At most one global fit per worker cycle.

    def _link(self, map_id, source_rev, ref_revision, survey_revision, basis, evidence, previous):
        world = self.graph.world
        enu = np.asarray(rigid_transform(evidence["T_world_submap"]))
        def insert(revision):
            # Both checks execute inside BEGIN IMMEDIATE. Replays and surveyed resets take precedence.
            row = world.db.execute("SELECT MAX(rev) FROM range_frames WHERE world=? AND robot=? AND map=?",
                                   (world.world_id,self.robot,map_id)).fetchone()
            if row[0] != source_rev or world.links(revision).get((self.robot,map_id)) != previous:
                raise _ChangedCapture
            link = dict(evidence, method="shared_room_lidar_match", room_world_id=self.atlas.world_id,
                        survey_revision=survey_revision, reference_revision=ref_revision,
                        source_revision=source_rev, T_enu_submap=enu.tolist(),
                        T_world_submap=np.linalg.solve(basis,enu).tolist(), revision=revision)
            world.db.execute("INSERT INTO range_links VALUES(?,?,?,?,?)",
                             (world.world_id,self.robot,map_id,revision,encoded(link)))
        try:
            world._write(insert)
        except _ChangedCapture:
            pass
