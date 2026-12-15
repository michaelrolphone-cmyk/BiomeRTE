"""On-demand spider room survey. Only 'start' can acquire the live actuator."""
import argparse
import asyncio
from asyncio import create_task, to_thread, wait
from collections import deque
from contextlib import suppress
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

import numpy as np
from aiohttp import ClientSession, ClientTimeout, UnixConnector
from scipy.spatial.transform import Rotation

from range_world import RangeWorld, surface_voxels, transform_points
from robot_motion import ACTUATOR_IDLE_S
from spider_factory_routines import ROUTINES, STOCK_GAITS
from spider_survey_navigation import SavedRoom, locate_in_saved_room
from spider_room_exploration import VIEW_SPACING, cell
from spider_survey_map import SOURCE, UP, StationMap, cloud, delta_heading, fit_mount, floor_plane, paired, rotation, zero_pose
from vision_config import atomic_json

REPO = Path(__file__).resolve().parents[2]
sys.path.extend([str(REPO), str(REPO / "deploy/portable-services/source")])
from local_robot_stream import LocalRobotStreams, private_endpoint

DEFAULT_STATE = Path.home() / ".local/share/biome-spider-vision"
SURVEYS = "surveys/carpet-station"
WORLD = "spider-carpet-station"
# MotionBank::valid rejects finite named programs over 30 seconds. This is
# the admitted program-duration bound, not proof that execution completed.
NAMED_PROGRAM_LIMIT_S = 30.
# A learned gait is at most five seconds; completion returns through the
# compiled 500 ms stand before the same-command Idle feedback is observable.
LEARNED_GAIT_LIMIT_S = 5.
COMPILED_STAND_DURATION_S = .5


def raw_attitude(response):
    a = response.get("snapshot") or {}
    s = (a.get("sensors") or {}).get("attitude") or {}
    data = s.get("data") or {}
    b = (a.get("telemetry") or {}).get("bno085") or {}
    if (a.get("receiver_id") != SOURCE or not a.get("fresh") or not s.get("valid")
            or (s.get("effective_age_ms") or 0) > 300 or data.get("accuracy",0) < 1):
        return None
    g = b.get("gyro_rads") or {}
    return dict(src=SOURCE, boot=a["boot_id"], epoch=data["reference_epoch"],
                us=data["observed_monotonic_us"], q=data["quaternion_wxyz"],native_q=data["quaternion_wxyz"],
                accuracy=data["accuracy"], gyro=[g[k] for k in "xyz"] if g.get("valid") else None,
                age_ms=s["effective_age_ms"], t=time.time())


class SurveyAttitude:
    """Use a gravity-levelled, gyro-checked local frame when absolute yaw is uncalibrated."""
    def __init__(self):
        self.mode = self.identity = self.last = None
        self.local = self.native = None
        self.frame_id = uuid.uuid4().hex

    def read(self, response):
        absolute = raw_attitude(response)
        if self.mode == "absolute" or (self.mode is None and absolute):
            self.mode = "absolute"
            return absolute
        s = response.get("snapshot") or {}
        att = (s.get("sensors") or {}).get("attitude") or {}
        d = att.get("data") or {}
        bno = (s.get("telemetry") or {}).get("bno085") or {}
        if (s.get("receiver_id") != SOURCE or not s.get("fresh") or not att.get("valid")
                or not 0 <= att.get("effective_age_ms", 1000) <= 300 or not d.get("reference_epoch")
                or not bno.get("ready") or not bno.get("valid")):
            return None
        tick = d["observed_monotonic_us"]
        vectors = []
        for sensor in ("gyro_rads","accel_ms2"):
            report = bno.get(sensor) or {}
            if not report.get("valid") or abs(tick-report.get("observed_monotonic_us",-1000000))>125000:
                return None
            vector = np.array([report[k] for k in "xyz"],float)
            if not np.all(np.isfinite(vector)):
                return None
            vectors.append(vector)
        gyro, accel = vectors
        native = rotation(dict(q=d["quaternion_wxyz"]))
        identity = (s["boot_id"],d["reference_epoch"])
        if self.identity is not None and identity != self.identity:
            raise ValueError("C3 boot or attitude reference changed")
        if self.last is not None and tick <= self.last["us"]:
            if tick == self.last["us"]:
                return dict(self.last,age_ms=att["effective_age_ms"])
            return None
        g = np.linalg.norm(accel)
        quiet_gravity = 8.8 <= g <= 10.8
        if self.last is None:
            if (not quiet_gravity or np.linalg.norm(gyro)>.10 or
                    native.inv().apply(UP) @ (accel/g) < np.cos(np.deg2rad(8))):
                return None
            self.local = Rotation.align_vectors([UP],[accel/g])[0]
            self.identity, self.mode = identity, "relative"
        else:
            dt = (tick-self.last["us"])/1e6
            increment = self.native.inv()*native
            quiet_gap = (1 <= dt <= 3 and quiet_gravity and np.linalg.norm(gyro)<.18
                         and np.linalg.norm(self.last["gyro"])<.18 and increment.magnitude()<np.deg2rad(7))
            if dt >= 1 and not quiet_gap:
                raise ValueError(f"relative inertial capture gap of {dt:.2f} seconds")
            rate = (np.array(self.last["gyro"])+gyro)*.5
            predicted = Rotation.from_rotvec(rate*dt)
            # An absolute magnetic reference can jump during calibration. Admit its
            # short relative change only when independently supported by the gyro.
            angular_speed = max(np.linalg.norm(self.last["gyro"]),np.linalg.norm(gyro))
            discrepancy = (predicted.inv()*increment).magnitude()
            if quiet_gap or (angular_speed > .035 and discrepancy < .035+.32*angular_speed*dt):
                predicted = increment
            self.local = self.local*predicted
            if quiet_gravity and angular_speed < .22:
                measured_up = self.local.apply(accel/g)
                correction = Rotation.align_vectors([UP],[measured_up])[0].as_rotvec()
                self.local = Rotation.from_rotvec(correction*min(1.,2.0*dt))*self.local
        self.native = native
        self.last = dict(src=SOURCE, boot=s["boot_id"], epoch=[*d["reference_epoch"],"survey-relative",self.frame_id],
                         us=tick,q=self.local.as_quat()[[3,0,1,2]].tolist(),accuracy=d.get("accuracy",0),
                         gyro=gyro.tolist(),accel_ms2=accel.tolist(),native_q=d["quaternion_wxyz"],
                         quiet_gap=bool(self.last and tick-self.last["us"]>=1000000),attitude_basis="gyro_gravity_relative",
                         age_ms=att["effective_age_ms"], t=time.time())
        return self.last


def raw_lidar(response):
    for s in response.get("sensors", []):
        raw = s.get("raw") or {}
        if (s.get("receiver_id") == SOURCE and s.get("facing") == "front" and s.get("ready")
                and isinstance(s.get("age_s"), (float,int)) and 0 <= s["age_s"] <= .45
                and raw.get("valid") and raw.get("resolution") == 64):
            return dict(src=SOURCE, boot=s["boot_id"], us=raw["observed_monotonic_us"], seq=raw["sequence"],
                        d=raw["distance_mm"], status=raw["target_status"], age=s["age_s"], t=time.time())
    return None


