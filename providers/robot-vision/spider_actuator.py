"""Independent SpiderBot actuator ingress on its robot's sensor listener."""
import asyncio
import json
import time

from robot_motion import ACTUATOR_IDLE_S, capture_binding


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


async def admit_actuator(receiver, socket):
    from websockets.exceptions import ConnectionClosed
    previous = receiver.actuator_socket
    if previous is not None:
        # Probe only on a competing authenticated connection. A power cut
        # can leave the original TCP socket established on the listener.
        try:
            async with asyncio.timeout(ACTUATOR_IDLE_S):
                pong = await previous.ping()
                await pong
        except (TimeoutError, ConnectionClosed):
            if receiver.actuator_socket is previous:
                previous.transport.abort()
            elif receiver.actuator_socket is not None:
                await socket.close(1013, "Actuator session already connected")
                return False
        else:
            await socket.close(1013, "Actuator session already connected")
            return False
    receiver.actuator_socket = socket
    return True


async def receive(receiver, socket, clock):
    from websockets.exceptions import ConnectionClosed
    if not await admit_actuator(receiver, socket):
        return
    boot_session = None
    previous = last_capture = last_device_clock = -1
    pending_clock = None
    next_clock = 0
    receiver.control.clock = clock
    receiver.control.packet = None
    receiver.control.notify()
    robot_id = receiver.stream.service.config["robot"]["id"]
    source = receiver.config["actuator_receiver_id"]
    metrics = {"state": "awaiting_clock", "packets": 0, "receiver_id": source}
    receiver.diagnostic(actuator=metrics.copy())
    try:
        while receiver.actuator_socket is socket:
            now = time.monotonic()
            if now >= next_clock:
                if pending_clock is None:
                    pending_clock = (str(time.monotonic_ns()), now)
                probe = {"type": "clock", "id": pending_clock[0]}
                datagrams = getattr(receiver, "datagrams", None)
                if datagrams is not None:
                    active = datagrams.active()
                    probe["state_datagrams"] = "receiving" if active else "available"
                    metrics.update(datagram_active=active, datagram_packets=datagrams.packets,
                                   datagram_commands=datagrams.commands)
                    receiver.diagnostic(actuator=metrics.copy())
                await socket.send(json.dumps(probe))
                next_clock = now + 1
            try:
                raw = await asyncio.wait_for(socket.recv(), min(1, max(.001, next_clock - now)))
            except asyncio.TimeoutError:
                continue
            if receiver.actuator_socket is not socket:
                break
            if not isinstance(raw, str) or len(raw) > 16384:
                raise ValueError("invalid_actuator_message")
            packet = json.loads(raw)
            received = time.monotonic()
            if packet.get("type") == "clock":
                if pending_clock and pending_clock[0] == packet.get("id"):
                    if ((boot_session and packet["boot_id"] != boot_session[1]) or
                            type(packet.get("served_monotonic_us")) is not int or
                            packet["served_monotonic_us"] < last_device_clock):
                        raise ValueError("actuator_clock_reset")
                    clock.observe(packet["boot_id"], pending_clock[1], received,
                                  packet["received_monotonic_us"], packet["served_monotonic_us"])
                    last_device_clock = packet["served_monotonic_us"]
                    metrics["clock_round_trip_s"] = received - pending_clock[1]
                    pending_clock = None
                continue
            current = validate_tick(packet, source, robot_id)
            seq = packet["stream_sequence"]
            if (boot_session and boot_session != current) or seq <= previous:
                raise ValueError("actuator_session_changed_or_replayed")
            if packet["capture_monotonic_us"] < last_capture:
                raise ValueError("actuator_clock_reset")
            previous, boot_session, last_capture = seq, current, packet["capture_monotonic_us"]
            metrics.update(packets=metrics["packets"] + 1, last_sequence=seq,
                           boot_id=current[1], session=current[2])
            if packet.get("feedback_transport") != "latest_state_v1":
                await socket.send(json.dumps({"type": "actuator_ack", "session": current[2], "sequence": seq}))
            if receiver.actuator_socket is not socket:
                break
            latest = receiver.control.packet
            if latest and current == receiver.control.binding and seq <= latest["stream_sequence"]:
                continue
            if clock.boot != packet["boot_id"]:
                receiver.diagnostic(actuator=metrics.copy())
                continue
            interval = clock.capture_interval(packet, received)
            packet["host_received_monotonic_s"] = received
            receiver.control.observe(packet, interval)
            metrics.update(state="streaming", capture_age_lower_s=received - interval[1],
                           capture_age_upper_s=received - interval[0],
                           clock_uncertainty_s=interval[1] - interval[0])
            receiver.diagnostic(actuator=metrics.copy())
            receiver.stream.publish_actuator(packet, interval)
    except ConnectionClosed as exc:
        metrics.update(close_code=exc.rcvd.code if exc.rcvd else None)

    except (ValueError, KeyError) as exc:
        metrics["last_error"] = str(exc)[:100]
        await socket.close(1008, "Invalid actuator sample or clock")
    finally:
        if receiver.actuator_socket is socket:
            receiver.control.clock = None
            receiver.actuator_socket = None
            receiver.control.notify()
            metrics["state"] = "disconnected"
            receiver.diagnostic(actuator=metrics.copy())
