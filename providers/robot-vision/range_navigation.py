"""Session-owned, bounded navigation against a revisioned metric range world."""
import copy
import math
import re
import threading
import time
import uuid
from collections import deque

import numpy as np

from navigation_frames import rigid_transform
from room_places import room_places, save_room_place
from range_pose_graph import angle, coordinates
import robot_motion


from range_contracts import RANGE_OPERATIONS, SESSION

OWNER_FIELDS = (*SESSION, "controller_fence")

KINDS = {"home", "dock", "room_entry", "poi"}


def number(value, lower, upper):
    if type(value) not in (int, float) or not math.isfinite(value) or not lower < value <= upper:
        raise ValueError("invalid_navigation_limit")
    return value


def tolerance(data):
    if not isinstance(data, dict):
        raise ValueError("invalid_place_tolerance")
    return dict(distance_m=number(data.get("distance_m", .15), 0, .50),
                yaw_rad=number(data.get("yaw_rad", math.radians(10)), 0, math.pi))


def cells_for_route(grid, position, settings, bounds, *, room_revision=None):
    """Project occupied columns. Require positive ray evidence over the full swept envelope."""
    res = grid.resolution
    z, height = position[2], settings["height_m"]
    lo, hi = math.floor((z+settings["body_bottom_m"])/res), math.floor((z+height)/res)
    free = {}
    blocked = set()
    observed = set()
    rows = grid._grid(grid.revision) if room_revision is None else grid.occupancy_rows(room_revision)
    for row in rows:
        x, y, k = row["index"]
        if not (bounds[0] <= (x+.5)*res <= bounds[2] and bounds[1] <= (y+.5)*res <= bounds[3]):
            continue
        if not lo <= k <= hi:
            continue
        observed.add((x,y))
        if row["state"] == "occupied":
            blocked.add((x,y))
        if row["free_space_certified"]:
            free.setdefault((x,y), set()).add(k)
    supported = {xy for xy, layers in free.items() if len(layers) == hi-lo+1} - blocked
    radius = math.ceil((settings["body_radius_m"]+settings["stopping_distance_m"])/res)
    offsets = [(dx,dy) for dx in range(-radius,radius+1) for dy in range(-radius,radius+1)
               if math.hypot(dx,dy) <= radius]
    safe = {p for p in supported if all((p[0]+dx,p[1]+dy) in supported for dx,dy in offsets)}
    return safe, observed


def next_step(start, goal, safe, observed, lookahead=1, visited=()):
    queue = deque([start])
    predecessors = {start: None}
    best = None
    while queue:
        cell = queue.popleft()
        neighbors = [(cell[0]+1,cell[1]),(cell[0]-1,cell[1]),(cell[0],cell[1]+1),(cell[0],cell[1]-1)]
        frontier = goal is None and cell != start and cell not in visited and any(
            (cell[0]+dx*lookahead, cell[1]+dy*lookahead) not in observed for dx,dy in ((1,0),(-1,0),(0,1),(0,-1)))
        if cell == goal or frontier:
            best = cell
            break
        for neighbor in neighbors:
            if neighbor in safe and neighbor not in predecessors:
                predecessors[neighbor] = cell
                queue.append(neighbor)
    if best is None:
        return None
    while predecessors[best] is not None and predecessors[best] != start:
        best = predecessors[best]
    return best


