"""A commanded head raster holds one local chassis origin for the scan's lifetime."""
import time
from uuid import uuid4

import numpy as np


class StationaryScan:
    # The head normally sends several packets per second, including during travel.
    HEAD_TIMEOUT_S = 8.

    def __init__(self, graph):
        self.graph = graph
        from gimbal_camera_fusion import CameraSweep
        self.camera = CameraSweep(graph)
        self.map_id = self.session_id = None
        self.range_aims = set()
        self.raster = None
        self.active = False
        self.reason = "idle"
        self.control_mask = 0
        self.started = self.last_head = 0.
        self.stream = self.drive = self.pose = None

    def stop(self, reason):
        if self.active:
            self.active, self.reason = False, reason
            self.graph.state = dict(valid=False, status=reason, map_id=self.map_id)
            self.camera.stop()

    def applied(self, event):
        # The shared control subscriber filters to the configured rover drive resource.
        with self.graph.lock:
            if event.get("stage") == "applied" and type(event.get("commanded_mask")) is int:
                self.control_mask = event["commanded_mask"]
                if self.control_mask:
                    self.stop("drive_moved")

    def status(self):
        if self.active and time.monotonic() - self.last_head > self.HEAD_TIMEOUT_S:
            self.stop("head_disconnected")
        if self.active and self.graph.service.map_id != self.map_id:
            self.stop("map_changed")
        report = dict(active=self.active, status=self.reason, visual=self.camera.status(),
                    observed_view_count=len(self.range_aims), map_id=self.map_id, session_id=self.session_id,
                    pose_source="signed_neutral_drive" if self.drive else "operator_stationary",
                    keyframe_count=len(self.graph.frames) if self.map_id == self.graph.map_id else 0)

        if self.raster:
            report["raster"] = self.raster
        return report

    def begin(self, command_start, raster=None):
        graph, service = self.graph, self.graph.service
        if self.status()["active"]:
            return
        parked = service.parked_head
        sample, anchor = parked.baseline(service.map_id) if parked else (None, None)
        drive = sample[0] if sample else None
        if self.control_mask or (drive and drive[2]):
            self.reason = "drive_moving"
            return
        if anchor is None:
            info = service.store.create_map(service._map_metadata({"acquisition": "stationary_gimbal_scan"}))
            service.atlas.register(info["map_id"])
            service._open_map(info["map_id"])
        graph._activate(service.map_id)
        self.map_id = service.map_id
        self.pose = np.eye(4) if anchor is None else anchor
        self.drive, self.stream = drive, None
        self.grid_side = None
        self.range_aims = set()
        self.session_id = str(uuid4())
        self.started = max(command_start, sample[2]) if drive else command_start
        self.last_head = time.monotonic()
        self.active, self.reason = True, "scanning"
        self.raster = raster
        self.camera.begin(self.session_id,self.map_id,self.started,raster)
        graph.state = dict(valid=False, status="awaiting_settled_scan", map_id=self.map_id)
        if anchor is None:
            graph.stationary_map = True

    def verify_drive(self, proof, end):
        """Read after exposure, outside both the graph lock and command path."""
        if not proof["drive"]:
            return True
        if time.monotonic() < end:
            return False
        parked = self.graph.service.parked_head
        with parked.lock:
            sample = parked.sample()
        if sample and sample[0] == proof["drive"]:
            return True
        with self.graph.lock:
            if self.session_id == proof["view_epoch"][0]:
                self.stop("drive_changed" if sample else "drive_disconnected")
        return False

    def capture(self, packet, raw, bounds):
        """Called under the graph lock before integrating a live scan session's packet."""
        if not self.status()["active"] or bounds[0] < self.started:
            return
        stream = (packet["receiver_id"], packet["boot_id"])
        pose = raw.get("gimbal") or {}
        tick = raw.get("observed_monotonic_us")
        if self.stream and stream != self.stream:
            self.stop("head_rebooted")
            return
        if pose.get("valid") is False or type(tick) is not int or pose.get("observed_monotonic_us") != tick:
            return
        if pose.get("scanning") is False:
            self.stop("head_stopped")
            return
        if pose.get("scanning") is not True:
            return
        self.last_head = time.monotonic()
        self.stream = stream
        from rover_gimbal import valid_angles
        if pose.get("settled") is not True or not valid_angles(pose):
            return
        return dict(pose=self.pose, angles=[pose["pan_deg"], pose["tilt_deg"]],
                    source="stationary_gimbal_scan", view_epoch=[self.session_id, *stream],
                    head_tick=tick, drive=self.drive)