class Hardware:
    def __init__(self, directory):
        self.directory = directory
        self.attitude = SurveyAttitude()
        self.stream = LocalRobotStreams(directory, "spider", "spider", None)

    async def __aenter__(self):
        cfg = json.loads((self.directory / "config.json").read_text())
        push = json.loads((self.directory / "sensor-push.json").read_text())
        if cfg.get("mapping", {}).get("backends") != ["lidar"] or push.get("receiver_id") != SOURCE:
            raise ValueError("expected the enrolled LiDAR-only spider C3")
        self.mapping = cfg["mapping"]
        path = private_endpoint(self.directory, "vision.sock")
        self.client = ClientSession(connector=UnixConnector(path=str(path)), timeout=ClientTimeout(total=1.3))
        try:
            self.bound = await self.stream.bind_motion()
        except BaseException:
            await self.client.close()
            raise
        return self

    async def __aexit__(self, *exc):
        await self.client.close()

    async def query(self, op):
        async with self.client.post("http://localhost/v1/query", json=dict(operation=op, inputs={})) as r:
            r.raise_for_status()
            return await r.json()

    async def status(self):
        reply = await self.bound(dict(type="spider.status", robot_id="spider", id="survey-status"))
        return reply["result"]

    async def read(self):
        a, r, m = await asyncio.gather(self.query("robot.ahrs.snapshot"), self.query("robot.lidar.snapshot"), self.status())
        return self.attitude.read(a), raw_lidar(r), m

    async def command(self, mode, action):
        now = int(time.time()*1000)
        m = dict(type="spider.command", robot_id="spider", id=uuid.uuid4().hex, mode=mode, action=action,
                 issued_at_ms=now, expires_at_ms=now+850)
        return (await self.bound(m))["result"]


class TurnStalled(ValueError):
    pass


class TurnSweep:
    def __init__(self):
        self.turn = 0.
        self.stalls = 0

    def observe(self, before, after, gyro_degrees):
        change = (after-before+180) % 360-180
        if abs(change) > 65 or abs(gyro_degrees-change) > max(10, .45*abs(change)):
            raise ValueError("turn disagrees with measured angular velocity")
        self.stalls = self.stalls+1 if abs(change)<2 else 0
        if self.stalls >= 3 or (abs(self.turn)>10 and self.turn*change < -3*abs(self.turn)):
            raise TurnStalled("turn stalled or reversed on the carpet")
        self.turn += change

    def complete(self, report):
        return abs(self.turn)>=360 and report["pitched_sectors"] == 12


def idle_motion(state):
    motion = state.get("motion") or {}
    if (state.get("robot_id") != "spider" or not state.get("command_route_ready")
            or not isinstance(state.get("capture_age_upper_s"),(int,float))
            or not 0<=state["capture_age_upper_s"]<.7 or not motion.get("actuator_ready")):
        raise ValueError("waiting for fresh ESP8266 actuator feedback")
    return motion


def motion_receipt(motion):
    return dict(session=motion["session"], actuator_boot=(motion.get("joints") or {}).get("actuator_boot"),
                last_acknowledged_sequence=motion["last_acknowledged_sequence"],
                completed_walk_cycles=motion["completed_walk_cycles"])


def continued_heading(previous, zero, first, motion, witness=None):
    """Tie a new inertial segment to an interrupted rotation at the marked station."""
    status = json.loads((previous/"status.json").read_text())
    if witness is not None:
        return witnessed_heading(previous,zero,first,motion,witness,status)
    receipt = json.loads((previous/"settled-actuator.json").read_text())
    if (status.get("state") != "partial" or status.get("phase") not in ("scanning_viewpoint","finding_walkable_bearing")
            or status.get("forward_commands") != 0 or status.get("confirmed_steps",0) != 0
            or not receipt.get("actuator_boot") or motion_receipt(motion) != receipt):
        raise ValueError("original station has no matching settled actuator checkpoint")
    old = json.loads((previous/"zero.json").read_text())
    def native(epoch):
        return epoch[:epoch.index("survey-relative")] if "survey-relative" in epoch else epoch
    if old["boot"] != zero["boot"] or native(old["epoch"]) != native(zero["epoch"]):
        raise ValueError("C3 native clock or reference changed since the last station scan")
    pairs = records(previous/"raw.jsonl")
    settled = [p for p in pairs if pairs[-1][0]["us"]-p[0]["us"] <= 700000
               and np.linalg.norm(p[1].get("gyro") or [10.]) < .16]
    if not settled:
        raise ValueError("no settled LiDAR fingerprint at the previous station")
    if first[0][0]["us"] <= settled[-1][0]["us"]:
        raise ValueError("station continuation did not advance the acquisition clock")
    def fingerprint(rows):
        depths = [[] for _ in range(64)]
        for scan,_,_ in rows:
            for i,(d,s) in enumerate(zip(scan["d"],scan["status"])):
                if s in (5,9) and 40 <= d <= 4000:
                    depths[i].append(d)
        return np.array([np.median(col) if col else np.nan for col in depths])
    delta = abs(fingerprint(first)-fingerprint(settled))
    overlap = delta[np.isfinite(delta)]
    last = Rotation.concatenate([p[2] for p in settled]).mean()
    current_up = Rotation.from_quat(zero["q_xyzw"]).inv().apply(UP)
    if (len(overlap)<12 or np.median(overlap)>45 or np.quantile(overlap,.75)>100
            or last.inv().apply(UP) @ current_up < np.cos(np.deg2rad(5))):
        raise ValueError("current LiDAR fingerprint or gravity differs from the settled station")
    return dict(reference_run=old.get("reference_run",previous.name),
                continued_from=previous.name, matched_zones=len(overlap),
                median_range_difference_mm=float(np.median(overlap)),
                initial_heading_deg=old.get("initial_heading_deg",0.)+
                delta_heading(last, Rotation.from_quat(old["q_xyzw"])))


def witnessed_heading(previous,zero,first,motion,witness,status):
    """Recover an interrupted finite pose using the original native IMU and LiDAR overlap."""
    if (status.get("state")!="partial" or status.get("phase")!="scanning_viewpoint"
            or status.get("forward_commands")!=0 or status.get("confirmed_steps",0)!=0):
        raise ValueError("the previous interval included a possible walking movement")
    with (previous/"raw.jsonl").open() as raw:
        receipts=[v for tag,v in map(json.loads,raw) if tag=="action_complete"]
    receipt=receipts[-1] if receipts else {}
    current=motion_receipt(motion)
    if (not current["actuator_boot"] or not all(current[k]==receipt.get(k) for k in
            ("actuator_boot","session","completed_walk_cycles"))
            or not 0<=current["last_acknowledged_sequence"]-receipt["last_acknowledged_sequence"]<=len(ROUTINES["fighting"])+1):
        raise ValueError("cannot account for all walking cycles since the interrupted pose")
    with witness.open() as f:
        base=[v for k,v in map(json.loads,f) if k=="imu" and v["src"]==SOURCE]
    epoch=zero["epoch"]
    native_epoch=epoch[:epoch.index("survey-relative")] if "survey-relative" in epoch else epoch
    if (not base or any(v["boot"]!=zero["boot"] or v["epoch"]!=native_epoch for v in base)
            or not first[0][1].get("native_q") or first[0][0]["us"]<=base[-1]["us"]):
        raise ValueError("original native IMU witness is unavailable in the current clock and reference")
    native=Rotation.concatenate([rotation(dict(q=p[1]["native_q"])) for p in first]).mean()
    heading=delta_heading(native,Rotation.concatenate([rotation(v) for v in base]).mean())
    old=json.loads((previous/"zero.json").read_text())
    origin=Rotation.from_quat(old["q_xyzw"])
    up=Rotation.from_quat(zero["q_xyzw"]).inv().apply(UP)
    scan=first[-1][0]
    choices=[]
    for r,q,rot in records(previous/"raw.jsonl"):
        angle=delta_heading(rot,origin)+old.get("initial_heading_deg",0.)
        if abs(angle_error(angle,heading))>16 or rot.inv().apply(UP)@up < np.cos(np.deg2rad(6)):
            continue
        use=np.isin(r["status"],[5,9]) & np.isin(scan["status"],[5,9])
        if sum(use)<12:
            continue
        d=abs(np.asarray(r["d"])[use]-np.asarray(scan["d"])[use])
        if np.median(d)<=35 and np.quantile(d,.75)<=80:
            choices.append((float(np.median(d)),int(sum(use)),r["us"]))
    if not choices:
        raise ValueError("the projected native heading has no overlapping prior LiDAR scan")
    error,n,tick=min(choices)
    return dict(reference_run=old.get("reference_run",previous.name),continued_from=previous.name,
                matched_zones=n,median_range_difference_mm=error,matched_capture_us=tick,
                heading_source="original native IMU with overlapping LiDAR",initial_heading_deg=heading)


