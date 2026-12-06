"""Fit rotation from capture-clock RGB keyframes without blocking camera or LiDAR delivery."""
import logging
import time
from tempfile import TemporaryFile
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
    if model.get("camera_optical_mirror_x"):
        # Both optical frames of the raw JPEG rotation have reversed image X.
        # Conjugating changes bases and keeps the physical alignment in SO(3).
        reflection = np.diag([-1.,1.,1.])
        relative = reflection @ relative @ reflection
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


# Compressed images stay bounded even if calibration temporarily takes longer than
# a dwell. Primary observations spill to anonymous local files under pressure.
JPEG_MEMORY_BUDGET = 24 * 1024 * 1024
MAX_JPEG_BYTES = 4_000_000
MAX_PENDING = 256
AUXILIARY_BUDGET = 64
SPILL_WRITE_BUDGET = MAX_JPEG_BYTES


class StagedJPEG:
    """Ownership of a compressed primary frame pending a disk write."""
    def __init__(self, data):
        self.data = data
        self.file = None


class CameraSweep:
    def __init__(self, graph):
        self.graph = graph
        self.changed = Condition()
        self.current = self.worker = self.spooler = None
        self.spills = OrderedDict()
        self.spill_write_bytes = 0
        self.pending = OrderedDict()
        self.pending_bytes = 0
        self.closed = False

    def begin(self, session, map_id, started, raster=None):
        with self.changed:
            self.current = dict(session=session, map_id=map_id, started=started,
                                dense=bool(raster and raster["unique_aims"]>25), closed=False, boot=None,
                                accepted=set(), range_aims=set(), offered={}, transit={}, poses={}, estimator=None, has_visual=False,
                                processed=0, solved_frames=0, last_solve=0., solve_duration=0.,last_settled=None, auxiliary=0,
                                spilled_primary=0, deferred_primary=0, skipped_auxiliary=0,
                                status="awaiting_camera_overlap", revision=0)

    def stop(self):
        with self.changed:
            if self.current:
                run = self.current
                if run["closed"]:
                    return
                run["closed"] = True
                if run["estimator"] is not None:
                    self.pending[(run["session"],None)] = (run, None)
                self.changed.notify_all()

    def status(self):
        with self.changed:
            run = self.current
            if not run:
                return dict(status="idle", views=0, solved_views=0)
            return dict(status=run["status"], views=len(run["accepted"]), solved_views=len(run["poses"]),
                        revision=run["revision"],queued_images=sum(r is run and item is not None
                                                        for r,item in self.pending.values()),
                        spilled_primary=run["spilled_primary"],deferred_primary=run["deferred_primary"],
                        skipped_auxiliary=run["skipped_auxiliary"])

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
            times = run["offered"].get(key, [])
            primary = settled and not times
            if settled:
                run["last_settled"] = key
                # Site-wide secondary evidence is useful at well-separated angles;
                # reserve capacity for first observations from later rows.
                if len(times) >= 2 or (times and (tick-times[-1] < 500000 or key[0]%30 or key[1]%15)):
                    return
            else:
                last = run["last_settled"]
                if last and abs(last[0]-key[0]) <= 10 and abs(last[1]-key[1]) <= 8:
                    return  # The settled views already have close angular spacing.
                if run["transit"].get(key,0) >= 2 or sum(run["transit"].values()) >= 40:
                    return
            item_key = run["session"],packet["frame_id"]
            if item_key in self.pending:
                return
            size = len(captured.jpeg_bytes)
            if size > MAX_JPEG_BYTES:
                return
            if not primary and (run["auxiliary"] >= AUXILIARY_BUDGET or
                                self.pending_bytes+size > JPEG_MEMORY_BUDGET or len(self.pending) >= MAX_PENDING):
                run["skipped_auxiliary"] += 1
                return
            if primary and len(self.pending) >= MAX_PENDING:
                # A pending duplicate/transit is expendable; never evict the first
                # settled observation for another aim.
                discard = next((k for k,(_,item) in self.pending.items() if item and not item[-1]),None)
                if discard is None:
                    run["deferred_primary"] += 1
                    return  # A later frame at this aim may still be admitted.
                prior, old = self.pending.pop(discard)
                self.pending_bytes -= len(old[3])
                prior["skipped_auxiliary"] += 1
                prior["auxiliary"] -= 1
            payload = captured.jpeg_bytes
            if primary and self.pending_bytes+size > JPEG_MEMORY_BUDGET:
                if self.spill_write_bytes+size > SPILL_WRITE_BUDGET:
                    run["deferred_primary"] += 1
                    return
                # Disk latency stays off the live-video and range-receipt paths.
                payload = StagedJPEG(captured.jpeg_bytes)
                self.spills[item_key] = run,key,tick,payload
                self.spill_write_bytes += size
                if self.spooler is None:
                    self.spooler = Thread(target=self._write_spills,name="gimbal-camera-spool",daemon=True)
                    self.spooler.start()
            else:
                self.pending_bytes += size
            if settled:
                run["offered"].setdefault(key,[]).append(tick)
            else:
                run["transit"][key] = run["transit"].get(key,0)+1
            if not primary:
                run["auxiliary"] += 1
            item = (key, settled, packet["frame_id"], payload, primary)
            self.pending[item_key] = run, item
            if self.worker is None:
                self.worker = Thread(target=self._run, name="gimbal-camera-slam", daemon=True)
                self.worker.start()
            self.changed.notify_all()

    def _write_spills(self):
        while True:
            with self.changed:
                self.changed.wait_for(lambda: self.spills or self.closed)
                if self.closed:
                    return
                id_,(run,key,tick,asset) = self.spills.popitem(last=False)
            f = None
            success = False
            try:
                f = TemporaryFile(dir=self.graph.service.state_dir)
                f.write(asset.data)
                f.seek(0)
                success = True
            except OSError:
                pass
            with self.changed:
                self.spill_write_bytes -= len(asset.data)
                asset.data = None
                if success and not self.closed:
                    asset.file = f
                    run["spilled_primary"] += 1
                else:
                    if f is not None:
                        try:
                            f.close()
                        except OSError:
                            pass
                    self.pending.pop(id_,None)
                    if tick in run["offered"].get(key,[]):
                        run["offered"][key].remove(tick)
                    run["deferred_primary"] += 1
                self.changed.notify_all()

    def _next_ready(self):
        if self.closed:
            return True
        if not self.pending:
            return False
        _,item = next(iter(self.pending.values()))
        return not item or not isinstance(item[3],StagedJPEG) or item[3].file is not None

    def _run(self):
        while True:
            with self.changed:
                self.changed.wait_for(self._next_ready)
                if self.closed:
                    return
                _, (run,item) = self.pending.popitem(last=False)
                if item and isinstance(item[3],bytes):
                    self.pending_bytes -= len(item[3])
            try:
                if item:
                    key, settled, frame_id, jpeg, _ = item
                    if isinstance(jpeg,StagedJPEG):
                        with jpeg.file as f:
                            jpeg = f.read()
                    if run["estimator"] is None:
                        from gimbal_capture_calibration import CaptureEstimator
                        run["estimator"] = CaptureEstimator(self.graph.service.state_dir,run["binding"],dense=run["dense"])
                        run["prior_response"] = run["estimator"].prior_response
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
                    if more:
                        continue
                    if not run.get("prior_response") and ((0,0) not in run["accepted"] or len(run["accepted"]) < 2):
                        if run["closed"]:
                            run["estimator"] = None
                        continue
                    batch = max(8,min(32,run["processed"]//4)) if run["dense"] else 8
                    if not run["closed"] and run["processed"] < run["solved_frames"]+batch:
                        interval = max(2.,min(15.,run["solve_duration"]*2)) if run["dense"] else 2.
                        delay = run["last_solve"] + interval - time.monotonic()
                        if delay > 0 and self.changed.wait_for(lambda: self.pending or self.closed, delay):
                            continue
                    keys = list(run["range_aims"] | run["accepted"])
                    if run["solved_frames"] == run["processed"] and not run["closed"]:
                        continue
                begin_fit = time.monotonic()
                summary = run["estimator"].solve()
                poses = {}
                for key in keys:
                    estimate = run["estimator"].rotation_for(*key)
                    if estimate:
                        visual_mount(self.graph.service.robot_definition["gimbal"],estimate["R_neutral_from_optical"])
                        poses[key] = dict(estimate, rotation_basis="native_jpeg_optical",
                                          boot_id=run["boot"], session_id=run["session"])
                with self.graph.lock:
                    qualified = run["has_visual"] or bool(poses)
                    self.graph.apply_visual_sweep(run["map_id"],run["session"],run["boot"],poses,qualified)
                    with self.changed:
                        run["has_visual"] = qualified
                        run["solved_frames"] = run["processed"]
                        run["last_solve"] = time.monotonic()
                        run["solve_duration"] = run["last_solve"]-begin_fit
                        run["poses"] = poses
                        run["revision"] = summary.get("revision", run["revision"]+1)
                        run["status"] = "camera_rotation" if poses else summary.get("status","awaiting_camera_overlap")
                        finished = run["closed"] and not any(other is run for other,_ in self.pending.values())
                if finished:
                    run["estimator"] = None
                    if poses:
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
            for _,item in self.pending.values():
                if item and isinstance(item[3],StagedJPEG) and item[3].file:
                    item[3].file.close()
            self.pending.clear()
            for _,_,_,asset in self.spills.values():
                self.spill_write_bytes -= len(asset.data)
            self.spills.clear()
            self.pending_bytes = 0
            self.changed.notify_all()
        if self.spooler:
            self.spooler.join()
        if self.worker:
            self.worker.join()
        self.current = None
