"""Pushed VL53L5CX zone depths fused with the existing visual SLAM map.

Transforms map optical sensor coordinates (right, down, forward) to front camera.
Depth is axial/perpendicular, as reported by the VL53L5CX ULD, not radial range.
Mounts and zone orientation are configurable; initial mounts are provisional.
"""
import copy, hashlib, json, math, sqlite3, threading, time
from collections import deque
import numpy as np
import publication_trace
from navigation_frames import rigid_transform
from vision_config import atomic_json
from sensor_profile import installed_mounts, profile_packet, sensors, validate_rig

# ST DS13754, sections 7.2.4 and 7.3.3, characterizes metric accuracy from 20 mm.
VL53L5CX_MIN_METRIC_DISTANCE_MM = 20

def vl53l5cx_optics():
    return dict(fov_horizontal_deg=45., fov_vertical_deg=45., flip_x=True, flip_y=True,
                valid_statuses=[5, 9], distance_semantics="axial_z")


def defaults():
    front=np.eye(4);front[1,3]=-.02
    rear=np.diag([-1.,1.,-1.,1.]);rear[1,3]=-.02;rear[2,3]=-.0762
    return {"schema":"rover.sensor-rig/1","revision":1,"lidar":{
        name:{"camera_id":name,"T_front_camera_sensor_m":T.tolist(),
              **vl53l5cx_optics(),"module_size_m":[.025,.025,.005],
              "qualification":"provisional_20mm_above_corresponding_camera",
              "zone_orientation":"ST_lens_inverts_both_axes_provisional_mount_orientation"}
        for name,T in (("front",front),("rear",rear))}}

def validate_config(value, robot_id=None):
    if isinstance(value, dict) and value.get("schema") == "robot.sensor-rig/2":
        validate_rig(value)
        result = copy.deepcopy(value)
        # Older visual mapping code consumes a projection into the primary camera.
        primary = next(iter(sensors(value, "camera")), {})
        lidar = {}
        for row in sensors(value, "lidar"):
            # Nominal geometry belongs in the inventory and display. Metric projection
            # requires a measured relationship between this optical head and the camera.
            if (row["qualification"] not in ("measured", "calibrated", "validated") or
                    primary.get("qualification") not in ("measured", "calibrated", "validated")):
                continue
            pose, camera = row["T_robot_sensor"], primary.get("T_robot_sensor")
            if pose is None or camera is None:
                continue
            depth = row.get("depth", {})
            if not isinstance(depth, dict) or set(depth) - {"fov_horizontal_deg", "fov_vertical_deg",
                    "flip_x", "flip_y", "valid_statuses", "distance_semantics"}:
                raise ValueError("invalid_lidar_optics")
            mount = dict(vl53l5cx_optics(), **depth)
            mount.update(camera_id=primary["facing"], T_body_sensor=pose, T_front_camera_sensor_m=np.linalg.solve(camera, pose).tolist(),
                         qualification=row["qualification"], validated=True)
            lidar[row["facing"]] = mount
        validate_config({"schema": "rover.sensor-rig/1", "revision": 1, "lidar": lidar})
        result["lidar"] = lidar
        if type(value.get("revision")) is not int or value["revision"] < 1:
            raise ValueError("sensor_rig_revision")
        if robot_id is not None and value.get("robot_id") != robot_id:
            raise ValueError("sensor_rig_robot_mismatch")
        return result
    if not isinstance(value,dict) or value.get("schema")!="rover.sensor-rig/1":
        raise ValueError("sensor_rig_schema")
    if type(value.get("revision")) is not int or value["revision"]<1:
        raise ValueError("sensor_rig_revision")
    if robot_id is not None and value.get("robot_id") != robot_id:
        raise ValueError("sensor_rig_robot_mismatch")
    if not isinstance(value.get("lidar"), dict) or len(value["lidar"]) > 16:
        raise ValueError("sensor_rig_lidar_dictionary_required")
    for name,row in value["lidar"].items():
        if not isinstance(name, str) or not name or not isinstance(row, dict):
            raise ValueError("invalid_lidar_mount")
        if robot_id is not None and (row.get("camera_id") not in ("front", "rear") or row.get("validated") is not True):
            raise ValueError("calibrated_lidar_mount_required")
        if "projection_camera_id" in row and row["projection_camera_id"] not in (None, "front", "rear"):
            raise ValueError("invalid_lidar_projection_camera")
        rigid_transform(row["T_front_camera_sensor_m"])
        for key in ("fov_horizontal_deg","fov_vertical_deg"):
            if type(row.get(key)) not in (int,float) or not 0<row[key]<180:raise ValueError(key)
        if row.get("distance_semantics") not in ("axial_z","radial"):raise ValueError("lidar_distance_semantics")
        if any(type(row.get(key)) is not bool for key in ("flip_x","flip_y")):raise ValueError("zone_orientation")
        if not row.get("valid_statuses") or any(type(v) is not int for v in row["valid_statuses"]):raise ValueError("lidar_target_status")
    return copy.deepcopy(value)