class Capture:
    def __init__(self, hw, path, raw):
        self.hw, self.path, self.raw = hw, path, raw
        self.scans, self.imu = deque(maxlen=80), deque(maxlen=160)
        self.zero = self.mapper = self.session = self.sequence = None
        self.state = {}
        self.last_data = time.monotonic()
        self.previous_sequence = self.mode = None
        self.phase = "settled"
        self.views = []
        self.last_view_rot = None

    def record(self, tag, value):
        self.raw.write(json.dumps([tag,value],separators=(",",":"))+"\n")

    def set_phase(self, phase):
        self.phase = phase
        self.views = []
        self.last_view_rot = None
        if self.scans:
            self.mapper.last_tick = max(self.mapper.last_tick, self.scans[-1]["us"])

    def admit(self, views, fit=None):
        self.mapper.admit(views, fit)
        if fit is not None:
            atomic_json(self.path/"trajectory.json", dict(map_id=self.mapper.map_id, frame="carpet zero", positions=self.mapper.path))
        self.record("view", dict(ticks=[v.scan["us"] for v in views], register=fit is not None))

    def consider(self, pair):
        self.mapper.last_tick = pair[0]["us"]
        if self.phase == "walking":
            return
        # Keep spatially distinct views. The complete device stream is also recorded.
        rot = pair[2]
        if self.last_view_rot is not None and (rot*self.last_view_rot.inv()).magnitude() < np.deg2rad(5):
            return
        view = self.mapper.project(pair)
        if not view:
            return
        self.last_view_rot = rot
        if self.phase == "localizing":
            self.views.append(view)
        else:
            self.admit([view])

    def fresh_neutral_view(self):
        last = self.imu[-1]["us"]
        pairs = list(paired([r for r in self.scans if last-350000 <= r["us"] <= last], self.imu))
        if not pairs or np.linalg.norm(pairs[-1][1].get("gyro") or [10]) >= .14:
            raise ValueError("no fresh neutral LiDAR for forward clearance")
        return self.mapper.project(pairs[-1])

    async def sample(self):
        if (self.path/"stop").exists():
            raise ValueError("stopped by operator")
        q, r, self.state = await self.hw.read()
        for tag, row, buf in (("q",q,self.imu), ("r",r,self.scans)):
            if row is None:
                continue
            if self.zero and (row["boot"] != self.zero["boot"] or
                              (tag=="q" and row["epoch"] != self.zero["epoch"])):
                raise ValueError("sensor boot or attitude reference changed")
            if self.zero and tag=="q" and buf and row["us"] != buf[-1]["us"]:
                previous=buf[-1]
                dt=(row["us"]-previous["us"])/1e6
                if not 0 < dt < 1.0 and not row.get("quiet_gap"):
                    raise ValueError("attitude capture discontinuity")
                old, current = rotation(previous), rotation(row)
                up_at_zero = self.mapper.origin.inv().apply(UP)
                if current.inv().apply(UP) @ up_at_zero < np.cos(np.deg2rad(42)):
                    raise ValueError("tilt exceeds the walking survey envelope")
                if previous.get("gyro") is not None and row.get("gyro") is not None:
                    speed=max(np.linalg.norm(v["gyro"]) for v in (previous,row))
                    if (current*old.inv()).magnitude() > max(.23,1.7*speed*dt+.12):
                        raise ValueError("attitude jumped without corresponding angular velocity")
            if buf and (row["boot"],row["us"]) == (buf[-1]["boot"],buf[-1]["us"]):
                continue
            buf.append(row)
            self.record(tag, row)
        if q and r:
            self.last_data = time.monotonic()
        if self.mapper:
            if time.monotonic()-self.last_data > 1.4:
                raise ValueError("C3 telemetry interrupted")
            candidates = [s for s in self.scans if self.mapper.last_tick < s["us"] <= self.imu[-1]["us"]]
            for pair in paired(candidates, self.imu):
                self.consider(pair)
            if self.phase != "walking" and self.scans and self.imu:
                if self.imu[-1]["us"]-self.mapper.last_tick > 1400000:
                    raise ValueError("C3 range and attitude captures stopped pairing")
        return q, r

    async def acquire_zero(self, previous_floor=None):
        limit = time.monotonic()+7.
        last = "waiting for fresh C3 and actuator feedback"
        while time.monotonic() < limit:
            q,r = await self.sample()
            try:
                m = idle_motion(self.state)
                if (m.get("state") != 0 or m.get("routine") or not m.get("timed_gaits")
                        or "fighting" not in m.get("available_routines",[])):
                    raise ValueError("waiting for idle actuator with fighting and timed turns")
                if not q or not r:
                    raise ValueError("waiting for paired C3 LiDAR and IMU")
                points = list(paired([s for s in self.scans if s["us"]>=r["us"]-1600000], self.imu))
                zero = zero_pose(points,previous_floor)
                self.session, self.previous_sequence = m["session"], m["last_acknowledged_sequence"]
                return zero, points
            except ValueError as e:
                last = str(e)
            await asyncio.sleep(.07)
        raise ValueError(last)

    async def stable(self):
        end = time.monotonic()+2.5
        start = self.imu[-1]["us"]
        while time.monotonic()<end:
            await self.sample()
            last = self.imu[-1]["us"]
            rows = [q for q in self.imu if max(start,last-600000)<=q["us"]]
            if (len(rows)>=2 and rows[-1]["us"]-rows[0]["us"]>=180000
                    and all(np.linalg.norm(q.get("gyro") or [10]) < .14 for q in rows)
                    and max((rotation(q)*rotation(rows[0]).inv()).magnitude() for q in rows)<np.deg2rad(2)):
                return self.mapper.heading_offset + delta_heading(Rotation.concatenate([rotation(q) for q in rows]).mean(), self.mapper.origin)
            await asyncio.sleep(.06)
        raise ValueError("attitude did not settle between actions")

    async def action(self, mode, action):
        until_fresh = time.monotonic()+1.4
        while True:
            q,r = await self.sample()
            m = idle_motion(self.state)
            if q and r or time.monotonic()>=until_fresh:
                break
            await asyncio.sleep(.04)
        if (not q or not r or m.get("session")!=self.session or m.get("state")!=0 or m.get("routine")
                or m.get("last_acknowledged_sequence") != self.previous_sequence):
            raise ValueError("survey lost its idle sensor or actuator binding")
        # Pin the route observed before admission. A bank-backed routine is one
        # finite firmware program, not the provider's sequence of factory rows.
        # Explicit named admission also prevents a missing/replaced bank from
        # silently falling back to the factory routine between these reads.
        name = "hello" if mode == "routine" and action == "wave" else action
        named = mode == "named" or (mode == "routine" and name in m.get("motion_names", []))
        banked_gait = mode == "gait" and name in m.get("motion_names", [])
        bank = m.get("motion_bank_v1") if named or banked_gait else None
        frames = None
        if named or banked_gait:
            if type(bank) is not int or name not in m.get("motion_names", []):
                raise ValueError("named motion bank is unavailable")
        if named:
            # Allow the admitted program and a bounded final observation window.
            # Only same-command Idle feedback below proves completion.
            budget = NAMED_PROGRAM_LIMIT_S + ACTUATOR_IDLE_S
        elif banked_gait:
            budget = LEARNED_GAIT_LIMIT_S + COMPILED_STAND_DURATION_S + ACTUATOR_IDLE_S
        elif mode == "routine":
            frames = {**ROUTINES, **STOCK_GAITS}.get(name)
            if not frames:
                raise ValueError("unknown factory routine")
            # The provider waits each frame's duration plus ACTUATOR_IDLE_S
            # for its acknowledged Idle state before sending the next row.
            budget = sum(row[8] / 1000 + ACTUATOR_IDLE_S for row in frames)
        else:
            budget = 6.
        # This call is a single finite routine or one gait. Never repeat an uncertain command.
        cycles_before = m.get("completed_walk_cycles")
        profile = ("named" if named else "carpet_gait"
                   if mode=="gait" and not banked_gait and m.get("carpet_gait_v2") is True else mode)
        started = time.monotonic()
        reply = await self.hw.command(profile, name)
        if reply.get("delivery")!="queued" or reply.get("session")!=self.session:
            raise ValueError(reply.get("reason","actuator did not queue this command"))
        self.sequence, self.mode = reply["sequence"], mode
        target = self.sequence + (len(frames)-1 if frames else 0)
        until = started + budget
        while time.monotonic()<until:
            await self.sample()
            m = idle_motion(self.state)
            ack = m.get("last_acknowledged_sequence",-1)
            if m.get("session") != self.session or ack>target or m.get("control_source")=="infrared":
                raise ValueError("actuator ownership changed")
            if named or banked_gait:
                if m.get("motion_bank_v1") != bank or name not in m.get("motion_names", []):
                    raise ValueError("named motion bank changed")
            if banked_gait and ack == target and m.get("state") == 1:
                if m.get("gait_profile") != "learned" or m.get("motion_name") != name:
                    raise ValueError("learned gait was replaced")
            if named:
                if ack == target and (m.get("action") != "custom" or m.get("routine")
                        or m.get("state") not in (0, 2)
                        or (m.get("state") == 2 and m.get("motion_name") != name)):
                    raise ValueError("named motion was interrupted or replaced")
            if frames and ack == target and m.get("state") == 0 and m.get("action") != "custom":
                raise ValueError("factory routine was interrupted or replaced")
            if ack==target and m.get("state")==0 and not m.get("routine") and m.get("control_source")=="socket":
                if mode=="gait" and m.get("completed_walk_cycles") == cycles_before:
                    raise ValueError("actuator returned without a completed gait cycle")
                self.previous_sequence = target
                self.sequence = None
                self.record("action_complete",dict(mode=profile, action=name,
                    elapsed_s=time.monotonic()-started, **motion_receipt(m)))
                return
            await asyncio.sleep(.065)
        raise ValueError("actuator did not acknowledge the complete finite action")

    def gyro_turn(self, start):
        rows = [q for q in self.imu if q["us"]>=start and q.get("gyro") is not None]
        value = 0.
        if (len(rows)<3 or rows[0]["us"]-start>390000
                or self.imu[-1]["us"]-rows[-1]["us"]>390000):
            raise ValueError("too few IMU observations during turn")
        for a,b in zip(rows,rows[1:]):
            dt=(b["us"]-a["us"])/1e6
            if dt>.60:
                raise ValueError("gyro gap during turn")
            rates=[np.dot(q["gyro"],rotation(q).inv().apply(UP)) for q in (a,b)]
            value+=sum(rates)*.5*dt
        return float(np.degrees(value))


