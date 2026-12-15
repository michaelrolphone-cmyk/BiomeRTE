"""Local command channel owned by the authenticated actuator connection."""
import asyncio
import json
import math
import os
import socket
import stat
import time
import zlib
import re
from contextlib import asynccontextmanager

from websockets.exceptions import ConnectionClosed
from spider_factory_routines import routine_modes
from robot_motion import (ACTUATOR_IDLE_S, COMMAND, LEASE_US, MAX_SAMPLE_AGE_S, STATUS,
                          capture_binding, command_ready, sign, validate_intent)


def check_socket(path):
    directory = path.parent.stat()
    endpoint = path.lstat()
    if (directory.st_uid != os.getuid() or directory.st_mode & 0o077 or
            endpoint.st_uid != os.getuid() or endpoint.st_mode & 0o077 or
            not stat.S_ISSOCK(endpoint.st_mode)):
        raise OSError("unsafe_actuator_socket")


def query(path, operation, inputs, deadline=None):
    """The provider and ingress share the Mac's monotonic clock."""
    if deadline is None and operation == COMMAND:
        deadline = time.monotonic() + LEASE_US / 1e6
    payload = json.dumps(dict(operation=operation, inputs=inputs, deadline=deadline),
                         allow_nan=False, separators=(",", ":")).encode() + b"\n"
    check_socket(path)
    timeout = 1 if deadline is None else min(1, deadline - time.monotonic())
    if timeout <= 0:
        raise ValueError("expired_intent")
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(timeout)
        client.connect(str(path))
        client.sendall(payload)
        with client.makefile("rb") as reader:
            raw = reader.readline(65537)
    if not raw.endswith(b"\n") or len(raw) > 65536:
        raise OSError("invalid_actuator_reply")
    reply = json.loads(raw)
    if "error" in reply:
        raise ValueError(reply["error"])
    return reply["result"]


async def feedback(path):
    """Yield current snapshots when the dedicated actuator socket changes."""
    check_socket(path)
    reader, writer = await asyncio.open_unix_connection(str(path), limit=65536)
    try:
        writer.write(b'{"operation":"subscribe","inputs":{}}\n')
        await writer.drain()
        while raw := await reader.readline():
            yield json.loads(raw)
    finally:
        writer.close()
        await writer.wait_closed()


