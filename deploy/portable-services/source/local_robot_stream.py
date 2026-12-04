"""Site transport for a robot whose private sensor and actuator sockets are on this host."""
import asyncio
from contextlib import asynccontextmanager
from functools import partial
import json
import math
import os
import stat
import struct
import time

from aiohttp import ClientConnectionError, ClientPayloadError, ClientSession, ClientTimeout, UnixConnector
from biomerte.stream_router import frame

MAX_RECORD = 16 * 1024 * 1024


def private_endpoint(directory, name):
    path = directory / name
    for entry in (directory, path):
        info = entry.lstat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise OSError("untrusted_robot_endpoint")
        if not (stat.S_ISDIR(info.st_mode) if entry == directory else stat.S_ISSOCK(info.st_mode)):
            raise OSError("invalid_robot_endpoint")
    return path


class LocalRobotStreams:
    formats_robot_records = True

    def __init__(self, directory, robot_id, resource, clock):
        self.directory, self.robot_id, self.resource = directory, robot_id, resource
        self.clock = clock

    async def start(self):
        from rover_wire import envelope
        self.envelope = envelope

    async def close(self):
        # Each authenticated subscriber owns its readers. Exiting its context closes them.
        pass

    def format_media(self, data, lane):
        header, = struct.unpack_from("!I", data)
        if not 0 < header <= len(data)-4:
            raise ValueError("invalid_robot_header")
        metadata = json.loads(data[4:4+header])
        payload = data[4+header:]
        if metadata.get("robot_id", self.robot_id) != self.robot_id:
            return None
        metadata["robot_id"] = self.robot_id
        if lane == "vision" and metadata.get("type") != "sensor_manifest":
            elapsed = time.monotonic() - metadata["processed_monotonic"]
            if not 0 <= elapsed <= 1:
                return None
            if isinstance(metadata.get("capture_age_upper_s"), (float, int)):
                metadata["capture_age_upper_s"] += elapsed
            metadata["type"] = "frame" if payload else "sensor_tick"
        return frame(self.envelope(metadata, self.resource), payload)

    async def media(self, lane):
        target = "/v1/live/map" if lane == "map" else "/v1/live"
        delay = .25
        while True:
            try:
                path = private_endpoint(self.directory, "vision.sock")
                async with ClientSession(connector=UnixConnector(path=str(path)),
                                         timeout=ClientTimeout(total=None)) as session:
                    async with session.get("http://localhost" + target) as response:
                        response.raise_for_status()
                        while True:
                            size, = struct.unpack("!I", await response.content.readexactly(4))
                            if not 4 <= size <= MAX_RECORD:
                                raise ValueError("invalid_robot_frame")
                            data = await response.content.readexactly(size)
                            record = await asyncio.to_thread(self.format_media, data, lane)
                            if record is not None:
                                delay = .25
                                yield record
            except (FileNotFoundError, ClientConnectionError, ClientPayloadError, asyncio.IncompleteReadError):
                # Keep the browser subscription and the other lane alive across
                # a vision service restart. Each new socket must pass the owner checks.
                await asyncio.sleep(delay)
                delay = min(5, delay * 2)

    @asynccontextmanager
    async def subscribe(self):
        readers = {lane: self.media(lane) for lane in ("vision", "map")}
        try:
            yield {lane: IteratorInbox(reader) for lane, reader in readers.items()}
        finally:
            await asyncio.gather(*(reader.aclose() for reader in readers.values()))

    @asynccontextmanager
    async def actuator(self):
        path = private_endpoint(self.directory, "motion.sock")
        reader, writer = await asyncio.open_unix_connection(str(path))
        try:
            yield reader, writer
        finally:
            writer.close()
            await writer.wait_closed()

    async def feedback(self):
        async with self.actuator() as (reader, writer):
            writer.write(b'{"operation":"subscribe","inputs":{}}\n')
            await writer.drain()
            while raw := await reader.readline():
                state = json.loads(raw)
                if state.get("robot_id") != self.robot_id:
                    raise ValueError("wrong_robot")
                age = state.get("capture_age_upper_s")
                observed = state.get("status_observed_monotonic_s")
                if type(age) in (float, int) and type(observed) in (float, int):
                    age += max(0, time.monotonic() - observed)
                yield dict(type="spider.motion", robot_id=self.robot_id, spider_motion=state.get("motion"),
                           command_route_ready=state.get("command_route_ready") is True,
                           capture_age_upper_s=age, observed_at_ms=int(time.time()*1000),
                           motion_sample_fresh=state.get("motion_sample_fresh") is True)

    @asynccontextmanager
    async def motion_updates(self):
        reader = self.feedback()
        try:
            yield IteratorInbox(reader)
        finally:
            await reader.aclose()

    async def zero_survey(self, body):
        from aiohttp import web
        path = private_endpoint(self.directory, "vision.sock")
        async with ClientSession(connector=UnixConnector(path=str(path)),
                                 timeout=ClientTimeout(total=4)) as client:
            async with client.post("http://localhost/v1/query", json={
                "operation": "robot.survey.zero",
                "inputs": {k: body[k] for k in ("world_id", "request_id", "robot_id")}
            }) as reply:
                value = await reply.json()
                return web.json_response(value, status=reply.status)

    async def bind_motion(self):
        from bounded_drive_owner import manual_controller_fence
        fence = await asyncio.to_thread(manual_controller_fence, self.directory / "robot-session.sqlite")
        return partial(self.motion_request, controller_fence=fence)

    async def motion_request(self, message, *, controller_fence=None):
        tag = message.get("id")
        if not isinstance(tag, str) or not 1 <= len(tag) <= 96:
            raise ValueError("invalid_request_id")
        if message.get("robot_id") != self.robot_id:
            raise ValueError("wrong_robot")
        kind = message.get("type")
        deadline = None
        if kind == "spider.status" and set(message) == {"robot_id","id","type"}:
            operation, inputs, timeout = "robot.motion.status", {}, 1
        elif kind == "spider.command":
            if {"controller_fence", "session_id", "generation"} & message.keys():
                raise ValueError("stream_cannot_assert_session_custody")
            now = self.clock.upper() if self.clock and self.clock.ready else time.time()
            issued, expires = message.get("issued_at_ms", now*1000), message.get("expires_at_ms")
            if not all(type(v) in (int,float) and math.isfinite(v) for v in (issued, expires)):
                raise ValueError("expired_intent")
            if not issued <= now * 1000 < expires <= issued + 1000:
                raise ValueError("expired_intent")
            timeout = expires / 1000 - now
            deadline = time.monotonic() + timeout
            operation = "robot.motion.command"
            inputs = {k:v for k,v in message.items() if k not in ("type","id","issued_at_ms","expires_at_ms")}
            # An emergency stop remains available on both managed and legacy boards.
            if controller_fence is not None and (inputs.get("mode"), inputs.get("action")) != ("stop", "none"):
                inputs["controller_fence"] = controller_fence
        else:
            raise ValueError("invalid_motion_request")
        try:
            async with asyncio.timeout(timeout), self.actuator() as (reader, writer):
                writer.write(json.dumps(dict(operation=operation, inputs=inputs, deadline=deadline),
                                        allow_nan=False).encode() + b"\n")
                await writer.drain()
                reply = json.loads(await reader.readline())
        except (OSError, TimeoutError, json.JSONDecodeError) as exc:
            raise ValueError("actuator_reply_unavailable") from exc
        if "error" in reply:
            raise ValueError(reply["error"])
        result = reply["result"]
        if result.get("robot_id") != self.robot_id:
            raise ValueError("wrong_robot")
        return dict(type="spider.result", robot_id=self.robot_id, id=tag, result=result)


class IteratorInbox:
    """Read each native subscription at the speed of its own WebSocket writer."""
    def __init__(self, reader):
        self.reader = reader

    async def get(self):
        return await anext(self.reader)
