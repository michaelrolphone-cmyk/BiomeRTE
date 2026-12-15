"""Bind a vision instance and its persistent state to one robot."""
import copy
import fcntl
import json
import re
from pathlib import Path

MODELS = {"rover": "rover-body-model.json", "lafvin-spider": "spider-body-model.json"}
SLUG = re.compile(r"[a-z][a-z0-9-]{0,31}\Z")


def robot_identity(config):
    if "robot" not in config:
        return {"robot_id": "rover", "model": "rover"}
    robot = config["robot"]
    if not isinstance(robot, dict) or set(robot) != {"id", "model"}:
        raise ValueError("robot_requires_id_and_model")
    if any(not isinstance(v, str) or not SLUG.fullmatch(v) for v in robot.values()):
        raise ValueError("invalid_robot_identity")
    if robot["id"] == "rover" and robot["model"] != "rover":
        raise ValueError("legacy_rover_identity_reserved")
    return {"robot_id": robot["id"], "model": robot["model"]}


def bind_robot_state(state, identity):
    """Prevent opening another robot's state, including unmigrated Rover maps."""
    state = Path(state)
    state.mkdir(parents=True, exist_ok=True)
    marker = state / "robot-instance.json"
    lock = state / "robot-instance.lock"
    # The service lock is held in the CLI. Also cover callers using VisionService directly.
    with lock.open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        if marker.exists():
            if json.loads(marker.read_text()) != identity:
                raise ValueError("state_belongs_to_another_robot")
        elif identity["robot_id"] != "rover":
            if any((state / name).exists() for name in
                   ("runtime.json", "observations", "world.sqlite3", "lidar-map.sqlite3")):
                raise ValueError("existing_unbound_robot_state")
            from vision_config import atomic_json
            atomic_json(marker, identity)


def c3_sensor_model(model):
    """Apply the fitted C3 instruments while preserving chassis and body-frame measurements."""
    selected = json.loads(Path(__file__).with_name(MODELS["lafvin-spider"]).read_text())
    old_rows = {row["id"]: row for row in model.get("rig", {}).get("sensors", [])}
    for row in selected["rig"]["sensors"]:
        old = old_rows.get(row["id"], {})
        if old.get("type") == row["type"] and old.get("T_robot_sensor") is not None:
            row.update(T_robot_sensor=old["T_robot_sensor"], qualification=old["qualification"])
        if row["type"] == "lidar" and old.get("depth"):
            row["depth"] = old["depth"]
    model.pop("camera", None)
    model.pop("cameras", None)
    model["revision"] = max(model["revision"], selected["revision"])
    model["features"] = [key for key in model.get("features", []) if key not in ("camera_light", "camera_exposure")]
    model["mapping"] = {**model.get("mapping", {}), **selected["mapping"]}
    model.setdefault("sensor_ids", {}).update(selected["sensor_ids"])
    model.update(lidar_mounts=selected["lidar_mounts"], rig=selected["rig"])
    return model


