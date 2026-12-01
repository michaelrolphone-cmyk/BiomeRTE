"""Build a cache-only readiness snapshot from observations in this robot instance."""
import time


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
        if sensor["type"] == "lidar":
            raw = getattr(service.lidar, "raw_latest", None)
            if raw:
                packet, interval, _ = raw
                for row in packet["lidar"].get("sensors", ()):
                    if row.get("id") != sensor["facing"]:
                        continue
                    tick = row.get("observed_monotonic_us")
                    if type(tick) is int and 0 <= tick <= packet["capture_monotonic_us"]:
                        age = now - interval[0] + (packet["capture_monotonic_us"]-tick)/1e6
                        ready = bool(0 <= age <= 1 and row.get("valid") and row.get("ready") is not False)
                    break
        instruments.append({"id": sensor["id"], "type": sensor["type"], "facing": sensor["facing"],
                            "ready": ready, "age_s": age, "qualification": sensor["qualification"]})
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
    graph = getattr(service, "range_graph", None)
    location = graph.location() if graph is not None else {}
    localized = location.get("valid") is True and location.get("T_world_body") is not None
    return {**service.robot_identity, "class": profile.get("class", service.robot_identity["model"]),
            "locomotion": profile.get("locomotion", {}).get("kind"), "sensors": instruments,
            "motion": motion, "localized_in": location.get("world_id") if localized else None,
            "pose": location.get("T_world_body") if localized else None,
            "covariance": location.get("covariance") if localized else None,
            "power": "unknown", "battery": None, **service.robot_sessions.occupancy(), "docked": "unknown",
            "observed_at": time.time()}
