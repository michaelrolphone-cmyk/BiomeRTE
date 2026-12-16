"""Place an image-derived surface only against an accepted capture observation.

This is display provenance, not additional LiDAR measurements. Image publication
does no I/O and never waits for the graph or the optional drive sampler.
"""
import copy
import math
import time
from collections import OrderedDict
from uuid import uuid4

from navigation_frames import compose, rigid_transform


SCHEMA = "rover.surface.placement/1"
MAX_OBSERVATIONS = 96
MAX_PAIR_US = 180000


def _front(packet):
    lidar = packet.get("lidar")
    rows = lidar.get("sensors") if isinstance(lidar, dict) else None
    return next((row for row in rows if isinstance(row, dict) and row.get("id") == "front"), {}) if isinstance(rows, (list, tuple)) else {}


def _interval(value, maximum_width=.25):
    return (isinstance(value, (list, tuple)) and len(value) == 2
            and all(type(x) in (int, float) and math.isfinite(x) for x in value)
            and 0 <= value[0] <= value[1]
            and (maximum_width is None or value[1] - value[0] <= maximum_width))


def _range_observation(raw):
    """Only a complete, settled raw row can be replayed as the selected sample."""
    from rover_gimbal import valid_angles
    head = raw.get("gimbal")
    tick = raw.get("observed_monotonic_us")
    return (raw.get("id") == "front" and raw.get("valid") is True
            and raw.get("ready") is not False and raw.get("resolution") == 64
            and type(tick) is int and tick >= 0 and valid_angles(head)
            and head.get("valid") is not False and head.get("settled") is True
            and head.get("observed_monotonic_us") == tick
            and all(isinstance(raw.get(field), (list, tuple)) and len(raw[field]) == 64
                    and all(type(x) in (int, float) and math.isfinite(x) for x in raw[field])
                    for field in ("distance_mm", "target_status")))


def _same_aim(head, value):
    return all(abs(head[axis] - value[axis]) <= .01 for axis in ("pan_deg", "tilt_deg"))


