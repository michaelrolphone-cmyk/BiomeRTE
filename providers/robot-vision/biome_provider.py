#!/usr/bin/env python3
"""Short, durable BiomeRTE queries for the independent robot vision service."""
from __future__ import annotations

import argparse
import base64
import binascii
import copy
import fcntl
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import signal
import socket
import stat
import sys
import tempfile
import threading
import time
import uuid

HERE = Path(__file__).resolve().parent
DEFAULT_STATE = Path.home() / ".local/share/biome-robot-vision"
CHUNK_BYTES = 48 * 1024
MAX_RESPONSE_BYTES = 16 * 1024 * 1024


def field(kind, required=False):
    """cap.define accepts shorthand types; discovery returns normalized fields."""
    return kind + ("" if required else "?")


def contract_definitions():
    """Versioned envelopes; telemetry itself can evolve without false precision."""
    specs = [
        ("robot.descriptor", {}, "Declared sensors and locomotion, observed readiness and localized world."),
        ("robot.odometry", {}, "Latest body-frame motion delta, covariance, source and continuity epoch."),
        ("robot.gimbal.status", {}, "Read the front pan/tilt target, settling state and scan status."),
        ("robot.gimbal.set", {"pan_deg":field("int", True),"tilt_deg":field("int", True)},
         "Aim the front head in body degrees, positive left and up. Pan ±60, tilt ±30."),
        ("robot.gimbal.scan", {"enabled":field("bool", True)}, "Start or stop the front head raster scan."),
        ("robot.ahrs.align", {"stationary_up_imu":field("list",True),"left_turn_axis_imu":field("list",True),
            "forward_axis_imu":field("list"),"provenance":field("str",True)}, "Refine the IMU mount from stationary gravity, left-turn axis and surveyed body-forward direction."),
        ("robot.video.import.read", {"request": field("obj", True)}, "List recorded-video imports and available calibrations, or inspect a specific job."),
        ("robot.video.import.write", {"request": field("obj", True)}, "Create, upload, finish, start or cancel a recorded-video import on the vision resource."),
        ("robot.map.snapshot", {"map_id":field("str",True), "revision":field("int",True)}, "Complete revision-pinned local map in the same envelope delivered to the console."),
        ("robot.vision.schemas", {"schema":field("str")}, "Discover the public rover stream schemas and their versions. Omit schema for the entire catalog."),
        ("robot.vision.rig.status", {}, "Read shared-map front/rear tracking, clock alignment and rig configuration."),
        ("robot.vision.rig.configure", {"configuration":field("obj",True)}, "Save and hot-reload rear-camera source, intrinsics and rigid mount without reflashing. Both views contribute to the existing shared map."),
        ("robot.camera.exposure.status", {}, "Read live camera auto-exposure, auto-gain and manual driver control values; first-DMA capture stamps are not calibrated photon exposure times."),
        ("robot.camera.exposure.set", {"auto_exposure":field("bool"),"auto_exposure_dsp":field("bool"),"auto_gain":field("bool"),"exposure_value":field("int"),"exposure_level":field("int"),"gain":field("int")}, "Partial camera exposure/gain update. Auto modes are Boolean; exposure_value 9..1200 sensor-driver units (not microseconds); exposure_level -2..2; gain 0..30. Settings are RAM-only. Inspect unknown outcomes before retry."),
        ("robot.body.model", {}, "Geometry and calibrated sensor mounts for this robot resource, with qualification."),
        ("robot.control.model", {}, "Control inputs and limits for this robot resource."),
        ("robot.motion.status", {}, "Read the latest fresh spider motion and actuator acknowledgements."),
        ("robot.motion.command", {"robot_id": field("str", True), "mode": field("str", True),
            "action": field("str", True), "angles_deg": field("list"), "duration_ms": field("int"),
            "stance_mask": field("int"), "offsets_deg": field("list")}, "Queue a short-lived signed command for the named spider robot."),
        ("robot.sonar.snapshot", {}, "Latest four fused body-mounted sonar ranges in meters with per-reading age, validity, freshness, sensor poses and polling update rate."),
        ("robot.lidar.snapshot", {}, "Latest raw optical range grid per installed LiDAR head, with capture age, receiver identity and qualified zone count."),
        ("robot.metric.status", {}, "Available metric geometry, sonar units and separately scoped native-map scale attachment and provenance."),
        ("robot.vision.snapshot", {"snapshot_id": field("str"), "include_frame": field("bool")},
         "One coherent retained frame, pose and map revision; image bytes are opt-in."),
        ("robot.vision.frame", {"snapshot_id": field("str"), "frame_id": field("str")},
         "An exact retained frame as verified artifact chunks, with capture metadata."),
        ("robot.vision.detections", {"snapshot_id": field("str")},
         "Current-frame detections and tracker-epoch identities with quality and freshness."),
        ("robot.vision.geometry", {"snapshot_id": field("str")},
         "Localization and spatial evidence with explicit availability, quality and unknown coverage."),
        ("robot.vision.metadata", {}, "Camera and body metadata; robot.camera.light.set:1 illuminates the view for driving. Capture timestamps are first-DMA events, not calibrated exposure start/midpoint/end."),
        ("robot.vision.status", {}, "Camera, transport, decoding, inference and provider health."),
        ("robot.radio.status", {"include_observations": field("bool")},
         "Cached camera radio telemetry, model learning, freshness and coarse localization health."),
        ("robot.radio.localize", {},
         "Current radio location hypotheses; heuristic support only, not a visual pose or navigation permission."),
        ("robot.map.radio.read", {"map_id": field("str"), "revision": field("int"),
                                  "cursor": field("str"), "limit": field("int"), "source_id": field("str")},
         "Bounded learned Wi-Fi/BLE signal distributions resolved through current or revision-pinned map anchors."),
        ("robot.tof.status", {}, "FTM anchor health and fresh ranging evidence; qualification and missing geometry remain explicit."),
        ("robot.tof.localize", {}, "Current ToF position solution or explicit unavailable status; no unqualified navigation authority."),
        ("robot.camera.light.status", {},
         "Read authenticated camera light command/driver state; physical readback remains as reported."),
        ("robot.camera.light.set", {"on": field("bool"), "brightness": field("int"), "rgb": field("list")},
         "Illuminate the camera view for driving using the onboard LED. One-shot partial camera light update: on, brightness 0..255, rgb three bytes; inspect unknown outcomes before retry."),
        ("robot.ahrs.status", {},
         "Cached AHRS health, per-sensor freshness, attitude reference and calibration command state."),
        ("robot.ahrs.snapshot", {},
         "Cached full camera AHRS telemetry with sensor frames, units, ages and host timing qualification."),
        ("robot.ahrs.calibrate", {},
         "One-shot gyro calibration request; hold the board still for the firmware measurement window, then inspect status."),
        ("robot.map.read", {"map_id": field("str"), "revision": field("int"),
                           "bounds": field("obj"), "kinds": field("list"),
                           "cursor": field("str"), "limit": field("int")},
         "A bounded map page; bounds uses min_x,min_y,max_x,max_y and optional min_z,max_z in map units."),
        ("robot.world.read", {"cursor": field("str"), "limit": field("int")},
         "Persistent world geometry; unaligned local submaps remain explicitly separate."),
        ("robot.world.status", {}, "Persistent world identity, submap transforms and alignment evidence."),
        ("robot.map.obstacles", {"map_id": field("str"), "revision": field("int")},
         "Accumulated mounted sonar rays, obstacle voxels, clearing evidence and uncertainty at a map revision."),
        ("robot.map.changes", {"map_id": field("str"), "since_revision": field("int", True),
                              "to_revision": field("int"), "cursor": field("str"),
                              "limit": field("int")},
         "Persistent changes between explicit map revisions."),
        ("robot.map.checkpoint", {"map_id": field("str")},
         "Flush the persistent map and return its durable checkpoint identity."),
        ("robot.map.create", {"metadata": field("obj")},
         "Create a new map identity; this does not establish localization or metric scale."),
        ("robot.map.open", {"map_id": field("str", True)},
         "Select an existing persistent map; localization must be re-established."),
        ("robot.vision.calibration", {"action": field("str"), "calibration": field("obj"), "calibration_id": field("str")},
         "Get or set calibration. action is get or set; unverified geometry remains explicit."),
        ("robot.vision.project_ground", {"pixel": field("list", True),
                                        "snapshot_id": field("str")},
         "Intersect a pixel ray with the calibrated floor plane; rover body is always on the floor, no caller contact assertion. Ray intersection does not classify object contact."),

        ("robot.map.scale.start", {"method": field("str", True),
                                   "reference": field("obj"), "policy": field("obj"),
                                   "auto_capture": field("bool"), "auto_apply": field("bool")},
         "Start a persistent checkerboard or measured_distance scale session; never drives the vehicle."),
        ("robot.map.scale.status", {"session_id": field("str"), "map_id": field("str"),
                                    "include_observations": field("bool")},
         "Read scale-session evidence, fit state and exact-keyframe capture eligibility."),
        ("robot.map.scale.capture", {"session_id": field("str", True),
                                     "snapshot_id": field("str", True),
                                     "role": field("str"), "label": field("str")},
         "Retain one exact native-keyframe snapshot as scale evidence; no interpolated poses."),
        ("robot.map.scale.fit", {"session_id": field("str", True),
                                 "distance_m": field("num"),
                                 "validation_distance_m": field("num")},
         "Fit scale with independent validation; unverified reference dimensions remain provisional."),
        ("robot.map.scale.apply", {"session_id": field("str", True)},
         "Attach a qualified metric scale without changing the map origin or axes."),
        ("robot.map.scale.cancel", {"session_id": field("str", True)},
         "Cancel a scale session and return its persisted state."),
        ("robot.map.scale.reference", {"session_id": field("str", True),
                                       "reference": field("obj", True)},
         "Update an unapplied board reference, recompute preserved board poses and invalidate its prior candidate."),
        ("robot.map.metric.read", {"map_id": field("str"), "revision": field("int"),
                                   "attachment_id": field("str"), "bounds": field("obj"),
                                   "kinds": field("list"), "cursor": field("obj"), "limit": field("int")},
         "Read a revision-pinned metric map view with explicit qualification and stale-state reporting."),
    ]
    specs.append(("robot.session.control", {"action": field("str", True), "ttl_s": field("int"),
                  "arguments": field("obj")}, "Hold one fenced robot session, renew it, submit bounded navigation or motion, and close it."))
    specs.extend(json.loads((HERE / "range-contracts.json").read_text()))
    definitions = [dict(name=name, version=1, description=description, inputs=inputs,
                        outputs={"result": "obj"}) for name, inputs, description in specs]
    # Existing v1 contracts remain unchanged; v2 adds explicit camera selection.
    for original in list(definitions):
        if original["name"] in ("robot.vision.frame","robot.vision.snapshot","robot.vision.geometry"):
            modern_camera=copy.deepcopy(original);modern_camera["version"]=2
            modern_camera["inputs"]["camera_id"]=field("str")
            modern_camera["description"]="Select front or rear camera observations in the same shared map. "+original["description"]
            definitions.append(modern_camera)
    for name in ("robot.world.read", "robot.world.status", "robot.map.obstacles"):
        original = next(item for item in definitions if item["name"] == name)
        definitions.append({**original, "version": 2,
            "inputs": {**original["inputs"], "world_id": "str", "revision": "int?", "limit": "int?", "cursor": "str?"},
            "description": "Read a metric range world at a pinned range revision."})
    ground = next(item for item in definitions if item["name"] == "robot.vision.project_ground")
    modern = copy.deepcopy(ground)
    modern["version"] = 2
    ground["inputs"]["confirmed_floor_contact"] = field("bool", True)
    ground["description"] = "Legacy floor query; prefer robot.vision.project_ground:2, which uses the body floor-contact invariant without a caller assertion."
    definitions.append(modern)
    legacy_descriptions = {'robot.vision.metadata': 'Source, calibration, implementation and coordinate metadata.', 'robot.camera.light.set': 'One-shot partial camera light update: on, brightness 0..255, rgb three bytes; inspect unknown outcomes before retry.', 'robot.vision.project_ground': 'Intersect an individually confirmed floor pixel with the calibrated ground plane.'}
    legacy_guidance = {'robot.vision.metadata': {'before': 'Read robot.body.model:1 and robot.metric.status:1. robot.camera.light.set:1 illuminates the view for driving. First-DMA capture timestamps are not calibrated exposure times.'}, 'robot.camera.light.set': {'before': 'The onboard LED illuminates the camera view for driving. Partial on/brightness/rgb update; inspect uncertain outcomes before retry.'}, 'robot.vision.project_ground': {'before': 'Legacy v1 schema; use robot.vision.project_ground:2 to project onto the floor plane without a caller contact assertion.'}}
    # V1 definitions were enrolled by the original Rover. Robot-specific
    # advice belongs on each offer because the global definitions are immutable.
    legacy_descriptions.update({
        "robot.body.model": "Metric body dimensions, wheelbase, track, camera/sonar/AHRS rigid mounts and always-on-floor invariant.",
        "robot.control.model": "Relay motion map: 1 forward, 2 back, 3 left, 4 right. Binary on/off, no PWM; speed depends on continuous on-duration; curve not yet calibrated.",
    })
    for item in definitions:
        if item["version"] == 1 and item["name"] in legacy_descriptions:
            item["description"] = legacy_descriptions[item["name"]]
    return definitions


