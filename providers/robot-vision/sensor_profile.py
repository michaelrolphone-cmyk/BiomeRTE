"""Resolve physical instrument identities to profile roles at the ingress boundary."""


def sonar_range_m(row):
    """A reported HC-SR04 echo in its physical measuring interval, in metres."""
    distance = row.get("distance_m")
    if (row.get("valid") is True and row.get("status") == "ok" and
            type(distance) in (int, float) and .02 <= distance <= 4):
        return distance
    return None


def sensors(rig, kind):
    return [row for row in rig["sensors"] if row["type"] == kind]


def validate_rig(rig):
    if not isinstance(rig, dict) or rig.get("schema") != "robot.sensor-rig/2":
        raise ValueError("sensor_rig_schema")
    if not isinstance(rig.get("sensors"), list) or len(rig["sensors"]) > 128:
        raise ValueError("invalid_sensor_declarations")
    ids = set()
    roles = set()
    for row in rig["sensors"]:
        if not isinstance(row, dict) or not {"id","type","facing","hardware","T_robot_sensor","qualification"} <= row.keys():
            raise ValueError("invalid_sensor_declaration")
        role = row["type"], row["facing"]
        if (not isinstance(row.get("id"), str) or not row["id"] or row["id"] in ids or
                row["facing"] not in ("front", "rear", "left", "right") or role in roles or
                not isinstance(row["hardware"], dict) or not row.get("qualification")):
            raise ValueError("invalid_sensor_declaration")
        if row["T_robot_sensor"] is not None:
            from navigation_frames import rigid_transform
            rigid_transform(row["T_robot_sensor"])
        ids.add(row["id"])
        roles.add(role)
    return rig


def matched_rows(rig, kind, raw_rows, receiver=None):
    """A supplied bus address takes precedence over a potentially misleading wire label."""
    for sensor in sensors(rig, kind):
        hardware = sensor["hardware"]
        if hardware.get("receiver_id") and receiver != hardware["receiver_id"]:
            continue
        for raw in raw_rows:
            address = raw.get("address_7bit")
            if raw.get("mux_channel") is not None:
                match = address == hardware.get("mux_address_7bit") and raw["mux_channel"] == hardware.get("mux_channel")
            elif address is not None and hardware.get("address_7bit") is not None:
                match = address == hardware["address_7bit"]
            else:
                match = raw.get("id") in hardware.get("wire_ids", [sensor["facing"]])
            if match:
                yield sensor, raw
                break


def profile_packet(rig, packet):
    out = dict(packet)
    if isinstance(packet.get("lidar"), dict):
        rows = []
        for sensor, raw in matched_rows(rig, "lidar", packet["lidar"].get("sensors", []), packet.get("receiver_id")):
            row = dict(raw, id=sensor["facing"])
            rows.append(row)
        out["lidar"] = dict(packet["lidar"], sensors=rows)
    ultra = (packet.get("ultrasonic") or {}).get("ultrasonic")
    if isinstance(ultra, dict) and "sensors" in ultra:
        rows = [dict(raw, id=sensor["facing"]) for sensor, raw in matched_rows(
            rig, "sonar", ultra["sensors"], packet.get("receiver_id"))]
        out["ultrasonic"] = dict(packet["ultrasonic"], ultrasonic=dict(ultra, sensors=rows))
    return out


def requirement(operation):
    # Version 2 projects using the fixed rover floor-contact invariant.
    if operation == "robot.vision.project_ground:2":
        return "fixed_floor_contact"
    operation = operation.split(":")[0]
    if operation.startswith("robot.gimbal."):
        return "gimbal"
    if operation.startswith("robot.tof."):
        return "ftm"
    if operation.startswith("robot.radio.") or operation == "robot.map.radio.read":
        return "radio"
    if operation.startswith("robot.camera.light."):
        return "camera_light"
    if operation.startswith("robot.camera.exposure."):
        return "camera_exposure"
    if operation.startswith("robot.ahrs."):
        return "imu"
    if operation == "robot.sonar.snapshot":
        return "sonar"
    if operation == "robot.lidar.snapshot":
        return "lidar"
    if operation.startswith("robot.motion.") and operation in ("robot.motion.command", "robot.motion.status"):
        return "spider_command.v1"
    if operation in ("robot.vision.frame", "robot.vision.snapshot", "robot.vision.geometry",
                     "robot.vision.rig.status", "robot.vision.rig.configure",
                     "robot.vision.detections", "robot.vision.project_ground",
                     "robot.vision.calibration", "robot.video.import.read", "robot.video.import.write"):
        return "camera"
    return None


def features(model):
    values = {s["type"] for s in model["rig"]["sensors"]} | set(model.get("features", []))
    transport = model.get("control", {}).get("transport")
    if transport:
        values.add(transport)
    return values


def profile_streams(model):
    return {"camera_roles": [s["facing"] for s in sensors(model["rig"], "camera")],
            "motion_stream": model.get("control", {}).get("transport") == "spider_command.v1"}


def bind_receivers(model, camera, ingress):
    cameras = sensors(model["rig"], "camera")
    primary = cameras[0]["hardware"] if cameras else {}
    for row in model["rig"]["sensors"]:
        hw = row["hardware"]
        receiver = None
        if hw.get("board") == "sensor" or (cameras and row is cameras[0]) or (
                hw.get("board") and hw["board"] == primary.get("board")):
            receiver = ingress.get("receiver_id") or camera.get("source_id")
        elif hw.get("board") == "actuator":
            receiver = ingress.get("actuator_receiver_id")
        if receiver:
            if hw.get("receiver_id") and hw["receiver_id"] != receiver:
                raise ValueError("profile_receiver_identity_mismatch")
            hw["receiver_id"] = receiver

def installed_mounts(profile, rig):
    """Apply installed mount refinements only to the same declared instruments."""
    if rig.get("schema") != "robot.sensor-rig/2":
        return profile
    import copy
    validate_rig(rig)
    rows = {s["id"]: s for s in rig["sensors"]}
    result = copy.deepcopy(profile)
    if set(rows) != {s["id"] for s in profile["sensors"]}:
        raise ValueError("sensor_rig_inventory_mismatch")
    for sensor in result["sensors"]:
        installed = rows[sensor["id"]]
        if (installed["type"], installed["facing"]) != (sensor["type"], sensor["facing"]):
            raise ValueError("sensor_rig_role_mismatch")
        sensor.update(T_robot_sensor=installed["T_robot_sensor"], qualification=installed["qualification"])
        if "depth" in installed:
            sensor["depth"] = copy.deepcopy(installed["depth"])
    return result
