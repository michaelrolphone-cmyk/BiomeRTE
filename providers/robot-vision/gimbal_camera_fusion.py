"""Fit rotation from capture-clock RGB keyframes without blocking camera or LiDAR delivery."""
import logging
import time
from collections import OrderedDict
from threading import Condition, Thread

import numpy as np

from rover_gimbal import OPTICAL_TO_BODY, valid_angles


def visual_mount(model, rotation):
    relative = np.asarray(rotation, dtype=float)
    if (relative.shape != (3,3) or not np.isfinite(relative).all() or
            not np.allclose(relative.T @ relative, np.eye(3), atol=1e-4) or
            not np.isclose(np.linalg.det(relative), 1., atol=1e-4)):
        raise ValueError("invalid_optical_rotation")
    mount = np.eye(4)
    mount[:3,:3] = OPTICAL_TO_BODY @ relative
    head = mount[:3,:3] @ OPTICAL_TO_BODY.T
    yaw = np.arctan2(head[1,0], head[0,0])
    c, s = np.cos(yaw), np.sin(yaw)
    pan = np.array([[c,-s,0],[s,c,0],[0,0,1]])
    mount[:3,3] = model["pivot_body_m"] + pan @ model["tilt_axis_from_pan_m"] + head @ model["lidar_from_tilt_m"]
    return mount


def rotate_frame(frame, estimate, model):
    """Always reproject from the existing ray's actual optical basis. Body pose is fixed."""
    old = np.asarray(frame["head_mount"])
    new = (visual_mount(model, estimate["R_neutral_from_optical"]) if estimate
           else np.asarray(frame["commanded_mount"]))
    basis = old[:3,:3] @ new[:3,:3].T
    ends = (np.asarray(frame["ends"]).reshape(-1,3)-np.asarray(frame["origins"]).reshape(-1,3)) @ basis + new[:3,3]
    return dict(frame, ends=ends.tolist(), origins=[new[:3,3].tolist() for _ in ends],
                normals=(np.asarray(frame["normals"]).reshape(-1,3) @ basis).tolist(), head_mount=new.tolist(),
                camera_rotation=estimate)