def point_export(mapper, directory):
    frames = mapper.world.frames(mapper.world.revision, "spider", mapper.map_id)
    cells = surface_voxels(frames.values())
    with (directory/"room.ply.tmp").open("w") as f:
        f.write(f"ply\nformat ascii 1.0\ncomment metres, X forward at zero, Y left, Z up\nelement vertex {len(cells)}\n")
        f.write("property float x\nproperty float y\nproperty float z\nend_header\n")
        for xyz in cells:
            f.write("%.4f %.4f %.4f\n"%tuple(xyz))
    (directory/"room.ply.tmp").replace(directory/"room.ply")
    return len(cells)


def angle_error(target, current):
    return (target-current+180) % 360-180


def prior_patches(world, patches, previous, revision):
    frames=world.frames(revision,"spider",previous)
    if not frames:
        raise ValueError("the original survey's committed LiDAR frames are unavailable")
    for frame in frames.values():
        pose=np.asarray(frame["pose"])
        normals=np.asarray(frame["normals"])@pose[:3,:3].T
        for xyz,n in zip(transform_points(pose,frame["ends"]),normals):
            if np.linalg.norm(n)>.9:
                patches[tuple(np.floor(xyz/.07).astype(int))]=(xyz,n)


def stationary_segments(directory, name):
    sources=[]
    seen=set()
    while name and name not in seen and valid_id(name):
        seen.add(name)
        path=directory/name
        status=json.loads((path/"status.json").read_text())
        if status.get("forward_commands")!=0 or status.get("confirmed_steps",0):
            raise ValueError("a stationary reference segment contains walking")
        sources.append(dict(survey=name,revision=status["revision"]))
        name=json.loads((path/"zero.json").read_text()).get("continued_from")
    return sources


