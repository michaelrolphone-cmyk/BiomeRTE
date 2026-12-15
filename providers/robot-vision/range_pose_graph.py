"""Camera-independent planar range graph in a gravity-aligned metric frame."""
import copy
import math
import threading
import time

import numpy as np
from scipy.optimize import least_squares

from bno_capture import observation
from local_lidar_slam import register_scan, plane_normals
from multisensor_mapping import attitude_sample, sonar_observations
from navigation_frames import rigid_transform
from range_world import transform_points
from stationary_range_view import range_evidence


def planar(x=0., y=0., yaw=0.):
    p = np.eye(4)
    c, s = math.cos(yaw), math.sin(yaw)
    p[:2, :2] = [[c, -s], [s, c]]
    p[:2, 3] = [x, y]
    return p


def coordinates(p):
    return np.array([p[0, 3], p[1, 3], math.atan2(p[1, 0], p[0, 0])])


def angle(a):
    return math.atan2(math.sin(a), math.cos(a))


def relative(a, b):
    return np.linalg.solve(a, b)


def optimize(frames):
    """Optimize relative SE(2) factors with a fixed gauge. Preserve measured roll/pitch."""
    initial = [coordinates(np.asarray(f["pose"])) for f in frames]
    def residual(parameters):
        poses = np.vstack([initial[0], parameters.reshape(-1, 3)])
        errors = []
        for i, frame in enumerate(frames):
            for edge in frame.get("edges", ()):
                j = edge["from"]
                x, y, yaw = poses[j]
                dx, dy = poses[i, :2] - [x, y]
                c, s = math.cos(yaw), math.sin(yaw)
                r = np.array([c*dx+s*dy, -s*dx+c*dy, poses[i, 2]-yaw]) - edge["delta"]
                r[2] = angle(r[2])
                errors.extend(r / np.asarray(edge["sigma"]) * edge.get("weights",1))
        return errors
    from scipy.sparse import lil_matrix
    rows = sum(len(frame.get("edges", ())) for frame in frames)
    sparsity = lil_matrix((3*rows, 3*(len(frames)-1)), dtype=bool)
    k = 0
    for i, frame in enumerate(frames):
        for edge in frame.get("edges", ()):
            for j in (i, edge["from"]):
                if j > 0:
                    sparsity[3*k:3*k+3,3*j-3:3*j] = True
            k += 1
    solution = least_squares(residual, np.asarray(initial[1:]).ravel(), loss="soft_l1",
                             jac_sparsity=sparsity.tocsr(), max_nfev=16)
    for frame, old, new in zip(frames[1:], initial[1:], solution.x.reshape(-1, 3)):
        adjusted = planar(*new) @ relative(planar(*old), np.asarray(frame["pose"]))
        frame["pose"] = adjusted.tolist()