def model_definition(state, identity, *, use_builtin=True, config=None):
    override = Path(state) / "robot-model.json"
    profile = identity["model"]
    builtin = MODELS.get(profile, profile + "-body-model.json") if use_builtin else None
    builtin_path = Path(__file__).with_name(builtin) if builtin else None
    if profile == "rover" and use_builtin:
        if config is None:
            stored = Path(state) / "config.json"
            config = json.loads(stored.read_text()) if stored.is_file() else {}
        if config.get("hardware_revision") == "rover-c3-gimbal-v1":
            builtin_path = Path(__file__).with_name("rover-gimbal-model.json")
    base = json.loads(builtin_path.read_text()) if builtin_path and builtin_path.is_file() else {}
    legacy_spider = False
    if profile == "lafvin-spider" and base:
        if config is None:
            deployed = Path(state) / "config.json"
            config = json.loads(deployed.read_text()) if deployed.is_file() else {}
        # An explicitly installed camera configuration remains readable during
        # migration. New instances and sensor-only transport use the C3 rig.
        legacy_spider = bool(config.get("camera")) and not (config.get("mapping") or {}).get("sensor_source")
        if legacy_spider:
            base.update(json.loads(Path(__file__).with_name("legacy-spider-s3-rig.json").read_text()))
            base.pop("mapping", None)
    if override.exists():
        model = json.loads(override.read_text())
        if base.get("gimbal") and model.get("model_id") != base["model_id"]:
            model = copy.deepcopy(base)
    elif base:
        model = copy.deepcopy(base)
    else:
        raise FileNotFoundError("custom_robot_model_required")
    legacy_rig = isinstance(model, dict) and "rig" not in model
    if (not isinstance(model, dict) or model.get("schema_version") != 1 or
            not isinstance(model.get("model_id"), str) or not model["model_id"] or
            type(model.get("revision")) is not int or model["revision"] < 1):
        raise ValueError("invalid_robot_model_identity")
    if base.get("model_id") == "rover-c3-gimbal-v1" and model["revision"] in (1,2) and base["revision"] == 3:
        # Change the sensor conventions, retaining the physical offset measurements.
        for key in ("pan_positive", "tilt_positive", "zone_flip_x", "zone_flip_y", "camera_optical_mirror_x"):
            model["gimbal"][key] = base["gimbal"][key]
        model["revision"] = base["revision"]
    # Legacy rover-model overrides predate the explicit profile field.
    if identity["model"] != "rover" and model.get("profile") != identity["model"]:
        raise ValueError("robot_model_profile_mismatch")
    if model.get("profile", identity["model"]) != identity["model"]:
        raise ValueError("robot_model_profile_mismatch")
    if identity["robot_id"] != "rover":
        camera = model.get("camera") or {}
        if not isinstance(camera, dict) or not isinstance(model.get("control", {}), dict):
            raise ValueError("invalid_robot_model")
        if camera.get("T_robot_camera") is not None:
            from navigation_frames import rigid_transform
            rigid_transform(camera["T_robot_camera"])
    # Earlier installed Spider profiles contain calibrated geometry and only
    # list the leased walk API. Derive the equivalent finite gait permissions.
    if identity["model"] == "lafvin-spider":
        # Earlier installations inherited two logical heads from the camera image.
        if legacy_spider and override.exists() and model.get("camera") and "wire_role" not in model["camera"]:
            model["camera"].update(role="front", wire_role="rear")
            model.setdefault("sensor_ids", {}).update(camera_roles=["front"], lidar=["front"])
            model["lidar_mounts"] = base["lidar_mounts"]
            model.setdefault("sonar_poses", base["sonar_poses"])
        modes = model.get("control", {}).get("modes", {})
        if isinstance(modes.get("walk"), list) and modes["walk"]:
            modes.setdefault("gait", [*modes["walk"], "finish"])
        if isinstance(modes.get("gait"), list):
            directions = ("forward", "backward", "shift_left", "shift_right", "turn_left", "turn_right")
            # Upgrade the published v3 default while retaining custom permissions.
            legacy_default = (
                model["model_id"] == "lafvin-b0h699465l-quadruped"
                and model["revision"] <= 3
                and modes.get("carpet_gait") == ["forward", "backward"]
            )
            permitted = directions if legacy_default else modes.get("carpet_gait", directions)
            if isinstance(permitted, (list, tuple)):
                modes["carpet_gait"] = [action for action in modes["gait"] if action in directions and action in permitted]
    # Merge missing profile fields only. Installed geometry, calibration and identities win.
    if override.exists() and base:
        for key in ("rig", "class", "features", "locomotion", "ahrs_mounting"):
            if key in base:
                model.setdefault(key, base[key])
    if profile == "lafvin-spider" and override.exists() and not legacy_spider:
        model = c3_sensor_model(model)
    if "rig" not in model:
        # A legacy custom model declares one primary camera. Never import rover peripherals.
        camera = model.get("camera") or {}
        role = camera.get("role", "front")
        model["rig"] = {"schema": "robot.sensor-rig/2", "sensors": [{
            "id": "camera." + role, "type": "camera", "facing": role,
            "hardware": {"wire_ids": [camera.get("wire_role", role)]},
            "T_robot_sensor": camera.get("T_robot_camera"),
            "qualification": camera.get("mounting_qualification", "unmeasured")
        }] if camera else []}
    from sensor_profile import sensors, validate_rig
    if override.exists() and base and legacy_rig:
        cameras = sensors(model["rig"], "camera")
        if cameras and "T_robot_camera" in model.get("camera", {}):
            cameras[0]["T_robot_sensor"] = model["camera"]["T_robot_camera"]
            cameras[0]["qualification"] = model["camera"].get("mounting_qualification", cameras[0]["qualification"])
        for sensor in sensors(model["rig"], "lidar"):
            mount = model.get("lidar_mounts", {}).get(sensor["facing"], {})
            if mount.get("T_robot_sensor") is not None:
                sensor.update(T_robot_sensor=mount["T_robot_sensor"], qualification=mount.get("qualification","installed_mount"))
    validate_rig(model["rig"])
    installed = Path(state) / ("gimbal-sensor-rig.json" if model.get("gimbal") else "sensor-rig.json")
    if installed.is_file():
        from sensor_profile import installed_mounts
        config = json.loads(installed.read_text())
        if config.get("robot_id") not in (None, identity["robot_id"]):
            raise ValueError("sensor_rig_robot_mismatch")
        model["rig"] = installed_mounts(model["rig"], config)
        if config.get("schema") == "rover.sensor-rig/1":
            # Express an installed camera-relative calibration in the declared body frame.
            from navigation_frames import compose, rigid_transform
            primary = next(iter(sensors(model["rig"], "camera")), {})
            front = primary.get("T_robot_sensor")
            if front is not None:
                for sensor in sensors(model["rig"], "lidar"):
                    keys = [sensor["facing"], *sensor["hardware"].get("wire_ids", [])]
                    mount = next((config["lidar"][k] for k in keys if k in config.get("lidar", {})), {})
                    if mount.get("T_front_camera_sensor_m") is not None:
                        measured_camera = primary["qualification"] in ("measured","calibrated","validated")
                        qualification = ("calibrated" if measured_camera and mount.get("validated") is True
                                         else mount.get("qualification", "installed_provisional_mount"))
                        sensor.update(T_robot_sensor=compose(front, rigid_transform(mount["T_front_camera_sensor_m"])),
                                      qualification=qualification)
    secondary = Path(state) / "camera-rig.json"
    cameras = sensors(model["rig"], "camera")
    if len(cameras) > 1 and secondary.is_file() and cameras[0]["T_robot_sensor"] is not None:
        rear = json.loads(secondary.read_text()).get("rear", {})
        mount = rear.get("T_front_camera_rear_camera_m")
        if mount is not None and cameras[1]["facing"] == "rear":
            from navigation_frames import compose, rigid_transform
            cameras[1].update(T_robot_sensor=compose(cameras[0]["T_robot_sensor"], rigid_transform(mount)),
                              qualification=rear.get("mount_qualification", "installed_provisional_mount"))
    if cameras:
        primary = cameras[0]
        camera = model.setdefault("camera", {})
        camera.update(role=primary["facing"], T_robot_camera=primary["T_robot_sensor"],
                      mounting_qualification=primary["qualification"])
    for sensor in sensors(model["rig"], "sonar"):
        measured = sensor["T_robot_sensor"]
        if measured is not None:
            model.setdefault("sonar_poses", {}).setdefault(sensor["facing"], {
                "position_body_m": [row[3] for row in measured[:3]],
                "direction_body": [row[0] for row in measured[:3]], "qualification":sensor["qualification"]})
    imus = sensors(model["rig"], "imu")
    if imus and imus[0]["T_robot_sensor"] is not None:
        model.setdefault("ahrs_mounting", {}).setdefault("R_body_imu", [
            row[:3] for row in imus[0]["T_robot_sensor"][:3]])
    json.dumps(model, allow_nan=False)
    return model