class WalkingSurvey:
    def __init__(self, cap, result, publish):
        self.cap, self.mapper = cap, cap.mapper
        self.result, self.publish = result, publish
        self.explorer = self.mapper.explorer
        self.start_time = time.monotonic()
        self.left_turns = []
        self.turns = self.attempts = 0
        self.heading = self.mapper.heading_offset
        self.pan_direction = "turn_left"

    def status(self, phase):
        self.result.update(self.mapper.report(), phase=phase, turns=self.turns, forward_commands=self.attempts)
        if self.result["operation"]=="navigate" and "localized_start_xy_m" not in self.result:
            self.result.pop("last_localized_xy_m",None)
        self.publish()

    async def turn(self, action, sweep=None):
        before = self.heading
        start_us = self.cap.imu[-1]["us"]
        await self.cap.action("gait", action)
        self.heading = await self.cap.stable()
        observed = sweep if sweep is not None else TurnSweep()
        observed.observe(before, self.heading, self.cap.gyro_turn(start_us))
        change = angle_error(self.heading, before)
        if abs(change) >= 2:
            self.left_turns.append(change if action=="turn_left" else -change)
        self.turns += 1
        return change

    async def pitch(self):
        await self.cap.action("routine", "fighting")
        neutral = await self.cap.stable()
        if abs(angle_error(neutral, self.heading)) > 16:
            raise ValueError("neutral heading changed outside a commanded turn")
        self.heading = neutral

    async def panorama(self):
        self.status("scanning_viewpoint")
        sweep = TurnSweep()
        last_pitch = None
        for _ in range(150):
            if last_pitch is None or abs(sweep.turn-last_pitch) >= 25:
                await self.pitch()
                last_pitch = sweep.turn
            if abs(sweep.turn) >= 360:
                if self.cap.phase != "localizing":
                    self.explorer.survey_viewpoint(self.mapper.station_xy, self.mapper.patches)
                self.result["measured_turn_deg"] = round(sweep.turn, 1)
                return
            await self.turn(self.pan_direction, sweep)
            self.result["measured_turn_deg"] = round(sweep.turn,1)
            self.status("scanning_viewpoint")
            if time.monotonic()-self.start_time > 3600:
                break
        raise ValueError("survey time or turn budget reached during a panorama")

    async def face(self, waypoint):
        vector = waypoint - self.mapper.station_xy
        await self.turn_to(np.degrees(np.arctan2(vector[1], vector[0])))

    async def turn_to(self, target, tolerance=None):
        left = float(np.median(self.left_turns[-16:])) if self.left_turns else 20.
        tolerance = min(25., max(6., abs(left)*.60)) if tolerance is None else tolerance
        best, misses = 181., 0
        for _ in range(40):
            error = angle_error(target, self.heading)
            if abs(error) <= tolerance:
                return
            misses = 0 if abs(error)<best-1 else misses+1
            best = min(best,abs(error))
            if misses>=3:
                raise ValueError("finite turns cannot reach the requested bearing tolerance")
            action = "turn_left" if error*left > 0 else "turn_right"
            change = await self.turn(action)
            if abs(change)<2 or change*error <= 0:
                raise ValueError("steering gait failed to approach the selected route")
        raise ValueError("could not align to the selected route")

    async def advance(self):
        self.attempts += 1
        self.cap.set_phase("walking")
        self.result["localized"] = False
        self.cap.record("motion", dict(action="forward", after_us=self.cap.mapper.last_tick))
        self.status("walking")
        await self.cap.action("gait", "forward")
        self.heading = await self.cap.stable()
        self.cap.set_phase("localizing")
        self.status("localizing_after_gait")
        # Never feed a walking scan or an as-yet unlocated new station back into its reference.
        self.heading = await self.cap.stable()
        sweep = TurnSweep()
        for attempt in range(80):
            fit = self.mapper.locate(self.cap.views)
            if fit is not None:
                movement = np.linalg.norm(fit[0]-self.mapper.station_xy)
                if movement < .015:
                    self.result["localized"] = True
                    raise ValueError("forward gait completed without measurable translation")
                self.cap.admit(self.cap.views, fit)
                self.result["localized"] = True
                self.cap.set_phase("settled")
                return
            if attempt == 0:
                await self.pitch()
            elif abs(sweep.turn) < 360:
                await self.turn(self.pan_direction, sweep)
            else:
                break
        raise ValueError("new viewpoint could not be localized in two horizontal directions")

    async def walk_toward(self, target):
        await self.face(target)
        neutral = self.cap.fresh_neutral_view()
        if not neutral or not self.explorer.clearance(neutral, self.heading):
            # Keep this approach unresolved and try another measured route.
            # Persist the actual neutral frame so later rays/obstacles are visible.
            if neutral:
                self.cap.admit([neutral])
            start = cell(self.mapper.station_xy)
            step = np.sign(cell(target)-np.array(start)).astype(int)
            edge = (start, (start[0]+step[0], start[1]+step[1]))
            if edge in self.explorer.refused_edges:
                raise ValueError("route lacks measured clearance or floor support")
            self.explorer.refused_edges.add(edge)
            return
        await self.advance()

    async def align_at_goal(self, target_heading, tolerance):
        self.cap.set_phase("localizing")
        self.result["localized"] = False
        self.status("verifying_final_pose")
        await self.turn_to(target_heading,tolerance)
        self.heading = await self.cap.stable()
        fit = self.mapper.locate(self.cap.views)
        if fit is None:
            await self.panorama()
            await self.turn_to(target_heading,tolerance)
            self.heading = await self.cap.stable()
            fit = self.mapper.locate(self.cap.views)
        if fit is None or abs(angle_error(target_heading,self.heading))>tolerance:
            raise ValueError("could not verify the requested final position and heading")
        self.mapper.confirm_position(fit)
        self.cap.record("arrival_fix",dict(ticks=[v.scan["us"] for v in self.cap.views]))
        self.cap.set_phase("settled")
        self.result["localized"] = True

    async def navigate(self, room, goal, marker):
        # Collect the initial scan without writing a frame in the carpet world.
        self.cap.set_phase("localizing")
        await self.panorama()
        views = list(self.cap.views)
        job = create_task(to_thread(locate_in_saved_room, views, room, marker["known_heading"], marker["at_mark"]))
        try:
            while not job.done():
                await self.cap.sample()
                await wait({job},timeout=.08)
            xy, correction, proof = job.result()
        finally:
            if not job.done():
                job.cancel()
        self.cap.record("navigation_fix",dict(ticks=[v.scan["us"] for v in views]))
        self.mapper.station_xy = xy
        self.mapper.heading_offset += correction
        self.mapper.path = [dict(xy_m=xy.tolist(),source="saved_room_panorama", **proof)]
        self.result.update(localized=True,localized_start_xy_m=xy.round(3).tolist(), start_fix=proof)
        self.cap.set_phase("settled")
        self.heading = await self.cap.stable()

        destination, tolerance, target_heading, yaw_tol = goal
        self.result.update(destination_xy_m=destination.tolist(),arrival_tolerance_m=tolerance)
        for _ in range(800):
            if time.monotonic()-self.start_time>3600 or self.attempts>=240:
                raise ValueError("navigation budget reached before confirmed arrival")
            xy = self.mapper.station_xy
            waypoint = self.explorer.route(xy,destination,room.floor)
            distance = float(np.linalg.norm(xy-destination))
            self.result["distance_to_goal_m"] = round(distance,3)
            self.status("routing_to_destination")
            if distance<=tolerance:
                if target_heading is not None:
                    await self.align_at_goal(target_heading,yaw_tol)
                    xy = self.mapper.station_xy
                    distance = float(np.linalg.norm(xy-destination))
                    self.result["distance_to_goal_m"] = round(distance,3)
                    if distance>tolerance:
                        continue
                self.result.update(state="arrived",phase="verified_arrival",
                                   arrival_xy_m=xy.round(3).tolist(), arrival_heading_deg=round(self.heading%360,1))
                return
            await self.walk_toward(waypoint)
        raise ValueError("route did not converge to destination")

    async def run(self):
        if self.result.get("walk_from_overlap"):
            self.status("finding_walkable_bearing")
            self.heading=await self.cap.stable()
            target=self.result.get("opening_bearing_deg")
            if target is not None:
                self.pan_direction="turn_left" if angle_error(target,self.heading)>0 else "turn_right"
            best, stuck, switched = 180., 0, False
            seen=set()
            for _ in range(96):
                neutral=self.cap.fresh_neutral_view()
                if neutral and self.explorer.clearance(neutral,self.heading):
                    self.cap.admit([neutral])
                    await self.advance()
                    break
                if len(seen)>=24:
                    raise ValueError("forward clearance was unavailable throughout a measured revolution")
                before=self.heading
                await self.turn(self.pan_direction)
                sector=round(self.heading/15)%24
                distance=abs(angle_error(target,self.heading)) if target is not None else 180.
                progress=(target is not None and distance<best-2) or sector not in seen
                seen.add(sector)
                best=min(best,distance)
                stuck=0 if progress else stuck+1
                if stuck>=10:
                    if switched:
                        raise TurnStalled("both turning directions stalled before reaching clear carpet")
                    self.pan_direction="turn_right" if self.pan_direction=="turn_left" else "turn_left"
                    switched,stuck=True,0
                self.result["measured_turn_deg"]=round(self.result.get("measured_turn_deg",0.)+angle_error(self.heading,before),1)
                self.status("finding_walkable_bearing")
            else:
                raise ValueError("no verified clear step after checking available bearings")
        try:
            await self.panorama()
        except TurnStalled:
            motion = idle_motion(self.cap.state)
            if not motion.get("carpet_gait_v2"):
                raise
            self.pan_direction = "turn_right"
            self.result["opening_sweep_recovery"] = "right turn from measured heading"
            try:
                await self.panorama()
            except TurnStalled:
                neutral = self.cap.fresh_neutral_view()
                if not neutral or not self.explorer.clearance(neutral,self.heading):
                    raise TurnStalled("both carpet turns stalled; forward route lacks measured clearance")
                self.result["opening_sweep_recovery"] = "one clearance-checked step to a new viewpoint"
                await self.advance()
        for _ in range(800):
            if time.monotonic()-self.start_time > 3600 or self.attempts >= 240:
                raise ValueError("exploration budget reached with reachable coverage outstanding")
            xy = self.mapper.station_xy
            if self.explorer.needs_panorama(xy):
                await self.panorama()
            target = self.explorer.plan(xy)
            self.status("planning")
            if target is None:
                coverage = self.explorer.coverage
                if (coverage["surveyed_viewpoints"] < 2 or len(self.mapper.path) < 3
                        or self.mapper.report()["furthest_from_zero_m"] < VIEW_SPACING*.70):
                    raise ValueError("insufficient distinct walking viewpoints for room coverage")
                if coverage["frontier_cells"] or coverage["unresolved_approach_cells"]:
                    raise ValueError("open or unsupported boundaries remain after reachable viewpoints were surveyed")
                if self.mapper.report()["pitched_sectors"] < 12:
                    raise ValueError("reachable coverage has missing pitched LiDAR bearings")
                self.result.update(state="complete", phase="reachable_room_surveyed")
                return
            await self.walk_toward(target)
        raise ValueError("planning budget reached before room coverage")

