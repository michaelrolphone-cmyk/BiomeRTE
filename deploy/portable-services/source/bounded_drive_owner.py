"""Local session handoff to the paired owner of a fenced device.outputs.stream."""
import asyncio
from contextlib import closing
import json
import math
import os
from pathlib import Path
import sqlite3
import time


CONTRACT = "device.outputs.stream:1"
SOCKET = "leased-drive.sock"


class DriveOwner:
    def __init__(self, rover, directory, robot_id, resource, masks):
        self.rover, self.directory = rover, Path(directory)
        self.robot_id, self.resource = robot_id, resource
        if (not isinstance(masks,dict) or set(masks) != {"forward","turn_left","turn_right"} or
                any(type(value) is not int or not 1 <= value <= 63 for value in masks.values()) or
                len(set(masks.values())) != 3):
            raise ValueError("invalid_bounded_drive_profile")
        self.allowed_masks = {0, *masks.values()}
        self.server = None
        if rover.resources.get(CONTRACT) != resource:
            raise ValueError("drive_resource_mismatch")
        self.path = self.directory / SOCKET
        self.custody = self.directory / "robot-session.sqlite"

    def authorize(self, mask, owner):
        if mask == 0:
            return
        if not self.custody.is_file():
            if owner is None:
                return
            raise ValueError("robot_session_unavailable")
        # A read-only operation on the provider's local custody database. A busy
        # or unavailable authority cannot grant movement.
        with closing(sqlite3.connect(self.custody.as_uri()+"?mode=ro", uri=True, timeout=.02)) as db:
            row = db.execute("SELECT lease,generation,opened,until,closed FROM custody WHERE slot=1").fetchone()
        live = row and not row[4] and row[2] <= time.time() < row[3]
        if owner is None:
            if live:
                raise ValueError("robot_session_held")
            return
        if not live or tuple(owner) != row[:2]:
            raise ValueError("robot_session_expired_or_superseded")
        return row[3]-time.time()

    def request(self, data):
        if data.get("robot_id") != self.robot_id or data.get("resource") != self.resource:
            raise ValueError("drive_resource_mismatch")
        if data.get("operation") == "status":
            power = getattr(self.rover, "drive_battery", None)
            motion = {"battery_percent": power[1]} if power and time.monotonic()-power[0] <= 1. else {}
            return dict(command_route_ready=self.rover.control_ready and self.rover.require_provider_ready,
                        availability="available",resource=self.resource,motion=motion)
        if data.get("operation") != "pulse":
            raise ValueError("invalid_drive_operation")
        owner = [data.get("session_id"), data.get("generation")]
        if not isinstance(owner[0],str) or not owner[0] or type(owner[1]) is not int:
            raise ValueError("active_robot_session_required")
        mask, deadline = data.get("mask"), data.get("deadline")
        if type(mask) is not int or mask not in self.allowed_masks or type(deadline) not in (int,float) or not math.isfinite(deadline):
            raise ValueError("invalid_bounded_drive_pulse")
        now = time.monotonic()
        remaining = deadline-now
        if not .020 <= remaining <= .250:
            raise ValueError("expired_or_unbounded_drive_pulse")
        custody_remaining = self.authorize(mask, owner)
        ttl = int(min(remaining,custody_remaining if custody_remaining is not None else remaining)*1000)
        if ttl < 20:
            raise ValueError("robot_session_expiring")
        receipt = self.rover.desired(mask, ttl, custody=owner)
        return dict(receipt,availability="available",delivery="queued",resource=self.resource)

    async def _handle(self, reader, writer):
        try:
            raw = await asyncio.wait_for(reader.readline(), .3)
            result = {"result": self.request(json.loads(raw))}
        except (OSError, ValueError, RuntimeError, sqlite3.Error, asyncio.TimeoutError) as exc:
            result = {"error": str(exc)[:128]}
        try:
            writer.write(json.dumps(result,allow_nan=False).encode()+b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async def start(self):
        info = self.directory.stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("private_robot_state_required")
        if self.path.is_socket():
            # asyncio.start_unix_server also removes a stale Unix socket. Preserve a
            # live owner's endpoint if two paired servers are started by accident.
            try:
                reader, writer = await asyncio.open_unix_connection(str(self.path))
            except ConnectionRefusedError:
                self.path.unlink(missing_ok=True)
            else:
                writer.close()
                await writer.wait_closed()
                raise ValueError("drive_owner_already_running")
        self.rover.require_provider_ready = True
        self.rover.control_ready = False
        self.rover.drive_guard = self.authorize
        self.server = await asyncio.start_unix_server(self._handle,str(self.path),limit=2048)
        self.path.chmod(0o600)

    async def close(self):
        if self.server:
            self.server.close()
            await self.server.wait_closed()
            self.path.unlink(missing_ok=True)
