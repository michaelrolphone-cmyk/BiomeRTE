"""A measured room can be shared. Each robot owns its alignment to the surveyed start."""
import json
import math
from pathlib import Path
import threading
import time
from uuid import UUID

from bno_capture import observation
from vision_config import atomic_json


class SharedRoom:
    def __init__(self, path, state, robot_id):
        self.path = Path(path).expanduser()
        self.zero_path = Path(state) / "room-zero.json"
        self.robot_id = robot_id
        self.room = self.motion = self.last_position = None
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
                    survey={"calibration_grid": survey["survey"]["calibration_grid"]},
                    checkpoint={"received_at": survey["checkpoint"]["received_at"]})
        self.room = room
        return room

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
        room = self.room
        if room is None or room["world_id"] != inputs["world_id"]:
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
                           odometry=motion[1] if motion and 0 <= now-motion[0] < 1 else None)
                atomic_json(self.zero_path, ref)
                self.reference = ref
            return {k: ref[k] for k in ("reset_id", "world_id", "robot_id")} | {"ok": True}

    def orientation(self, snapshot):
        ref, room = self.reference, self.room
        if not room:
            return None
        world = room["world_id"]
        value = dict(schema="rover.world.orientation/1", world_id=world, valid=False, pose=None)
        if not ref or (ref["world_id"], ref["survey_revision"], ref["robot_id"]) != (
                world, room["survey_revision"], self.robot_id):
            return value
        now = time.monotonic()
        sample = self.attitude(snapshot, now)
        if sample is None or list(sample["reference_epoch"]) != ref["epoch"]:
            return value
        # Rotation about gravity in the BNO's navigation frame is independent of
        # the sensor's mounting axes. The surveyed body faces north at reset.
        a,b,c,d = sample["quaternion_wxyz"]
        w,x,y,z = ref["quaternion"]
        scalar = a*w + b*x + c*y + d*z
        vertical = d*w - a*z - b*y + c*x
        if math.hypot(scalar, vertical) < 1e-6:
            return value
        bearing = math.radians(room["reference"]["heading_deg"])
        heading = math.remainder(bearing - 2*math.atan2(vertical,scalar), 2*math.pi)
        T = room["reference"]["T_enu_body"]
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
        sin_yaw,cos_yaw = math.sin(heading),math.cos(heading)
        transform = [[sin_yaw,-cos_yaw,0,east],[cos_yaw,sin_yaw,0,north],[0,0,1,up],[0,0,0,1]]
        return dict(value,valid=True,reset_id=ref["reset_id"],pose=pose,T_enu_body=transform,
                    orientation_axes="survey_relative_heading",position_source=pose["source"])