async def live(state, path, mission=None):
    mission = mission or dict(operation="survey",scope="room")
    navigation = mission["operation"]=="navigate"
    result = dict(state="starting", run_id=path.name, measured_turn_deg=0., source=SOURCE, **mission)
    def publish():
        atomic_json(path/"status.json", result)
    publish()
    mapper = None
    try:
        async with Hardware(state) as hw:
            if hw.mapping.get("world_id") != WORLD or not hw.mapping.get("world_db"):
                raise ValueError("spider station world has not been configured")
            room = SavedRoom(hw.mapping,state/SURVEYS,mission) if navigation else None
            goal = room.destination(mission) if navigation else None
            with (path/"raw.jsonl").open("x", buffering=1) as raw:
                cap = Capture(hw,path,raw)
                floor = None
                if mission.get("continue_initial"):
                    mount=load_mount(state/SURVEYS)
                    source=json.loads((path.parent/mission["continue_initial"]/"zero.json").read_text())
                    if mount:
                        floor=dict(R_imu_optical=mount["R_imu_optical"],height_m=source["height_m"])
                zero, first = await cap.acquire_zero(floor)
                if not navigation and not mission.get("continue_initial"):
                    samples={q["us"]:q for _,q,_ in first}
                    native_start=path/"witnessed-start.jsonl"
                    with native_start.open("x") as witness:
                        for q in samples.values():
                            epoch=q["epoch"]
                            native_epoch=epoch[:epoch.index("survey-relative")] if "survey-relative" in epoch else epoch
                            observation=dict(q,epoch=native_epoch,q=q.get("native_q",q["q"]))
                            witness.write(json.dumps(["imu",observation],separators=(",",":"))+"\n")
                zero.update(run_id=path.name, frame="local attitude reference for saved-map registration" if navigation
                            else "carpet mark under LiDAR, +X initial forward, +Y left, +Z up")
                if mission.get("continue_initial"):
                    witness = path.parent/mission["origin_witness"]/"witnessed-start.jsonl" if mission.get("origin_witness") else None
                    zero.update(continued_heading(path.parent/mission["continue_initial"],zero,first,idle_motion(cap.state),witness))
                atomic_json(path/"zero.json", zero)
                mapper = StationMap(path, zero, path.name, load_mount(state/SURVEYS),
                                    world_file=None if navigation else hw.mapping["world_db"],
                                    resolution=hw.mapping.get("resolution_m", .1))
                cap.zero, cap.mapper = zero, mapper
                marker = dict(version=2, zero_start=zero["start_us"], zero_end=zero["zero_end_us"])
                if floor:
                    marker["previous_floor"]=floor
                if "initial_heading_deg" in zero:
                    mapper.heading_offset = zero["initial_heading_deg"]
                    marker.update(initial_heading_deg=mapper.heading_offset,reference_run=zero["reference_run"])
                    result.update(reference_run=zero["reference_run"], initial_heading_deg=mapper.heading_offset)
                    if mission.get("walk_from_overlap"):
                        references=stationary_segments(path.parent,mission["continue_initial"])
                        for ref in reversed(references):
                            prior_patches(mapper.world,mapper.patches,ref["survey"],ref["revision"])
                        marker.update(reference_patches=references)
                if navigation:
                    same_epoch = (zero["boot"],zero["epoch"]) == (room.zero["boot"],room.zero["epoch"])
                    at_mark = mission.get("from_mark",False)
                    if same_epoch and not at_mark:
                        mapper.heading_offset = delta_heading(mapper.origin, Rotation.from_quat(room.zero["q_xyzw"]))
                    marker["navigation"] = dict(survey=room.id, revision=room.revision, known_heading=same_epoch or at_mark,
                                                at_mark=at_mark, heading_prior=mapper.heading_offset)
                    mapper.explorer, mapper.reference_patches = room.explorer, room.patches
                    result.update(source_survey=room.id,source_revision=room.revision)
                else:
                    mapper.explorer.scope = mission.get("scope","room")
                cap.record("survey", marker)
                initial = [view for p in first if (view := mapper.project(p))]
                if not initial:
                    raise ValueError("no admitted metric rays at zero")
                if not navigation:
                    cap.admit(initial)
                mapper.last_tick = first[-1][0]["us"]
                result.update(state="mapping", localized=not navigation, **mapper.report())
                if navigation:
                    result.pop("last_localized_xy_m",None)
                publish()
                walk = WalkingSurvey(cap, result, publish)
                try:
                    if navigation:
                        await walk.navigate(room,goal,marker["navigation"])
                    else:
                        await walk.run()
                finally:
                    if cap.sequence is None:
                        m = (cap.state or {}).get("motion") or {}
                        if m.get("state")==0 and m.get("last_acknowledged_sequence")==cap.previous_sequence:
                            atomic_json(path/"settled-actuator.json",motion_receipt(m))
                    if cap.sequence is not None:
                        with suppress(Exception):
                            m=idle_motion(await hw.status())
                            if (m.get("session")==cap.session and m.get("control_source")!="infrared"
                                    and (m.get("last_acknowledged_sequence")==cap.sequence
                                         or (cap.mode=="routine" and (m.get("routine") or {}).get("name")=="fighting"))):
                                await hw.command("stop","none")
    except (Exception,KeyboardInterrupt) as e:
        result.update(state="partial" if mapper and mapper.scans else "unavailable", reason=str(e) or type(e).__name__)
    finally:
        if mapper:
            try:
                if navigation and "localized_start_xy_m" not in result:
                    result.pop("last_localized_xy_m",None)
                    result["localized"] = False
                else:
                    result.update(mapper.report())
                    if not navigation:
                        result["exported_points"] = point_export(mapper,path)
                    atomic_json(path/"trajectory.json", dict(map_id=mapper.map_id, frame="carpet zero", positions=mapper.path))
            finally:
                mapper.world.close()
        publish()
    return result


def configure_world(state, surveyed_start=False):
    """Select this spider's private, repeatable carpet world in the native map reader."""
    cfg_path = state / "config.json"
    config = json.loads(cfg_path.read_text())
    push = json.loads((state/"sensor-push.json").read_text())
    mapping = config.get("mapping", {})
    if mapping.get("backends") != ["lidar"] or push.get("receiver_id") != SOURCE:
        raise ValueError("expected the enrolled LiDAR-only spider C3")
    root = state / SURVEYS
    target = str(root/"range.sqlite3")
    resolution = mapping.get("resolution_m", .1)
    world = RangeWorld(target, WORLD, resolution)
    world.close()
    changes = dict(world_id=WORLD, world_db=target)
    if surveyed_start:
        from shared_room import SharedRoom
        if not config.get("shared_room_survey"):
            raise ValueError("a measured room survey is required for the surveyed start")
        room = SharedRoom(config["shared_room_survey"], state, "spider").geometry(WORLD)
        changes["surveyed_start"] = dict(range_world_id=WORLD, room_world_id=room["world_id"],
                                         origin="floor_at_surveyed_start")
    if (mapping.get("world_id"),mapping.get("world_db")) != (WORLD,target):
        previous = root/"previous-world.json"
        if not previous.exists():
            atomic_json(previous, {k:mapping.get(k) for k in ("world_id","world_db")})
    if any(mapping.get(k) != v for k, v in changes.items()):
        mapping.update(changes)
        atomic_json(cfg_path,config)
    return dict(world_id=WORLD,world_db=target,resolution_m=resolution)


