"""Configuration and durable atomic metadata writes for the local vision process."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

DEFAULT_STATE = Path.home() / ".local/share/biome-robot-vision"
DEFAULT_CONFIG = {
    "camera": {
        "url": "rtsp://192.168.1.45:554/mjpeg/1",
        "source_id": "esp32-98574b858428",
        "expected_width": 1280,
        "expected_height": 720,
        "expected_fps": 5.0,
        "network_timeout_s": 5.0,
        "reconnect_delay_s": 1.0,
    },
    "detector": {"model": "yolo11n.pt", "device": "auto", "image_size": 640, "confidence": 0.25},
    "calibration": {
        "calibration_id": "mounting-user-reported-20261109",
        "width": 1280, "height": 720,
        "fx": None, "fy": None, "cx": None, "cy": None,
        "distortion": None, "validated": False,
        "provenance": "intrinsics_unmeasured",
        "mounting": {
            "height_m": 0.0635,
            "pitch_down_deg": 0.0,
            "roll_deg": 0.0,
            "provenance": "user_reported_height_and_vertical_camera_face",
            "validated": False,
            "height_datum": "assumed_optical_center",
            "roll_status": "assumed_level_unmeasured",
        },
        "camera_to_robot": None,
    },
    "radio": {
        "enabled": False,
        "receiver_calibration_id": "rssi-v1",
        "poll_interval_s": 5.0,
        "network_timeout_s": 2.0,
        "freshness_threshold_s": 15.0,
        "prior_max_age_s": 5.0,
        "pose_history_s": 180.0,
        "pose_history_limit": 1200,
        "mapping": {},
    },
    "tof": {},
    "ahrs": {
        "enabled": True,
        "poll_interval_s": 0.1,
        "network_timeout_s": 2.0,
        "history_capacity": 256,
        "history_retention_s": 30.0,
    },
    "ultrasonic": {"enabled": True, "poll_interval_s": 0.26,
                   "network_timeout_s": 1.0, "freshness_threshold_s": 1.0},
    "max_observations": 300,
    "checkpoint_interval_s": 60.0,
    "freshness_threshold_s": 2.0,
}


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name+".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, sort_keys=True, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def sensor_transport(config):
    mapping = config.get("mapping") or {}
    if mapping.get("backends") == ["lidar"] and "camera" not in config:
        receiver = mapping.get("sensor_source")
        if not isinstance(receiver, dict) or not isinstance(receiver.get("source_id"), str) or not receiver["source_id"]:
            raise ValueError("lidar_sensor_source_required")
        # Existing independent HTTP/push transports are keyed by receiver identity.
        config["camera"] = dict(receiver)
    return config


def spider_state(state):
    marker = state / "robot-instance.json"
    if marker.is_file():
        return json.loads(marker.read_text()) == {"robot_id": "spider", "model": "lafvin-spider"}
    return state.name == "biome-spider-vision"


def spider_defaults(state):
    listener = state / "sensor-push.json"
    receiver = json.loads(listener.read_text()).get("receiver_id") if listener.exists() else None
    if not isinstance(receiver, str) or not receiver or receiver in ("rear-c40f3104291c", "spider-actuator"):
        raise ValueError("an enrolled Spider C3 sensor receiver is required")
    return {"robot": {"id": "spider", "model": "lafvin-spider"},
            "mapping": {"backends": ["lidar"], "sensor_source": {
                "source_id": receiver, "module": "esp32-c3", "capture_transport": "websocket_push"}}}


def load_config(state_dir, config_path=None):
    state_dir = Path(state_dir)
    path = Path(config_path) if config_path else state_dir / "config.json"
    if not path.exists():
        atomic_json(path, spider_defaults(state_dir) if spider_state(state_dir) else DEFAULT_CONFIG)
    value = json.loads(path.read_text())
    if value.get("robot") == {"id": "spider", "model": "lafvin-spider"} and "camera" not in value:
        mapping = value.setdefault("mapping", {})
        if "sensor_source" not in mapping:
            mapping.update(spider_defaults(state_dir)["mapping"])
    value = sensor_transport(value)
    camera = value.get("camera")
    if not isinstance(camera, dict) or not (camera.get("url") or camera.get("capture_transport") == "websocket_push"):
        raise ValueError("camera.url is required for pull capture")
    for key in ("network_timeout_s", "reconnect_delay_s"):
        if float(value["camera"].get(key, 1)) <= 0:
            raise ValueError(f"camera.{key} must be positive")
    return value
