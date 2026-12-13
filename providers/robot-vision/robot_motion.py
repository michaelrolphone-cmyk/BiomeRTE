"""Short-lived, robot-bound commands for an authenticated spider sensor socket."""
import hashlib
import hmac
import json
import math
import queue
import re
import time

COMMAND = "robot.motion.command"
STATUS = "robot.motion.status"
WIRE = "spider_command.v1"
PLACEMENT_WIRE = "spider_command.v2"
MAX_SAMPLE_AGE_S = .15
ACTUATOR_IDLE_S = 2.
LEASE_US = 400000


def validate_intent(inputs, identity, control):
    if "controller_fence" not in inputs:
        return _validate_intent(inputs, identity, control)
    from robot_sessions import placement_key
    inputs = dict(inputs)
    placement = inputs.pop("controller_fence")
    if placement_key(placement) is None:
        raise ValueError("invalid_controller_fence")
    return dict(_validate_intent(inputs, identity, control), controller_fence=placement)


def _validate_intent(inputs, identity, control):
    allowed = {"robot_id", "mode", "action", "angles_deg", "duration_ms", "stance_mask", "offsets_deg", "cycle_target", "cycle_start"}
    if set(inputs) - allowed or inputs.get("robot_id") != identity["robot_id"]:
        raise ValueError("motion_robot_identity_required")
    mode, action = inputs.get("mode"), inputs.get("action")
    if mode in ("named", "motion_bank") and identity["robot_id"] == "spider":
        pattern = (r"[a-z][a-z0-9_]{0,14}" if mode == "named" else
                   r"factory|rollback|[bc]\.[0-9a-f]{8}|d\.[0-9a-f]{8}\.[0-9a-f]{8}\.(?:[0-9a-f]{2}){1,320}")
        if (set(inputs) != {"robot_id", "mode", "action"} or not isinstance(action, str)
                or not re.fullmatch(pattern, action)):
            raise ValueError("invalid_motion_bank_request")
        return {"mode": mode, "action": action}
    if (not isinstance(mode, str) or not isinstance(action, str) or
            action not in control["modes"].get(mode, ())):
        raise ValueError("unknown_motion_mode_or_action")
    additional = set(inputs) - {"robot_id", "mode", "action"}
    if mode == "walk" and additional == {"cycle_target", "cycle_start"}:
        target = inputs["cycle_target"]
        if type(target) is not int or not 0 <= target < 2**32 or type(inputs["cycle_start"]) is not bool:
            raise ValueError("invalid_gait_cycle_target")
        return {"mode": "walk_counted_start" if inputs["cycle_start"] else "walk_counted_renew",
                "action": action, "cycle_target": target}
    if mode == "calibration":
        from spider_actuator import valid_offsets
        if additional != {"offsets_deg"} or not valid_offsets(inputs["offsets_deg"]):
            raise ValueError("invalid_actuator_calibration")
        return {"mode": mode, "action": action, "offsets_deg": list(inputs["offsets_deg"])}
    if mode != "joint_pose":
        if additional:
            raise ValueError("unexpected_motion_fields")
        return {"mode": mode, "action": action}
    angles, duration = inputs.get("angles_deg"), inputs.get("duration_ms")
    stance = inputs.get("stance_mask", 0)
    constraints = control["joint_pose"]
    if (not isinstance(angles, list) or len(angles) != 8 or
            any(type(a) is not int or not lo <= a <= hi
                for a, lo, hi in zip(angles, constraints["min_deg"], constraints["max_deg"])) or
            type(duration) is not int or not constraints["duration_ms"][0] <= duration <= constraints["duration_ms"][1] or
            type(stance) is not int or not 0 <= stance <= 15):
        raise ValueError("invalid_joint_pose")
    return {"mode": mode, "action": action, "angles_deg": list(angles),
            "duration_ms": duration, "stance_mask": stance}


def capture_binding(packet):
    motion = packet.get("spider_motion")
    if not isinstance(motion, dict):
        return None
    session = motion.get("session")
    if (motion.get("enabled") is not True or not isinstance(session, str) or len(session) != 16
            or any(c not in "0123456789abcdef" for c in session)):
        return None
    return packet["receiver_id"], packet["boot_id"], session


def command_ready(packet, mode, placement=None, action=None):
    motion = packet["spider_motion"]
    if placement is None and mode not in ("route", "stop") and motion.get("controller_placement_managed") is True:
        return False
    if placement is not None and (packet.get("type") != "spider_actuator.v1" or
                                  motion.get("controller_placement_v1") is not True):
        return False
    ready = motion.get("actuator_ready") if packet.get("type") == "spider_actuator.v1" else motion.get("uart_ready")
    if mode in ("motion_bank", "named"):
        if (placement is None or type(motion.get("motion_bank_v1")) is not int
                or motion.get("state") != 0):
            return False
        if mode == "named" and action not in motion.get("motion_names", []):
            return False
    if mode in ("walk_counted_start","walk_counted_renew") and motion.get("bounded_walk_cycles_v1") is not True:
        return False
    if mode == "gait" and motion.get("timed_gaits") is not True:
        return False
    if mode == "carpet_gait" and motion.get("carpet_gait_v2") is not True:
        if motion.get("carpet_gait_v1") is not True or action not in (None, "forward", "backward"):
            return False
    return (mode == "origin" or ready is True) and (
        mode != "joint_pose" or motion.get("joint_pose_available") is True)


