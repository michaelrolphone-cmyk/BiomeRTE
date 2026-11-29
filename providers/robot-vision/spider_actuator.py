"""Independent SpiderBot actuator ingress on its robot's sensor listener."""
import asyncio
import json
import time

from robot_motion import capture_binding, deliver


def configured(config):
    return bool(config and config.get("actuator_receiver_id"))


def valid_offsets(values):
    return (isinstance(values, list) and len(values) == 8 and
            all(type(value) is int and -45 <= value <= 45 for value in values))


def validate_tick(packet, receiver_id, robot_id):
    if (not isinstance(packet, dict) or packet.get("type") != "spider_actuator.v1" or
            packet.get("robot_id") != robot_id or packet.get("receiver_id") != receiver_id or
            not isinstance(packet.get("boot_id"), str) or not 0 < len(packet["boot_id"]) <= 64 or
            type(packet.get("capture_monotonic_us")) is not int or packet["capture_monotonic_us"] < 0 or
            type(packet.get("stream_sequence")) is not int or packet["stream_sequence"] < 0):
        raise ValueError("invalid_actuator_identity_or_tick")
    binding = capture_binding(packet)
    if binding is None:
        raise ValueError("invalid_actuator_session")
    motion = packet["spider_motion"]
    for name in ("last_accepted_sequence", "last_acknowledged_sequence"):
        if type(motion.get(name)) is not int or not 0 <= motion[name] < 2**32:
            raise ValueError("invalid_actuator_sequence")
    calibration = motion.get("calibration")
    if not isinstance(calibration, dict) or not valid_offsets(calibration.get("offsets_deg")):
        raise ValueError("invalid_actuator_calibration")
    return binding


async def receive(receiver, socket, clock):
    from websockets.exceptions import ConnectionClosed
    if receiver.actuator_socket is not None:
        await socket.close(1013, "Actuator session already connected")
        return
    receiver.actuator_socket = socket
    boot_session = None
    previous = -1
    pending_clock = None
    next_clock = 0
    last_command = (None, 0)
    robot_id = receiver.stream.service.config["robot"]["id"]
    source = receiver.config["actuator_receiver_id"]
    try:
        while True:
            now = time.monotonic()
            if now >= next_clock:
                if pending_clock is None:
                    pending_clock = (str(time.monotonic_ns()), now)
                await socket.send(json.dumps({"type": "clock", "id": pending_clock[0]}))
                next_clock = now + 1
            raw = await asyncio.wait_for(socket.recv(), 2)
            if not isinstance(raw, str) or len(raw) > 16384:
                raise ValueError("invalid_actuator_message")
            packet = json.loads(raw)
            received = time.monotonic()
            if packet.get("type") == "clock":
                if pending_clock and pending_clock[0] == packet.get("id"):
                    clock.observe(packet["boot_id"], pending_clock[1], received,
                                  packet["received_monotonic_us"], packet["served_monotonic_us"])
                    pending_clock = None
                continue
            current = validate_tick(packet, source, robot_id)
            seq = packet["stream_sequence"]
            if (boot_session and boot_session != current) or seq <= previous:
                raise ValueError("actuator_session_changed_or_replayed")
            previous, boot_session = seq, current
            await socket.send(json.dumps({"type": "actuator_ack", "session": current[2], "sequence": seq}))
            if clock.boot != packet["boot_id"]:
                continue
            interval = clock.capture_interval(packet, received)
            receiver.stream.publish_actuator(packet, interval)
            last_command = await deliver(socket, receiver.motion_outbox, packet, interval,
                                         receiver.config["motion_secret"], last_command)
    except ConnectionClosed:
        pass
    except asyncio.TimeoutError:
        await socket.close(1008, "Actuator stream idle")
    finally:
        receiver.actuator_socket = None
