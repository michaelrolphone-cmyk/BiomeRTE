"""A measured room can be shared. Each robot owns its alignment to the surveyed start."""
import json
import math
from pathlib import Path
import threading
import time
from uuid import UUID

import numpy as np
from bno_capture import observation
from lidar_fusion import zone_points
from navigation_frames import rigid_transform
from stream_derivations import rotation
from vision_config import atomic_json

FRONT_OPTICAL_TO_BODY = [[0, 0, 1, 0], [-1, 0, 0, 0], [0, -1, 0, 0], [0, 0, 0, 1]]
DEPTH_GRID = dict(fov_horizontal_deg=45, fov_vertical_deg=45, valid_statuses=[5, 9],
                  flip_x=True, flip_y=True, distance_semantics="axial_z")


def range_metadata_for_room(room, range_world_id, binding):
    metadata = {"room_survey": room}
    if not isinstance(binding, dict) or (binding.get("range_world_id"), binding.get("room_world_id"),
            binding.get("origin")) != (range_world_id, room["world_id"], "floor_at_surveyed_start"):
        return metadata
    if room["units"] != "m" or room["axes"] != ["east", "north", "up"]:
        return metadata
    ref = room["reference"]
    pose = rigid_transform(ref["T_enu_body"])
    # Range-world X is forward, Y left and Z up. The floor at the marked
    # start is zero; sensor mounting height is already present in the scans.
    frame = room["survey"].get("coordinate_frame", {})
    floor = frame.get("floor_z", 0)
    unit = frame.get("default_unit", "m")
    if not isinstance(floor, (float, int)) or not math.isfinite(floor) or unit not in ("inches", "m"):
        return metadata
    yaw = math.radians(ref["heading_deg"])
    c, s = math.cos(yaw), math.sin(yaw)
    transform = [[s,-c,0,pose[0][3]], [c,s,0,pose[1][3]],
                 [0,0,1,floor * (.0254 if unit == "inches" else 1.)], [0,0,0,1]]
    metadata["range_registration"] = dict(range_world_id=range_world_id, room_world_id=room["world_id"],
        survey_revision=room["survey_revision"], method="surveyed_start", T_enu_range=transform)
    return metadata