def import_origin(state, recording, reference):
    """Publish a previously witnessed zero in one transaction, without touching any device."""
    saved=json.loads(reference.read_text())
    rows=[json.loads(line) for line in recording.open() if line.strip()]
    scans=[v for tag,v in rows if tag=="r"]
    attitudes=[v for tag,v in rows if tag=="q"]
    if (recording.name!=saved.get("initial_range_file") or not scans or not attitudes
            or len(scans)!=saved["sample_counts"]["r"] or len(attitudes)!=saved["sample_counts"]["q"]
            or [min(r["seq"] for r in scans),max(r["seq"] for r in scans)]!=saved["initial_scan_seq"]
            or any(v["src"]!=SOURCE or v["src"]!=saved["receiver"] or v["boot"]!=saved["boot"] for _,v in rows)
            or any(v["epoch"]!=saved["epoch"] for v in attitudes)):
        raise ValueError("recording does not match the retained carpet zero")
    observations=list(paired(scans,attitudes))
    zero=zero_pose(observations)
    origin=Rotation.from_quat(zero["q_xyzw"])
    witnessed=rotation({"q":saved["q0_wxyz"]})
    if (origin*witnessed.inv()).magnitude()>np.deg2rad(2):
        raise ValueError("recorded heading differs from the retained zero")
    root=state/SURVEYS
    mapping=json.loads((state/"config.json").read_text())["mapping"]
    if mapping.get("world_id")!=WORLD:
        raise ValueError("configure the carpet world first")
    world=RangeWorld(mapping["world_db"],WORLD,mapping.get("resolution_m",.1))
    import tempfile
    try:
        sid=saved["zero_id"]
        if ("spider",sid) not in world.links(world.revision):
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                local=StationMap(Path(tmp),zero,sid,load_mount(root))
                try:
                    for observation in observations:
                        local.add(observation)
                    frames=list(local.world.frames(local.world.revision,"spider",sid).values())
                    if not frames:
                        raise ValueError("empty origin recording")
                    world.put_frames("spider",sid,frames,anchor=dict(robot_id="spider",map_id=sid,
                        world_id=WORLD,T_world_submap=np.eye(4).tolist(),survey_revision="carpet-station-v1",zero_id=sid))
                finally:
                    local.world.close()
        if not any(place["id"]=="carpet-mark" for place in world.places()):
            world.save_place(dict(id="carpet-mark",name=saved["label"],label=saved["label"],kind="poi",
                                  world_id=WORLD,T_world_pose=np.eye(4).tolist(),robot_classes=["lafvin-spider"],
                                  tolerance=dict(distance_m=.15,yaw_rad=float(np.deg2rad(15))),
                                  zero_id=sid,frame="floor at initial sensor position, X initially forward"))
        frames=world.frames(world.revision,"spider",sid)
        return dict(world_id=WORLD,zero_id=sid,revision=world.revision,scans=len(frames),
                    returns=sum(len(f["ends"]) for f in frames.values()),cells=world.occupancy(limit=1)["cell_count"])
    finally:
        world.close()


def load_mount(directory):
    file=directory/"mount.json"
    if file.exists():
        cal=json.loads(file.read_text())
        if cal.get("receiver")==SOURCE:
            return cal["fit"]
    return None


def records(file):
    data=[json.loads(line) for line in file.open() if line.strip()]
    return list(paired([v for tag,v in data if tag=="r"],[v for tag,v in data if tag=="q"]))


def replay(recording, output, mount, state=None):
    with recording.open() as stream:
        rows = [json.loads(line) for line in stream if line.strip()]
    pairs = list(paired([v for tag,v in rows if tag=="r"], [v for tag,v in rows if tag=="q"]))
    if not pairs:
        raise ValueError("recording contains no paired C3 observations")
    marker = next((v for tag,v in rows if tag=="survey"), None)
    if marker and marker.get("version") != 2:
        raise ValueError("unrecognized mobile recording version")
    start = marker["zero_start"] if marker else pairs[0][0]["us"]
    end = marker["zero_end"] if marker else start+1600000
    zero = zero_pose([p for p in pairs if start <= p[0]["us"] <= end],marker.get("previous_floor") if marker else None)
    nav = marker.get("navigation") if marker else None
    room = None
    if nav:
        if state is None:
            raise ValueError("navigation replay requires the original saved survey")
        mapping = json.loads((state/"config.json").read_text())["mapping"]
        room = SavedRoom(mapping,state/SURVEYS,nav)
        if room.revision!=nav["revision"]:
            raise ValueError("navigation replay source revision differs from the recorded survey")
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    atomic_json(output/"zero.json", zero)
    mapper=StationMap(output, zero, uuid.uuid4().hex, mount)
    if marker:
        mapper.heading_offset = marker.get("initial_heading_deg",0.)
        if marker.get("reference_patches"):
            if state is None:
                raise ValueError("walking continuation replay requires the original survey world")
            cfg=json.loads((state/"config.json").read_text())["mapping"]
            parents=marker["reference_patches"]
            if isinstance(parents,dict):
                parents=[parents]
            world=RangeWorld(cfg["world_db"],WORLD,cfg.get("resolution_m",.1))
            try:
                for ref in reversed(parents):
                    prior_patches(world,mapper.patches,ref["survey"],ref["revision"])
            finally:
                world.close()
    try:
        localized = room is None
        if marker:
            by_tick = {p[0]["us"]:p for p in pairs}
            if room:
                mapper.reference_patches, mapper.explorer = room.patches, room.explorer
                mapper.heading_offset = nav["heading_prior"]
            for event, data in rows:
                if event not in ("view","navigation_fix","arrival_fix"):
                    continue
                views = [mapper.project(by_tick[t]) for t in data["ticks"]]
                if not views or not all(views):
                    raise ValueError("recorded viewpoint cannot be reconstructed")
                if event=="navigation_fix":
                    if room is None or localized:
                        raise ValueError("unexpected navigation fix in recording")
                    xy, correction, proof = locate_in_saved_room(views,room,nav["known_heading"],nav["at_mark"])
                    mapper.station_xy, mapper.heading_offset = xy, mapper.heading_offset+correction
                    mapper.path = [dict(xy_m=xy.tolist(),source="saved_room_panorama", **proof)]
                    localized = True
                    continue
                if not localized:
                    raise ValueError("navigation views precede a verified starting pose")
                if event=="arrival_fix":
                    fit = mapper.locate(views) if room else None
                    if fit is None:
                        raise ValueError("could not reproduce the final position check")
                    mapper.confirm_position(fit)
                    continue
                fit = mapper.locate(views) if data["register"] else None
                if data["register"] and fit is None:
                    raise ValueError("recorded walking position cannot be independently registered")
                mapper.admit(views, fit)
            if localized:
                atomic_json(output/"trajectory.json", dict(map_id=mapper.map_id, frame="carpet zero", positions=mapper.path))
        else:
            for p in pairs:
                mapper.add(p)
        result=dict(state="replay", localized=localized, **mapper.report(), exported_points=point_export(mapper,output))
        if not localized:
            result.pop("last_localized_xy_m",None)
        atomic_json(output/"status.json", result)
        return result
    finally:
        mapper.world.close()


def valid_id(request):
    return re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}",request) and request not in (
        "mount.json","latest.json","range.sqlite3","range.sqlite3-wal","range.sqlite3-shm")


def start(state, root, request, mission=None):
    mission = mission or dict(operation="survey",scope="room")
    if not valid_id(request):
        raise ValueError("invalid survey request id")
    path = root/request
    with (root/".live.lock").open("a") as lock:
        if (path/"status.json").exists():
            recorded = path/"request.json"
            original = json.loads(recorded.read_text()) if recorded.exists() else dict(operation="survey",scope="room")
            if mission != original:
                raise ValueError("request id already belongs to a different mission")
            return status(root, request)
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("another carpet survey is active")
        path.mkdir(mode=0o700)
        atomic_json(path/"request.json",mission)
        atomic_json(path/"status.json",dict(state="starting",run_id=request))
        try:
            with (path/"worker.log").open("x") as log:
                subprocess.Popen([sys.executable, __file__, "--state", str(state), "_worker", str(lock.fileno()), request],
                                 stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True,pass_fds=(lock.fileno(),))
        except OSError as e:
            atomic_json(path/"status.json",dict(state="unavailable",run_id=request,reason=str(e)))
            raise
        atomic_json(root/"latest.json",dict(run_id=request))
        return dict(state="starting",run_id=request)


