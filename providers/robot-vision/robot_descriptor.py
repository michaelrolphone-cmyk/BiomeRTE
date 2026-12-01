"""Build a cache-only readiness snapshot from observations in this robot instance."""
import time


def drivetrain_verification(config):
    record = config.get("drivetrain_verification")
    if not isinstance(record, dict):
        return {}
    keys = ("device_id", "board", "last_verified_build", "last_verified_at",
            "verification_source", "last_presence_check", "last_presence_check_at")
    if not all(isinstance(record.get(k), str) and 0 < len(record[k]) <= 160 for k in keys):
        return {}
    return {"drivetrain_verification": {k: record[k] for k in keys}}


def descriptor(service):
    now = time.monotonic()
    profile = service.robot_definition
    with service.inventory.lock:
        samples = dict(service.inventory.samples)
    instruments = []
    for sensor in service.sensor_profile["sensors"]:
        sample = samples.get(sensor["id"])
        age = now - sample[1] if sample else None
        ready = bool(sample and 0 <= age <= 2 and sample[2]["status"] == "online")
        if sensor["type"] == "imu":
            from robot_alignment import status
            ready = status(service)["sample_fresh"] and service.body_rotation is not None
        health = {"ready": ready, "age_s": age}
        if sensor["type"] == "lidar":
            health = service.lidar.head_readiness(sensor, now)
        instruments.append({"id": sensor["id"], "type": sensor["type"], "facing": sensor["facing"],
                            "qualification": sensor["qualification"], **health})
    sensors = service.sensor_ticks
    actuator = getattr(sensors, "latest_actuator", None) or sensors._push_snapshot
    motion = {"ready": False, "reason": "actuator_observation_required"}
    if actuator and 0 <= now-actuator[1][0] < .5:
        report = actuator[0].get("spider_motion") or {}
        if report.get("servo_powered") is False:
            motion["reason"] = "servos_unpowered"
        elif report.get("actuator_ready") is True or report.get("uart_ready") is True:
            motion = {"ready": True}
    if profile.get("control", {}).get("actuation") == "binary_on_off_relays":
        source = service.motion_events
        with source.lock:
            ready = bool(source.control_known and source.control_connected and source.last_control and
                         0 <= now-source.last_control <= 2)
        motion = {"ready": ready, "reason": None if ready else "fresh_applied_control_required"}
        navigation = getattr(service, "navigation", None)
        if ready and navigation is not None and navigation.drive is not None and not navigation.drive_session_ready():
            motion = {"ready": False, "reason": "bounded_drive_session_unavailable"}
    graph = getattr(service, "range_graph", None)
    location = graph.location() if graph is not None else {}
    localized = location.get("valid") is True and location.get("T_world_body") is not None
    return {**service.robot_identity, "class": profile.get("class", service.robot_identity["model"]),
            "locomotion": profile.get("locomotion", {}).get("kind"), "sensors": instruments,
            "motion": motion, "localized_in": location.get("world_id") if localized else None,
            "pose": location.get("T_world_body") if localized else None,
            "covariance": location.get("covariance") if localized else None,
            "power": "unknown", "battery": None, **service.robot_sessions.occupancy(), "docked": "unknown",
            **drivetrain_verification(service.config), "observed_at": time.time()}