LEGACY_GUIDANCE = {'robot.vision.metadata:1': {'before': 'Read robot.body.model:1 and robot.metric.status:1. robot.camera.light.set:1 illuminates the view for driving. First-DMA capture timestamps are not calibrated exposure times.'}, 'robot.camera.light.set:1': {'before': 'The onboard LED illuminates the camera view for driving. Partial on/brightness/rgb update; inspect uncertain outcomes before retry.'}, 'robot.vision.project_ground:1': {'before': 'Legacy v1 schema; use robot.vision.project_ground:2 to project onto the floor plane without a caller contact assertion.'}}

CONTRACTS = {item["name"] + ":" + str(item["version"]): item for item in contract_definitions()}


MUTATING_CONTRACTS = frozenset({
    "robot.video.import.write:1", "robot.motion.command:1", "robot.session.control:1",
    "robot.vision.rig.configure:1", "robot.gimbal.set:1", "robot.gimbal.scan:1",
    "robot.camera.exposure.set:1",
    "robot.map.create:1", "robot.map.open:1", "robot.map.checkpoint:1",
    "robot.camera.light.set:1", "robot.ahrs.calibrate:1", "robot.ahrs.align:1",
    "robot.vision.calibration:1",
    "robot.map.scale.start:1", "robot.map.scale.capture:1", "robot.map.scale.fit:1",
    "robot.map.scale.apply:1", "robot.map.scale.cancel:1", "robot.map.scale.reference:1",
})

