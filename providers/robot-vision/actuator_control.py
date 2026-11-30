"""Local command channel owned by the authenticated actuator connection."""
import asyncio
import json
import math
import os
import socket
import stat
import time
from contextlib import asynccontextmanager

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
        self.clock = self.packet = self.interval = None
        self.binding, self.sequence = None, 0
        self.lock = asyncio.Lock()
        self.subscribers = set()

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
        return {**self.identity, "status_observed_monotonic_s": now,
                "availability": "available" if current else "unavailable",
                "motion": packet["spider_motion"] if packet and 0 <= age <= ACTUATOR_IDLE_S else None,
                "motion_sample_fresh": bool(packet and 0 <= now - self.interval[0] <= MAX_SAMPLE_AGE_S),
                "capture_age_lower_s": now - self.interval[1] if packet else None,
                "capture_age_upper_s": now - self.interval[0] if packet else None,
                "receive_age_s": age, "command_route_ready": current and command_ready(packet, "walk")}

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
            desired = validate_intent(inputs, self.identity, self.control)
            if not current or not command_ready(packet, desired["mode"]):
                return {**self.identity, "availability": "unavailable", "reason": "actuator_connection_required"}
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
            await asyncio.wait_for(self.receiver.actuator_socket.send(body), end-now)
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
