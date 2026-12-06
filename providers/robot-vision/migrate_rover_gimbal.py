#!/usr/bin/env python3
"""Adopt the C3 drive and S3 pan/tilt head in the existing Rover world."""
import argparse
import copy
import hashlib
import hmac
from contextlib import ExitStack
import json
from pathlib import Path

from robot_profiles import robot_identity
from setup_macos_app import _exclusive_lock
from vision_config import atomic_json

CHASSIS = "rover-c3-gimbal-v1"
RECEIVER = "rover-gimbal-s3"
DRIVE = "stepper.c3.146393940f28"


def read(path):
    return json.loads(path.read_text())


def prepare(state, profile):
    config = read(state / "config.json")
    if robot_identity(config) != {"robot_id": "rover", "model": "rover"}:
        raise ValueError("driving_rover_instance_required")
    if profile.get("receiver_id") != RECEIVER or not 1 <= profile["sensor_port"] <= 65535:
        raise ValueError("invalid_gimbal_receiver_binding")
    if not isinstance(profile["sensor_token"], str) or len(profile["sensor_token"]) < 32:
        raise ValueError("invalid_sensor_push_credential")
    if not isinstance(profile["camera_admin_password"], str) or not profile["camera_admin_password"]:
        raise ValueError("missing_camera_admin_credential")
    old = read(state / "sensor-push.json")
    if old.get("receiver_id") != RECEIVER and old.get("token") == profile["sensor_token"]:
        raise ValueError("new_head_requires_distinct_ingress_token")
    if old.get("port") != profile["sensor_port"]:
        raise ValueError("provisioned_sensor_port_mismatch")
    ingress = dict(receiver_id=RECEIVER, token=profile["sensor_token"], port=profile["sensor_port"],
                   listen=old.get("listen", "0.0.0.0"), camera_role="front")
    config = copy.deepcopy(config)
    config.update(hardware_revision=CHASSIS,
                  camera=dict(source_id=RECEIVER, role="front", capture_transport="websocket_push",
                              expected_width=1280, expected_height=720, expected_fps=5, synchronized_capture=True),
                  calibration=dict(calibration_id="rover-gimbal-s3-unmeasured", width=1280, height=720,
                                   validated=False, provenance="new_head_intrinsics_unmeasured", camera_to_robot=None))
    config["ahrs"] = config["ultrasonic"] = config["radio"] = {"enabled": False}
    for key in ("multisensor_mapping", "drivetrain_verification"):
        config.pop(key, None)
    config.setdefault("motion_control_stream", {}).update(enabled=True, resource=DRIVE)
    mapping = config.setdefault("mapping", {})
    mapping.update(backends=["lidar"])
    mapping.pop("survey_anchor", None)  # The old chassis' submap origin is not a current pose.
    if not config.get("shared_room_survey") and (state / "survey-world.json").exists():
        config["shared_room_survey"] = str(state / "survey-world.json")
    mapping.setdefault("navigation", {})["drive"] = dict(
        contract="device.outputs.stream:1", resource=DRIVE, masks={"forward":1, "turn_left":4, "turn_right":8})
    key = hmac.new(profile["drive_ota_password"].encode(), b"rover-drive-state-key-v1", hashlib.sha256)
    return {"gimbal-control-private.json": {"username":"admin","password":profile["camera_admin_password"],
                                            "drive_state_key":key.hexdigest()},
            "sensor-push.json": ingress, "config.json": config}


def migrate(state, profile_path, apply=False):
    state = state.expanduser().resolve(strict=True)
    profile_path = profile_path.expanduser()
    if profile_path.stat().st_mode & 0o077:
        raise ValueError("private_provisioning_profile_required")
    with ExitStack() as locks:
        if apply:
            locks.enter_context(_exclusive_lock(state / "service.lock"))
            provider = state / "provider"
            if provider.is_dir():
                locks.enter_context(_exclusive_lock(provider / "worker.lock"))
        changes = prepare(state, read(profile_path))
        initializing = read(state / "config.json").get("hardware_revision") != CHASSIS
        if initializing:
            changes["runtime.json"] = {"calibration_id": "rover-gimbal-s3-unmeasured"}
            changes["sensor-push-status.json"] = {"state": "waiting_for_gimbal_receiver", "boards": {
                RECEIVER: {"camera_role": "front", "last_seen_at": None}}}
        if apply:
            # Commit the profile selector last. An interrupted attempt can replay.
            for name in sorted(changes, key=lambda n: n == "config.json"):
                path = state / name
                if not path.exists() or read(path) != changes[name]:
                    atomic_json(path, changes[name])
        mapping = changes["config.json"]["mapping"]
        return dict(state="applied" if apply else "prepared", robot_id="rover", hardware_revision=CHASSIS,
                    drive_resource=DRIVE, camera_receiver=RECEIVER, sensor_port=changes["sensor-push.json"]["port"],
                    world_id=mapping.get("world_id"), new_submap=initializing)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=Path.home()/".local/share/biome-robot-vision")
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    print(json.dumps(migrate(args.state, args.profile, args.apply)))