class ActuatorControl:
    def __init__(self, receiver, identity, control, enabled):
        self.receiver, self.identity, self.control = receiver, identity, control
        self.enabled = enabled
        state = getattr(getattr(getattr(receiver, "stream", None), "service", None), "state_dir", None)
        from robot_sessions import RobotSessions
        self.sessions = RobotSessions(state) if state is not None else None
        self.clock = self.packet = self.interval = None
        self.binding, self.sequence = None, 0
        self.lock = asyncio.Lock()
        self.subscribers = set()
        self.routines = routine_modes(identity, control)
        self.legacy_routines = [name for name, frames in self.routines.items()
                                if all(frame["mode"] == "joint_pose" for frame in frames)]
        self.bank_task = self.transfer = None
        self.routine_task = self.routine_progress = None

    def observe(self, packet, interval):
        binding = capture_binding(packet)
        if self.binding != binding:
            self.binding, self.sequence = binding, 0
        self.packet, self.interval = packet, interval
        self.notify()

    def current(self, now):
        packet, clock = self.packet, self.clock
        if (self.receiver.actuator_socket is None or not packet or not self.enabled or
                not clock or clock.boot != packet["boot_id"] or clock.bounds is None or
                clock.observed is None or clock.observed > now):
            return False
        lower, upper = clock.offset_bounds(now + LEASE_US / 1e6)
        return upper - lower < LEASE_US / 1e6

    def status(self, now):
        packet = self.packet
        age = now - packet["host_received_monotonic_s"] if packet else None
        current = self.current(now)
        motion = None
        if packet and 0 <= age <= ACTUATOR_IDLE_S:
            motion = packet["spider_motion"]
            if self.transfer and (self.transfer["state"] != "active" or
                                  self.transfer["id"] == motion.get("motion_bank_v1")):
                motion = {**motion, "bank_transfer": self.transfer.copy()}
            if self.routines:
                motion = {**motion, "available_routines": self.available_routines(motion),
                          "routine": self.routine_progress}
        return {**self.identity, "status_observed_monotonic_s": now,
                "availability": "available" if current else "unavailable",
                "motion": motion,
                "motion_sample_fresh": bool(packet and 0 <= now - self.interval[0] <= MAX_SAMPLE_AGE_S),
                "capture_age_lower_s": now - self.interval[1] if packet else None,
                "capture_age_upper_s": now - self.interval[0] if packet else None,
                "receive_age_s": age, "command_route_ready": current and command_ready(packet, "route")}

    def notify(self):
        for event in self.subscribers:
            event.set()

    async def subscribe(self, reader, writer):
        event = asyncio.Event()
        event.set()
        self.subscribers.add(event)
        peer_closed = asyncio.create_task(reader.read(1))
        try:
            while not peer_closed.done():
                changed = asyncio.create_task(event.wait())
                try:
                    await asyncio.wait((peer_closed, changed), return_when=asyncio.FIRST_COMPLETED)
                finally:
                    changed.cancel()
                    await asyncio.gather(changed, return_exceptions=True)
                if peer_closed.done():
                    break
                event.clear()
                writer.write(json.dumps(self.status(time.monotonic()), allow_nan=False).encode() + b"\n")
                await writer.drain()
        finally:
            self.subscribers.discard(event)
            peer_closed.cancel()
            await asyncio.gather(peer_closed, return_exceptions=True)

    async def request(self, operation, inputs, deadline):
        if not isinstance(inputs, dict) or operation not in (STATUS, COMMAND):
            raise ValueError("invalid_motion_request")
        if deadline is not None and (type(deadline) not in (int, float) or not math.isfinite(deadline)):
            raise ValueError("invalid_deadline")
        async with self.lock:
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                raise ValueError("expired_intent")
            packet, clock = self.packet, self.clock
            current = self.current(now)
            if operation == STATUS:
                return self.status(now)
            source_inputs = inputs
            if self.sessions is not None:
                inputs = self.sessions.allow_motion(source_inputs)
            frames = None
            if inputs.get("mode") == "motion_bank" and self.routine_task is not None:
                raise ValueError("routine_in_progress")
            transfer = None
            if (inputs.get("mode") == "motion_bank" and isinstance(inputs.get("action"), str)
                    and inputs["action"].startswith("install.")):
                payload = inputs["action"][8:]
                if not re.fullmatch(r"(?:[0-9a-f]{2}){302,5412}", payload):
                    raise ValueError("invalid_bank_size_or_encoding")
                data = bytes.fromhex(payload)
                if not data.startswith(b"MB01") or (len(data)-292) % 10:
                    raise ValueError("invalid_bank_format")
                transfer = data
                inputs = dict(inputs, action=f"b.{zlib.crc32(data):08x}")
            if inputs.get("mode") == "routine" and current:
                name = inputs.get("action")
                if name == "wave":
                    name = "hello"
                    inputs = dict(inputs, action=name)
                if name in packet["spider_motion"].get("motion_names", []):
                    inputs = dict(inputs, mode="named")
            if inputs.get("mode") == "routine":
                name = inputs.get("action")
                if (set(inputs) - {"controller_fence"} != {"robot_id", "mode", "action"} or
                        inputs["robot_id"] != self.identity["robot_id"] or
                        not isinstance(name, str) or name not in self.routines):
                    raise ValueError("unknown_factory_routine")
                if not current or not command_ready(packet, "joint_pose", inputs.get("controller_fence")):
                    return {**self.identity, "availability": "unavailable", "reason": "actuator_connection_required"}
                if name not in self.available_routines(packet["spider_motion"]):
                    raise ValueError("factory_frames_require_actuator_update")
                frames = self.routines[name]
                if inputs.get("controller_fence") is not None:
                    frames = [dict(frame, controller_fence=inputs["controller_fence"]) for frame in frames]
                desired = frames[0]
            else:
                desired = validate_intent(inputs, self.identity, self.control)
            if not current or not command_ready(packet, desired["mode"], desired.get("controller_fence"), desired["action"]):
                return {**self.identity, "availability": "unavailable", "reason": "actuator_connection_required"}
            if self.bank_task is not None:
                self.bank_task.cancel()
                self.bank_task = None
                self.transfer["state"] = "interrupted"
            if self.routine_task is not None:
                self.routine_task.cancel()
                self.routine_task = self.routine_progress = None
            if self.sessions is not None:
                with self.sessions.motion_guard(source_inputs) as (_, limit):
                    if limit is not None:
                        deadline = min(limit, deadline if deadline is not None else limit)
                    reply = await self.send_frame(desired, time.monotonic(), deadline)
            else:
                reply = await self.send_frame(desired, now, deadline)
            if transfer is not None and reply.get("delivery") == "queued":
                self.transfer = {"id": zlib.crc32(transfer), "state": "staging", "bytes": 0}
                self.bank_task = asyncio.create_task(self.send_bank(
                    transfer, desired, source_inputs, reply["sequence"], self.binding, self.receiver.actuator_socket))
            if frames and reply.get("delivery") == "queued":
                self.routine_progress = {"name": name, "step": 1, "total": len(frames)}
                self.routine_task = asyncio.create_task(self.play_routine(frames, reply["sequence"], self.binding,
                                                                         self.receiver.actuator_socket))
            return reply

    async def send_bank(self, data, desired, source, sequence, binding, socket):
        """One Biome request, one controller placement, per-chunk device ACKs."""
        progress = self.transfer
        crc = progress["id"]
        changed = asyncio.Event()
        self.subscribers.add(changed)
        try:
            for offset in [*range(0, len(data), 320), len(data), None]:
                async with asyncio.timeout(ACTUATOR_IDLE_S):
                    while True:
                        changed.clear()
                        if self.binding != binding or self.receiver.actuator_socket is not socket:
                            raise ValueError("session changed")
                        motion = self.packet["spider_motion"]
                        ack = motion["last_acknowledged_sequence"]
                        if ack > sequence or motion["state"] != 0:
                            raise ValueError("transfer superseded")
                        if ack == sequence:
                            break
                        await changed.wait()
                if offset is None:
                    progress["state"] = "active" if motion["motion_bank_v1"] == crc else "unconfirmed"
                    return
                progress["bytes"] = offset
                action = (f"c.{crc:08x}" if offset == len(data) else
                          f"d.{crc:08x}.{offset:08x}." + data[offset:offset+320].hex())
                frame = dict(desired, action=action)
                async with self.lock:
                    if (self.bank_task is not asyncio.current_task() or self.binding != binding
                            or self.receiver.actuator_socket is not socket or not self.current(time.monotonic())):
                        raise ValueError("transfer interrupted")
                    if self.sessions is not None:
                        with self.sessions.motion_guard(source) as (_, limit):
                            reply = await self.send_frame(frame, time.monotonic(), limit)
                    else:
                        reply = await self.send_frame(frame, time.monotonic(), None)
                    if reply.get("delivery") != "queued":
                        raise ValueError("delivery failed")
                    sequence = reply["sequence"]
        except (TimeoutError, OSError, ConnectionClosed, ValueError, KeyError):
            progress["state"] = "unconfirmed"
        finally:
            self.subscribers.discard(changed)
            if self.bank_task is asyncio.current_task():
                self.bank_task = None
                self.notify()

    def available_routines(self, motion):
        if not motion.get("joint_pose_available"):
            return []
        if not motion.get("factory_frame_v1"):
            return self.legacy_routines
        overrides = motion.get("motion_names") or []
        return [name for name in self.routines if not name.startswith("factory_gait_")
                or name.removeprefix("factory_gait_") in overrides]

    async def play_routine(self, frames, sequence, binding, socket):
        changed = asyncio.Event()
        self.subscribers.add(changed)
        try:
            for index, frame in enumerate(frames):
                # The ESP interpolates the full commanded duration. Only an idle
                # report acknowledging this exact frame can advance the program.
                async with asyncio.timeout(frame["duration_ms"] / 1000 + ACTUATOR_IDLE_S):
                    while True:
                        changed.clear()
                        if (self.receiver.actuator_socket is not socket or self.binding != binding or
                                self.packet is None or self.sequence != sequence):
                            return
                        motion = self.packet["spider_motion"]
                        ack = motion["last_acknowledged_sequence"]
                        if ack > sequence or (ack == sequence and motion.get("control_source") == "infrared"):
                            return
                        if ack == sequence and motion.get("state") == 0 and motion.get("action") == "custom":
                            break
                        await changed.wait()
                if index + 1 == len(frames):
                    return
                async with self.lock:
                    now = time.monotonic()
                    if (self.binding != binding or self.receiver.actuator_socket is not socket or
                            self.sequence != sequence or not self.current(now) or
                            now - self.packet["host_received_monotonic_s"] > ACTUATOR_IDLE_S or
                            self.packet["spider_motion"].get("control_source") != "socket"):
                        return
                    if self.sessions is not None:
                        with self.sessions.motion_guard(frames[index + 1]):
                            reply = await self.send_frame(frames[index + 1], now, None)
                    else:
                        reply = await self.send_frame(frames[index + 1], now, None)
                    if reply.get("delivery") != "queued":
                        return
                    sequence = reply["sequence"]
                    self.routine_progress["step"] = index + 2
        except (TimeoutError, OSError, ConnectionClosed, ValueError):
            return
        finally:
            self.subscribers.discard(changed)
            if self.routine_task is asyncio.current_task():
                self.routine_task = self.routine_progress = None
                self.notify()

    async def send_frame(self, desired, now, deadline):
        packet, clock = self.packet, self.clock
        binding, socket = self.binding, self.receiver.actuator_socket
        end = min(deadline if deadline is not None else math.inf, now + LEASE_US / 1e6)
        # Host monotonic minus the upper clock offset is a lower bound on
        # device time. At expiry this bound makes late buffered bytes inert.
        lower, upper = clock.offset_bounds(end)
        issued = int((now - upper) * 1e6)
        expires = min(issued + LEASE_US, int((end - upper) * 1e6))
        if issued < 0 or expires <= (now - lower) * 1e6:
            return {**self.identity, "availability": "unavailable", "reason": "actuator_clock_uncertain"}
        sequence = max(self.sequence, packet["spider_motion"]["last_accepted_sequence"]) + 1
        if sequence >= 2**32:
            return {**self.identity, "availability": "unavailable", "reason": "actuator_sequence_exhausted"}
        self.sequence = sequence  # A timed-out send may already have written bytes.
        command = sign(packet, desired, sequence, self.receiver.config["motion_secret"],
                       issued=issued, expires=expires)
        body = json.dumps(command, separators=(",", ":"))
        datagrams = getattr(self.receiver, "datagrams", None)
        if datagrams is not None:
            datagrams.send_command(body)
        await asyncio.wait_for(socket.send(body), end-now)
        if self.binding != binding or self.receiver.actuator_socket is not socket:
            return {**self.identity, "availability": "unavailable", "reason": "actuator_session_changed"}
        return {**self.identity, "availability": "available", "delivery": "queued",
                "receiver_id": self.binding[0], "session": self.binding[2], "sequence": sequence}

    async def handle(self, reader, writer):
        try:
            async with asyncio.timeout(1):
                body = json.loads(await reader.readline())
            if body == {"operation": "subscribe", "inputs": {}}:
                await self.subscribe(reader, writer)
                return
            async with asyncio.timeout(1):
                try:
                    reply = {"result": await self.request(body["operation"], body["inputs"], body.get("deadline"))}
                except (KeyError, ValueError) as error:
                    reply = {"error": str(error)[:120]}
                writer.write(json.dumps(reply, allow_nan=False).encode() + b"\n")
                await writer.drain()
        except (ValueError, KeyError, TypeError, OSError, TimeoutError):
            pass
        finally:
            writer.close()
            await writer.wait_closed()


@asynccontextmanager
async def endpoint(receiver):
    path = receiver.stream.service.state_dir / "motion.sock"
    if path.is_socket():
        path.unlink()
    server = await asyncio.start_unix_server(receiver.control.handle, path=path, limit=16384)
    try:
        path.chmod(0o600)
        async with server:
            yield
    finally:
        path.unlink(missing_ok=True)