def metric_zones(row, valid_statuses, capture_us):
    """Yield valid native ranges without assuming a calibrated sensor mount."""
    if not row.get("valid") or row.get("ready") is False:
        return
    observed = row.get("observed_monotonic_us")
    if (type(capture_us) is not int or type(observed) is not int or observed < 0
            or not 0 <= capture_us - observed <= 1_000_000):
        return
    n = row.get("resolution", 64)
    distances, statuses = row.get("distance_mm"), row.get("target_status")
    if (type(n) is not int or n not in (16, 64) or not isinstance(distances, list)
            or not isinstance(statuses, list) or len(distances) != n or len(statuses) != n):
        return
    for index, (distance, status) in enumerate(zip(distances, statuses)):
        if (type(distance) in (int, float) and math.isfinite(distance)
                and distance >= VL53L5CX_MIN_METRIC_DISTANCE_MM and status in valid_statuses):
            yield index, distance, status


def zone_points(row,mount,capture_us):
    tx=math.tan(math.radians(mount["fov_horizontal_deg"])/2)
    ty=math.tan(math.radians(mount["fov_vertical_deg"])/2)
    out=[]
    side = 4 if row.get("resolution") == 16 else 8
    for i, distance, status in metric_zones(row, mount["valid_statuses"], capture_us):
        x=(2*((i%side+.5)/side)-1)*tx;y=(2*((i//side+.5)/side)-1)*ty
        if mount["flip_x"]:x=-x
        if mount["flip_y"]:y=-y
        ray=np.array([x,y,1.]);z=distance/1000
        point=ray*z if mount["distance_semantics"]=="axial_z" else ray/np.linalg.norm(ray)*z
        out.append({"zone":i,"xyz_sensor_m":point.tolist(),"depth_m":float(point[2]),"target_status":status})
    return out

def scale_matches(native_camera_points,points,mount,side=8,scale=None):
    """Associate only interior-zone, frontmost visual landmarks with measured depth."""
    T=np.asarray(mount["T_front_camera_sensor_m"]);native=np.asarray(native_camera_points)
    if native.size==0:return []
    q=(native-T[:3,3]/scale)@T[:3,:3] if scale else native@T[:3,:3]
    tx=math.tan(math.radians(mount["fov_horizontal_deg"])/2);ty=math.tan(math.radians(mount["fov_vertical_deg"])/2)
    bins={}
    for index,p in enumerate(q):
        if not np.isfinite(p).all() or p[2]<=0:continue
        u=(p[0]/p[2]/tx+1)*side/2;v=(p[1]/p[2]/ty+1)*side/2
        if mount["flip_x"]:u=side-u
        if mount["flip_y"]:v=side-v
        if not 0<=u<side or not 0<=v<side:continue
        # Zone boundary associations are ambiguous.
        if min(u%1,1-u%1,v%1,1-v%1)<.1:continue
        zone=int(v)*side+int(u)
        if zone not in bins or p[2]<bins[zone][1]:bins[zone]=(index,p[2])
    shift=float((T[:3,:3].T@T[:3,3])[2])
    matches=[]
    for point in points:
        found=bins.get(point["zone"])
        if found:
            index,z=found
            native_z=z+(shift/scale if scale else 0.)
            if native_z<=0:continue
            factor=(point["depth_m"]+shift)/native_z
            if math.isfinite(factor) and factor>0:matches.append((index,factor,point["zone"]))
    return matches

class LidarFusion:
    def __init__(self,service):
        self.survey_landmarks = None
        if getattr(service,'atlas',None) is not None:
            from survey_lidar_landmarks import SurveyLidarLandmarks
            self.survey_landmarks=SurveyLidarLandmarks(service.state_dir,service.atlas, state_path=getattr(service, "tof_path", None))
            service.atlas.survey_lidar=self.survey_landmarks
        self.service=service
        name = "gimbal-sensor-rig.json" if getattr(service, "robot_definition", {}).get("gimbal") else "sensor-rig.json"
        self.path=service.state_dir/name
        self.robot_id = (getattr(service, "robot_identity", {}).get("robot_id")
                         if not getattr(service, "legacy_rover", True) else None)
        self.profile = getattr(service, "sensor_profile", None)
        if self.robot_id is None:
            initial = defaults()
        elif self.profile is not None:
            initial = validate_config({**self.profile, "revision": 1, "robot_id": self.robot_id}, self.robot_id)
        else:
            initial = {"schema": "rover.sensor-rig/1", "revision": 1, "robot_id": self.robot_id, "lidar": {}}
        self.config = validate_config(json.loads(self.path.read_text()), self.robot_id) if self.path.exists() else initial
        if self.profile and self.config.get("schema") == "robot.sensor-rig/2":
            self.config.update(installed_mounts(self.profile, self.config))
        if (self.profile and self.robot_id is not None and self.config.get("schema") == "rover.sensor-rig/1"
                and not self.config["lidar"]):
            # Installed non-rover defaults held an empty lidar table (possibly with legacy registry rows).
            custom = [row for row in self.config.get("sensors", []) if not row.get("native")]
            self.config = {**initial, "registry": custom, "revision": self.config["revision"]}
            atomic_json(self.path, self.config)
        self.stamp=None;self.lock=threading.RLock();self.event=threading.Event();self.stop=threading.Event()
        # SQLite transactions/reads may block on storage; raw state must not.
        # Never hold this lock and the state lock at the same time.
        self.db_lock=threading.Lock()
        # Serialize configuration I/O separately from raw state. If both are
        # needed, acquire config_lock before the short-lived state lock.
        self.config_lock=threading.Lock()
        self.pending=None;self.latest=None;self.raw_latest=None;self.visual=deque(maxlen=128);self.scale=None;self.error=None
        from local_lidar_slam import LocalLidarSlam
        self.local_slam=LocalLidarSlam(service,self.survey_landmarks)
        self.scans = {name:deque(maxlen=64) for name in self.config["lidar"]}
        self.head_receipts = dict.fromkeys(self.declared_heads())
        self.processed=0;self.dropped=0;self.last_key=None;self.thread=None
        self.db=sqlite3.connect(str(service.state_dir/"lidar-map.sqlite3"),check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS voxels(map_id TEXT,anchor_id TEXT,voxel TEXT,data TEXT,PRIMARY KEY(map_id,anchor_id,voxel))")
        self.db.commit()
    def start(self):
        self.thread=threading.Thread(target=self._run,name="slam-lidar-fusion",daemon=True);self.thread.start();return self
    def configure(self,value):
        config=validate_config(value,self.robot_id)
        if self.profile and config.get("schema") == "robot.sensor-rig/2":
            config.update(installed_mounts(self.profile, config))
        with self.config_lock:
            with self.lock:
                config["revision"]=max(self.config["revision"]+1,config["revision"])
            atomic_json(self.path,config)
            with self.lock:
                self.config=config
                if self.profile and config.get("schema") == "robot.sensor-rig/2":
                    self.profile = {k:config[k] for k in ("schema","sensors")}
                    self.service.sensor_profile = self.service.robot_definition["rig"] = self.profile
                self.scale=None
                self.head_receipts = dict.fromkeys(self.declared_heads())
                self.scans={name:deque(maxlen=64) for name in config["lidar"]}
        return self.status()
    def enqueue(self,packet,interval):
        if not packet.get("lidar"):return
        if self.robot_id is not None:
            role = packet.get("camera_id")
            declarations = self.config if self.config.get("schema") == "robot.sensor-rig/2" else self.profile
            primary = next(iter(sensors(declarations, "camera")), {}) if declarations else {}
            if (packet.get("receiver_id") == self.service.config["camera"].get("source_id") and
                    (not primary or role is None or role in primary["hardware"].get("wire_ids", []) or role == primary.get("facing"))):
                role = self.service.primary_camera_role
                packet = dict(packet, camera_id=role)
            if declarations and (not self.config.get("lidar") or self.config.get("schema") == "robot.sensor-rig/2"):
                packet = profile_packet(declarations, packet)
            if role == self.service.primary_camera_role:
                expected = self.service.config["camera"]["source_id"]
            elif role == "rear":
                rear = self.service.camera_rig.sensors.config or {}
                expected = rear.get("receiver_id")
            else:
                return
            if not expected or packet.get("receiver_id") != expected:
                return
        with self.lock:
            capture=packet.get("capture_monotonic_us")
            for raw in packet["lidar"].get("sensors",[]):
                name=raw.get("id")
                us=raw.get("observed_monotonic_us")
                mount = self.config["lidar"].get(name)
                if mount is None or not isinstance(us,int) or not isinstance(capture,int):
                    continue
                if self.robot_id is not None and mount["camera_id"] != role:
                    continue
                history=self.scans.setdefault(name,deque(maxlen=64))
                identity=(packet.get("receiver_id"),packet.get("boot_id"),us)
                if history and history[-1][0]==identity:continue
                if not (0<=capture-us<=1000000 and len(interval)==2):continue
                dt=(capture-us)/1e6
                history.append((identity,(interval[0]-dt,interval[1]-dt),raw,capture,self.service.map_id))
            if self.pending:self.dropped+=1
            self.raw_latest=(copy.deepcopy(packet),list(interval),time.monotonic())
            # Different boards can report on alternating ticks. Retain one independent
            # receipt per declared head, including heads with unmeasured extrinsics.
            if len(interval) == 2:
                for row in self.raw_latest[0]["lidar"].get("sensors", ()):
                    name = row.get("id")
                    if name not in self.head_receipts:
                        continue
                    stream = (packet.get("receiver_id"), packet.get("boot_id"))
                    previous = self.head_receipts.get(name)
                    tick = row.get("observed_monotonic_us")
                    if (previous and previous[0] == stream and type(tick) is int
                            and type(previous[1]) is int and type(previous[2]) is int
                            and 0 <= tick <= previous[1] <= previous[2]
                            and row.get("valid") and row.get("ready") is not False):
                        continue
                    self.head_receipts[name] = (stream, tick, capture, interval[0], row)
            self.pending=(copy.deepcopy(packet),list(interval),self.service.map_id)
        self.event.set()
    def declared_heads(self):
        return set(self.config["lidar"]) | {
            row["facing"] for row in (self.profile or {}).get("sensors", ()) if row["type"] == "lidar"
        }

    def head_readiness(self, sensor, now):
        name = sensor["facing"]
        with self.lock:
            receipt = self.head_receipts.get(name)
            optics = self.config["lidar"].get(name) or sensor.get("depth", {})
        return self.receipt_health(receipt, optics, now)

    @staticmethod
    def receipt_health(receipt, optics, now):
        if receipt is None:
            return {"ready": False, "age_s": None, "reason": "no_range_observation"}
        _, tick, capture, received, row = receipt
        age = None
        if type(capture) is int and type(tick) is int and 0 <= tick <= capture:
            age = now - received + (capture - tick) / 1e6
        streaming = age is not None and 0 <= age <= 1 and bool(row.get("valid")) and row.get("ready") is not False
        count = sum(1 for _ in metric_zones(row, optics.get("valid_statuses", (5, 9)), capture))
        ready = streaming and count > 0
        return {"ready": ready, "age_s": age, "streaming": streaming, "qualified_zones": count,
                "reason": None if ready else ("no_qualified_ranges" if streaming else "range_observation_unavailable")}

    def snapshot(self):
        # enqueue replaces receipts and configure replaces the rig. Keep a
        # coherent view while copying the grids away from the ingress lock.
        with self.lock:
            receipts = dict(self.head_receipts)
            mounts = self.config["lidar"]
            declarations = {s["facing"]: s for s in (self.profile or {}).get("sensors", ())
                            if s["type"] == "lidar"}
            wall_time = time.time()
            now = time.monotonic()
        heads = []
        for name, receipt in sorted(receipts.items()):
            sensor = declarations.get(name, {})
            health = self.receipt_health(receipt, mounts.get(name) or sensor.get("depth", {}), now)
            age = health["age_s"]
            source, row = (receipt[0], receipt[4]) if receipt else ((None, None), None)
            heads.append({**health, "sensor_id": sensor.get("id", "lidar." + name), "facing": name,
                          "receiver_id": source[0], "boot_id": source[1], "raw": copy.deepcopy(row),
                          "observed_monotonic_lower_s": now - age if age is not None else None,
                          "observed_at_lower_ms": int(1000 * (wall_time - age)) if age is not None else None})
        return {"units": "mm", "sensors": heads}

    def for_camera(self,frame,name,cal,camera_mount=None):
        with self.lock:
            config = self.config
            sensors = [sensor for sensor, mount in sorted(config["lidar"].items())
                       if mount.get("projection_camera_id", mount.get("camera_id", sensor)) == name]
        observations = []
        for index, sensor in enumerate(sensors):
            result = self._for_sensor(frame, sensor, name, cal, camera_mount)
            if result and result["rig_revision"] == config["revision"]:
                observations.append((index, result))
        with self.lock:
            if self.config is not config or not observations:
                return None
        if len(sensors) == 1:
            return observations[0][1]
        # A camera can see more than one mounted depth grid. Preserve separate
        # zone IDs, and keep the nearest measured surface when grids overlap.
        merged = observations[0][1].copy()
        merged["depth"] = np.zeros_like(merged["depth"])
        merged["zones"] = np.full_like(merged["zones"], -1)
        for index, scan in observations:
            depth = scan["depth"]
            closer = (depth > 0) & ((merged["depth"] == 0) | (depth < merged["depth"]))
            merged["depth"][closer] = depth[closer]
            merged["zones"][closer] = scan["zones"][closer] + index * 64
        merged["sensor_ids"] = [scan["sensor_id"] for _, scan in observations]
        merged["scan_id"] = "|".join(scan["sensor_id"] + ":" + scan["scan_id"] for _, scan in observations)
        skews = [scan["skew_bound_s"] for _, scan in observations]
        merged["skew_bound_s"] = max(skews) if all(skew is not None for skew in skews) else None
        return merged

    def _for_sensor(self,frame,name,role,cal,camera_mount=None):
        from native_lidar_depth import project_depth
        packet=frame.get("sensor_packet") or {}
        boot=(packet.get("receiver_id"),packet.get("boot_id"))
        image_us=frame.get("capture_monotonic_us")
        if not isinstance(image_us,int):image_us=packet.get("capture_monotonic_us")
        interval=frame.get("capture_host_monotonic_interval_s")
        tick=getattr(getattr(self.service,"sensor_ticks",None),"_push_snapshot",None)
        if role=="front" and tick and isinstance(image_us,int) and boot==(tick[0].get("receiver_id"),tick[0].get("boot_id")):
            delta=(image_us-tick[0]["capture_monotonic_us"])/1e6
            interval=[x+delta for x in tick[1]]
        with self.lock:
            history=list(self.scans.get(name,()))
            mount=copy.deepcopy(self.config["lidar"].get(name))
            revision=self.config["revision"]
        if not mount:return None
        candidates=[]
        for identity,window,raw,capture,map_id in history:
            if map_id!=self.service.map_id:continue
            if identity[:2]==boot and isinstance(image_us,int):
                error=abs(image_us-identity[2])/1e6
            elif interval is not None and len(interval)==2:
                error=max(abs(interval[1]-window[0]),abs(window[1]-interval[0]))
            else:continue
            if error<=.18:candidates.append((error,identity,raw,capture))
        for error,identity,raw,capture in sorted(candidates,key=lambda c:c[0]):
            points=zone_points(raw,mount,capture)
            if not points:continue
            transform=np.asarray(mount["T_front_camera_sensor_m"])
            if camera_mount is not None:transform=np.linalg.solve(camera_mount,transform)
            depth,zones=project_depth(points,mount,math.isqrt(raw["resolution"]),cal,transform)
            return dict(depth=depth,zones=zones,scan_id=":".join(map(str,identity)),rig_revision=revision,
                        skew_bound_s=error,sensor_id=name,map_id=self.service.map_id)
        backend=getattr(self.service,"backend",None)
        if (role=="front" and self.survey_landmarks and getattr(backend,"_state",None)=="initializing"
                and not getattr(backend,"_native_birth",None) and not backend._geometry.get("keyframe_count")):
            seed=self.survey_landmarks.depth_at_verified_start(name,revision,interval)
            if seed:
                rows,reference=seed
                resolution=max(r["resolution"] for r in rows)
                distances=[0.]*resolution;statuses=[0]*resolution
                for r in rows:
                    if r["resolution"]==resolution:
                        distances[r["zone"]]=r["range_m"]*1000
                        statuses[r["zone"]]=mount["valid_statuses"][0]
                raw=dict(valid=True,resolution=resolution,distance_mm=distances,target_status=statuses,observed_monotonic_us=0)
                points=zone_points(raw,mount,0)
                depth,zones=project_depth(points,mount,math.isqrt(resolution),cal,mount["T_front_camera_sensor_m"])
                return dict(depth=depth,zones=zones,scan_id="survey:"+reference["zero_id"]+":"+name,
                            rig_revision=revision,skew_bound_s=None,sensor_id=name,map_id=self.service.map_id,
                            survey_reference=reference)
        return None

    def observe_visual(self,frame,localization):
        if not localization.get("valid"):return
        backend=self.service.backend
        if backend is None:return
        interval=frame.get("capture_host_monotonic_interval_s")
        ticks=getattr(getattr(self.service,"sensor_ticks",None),"_push_snapshot",None)
        packet=frame.get("sensor_packet") or {}
        if ticks and all(packet.get(k)==ticks[0].get(k) for k in ("receiver_id","boot_id")):
            delta=(packet["capture_monotonic_us"]-ticks[0]["capture_monotonic_us"])/1e6
            interval=[v+delta for v in ticks[1]]
        if not interval:return
        anchor=backend.rig_anchor(localization["T_map_camera"])
        if anchor is None:return
        with self.lock:self.visual.append((sum(interval)/2,anchor,self.service.map_id))
    def _pose(self,t,map_id):
        from camera_rig import interpolate_pose
        with self.lock:rows=list(self.visual)
        backend=self.service.backend
        if backend is None:return None
        for a,b in zip(rows,rows[1:]):
            if a[2]==b[2]==map_id and a[0]<=t<=b[0] and 0<b[0]-a[0]<=self.service.camera_rig.config["rear"].get("max_pose_gap_s",2.):
                A=backend.rig_resolve(a[1]);B=backend.rig_resolve(b[1])
                if A is not None and B is not None:return interpolate_pose(A,B,(t-a[0])/(b[0]-a[0]))
        return None
    def _run(self):
        while not self.stop.is_set():
            self.event.wait(.2);self.event.clear()
            with self.lock:item=self.pending;self.pending=None
            if self.survey_landmarks and getattr(getattr(self,"service",None),"camera_mapping",True):
                try:self.local_slam.bootstrap()
                except Exception as exc:self.local_slam.state["error"]=str(exc)[:180]
            if not item:continue
            try:self.process(*item)
            except Exception as exc:self.error=type(exc).__name__+":"+str(exc)[:120]
    def process(self,packet,interval,map_id):
        with self.config_lock:
            stamp=self.path.stat().st_mtime_ns if self.path.exists() else None
            if stamp!=self.stamp:
                if stamp is not None:
                    updated=validate_config(json.loads(self.path.read_text()),self.robot_id)
                    with self.lock:
                        if self.config != updated:
                            self.config=updated
                            self.scale=None
                            self.scans={name:deque(maxlen=64) for name in updated["lidar"]}
                self.stamp=stamp
            with self.lock:
                config_source=self.config
                config=copy.deepcopy(config_source)
                scale=copy.deepcopy(self.scale)
        identity=(packet.get("receiver_id"),packet.get("boot_id"),packet.get("stream_sequence",packet.get("capture_monotonic_us")))
        if identity==self.last_key:return
        self.last_key=identity
        graph = getattr(self.service, "range_graph", None)
        if graph is not None:
            graph.observe(packet, interval, map_id, config)
        capture=packet["capture_monotonic_us"];rows=[]
        for row in packet["lidar"].get("sensors",[]):
            mount=config["lidar"].get(row.get("id"))
            if not mount or (self.robot_id is not None and mount["camera_id"] != packet.get("camera_id")):continue
            points=zone_points(row,mount,capture)
            rows.append({"sensor_id":row["id"],"valid":bool(points),"points":points,"raw":copy.deepcopy(row),"mount":copy.deepcopy(mount)})
        live={"schema":"rover.lidar-fusion/1","received_monotonic":time.monotonic(),"capture_host_interval_s":interval,
              "receiver_id":packet["receiver_id"],"boot_id":packet["boot_id"],"map_id":map_id,
              "packet_id":packet["frame_id"],"sensors":rows,"rig_revision":config["revision"],"units":"m",
              "mounts_qualification": "validated_robot_mounts" if self.robot_id and rows else
                  "awaiting_lidar_calibration" if self.robot_id else "provisional_until_owner_measurements",
              "pose_available":False}
        if graph is not None and not self.service.camera_mapping:
            location = graph.location()
            live.update(localization=location, mapping_available=location["valid"], pose_available=location["valid"])
            self.processed += 1
            with self.lock:
                self.latest = live
            return
        if self.robot_id is not None and not rows:
            self.processed += 1
            with self.lock:self.latest=live
            return
        if self.survey_landmarks is not None:
            self.survey_landmarks.observe(rows,packet,interval,config["revision"])
            try:self.local_slam.observe(rows,packet,interval,map_id)
            except Exception as exc:self.local_slam.state["error"]=str(exc)[:180]
        pose=self._pose(sum(interval)/2,map_id)
        # LiDAR arrives before the NEXT processed visual pose. Wait on this
        # independent worker for a causal bracket, while the ingress caches
        # current raw grids immediately and supersedes pending work.
        gap=getattr(getattr(self.service,"camera_rig",None),"config",{}).get("rear",{}).get("max_pose_gap_s",2.)
        deadline=time.monotonic()+gap
        while pose is None and self.visual and not self.stop.is_set() and time.monotonic()<deadline:
            self.stop.wait(.02);pose=self._pose(sum(interval)/2,map_id)
        backend=self.service.backend
        if map_id!=self.service.map_id:return
        if pose is not None and backend is not None:
            live["pose_available"]=True
            with backend._lock:
                if backend._slam is None:return
                with backend._slam.map.update_lock:
                    native=[p for p in backend._slam.map.get_points() if not p.is_bad()]
                    xyz=np.array([p.pt() for p in native]).reshape(-1,3)
                    q=(xyz-pose[:3,3])@pose[:3,:3]
                    geometry_epoch=backend._last_loop_id
            matches=[]
            prior=(scale or {}).get("scale_m_per_map_unit") if (scale or {}).get("map_id")==map_id else None
            supported=0
            sensor_indices = {name: index for index, name in enumerate(sorted(config["lidar"]))}
            for row in rows:
                depths,hits=self.survey_landmarks.visual_depths(packet["frame_id"],row) if self.survey_landmarks else (row["points"],0)
                supported+=hits
                side=math.isqrt(row["raw"].get("resolution",64))
                if side in (4,8):
                    offset = 64 * sensor_indices[row["sensor_id"]]
                    matches.extend((index, factor, zone + offset)
                                   for index, factor, zone in scale_matches(q, depths, row["mount"], side, prior))
            live["survey_depth_zones_used"]=supported
            if len(matches)>=6:
                factors=np.array([m[1] for m in matches]);median=float(np.median(factors))
                inliers=np.abs(factors-median)<=.12*median
                if inliers.sum()>=6 and len({matches[i][2] for i in np.flatnonzero(inliers)})>=4:
                    scatter=float(np.median(np.abs(factors[inliers]-median))/median)
                    scale={"availability":"available","map_id":map_id,"scale_m_per_map_unit":median,
                           "source":"lidar_visual_landmark_depth_correspondence","relative_mad":scatter,
                           "inliers":int(inliers.sum()),"rig_revision":config["revision"],
                           "qualification": ("estimated_with_calibrated_sensor_mounts" if self.robot_id else
                                             "estimated_with_provisional_sensor_mounts")}
                    with self.lock:
                        if self.config is config_source:self.scale=scale
            attachment=self.service.metric.attachment_status(map_id)
            factor=attachment.get("scale_m_per_map_unit") if attachment.get("availability")=="available" else None
            if factor is None and scale and scale["map_id"]==map_id:factor=scale["scale_m_per_map_unit"]
            if getattr(backend,"_native_birth",None):
                factor=1.
                scale={"map_id":map_id,"availability":"available","scale_m_per_map_unit":1.,
                       "source":"native_lidar_visual_initialization"}
                with self.lock:
                    if self.config is config_source:self.scale=scale
            live["scale"]=copy.deepcopy(scale);live["mapping_available"]=bool(factor)
            if factor:
                anchor=backend.rig_anchor(pose)
                if anchor:
                    T=np.asarray(anchor["T_keyframe_camera"]);records=[]
                    for row in rows:
                        M=np.asarray(row["mount"]["T_front_camera_sensor_m"])
                        for point in row["points"]:
                            camera=M[:3,:3]@point["xyz_sensor_m"]+M[:3,3]
                            local=T[:3,:3]@(camera/factor)+T[:3,3]
                            records.append((str(anchor["keyframe_id"]),local,row["sensor_id"],point["zone"]))
                    rig_revision=config["revision"]
                    with self.db_lock,self.db:
                        for key,point,sensor,zone in records:
                            voxel=json.dumps(np.floor(point*factor/.05).astype(int).tolist())
                            value={"xyz_keyframe":point.tolist(),"sensor_id":sensor,"zone":zone,
                                   "rig_revision":rig_revision,"recorded_revision":self.service.revision+1,"scale_m_per_map_unit":factor}
                            self.db.execute("INSERT OR IGNORE INTO voxels VALUES(?,?,?,?)",(map_id,key,voxel,json.dumps(value)))
                    # Real range residuals refine native visual landmarks, using
                    # the same pose/map and retained metric scale. This is not a second SLAM map.
                    updates=0
                    with self.service._pipeline_lock,backend._lock:
                        if backend is self.service.backend and backend._map_id==map_id and backend._last_loop_id==geometry_epoch:
                            with backend._slam.map.update_lock:
                                for index,observed,_zone in matches:
                                    if abs(observed/factor-1)>.15:continue
                                    point=native[index]
                                    if point.is_bad():continue
                                    target=pose[:3,3]+(point.pt()-pose[:3,3])*(observed/factor)
                                    point.update_position(.9*point.pt()+.1*target);updates+=1
                            if updates:
                                self.service._commit_changes(backend._diff(backend._read_entities()),"lidar_depth_constraints")
                    if records:
                        with self.service._pipeline_lock:
                            self.service._commit_changes([{"op":"upsert","kind":"lidar_state","entity_id":"ledger","data":{"source":"lidar","rig_revision":config["revision"],"zones":len(records)}}],"lidar_observations")
                    live["native_landmarks_refined"]=updates;live["mapped_zones"]=len(records)
        self.processed+=1;self.error=None
        with self.lock:self.latest=live
    def status(self):
        with publication_trace.span("lidar.status.wait", lock=self.lock) as waiting:
            with self.lock:
                waiting.finish()
                with publication_trace.span("lidar.status.held", lock=self.lock, held=True):
                    with publication_trace.span("lidar.status.copy"):
                        latest=copy.deepcopy(self.latest);configuration=copy.deepcopy(self.config);raw=copy.deepcopy(self.raw_latest)
        declared = configuration if configuration.get("schema") == "robot.sensor-rig/2" else None
        mounts = {s["facing"]: s for s in sensors(declared, "lidar")} if declared else {}
        if raw:
            packet,interval,received=raw
            latest=latest or {}
            latest.setdefault("mapping_available",False)
            latest.setdefault("native_landmarks_refined",0)
            latest["fusion_packet_id"]=latest.get("packet_id")
            latest.update(packet_id=packet["frame_id"],received_monotonic=received,
                          capture_host_interval_s=interval,sensors=[
                {"sensor_id":row["id"],"raw":row,"mount":copy.deepcopy(mounts.get(row["id"], configuration["lidar"].get(row["id"],{})))}
                for row in packet["lidar"].get("sensors",[])])
        if declared:
            latest = latest or {"sensors": [], "received_monotonic": 0.}
            seen = {r["sensor_id"] for r in latest["sensors"]}
            for name, mount in mounts.items():
                if name not in seen:
                    latest["sensors"].append({"sensor_id": name, "mount": copy.deepcopy(mount),
                                              "raw": {"id": name, "valid": False, "status": "absent"}})
        return {"state":"streaming" if latest and time.monotonic()-latest["received_monotonic"]<2 else "awaiting_sensor_push",
                "latest":latest,"configuration":configuration,"scale":copy.deepcopy(self.scale),
                "processed_scans":self.processed,"superseded_scans":self.dropped,"error":self.error,
                "worker":"slam-lidar-fusion","same_native_map":True,
                "local_lidar_slam":dict(self.local_slam.state),
                "survey_landmarks":dict(self.survey_landmarks.status) if self.survey_landmarks else {}}
    def entities(self,map_id,revision=None):
        backend=self.service.backend
        if backend is None:return []
        with self.db_lock:rows=self.db.execute("SELECT anchor_id,voxel,data FROM voxels WHERE map_id=?",(map_id,)).fetchall()
        anchors={};out=[]
        for key,voxel,raw in rows:
            if key not in anchors:
                anchor=self.service._sonar_anchor(map_id,key,revision);anchors[key]=None if anchor is None else np.asarray(anchor["T_map_keyframe"])
            T=anchors[key]
            if T is None:continue
            data=json.loads(raw)
            if revision is not None and data.get("recorded_revision",0)>revision:continue
            xyz=T[:3,:3]@data["xyz_keyframe"]+T[:3,3]
            out.append({"kind":"sparse_point","entity_id":"lidar:"+key+":"+hashlib.sha256(voxel.encode()).hexdigest()[:16],
                        "data":{"xyz":xyz.tolist(),"rgb":[40,220,220],"source":"lidar","sensor_id":data["sensor_id"],
                                "zone":data["zone"],"units":"arbitrary","rig_revision":data["rig_revision"],
                                "mount_qualification":"provisional"}})
        return out
    def close(self):
        self.stop.set();self.event.set()
        if self.thread:self.thread.join()
        with self.db_lock:self.db.close()
