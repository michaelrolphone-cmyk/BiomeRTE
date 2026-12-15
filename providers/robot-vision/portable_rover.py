"""Portable rover geometry and cache-only metric sonar queries.

Body axes x forward, y left, z up. The floor origin is body-envelope centre.
Physical dimensions and measured mounts are independent of monocular map scale.
"""
import copy
import json
import math
import time
from pathlib import Path
from datetime import datetime, timezone
from sensor_profile import sonar_range_m

PORTABLE_OPERATIONS = ['robot.body.model', 'robot.control.model', 'robot.sonar.snapshot', 'robot.metric.status', 'robot.camera.exposure.status', 'robot.camera.exposure.set']
MOTION = {"1": "forward", "2": "back", "3": "left", "4": "right",
          "5": "unassigned", "6": "unassigned"}
DRIVE = {"actuation": "binary_on_off_relays", "pwm_available": False,
         "speed_model": {"independent_variable": "continuous_channel_on_duration_s",
                        "relationship": "speed_follows_duration_dependent_curve",
                        "calibrated": False, "curve": None,
                        "qualification": "not_yet_calibrated"},
         "channel_motion": MOTION, "exclusive_pairs": [[1, 2], [3, 4]],
         "steering_axle": "rear", "steering_requires_rolling": True,
         "steering_and_throttle_may_be_held_together": True,
         "contracts": ["relay.bank:1", "device.outputs.batch:1", "device.outputs.stream:1"]}
EXPOSURE_TIME = {"capture_clock": "ESP32 esp_timer, scoped by boot_id",
    "capture_event": "camera_driver_first_DMA_buffer",
    "exposure_start_time_known": False, "exposure_end_time_known": False,
    "exposure_midpoint_time_known": False, "rolling_shutter_row_timing_known": False,
    "physical_exposure_time_uncertainty_s": None,
    "qualification": "DMA capture timestamp is not calibrated photon exposure time",
    "host_receive_decode_time": "Mac UTC after receipt/decode, not exposure time"}

def body_definition(previous=None, mounts=None):
    model = copy.deepcopy(previous or {})
    model.update(schema_version=1, model_id="rc-car-rear-steering-20261109",
                 revision=max(3, model.get("revision", 0)+1),
                 updated_at=datetime.now(timezone.utc).isoformat())
    model["coordinate_frame"] = {"name": "robot_body", "axes": ["forward","left","up"],
        "origin": "body_envelope_center_projected_on_floor", "units": "m"}
    model["floor_contact"] = {"always_on_floor": True, "source": "owner_operating_invariant",
        "plane": "locally_planar_floor", "caller_confirmation_required": False,
        "pixel_interpretation": "ray intersection with floor, not proof pixel belongs to floor"}
    model["geometry"] = {"body_length_m": .18415, "body_width_m": .1397,
        "body_height_m": .0635, "overall_height_with_vertical_module_m": .127,
        "wheelbase_m": .127, "wheel_diameter_m": .05715, "wheel_width_m": .0254,
        "track_width_m": .1143, "track_width_qualification": "derived_outer_width_minus_tire_width",
        "reference_origin": "body_envelope_center_projected_on_floor",
        "provenance": "owner_dimensions_inches_converted_at_0.0254_m_per_inch"}
    T = [[0,0,1,.047625],[-1,0,0,0],[0,-1,0,.0635],[0,0,0,1]]
    model.setdefault("camera",{}).update(T_robot_camera=T, position_body_m=[.047625,0,.0635],
        setback_from_front_m=.04445, optical_axis_body=[1,0,0],
        axes="camera_optical_x_right_y_down_z_forward",
        mounting_qualification="owner_reported_dimensions",
        exposure_timestamps=EXPOSURE_TIME,
        driving_light={"contract":"robot.camera.light.set:1","purpose":"illuminate_camera_view_for_driving"})
    model.setdefault("ahrs_mounting",{}).update(attachment="glued_in_place", rigid=True,
        position_reference="camera_optical_center", position_offset_camera_m=[0,0,-.004],
        position_body_m=[.043625,0,.0635],
        position_offset_description="4_mm_directly_behind_camera",
        axis_checks={"left_turn":"positive_yaw","front_up":"negative_roll","right_side_up":"positive_pitch"})
    model.setdefault("control",{}).update(copy.deepcopy(DRIVE))
    model["relay_mapping"] = {key: {"function": value, "provenance":"deployed_dashboard_motion_mapping"}
                              for key,value in MOTION.items()}
    sonar = {}
    for name, mount in (mounts or {}).items():
        o=mount["origin_camera_m"]; d=mount["direction_camera"]
        sonar[name]={**mount, "position_body_m":[.047625+o[2],-o[0],.0635-o[1]],
                     "direction_body":[d[2],-d[0],-d[1]]}
    if mounts is not None:
        model["sonar_poses"] = sonar
    else:
        model.setdefault("sonar_poses", {})
    return model

