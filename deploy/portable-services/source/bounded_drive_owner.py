"""Local session handoff to the paired owner of a fenced device.outputs.stream."""
import asyncio
from collections import deque
from contextlib import closing
from dataclasses import dataclass
import json
import math
import os
import secrets
from pathlib import Path
import sqlite3
import time


CONTRACT = "device.outputs.stream:1"
SOCKET = "leased-drive.sock"


@dataclass(frozen=True)
class BatterySample:
    fence: tuple
    sequence: int
    captured_after: float
    observed_at: float
    monotonic_start: float
    percent: float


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
        self.prepared = self.pending = None
        self.battery_sample = None
        self.battery_connected = False
        self.issued_intents = deque(maxlen=64)
        self.rover.drive_owner = self

    def detach(self):
        if not self.rover.control_ready:
            self.battery_connected = False
            self.issued_intents.clear()
        self.prepared = None
        if self.pending:
            self.pending[2].set()
        self.pending = None

    def battery_fence(self):
        grant = self.rover.descriptors.get(CONTRACT, {})
        if grant.get('resource', self.resource) == self.resource:
            fence = tuple(grant.get(k) for k in ('authority', 'epoch', 'generation'))
            if None not in fence:
                return fence
        return None

    def note_intent(self, sequence, issued_at):
        self.issued_intents.append((self.battery_fence(), sequence, issued_at))

    def observe_battery(self, meta):
        level = meta.get('battery_percent')
        if meta.get('type') != 'ack' or type(level) not in (int, float) or not 0 <= level <= 100:
            return
        if meta.get('robot_id', self.robot_id) != self.robot_id or meta.get('resource', self.resource) != self.resource:
            return
        fence = self.battery_fence()
        if not self.rover.control_ready or fence is None or fence != tuple(
                meta.get(k) for k in ('authority', 'epoch', 'generation')):
            return
        sequence = meta.get('sequence')
        previous = self.battery_sample
        if type(sequence) is not int or (previous and previous.fence == fence and sequence <= previous.sequence):
            return
        sampled = meta.get('battery_observed_at')
        reported = sampled is not None
        if sampled is None:
            # This receiver cannot derive UTC from the board's uptime. A sample in
            # a correlated physical ACK is at least as recent as the original intent.
            issued = meta.get('intent_sequence')
            if type(issued) is int:
                sampled = next((at for scope, seq, at in reversed(self.issued_intents)
                                if scope == fence and seq == issued), None)
        now = time.time()
        if type(sampled) not in (float, int) or not math.isfinite(sampled) or not 0 < sampled <= now:
            return
        if previous and sampled < previous.captured_after:
            return
        self.battery_sample = BatterySample(fence, sequence, sampled, sampled if reported else now,
                                            time.monotonic() - (now - sampled), level)
        self.battery_connected = True

    def battery_status(self, max_age=5):
        sample = self.battery_sample
        fresh = (sample is not None and self.battery_connected and self.rover.control_ready and
                 sample.fence == self.battery_fence() and
                 0 <= time.time() - sample.captured_after < max_age and
                 0 <= time.monotonic() - sample.monotonic_start < max_age)
        return {'robot_id': self.robot_id, 'resource': self.resource,
                'percent': sample.percent if fresh else None,
                'observed_at': sample.observed_at if sample else None,
                'valid_until': sample.captured_after + max_age if fresh else None}

    def observe(self, meta):
        self.observe_battery(meta)
        if not self.pending:
            return
        fence, challenge, ready = self.pending
        descriptor = self.rover.descriptors.get(CONTRACT, {})
        if (descriptor and all(meta.get(k) == descriptor.get(k) for k in ('authority', 'epoch', 'generation'))
                and meta.get('type') == 'ack' and meta.get('stage') == 'applied' and meta.get('commanded_mask') == 0
                and meta.get('placement_fence_v1') is True and meta.get('controller_fence') == fence
                and meta.get('fence_challenge') == challenge):
            self.prepared = fence
            ready.set()

    async def prepare(self, data):
        fence = data.get('controller_fence')
        if (data.get('operation') != 'pulse' or data.get('mask') == 0 or fence is None or self.prepared == fence):
            return
        # Validate the entire requested pulse before attempting a neutral handoff.
        owner, _, deadline = self.pulse_inputs(data)
        await self.prepare_owner(owner, deadline)

    async def prepare_owner(self, owner, deadline):
        self.check_owner(owner)
        if owner is None or len(owner) != 3 or self.prepared == owner[2]:
            return
        fence = owner[2]
        if self.pending is None or self.pending[0] != fence:
            self.detach()
            challenge = secrets.token_hex(12)
            ready = asyncio.Event()
            self.rover.desired(0, int((deadline-time.monotonic())*1000), custody=owner, fence_challenge=challenge)
            self.pending = (fence, challenge, ready)
        pending = self.pending
        try:
            await asyncio.wait_for(pending[2].wait(), max(0, deadline-time.monotonic()-.020))
        except asyncio.TimeoutError:
            pass
        finally:
            if self.pending is pending:
                self.pending = None
        if self.prepared != fence:
            raise ValueError('receiver_placement_fence_unconfirmed')

    def authorize(self, mask, owner):
        if mask == 0:
            return
        remaining = self.check_owner(owner)
        if owner and len(owner) == 3 and self.prepared != owner[2]:
            raise ValueError('receiver_placement_fence_unconfirmed')
        return remaining

    def manual_binding(self):
        # Capture once per authenticated operator socket. Never upgrade an attached
        # browser to a replacement controller placement just because it sends again.
        if not self.custody.is_file():
            return None
        with closing(sqlite3.connect(self.custody.as_uri()+"?mode=ro", uri=True, timeout=.02)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='placement'").fetchone():
                return None
            high = db.execute('SELECT fence FROM placement WHERE slot=1').fetchone()
        return [None, 0, json.loads(high[0])] if high else None

    def check_owner(self, owner):
        if not self.custody.is_file():
            if owner is None:
                return
            raise ValueError("robot_session_unavailable")
        # A read-only operation on the provider's local custody database. A busy
        # or unavailable authority cannot grant movement.
        with closing(sqlite3.connect(self.custody.as_uri()+"?mode=ro", uri=True, timeout=.02)) as db:
            db.row_factory = sqlite3.Row
            db.execute('BEGIN')
            row = db.execute("SELECT * FROM custody WHERE slot=1").fetchone()
            high = None
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='placement'").fetchone():
                high = db.execute('SELECT fence FROM placement WHERE slot=1').fetchone()
        if high and (owner is None or len(owner) != 3 or json.loads(high[0]) != owner[2]):
            raise ValueError('robot_session_expired_or_superseded')
        live = row and not row["closed"] and row["opened"] <= time.time() < row["until"]
        stored = row['controller_fence'] if row and 'controller_fence' in row.keys() else None
        placement = json.loads(stored) if stored is not None else None
        if owner is None or (len(owner) == 3 and owner[:2] == [None, 0]):
            if live:
                raise ValueError("robot_session_held")
            if (owner[2] if owner else None) != (json.loads(high[0]) if high else placement):
                raise ValueError('robot_session_expired_or_superseded')
            return
        if (not live or tuple(owner[:2]) != (row["lease"], row["generation"]) or
                (owner[2] if len(owner) == 3 else None) != placement):
            raise ValueError("robot_session_expired_or_superseded")
        return row["until"]-time.time()

    def request(self, data):
        if data.get("robot_id") != self.robot_id or data.get("resource") != self.resource:
            raise ValueError("drive_resource_mismatch")
        if data.get("operation") == "status":
            level = self.battery_status(max_age=1)['percent']
            motion = {"battery_percent": level} if level is not None else {}
            binding = self.manual_binding()
            return dict(command_route_ready=self.rover.control_ready and self.rover.require_provider_ready,
                        availability="available", resource=self.resource, motion=motion,
                        controller_fence=binding[2] if binding else None)
        owner, mask, deadline = self.pulse_inputs(data)
        custody_remaining = self.authorize(mask, owner)
        remaining = deadline-time.monotonic()
        ttl = int(min(remaining,custody_remaining if custody_remaining is not None else remaining)*1000)
        if ttl < 20:
            raise ValueError("robot_session_expiring")
        receipt = self.rover.desired(mask, ttl, custody=owner)
        return dict(receipt,availability="available",delivery="queued",resource=self.resource)

    def pulse_inputs(self, data):
        if data.get("robot_id") != self.robot_id or data.get("resource") != self.resource:
            raise ValueError("drive_resource_mismatch")
        if data.get("operation") != "pulse":
            raise ValueError("invalid_drive_operation")
        owner = [data.get("session_id"), data.get("generation")]
        if not isinstance(owner[0],str) or not owner[0] or type(owner[1]) is not int:
            raise ValueError("active_robot_session_required")
        fence = data.get('controller_fence')
        if fence is not None:
            if (not isinstance(fence, dict) or set(fence) != {'service_id','boot_epoch','grant_generation'}
                    or not isinstance(fence['service_id'], str) or not isinstance(fence['boot_epoch'], str)
                    or type(fence['grant_generation']) is not int or fence['grant_generation'] < 1):
                raise ValueError('invalid_controller_fence')
            owner.append(fence)
        mask, deadline = data.get("mask"), data.get("deadline")
        if type(mask) is not int or mask not in self.allowed_masks or type(deadline) not in (int,float) or not math.isfinite(deadline):
            raise ValueError("invalid_bounded_drive_pulse")
        now = time.monotonic()
        remaining = deadline-now
        if not .020 <= remaining <= .250:
            raise ValueError("expired_or_unbounded_drive_pulse")
        return owner, mask, deadline

    async def _handle(self, reader, writer):
        try:
            raw = await asyncio.wait_for(reader.readline(), .3)
            data = json.loads(raw)
            await self.prepare(data)
            result = {"result": self.request(data)}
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
