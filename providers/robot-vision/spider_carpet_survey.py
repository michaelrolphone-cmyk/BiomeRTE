"""On-demand spider room survey. Only 'start' can acquire the live actuator."""
import argparse
import asyncio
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

from range_world import RangeWorld, transform_points
from spider_factory_routines import ROUTINES
from spider_survey_map import SOURCE, UP, StationMap, cloud, delta_heading, fit_mount, floor_plane, paired, rotation, zero_pose
from vision_config import atomic_json

REPO = Path(__file__).resolve().parents[2]
sys.path.extend([str(REPO), str(REPO / "deploy/portable-services/source")])
from local_robot_stream import LocalRobotStreams, private_endpoint

DEFAULT_STATE = Path.home() / ".local/share/biome-spider-vision"
SURVEYS = "surveys/carpet-station"
WORLD = "spider-carpet-station"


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
                us=data["observed_monotonic_us"], q=data["quaternion_wxyz"],
                accuracy=data["accuracy"], gyro=[g[k] for k in "xyz"] if g.get("valid") else None,
                age_ms=s["effective_age_ms"], t=time.time())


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
        return raw_attitude(a), raw_lidar(r), m

    async def command(self, mode, action):
        now = int(time.time()*1000)
        m = dict(type="spider.command", robot_id="spider", id=uuid.uuid4().hex, mode=mode, action=action,
                 issued_at_ms=now, expires_at_ms=now+850)
        return (await self.bound(m))["result"]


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
            raise ValueError("turn stalled or reversed on the carpet")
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


class Capture:
    def __init__(self, hw, path, raw):
        self.hw, self.path, self.raw = hw, path, raw
        self.scans, self.imu = deque(maxlen=80), deque(maxlen=160)
        self.zero = self.mapper = self.session = self.sequence = None
        self.state = {}
        self.last_data = time.monotonic()
        self.previous_sequence = self.mode = None
        self.last_mapped = time.monotonic()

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
                if not 0 < dt < 1.0:
                    raise ValueError("attitude capture discontinuity")
                old, current = rotation(previous), rotation(row)
                up_at_zero = self.mapper.origin.inv().apply(UP)
                if current.inv().apply(UP) @ up_at_zero < np.cos(np.deg2rad(42)):
                    raise ValueError("tilt exceeds the in-place survey envelope")
                if previous.get("gyro") is not None and row.get("gyro") is not None:
                    speed=max(np.linalg.norm(v["gyro"]) for v in (previous,row))
                    if (current*old.inv()).magnitude() > max(.23,1.7*speed*dt+.12):
                        raise ValueError("attitude jumped without corresponding angular velocity")
            if buf and (row["boot"],row["us"]) == (buf[-1]["boot"],buf[-1]["us"]):
                continue
            buf.append(row)
            self.raw.write(json.dumps([tag,row],separators=(",",":"))+"\n")
        if q and r:
            self.last_data = time.monotonic()
        if self.mapper:
            if time.monotonic()-self.last_data > 1.4:
                raise ValueError("C3 telemetry interrupted")
            candidates = [s for s in self.scans if self.mapper.last_tick < s["us"] <= self.imu[-1]["us"]]
            for pair in paired(candidates, self.imu):
                if self.mapper.add(pair):
                    self.last_mapped = time.monotonic()
            if time.monotonic()-self.last_mapped > 12:
                raise ValueError("no range scans could be localized")
        return q, r

    async def acquire_zero(self):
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
                zero = zero_pose(points)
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
                return delta_heading(Rotation.concatenate([rotation(q) for q in rows]).mean(), self.mapper.origin)
            await asyncio.sleep(.06)
        raise ValueError("attitude did not settle between actions")

    async def action(self, mode, action):
        q,r = await self.sample()
        m = idle_motion(self.state)
        if (not q or not r or m.get("session")!=self.session or m.get("state")!=0 or m.get("routine")
                or m.get("last_acknowledged_sequence") != self.previous_sequence):
            raise ValueError("survey lost its idle sensor or actuator binding")
        # This call is a single finite routine or one gait. Never repeat an uncertain command.
        cycles_before = m.get("completed_walk_cycles")
        reply = await self.hw.command(mode, action)
        if reply.get("delivery")!="queued" or reply.get("session")!=self.session:
            raise ValueError(reply.get("reason","actuator did not queue this command"))
        self.sequence, self.mode = reply["sequence"], mode
        target = self.sequence + (len(ROUTINES["fighting"])-1 if mode=="routine" else 0)
        until = time.monotonic() + (13. if mode=="routine" else 6.)
        while time.monotonic()<until:
            await self.sample()
            m = idle_motion(self.state)
            ack = m.get("last_acknowledged_sequence",-1)
            if m.get("session") != self.session or ack>target or m.get("control_source")=="infrared":
                raise ValueError("actuator ownership changed")
            if ack==target and m.get("state")==0 and not m.get("routine") and m.get("control_source")=="socket":
                if mode=="gait" and m.get("completed_walk_cycles") == cycles_before:
                    raise ValueError("turn returned without a completed gait cycle")
                self.previous_sequence = target
                self.sequence = None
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
    # One representative point per 4 cm voxel for a portable 3-D deliverable.
    cells = {}
    for frame in mapper.world.frames(mapper.world.revision,"spider",mapper.map_id).values():
        for xyz in transform_points(frame["pose"],frame["ends"]):
            cells[tuple(np.floor(xyz/.04).astype(int))]=xyz
    with (directory/"room.ply.tmp").open("w") as f:
        f.write(f"ply\nformat ascii 1.0\ncomment metres, X forward at zero, Y left, Z up\nelement vertex {len(cells)}\n")
        f.write("property float x\nproperty float y\nproperty float z\nend_header\n")
        for xyz in cells.values():
            f.write("%.4f %.4f %.4f\n"%tuple(xyz))
    (directory/"room.ply.tmp").replace(directory/"room.ply")
    return len(cells)