SCALE_GUIDANCE = {
    "robot.map.scale.start:1": {
        "before": "method is checkerboard or measured_distance. A checkerboard reference requires "
                  "positive square_size_m, size_verified, measurement_source and stationary=true; "
                  "inner_corners defaults to [9,6]. Unmeasured physical size must remain unverified. "
                  "auto_capture defaults true for checkerboards; auto_apply defaults false. "
                  "Vehicle motion is supplied independently.",
        "read_result": "Keep the returned session identity. States are collecting, ready, provisional, "
                       "applied or canceled. Provisional evidence is not an applied metric scale.",
    },
    "robot.map.scale.status:1": {
        "before": "Select session_id or map_id when inspecting a preserved session. Set "
                  "include_observations=true to inspect the retained measurement evidence.",
        "read_result": "Check fit qualification and the last eligible exact-keyframe snapshot. "
                       "Current checkerboard visibility does not imply capture eligibility.",
    },
    "robot.map.scale.capture:1": {
        "before": "snapshot_id must identify an exact native keyframe from this map/session, with the "
                  "same source_frame_id. role is training or validation. For measured_distance, label "
                  "is start, end, validation_start or validation_end. Measure displacement between "
                  "the actual camera optical-center endpoints represented by those snapshots.",
        "read_result": "Keep the retained evidence identity and role. A rejected or ineligible frame "
                       "must not be treated as an interpolated endpoint.",
    },
    "robot.map.scale.fit:1": {
        "before": "Use separate held-out validation evidence. For measured_distance provide positive "
                  "distance_m and validation_distance_m measured between each pair of camera optical "
                  "centers; neither value is integrated path length or a drive command.",
        "read_result": "A failed fit remains collecting. Unverified board dimensions remain provisional. "
                       "Only a qualified fit may become ready or be auto-applied.",
    },
    "robot.map.scale.apply:1": {
        "before": "Inspect this session's qualified fit first. Application preserves map origin and "
                  "axes and never commands vehicle motion.",
        "read_result": "Retain the metric attachment identity and source revision. Check metric_scale "
                       "availability before interpreting metric_localization or metric map coordinates.",
    },
    "robot.map.scale.cancel:1": {
        "before": "Use the exact session_id whose scale collection should end.",
        "read_result": "Read the returned persisted session state before starting replacement work.",
    },
    "robot.map.scale.reference:1": {
        "before": "Supply the complete corrected checkerboard reference before application. Verified "
                  "square_size_m must come from a physical measurement with measurement_source. "
                  "An already-applied reference requires a new session.",
        "read_result": "Preserved raw corners are reprocessed under the new reference and the prior "
                       "candidate is invalidated. Fit again before applying.",
    },
    "robot.map.metric.read:1": {
        "before": "Bounds are in metres. Pin map_id, revision and attachment_id when comparing pages; "
                  "carry the returned cursor unchanged as a JSON object. The raw map.read contract keeps arbitrary units.",
        "read_result": "Require an available, qualified metric attachment. Stale or unresolved anchor "
                       "corrections are explicit. Scaling preserves origin and axes; sparse geometry "
                       "does not establish floor alignment, gravity, occupancy or free space.",
    },
}

AHRS_GUIDANCE = {
    "robot.ahrs.status:1": {
        "before": "This reads the local cache and never contacts the camera. Background AHRS "
                  "polling is opt-in and independent of radio polling.",
        "read_result": "Read each sensor validity and age, receiver/boot/attitude epoch, faults, "
                       "and gyro_bias_valid. A command receipt and subsequent calibration state "
                       "are separate evidence; firmware provides no calibration request identifier.",
    },
    "robot.ahrs.snapshot:1": {
        "before": "This returns cached full telemetry without a camera request.",
        "read_result": "Acceleration includes gravity; yaw is relative; magnetometer axes are "
                       "distinct and not a calibrated heading. Pressure altitude is not floor "
                       "height. Sensor mounting and camera exposure timing remain unqualified; "
                       "this evidence does not establish a camera/world pose or metric distance.",
    },
    "robot.ahrs.calibrate:1": {
        "before": "Hold the board still, invoke once with empty inputs, and keep it stationary "
                  "through the approximately two-second firmware measurement window. This "
                  "explicit command is available even when background AHRS polling is disabled.",
        "read_result": "Queued means accepted, not completed. Read robot.ahrs.status or "
                       "robot.ahrs.snapshot for later state when polling is enabled, or the "
                       "camera AHRS panel when disabled. Check gyro_bias_valid; calibration is "
                       "RAM-only and success resets attitude. Inspect unknown outcomes before "
                       "any new request; do not automatically retry.",
    },
}


class ServiceError(RuntimeError):
    def __init__(self, code, message):
        self.code = str(code)[:80]
        self.message = str(message)[:240]
        super().__init__(self.message)


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout)
        self.path = str(path)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        try:
            self.sock.connect(self.path)
        except BaseException:
            self.sock.close()
            self.sock = None
            raise


def check_socket(path):
    path = Path(path)
    parent = path.parent.stat()
    info = path.lstat()
    if (parent.st_uid != os.getuid() or parent.st_mode & 0o077 or
            info.st_uid != os.getuid() or info.st_mode & 0o077 or
            not stat.S_ISSOCK(info.st_mode)):
        raise ServiceError("unsafe_socket", "Vision socket and its directory must be owner-only.")