class CapturePlacements:
    def __init__(self, graph):
        self.graph = graph
        self.observations = OrderedDict()
        self.clear()

    def clear(self):
        """Invalidate retained client geometry on pose, calibration or map changes."""
        self.observations.clear()
        self.geometry_revision = str(uuid4())
        self.calibration_id = getattr(self.graph.service, "calibration", {}).get("calibration_id")

    def accepted(self, packet, proof, frame, head_mount):
        """Called under the graph lock, after the accepted geometry is committed."""
        graph = self.graph
        if (not proof or proof.get("pose") is None or frame is None
                or not graph.state.get("valid")):
            return
        if self.calibration_id != graph.service.calibration["calibration_id"]:
            self.clear()
        raw = _front(packet)
        tick = raw.get("observed_monotonic_us")
        if not _range_observation(raw):
            return
        stationary = proof.get("source") == "stationary_gimbal_scan"
        if stationary and frame.get("angular_status") == "awaiting_visual_orientation":
            return
        mount = rigid_transform(frame.get("head_mount", head_mount))
        revision = graph.world.revision
        link = graph.world.links(revision).get((graph.robot, graph.map_id), {})
        drive = proof.get("drive")
        scan_id = (proof["view_epoch"][0] if stationary else
                   "parked:" + str(drive[0]) + ":" + str(drive[1]))
        value = dict(
            schema=SCHEMA, valid=True, units="m", map_id=graph.map_id, robot_id=graph.robot,
            geometry_revision=self.geometry_revision,
            range_revision=revision, scan_id=scan_id, range_frame_key=frame["key"],
            receiver_id=packet["receiver_id"], boot_id=packet["boot_id"],
            range_observed_monotonic_us=tick,
            range_observation=copy.deepcopy(raw),
            pan_deg=proof["angles"][0], tilt_deg=proof["angles"][1],
            calibration_id=graph.service.calibration["calibration_id"],
            reset_id=link.get("zero_id", scan_id),
            T_submap_lidar=compose(rigid_transform(frame["pose"]), mount),
            source="accepted_stationary_range_frame" if stationary else "accepted_parked_range_frame",
            stationary_qualification="signed_neutral_drive" if drive else "operator_stationary",
            angular_source=frame.get("angular_status", "commanded_gimbal"),
            coordinate_frame="submap", axes="x_forward_y_left_z_up",
            input_frame="lidar_optical", input_axes="x_right_y_down_z_forward",
            camera_lidar_translation_applied=False,
            mount_qualification=graph.service.robot_definition["gimbal"].get("offset_qualification", "unqualified"),
            navigation_usable=False,
        )
        if link.get("T_world_submap") is not None:
            value.update(world_id=graph.world.world_id,
                         T_world_submap=rigid_transform(link["T_world_submap"]),
                         world_registration_source=link.get("method"))
        identity = packet["receiver_id"], packet["boot_id"], tick
        self.observations[identity] = dict(
            value=value, stationary=stationary, drive=drive,
            anchor=proof.get("anchor"), bracket=proof.get("drive_bracket_s"),
            parked_view=copy.deepcopy(frame.get("parked_view")),
            pose=copy.deepcopy(frame["pose"]), mount=mount,
        )
        self.observations.move_to_end(identity)
        while len(self.observations) > MAX_OBSERVATIONS:
            self.observations.popitem(last=False)

    def for_capture(self, frame):
        """Return a detached, image-bound descriptor; never borrow the latest pose."""
        frame = frame if isinstance(frame, dict) else {}
        packet = frame.get("sensor_packet")
        packet = packet if isinstance(packet, dict) else {}
        result = dict(schema=SCHEMA, valid=False, frame_id=frame.get("frame_id"),
                      boot_id=packet.get("boot_id"), map_id=self.graph.service.map_id,
                      robot_id=self.graph.robot, geometry_revision=self.geometry_revision,
                      calibration_id=self.graph.service.calibration["calibration_id"])

        def unavailable(reason):
            return dict(result, reason=reason)

        tick = packet.get("capture_monotonic_us")
        boot = packet.get("boot_id")
        if (packet.get("schema") != "biome.capture.v1" or not isinstance(boot, str) or not boot
                or type(tick) is not int or tick < 0
                or packet.get("frame_id") != boot + ":" + str(tick)
                or frame.get("frame_id") != packet.get("frame_id")
                or packet.get("receiver_id") != self.graph.service.config["camera"].get("source_id")):
            return unavailable("capture_identity_unavailable")
        result["camera_capture_monotonic_us"] = tick
        head = packet.get("gimbal")
        head = head if isinstance(head, dict) else {}
        from rover_gimbal import valid_angles
        if (head.get("valid") is not True or head.get("settled") is not True
                or head.get("observed_monotonic_us") != tick or not valid_angles(head)):
            return unavailable("camera_head_pose_unsettled")
        interval = frame.get("capture_host_monotonic_interval_s")
        if not _interval(interval):
            return unavailable("capture_interval_unavailable")
        graph = self.graph
        if not graph.lock.acquire(blocking=False):
            return unavailable("placement_graph_busy")
        try:
            if self.calibration_id != graph.service.calibration["calibration_id"]:
                self.clear()
                result["geometry_revision"] = self.geometry_revision
                return unavailable("calibration_changed")
            result["geometry_revision"] = self.geometry_revision
            stationary = graph.stationary
            if graph.map_id != graph.service.map_id:
                return unavailable("map_changed")
            if graph.stationary_map and not stationary.active:
                return unavailable("awaiting_registered_scan")
            # The independent JPEG lane can omit LiDAR or snapshot a newer
            # range after the image exposure. Select only an already accepted
            # prior observation, never the latest pose or a post-capture row.
            candidates = [record for (receiver, epoch, observed), record in self.observations.items()
                          if receiver == packet["receiver_id"] and epoch == boot
                          and 0 <= tick - observed <= MAX_PAIR_US]
            if not candidates:
                return unavailable("paired_range_unavailable")
            candidates = [record for record in candidates if _same_aim(head, record["value"])
                          and _same_aim(record["value"]["range_observation"]["gimbal"], record["value"])]
            if not candidates:
                return unavailable("capture_aim_changed")
            record = max(candidates, key=lambda entry: entry["value"]["range_observed_monotonic_us"])
            value = record["value"]
            result["range_observed_monotonic_us"] = value["range_observed_monotonic_us"]
            if value["map_id"] != graph.map_id:
                return unavailable("map_changed")
            if value["calibration_id"] != graph.service.calibration["calibration_id"]:
                return unavailable("calibration_changed")
            key = value["range_frame_key"]
            accepted = graph.frames[key] if 0 <= key < len(graph.frames) else None
            if (accepted is None or accepted.get("parked_view") != record["parked_view"]
                    or accepted["pose"] != record["pose"]
                    or accepted.get("head_mount", record["mount"]) != record["mount"]):
                return unavailable("accepted_geometry_changed")
            if record["stationary"]:
                if (not stationary.active or stationary.session_id != value["scan_id"]
                        or stationary.stream != (packet["receiver_id"], boot)
                        or head.get("scanning") is not True or interval[0] < stationary.started
                        or time.monotonic() - stationary.last_head > stationary.HEAD_TIMEOUT_S):
                    return unavailable("stationary_capture_ended")
            elif not graph.state.get("valid"):
                return unavailable("parked_localization_lost")
            if record["drive"]:
                parked = graph.service.parked_head
                sample = parked.latest if parked else None
                if (not sample or sample[0] != record["drive"] or sample[0][2]
                        or sample[1] < interval[1]):
                    return unavailable("camera_drive_bracket_incomplete")
                if not record["stationary"]:
                    bracket = record["bracket"]
                    if (parked.anchor is not record["anchor"] or not _interval(bracket, None)
                            or bracket[0] > interval[0]):
                        return unavailable("parked_anchor_changed")
            return dict(copy.deepcopy(value), frame_id=frame["frame_id"],
                        camera_capture_monotonic_us=tick,
                        capture_host_monotonic_interval_s=list(interval))
        finally:
            graph.lock.release()