class SharedRoom:
    def __init__(self, path, state, robot_id):
        self.path = Path(path).expanduser()
        self.zero_path = Path(state) / "room-zero.json"
        self.robot_id = robot_id
        self.room = self.motion = self.last_position = None
        self.projected = (None, None)
        self.lock = threading.Lock()
        try:
            self.reference = json.loads(self.zero_path.read_text())
        except FileNotFoundError:
            self.reference = None

    def geometry(self, atlas_id):
        survey = json.loads(self.path.read_text())
        if survey["schema"] != "rover.survey.world/1":
            raise ValueError("Unrecognized room survey")
        room = {k: survey[k] for k in ("world_id", "schema", "survey_revision", "units", "axes")}
        room.update(atlas_id=atlas_id,
                    features=[f for f in survey["features"] if f["kind"] in
                              {"wall", "door", "furniture", "radio", "route", "grid"}],
                    reference={k: survey["reference"][k] for k in ("T_enu_body", "heading_deg")},
                    survey={k: survey["survey"][k] for k in ("coordinate_frame", "room", "furniture",
                            "fixed_ranging_radios", "calibration_grid") if k in survey["survey"]},
                    checkpoint={"received_at": survey["checkpoint"]["received_at"]})
        grid = survey.get("visual_grid_reference", {})
        if survey.get("visual_grid_survey_revision") == room["survey_revision"] and grid.get("landmarks_enu_m"):
            room["visual_grid_reference"] = {"landmarks_enu_m": grid["landmarks_enu_m"]}
        self.room = room
        return room

    def range_metadata(self, range_world_id, binding):
        """The room survives missing localization. Only the designated range origin is placed in it."""
        room = self.geometry(range_world_id)
        return range_metadata_for_room(room, range_world_id, binding)

    @staticmethod
    def attitude(snapshot, now):
        if snapshot is None:
            return None
        packet, interval = snapshot
        sample = observation(packet)
        if sample is None:
            return None
        age = now - interval[0] + (packet["capture_monotonic_us"] - sample["observed_monotonic_us"]) / 1e6
        return sample if 0 <= age < 1 else None

    def observe_motion(self, motion, captured):
        odom = motion.get("servo_odometry") or {}
        if odom.get("calibration_valid") and odom.get("continuous_from_origin") and all(
                math.isfinite(odom.get(k, math.nan)) for k in ("x_mm", "y_mm", "heading_rad")):
            self.motion = (captured, {"session": motion["session"], **odom})
        else:
            self.motion = None

    def zero(self, inputs, snapshot):
        if set(inputs) != {"robot_id", "world_id", "request_id"} or inputs["robot_id"] != self.robot_id:
            raise ValueError("Wrong robot for surveyed start")
        request_id = str(UUID(inputs["request_id"]))
        room = self.room or self.geometry(inputs["world_id"])
        if room["world_id"] != inputs["world_id"]:
            raise ValueError("Surveyed room has changed")
        with self.lock:
            ref = self.reference
            revision = room["survey_revision"]
            if not (ref and ref["reset_id"] == request_id and ref["world_id"] == room["world_id"]
                    and ref["survey_revision"] == revision):
                now = time.monotonic()
                sample = self.attitude(snapshot, now)
                if sample is None:
                    raise ValueError("Waiting for a fresh spider IMU reading")
                motion = self.motion
                ref = dict(robot_id=self.robot_id, reset_id=request_id, world_id=room["world_id"],
                           survey_revision=revision, epoch=list(sample["reference_epoch"]),
                           quaternion=sample["quaternion_wxyz"],
                           imu_part=sample["product_part_number"], imu_report=sample["report"],
                           imu_accuracy=sample["accuracy"],
                           odometry=motion[1] if motion and 0 <= now-motion[0] < 1 else None)
                atomic_json(self.zero_path, ref)
                self.reference = ref
            return {k: ref[k] for k in ("reset_id", "world_id", "robot_id")} | {"ok": True}

    @staticmethod
    def compatible_reference(ref, sample):
        saved = ref["epoch"]
        epoch = list(sample["reference_epoch"])
        if epoch == saved:
            return True
        # A full device boot resets the ESP clock and sequence counters. Its
        # magnetically referenced SH-2 rotation vector still uses earth axes.
        # A tare, in-session sensor reset or different module needs explicit alignment.
        part = sample["product_part_number"]
        clean = [0, "", 0]
        return (len(saved) == 5 and saved[0] == epoch[0] and saved[1] != epoch[1]
                and saved[2:] == epoch[2:] == clean and type(part) is int and part > 0
                and ref.get("imu_part") == part
                and sample["report"] == ref.get("imu_report") == "SH2_ROTATION_VECTOR"
                and ref.get("imu_accuracy") in (2, 3) and sample["accuracy"] in (2, 3)
                and sample["coordinate_frame"] == "sensor_body_unmounted")

    def orientation(self, snapshot, *, at_capture=False):
        ref, room = self.reference, self.room
        if not room:
            return None
        world = room["world_id"]
        value = dict(schema="rover.world.orientation/1", world_id=world, valid=False, pose=None)
        if not ref or (ref["world_id"], ref["survey_revision"], ref["robot_id"]) != (
                world, room["survey_revision"], self.robot_id):
            return value
        now = time.monotonic()
        # Pair a measured ray with attitude at its own exposure even when
        # transport is late. The live zero operation still requires fresh input.
        sample = self.attitude(snapshot, snapshot[1][0] if at_capture and snapshot else now)
        if sample is None or not self.compatible_reference(ref, sample):
            return value
        T = room["reference"]["T_enu_body"]
        bearing = math.radians(room["reference"]["heading_deg"])
        initial = rotation({"valid": True, "quaternion_wxyz": ref["quaternion"]})
        current = rotation({"valid": True, "quaternion_wxyz": sample["quaternion_wxyz"]})
        if initial is None or current is None:
            return value
        survey_rotation = np.asarray(T)[:3, :3]
        body = survey_rotation if np.array_equal(current, initial) else current @ initial.T @ survey_rotation
        heading = math.atan2(body[0, 0], body[1, 0])
        pitch = math.asin(float(np.clip(body[2, 0], -1, 1)))
        roll = math.atan2(-body[2, 1], body[2, 2])
        east,north,up = [r[3] for r in T[:3]]
        motion, start = self.motion, ref["odometry"]
        held = True
        last = self.last_position
        if last and last[0] == ref["reset_id"]:
            east, north = last[1:]
        if motion and start and 0 <= now-motion[0] < 1:
            odom = motion[1]
            if all(start[k] == odom[k] for k in ("session", "origin_epoch", "calibration_revision")):
                dx,dy = [(odom[k]-start[k])/1000 for k in ("x_mm","y_mm")]
                angle = bearing + start["heading_rad"]
                east = T[0][3] + dx*math.sin(angle)-dy*math.cos(angle)
                north = T[1][3] + dx*math.cos(angle)+dy*math.sin(angle)
                self.last_position = (ref["reset_id"], east, north)
                held = False
        pose = dict(x=east,y=up,z=north,yaw=heading,speed=0,steering=0,
                    source="Surveyed start" if held else "Servo odometry",
                    orientationSource="BNO085 relative to surveyed north",positionHeld=held)
        transform = np.eye(4)
        transform[:3, :3] = body
        transform[:3, 3] = (east, north, up)
        pose["rotation"] = (body[[0, 2, 1], :] @ np.array([[0,0,1],[-1,0,0],[0,1,0]])).tolist()
        attitude = dict(valid=True, roll_deg=math.degrees(roll), pitch_deg=math.degrees(pitch),
                        yaw_deg=math.degrees(heading), sampled_uptime_ms=sample["observed_monotonic_us"]/1000,
                        boot_id=sample["boot_id"])
        return dict(value, valid=True, reset_id=ref["reset_id"], pose=pose, T_enu_body=transform.tolist(),
                    body_attitude=attitude, orientation_axes="survey_relative_body", position_source=pose["source"])

    def display_scan(self, packet, interval, mount, orientation):
        """Only the physical head, at acquisition time. Display rays never enter the persistent map."""
        rows = (packet.get("lidar") or {}).get("sensors") or []
        raw = next((row for row in rows if row.get("id") == mount["wire_id"]), None)
        if raw is None:
            return None
        row = dict(raw, id="front", wire_id=mount["wire_id"])
        latest = dict(boot_id=packet["boot_id"], received_monotonic=interval[0],
                      sensors=[dict(sensor_id="front", raw=row)])
        result = dict(latest=latest, world_hits=[], world_id=(orientation or {}).get("world_id"),
                      reset_id=(orientation or {}).get("reset_id"))
        if not (orientation or {}).get("valid"):
            return result
        captured = packet["capture_monotonic_us"]
        key = (result["world_id"], result["reset_id"], packet["boot_id"], raw.get("observed_monotonic_us"),
               raw.get("sequence"))
        if self.projected[0] == key:
            return {**result, **self.projected[1]}
        points = zone_points(raw, DEPTH_GRID, captured)
        measured = mount.get("T_robot_sensor")
        optical = np.asarray(orientation["T_enu_body"]) @ np.asarray(measured or FRONT_OPTICAL_TO_BODY)
        hits = []
        if points:
            observed = time.time() - time.monotonic() + interval[0] - (captured-raw["observed_monotonic_us"])/1e6
            for point in points:
                xyz = optical[:3, :3] @ point["xyz_sensor_m"] + optical[:3, 3]
                hits.append(dict(sensor_id="front", zone=point["zone"], xyz_m=xyz.tolist(), t=observed))
        projected = dict(world_hits=hits, projection_qualification="measured_mount" if measured else "nominal_forward_mount")
        self.projected = (key, projected)
        return {**result, **projected}
