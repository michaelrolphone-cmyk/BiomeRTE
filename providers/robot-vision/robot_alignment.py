"""Camera-independent rigid mount alignment in forward/left/up body axes."""
import json
import time
import numpy as np
from multisensor_mapping import rotation
from vision_config import atomic_json


def load_body_rotation(state, mounting):
    path = state / "imu-body-alignment.json"
    value = (json.loads(path.read_text())["R_body_imu"] if path.is_file()
             else mounting.get("R_body_imu", mounting.get("R_body_from_imu")))
    return rotation(value) if value is not None else None


def unit(value):
    v = np.asarray(value, float)
    if v.shape != (3,) or not np.isfinite(v).all() or np.linalg.norm(v) < 1e-6:
        raise ValueError("finite_nonzero_imu_vector_required")
    return v / np.linalg.norm(v)


def align(service, inputs):
    # Gravity and a level turn constrain the same vertical axis. A surveyed forward
    # direction or a previously configured mount is needed to resolve body yaw.
    up = unit(inputs["stationary_up_imu"])
    turn = unit(inputs["left_turn_axis_imu"])
    if float(up @ turn) < .97:
        raise ValueError("left_turn_axis_disagrees_with_stationary_gravity")
    if not isinstance(inputs.get("provenance"), str) or not inputs["provenance"].strip():
        raise ValueError("alignment_provenance_required")
    forward = inputs.get("forward_axis_imu")
    if forward is None and service.body_rotation is not None:
        forward = service.body_rotation[0]
    if forward is None:
        return {"alignment": "partial", "next_action": "measure body forward axis in IMU coordinates"}
    z = unit(up + turn)
    f = unit(forward)
    if abs(float(f @ z)) > .15:
        raise ValueError("forward_axis_disagrees_with_up")
    x = unit(f - z * (f @ z))
    R = rotation(np.stack((x, np.cross(z, x), z)))
    result = {"R_body_imu": R.tolist(), "qualification": "supplied_mount_observations",
              "provenance": inputs["provenance"], "stationary_up_imu": up.tolist(),
              "left_turn_axis_imu": turn.tolist()}
    with service._pipeline_lock:
        atomic_json(service.state_dir / "imu-body-alignment.json", result)
        service.body_rotation = R
        primary = next((s for s in service.sensor_profile["sensors"] if s["type"] == "camera"), {})
        camera = primary.get("T_robot_sensor")
        if camera is not None:
            estimator = service.pose_estimator
            estimator.mount = np.asarray(camera)[:3, :3].T @ R
            estimator.mount_supplied = True
            estimator.mount_source = "body_mount_alignment"
            estimator.mount_rank = 3
            estimator.previous = estimator.visual_anchor = None
    return {"alignment": "aligned", **result}


def bno_snapshot(service):
    from bno_capture import observation
    tick = getattr(service.sensor_ticks, "latest_sensor", None)
    if not tick or not service.ahrs.enabled:
        return None
    packet, interval = tick
    raw = observation(packet)
    if raw is None:
        return None
    elapsed = time.monotonic() - interval[0]
    age = elapsed + (packet["capture_monotonic_us"] - raw["observed_monotonic_us"]) / 1e6
    valid = elapsed >= 0 and age <= .15
    heading = {}
    room = getattr(service, "shared_room", None)
    if room is not None and room.reference is not None:
        # The owner's surveyed zero can supply relative heading without a bench
        # measurement of the sensor mount. Across boots it also needs a calibrated
        # earth reference; an uncalibrated rotation vector cannot preserve yaw.
        same_epoch = list(raw["reference_epoch"]) == room.reference["epoch"]
        if same_epoch or raw.get("accuracy") in (2, 3):
            orientation = room.orientation(tick)
            if orientation and orientation.get("valid"):
                heading = {"survey_heading": {
                    "heading_deg": orientation["body_attitude"]["yaw_deg"] % 360,
                    "reference": "survey_relative_body", "world_id": orientation["world_id"],
                    "reset_id": orientation["reset_id"], "effective_age_ms": age * 1000,
                    "accuracy_rad": raw.get("accuracy_rad"), "accuracy": raw.get("accuracy")}}
    return {**heading, "receiver_id": raw["receiver_id"], "boot_id": raw["boot_id"], "sequence":packet.get("stream_sequence"),
            "received_monotonic": interval[1], "request_duration_s": interval[1]-interval[0],
            "sensors": {"attitude": {"valid":valid,"effective_age_ms":age*1000,
                        "data":raw,"reason":None if valid else "stale"}}, "fresh":valid,
            "telemetry":{"bno085":packet.get("bno") or packet.get("bno085")}}


def status(service):
    R = service.body_rotation
    snapshot = bno_snapshot(service) or service.ahrs.snapshot() or {}
    attitude = (snapshot.get("sensors") or {}).get("attitude", {})
    row = attitude.get("data") or {}
    addition = {"sample_fresh": attitude.get("valid") is True,
                "heading_quality": row.get("heading_quality"),
                "attitude_report": row.get("report"), "accuracy_rad": row.get("accuracy_rad")}
    if "survey_heading" in snapshot:
        addition.update(heading_available=True, heading_reference="survey_relative_body",
                        survey_heading=snapshot["survey_heading"])
    return {**addition, "pipeline": "enabled" if service.ahrs.enabled else "disabled",
            "alignment": "aligned" if R is not None else "unmeasured",
            "R_body_imu": None if R is None else R.tolist(),
            "next_action": None if R is not None else "measure R_body_imu or run robot.ahrs.align"}