def sign(packet, desired, sequence, secret, *, issued=None, expires=None):
    binding = capture_binding(packet)
    if binding is None or not 0 < sequence < 2**32:
        raise ValueError("invalid_motion_binding")
    receiver, _, session = binding
    if issued is None:
        issued = packet["capture_monotonic_us"]
    if expires is None:
        expires = issued + LEASE_US
    placement = desired.get("controller_fence")
    wire = PLACEMENT_WIRE if placement is not None else WIRE
    result = {"type": wire, "session": session, "receiver_id": receiver, "sequence": sequence,
              **desired, "issued_monotonic_us": issued, "expires_monotonic_us": expires}
    fields = [wire, session, receiver, sequence, desired["mode"], desired["action"], issued, expires]
    if desired["mode"] in ("walk_counted_start","walk_counted_renew"):
        fields.append(desired["cycle_target"])
    if desired["mode"] in ("joint_pose", "factory_frame"):
        fields += [desired["duration_ms"], desired["stance_mask"], ",".join(map(str, desired["angles_deg"]))]
    if desired["mode"] == "calibration":
        fields.append(",".join(map(str, desired["offsets_deg"])))
    if placement is not None:
        fields += [placement["service_id"], placement["boot_epoch"], placement["grant_generation"]]
    result["signature"] = hmac.new(secret.encode(), "\n".join(map(str, fields)).encode(), hashlib.sha256).hexdigest()
    return result


def request(service, operation, inputs, deadline=None):
    if deadline is not None and (type(deadline) not in (float, int) or not math.isfinite(deadline)):
        raise ValueError("invalid_deadline")
    stream = service.sensor_ticks
    receiver = getattr(stream, "push", None)
    from spider_actuator import configured
    direct = configured(getattr(receiver, "config", None))
    if direct:
        from actuator_control import query
        return query(service.state_dir / "motion.sock", operation, inputs, deadline)
    session_scope = {}
    if operation == COMMAND and hasattr(service, "robot_sessions"):
        session_scope = {key: inputs[key] for key in ("session_id", "generation", "controller_fence") if key in inputs}
        inputs = service.robot_sessions.allow_motion(inputs)
    snapshot = stream._push_snapshot
    outbox = getattr(receiver, "motion_outbox", None)
    packet, interval = snapshot if snapshot else ({}, None)
    binding = capture_binding(packet)
    now = time.monotonic()
    fresh = bool(binding and interval and 0 <= now-interval[0] <= MAX_SAMPLE_AGE_S)
    identity = service.robot_identity
    if operation == STATUS:
        return {**identity, "availability": "available" if fresh else "unavailable",
                "motion": packet.get("spider_motion") if fresh else None,
                "command_route_ready": fresh and outbox is not None and command_ready(packet, "route")}
    desired = validate_intent(inputs, identity, service.robot_definition["control"])
    if not fresh or outbox is None or not command_ready(packet, desired["mode"], desired.get("controller_fence"), desired["action"]):
        return {**identity, "availability": "unavailable", "reason": "fresh_motion_socket_required"}
    try:
        admission_deadline = min(deadline if deadline is not None else math.inf, now + MAX_SAMPLE_AGE_S)
        if admission_deadline <= now:
            raise ValueError("expired_intent")
        outbox.put_nowait((binding, desired, admission_deadline, deadline, session_scope))
    except queue.Full:
        return {**identity, "availability": "unavailable", "reason": "motion_command_pending"}
    return {**identity, "availability": "available", "delivery": "queued"}


async def deliver(socket, outbox, packet, interval, secret, last, sessions=None):
    try:
        binding, desired, deadline, source_expiry, *scope = outbox.get_nowait()
    except queue.Empty:
        return last
    current = capture_binding(packet)
    now = time.monotonic()
    if (current != binding or now > deadline or now-interval[0] > MAX_SAMPLE_AGE_S or
            not command_ready(packet, desired["mode"], desired.get("controller_fence"), desired["action"])):
        return last
    accepted = packet["spider_motion"].get("last_accepted_sequence")
    if type(accepted) is not int or not 0 <= accepted < 2**32-1:
        return last
    sequence = max(accepted, last[1] if last[0] == binding else 0) + 1
    if sequence >= 2**32:
        return last
    issued = packet["capture_monotonic_us"]
    expires = issued + LEASE_US
    if source_expiry is not None:
        expires = min(expires, issued + int((source_expiry - interval[1]) * 1e6))
        if expires <= issued:
            return last
    async def send(expiry):
        if expiry > issued:
            await socket.send(json.dumps(sign(packet, desired, sequence, secret, issued=issued, expires=expiry)))
    if sessions is None:
        await send(expires)
    else:
        try:
            with sessions.motion_guard({**desired, **(scope[0] if scope else {})}) as (_, limit):
                if limit is not None:
                    expires = min(expires, issued + int((limit - interval[1]) * 1e6))
                if expires <= issued:
                    return last
                await send(expires)
        except ValueError:
            return last
    return binding, sequence