def prepare_robot(config, state, identity):
    """Apply robot-specific defaults before any tracker or state store is opened."""
    definition = model_definition(state, identity, config=config)
    from sensor_profile import sensors
    config.setdefault("ahrs", {}).setdefault("enabled", bool(sensors(definition["rig"], "imu")))
    config.setdefault("ultrasonic", {}).setdefault("enabled", bool(sensors(definition["rig"], "sonar")))
    if identity["robot_id"] == "rover":
        return config
    camera = config["camera"]
    receiver = camera.get("source_id")
    if not isinstance(receiver, str) or not receiver:
        raise ValueError("robot_camera_identity_required")
    if camera.get("capture_transport") == "websocket_push":
        ingress = json.loads((state / "sensor-push.json").read_text())
        cameras = sensors(definition["rig"], "camera")
        if cameras:
            camera["role"] = cameras[0]["facing"]
        if ingress.get("receiver_id") != receiver:
            raise ValueError("robot_camera_ingress_identity_mismatch")
        if type(ingress.get("port")) is not int or not 1 <= ingress["port"] <= 65535:
            raise ValueError("robot_camera_ingress_port_required")
        if ingress.get("motion_enabled") is True:
            secret = ingress.get("motion_secret")
            if (definition.get("control", {}).get("transport") != "spider_command.v1"
                    or not isinstance(secret, str) or len(secret.encode()) < 32):
                raise ValueError("spider_motion_secret_required")
        if "actuator_receiver_id" in ingress:
            token = ingress.get("actuator_token")
            if (ingress.get("motion_enabled") is not True or
                    not isinstance(ingress["actuator_receiver_id"], str) or not ingress["actuator_receiver_id"] or
                    ingress["actuator_receiver_id"] == receiver or not isinstance(token, str) or
                    len(token) < 32 or token in (ingress.get("token"), ingress.get("motion_secret"))):
                raise ValueError("invalid_actuator_ingress")
    rig_path = state / "sensor-rig.json"
    if rig_path.is_file():
        from lidar_fusion import validate_config
        validate_config(json.loads(rig_path.read_text()), identity["robot_id"])
    if identity["model"] == "lafvin-spider":
        if sensors(definition["rig"], "camera"):
            config.setdefault("slam", {}).setdefault("preprocessing", {"mode": "percentile_gray"})
        else:
            config.setdefault("mapping", {})["backends"] = ["lidar"]
            config["calibration"] = {"calibration_id": identity["robot_id"] + "-sensor-only",
                                     "validated": False, "provenance": "no_camera_installed"}
    config.setdefault("calibration", {
        "calibration_id": identity["robot_id"] + "-camera-unmeasured",
        "width": camera.get("expected_width", 1280),
        "height": camera.get("expected_height", 720),
        "validated": False, "provenance": "intrinsics_unmeasured", "camera_to_robot": None,
    })
    calibration = config["calibration"]
    if calibration.get("intrinsic_transfer"):
        primary = next(iter(sensors(definition["rig"], "camera")), {})
        calibration["facing"] = primary.get("facing")
        calibration["camera_to_robot"] = copy.deepcopy(primary.get("T_robot_sensor"))
    config.setdefault("tof", {}).setdefault("state_path", str(state / "tof" / "latest.json"))
    return config