class PoseGraph:
    def __init__(self, service, world):
        self.service, self.world = service, world
        self.robot = service.robot_identity["robot_id"]
        self.lock = threading.RLock()
        self.map_id = None
        self.state = dict(valid=False, status="awaiting_lidar")
        self.pose = np.eye(4)
        self.frames = []
        self.seen = {}
        self.attitude = self.odom = None
        self.odom_factor = self.attitude_factor = None
        self.live_scan = None
        self.last_scan_time = -math.inf
        self.visual = None
        self.stationary = None
        self.stationary_map = False
        from surface_placement import CapturePlacements
        self.surface_placements = CapturePlacements(self)
        if getattr(service, "robot_definition", {}).get("gimbal"):
            from rover_stationary import StationaryScan
            self.stationary = StationaryScan(self)

    def _activate(self, map_id):
        self.surface_placements.clear()
        rows = self.world.frames(self.world.revision, self.robot, map_id)
        self.frames = [v for _, v in sorted(rows.items())]
        if self.stationary:
            if self.stationary.active and self.stationary.map_id != map_id:
                self.stationary.stop("map_changed")
            info = self.service.store.read_map(map_id, limit=1)["map"]
            self.stationary_map = info["metadata"].get("acquisition") == "stationary_gimbal_scan"
        self.pose = np.array(self.frames[-1]["pose"]) if self.frames else np.eye(4)
        self.map_id, self.attitude, self.odom = map_id, None, None
        self.state = dict(valid=False, status="awaiting_relocalization")
        self.seen = {}
        self.odom_factor = self.attitude_factor = None
        self.live_scan = None
        self.last_scan_time = -math.inf

    def observe_camera(self, snapshot, observed):
        mount = next((sensor for sensor in self.service.robot_definition["rig"]["sensors"]
                      if sensor["type"] == "camera" and sensor["facing"] == self.service.primary_camera_role
                      and sensor["qualification"] in ("validated","calibrated","measured")), None)
        if mount is None or mount.get("T_robot_sensor") is None:
            return
        loc = self.service.metric.metric_localization(snapshot)
        if loc.get("valid") and loc.get("units") == "m":
            T_camera_body = np.linalg.inv(rigid_transform(mount["T_robot_sensor"]))
            body = np.asarray(rigid_transform(loc["T_map_camera"])) @ T_camera_body
            # The camera thread only publishes this immutable tuple. It never waits on graph optimization.
            self.visual = (observed, snapshot["map_id"], loc["solution_id"], body.tolist())

    def _prior(self, packet, stamp):
        prior = self.pose.copy()
        self.odom_factor = self.attitude_factor = None
        odometry = getattr(self.service, "odometry", None)
        odom = odometry.snapshot() if odometry is not None else {}
        body = odom.get("body_pose")
        if (body is not None and odom.get("availability") == "available" and
                abs(stamp - odom.get("observed_monotonic_s", -math.inf)) < .35):
            current = planar(*body)
            if self.odom is not None and self.odom[0] == odom["epoch"] and odom["continuity"]:
                prior = prior @ relative(self.odom[1], current)
            self.odom = odom["epoch"], current
            raw_cov = odom.get("covariance")
            if raw_cov is not None:
                covariance = np.asarray(raw_cov, dtype=float)
                if (covariance.shape == (3,3) and np.isfinite(covariance).all()
                        and np.all(np.diag(covariance) > 0)):
                    self.odom_factor = dict(epoch=odom["epoch"],pose=current.tolist(),
                                            variance=np.diag(covariance).tolist())
        imu_mount = getattr(self.service, "body_rotation", None)
        sample = attitude_sample(dict(sensor_packet=packet, bno085_observation=observation(packet)))
        if imu_mount is not None and sample:
            measured = sample["R"] @ np.asarray(imu_mount).T
            if self.attitude is not None and self.attitude[0] == sample["epoch"]:
                prior[:3, :3] = self.pose[:3, :3] @ self.attitude[1].T @ measured
            elif not self.frames:
                # Preserve gravity; a local submap has arbitrary heading.
                prior[:3, :3] = planar(yaw=-math.atan2(measured[1, 0], measured[0, 0]))[:3, :3] @ measured
            self.attitude = sample["epoch"], measured
            accuracy = (sample.get("observation") or {}).get("accuracy_rad")
            if type(accuracy) in (int,float) and .001 <= accuracy < math.pi:
                self.attitude_factor = dict(epoch=list(sample["epoch"]),rotation=measured.tolist(),sigma=accuracy)
        return prior

    def observe(self, packet, interval, map_id, config):
        if len(interval) != 2 or interval[1] < interval[0] or interval[1]-interval[0] > .25:
            return
        stamp = sum(interval) / 2
        if not -.05 <= time.monotonic()-stamp <= 1.0:
            return
        from lidar_fusion import vl53l5cx_optics, zone_points
        profile = config if config.get("schema") == "robot.sensor-rig/2" else self.service.robot_definition.get("rig", {})
        rig = profile.get("sensors", ())
        sensors = {s["facing"]: s for s in rig if s.get("type") == "lidar"}
        points, origins, zones, sides, heads = [], [], [], [], []
        placement_mount = None
        parked = getattr(self.service, "parked_head", None)
        proof = None
        if self.stationary:
            from rover_gimbal import capture_mount
            raw_head = next((raw for raw in packet["lidar"].get("sensors", ()) if raw.get("id") == "front"), {})
            tick = raw_head.get("observed_monotonic_us")
            end = packet["capture_monotonic_us"]
            if type(tick) is not int or not 0 <= end-tick <= 250000:
                return
            start = raw_head.get("integration_start_monotonic_us", max(0, tick-300000))
            if type(start) is not int or not 0 <= start <= tick:
                return
            bounds = (interval[0] - (end-start)/1e6, interval[1] - (end-tick)/1e6)
            with self.lock:
                if map_id != self.service.map_id:
                    return
                if self.map_id != map_id:
                    self._activate(map_id)
                if self.stationary.active:
                    proof = self.stationary.capture(packet, raw_head, bounds)
                    if not proof:
                        return
                elif self.stationary_map:
                    return
            if capture_mount(self.service.robot_definition["gimbal"], raw_head) is None:
                return
            if proof and not self.stationary.verify_drive(proof, bounds[1]):
                return
            if not proof and parked:
                head = raw_head["gimbal"]
                proof = parked.bracket(map_id, (head["pan_deg"], head["tilt_deg"]), bounds)
                if proof and proof.get("defer"):
                    return
        with self.lock:
            if map_id != self.service.map_id:
                return
            if self.map_id != map_id:
                self._activate(map_id)
            if proof and proof.get("source") == "stationary_gimbal_scan":
                if not self.stationary.active or self.stationary.session_id != proof["view_epoch"][0]:
                    return
            elif proof and proof["anchor"] is not parked.anchor:
                proof = None
            if stamp < self.last_scan_time:
                return
            for raw in packet["lidar"].get("sensors", ()):
                sensor = sensors.get(raw.get("id"), {})
                mount = config["lidar"].get(raw.get("id"), {})
                transform = mount.get("T_body_sensor") if mount.get("validated") is True else None
                if transform is None and sensor.get("qualification") in ("measured", "validated", "calibrated"):
                    transform = sensor.get("T_robot_sensor")
                gimbal = getattr(self.service, "robot_definition", {}).get("gimbal")
                if gimbal is not None and sensor and sensor["facing"] == "front":
                    from rover_gimbal import capture_mount
                    transform = capture_mount(gimbal, raw)
                    if transform and proof and proof.get("source") == "stationary_gimbal_scan":
                        proof["commanded_mount"] = transform
                        from gimbal_camera_fusion import visual_mount
                        estimate, calibrated = self.stationary.camera.lookup(proof["view_epoch"][0],packet["boot_id"],proof["angles"])
                        proof["angular_status"] = (estimate["source"] if estimate else
                                                   "awaiting_visual_orientation" if calibrated else "commanded_gimbal")
                        if estimate:
                            transform = visual_mount(gimbal,estimate["R_neutral_from_optical"]).tolist()
                            proof["camera_rotation"] = estimate
                        proof["head_mount"] = transform
                    placement_mount = transform
                if transform is None:
                    continue
                matrix = np.asarray(rigid_transform(transform))
                optics = dict(vl53l5cx_optics(), **(mount or sensor.get("depth", {})))
                if gimbal and raw.get("id") == "front":
                    from rover_gimbal import projection
                    axis = projection(gimbal)
                    optics.update(flip_x=axis["flip_x"], flip_y=axis["flip_y"])
                    if proof and proof.get("source") == "stationary_gimbal_scan":
                        proof["projection"] = axis
                        proof["depths"] = {}
                        proof["rays"] = {}
                        proof["side"] = math.isqrt(raw.get("resolution", 64))
                        if self.stationary.grid_side not in (None, proof["side"]):
                            self.stationary.stop("lidar_resolution_changed")
                            return
                        self.stationary.grid_side = proof["side"]
                tick = raw.get("observed_monotonic_us")
                stream = packet["receiver_id"], packet["boot_id"], raw["id"]
                if type(tick) is not int or self.seen.get(stream, -1) >= tick:
                    continue
                if not 0 <= packet["capture_monotonic_us"]-tick <= 250000:
                    continue
                self.seen[stream] = tick
                for point in zone_points(raw, optics, packet["capture_monotonic_us"]):
                    xyz = np.array(point["xyz_sensor_m"])
                    if np.linalg.norm(xyz) > 4.1:  # VL53L5CX operating range
                        continue
                    if proof and "depths" in proof:
                        zone = str(point["zone"])
                        proof["depths"][zone] = point["depth_m"]
                        proof["rays"][zone] = (xyz / point["depth_m"]).tolist()
                    points.append(matrix[:3, :3] @ xyz + matrix[:3, 3])
                    origins.append(matrix[:3, 3])
                    zones.append(point["zone"])
                    sides.append(math.isqrt(raw.get("resolution", 64)))
                    heads.append(raw["id"])
            if proof and proof.get("source") == "stationary_gimbal_scan":
                proof["zones"] = zones
            elif len(points) < 8:
                return
            if not points:
                return
            prior = self._prior(packet, stamp)
            normals = (np.zeros_like(points) if proof and "depths" in proof
                       else plane_normals(points, zones, sides, heads))
            self.live_scan = (stamp, np.asarray(points))
            self.last_scan_time = stamp
            sonar = []
            sonar_mounts = {row["facing"]: row for row in rig if row["type"] == "sonar"}
            for sample in sonar_observations({"sensor_packet": packet}, max_age_s=.15):
                mount = sonar_mounts.get(sample["sensor_id"], {})
                if mount.get("qualification") not in ("measured", "validated", "calibrated") or not mount.get("T_robot_sensor"):
                    continue
                body = np.asarray(rigid_transform(mount["T_robot_sensor"]))
                origin = body[:3,3]
                end = origin + sample["distance_m"] * body[:3,0]
                sonar.append({"id": sample["id"], "origin": origin.tolist(), "end": end.tolist()})
            accepted = self.register(points, origins, normals, prior, stamp, sorted(set(heads)), sonar, proof)
            if placement_mount is not None and accepted is not None:
                self.surface_placements.accepted(packet, proof, accepted, placement_mount)
            if proof and self.state.get("source") == "lidar_scan_match" and self.state.get("observed_monotonic_s") == stamp:
                parked.matched(map_id, proof, self.pose)

    def register(self, points, origins, normals, prior, stamp, heads, sonar=(), proof=None):
        """Match a body-frame scan, reject deficient geometry, and persist accepted keyframes."""
        fit = None
        held = proof is not None and proof["pose"] is not None
        pose = proof["pose"] if held else prior
        source = proof.get("source", "drive_idle_window") if held else "scan_to_submap"
        if held:
            epoch = proof["view_epoch"] if "view_epoch" in proof else proof["drive"][:2]
            view = [*epoch, *proof["angles"]]
        if self.frames and not held:
            # Local keyframes also bound the work of one scan on long runs.
            nearest = sorted(self.frames, key=lambda f: np.linalg.norm(np.asarray(f["pose"])[:2, 3]-prior[:2, 3]))[:12]
            reference = np.concatenate([transform_points(f["pose"], f["ends"]) for f in nearest])
            ref_normals = np.concatenate([np.asarray(f["normals"]) @ np.asarray(f["pose"])[:3, :3].T for f in nearest])
            match = register_scan(points, prior, reference, ref_normals)
            if match is None or match[1]["observable_dof"] < 3:
                self.state = dict(valid=False, status="insufficient_scan_constraints", observed_monotonic_s=stamp)
                self.pose = prior
                return
            pose, fit = match
        self.pose = pose
        self.state = dict(valid=held or fit is not None, status="tracking" if held or fit else "submap_origin",
                          source=source if held else ("lidar_scan_match" if fit else "first_lidar_scan"), T_submap_body=pose.tolist(),
                          covariance=fit.get("covariance_xy_yaw") if fit else None, observed_monotonic_s=stamp,
                          robot_id=self.robot, map_id=self.map_id, units="m", fit=fit)
        last = self.frames[-1] if self.frames else None
        edges = []
        if last:
            delta = coordinates(relative(last["pose"], pose))
            if held:
                existing = next((f for f in reversed(self.frames) if f.get("parked_view") == view), None)
                if existing:
                    if "zones" in proof:
                        updated = range_evidence(existing,proof)
                        self.world.put_frames(self.robot,self.map_id,[updated],allow_first_origin=False)
                        self.frames[existing["key"]] = updated
                        if updated.get("head_mount") != existing.get("head_mount"):
                            self.surface_placements.clear()
                        existing = updated
                    return existing
            elif (np.linalg.norm(delta[:2]) < .10 and abs(delta[2]) < math.radians(8)
                    and 0 <= time.time()-last["observed_at"] < 3):
                return
            edges.append(dict(source=source, **{"from": last["key"]},
                              delta=delta.tolist(), sigma=[.04, .04, .035]))
        if last:
            old, new = last.get("odometry"), self.odom_factor
            if old and new and old["epoch"] == new["epoch"]:
                delta = coordinates(relative(old["pose"],new["pose"]))
                sigma = np.sqrt(np.asarray(old["variance"])+new["variance"])
                edges.append(dict(source="body_odometry", **{"from": last["key"]}, delta=delta.tolist(),
                                  sigma=sigma.tolist()))
            old, new = last.get("ahrs"), self.attitude_factor
            if old and new and old["epoch"] == new["epoch"]:
                increment = np.asarray(old["rotation"]).T @ new["rotation"]
                yaw = math.atan2(increment[1,0],increment[0,0])
                edges.append(dict(source="mounted_ahrs_yaw", **{"from": last["key"]}, delta=[0.,0.,yaw],
                                  sigma=[1.,1.,math.hypot(old["sigma"],new["sigma"])], weights=[0.,0.,1.]))
        visual = self.visual
        camera = ({"solution_id": visual[2], "pose": visual[3]}
                  if visual and visual[1] == self.map_id and 0 <= stamp-visual[0] <= .2 else None)
        if camera and last and last.get("camera") and camera["solution_id"] == last["camera"]["solution_id"]:
            displacement = coordinates(relative(last["camera"]["pose"], camera["pose"]))
            # Admit only compatible translation/heading in the independent scan fit's basin.
            difference = displacement - np.asarray(edges[0]["delta"])
            if np.linalg.norm(difference[:2]) < .12 and abs(angle(difference[2])) < .14:
                edges.append(dict(source="camera_metric_delta", **{"from": last["key"]},
                                  delta=displacement.tolist(), sigma=[.08,.08,.08]))
        key = len(self.frames)
        frame = dict(key=key, pose=pose.tolist(), origins=np.asarray(origins).tolist(),
                     ends=np.asarray(points).tolist(), normals=np.asarray(normals).tolist(),
                     observed_at=time.time(), heads=heads, edges=edges, sonar=list(sonar), camera=camera,
                     odometry=self.odom_factor, ahrs=self.attitude_factor)
        if held:
            frame["parked_view"] = view
            if "head_tick" in proof:
                frame["angular_status"] = proof["angular_status"]
                frame["commanded_mount"] = proof["commanded_mount"]
                frame["head_mount"] = proof["head_mount"]
                frame["camera_rotation"] = proof.get("camera_rotation")
                frame["projection"] = proof["projection"]
                frame["zones"] = proof["zones"]
                frame["capture_monotonic_us"] = proof["head_tick"]
                frame["pose_source"] = "signed_neutral_drive" if proof["drive"] else "operator_stationary"
                frame = range_evidence(frame,proof)
        changed = [frame]
        if key >= 5 and not held:
            candidates = [f for f in self.frames[:-4] if np.linalg.norm(np.asarray(f["pose"])[:2, 3]-pose[:2, 3]) <= .4]
            if candidates:
                ref = candidates[0]
                target = transform_points(ref["pose"], ref["ends"])
                normal = np.asarray(ref["normals"]) @ np.asarray(ref["pose"])[:3, :3].T
                closure = register_scan(points, pose, target, normal)
                if closure and closure[1]["observable_dof"] == 3 and closure[1]["inliers"] >= 16:
                    delta = coordinates(relative(ref["pose"], closure[0]))
                    edges.append(dict(source="lidar_loop_closure", **{"from": ref["key"]},
                                      delta=delta.tolist(), sigma=[.02,.02,.02]))
                    changed = copy.deepcopy(self.frames) + [frame]
                    optimize(changed)
        settings = getattr(self.service, "config", {}).get("mapping", {})
        anchor = settings.get("survey_anchor")
        if anchor and anchor.get("map_id") != self.map_id:
            anchor = None
        writes = [f for f in changed if f["key"] >= key or not np.allclose(
            f["pose"],self.frames[f["key"]]["pose"],rtol=0.,atol=1e-8)]
        if getattr(self.service, "robot_definition", {}).get("gimbal"):
            self.world.put_frames(self.robot, self.map_id, writes, anchor=anchor, allow_first_origin=False)
        else:
            self.world.put_frames(self.robot, self.map_id, writes, anchor=anchor)
        if any(f["key"] < key for f in writes):
            self.surface_placements.clear()
        if proof and proof.get("source") == "stationary_gimbal_scan":
            self.stationary.range_aims.add(tuple(proof["angles"]))
        self.frames = changed if len(changed) > 1 else self.frames + [frame]
        self.pose = np.array(frame["pose"])
        self.state["T_submap_body"] = self.pose.tolist()
        if not self.stationary_map and (key in (0, 1) or key % 5 == 0):
            self.world.try_link(self.robot, self.map_id)
        return frame

    def apply_visual_sweep(self, map_id, session, boot, estimates, qualified=True):
        from gimbal_camera_fusion import rotate_frame
        # A solved rotation can arrive after that view's last range return. Update
        # all affected rays, including a stopped or previously selected submap.
        with self.lock:
            active = self.map_id == map_id
            frames = self.frames if active else self.world.frames(self.world.revision,self.robot,map_id).values()
            updates = []
            for frame in frames:
                view = frame.get("parked_view",[])
                if len(view) != 5 or view[0] != session or view[2] != boot or "head_mount" not in frame:
                    continue
                estimate = estimates.get(tuple(view[-2:]))
                status = (estimate["source"] if estimate else
                          "awaiting_visual_orientation" if qualified else "commanded_gimbal")
                if estimate != frame.get("camera_rotation") or status != frame.get("angular_status"):
                    updated = rotate_frame(frame,estimate,self.service.robot_definition["gimbal"])
                    updates.append(dict(updated,angular_status=status))
            if updates:
                self.world.put_frames(self.robot,map_id,updates,allow_first_origin=False)
                if active:
                    for frame in updates:
                        self.frames[frame["key"]] = frame
                    self.surface_placements.clear()

    def reanchor_home(self, home, *, submap_id=None):
        """Reset odometry/IMU increment baselines after a confirmed return to the stored world pose."""
        with self.lock:
            loc = self.location()
            if not loc.get("valid"):
                raise ValueError("lost_localization")
            if submap_id is None:
                if "T_world_body" not in loc:
                    raise ValueError("lost_localization")
                link = self.world.links(self.world.revision)[self.robot, self.map_id]
                self.pose = np.linalg.solve(link["T_world_submap"], home)
            elif submap_id == self.map_id:
                self.pose = np.asarray(home)
            else:
                raise ValueError("home_submap_changed")
            self.attitude = self.odom = None
            self.state.update(valid=False, status="awaiting_home_scan_match", T_submap_body=self.pose.tolist())
            self.surface_placements.clear()

    def location(self):
        with self.lock:
            result = dict(self.state)
            if self.map_id != self.service.map_id or time.monotonic()-result.get("observed_monotonic_s", -math.inf) > 1.:
                result.update(valid=False, status="awaiting_fresh_scan")
            revision = self.world.revision
            link = self.world.links(revision).get((self.robot, self.map_id))
            if result["valid"] and link:
                result.update(world_id=self.world.world_id, T_world_body=(
                    np.asarray(link["T_world_submap"]) @ self.pose).tolist())
            if self.stationary:
                result.setdefault("map_id", self.service.map_id)
                result["stationary_scan"] = self.stationary.status()
                if not self.stationary.active and result.get("source") == "stationary_gimbal_scan":
                    result.update(valid=False, status=self.stationary.reason)
                    result.pop("T_world_body", None)
            return dict(result, range_revision=revision)
