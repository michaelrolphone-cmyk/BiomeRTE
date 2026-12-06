"""Open-loop pan/tilt commands and acquisition-time optical-to-body projection."""
import json
import math
import time

import numpy as np

from camera_telemetry import CameraHTTPError

OPERATIONS = ["robot.gimbal.status", "robot.gimbal.set", "robot.gimbal.scan"]
OPTICAL_TO_BODY = np.array([[0., 0., 1.], [-1., 0., 0.], [0., -1., 0.]])
LIMITS = {"pan_deg": 60, "tilt_deg": 30}


def valid_angles(value):
    return isinstance(value, dict) and all(
        type(value.get(axis)) in (int, float) and -limit <= value[axis] <= limit
        for axis, limit in LIMITS.items())


def query(service, operation, inputs):
    if operation == "robot.gimbal.set":
        if set(inputs) != set(LIMITS) or not valid_angles(inputs) or any(type(v) is not int for v in inputs.values()):
            raise ValueError("invalid_gimbal_angles")
    elif operation == "robot.gimbal.scan":
        if set(inputs) != {"enabled"} or type(inputs["enabled"]) is not bool:
            raise ValueError("gimbal_scan_requires_enabled")
    elif inputs or operation != "robot.gimbal.status":
        raise ValueError("invalid_gimbal_operation")
    with service.gimbal_command_lock:
        started = time.monotonic()
        try:
            receipt = service.camera_http._request("/api/gimbal", body=json.dumps(inputs).encode() if inputs else None)
        except CameraHTTPError as error:
            return {"availability": "unavailable", **error.as_dict()}
        pose = receipt.get("gimbal")
        if not valid_angles(pose) or type(pose.get("scanning")) is not bool:
            raise ValueError("invalid_gimbal_receipt")
        result = {"availability": "available", "gimbal": pose}
        graph = service.range_graph
        if graph and graph.stationary:
            with service._pipeline_lock, graph.lock:
                if operation == "robot.gimbal.scan" and inputs["enabled"] and pose["scanning"]:
                    graph.stationary.begin(started)
                elif not pose["scanning"]:
                    graph.stationary.stop("stopped")
                result.update(map_id=graph.stationary.map_id, stationary_scan=graph.stationary.status())
        return result


def capture_mount(model, row):
    pose = row.get("gimbal")
    tick = row.get("observed_monotonic_us")
    if (not valid_angles(pose) or pose.get("valid") is False or pose.get("settled") is not True or
            type(tick) is not int or type(pose.get("observed_monotonic_us")) is not int or
            pose["observed_monotonic_us"] != tick):
        return None
    pan, tilt = (math.radians(pose[axis]) for axis in LIMITS)
    c, s = math.cos(pan), math.sin(pan)
    yaw = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
    c, s = math.cos(tilt), math.sin(tilt)
    head = yaw @ np.array([[c, 0, -s], [0, 1, 0], [s, 0, c]])
    transform = np.eye(4)
    transform[:3, :3] = head @ OPTICAL_TO_BODY
    transform[:3, 3] = (np.asarray(model["pivot_body_m"]) + yaw @ model["tilt_axis_from_pan_m"]
                         + head @ model["lidar_from_tilt_m"])
    return transform.tolist()


def zero(service, inputs):
    from uuid import UUID, uuid5, NAMESPACE_URL
    import time
    if set(inputs) != {"robot_id", "world_id", "request_id"} or inputs["robot_id"] != "rover":
        raise ValueError("invalid_rover_survey_zero")
    request_id = str(UUID(inputs["request_id"]))
    graph = service.range_graph
    room = service.shared_room.geometry(graph.world.world_id)
    if inputs["world_id"] != room["world_id"] or graph.world.world_id != room["world_id"]:
        raise ValueError("survey_range_world_mismatch")
    response = {"ok": True, "world_id": room["world_id"], "robot_id": graph.robot, "reset_id": request_id}
    with service._pipeline_lock, graph.lock:
        if graph.world.survey_zero_applied(graph.robot, request_id, room["survey_revision"]):
            return response
        if graph.map_id != service.map_id:
            graph._activate(service.map_id)
        fresh_origin = (graph.state.get("status") == "submap_origin" and
                        0 <= time.monotonic() - graph.last_scan_time < 1)
        if graph.frames and not (graph.location()["valid"] or fresh_origin):
            # After a carry, reboot or ambiguous scan, a new anchored submap preserves
            # earlier surfaces without translating them to the current parking spot.
            map_id = str(uuid5(NAMESPACE_URL, "rover-gimbal-zero:" + request_id))
            try:
                service.store.read_map(map_id, limit=1)
            except KeyError:
                info = service.store.create_map(service._map_metadata(), map_id)
                service.atlas.register(info["map_id"])
            service._open_map(map_id)
            graph._activate(map_id)
        pose = np.asarray(room["reference"]["T_enu_body"]) @ np.linalg.inv(graph.pose)
        graph.world.anchor_submap(graph.robot, graph.map_id, pose.tolist(), room["survey_revision"], request_id)
        if service.parked_head:
            service.parked_head.surveyed(graph.map_id, graph.pose)
        return response


def world_metadata(service, room, revision):
    graph = service.range_graph
    links = graph.world.links(revision)
    if not any(link.get("method") == "gimbal_surveyed_start_enu" and
               link.get("survey_revision") == room["survey_revision"] for link in links.values()):
        return {}
    return {"range_registration": {"range_world_id": graph.world.world_id, "room_world_id": room["world_id"],
             "survey_revision": room["survey_revision"], "method": "surveyed_start", "T_enu_range": np.eye(4).tolist()},
            "gimbal_mount_qualification": service.robot_definition["gimbal"]["offset_qualification"]}


def orientation(service):
    graph, room = service.range_graph, service.shared_room.room
    if not graph or not room:
        return None
    location = graph.location()
    link = graph.world.links(location["range_revision"]).get((graph.robot, graph.map_id), {})
    result = {"schema":"rover.world.orientation/1", "valid":False, "world_id":room["world_id"], "pose":None}
    if link.get("survey_revision") != room["survey_revision"] or link.get("method") != "gimbal_surveyed_start_enu":
        return result
    result["reset_id"] = link["zero_id"]
    if not location["valid"] or "T_world_body" not in location:
        return result
    T = np.asarray(location["T_world_body"])
    east, north, up = T[:3, 3]
    held = location.get("source") == "drive_idle_window"
    result.update(valid=True, T_enu_body=T.tolist(),
                  pose=dict(x=east, z=north, y=up, yaw=math.atan2(T[0,0], T[1,0]), speed=0, steering=0,
                            source="Parked scan" if held else "LiDAR scan match",
                            orientationSource="Surveyed chassis with neutral drive" if held else "LiDAR relative to surveyed start",
                            positionHeld=held))
    return result