def metric_status(service, snapshot=None):
    map_id = (snapshot or {}).get("map_id", service.map_id)
    revision = (snapshot or {}).get("map_revision")
    scale=service.metric.attachment_status(map_id, revision=revision)
    model=service._robot_model()
    definition=model.get("definition", {})
    local_geometry = (model.get("availability") == "available" if getattr(service, "legacy_rover", True)
                      else bool(definition.get("geometry", {}).get("calibrated_kinematics") or
                                any(pose.get("T_robot_sensor") is not None
                                    for pose in definition.get("lidar_poses", {}).values())))
    return {"availability":"available", "units":"m",
        "metric_scale_available": scale.get("availability")=="available",
        "map_scale":scale,
        "local_metric_geometry_available":local_geometry,
        "sonar_range_units":"m", "sonar_requires_monocular_scale":False,
        "body_model_revision":definition.get("revision"),
        "checkerboard_reference":definition.get("metric_reference"),
        "camera_height_m":definition.get("camera",{}).get("reported_optical_height_m"),
        "scope_rule":"body_and_sonar_metres_do_not_establish_native_map_m_per_unit"}

def sonar_snapshot(service):
    source=getattr(service,"ultrasonic",None)
    if source is None:
        return {"availability":"unavailable","reason":"sonar_source_not_configured"}
    cached=source.snapshot()
    status=source.status()
    interval=source.poll_interval_s
    base={"units":"m", "coordinate_frame":"robot_body", "status":status,
        "update_rate":{"host_poll_interval_s":interval,"host_poll_hz":1/interval,
                       "sensor_sample_rate_hz":None,
                       "sensor_sample_rate_qualification":"see_firmware_update_interval_ms",
                       "readings_are_sequential_not_simultaneous":True},
        "assessed_at":datetime.now(timezone.utc).isoformat(),
        "age_semantics":"firmware_age_plus_request_duration_plus_host_monotonic_elapsed",
        "body_model_contract":"robot.body.model:1"}
    rig = getattr(service, "sensor_profile", None)
    declared = [s["facing"] for s in rig["sensors"] if s["type"] == "sonar"] if rig else ["front","rear","left","right"]
    actuator = getattr(getattr(service, "sensor_ticks", None), "latest_actuator", None)
    if actuator:
        packet, observed = actuator
        reading = (packet.get("spider_motion") or {}).get("front_sonar")
        if isinstance(reading, dict) and reading.get("id") in declared:
            device_age = reading.get("age_ms")
            age = (1000 * max(0., time.monotonic()-observed[0]) + device_age
                   if type(device_age) in (float, int) and math.isfinite(device_age) and device_age >= 0 else None)
            base["status"] = {"state":"connected" if age is not None and age <= 1000 else "stale",
                              "source":"actuator_websocket_push", "receiver_id":packet.get("receiver_id"),
                              "camera_poll":status}
            cached = {"telemetry": {"receiver_id":packet.get("receiver_id"), "boot_id":packet["boot_id"], "sequence":packet["stream_sequence"],
                                    "ultrasonic":{"sensors":[reading]}}, "fresh":age is not None and age <= 1000,
                      "observations":[{"id":reading["id"], "effective_age_ms":age}]}
    if cached is None:
        return {**base,"availability":"unavailable","reason":"no_sonar_snapshot",
                "sensors":[{"id":n,"range_m":None,"valid":False,"age_s":None,"fresh":False}
                           for n in declared]}
    raw=cached["telemetry"]["ultrasonic"]
    ages={o["id"]:o.get("effective_age_ms") for o in cached.get("observations",[])}
    model=service._robot_model().get("definition",{})
    sensors=[]
    rows = raw["sensors"]
    if rig and not getattr(service, "legacy_rover", False):
        from sensor_profile import matched_rows
        rows = [dict(row, id=sensor["facing"], wire_id=row["id"]) for sensor, row in matched_rows(rig, "sonar", rows,
                    cached["telemetry"].get("receiver_id"))]
    for row in rows:
        age=ages.get(row.get("wire_id", row["id"]))
        distance = sonar_range_m(row)
        valid = distance is not None
        fresh = bool(cached.get("fresh") and type(age) in (int, float) and 0 <= age <= 1000 and valid)
        sensors.append({"id":row["id"],"range_m":distance,
            "valid":valid,"fresh":fresh,"age_s":None if age is None else age/1000,
            "observed_at": (datetime.fromtimestamp(time.time()-age/1000, timezone.utc).isoformat()
                            if type(age) in (int, float) and math.isfinite(age) and age >= 0 else None),
            "status":row.get("status"),"sequence":row.get("sequence"),
            "observed_uptime_ms":row.get("observed_uptime_ms"),
            "pose":model.get("sonar_poses",{}).get(row["id"])})
    for name in declared:
        if not any(s["id"] == name for s in sensors):
            sensors.append({"id":name, "range_m":None, "valid":False, "fresh":False, "age_s":None,
                            "status":"absent", "pose":model.get("sonar_poses", {}).get(name)})
    trigger_ms=raw.get("trigger_interval_ms")
    base["update_rate"].update(firmware_trigger_interval_ms=trigger_ms,
        nominal_per_sensor_period_s=None if trigger_ms is None else len(declared)*trigger_ms/1000,
        nominal_per_sensor_hz=None if not trigger_ms or not declared else 1000/(len(declared)*trigger_ms),
        rate_qualification="nominal_round_robin_schedule_actual_measurement_ages_are_per_sensor")
    fusion=getattr(service,"fusion",None)
    fresh = any(s["fresh"] for s in sensors)
    return {**base,"availability":"available" if fresh else "unavailable",
        **({} if fresh else {"reason":"no_fresh_sonar_range"}),"sensors":sensors,
        "receiver_id":cached["telemetry"].get("receiver_id"),
        "boot_id":cached["telemetry"].get("boot_id"),
        "source_received_at":cached.get("received_at"),
        "source_sequence":cached["telemetry"].get("sequence"),
        "fusion_status":"metric_ranges_with_rigid_body_sensor_poses",
        "all_fresh":len(sensors) == len(declared) and all(s["fresh"] for s in sensors)}