class CameraSweep:
    def __init__(self, graph):
        self.graph = graph
        self.changed = Condition()
        self.current = self.worker = None
        self.pending = OrderedDict()
        self.closed = False

    def begin(self, session, map_id, started):
        with self.changed:
            self.current = dict(session=session, map_id=map_id, started=started, closed=False, boot=None,
                                accepted=set(), range_aims=set(), offered={}, transit={}, poses={}, estimator=None, has_visual=False,
                                processed=0, solved_frames=0, last_solve=0.,
                                status="awaiting_camera_overlap", revision=0)

    def stop(self):
        with self.changed:
            if self.current:
                run = self.current
                run["closed"] = True
                if run["estimator"] is not None:
                    self.pending[(run["session"],None)] = (run, None)
                self.changed.notify()

    def status(self):
        with self.changed:
            run = self.current
            if not run:
                return dict(status="idle", views=0, solved_views=0)
            return dict(status=run["status"], views=len(run["accepted"]), solved_views=len(run["poses"]),
                        revision=run["revision"])

    def offer(self, captured):
        packet = captured.metadata.get("sensor_packet") or {}
        head = packet.get("gimbal") or {}
        tick = packet.get("capture_monotonic_us")
        boot = packet.get("boot_id")
        interval = captured.metadata.get("capture_host_monotonic_interval_s")
        if (packet.get("receiver_id") != self.graph.service.config["camera"].get("source_id")
                or type(tick) is not int or head.get("observed_monotonic_us") != tick or not boot
                or not valid_angles(head) or head.get("valid") is not True or head.get("scanning") is not True
                or type(head.get("settled")) is not bool or not captured.jpeg_bytes or not interval
                or captured.metadata.get("frame_id") != packet.get("frame_id")):
            return
        with self.changed:
            run = self.current
            if self.closed or not run or run["closed"] or interval[0] < run["started"]:
                return
            if run["boot"] and run["boot"] != boot:
                return
            run["boot"] = boot
            from gimbal_capture_calibration import capture_binding
            binding = capture_binding(self.graph.service.robot_definition,packet)
            if "binding" in run and binding != run["binding"]:
                return
            run["binding"] = binding
            key = (head["pan_deg"],head["tilt_deg"])
            settled = head["settled"]
            if len(self.pending) >= 90:
                return
            if settled:
                times = run["offered"].setdefault(key, [])
                if len(times) >= 2 or (times and tick-times[-1] < 500000):
                    return
                times.append(tick)
            else:
                # Transit images bridge sparse wide-angle overlaps. They carry no range pose.
                count = run["transit"].get(key, 0)
                if count >= 2 or sum(run["transit"].values()) >= 40:
                    return
                run["transit"][key] = count+1
            item = (key, settled, packet["frame_id"], captured.jpeg_bytes, packet["width"], packet["height"])
            self.pending[(run["session"], packet["frame_id"])] = run, item
            if self.worker is None:
                self.worker = Thread(target=self._run, name="gimbal-camera-slam", daemon=True)
                self.worker.start()
            self.changed.notify()

    def _run(self):
        while True:
            with self.changed:
                self.changed.wait_for(lambda: self.pending or self.closed)
                if self.closed:
                    return
                _, (run,item) = self.pending.popitem(last=False)
            try:
                if item:
                    key, settled, frame_id, jpeg, width, height = item
                    if run["estimator"] is None:
                        from visual_gimbal_rotation import VisualGimbalRotation
                        from gimbal_capture_calibration import load_qualified
                        profile = load_qualified(self.graph.service.state_dir,run["binding"])
                        run["estimator"] = VisualGimbalRotation(width,height,intrinsics=profile.get("intrinsics"),
                                                               response=profile.get("head_response"))
                        run["prior_response"] = profile.get("head_response") is not None
                    result = run["estimator"].add_view(key, jpeg, frame_id, settled=settled)
                    with self.changed:
                        if result.get("accepted"):
                            run["processed"] += 1
                        if settled and result.get("accepted"):
                            run["accepted"].add(key)
                        elif settled:
                            if run["offered"].get(key):
                                run["offered"][key].pop(0)
                with self.changed:
                    more = any(other is run for other,_ in self.pending.values())
                    if more or (not run.get("prior_response") and (
                            (0,0) not in run["accepted"] or len(run["accepted"]) < 2)):
                        continue
                    if not run["closed"] and run["processed"] < run["solved_frames"]+8:
                        delay = run["last_solve"] + 2 - time.monotonic()
                        if delay > 0 and self.changed.wait_for(lambda: self.pending or self.closed, delay):
                            continue
                    keys = list(run["range_aims"] | run["accepted"])
                    if run["solved_frames"] == run["processed"] and not run["closed"]:
                        continue
                summary = run["estimator"].solve()
                poses = {}
                for key in keys:
                    estimate = run["estimator"].rotation_for(*key)
                    if estimate:
                        visual_mount(self.graph.service.robot_definition["gimbal"],estimate["R_neutral_from_optical"])
                        poses[key] = dict(estimate, boot_id=run["boot"], session_id=run["session"])
                with self.graph.lock:
                    qualified = run["has_visual"] or bool(poses)
                    self.graph.apply_visual_sweep(run["map_id"],run["session"],run["boot"],poses,qualified)
                    with self.changed:
                        run["has_visual"] = qualified
                        run["solved_frames"] = run["processed"]
                        run["last_solve"] = time.monotonic()
                        run["poses"] = poses
                        run["revision"] = summary.get("revision", run["revision"]+1)
                        run["status"] = "camera_rotation" if poses else "awaiting_camera_overlap"
                        finished = run["closed"] and not any(other is run for other,_ in self.pending.values())
                if finished and poses:
                    self.graph.world.try_link(self.graph.robot,run["map_id"])
            except Exception as error:
                with self.changed:
                    run["status"] = "camera_rotation_error:" + type(error).__name__
                logging.getLogger(__name__).exception("Gimbal camera estimate unavailable")

    def lookup(self, session, boot, angles):
        with self.changed:
            run = self.current
            if run and run["session"] == session and run["boot"] in (None,boot):
                run["range_aims"].add(tuple(angles))
                return run["poses"].get(tuple(angles)), run["has_visual"]
            return None, False

    def close(self):
        with self.changed:
            self.closed = True
            self.pending.clear()
            self.changed.notify_all()
        if self.worker:
            self.worker.join()