async def live(state, path):
    started = time.monotonic()
    result = dict(state="starting", run_id=path.name, measured_turn_deg=0., source=SOURCE)
    def publish():
        atomic_json(path/"status.json", result)
    publish()
    mapper = None
    try:
        async with Hardware(state) as hw:
            if hw.mapping.get("world_id") != WORLD or not hw.mapping.get("world_db"):
                raise ValueError("spider station world has not been configured")
            with (path/"raw.jsonl").open("x", buffering=1) as raw:
                cap = Capture(hw,path,raw)
                zero, first = await cap.acquire_zero()
                zero.update(run_id=path.name, frame="carpet mark under LiDAR, +X initial forward, +Y left, +Z up")
                atomic_json(path/"zero.json", zero)
                mapper = StationMap(path, zero, path.name, load_mount(state/SURVEYS),
                                    world_file=hw.mapping["world_db"], resolution=hw.mapping.get("resolution_m", .1))
                for p in first:
                    mapper.add(p)
                if not mapper.scans:
                    raise ValueError("no admitted metric rays at zero")
                cap.zero, cap.mapper = zero, mapper
                sweep = TurnSweep()
                result.update(state="mapping", **mapper.report())
                publish()
                bearing = 0.
                last_swept = None
                try:
                    for turn in range(150):
                        # Roughly 20 degrees between sweeps leaves overlap in the 45-degree LiDAR view.
                        if last_swept is None or abs(sweep.turn-last_swept)>=18 or abs(sweep.turn)>=360:
                            await cap.action("routine","fighting")
                            last_swept = sweep.turn
                        settled = await cap.stable()
                        if abs((settled-bearing+180)%360-180)>16:
                            raise ValueError("neutral heading changed outside a commanded turn")
                        bearing = settled
                        report = mapper.report()
                        result.update(report, measured_turn_deg=round(sweep.turn,1), turns=turn)
                        publish()
                        if sweep.complete(report):
                            result["state"]="complete"
                            break
                        if abs(sweep.turn)>425 or time.monotonic()-started>780:
                            raise ValueError("survey envelope ended with incomplete coverage")
                        start_us=cap.imu[-1]["us"]
                        await cap.action("gait","turn_left")
                        after = await cap.stable()
                        sweep.observe(bearing,after,cap.gyro_turn(start_us))
                        bearing = after
                    else:
                        raise ValueError("finite turn budget exhausted")
                finally:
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
                result.update(mapper.report(), exported_points=point_export(mapper,path))
            finally:
                mapper.world.close()
        publish()
    return result


def configure_world(state):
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
    if (mapping.get("world_id"),mapping.get("world_db")) != (WORLD,target):
        previous = root/"previous-world.json"
        if not previous.exists():
            atomic_json(previous, {k:mapping.get(k) for k in ("world_id","world_db")})
        mapping.update(world_id=WORLD,world_db=target)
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
            world.save_place(dict(id="carpet-mark",name=saved["label"],T_world_pose=np.eye(4).tolist(),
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


def replay(recording, output, mount):
    pairs = records(recording)
    if not pairs:
        raise ValueError("recording contains no paired C3 observations")
    zero = zero_pose([p for p in pairs if p[0]["us"]-pairs[0][0]["us"]<=1600000])
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    atomic_json(output/"zero.json", zero)
    mapper=StationMap(output, zero, uuid.uuid4().hex, mount)
    try:
        for p in pairs:
            mapper.add(p)
        result=dict(state="replay", **mapper.report(), exported_points=point_export(mapper,output))
        atomic_json(output/"status.json", result)
        return result
    finally:
        mapper.world.close()


def valid_id(request):
    return re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}",request) and request not in (
        "mount.json","latest.json","range.sqlite3","range.sqlite3-wal","range.sqlite3-shm")


def start(state, root, request):
    if not valid_id(request):
        raise ValueError("invalid survey request id")
    path = root/request
    with (root/".live.lock").open("a") as lock:
        if (path/"status.json").exists():
            return status(root, request)
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("another carpet survey is active")
        path.mkdir(mode=0o700)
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
    subs.add_parser("configure-world")
    origin=subs.add_parser("import-origin")
    origin.add_argument("recording",type=Path)
    origin.add_argument("reference",type=Path)
    subs.add_parser("start").add_argument("request_id")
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
    if args.command in ("calibrate","start","configure-world"):
        root.mkdir(mode=0o700,parents=True,exist_ok=True)
    if args.command=="configure-world":
        return configure_world(state)
    if args.command=="import-origin":
        return import_origin(state,args.recording,args.reference)
    if args.command=="_worker":
        fd,request=args.worker
        if not valid_id(request) or not os.path.samestat(os.fstat(int(fd)), (root/".live.lock").stat()):
            raise ValueError("worker requires the active survey lock")
        fcntl.flock(int(fd),fcntl.LOCK_EX|fcntl.LOCK_NB)
        return asyncio.run(live(state,root/request))
    if args.command=="preflight":
        async def check():
            async with Hardware(state) as hw:
                q,r,m=await hw.read()
                return dict(state="ready" if q and r and m.get("command_route_ready") and hw.mapping.get("world_id")==WORLD else "waiting_for_hardware",
                            world_id=hw.mapping.get("world_id"),
                            installed=True,receiver=SOURCE, fresh_attitude=bool(q),fresh_lidar=bool(r),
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
        return replay(args.recording,args.output,load_mount(root))
    if args.command=="start":
        return start(state, root, args.request_id)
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
