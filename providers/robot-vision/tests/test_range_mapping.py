import math
import json
from contextlib import contextmanager
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from range_navigation import Navigation
from range_pose_graph import PoseGraph, planar, coordinates
from range_world import RangeWorld, fit_lidar_submap, transform_points


class Session:
    active = True
    def current(self, lease, generation):
        return self.active and (lease, generation) == ("a", 1)

    @contextmanager
    def guard(self, *args):
        if not self.current(*args):
            raise ValueError("session expired")
        yield


def walls():
    wall_x = [[1,y,z] for y in np.linspace(-.75,.78,17) for z in np.linspace(-.2,.4,5)]
    wall_y = [[x,1.2,z] for x in np.linspace(-.45,.8,13) for z in np.linspace(-.1,.25,4)]
    return np.array(wall_x+wall_y), np.array([[1,0,0]]*len(wall_x) + [[0,1,0]]*len(wall_y))


class RangeTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.db = Path(root.name)/"house.sqlite"
        self.world = RangeWorld(self.db, "house")
        self.addCleanup(self.world.close)
        self.service = SimpleNamespace(robot_identity={"robot_id":"spider","model":"legged"},
                                       map_id="a",robot_sessions=Session())
        self.graph = PoseGraph(self.service,self.world)
        self.graph._activate("a")

    def test_world_feed_replays_only_registered_surfaces_at_the_pinned_revision(self):
        from world_snapshot_stream import snapshot_message
        nav = Navigation(self.service, self.graph, {})
        self.addCleanup(nav.close)
        row = dict(key=1, pose=np.eye(4).tolist(), origins=[[0,0,0]]*2,
                   ends=[[.501,0,.2],[.504,0,.2]])
        anchor = dict(robot_id="spider",map_id="a",world_id="house",survey_revision="test",
                      zero_id="mark",T_world_submap=planar(1,.5).tolist())
        rev = self.world.put_frames("spider","a",[row],anchor)
        self.world.put_frames("spider","unplaced",[row])
        replacement = dict(row,ends=[[.701,0,.2],[.704,0,.2]])
        self.world.put_frames("spider","a",[replacement])
        old = nav.read_world("robot.world.read",{"revision":rev,"limit":1})
        self.assertEqual(old["lidar_surfaces"]["submaps"][0]["points"],[[1.504,.5,.2]])
        self.assertNotIn("lidar_surfaces",nav.read_world("robot.world.read",{"cursor":old["next_cursor"]}))
        message = snapshot_message(nav.read_world,limit=3)
        self.assertTrue(message["complete"])
        self.assertIsNone(message["data"]["next_cursor"])
        self.assertEqual(message["data"]["lidar_surfaces"]["submaps"],[
            dict(robot_id="spider",map_id="a",voxel_count=1,points=[[1.704,.5,.2]])])
        self.assertEqual(message["data"]["unlocalized_submaps"][0]["map_id"],"unplaced")

    def test_full_dense_return_budget_in_world_message_with_seven_archived_maps(self):
        from leased_publish import packet
        from world_snapshot_stream import snapshot_message
        nav = Navigation(self.service,self.graph,{})
        self.addCleanup(nav.close)
        points = [[(i%23)*.051,(i//23%23)*.051,(i//529)*.051] for i in range(169*64)]
        def frames(count):
            return [dict(key=i//64,pose=np.eye(4).tolist(),ends=points[i:i+64],
                         origins=[[0.,0.,0.]]*64) for i in range(0,count,64)]
        for m in range(7):
            if m < 3:
                anchor = dict(robot_id="spider",map_id=str(m),world_id="house",survey_revision="test",
                              zero_id=str(m), T_world_submap=planar(m*.36,-m*.24).tolist())
                self.world.put_frames("spider",str(m),frames(len(points)),anchor)
            else:
                self.world.put_frames("spider",str(m),frames(2048),allow_first_origin=False)
        latest = self.world.put_frames("spider","dense",frames(len(points)),allow_first_origin=False)
        message = snapshot_message(nav.read_world)
        previews = message["data"]["lidar_surfaces"]["local_submaps"]
        self.assertEqual(len(previews),8)
        self.assertEqual((previews[0]["map_id"],previews[0]["keyframe_count"]),("dense",169))
        self.assertEqual(len(previews[0]["points"]),10816)
        self.assertTrue(previews[0]["preview_complete"])
        self.assertLessEqual(sum(len(p["points"]) for p in previews),25000)
        placed = message["data"]["lidar_surfaces"]["submaps"]
        self.assertEqual(sum(len(s["points"]) for s in placed),32000)
        self.assertGreater(message["data"]["cell_count"],1000)
        from biomerte.stream_router import decode, frame
        from rover_wire import envelope
        snapshot, payload = decode(packet(message)[4:],16*1024*1024,lane="map")
        wire = frame(envelope(snapshot,"robot.spider"),payload)
        self.assertLess(len(wire),4194304)
        self.assertEqual(decode(wire,4194304,lane="map")[0]["data"]["lidar_surfaces"]["local_submaps"][0]["point_count"],10816)
        # A new exposure at one aim decodes only the new version, reuses the other
        # 168 geometry records and keeps the original point at its pinned revision.
        changed = dict(frames(64)[0],ends=[[2.,0.,0.]]+points[1:64])
        revision = self.world.put_frames("spider","dense",[changed],allow_first_origin=False)
        with patch("range_world.json.loads",wraps=json.loads) as loads:
            self.assertEqual(self.world.local_surface_points("spider","dense",revision)[0],[2.,0.,0.])
            self.assertEqual(loads.call_count,1)
        self.assertEqual(self.world.local_surface_points("spider","dense",latest)[0],points[0])

    def test_camera_free_loop_uses_range_constraints_and_pins_geometry(self):
        points, normals = walls()
        offsets = [(0,0),(.15,0),(.30,0),(.30,.15),(.15,.15),(0,.15),(0,0)]
        for x,y in offsets:
            body = points - [x,y,0]
            self.graph.register(body, np.zeros_like(body), normals, planar(x+.015 if x or y else x,y),
                                time.monotonic(),["range"])
        location = self.graph.location()
        self.assertTrue(location["valid"])
        self.assertEqual("lidar_scan_match", location["source"])
        self.assertLess(np.linalg.norm(np.asarray(location["T_world_body"])[:2,3]),.10)
        self.assertGreater(np.min(np.linalg.eigvalsh(location["covariance"])),0)
        self.assertTrue(any(e["source"]=="lidar_loop_closure" for e in self.graph.frames[-1]["edges"]))
        revision = self.world.revision
        page = self.world.occupancy(revision,limit=1000)
        self.assertEqual({row["state"] for row in page["cells"]} & {"free","occupied"}, {"free","occupied"})
        frame = self.graph.frames[-1]
        self.world.put_frames("spider","a",[dict(frame,pose=planar(4,0).tolist())])
        self.assertEqual(page,self.world.occupancy(revision,limit=1000))
        self.assertGreater(self.world.occupancy(limit=1000)["cell_count"],page["cell_count"])

    def test_shared_metric_merge_and_unrelated_cloud_rejection(self):
        rng = np.random.default_rng(140)
        points = rng.uniform([-1,-.8,-.1],[1,1,.8],(90,3))
        pose = planar(.4,-.2,.63)
        local = transform_points(np.linalg.inv(pose),points)
        frame = dict(key=0,pose=np.eye(4).tolist(),ends=points.tolist(),origins=np.zeros_like(points).tolist())
        self.world.put_frames("spider","a",[frame])
        rover = RangeWorld(self.db,"house")
        self.addCleanup(rover.close)
        rover.put_frames("rover","b",[dict(frame,ends=local.tolist())])
        rover.try_link("rover","b")
        link = self.world.links(rover.revision)["rover","b"]
        np.testing.assert_allclose(link["T_world_submap"],pose,atol=1e-8)
        rover.put_frames("rover","b",[dict(frame,key=1,ends=local.tolist())])
        self.assertEqual(link,self.world.links(rover.revision)["rover","b"])
        self.assertIsNone(fit_lidar_submap(rng.uniform(-3,3,(90,3)),points))

    def test_home_persists_and_lost_localization_yields_fault_without_command(self):
        nav = Navigation(self.service,self.graph,{})
        self.addCleanup(nav.close)
        args = {"world_id":"house","session_id":"a","generation":1}
        with self.assertRaisesRegex(ValueError,"localized_home"):
            nav.query("robot.world.places.set_home",args)
        points, normals = walls()
        for _ in range(2):
            self.graph.register(points,np.zeros_like(points),normals,np.eye(4),time.monotonic(),["front"])
        place = nav.query("robot.world.places.set_home",args)
        reopened = RangeWorld(self.db,"house")
        self.assertIn(place,reopened.places())
        reopened.close()
        self.graph.state["valid"] = False
        with patch("robot_motion.request",side_effect=AssertionError("unexpected actuation")):
            run = nav.query("robot.navigate.return_home",args)
            nav.thread.join(1)
        status = nav.query("robot.run.status",dict(args,run_id=run["run_id"]))
        self.assertEqual(status["state"],"fault")
        self.assertEqual(status["last_fault"],"lost_localization")

    def test_counted_walk_renews_locally_and_replay_does_not_repeat_steps(self):
        from robot_sessions import RobotSessions
        self.service.robot_identity = {"robot_id":"spider","model":"legged"}
        self.service.robot_sessions = RobotSessions(self.db.parent)
        self.service.robot_definition = {"control":{"modes":{"walk":["forward"]}}}
        self.service.capabilities = ["robot.motion.command"]
        cfg = dict(qualification="measured",height_m=.1,body_bottom_m=0.,body_radius_m=.02,
                   stopping_distance_m=.02,speed_upper_m_s=.2)
        nav = Navigation(self.service,self.graph,cfg)
        self.service.navigation = nav
        self.addCleanup(nav.close)
        placement = dict(service_id="robot",boot_epoch="controller-5",grant_generation=4)
        fence = dict(lease="operator",generation=4,created_at=time.time(),operation_id="work-id",controller_fence=placement)
        self.service.robot_sessions.apply({"action":"open"},fence)
        origin, last, target, stopped, gap = None, None, None, False, False
        baseline = 2**32-4  # The absolute target wraps during the walk.
        completed = baseline
        # A real scheduler can pause a heavily loaded runner past an entire gait.
        # Drive sensor time and the provider's renewal waits from the same clock;
        # actuator deadlines, counts, cancellation and session checks stay intact.
        clock = SimpleNamespace(now=time.monotonic(),time=time.time)
        clock.monotonic = lambda: clock.now
        def wait_for_tick(seconds):
            # The final target occurs during the in-flight lease while the provider is descheduled.
            if origin is not None and not stopped and clock.now-origin >= 4.85:
                seconds += 1.
            clock.now += seconds
            return nav.cancel.is_set()
        pulses = []
        def actuator(_, operation, inputs, deadline=None):
            nonlocal origin, last, target, stopped, completed, gap
            now = clock.monotonic()
            if operation.endswith(".status"):
                if origin and not stopped:
                    count = min(int((min(last,now)-origin)/.5), (target-baseline) % 2**32)
                    completed = (baseline+count) % 2**32
                    stopped = completed == target or now >= last
                motion = dict(state=0 if origin is None or stopped else 1, action="stand" if stopped else "forward",
                    session="firmware-session", joints={"actuator_boot":"boot"}, bounded_walk_cycles_v1=True,
                    completed_walk_cycles=completed,control_source="socket",battery_percent=90)
                if stopped and completed == target:
                    motion["reached_walk_target"] = target
                return dict(availability="available",motion_sample_fresh=True,command_route_ready=True,motion=motion)
            if inputs["mode"] == "stop":
                stopped = True
            else:
                if last is not None and now >= last:
                    gap = True
                self.assertEqual(inputs["controller_fence"],placement)
                self.assertEqual(inputs["cycle_start"], origin is None)
                self.assertEqual(inputs["cycle_target"], 6)
                target = inputs["cycle_target"]
                pulses.append(now)
                origin = now if origin is None else origin
                last = deadline
            return dict(availability="available",delivery="queued")
        def location():
            now = clock.monotonic()
            self.graph.live_scan = (now,np.array([[1.,0,.06]]))
            return dict(valid=True,world_id="house",T_world_body=np.eye(4).tolist(),range_revision=1,observed_monotonic_s=now)
        req = {"action":"robot.motion.command","arguments":dict(robot_id="spider",mode="walk",action="forward",steps=10)}
        safe = {(i,j) for i in range(-3,4) for j in range(-3,4)}
        with patch("range_navigation.time",clock), patch.object(nav.cancel,"wait",wait_for_tick), \
                patch.object(self.graph,"location",location), patch("range_navigation.cells_for_route",return_value=(safe,safe)), \
                patch("robot_motion.request",actuator):
            initial = self.service.robot_sessions.query(self.service,req,fence)
            nav.thread.join(3)
            result = self.service.robot_sessions.query(self.service,req,fence)
        self.assertEqual(initial["run_id"],result["run_id"])
        self.assertEqual(result["state"],"finished",result)
        self.assertEqual(result["completed_steps"],10)
        self.assertEqual(result["stop_delivery"],"observed_gait_stopped")
        self.assertGreater(len(pulses),10)
        self.assertLessEqual(max(b-a for a,b in zip(pulses,pulses[1:])), .101)
        self.assertFalse(gap)
        self.assertGreater(clock.now-last, .5)

    def test_running_pulse_is_bounded_and_stops_on_cancel_and_session_loss(self):
        points, normals = walls()
        for _ in range(2):
            self.graph.register(points,np.zeros_like(points),normals,np.eye(4),time.monotonic(),["front"])
        self.graph.live_scan = (time.monotonic(), np.array([[1.,0,.06]]))
        self.service.capabilities = ["robot.motion.command"]
        config = dict(qualification="measured",height_m=.10,body_radius_m=.05,stopping_distance_m=.04,
                      speed_upper_m_s=.2,body_bottom_m=0.)
        nav = Navigation(self.service,self.graph,config)
        self.addCleanup(nav.close)
        args = dict(session_id="a",generation=1,world_id="house",pose=planar(.5,.05).tolist())
        for cancel in (True,False):
            self.service.robot_sessions.active = True
            self.graph.state["observed_monotonic_s"] = time.monotonic()
            self.graph.live_scan = (time.monotonic(),self.graph.live_scan[1])
            pulse = threading.Event()
            log = []
            def actuator(service, operation, inputs, deadline=None):
                if operation.endswith(".status"):
                    return dict(command_route_ready=True,motion={"battery_percent":85})
                log.append((inputs["mode"],deadline-time.monotonic()))
                if inputs["mode"] == "walk":
                    pulse.set()
                return dict(availability="available",delivery="queued")
            safe = {(i,0) for i in range(8)}
            with patch("range_navigation.cells_for_route",return_value=(safe,safe)), patch("robot_motion.request",actuator):
                run = nav.query("robot.navigate.to",args)
                self.assertTrue(pulse.wait(.5))
                started = time.monotonic()
                if cancel:
                    nav.query("robot.run.cancel",dict(args,run_id=run["run_id"]))
                else:
                    self.service.robot_sessions.active = False
                nav.thread.join(.75)
                self.assertLess(time.monotonic()-started,1)
                self.assertFalse(nav.thread.is_alive())
            self.assertEqual(log[-1][0],"stop")
            self.assertTrue(all(seconds <= .20 for _,seconds in log))
            self.assertEqual(nav.runs[run["run_id"]]["state"],"cancelled" if cancel else "aborted_session_lost")

    def test_profiles_localize_on_sensor_ingress_without_camera_or_survey(self):
        from vision_service import VisionService
        from lidar_fusion import defaults, zone_points
        folder = Path(__file__).resolve().parents[1]
        optical = np.eye(4)
        optical[:3,:3] = [[0,0,1],[-1,0,0],[0,-1,0]]
        body = planar(yaw=math.pi/4) @ optical
        optics = defaults()["lidar"]["front"]
        raw = dict(id="front",valid=True,ready=True,resolution=64,target_status=[5]*64,
                   distance_mm=[1000]*64,observed_monotonic_us=0)
        rays = np.array([p["xyz_sensor_m"] for p in zone_points(raw,optics,0)]) @ body[:3,:3].T
        distances = np.rint(1000/np.maximum(rays[:,0],rays[:,1])).astype(int).tolist()
        for robot, model, filename, wire in (("rover","rover","rover-body-model.json","front"),
                                              ("spider","lafvin-spider","spider-body-model.json","spider-tof-1")):
            with self.subTest(robot=robot), tempfile.TemporaryDirectory() as td:
                state = Path(td)
                profile = json.loads((folder/filename).read_text())
                front = next(s for s in profile["rig"]["sensors"] if s["type"]=="lidar" and s["facing"]=="front")
                front.update(T_robot_sensor=body.tolist(),qualification="measured")
                (state/"robot-model.json").write_text(json.dumps(profile))
                cfg = {"robot":{"id":robot,"model":model},
                       "mapping":{"backends":["lidar"],"world_id":"house",
                                  "sensor_source":{"source_id":"board","url":"http://invalid.local"}}}
                service = VisionService(cfg, state, backend_factory=lambda *_: self.fail("unexpected camera backend"))
                try:
                    for i in (1,2):
                        tick = i*100000
                        packet = dict(lidar={"sensors":[dict(raw,id=wire,distance_mm=distances,observed_monotonic_us=tick)]},
                                      frame_id=str(i),stream_sequence=i,boot_id="boot",receiver_id="board",
                                      camera_id="front",capture_monotonic_us=tick)
                        stamp = time.monotonic()
                        service.lidar.enqueue(packet, [stamp,stamp])
                        service.lidar.process(*service.lidar.pending)
                    loc = service.query("robot.world.status")["localization"]
                    self.assertTrue(loc["valid"])
                    self.assertEqual(loc["source"],"lidar_scan_match")
                    self.assertTrue(loc["covariance"])
                    grid = service.query("robot.map.obstacles")
                    states = {r["state"] for r in grid["cells"]}
                    self.assertEqual({"occupied","free"}, states)
                finally:
                    service.close()

    def test_independent_tick_rejects_unmeasured_or_repeated_range(self):
        shape = planar()
        # LiDAR optical axes are right/down/forward. This single head sees a planar wall.
        shape[:3,:3] = [[0,0,1],[-1,0,0],[0,-1,0]]
        sensor = dict(type="lidar",facing="front",T_robot_sensor=shape.tolist(),qualification="unmeasured")
        self.service.robot_definition = {"rig":{"sensors":[sensor]}}
        raw = dict(id="front",valid=True,resolution=64,observed_monotonic_us=5000,
                   distance_mm=[1000]*64,target_status=[5]*64)
        packet = dict(receiver_id="r",boot_id="b",capture_monotonic_us=5100,lidar={"sensors":[raw]})
        stamp = time.monotonic()
        config = {"lidar":{}}
        self.graph.observe(packet,[stamp,stamp],"a",config)
        self.assertFalse(self.graph.frames)
        sensor["qualification"] = "measured"
        self.graph.observe(packet,[stamp,stamp],"a",config)
        self.assertEqual(len(self.graph.frames),1)
        revision = self.world.revision
        self.graph.observe(packet,[stamp,stamp],"a",config)
        self.assertEqual(self.world.revision,revision)
        self.assertFalse(self.graph.location()["valid"])


if __name__ == "__main__":
    unittest.main()