def vision_service_has_custody(state):
    """An owned service lock survives socket teardown until checkpointing finishes."""
    try:
        with (Path(state) / "service.lock").open("rb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
    except FileNotFoundError:
        pass
    return False

class VisionClient:
    def __init__(self, path, timeout=None):
        self.path, self.timeout = Path(path), timeout

    def query(self, operation, inputs, *, deadline=None):
        if operation in ("robot.motion.command", "robot.motion.status"):
            endpoint = self.path.parent / "motion.sock"
            if endpoint.is_socket():
                from actuator_control import query
                try:
                    return query(endpoint, operation, inputs, deadline)
                except ValueError as error:
                    raise ServiceError(str(error), "Actuator rejected this request.") from error
                except OSError as error:
                    raise ServiceError("motion_unavailable", "Actuator connection unavailable.") from error

        if operation + ":1" not in CONTRACTS or not isinstance(inputs, dict):
            raise ServiceError("invalid_request", "Unknown operation or invalid inputs.")
        try:
            check_socket(self.path)
            request = {"operation": operation, "inputs": inputs}
            if deadline is not None:
                request["motion_deadline"] = deadline
            body = json.dumps(request,
                              separators=(",", ":"), allow_nan=False).encode()
        except (FileNotFoundError, ConnectionError, OSError) as exc:
            raise ServiceError("service_unavailable", "Local vision service is unavailable.") from exc
        if len(body) > 64 * 1024:
            raise ServiceError("request_too_large", "Vision request exceeds 64 KiB.")
        connection = UnixHTTPConnection(self.path, self.timeout)
        try:
            connection.request("POST", "/v1/query", body=body,
                               headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ServiceError("response_too_large", "Vision response exceeds the transport limit.")
            try:
                result = json.loads(raw)
            except (ValueError, UnicodeDecodeError) as exc:
                raise ServiceError("invalid_response", "Local service returned invalid JSON.") from exc
            if not isinstance(result, dict):
                raise ServiceError("invalid_response", "Local service response must be an object.")
            if not 200 <= response.status < 300:
                error = result.get("error", {})
                if not isinstance(error, dict):
                    error = {}
                raise ServiceError(error.get("code", "service_error"),
                                   error.get("message", "Local vision query failed."))
            return result
        except (OSError, http.client.HTTPException) as exc:
            raise ServiceError("service_unavailable", "Local vision query did not complete.") from exc
        finally:
            connection.close()


def store_bytes(data, remote):
    chunks = []
    for start in range(0, len(data), CHUNK_BYTES):
        chunk = data[start:start + CHUNK_BYTES]
        digest = hashlib.sha256(chunk).hexdigest()
        saved = remote.call("artifact.put", {"data": base64.b64encode(chunk).decode("ascii")})
        if not isinstance(saved, dict) or saved.get("sha256") != digest:
            raise ServiceError("artifact_integrity", "Artifact chunk checksum verification failed.")
        chunks.append({"sha256": digest, "size": len(chunk)})
    return {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "chunks": chunks}


def externalize_frame(payload, remote, requested):
    """Only a caller-requested frame crosses the gateway, without inline bytes."""
    result = copy.deepcopy(payload)
    frame = result.get("frame")
    if isinstance(frame, dict) and "data_base64" in frame:
        encoded = frame.pop("data_base64")
        if requested:
            try:
                data = base64.b64decode(encoded, validate=True)
            except (ValueError, TypeError, binascii.Error) as exc:
                raise ServiceError("invalid_frame", "Local frame encoding is invalid.") from exc
            if not data:
                raise ServiceError("invalid_frame", "Local frame is empty.")
            digest = hashlib.sha256(data).hexdigest()
            if frame.get("sha256") not in (None, digest):
                raise ServiceError("frame_integrity", "Local frame checksum does not match.")
            if frame.get("byte_count") not in (None, len(data)):
                raise ServiceError("frame_integrity", "Local frame byte count does not match.")
            frame["artifact"] = store_bytes(data, remote)
            frame["sha256"], frame["byte_count"] = digest, len(data)

    def remove_inline(value):
        if isinstance(value, dict):
            value.pop("data_base64", None)
            for child in value.values():
                remove_inline(child)
        elif isinstance(value, list):
            for child in value:
                remove_inline(child)
    remove_inline(result)
    return result


def execute(action, cfg, remote, client=None):
    contract = action.get("contract")
    if contract not in CONTRACTS:
        raise ServiceError("unsupported_contract", "This provider does not implement the contract.")
    inputs = action.get("inputs", {})
    if not isinstance(inputs, dict):
        raise ServiceError("invalid_request", "Inputs must be an object.")
    operation = CONTRACTS[contract]["name"]
    from robot_sessions import CONTROL, OWNED
    if operation == CONTROL:
        client = client or VisionClient(cfg["socket"], cfg.get("query_timeout_seconds"))
        fence = action.get("session_fence")
        if not isinstance(fence, dict):
            raise ServiceError("missing_session_fence", "A fenced provider action is required.")
        return {"result": client.query(operation, {"request": inputs, "fence": fence})}
    if operation == "robot.motion.command":
        if set(inputs) & {"controller_fence", "session_id", "generation"}:
            raise ServiceError("invalid_request", "Motion custody is assigned by the controller.")
        if action.get("controller_fence") is not None:
            inputs = dict(inputs, controller_fence=action["controller_fence"])
    if operation in OWNED:
        raise ServiceError("session_required", "Submit this action on the robot.session.control:1 lease.")
    if operation in ("robot.video.import.read", "robot.video.import.write"):
        from video_jobs import VideoJobs
        request = inputs.get("request")
        allowed = {"list", "status"} if operation.endswith(".read") else {"create", "chunk", "finish", "start", "cancel"}
        if not isinstance(request, dict) or request.get("action") not in allowed:
            raise ServiceError("invalid_request", "Unknown action for this video capability.")
        try:
            response = VideoJobs(cfg["state"]).handle(request)
        except (ValueError, KeyError, FileNotFoundError) as exc:
            response = {"ok": False, "error": {"code": "VIDEO_INPUT", "message": str(exc)[:500]}}
        return {"result": response}
    requested = operation == "robot.vision.frame" or (
        operation == "robot.vision.snapshot" and inputs.get("include_frame") is True)
    client = client or VisionClient(cfg["socket"], cfg.get("query_timeout_seconds"))
    response = client.query(operation, inputs)
    if operation == "robot.camera.light.set":
        # The worker stores this receipt with the action. Caller-supplied
        # light inputs cannot populate the controller identity field.
        response = dict(response, request_audit={"operation": action.get("operation"),
                        "lease": action.get("lease"), "request_actor": action.get("request_actor")})
    return {"result": externalize_frame(response, remote, requested)}


def load_gateway(directory):
    directory = Path(directory).expanduser().resolve()
    path = directory / "mac_provider.py"
    if not path.is_file():
        raise RuntimeError("Installed mac-terminal gateway transport is unavailable.")
    sys.path.insert(0, str(directory))
    spec = importlib.util.spec_from_file_location("robot_vision_gateway", path)
    gateway = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gateway)
    return gateway


class Remote:
    realm = "site"

    def __init__(self, cfg, gateway=None):
        self.node, self.site = cfg["provider"], cfg["site"]
        self.gateway = gateway or load_gateway(cfg["gateway_state"])
        self.robot_sessions = None
        from worker_transport import WorkerTransport
        self.worker_route = WorkerTransport(self.gateway, cfg)

    def provider_call(self, name, args, rid):
        from worker_transport import OPERATIONS
        if name in OPERATIONS:
            return self.worker_route.call(name, args, rid or uuid.uuid4().hex)
        return self.gateway.invoke_provider(name, args, rid, self.realm, self.node)

    def call(self, name, args, rid=None):
        if name != "cap.fenced":
            result = self.provider_call(name, args, rid)
            if name == "provider.poll":
                self.worker_route.observe(result)
            if name == "provider.poll" and self.robot_sessions is not None and result.get("controller_fence") is not None:
                self.robot_sessions.observe_placement(result["controller_fence"])
            return result
        # The worker has already durably installed this generation. Retry the
        # exact acknowledgement even when the next inbox poll is delayed.
        if rid is None:
            identity = json.dumps([args["lease"], args["generation"]], separators=(",", ":"))
            rid = "vision-fence-" + hashlib.sha256(identity.encode()).hexdigest()
        delays = iter((.5, 1.5, 3., 5.))
        while True:
            try:
                return self.provider_call(name, args, rid)
            except RuntimeError as error:
                message = str(error).lower()
                if not any(reason in message for reason in (
                        "managed controller is busy", "service authority is unavailable",
                        "shared controller runtime is temporarily unavailable")):
                    raise
                delay = next(delays, None)
                if delay is None:
                    raise
                time.sleep(delay)


def offer(cfg, contract, state):
    if contract == "robot.session.control:1":
        return dict(provider=cfg["provider"], contract=contract, resource=cfg["resource"] + ".session",
                    service="robot-vision", capacity=1, state=state,
                    configuration={"robot_id": cfg.get("robot_id", "rover"), "lease_class": "persistent",
                                   "reservation_policy": {"release_after_result": False, "idle_seconds": 120}},
                    usage={"before": "Acquire with enqueue=false. Invoke action=open, renew every 30s, then close with release_after_result=true. Use the same lease for session actions."})
    usage = {
        "before": "Acquire this contract/resource or use cap.submit. Read snapshot IDs, "
                  "map revisions, freshness and quality before interpreting telemetry.",
        "read_result": "Read cap.status.result.result for the telemetry object; its error "
                       "field reports a completed query failure. Requested frames use "
                       "artifact.get for each SHA256 chunk in frame.artifact; verify the "
                       "complete SHA256 after concatenation."
    }
    for name, guidance in {**SCALE_GUIDANCE.get(contract, {}),
                           **AHRS_GUIDANCE.get(contract, {})}.items():
        usage[name] += " " + guidance
    usage.update(LEGACY_GUIDANCE.get(contract, {}))
    usage.update(CONTRACTS[contract].get("usage", {}))
    if cfg.get("robot_id") not in (None, "rover"):
        usage["before"] = ("Send this query to the resource for robot " + cfg["robot_id"] + ". "
                           + usage["before"])
        if contract == "robot.body.model:1":
            usage["before"] += " Read this robot's body geometry, actuators, sensor mounts and measurement qualifications."
        if contract == "robot.control.model:1" and cfg.get("model") == "lafvin-spider":
            usage["before"] += " Read the gait, pose, calibration and joint commands on the Spider resource."
        if contract == "robot.vision.project_ground:1":
            usage["before"] = "Use confirmed_floor_contact only for a known floor pixel and a qualified current camera-to-floor pose."
    # Opt in each read implementation. Configuration, calibration and navigation
    # can have effects even when some inputs to those contracts only inspect state.
    read_only = CONTRACTS[contract]["name"] in {
        "robot.descriptor", "robot.body.model", "robot.control.model", "robot.odometry",
        "robot.gimbal.status", "robot.motion.status", "robot.metric.status", "robot.sonar.snapshot", "robot.lidar.snapshot",
        "robot.ahrs.status", "robot.ahrs.snapshot", "robot.tof.status", "robot.tof.localize",
        "robot.radio.status", "robot.radio.localize", "robot.camera.light.status",
        "robot.camera.exposure.status", "robot.vision.schemas", "robot.vision.rig.status",
        "robot.vision.status", "robot.vision.metadata", "robot.vision.snapshot",
        "robot.vision.frame", "robot.vision.detections", "robot.vision.geometry",
        "robot.vision.project_ground", "robot.map.snapshot", "robot.map.read",
        "robot.map.changes", "robot.map.obstacles", "robot.map.radio.read",
        "robot.map.metric.read", "robot.map.scale.status", "robot.world.status",
        "robot.world.read", "robot.world.places.list", "robot.video.import.read",
    }
    value = dict(provider=cfg["provider"], contract=contract, resource=cfg["resource"],
                 service="robot-vision", capacity=cfg["slots"] + 1, state=state, usage=usage)
    if read_only:
        value["configuration"] = {"write": False}
    if cfg.get('fresh_sensor_reads') is True:
        from fresh_observation import CONTRACTS as fresh_contracts
        if contract in fresh_contracts:
            value["configuration"]["fresh_samples"] = True
    if contract == "robot.descriptor:1":
        value["configuration"] = {"robot_id": cfg.get("robot_id", "rover"), "model": cfg.get("model", "rover"),
                                  "robot_descriptor": cfg.get("robot_descriptor", {}), "write": False}
    value.setdefault("configuration", {})["guard_layout"] = "reader_slots"
    return value


def supported_contracts(status, cfg=None):
    capabilities = status.get("capabilities", [])
    if not isinstance(capabilities, list):
        return set()
    names = {name for name in capabilities if isinstance(name, str)}
    supported = {contract for contract, spec in CONTRACTS.items()
                 if contract in names or spec["name"] in names}
    declared = status.get("profile_features")
    if declared is None and status.get("robot_id") and status.get("model"):
        from robot_profiles import model_definition
        from sensor_profile import features
        identity = {k: status[k] for k in ("robot_id", "model")}
        declared = features(model_definition(Path((cfg or {}).get("state", ".")), identity))
    if declared is not None:
        from sensor_profile import requirement
        supported = {name for name in supported if requirement(name) is None or requirement(name) in declared}
    if "robot.world.places.list" not in names:
        supported.difference_update({"robot.world.read:2", "robot.world.status:2", "robot.map.obstacles:2"} - names)
    return supported


def read_registrations(path, cfg):
    path = Path(path)
    if not path.exists():
        return {}
    record = json.loads(path.read_text())
    if record.get("authority") != [cfg["site"], "site", cfg["provider"]]:
        raise RuntimeError("Advertisement record belongs to another provider authority.")
    revisions = record.get("registrations", {})
    return {name: revisions.get(name) for name in record.get("contracts", []) if name in CONTRACTS}


def read_registered(path, cfg):
    return set(read_registrations(path, cfg))


def write_registered(path, cfg, contracts, registrations=None):
    """Record confirmed contracts and their last acknowledged publication revisions."""
    write_registry_json(path, {"authority": [cfg["site"], "site", cfg["provider"]],
                               "contracts": sorted(contracts), "registrations": registrations or {}})


def write_registry_json(path, value):
    path = Path(path)
    data = json.dumps(value, sort_keys=True).encode()
    fd, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def runtime_config(cfg):
    """Keep a bundled provider and its core on the same selected release.

    A persisted manifest can outlive the launch target during an upgrade. A
    standalone copied adapter still uses its explicitly configured core.
    """
    selected = dict(cfg)
    source = Path(__file__).resolve()
    repo = source.parent.parent.parent
    if (source == repo / "providers/robot-vision/biome_provider.py"
            and all((repo / relative).is_file() for relative in (
                "biomerte/__init__.py", "biomerte/worker.py", "biomerte/stream_router.py"))):
        selected["repo"] = str(repo)
        if cfg.get("adapter_path"):
            adapter = Path(cfg["adapter_path"]).resolve()
            # Older native manifests pinned the stock command subprocess to
            # a sibling release, independently of the launchd provider script.
            if (len(adapter.parents) >= 4 and adapter.parents[3] == repo.parent
                    and adapter.relative_to(adapter.parents[2]) == source.relative_to(repo)):
                selected["adapter_path"] = str(source)
    return selected


def load_config(state):
    state = Path(state).expanduser().resolve()
    cfg = json.loads((state / "provider-manifest.json").read_text())
    if Path(cfg["state"]).resolve() != state:
        raise RuntimeError("Provider manifest belongs to another state directory.")
    cfg = runtime_config(cfg)
    # A copied adapter keeps its own immutable contract files. Its remaining
    # provider helpers belong to the release explicitly selected by the manifest.
    provider_helpers = str(Path(cfg["repo"]) / "providers/robot-vision")
    if provider_helpers not in sys.path:
        sys.path.append(provider_helpers)
    return cfg


def worker_offers(cfg):
    base = [cfg["python"], str(cfg.get("adapter_path") or (Path(cfg["repo"]) / "providers/robot-vision/biome_provider.py")),
            "execute", "--state", cfg["state"]]
    queries = [dict(offer(cfg, contract, "ready"), argv=base + ["--contract", contract])
               for contract in CONTRACTS]
    # Worker derives its local fence inventory from these resources. Stream-only
    # offers are served by VisionStreams, while queries use their bound argv.
    return queries + list(stream_offers(cfg, {}))


def stream_offer(cfg, status):
    """Advertise only a service that actually supplies both native live feeds."""
    live = status.get("streaming", {})
    # The native data lanes remain available while the mapper rotates submaps
    # or recovers its backend. Only the live endpoint owns stream readiness.
    available = (status.get("state") not in ("stopping", "stopped") and
                 live.get("available") is True and
                 set(live.get("lanes", [])) >= {"vision", "map"})
    identity = {key: cfg[key] for key in ("robot_id", "model") if key in cfg}
    return dict(provider=cfg["provider"], contract="robot.vision.stream:1",
                resource=cfg["resource"], service="robot-vision", capacity=cfg["slots"] + 1,
                state="ready" if available else "offline",
                configuration={**identity, "guard_layout": "reader_slots", "lease_class": "persistent", "stream_only": True,
                    "stream": {"enabled": True, "direction": "provider_to_server",
                        "delivery": "supersedable", "lanes": ["vision", "map"],
                        "policies": {"vision": "supersedable", "map": "ordered"},
                        "buffer_depth": 8, "max_message_bytes": 2097152}})


def stream_profile(cfg, status):
    if "camera_roles" in status:
        return status
    from robot_profiles import model_definition
    from sensor_profile import profile_streams
    identity = {"robot_id": cfg.get("robot_id", "rover"), "model": cfg.get("model", "rover")}
    return profile_streams(model_definition(Path(cfg.get("state", ".")), identity))


def stream_offers(cfg, status):
    profile = stream_profile(cfg, status)
    # The primary vision/map lease also carries sensor ticks on robots with no camera.
    result = [] if profile["camera_roles"] else [stream_offer(cfg, status)]
    for index, role in enumerate(profile["camera_roles"]):
        value = stream_offer(cfg, status)
        if index:
            value["resource"] += "." + role
            if not status.get("streaming", {}).get(role + "_enabled"):
                value["state"] = "offline"
        if index or role != "front":
            value["configuration"]["camera_id"] = role
        result.append(value)
    if profile.get("motion_stream"):
        from spider_control_stream import offer as motion_stream_offer
        result.append(motion_stream_offer(cfg, "robot.motion.command:1" in supported_contracts(status, cfg)))
    return tuple(result)


def publish_stream_offer(remote, value, advertised, pending_offline):
    """Confirm lost health before retiring a persistent reservation."""
    resource = value["resource"]
    if advertised.get(resource) == value:
        pending_offline.discard(resource)
        return
    if value["state"] == "offline" and resource not in pending_offline:
        pending_offline.add(resource)
        return
    remote.call("cap.offer", value)
    advertised[resource] = value
    pending_offline.discard(resource)


def withdraw_unavailable_streams(remote, cfg, client):
    """The producer, which can outlive the adapter, owns feed availability."""
    unsafe = False
    try:
        status = client.query("robot.vision.status", {"provider_only": True})
    except ServiceError as error:
        if (not isinstance(error.__cause__, (FileNotFoundError, ConnectionRefusedError))
                and error.code != "unsafe_socket"):
            return
        unsafe = error.code == "unsafe_socket"
        status = {}
    if (not unsafe and not getattr(client, "host_io", None) and vision_service_has_custody(cfg["state"])
            and not status.get("streaming", {}).get("available")):
        return
    for value in stream_offers(cfg, status):
        if value["state"] == "offline":
            try:
                remote.call("cap.offer", value)
            except Exception as exc:
                print("Vision stream withdrawal failed:", type(exc).__name__, file=sys.stderr, flush=True)


def retry_diagnostic(error):
    """Keep the error category and HTTP status without logging remote response text."""
    category = type(error).__name__
    status = getattr(error, "status", None)
    if type(status) is int and 400 <= status < 600:
        return f"{category} status={status}"
    return category


def withdraw_registered_queries(remote, cfg, registrations, pending, legacy_fallback=False):
    """Queue exact revisions before dispatch. Reloaded providers replay only fenced withdrawals."""
    pending.mkdir(mode=0o700, parents=True, exist_ok=True)
    if registrations:
        names = sorted(registrations)
        for start in range(0, len(names), 128):
            chunk = {name: registrations[name] for name in names[start:start + 128]}
            args = dict(provider=cfg["provider"], resource=cfg["resource"], service="robot-vision",
                        registrations=chunk)
            token = hashlib.sha256(json.dumps([cfg["site"], args], sort_keys=True).encode()).hexdigest()
            path = pending / (token + ".json")
            if not path.exists():
                write_registry_json(path, args)

    for path in sorted(pending.glob("*.json")):
        try:
            record = json.loads(path.read_text())
            args = record.get("arguments", record)
            if (args.get("provider"), args.get("resource"), args.get("service")) != (
                    cfg["provider"], cfg["resource"], "robot-vision"):
                continue
            expected = args["registrations"]
            digest = hashlib.sha256(json.dumps([cfg["site"], args], sort_keys=True).encode()).hexdigest()
            if digest != path.stem:
                continue
            try:
                request_id = record.get("request_id", "vision-withdraw-" + digest)
                result = remote.call("cap.withdraw", args, request_id)
            except Exception as error:
                if (getattr(error, "status", None) == 410 and
                        str(error).strip() == "Receipt result retired; request will not execute again"):
                    # A retired receipt cannot answer a retry. The unchanged registration
                    # conditions also fence this new request if a successor has appeared.
                    next_id = "vision-withdraw-" + hashlib.sha256(request_id.encode()).hexdigest()
                    write_registry_json(path, {"arguments": args, "request_id": next_id})
                    continue
                # Only the process still holding the publisher lock may use the old
                # API. A replay, timeout, or authorization error cannot issue a blind withdrawal.
                missing = getattr(error, "status", None) in (400, 404) and str(error).strip() in (
                    "Unknown operation", "Unknown operation: cap.withdraw", "Invalid scoped-provider envelope")
                if (not legacy_fallback or not missing or
                        any(name not in registrations or registrations[name] is not None
                            or revision is not None for name, revision in expected.items())):
                    raise
                for name in expected:
                    found = remote.call("cap.discover", {"contract": name})
                    current = next((row for row in found["offers"] if
                                    (row.get("contract"), row.get("provider"), row.get("resource")) ==
                                    (name, cfg["provider"], cfg["resource"])), None)
                    if (current and current.get("service") == args["service"] and
                            current.get("registration") is None and current.get("state") != "offline"):
                        remote.call("cap.offer", offer(cfg, name, "offline"))
            else:
                completed = result.get("withdrawn", []) + result.get("superseded", [])
                if set(completed) != set(expected):
                    raise RuntimeError("Incomplete query withdrawal receipt")
            path.unlink()
        except Exception as error:
            print("Vision query withdrawal pending:", retry_diagnostic(error), file=sys.stderr, flush=True)


def reconcile_query_offers(remote, cfg, ready, registered, defined, advertised, registry, stopping, registrations=None, skip=()):
    """Publish each healthy query as soon as its own definition is confirmed."""
    retry = False
    if registrations is None:
        registrations = {}
    primary = {"robot.vision.metadata:1", "robot.vision.status:1"}
    for contract in sorted((ready | defined).difference(skip), key=lambda key: (key not in primary, key)):
        if stopping.is_set():
            break
        try:
            if contract in ready and contract not in registered:
                remote.call("cap.define", CONTRACTS[contract])
                if contract not in defined:
                    write_registered(registry, cfg, defined | {contract}, registrations)
                    defined.add(contract)
                registered.add(contract)
            state = "ready" if contract in ready else "offline"
            if advertised.get(contract) != state and not stopping.is_set():
                receipt = remote.call("cap.offer", offer(cfg, contract, state))
                revision = receipt.get("registration")
                if registrations.get(contract) != revision:
                    updated = registrations.copy()
                    updated[contract] = revision
                    write_registered(registry, cfg, defined, updated)
                    registrations[contract] = revision
                advertised[contract] = state
        except Exception as error:
            print("Vision query advertisement retry:", contract, retry_diagnostic(error),
                  file=sys.stderr, flush=True)
            retry = True
    return retry


def serve(cfg):
    cfg = runtime_config(cfg)
    os.umask(0o077)
    sys.path.insert(0, cfg["repo"])
    from biomerte.worker import ActionPool, Worker

    worker_state = Path(cfg["state"]) / "provider"
    worker_state.mkdir(mode=0o700, parents=True, exist_ok=True)
    worker_state.chmod(0o700)
    remote = Remote(cfg)
    from robot_sessions import RobotSessions
    remote.robot_sessions = RobotSessions(cfg["state"])
    from leased_streams import VisionStreams
    stream_options = {
        "sequence_path": worker_state / "stream-sequences.sqlite",
        "rear_resource": cfg["resource"] + ".rear" if "rear" in stream_profile(cfg, {})["camera_roles"][1:] else None,
    }
    if stream_profile(cfg, {}).get("motion_stream"):
        stream_options["motion_binding"] = (cfg["resource"] + ".motion", cfg["robot_id"])
    live_streams = VisionStreams(remote, cfg["socket"], cfg.get("stream_local_router_url"), **stream_options)
    client = VisionClient(cfg["socket"], cfg.get("health_timeout_seconds", 5))
    local = worker_offers(cfg)
    with open(worker_state / "worker.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        worker = Worker(str(worker_state / "worker.sqlite"), remote, local,
                        cfg.get("worker_timeout_seconds"))
        worker.stream_handler = live_streams.update
        resume_path = worker_state / "vision-stream-resume.json"
        resumed_session = None

        def resume_live_stream():
            nonlocal resumed_session
            # The hint carries identity only. The normal publisher still asks
            # the authority for its signed attachment before any payload.
            try:
                grant = json.loads(resume_path.read_text())
            except (OSError, ValueError):
                return
            if (isinstance(grant, dict) and grant.get("provider") == cfg["provider"]
                    and grant.get("contract") == "robot.vision.stream:1"
                    and grant.get("resource") == cfg["resource"]
                    and all(isinstance(grant.get(key), str) and grant[key] for key in ("id", "authority", "epoch"))
                    and type(grant.get("generation")) is int and grant["id"] != resumed_session):
                live_streams.update([grant], resume_hint=True)
                resumed_session = grant["id"]

        resume_live_stream()
        pool = ActionPool(worker, cfg["slots"])
        registry = worker_state / "registered-contracts.json"
        advertised, registered = {}, set()
        registrations = read_registrations(registry, cfg)
        # Old camera offers have been withdrawn during the C3 handoff. Forget
        # their local revisions so an offline advertisement cannot recreate them.
        from sensor_profile import requirement
        retired_optics = set()
        if cfg.get("model") == "lafvin-spider" and not stream_profile(cfg, {})["camera_roles"]:
            retired_optics = {name for name in CONTRACTS
                              if requirement(name) in ("camera", "camera_light", "camera_exposure")}
            if retired_optics.intersection(registrations):
                registrations = {name: rev for name, rev in registrations.items() if name not in retired_optics}
                write_registered(registry, cfg, registrations, registrations)
        pending_withdrawals = worker_state / "query-withdrawals"
        from robot_profiles import model_definition
        identity = {"robot_id": cfg.get("robot_id","rover"), "model": cfg.get("model","rover")}
        replacement = identity["robot_id"] == "rover" and bool(model_definition(Path(cfg["state"]), identity).get("gimbal"))
        if replacement:
            retired_opts = {"sonar", "imu", "radio", "ftm", "fixed_floor_contact"}
            retired = {name: revision for name,revision in registrations.items() if requirement(name) in retired_opts}
            if retired:
                withdraw_registered_queries(remote, cfg, retired, pending_withdrawals)
                registrations = {name: revision for name,revision in registrations.items() if name not in retired}
                write_registered(registry, cfg, registrations, registrations)
        defined = set(registrations)
        from query_publication import QueryPublications
        fast_queries = QueryPublications(remote, cfg, CONTRACTS, offer, write_registry_json, retry_diagnostic)
        def retire_query_revisions(revisions):
            withdraw_registered_queries(remote, cfg, revisions, pending_withdrawals)

        def remember_query(name, state, revision):
            if name in retired_optics:
                return
            if name not in defined or (revision is not None and registrations.get(name) != revision):
                updated = registrations.copy()
                if revision is not None:
                    updated[name] = revision
                write_registered(registry, cfg, defined | {name}, updated)
                defined.add(name)
                registrations.update(updated)
            advertised[name] = state
            registered.add(name)
        stopping = threading.Event()
        fresh = None
        if cfg.get('fresh_sensor_reads') is True:
            from fresh_observation import CONTRACTS as fresh_contracts
            from fresh_provider import ProviderSamples
            local_profile = {"robot_id": cfg.get("robot_id", "rover"), "model": cfg.get("model", "rover"),
                             "capabilities": sorted(fresh_contracts)}
            fresh = ProviderSamples(remote, client, cfg['resource'], supported_contracts(local_profile, cfg))
            worker.fresh_sample_handler = fresh.update

        def stop(_sig, _frame):
            stopping.set()
            pool.fence_completed.set()
            if fresh:
                fresh.stop()

        def advertise():
            retired_withdrawn=set()
            published_definitions = set()
            stream_offers_published = {}
            stream_offline_confirmation = set()
            relay_definitions = json.loads((HERE / "rover-relay-contracts.json").read_text())
            stream_definition = {"name": "robot.vision.stream", "version": 1, "inputs": {}, "outputs": {},
                "description": "Continuous processed frames, pose and telemetry under a persistent native lease"}

            def define_once(spec):
                key = (spec["name"], spec["version"])
                if key not in published_definitions:
                    remote.call("cap.define", spec)
                    published_definitions.add(key)

            # Registration and health may need remote round trips. They must
            # not block the worker inbox or an already leased live stream.
            while not stopping.is_set():
                phase = "native health"
                try:
                    endpoint_gone = False
                    try:
                        status = client.query("robot.vision.status", {"provider_only": True})
                        ready = supported_contracts(status, cfg)
                        if "robot.descriptor:1" in ready:
                            previous = cfg.get("robot_descriptor", {})
                            if time.time()-previous.get("observed_at", 0) >= 15:
                                cfg["robot_descriptor"] = client.query("robot.descriptor", {})
                                advertised.pop("robot.descriptor:1", None)
                    except ServiceError as error:
                        # A busy/late health reply is unknown, not provider loss.
                        # Only a confirmed missing endpoint or unsafe socket
                        # withdraws offers; explicit service status still governs.
                        missing = isinstance(error.__cause__, (FileNotFoundError, ConnectionRefusedError))
                        if missing and vision_service_has_custody(cfg["state"]):
                            # Retain the acquisition while the native service drains its checkpoint.
                            raise
                        if missing or error.code == "unsafe_socket":
                            endpoint_gone = True
                            status = {}
                            ready = set()
                        else:
                            raise
                    # These records are durable. Separate health sampling from
                    # writes so stable cameras don't contend for controller admission.
                    retry = False
                    try:
                        phase = "stream definition"
                        define_once(stream_definition)
                        if stream_profile(cfg, status).get("motion_stream"):
                            define_once({"name":"robot.motion.stream", "version":1, "inputs":{}, "outputs":{},
                                         "description":"Leased Spider motion commands, calibration and acknowledgements"})
                        if stopping.is_set():return
                        session_name = "robot.session.control:1"
                        if (session_name in ready or status.get("paired_drive_configured") or
                                cfg["resource"]+".session" in stream_offers_published):
                            define_once(CONTRACTS[session_name])
                            session_offer = offer(cfg, session_name, "ready" if session_name in ready else "offline")
                            publish_stream_offer(remote, session_offer, stream_offers_published, stream_offline_confirmation)
                            ready.discard(session_name)
                        phase = "stream offer"
                        if not (status.get("state") == "stopping" and vision_service_has_custody(cfg["state"])):
                            for value in stream_offers(cfg, status):
                                if endpoint_gone:
                                    stream_offline_confirmation.add(value["resource"])
                                publish_stream_offer(remote, value, stream_offers_published, stream_offline_confirmation)
                    except Exception as error:
                        print("Vision advertisement retry:", phase, retry_diagnostic(error), file=sys.stderr, flush=True)
                        retry = True
                    held = set()
                    if pending_withdrawals.exists() and not stopping.is_set():
                        withdraw_registered_queries(remote, cfg, {}, pending_withdrawals)
                        for page in pending_withdrawals.glob("*.json"):
                            entry = json.loads(page.read_text())
                            held.update(entry.get("arguments",entry).get("registrations",{}))
                    # Only withdraw previously registered queries. FTM-only receivers
                    # have no RSSI implementation to enroll as an offline offer.
                    states = {name: "ready" if name in ready else "offline" for name in (ready | defined) - held}
                    result = fast_queries.reconcile(states, registrations, advertised, remember_query, stopping,
                                                    retire_query_revisions)
                    if result is None:
                        result = reconcile_query_offers(remote, cfg, ready, registered, defined,
                                                        advertised, registry, stopping, registrations,
                                                        skip=held | fast_queries.pending_names())
                    retry = retry or result
                    phase = "query and relay registry"
                    for spec in ([] if replacement else relay_definitions):
                        if stopping.is_set():return
                        define_once(spec)
                    if stopping.is_set():return
                    profile = stream_profile(cfg, status)
                    if ((replacement or profile.get("motion_stream")) and "rear" not in profile["camera_roles"] and
                            "rear" not in retired_withdrawn):
                        prior = stream_offer(cfg, {})
                        prior["resource"] += ".rear"
                        prior["configuration"]["camera_id"] = "rear"
                        # Withdraw only a previously registered stream. Record completion across restarts.
                        marker = worker_state / "retired-rear-stream.json"
                        if not marker.exists():
                            snapshot = remote.call("cap.registrations", {
                                "provider":cfg["provider"], "resource":prior["resource"], "service":"robot-vision",
                                "contracts":[prior["contract"]]})
                            entry = snapshot["registrations"][0]
                            if entry.get("registration") and entry.get("state") != "offline":
                                remote.call("cap.withdraw", {"provider":cfg["provider"], "resource":prior["resource"],
                                    "service":"robot-vision", "registrations":{prior["contract"]:entry["registration"]}})
                            write_registry_json(marker, {"resource":prior["resource"]})
                        retired_withdrawn.add("rear")
                    stopping.wait(5 if retry else cfg.get("health_seconds", 10))
                except Exception as exc:
                    print("Vision advertisement retry:", phase, retry_diagnostic(exc), file=sys.stderr, flush=True)
                    stopping.wait(5)

        def reconcile_receipts():
            # A timeout for an old result must not delay polling a current
            # vision fence or joining a live stream. Use this thread's own DB
            # connection and let the main worker run durable cleanup jobs.
            recovery_worker = Worker(str(worker_state / "worker.sqlite"), remote, local,
                                     cfg.get("worker_timeout_seconds"))
            try:
                while not stopping.is_set():
                    recovery_worker.recover_result_acknowledgements(limit=1, cleanup=False)
                    stopping.wait(cfg.get("poll_seconds", 2))
            finally:
                recovery_worker.db.close()

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        publisher = threading.Thread(target=advertise, name="vision-advertisement", daemon=True)
        recovery = threading.Thread(target=reconcile_receipts, name="vision-receipt-recovery", daemon=True)
        publisher.start()
        recovery.start()
        try:
            while not stopping.is_set():
                try:
                    resume_live_stream()
                    worker.once(pool, reconcile_receipts=False)
                    pool.fence_completed.wait(cfg.get("poll_seconds", 2))
                    pool.fence_completed.clear()
                except Exception as exc:
                    # Request/image bytes and gateway credential errors never enter logs.
                    print("Vision provider retry:", retry_diagnostic(exc), file=sys.stderr, flush=True)
                    stopping.wait(5)
        finally:
            stopping.set()
            publisher.join()
            recovery.join()
            try:
                withdraw_unavailable_streams(remote, cfg, client)
                fast_queries.stop(remember_query, retire_query_revisions)
                retiring = {name: registrations.get(name) for name in defined - fast_queries.unclaimed}
                withdraw_registered_queries(remote, cfg, retiring, pending_withdrawals, legacy_fallback=True)
            finally:
                live_streams.close()
                pool.executor.shutdown(wait=True)
                worker.db.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("serve", "execute"))
    parser.add_argument("--state", default=str(DEFAULT_STATE))
    parser.add_argument("--contract", choices=tuple(CONTRACTS))
    args = parser.parse_args(argv)
    if args.mode == "execute" and args.contract is None:
        parser.error("execute requires --contract")
    cfg = load_config(args.state)
    if args.mode == "serve":
        serve(cfg)
        return 0
    try:
        action = json.load(sys.stdin)
        action["contract"] = args.contract
        output = execute(action, cfg, Remote(cfg))
    except ServiceError as exc:
        error = {"code": exc.code, "message": exc.message}
        if (exc.code in ("service_unavailable", "invalid_response", "response_too_large")
                and args.contract in MUTATING_CONTRACTS):
            error.update(effect="unknown", next_action="Inspect current state before a new mutation request.")
        # A handled query error is a completed transport operation. The shared Worker
        # reserves nonzero exits for genuinely uncertain adapter execution.
        json.dump({"result": {"error": error}}, sys.stdout)
        return 0
    json.dump(output, sys.stdout, allow_nan=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