class Navigation:
    operations = RANGE_OPERATIONS

    def __init__(self, service, graph, config):
        self.service, self.graph, self.world = service, graph, graph.world
        self.config = config
        self.drive = config.get("drive")
        if self.drive is not None:
            from biomerte.bounded_drive import CONTRACT
            masks = self.drive.get("masks", {})
            if (self.drive.get("contract") != CONTRACT or not isinstance(self.drive.get("resource"), str)
                    or not self.drive["resource"] or set(masks) != {"forward","turn_left","turn_right"}
                    or any(type(m) is not int or not 1 <= m <= 63 for m in masks.values())
                    or len(set(masks.values())) != 3):
                raise ValueError("invalid_bounded_drive_profile")
        self.lock = threading.RLock()
        self.runs = {}
        self.thread = None
        self.cancel = threading.Event()
        self.closed = False
        self.callback = config.get("webhook")
        self.event_stop = threading.Event()
        self.event_worker = None
        if self.callback:
            from biomerte.mcp_events import destination, signing_key
            destination(self.callback["url"])
            signing_key(self.callback["signing_key"])
        for interrupted in self.world.unfinished(self.graph.robot):
            self._finish(interrupted, "aborted_restart", "provider_restarted")
        if self.callback:
            self.event_worker = threading.Thread(target=self._deliver_events,name="navigation-events",daemon=True)
            self.event_worker.start()

    def read_world(self, operation, inputs):
        robot = self.service.robot_identity["robot_id"]
        map_id = inputs.get("map_id", self.service.map_id)
        rev, offset = inputs.get("revision"), 0
        if inputs.get("cursor"):
            try:
                pinned, offset = map(int, inputs["cursor"].split("/"))
            except (ValueError, AttributeError) as exc:
                raise ValueError("invalid_range_cursor") from exc
            if rev is not None and rev != pinned:
                raise ValueError("range_cursor_revision_mismatch")
            rev = pinned
        if operation == "robot.map.obstacles":
            page = self.world.occupancy(rev, robot, map_id, offset, inputs.get("limit", 500))
            from range_world import SURFACE_VOXEL_M
            limit = inputs.get("limit", 500)
            cloud = self.world.local_surface(robot, map_id, page["revision"])
            points = cloud["points"]
            if offset + limit < len(points):
                page["next_cursor"] = f"{page['revision']}/{offset+limit}"
            return dict(page, map_id=map_id, availability="available",
                        lidar_surface=dict(cloud, coordinate_frame="submap", units="m", resolution_m=SURFACE_VOXEL_M,
                                           point_count=len(points), points=points[offset:offset+limit]), obstacles=[
                row for row in page["cells"] if row["state"] == "occupied"], free_space_certified=False)
        revision = self.world.revision if rev is None else rev
        if type(revision) is not int or not 0 <= revision <= self.world.revision:
            raise ValueError("invalid_range_revision")
        links = self.world.links(revision)
        metadata = dict(kind="metric_range_world", units="m", resolution_m=self.world.resolution,
                        coordinate_convention="x_forward_y_left_z_up")
        submaps = [dict(robot_id=r, map_id=m, keyframe_count=count, updated_revision=updated, **links.get((r,m),
                        {"T_world_submap":None,"method":"awaiting_geometric_link"}))
                   for r,m,count,updated in self.world.submaps(revision)]
        result = dict(map=dict(map_id=self.world.world_id, revision=revision, metadata=metadata),
                      submaps=submaps, unlocalized_submaps=[s for s in submaps if s["T_world_submap"] is None],
                      localization=self.graph.location())
        if operation == "robot.world.read":
            page = self.world.occupancy(revision, offset=offset, limit=inputs.get("limit", 500))
            if offset == 0:
                display = self.world.display_surfaces(revision, submaps)
                result["lidar_surfaces"] = dict(display,preferred_local_map_id=display["preferred_local_map_ids"].get(robot))
            result.update(entities=[dict(kind="occupancy_cell", entity_id=",".join(map(str,r["index"])),data=r)
                                    for r in page["cells"]], next_cursor=page["next_cursor"], cell_count=page["cell_count"])
        return result

    def _session(self, inputs):
        sessions = getattr(self.service, "robot_sessions", None)
        owner = (inputs.get("session_id"), inputs.get("generation"))
        if "controller_fence" in inputs:
            owner += (inputs["controller_fence"],)
        if sessions is None or not sessions.current(*owner):
            raise ValueError("active_robot_session_required")
        return sessions

    def _route_pose(self, loc, world, revision):
        """Express the robot, targets and obstacles in the same pinned frame."""
        if not loc.get("valid"):
            raise ValueError("lost_localization")
        if world is not self.world:
            map_id = loc.get("map_id") or self.graph.map_id
            transform = world.submap_transform(self.graph.robot, map_id, revision) if map_id else None
            if transform is None:
                raise ValueError("room_registration_required")
            if loc.get("T_submap_body") is not None:
                return np.asarray(transform) @ loc["T_submap_body"]
        if loc.get("world_id") != self.world.world_id or loc.get("T_world_body") is None:
            raise ValueError("lost_localization")
        pose = np.asarray(loc["T_world_body"])
        if world is self.world:
            return pose
        transform = world.source_transform(self.graph.robot, self.world.world_id, revision)
        if transform is None:
            raise ValueError("room_registration_required")
        return np.asarray(transform) @ pose

    def _place(self, data, world):
        if not isinstance(data.get("id"), str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,96}", data["id"]):
            raise ValueError("invalid_place_id")
        if data["id"].startswith("home.") and data["id"] != "home."+self.graph.robot:
            raise ValueError("home_belongs_to_another_robot")
        if not isinstance(data.get("label"), str) or not data["label"].strip() or data.get("kind") not in KINDS:
            raise ValueError("invalid_named_place")
        classes = data.get("robot_classes", [])
        if not isinstance(classes, list) or any(not isinstance(c, str) or not c for c in classes):
            raise ValueError("invalid_robot_classes")
        place = dict(id=data["id"], label=data["label"], kind=data["kind"],
                     world_id=world.world_id, T_world_pose=rigid_transform(data["T_world_pose"]),
                     tolerance=tolerance(data.get("tolerance", {})), robot_classes=classes)
        return world.save_place(place) if world is self.world else save_room_place(world, place)

    def query(self, operation, inputs, *, operation_id=None, expires_at=None):
        room = getattr(self.service, "room_atlas", None)
        world = self.world
        room_operation = operation.startswith(("robot.world.places.", "robot.navigate.", "robot.explore."))
        if room is not None and (inputs.get("world_id") == room.world_id or (
                "world_id" not in inputs and room_operation)):
            world = room
        elif inputs.get("world_id", self.world.world_id) != self.world.world_id:
            raise ValueError("unknown_range_world")
        if operation == "robot.world.places.list":
            return dict(world_id=world.world_id, places=world.places() if world is self.world else room_places(world))
        sessions = self._session(inputs)
        owner = tuple(inputs[k] for k in OWNER_FIELDS if k in inputs)
        with sessions.guard(*owner):
            if operation == "robot.world.places.set":
                return self._place(inputs["place"], world)
            if operation == "robot.world.places.set_home":
                loc = self.graph.location()
                try:
                    home = self._route_pose(loc, world, world.revision)
                except ValueError as exc:
                    raise ValueError("localized_home_pose_required") from exc
                return self._place(dict(id="home."+self.graph.robot,label="Home", kind="home",
                                   T_world_pose=home.tolist(), tolerance=inputs.get("tolerance", {}),
                                   robot_classes=[self.service.robot_identity["model"]]), world)
        if operation.startswith("robot.run."):
            with self.lock:
                run = self.runs.get(inputs.get("run_id")) or self.world.get_run(self.graph.robot, inputs.get("run_id"))
                if not run or tuple(run["_owner"]) != owner:
                    raise ValueError("unknown_session_run")
                if operation == "robot.run.cancel" and run["state"] == "running":
                    self.cancel.set()
                    self._stop(run)
                    self._finish(run, "cancelled")
                return self._public(run)
        bounds = inputs.get("bounds")
        if bounds is not None:
            bounds = [bounds[key] for key in ("min_x","min_y","max_x","max_y")]
            if (any(type(v) not in (int, float) or not math.isfinite(v) for v in bounds) or
                    not 0 < bounds[2]-bounds[0] <= 100 or not 0 < bounds[3]-bounds[1] <= 100):
                raise ValueError("invalid_exploration_bounds")
        target = None
        tol = tolerance(inputs.get("tolerance", {}))
        if operation == "robot.navigate.to" and "pose" in inputs and "place_id" not in inputs:
            target = rigid_transform(inputs["pose"])
        elif operation in ("robot.navigate.to", "robot.navigate.return_home"):
            place_id = "home."+self.graph.robot if operation.endswith("return_home") else inputs.get("place_id")
            places = world.places() if world is self.world else room_places(world)
            matches = [p for p in places if p["id"] == place_id]
            if len(matches) > 1:
                raise ValueError("ambiguous_named_place")
            place = matches[0] if matches else None
            if not place or ("pose" in inputs) or (place.get("robot_classes") and self.service.robot_identity["model"] not in place["robot_classes"]):
                raise ValueError("eligible_named_place_required")
            target = place["T_world_pose"]
            tol = tolerance(inputs.get("tolerance", place.get("tolerance",{})))
        stop_on = inputs.get("stop_on", ["lost_localization", "low_battery"])
        if not isinstance(stop_on, list) or any(s not in ("lost_localization","low_battery") for s in stop_on):
            raise ValueError("invalid_stop_conditions")
        run = dict(run_id=uuid.uuid4().hex, operation=operation, state="running", last_fault=None,
                   world_id=world.world_id, map_revision=world.revision, pose=None, _room=world is not self.world,
                   distance_m=0., coverage_percent=None, coverage_basis="observed_columns_within_bounds",
                   max_duration_s=number(inputs.get("max_duration_s",600), 0, 3600),
                   max_distance_m=number(inputs.get("max_distance_m",10), 0, 100), _owner=owner)
        if operation == "robot.motion.walk_steps":
            if self.drive or operation_id is None:
                raise ValueError("counted_gait_feedback_required")
            run.update(requested_steps=inputs["steps"], completed_steps=0, action=inputs["action"],
                       run_id=uuid.uuid5(uuid.NAMESPACE_URL, str(owner[:2])+":"+operation_id).hex)
        with self.lock:
            if operation_id:
                saved = self.runs.get(run["run_id"]) or self.world.get_run(self.graph.robot,run["run_id"])
                if saved is not None:
                    return self._public(saved)
            if expires_at is not None:
                run["max_duration_s"] = min(run["max_duration_s"], expires_at-time.time())
                if run["max_duration_s"] <= 0:
                    raise ValueError("expired_counted_walk")
            if self.closed or (self.thread and self.thread.is_alive()):
                raise ValueError("navigation_run_busy")
            with sessions.guard(*owner):
                self.cancel.clear()
                self.world.save_run(self.graph.robot, run)
                self.runs[run["run_id"]] = run
                if len(self.runs) > 128:
                    del self.runs[next(iter(self.runs))]
                self.thread = threading.Thread(target=self._execute, args=(run,target,tol,bounds,stop_on),
                                               name="robot-navigation", daemon=True)
                self.thread.start()
                return self._public(run)

    @staticmethod
    def _public(run):
        return copy.deepcopy({k:v for k,v in run.items() if not k.startswith("_")})

    def _motion(self, operation, inputs, deadline=None):
        if self.drive is None:
            return robot_motion.request(self.service, operation, inputs, deadline)
        from biomerte.bounded_drive import call_owner
        message = dict(robot_id=self.graph.robot,resource=self.drive["resource"])
        if operation == robot_motion.STATUS:
            return call_owner(self.service.state_dir, dict(message,operation="status"))
        mode = inputs["mode"]
        if mode not in {"walk","stop","origin"} or deadline is None:
            raise ValueError("bounded_drive_action_required")
        mask = self.drive["masks"][inputs["action"]] if mode == "walk" else 0
        return call_owner(self.service.state_dir, dict(message,operation="pulse",mask=mask,
                    deadline=deadline, **{k:inputs[k] for k in OWNER_FIELDS if k in inputs}), deadline)

    def drive_session_ready(self, expected_placement=None):
        """Qualify the fitted output resource using the paired owner's read-only status."""
        if self.drive is None:
            return False
        try:
            status = self._motion(robot_motion.STATUS, {})
            placement = status.get("controller_fence")
            return (status.get("resource") == self.drive["resource"] and
                    status.get("command_route_ready") is True and
                    (expected_placement is None or expected_placement == placement) and
                    self.service.robot_sessions.placement_current(placement))
        except (OSError, ValueError):
            return False

    def _stop(self, run):
        if not run.get("_commanded"):
            return
        try:
            result = self._motion(robot_motion.COMMAND,
                        dict(robot_id=self.graph.robot, mode="stop", action="none", **dict(zip(OWNER_FIELDS,run["_owner"]))), time.monotonic()+.2)
            run["stop_delivery"] = result.get("delivery", result.get("availability"))
        except Exception as exc:
            run["stop_delivery"] = type(exc).__name__
        run["_commanded"] = False

    def _finish(self, run, state, reason=None):
        if run["state"] == "running":
            run.update(state=state, last_fault=reason, ended_at=time.time(),
                       event="run.finished" if state in {"finished","cancelled"} else "run.fault")
            self.world.save_run(self.graph.robot, run, pending=self.callback is not None)

    def _deliver_events(self):
        from biomerte.mcp_events import signed_post, post_callback, CallbackError
        delay = .1
        while not self.event_stop.wait(delay):
            record = self.world.pending_event(self.graph.robot)
            if record is None:
                delay = .5
                continue
            event_id = record["run_id"] + "." + record["event"]
            try:
                code, _ = signed_post(post_callback, self.callback["url"], self.graph.robot,
                    [self.callback["signing_key"]], event_id,
                    {"id": event_id, "type": record["event"], "robot_id": self.graph.robot,
                     "run": self._public(record)})
                if 200 <= code < 300:
                    self.world.acknowledge_event(self.graph.robot, record["run_id"])
                    delay = .02
                    continue
            except (OSError, ValueError, RuntimeError, CallbackError):
                pass
            delay = min(60., max(1., delay * 2))


    def _execute(self, run, target, tol, bounds, stop_on):
        start = time.monotonic()
        previous = None
        visited = set()
        step_epoch = baseline = last_pulse = None
        gait_observed = False
        counted = "requested_steps" in run
        try:
            while not self.cancel.is_set():
                self._session(dict(zip(OWNER_FIELDS,run["_owner"])))
                loc = self.graph.location()
                world = self.service.room_atlas if run.get("_room") else self.world
                revision = world.revision if run.get("_room") else loc.get("range_revision")
                pose = self._route_pose(loc, world, revision)
                position = pose[:3, 3]
                with self.lock:
                    run.update(pose=pose.tolist(), map_revision=revision)
                    if previous is not None:
                        run["distance_m"] += float(np.linalg.norm(position[:2]-previous))
                previous = position[:2].copy()
                if bounds is None:
                    bounds = [position[0]-5.,position[1]-5.,position[0]+5.,position[1]+5.]
                if not (bounds[0] <= position[0] <= bounds[2] and bounds[1] <= position[1] <= bounds[3]):
                    raise ValueError("outside_navigation_bounds")
                if time.monotonic()-start >= run["max_duration_s"] or run["distance_m"] >= run["max_distance_m"]:
                    raise ValueError("run_budget_reached")
                cfg = self.config
                if (cfg.get("qualification") != "measured" or not all(type(cfg.get(k)) in (int,float)
                    and math.isfinite(cfg[k]) and 0 < cfg[k] <= 1 for k in
                    ("height_m","body_radius_m","stopping_distance_m","speed_upper_m_s")) or
                    type(cfg.get("body_bottom_m")) not in (int,float) or not 0 <= cfg["body_bottom_m"] < cfg["height_m"]):
                    raise ValueError("qualified_motion_envelope_required")
                status = self._motion(robot_motion.STATUS, {})
                if status.get("command_route_ready") is not True or (self.drive is None and robot_motion.COMMAND not in self.service.capabilities):
                    raise ValueError("bounded_actuator_unavailable")
                if self.drive and self.service.odometry.snapshot().get("availability") != "available":
                    raise ValueError("qualified_wheeled_odometry_required")
                if "low_battery" in stop_on:
                    battery = (status.get("motion") or {}).get("battery_percent")
                    if type(battery) not in (float,int) or not 0 <= battery <= 100:
                        raise ValueError("battery_status_unknown")
                    if battery <= cfg.get("low_battery_percent", 15):
                        raise ValueError("low_battery")
                yaw = coordinates(pose)[2]
                resolution = world.resolution
                cell = tuple(np.floor(position[:2]/resolution).astype(int))
                if world is self.world:
                    safe, observed = cells_for_route(world, position, cfg, bounds)
                else:
                    safe, observed = cells_for_route(world, position, cfg, bounds, room_revision=revision)
                if cell not in safe:
                    raise ValueError("insufficient_obstacle_clearance")
                with self.lock:
                    area = (bounds[2]-bounds[0])*(bounds[3]-bounds[1])
                    run["coverage_percent"] = round(min(100.,100*len(observed)*resolution**2/area),2)
                target_pose = np.asarray(target) if target is not None else None
                near = target is not None and np.linalg.norm(position[:2]-target_pose[:2, 3]) <= tol["distance_m"]
                if counted:
                    motion = status.get("motion") or {}
                    epoch = (motion.get("session"), (motion.get("joints") or {}).get("actuator_boot"))
                    cycles = motion.get("completed_walk_cycles")
                    if (motion.get("bounded_walk_cycles_v1") is not True or
                            not all(value is not None for value in epoch) or type(cycles) is not int or
                            not 0 <= cycles < 2**32 or status.get("motion_sample_fresh",True) is not True):
                        raise ValueError("fresh_gait_cycle_feedback_required")
                    if baseline is None:
                        if motion.get("state") != 0:
                            raise ValueError("idle_gait_baseline_required")
                        baseline, step_epoch = cycles, epoch
                    target_count = (baseline + run["requested_steps"]) % 2**32
                    completed = (cycles-baseline) % 2**32
                    if epoch != step_epoch or completed > run["requested_steps"] or completed < run["completed_steps"]:
                        raise ValueError("gait_cycle_discontinuity")
                    at_target = completed == run["requested_steps"]
                    walking = (motion.get("state") == 1 and motion.get("action") == run["action"]
                               and motion.get("control_source") == "socket")
                    if at_target:
                        reached = motion.get("reached_walk_target")
                        if (type(reached) is not int or reached != target_count or motion.get("state") not in (0,3)
                                or motion.get("control_source") != "socket"):
                            raise ValueError("gait_target_unconfirmed")
                    elif not walking and (gait_observed or completed > run["completed_steps"]):
                        raise ValueError("gait_interrupted")
                    gait_observed = gait_observed or walking
                    with self.lock:
                        if run["completed_steps"] != completed:
                            run["completed_steps"] = completed
                            self.world.save_run(self.graph.robot, run)
                        if at_target:
                            self._stop(run)
                    if at_target:
                        self._confirm_counted_stop(run, epoch, cycles)
                        with self.lock:
                            self._finish(run,"finished")
                        return
                    if last_pulse is not None and time.monotonic() >= last_pulse:
                        raise ValueError("walk_renewal_gap")
                    action = run["action"]
                    if action not in ("turn_left","turn_right"):
                        bearings = {"forward":0.,"backward":math.pi,"shift_left":math.pi/2,"shift_right":-math.pi/2}
                        heading = yaw+bearings[action]
                        travel = cfg["speed_upper_m_s"]*.32+cfg["stopping_distance_m"]
                        for distance in np.linspace(0.,travel,max(2,math.ceil(travel/resolution)*2+1)):
                            xy = position[:2]+distance*np.array([math.cos(heading),math.sin(heading)])
                            if tuple(np.floor(xy/resolution).astype(int)) not in safe:
                                raise ValueError("insufficient_obstacle_clearance")
                elif near:
                    error = angle(coordinates(target_pose)[2]-yaw)
                    if abs(error) <= tol["yaw_rad"]:
                        with self.lock:
                            if self.cancel.is_set():
                                return
                            self._stop(run)
                            if run["operation"].endswith("return_home"):
                                home = target_pose
                                submap_id = None
                                if world is not self.world:
                                    submap_id = loc.get("map_id") or self.graph.map_id
                                    transform = world.submap_transform(self.graph.robot, submap_id, revision)
                                    if transform is None:
                                        raise ValueError("room_registration_required")
                                    home = np.linalg.solve(transform, target_pose)
                                self._issue_home_reset(run)
                        if run["operation"].endswith("return_home"):
                            self._confirm_home_reset(run, home, submap_id)
                        with self.lock:
                            self._finish(run, "finished")
                        return
                else:
                    goal = tuple(np.floor(target_pose[:2,3]/resolution).astype(int)) if target is not None else None
                    horizon = max(1, math.ceil((cfg["body_radius_m"]+cfg["stopping_distance_m"])/resolution)+1)
                    visited.add(cell)
                    step = next_step(cell, goal, safe, observed, lookahead=horizon,visited=visited)
                    if step is None:
                        raise ValueError("no_reachable_frontier" if target is None else "no_certified_route")
                    direction = (np.asarray(step)+.5)*resolution-position[:2]
                    error = angle(math.atan2(direction[1],direction[0])-yaw)
                if not counted:
                    action = "forward" if not near and abs(error)<.18 else "turn_left" if error>0 else "turn_right"
                # Consume fresh scan evidence for each pulse. No open-loop continuation after a stale scan.
                scan = self.graph.live_scan
                if scan is None or max(time.monotonic()-scan[0],time.monotonic()-loc["observed_monotonic_s"]) > .25:
                    raise ValueError("stale_obstacle_scan")
                cloud = scan[1]
                band = cloud[(cloud[:,2] >= cfg["body_bottom_m"]) & (cloud[:,2] <= cfg["height_m"])]
                if not len(band):
                    raise ValueError("unobserved_obstacle_band")
                clearance = cfg["body_radius_m"] + cfg["stopping_distance_m"] + cfg["speed_upper_m_s"]*(.32 if counted else .18)
                if np.any(np.linalg.norm(band[:,:2], axis=1) <= clearance):
                    raise ValueError("obstacle_stop")
                seconds = min(.32 if counted else .18, start+run["max_duration_s"]-time.monotonic(),
                              (run["max_distance_m"]-run["distance_m"])/cfg["speed_upper_m_s"])
                if seconds < .02:
                    raise ValueError("run_budget_reached")
                with self.lock:
                    if self.cancel.is_set():
                        return
                    with self.service.robot_sessions.guard(*run["_owner"]):
                        run["_commanded"] = True
                        intent = dict(robot_id=self.graph.robot, mode="walk", action=action, **dict(zip(OWNER_FIELDS,run["_owner"])))
                        if counted:
                            intent.update(cycle_target=target_count, cycle_start=last_pulse is None)
                        last_pulse = time.monotonic()+seconds
                        receipt = self._motion(robot_motion.COMMAND, intent, last_pulse)
                    if receipt.get("availability") != "available":
                        raise ValueError("motion_pulse_unavailable")
                self.cancel.wait(min(seconds/3,.10) if counted else seconds)
        except Exception as exc:
            with self.lock:
                self._stop(run)
                session_lost = not self.service.robot_sessions.current(*run["_owner"])
                self._finish(run, "aborted_session_lost" if session_lost else "fault", str(exc)[:160] or type(exc).__name__)

    def _confirm_counted_stop(self, run, epoch, cycles):
        deadline = time.monotonic() + .75
        while not self.cancel.wait(.04) and time.monotonic() < deadline:
            self._session(dict(zip(OWNER_FIELDS,run["_owner"])))
            reply = self._motion(robot_motion.STATUS,{})
            motion = reply.get("motion") or {}
            observed = motion.get("session"), (motion.get("joints") or {}).get("actuator_boot")
            if (observed != epoch or motion.get("completed_walk_cycles") != cycles or
                    type(motion.get("reached_walk_target")) is not int or motion["reached_walk_target"] != cycles or
                    motion.get("bounded_walk_cycles_v1") is not True or motion.get("control_source") != "socket"):
                raise ValueError("gait_stop_count_unconfirmed")
            if (reply.get("availability") == "available" and reply.get("motion_sample_fresh",True) is True
                    and motion.get("state") in (0,3)):
                run["stop_delivery"] = "observed_gait_stopped"
                return
        raise ValueError("gait_stop_unconfirmed")

    def _issue_home_reset(self, run):
        run["_reset_requested"] = time.monotonic()
        run["_odometry_epoch"] = self.service.odometry.snapshot().get("epoch")
        if run["_odometry_epoch"] is None:
            raise ValueError("odometry_baseline_unavailable")
        with self.service.robot_sessions.guard(*run["_owner"]):
            reply = self._motion(robot_motion.COMMAND,
                     dict(robot_id=self.graph.robot, mode="origin",action="zero", **dict(zip(OWNER_FIELDS,run["_owner"]))), time.monotonic()+.18)
        run["odometry_reset"] = reply.get("delivery",reply.get("availability"))
        if reply.get("availability") != "available":
            raise ValueError("odometry_reset_unavailable")

    def _confirm_home_reset(self, run, home, submap_id=None):
        deadline = time.monotonic() + 1
        frame = {} if submap_id is None else {"submap_id": submap_id}
        while not self.cancel.wait(.04) and time.monotonic() < deadline:
            self._session(dict(zip(OWNER_FIELDS,run["_owner"])))
            if self.drive:
                with self.service.robot_sessions.guard(*run["_owner"]):
                    if self.service.odometry.reset_wheeled_origin(run["_reset_requested"]):
                        self.graph.reanchor_home(home, **frame)
                        run["odometry_reset"] = "observed_applied_neutral_and_model_zero"
                        return
                continue
            odom = self.service.odometry.snapshot()
            epoch = odom.get("epoch")
            old = run["_odometry_epoch"]
            if (odom.get("availability") == "available" and isinstance(epoch, list) and
                    len(old) == len(epoch) == 5 and old[:3] == epoch[:3] and old[4] == epoch[4]
                    and old[3] != epoch[3] and max(abs(v) for v in odom["body_pose"]) < .02):
                self.graph.reanchor_home(home, **frame)
                run["odometry_reset"] = "observed_new_origin"
                return
        raise ValueError("odometry_reset_unconfirmed")

    def close(self):
        with self.lock:
            self.closed = True
            self.cancel.set()
            for run in self.runs.values():
                if run["state"] == "running":
                    self._stop(run)
                    self._finish(run, "aborted_shutdown")
        if self.thread:
            self.thread.join()
        self.event_stop.set()
        if self.event_worker:
            self.event_worker.join()