def enrich(service, operation, result):
    if not isinstance(result,dict):return result
    result.update(getattr(service, "robot_identity", {}))
    if operation in ("robot.vision.metadata","robot.vision.status"):
        result["body_model_capability"]="robot.body.model:1"
        result["drive_model"] = control_model(service)
        result["metric"]=metric_status(service)
        result["metric_scale_available"]=result["metric"]["metric_scale_available"]
        result["local_metric_geometry_available"]=result["metric"]["local_metric_geometry_available"]
        if getattr(service, "stream_profile", {}).get("camera_roles", ["front"]):
            result["camera_exposure_timing"]=copy.deepcopy(EXPOSURE_TIME)
        if getattr(service, "legacy_rover", True):
            result["camera_driving_light"]={"contract":"robot.camera.light.set:1",
                "purpose":"illuminate_camera_view_for_driving"}
    snapshot=result.get("snapshot")
    if operation in ("robot.vision.snapshot","robot.vision.geometry"):
        binding=snapshot if isinstance(snapshot,dict) else result
        metric=metric_status(service,binding)
        binding["metric_scale"]=metric["map_scale"]
        binding["metric_scale_available"]=metric["metric_scale_available"]
        binding["local_metric_geometry_available"]=metric["local_metric_geometry_available"]
        binding["body_model_capability"]="robot.body.model:1"
        if isinstance(binding.get("frame"),dict):
            binding["frame"]["exposure_timestamp_qualification"]=copy.deepcopy(EXPOSURE_TIME)
        evidence=binding.get("spatial_evidence",{})
        if isinstance(evidence.get("ahrs"),dict):
            evidence["ahrs"]["metric_scale_available"]=metric["metric_scale_available"]
        if getattr(service, "legacy_rover", True) and isinstance(evidence.get("ground_projection"),dict):
            evidence["ground_projection"].update(availability="available_on_floor_plane_query",
                caller_floor_contact_confirmation_required=False)
    return result

def control_model(service):
    if getattr(service, "legacy_rover", True):
        return copy.deepcopy(DRIVE)
    return {**service.robot_identity, **copy.deepcopy(service.robot_definition.get("control", {}))}


def dispatch(service, operation, inputs, fallback):
    if operation in ("robot.camera.exposure.status","robot.camera.exposure.set"):
        from camera_telemetry import CameraHTTPClient, CameraHTTPError
        allowed={"auto_exposure":bool,"auto_exposure_dsp":bool,"auto_gain":bool,
                 "exposure_value":int,"exposure_level":int,"gain":int}
        if operation.endswith(".set"):
            if not inputs or any(k not in allowed or type(v) is not allowed[k] for k,v in inputs.items()):
                raise ValueError("invalid_exposure_fields")
            for key,minimum,maximum in [("exposure_value",9,1200),("exposure_level",-2,2),("gain",0,30)]:
                if key in inputs and not minimum<=inputs[key]<=maximum:
                    raise ValueError("exposure_value_out_of_range")
        elif inputs:raise ValueError("exposure_status_takes_no_inputs")
        try:
            client = getattr(service, "camera_http", None) or CameraHTTPClient(service.config["camera"])
            value=client._request("/api/camera/exposure",
                body=json.dumps(inputs).encode() if operation.endswith(".set") else None)
            return {"availability":"available","exposure":value,"timestamp_qualification":copy.deepcopy(EXPOSURE_TIME)}
        except CameraHTTPError as exc:
            return {"availability":"unavailable",**exc.as_dict(),"timestamp_qualification":copy.deepcopy(EXPOSURE_TIME)}
    if operation=="robot.body.model":return service._robot_model()
    if operation=="robot.control.model":return control_model(service)
    if operation=="robot.sonar.snapshot":return sonar_snapshot(service)
    if operation=="robot.metric.status":return metric_status(service)
    return enrich(service,operation,fallback(operation,inputs))