def status(root, request):
    if not request:
        ref=root/"latest.json"
        if not ref.exists():
            return dict(state="idle")
        request=json.loads(ref.read_text())["run_id"]
    if not valid_id(request):
        raise ValueError("invalid request id")
    path=root/request
    continuation=path/"continuation.json"
    if continuation.exists():
        child=json.loads(continuation.read_text())["run_id"]
        if valid_id(child) and child!=request and (root/child/"status.json").exists():
            return status(root,child)
    result=json.loads((path/"status.json").read_text())
    if result["state"] in ("starting","mapping"):
        with (root/".live.lock").open("a") as lock:
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                pass
            else:
                result.update(state="interrupted",reason="worker exited; recordings and committed frames are retained")
    return result


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--state",type=Path,default=DEFAULT_STATE)
    subs=cli.add_subparsers(dest="command",required=True)
    subs.add_parser("preflight")
    configure = subs.add_parser("configure-world")
    configure.add_argument("--surveyed-start", action="store_true",
                           help="The carpet origin and initial heading correspond to the measured room's surveyed start")
    origin=subs.add_parser("import-origin")
    origin.add_argument("recording",type=Path)
    origin.add_argument("reference",type=Path)
    survey = subs.add_parser("start")
    survey.add_argument("request_id")
    survey.add_argument("--scope",choices=("room","connected"),default="room")
    survey.add_argument("--continue-initial",help="resume an interrupted in-place opening sweep in its original carpet frame")
    survey.add_argument("--origin-witness",help="original stationary native IMU witness run for an interrupted finite pose")
    survey.add_argument("--walk-from-overlap",action="store_true",help="take the first measured clear step from an overlapping survey segment")
    survey.add_argument("--opening-bearing-deg",type=float,help="seek a previously observed clear bearing and recheck a fresh neutral scan")
    recovery=subs.add_parser("continue-walk",help="resume multi-station mapping from registered post-step observations")
    recovery.add_argument("request_id")
    recovery.add_argument("--survey",required=True)
    recovery.add_argument("--origin-witness",required=True)
    recovery.add_argument("--support-scan",default="post-step-support")
    recovery.add_argument("--continue-support",help="extend a recorded supplementary scan from its stationary checkpoint")
    nav = subs.add_parser("navigate")
    nav.add_argument("request_id")
    nav.add_argument("--survey",help="source survey ID; defaults to the latest usable walking survey")
    nav.add_argument("--from-mark",action="store_true",help="spider has been placed at its original mark and heading")
    target = nav.add_mutually_exclusive_group(required=True)
    target.add_argument("--place",help="named place ID in the spider world")
    target.add_argument("--xy",nargs=2,type=float,metavar=("X","Y"),help="metres in the carpet frame")
    subs.add_parser("_worker").add_argument("worker",nargs=2)
    for name in ("status","stop"):
        subs.add_parser(name).add_argument("request_id",nargs="?")
    p=subs.add_parser("replay")
    p.add_argument("recording",type=Path)
    p.add_argument("--output",type=Path,required=True)
    p=subs.add_parser("calibrate")
    p.add_argument("recordings",type=Path,nargs="+")
    args=cli.parse_args()
    state=args.state.expanduser().resolve()
    root=state/SURVEYS
    if args.command in ("calibrate","start","navigate","configure-world"):
        root.mkdir(mode=0o700,parents=True,exist_ok=True)
    if args.command=="configure-world":
        return configure_world(state, surveyed_start=args.surveyed_start)
    if args.command=="import-origin":
        return import_origin(state,args.recording,args.reference)
    if args.command=="_worker":
        fd,request=args.worker
        if not valid_id(request) or not os.path.samestat(os.fstat(int(fd)), (root/".live.lock").stat()):
            raise ValueError("worker requires the active survey lock")
        fcntl.flock(int(fd),fcntl.LOCK_EX|fcntl.LOCK_NB)
        job=json.loads((root/request/"request.json").read_text())
        if job.get("operation")=="continue_walk":
            from spider_station_recovery import continue_walk
            return asyncio.run(continue_walk(state,root/request,job))
        result=asyncio.run(live(state,root/request,job))
        if (job.get("operation")=="survey" and result.get("state")=="partial"
                and result.get("phase")=="localizing_after_gait" and result.get("forward_commands")==1
                and (root/request/"settled-actuator.json").exists() and (root/request/"witnessed-start.jsonl").exists()
                and not (root/request/"stop").exists()):
            from spider_station_recovery import continue_walk
            child=request[:58]+"-registered-"+hashlib.sha256(request.encode()).hexdigest()[:8]
            destination=root/child
            destination.mkdir(mode=0o700)
            restart=dict(operation="continue_walk",source_survey=request,origin_witness=request,support_scan="post-step-support")
            atomic_json(destination/"request.json",restart)
            atomic_json(destination/"status.json",dict(state="starting",run_id=child))
            atomic_json(root/request/"continuation.json",dict(run_id=child))
            atomic_json(root/"latest.json",dict(run_id=child))
            return asyncio.run(continue_walk(state,destination,restart))
        return result
    if args.command=="preflight":
        async def check():
            async with Hardware(state) as hw:
                q,r,m=await hw.read()
                return dict(state="ready" if q and r and m.get("command_route_ready") and hw.mapping.get("world_id")==WORLD else "waiting_for_hardware",
                            world_id=hw.mapping.get("world_id"),
                            installed=True,receiver=SOURCE, fresh_attitude=bool(q),fresh_lidar=bool(r),
                            attitude_basis=q.get("attitude_basis","rotation_vector") if q else None,
                            actuator_ready=bool(m.get("command_route_ready")),mount=load_mount(root))
        return asyncio.run(check())
    if args.command=="calibrate":
        obs=[]
        for file in args.recordings:
            for scan,q,rot in records(file):
                floor=floor_plane(cloud(scan)[0])
                if floor:
                    obs.append((floor[0],rot.inv().apply(UP)))
        fit=fit_mount(obs)
        if fit is None:
            raise ValueError("insufficient independent paired tilt observations for mount calibration")
        result=dict(receiver=SOURCE,fit=fit,recordings={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in args.recordings})
        atomic_json(root/"mount.json",result)
        return result
    if args.command=="replay":
        return replay(args.recording,args.output,load_mount(root),state)
    if args.command=="start":
        mission = dict(operation="survey",scope=args.scope)
        if args.continue_initial:
            if not valid_id(args.continue_initial):
                raise ValueError("invalid previous survey id")
            mission["continue_initial"] = args.continue_initial
        if args.origin_witness:
            if not args.continue_initial or not valid_id(args.origin_witness):
                raise ValueError("a valid original witness and previous in-place survey are required")
            mission["origin_witness"]=args.origin_witness
        if args.walk_from_overlap:
            if not args.continue_initial:
                raise ValueError("walking continuation requires a previous survey")
            mission["walk_from_overlap"]=True
        if args.opening_bearing_deg is not None:
            if not args.walk_from_overlap or not np.isfinite(args.opening_bearing_deg):
                raise ValueError("opening bearing requires a walking continuation and a finite angle")
            mission["opening_bearing_deg"]=args.opening_bearing_deg
        return start(state, root, args.request_id,mission)
    if args.command=="continue-walk":
        if not all(valid_id(v) for v in (args.survey,args.origin_witness,args.support_scan)):
            raise ValueError("invalid survey, witness or support-scan ID")
        mission=dict(operation="continue_walk",source_survey=args.survey,
                     origin_witness=args.origin_witness,support_scan=args.support_scan)
        if args.continue_support is not None:
            if not valid_id(args.continue_support) or args.continue_support == args.support_scan:
                raise ValueError("a distinct recorded supplementary scan ID is required")
            mission["continue_support"]=args.continue_support
        return start(state,root,args.request_id,mission)
    if args.command=="navigate":
        if args.survey is not None and not valid_id(args.survey):
            raise ValueError("invalid source survey id")
        if args.xy and not np.all(np.isfinite(args.xy)):
            raise ValueError("destination must contain finite coordinates")
        return start(state,root,args.request_id,dict(operation="navigate",survey=args.survey,
                     from_mark=args.from_mark,place=args.place,xy=args.xy))
    current=status(root,args.request_id)
    if args.command=="stop" and current["state"] in ("starting","mapping"):
        (root/current["run_id"]/"stop").touch()
        return dict(state="stop_requested",run_id=current["run_id"])
    return current


if __name__=="__main__":
    os.umask(0o077)
    try:
        print(json.dumps(main(),allow_nan=False))
    except (OSError,ValueError,KeyError) as exc:
        print(json.dumps(dict(state="unavailable",reason=str(exc))))
        sys.exit(1)
