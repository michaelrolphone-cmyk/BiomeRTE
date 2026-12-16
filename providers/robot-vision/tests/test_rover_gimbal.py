import base64
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from threading import Event, Thread
from unittest.mock import Mock
from uuid import uuid4

import numpy as np

from migrate_rover_gimbal import DRIVE, RECEIVER, migrate
from rover_gimbal import capture_mount
from vision_config import DEFAULT_CONFIG, atomic_json, load_config
from vision_service import VisionService


class ReplacementTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.world_id = str(uuid4())
        mapping = {"backends":["camera","lidar"], "world_id":self.world_id,
                   "world_db":str(self.state/"shared"/"range.sqlite3")}
        atomic_json(self.state/"config.json", {**DEFAULT_CONFIG,"mapping":mapping})
        atomic_json(self.state/"sensor-push.json", {"receiver_id":"original-front","token":"x"*32,"port":9877})
        atomic_json(self.state/"sensor-rig.json", {"schema":"rover.sensor-rig/1","revision":2,"lidar":{}})
        self.profile = self.state/"private.json"
        atomic_json(self.profile, dict(receiver_id=RECEIVER, sensor_port=9877, sensor_token="s"*32,
                                      camera_admin_password="private-fixture",drive_ota_password="drive-private"))
        survey = {"schema":"rover.survey.world/1","units":"m","axes":["east","north","up"],
                  "world_id":self.world_id,"survey_revision":"r1","features":[{"kind":"wall"}],
                  "checkpoint":{"received_at":1},
                  "reference":{"heading_deg":0,"T_enu_body":[[0,-1,0,1],[1,0,0,2],[0,0,1,0],[0,0,0,1]]},
                  "survey":{"coordinate_frame":{"default_unit":"m"}}}
        atomic_json(self.state/"survey-world.json", survey)
        self.before = (self.state/"survey-world.json").read_bytes()
        migrate(self.state, self.profile, True)
        self.service = VisionService(load_config(self.state), self.state)
        self.addCleanup(self.service.close)
        self.service.parked_head.read_drive = Mock(return_value=("b"*32, 2, 0))

    def test_profile_and_registration(self):
        svc = self.service
        self.assertEqual(svc.navigation.drive["resource"], DRIVE)
        self.assertEqual(svc.robot_definition["locomotion"]["kind"], "wheeled_diff")
        self.assertEqual({s["id"] for s in svc.sensor_profile["sensors"]},{"lidar.front","camera.front"})
        self.assertFalse(svc.camera_mapping)
        self.assertIn("robot.gimbal.scan", svc.capabilities)
        self.assertNotIn("robot.sonar.snapshot", svc.capabilities)
        self.assertNotIn("robot.ahrs.status", svc.capabilities)
        self.assertTrue(svc.camera._websocket)
        self.assertEqual(svc.config["camera"]["source_id"], RECEIVER)
        self.assertNotIn("private-fixture", json.dumps(svc.query("robot.vision.metadata")))
        self.assertTrue(migrate(self.state, self.profile, True)["new_submap"] is False)
        self.assertEqual(json.loads((self.state/"runtime.json").read_text())["map_id"],svc.map_id)
        self.assertEqual((self.state/"survey-world.json").read_bytes(), self.before)

    def test_command_bounds_and_auth(self):
        svc = self.service
        client = svc.camera_http
        self.assertEqual(client._camera["username"], "admin")
        client._request = Mock(return_value={"gimbal":{"pan_deg":30,"tilt_deg":5,"scanning":False}})
        self.assertEqual(svc.query("robot.gimbal.set", {"pan_deg":30,"tilt_deg":5})["gimbal"]["pan_deg"],30)
        self.assertEqual(client._request.call_args.args, ("/api/gimbal",))
        with self.assertRaises(ValueError):
            svc.query("robot.gimbal.set", {"pan_deg":61,"tilt_deg":0})
        with self.assertRaises(ValueError):
            svc.query("robot.gimbal.scan", {"enabled":1})
        self.assertEqual(client._request.call_count,1)

    def test_gimbal_requests_follow_only_the_enrolled_head_address(self):
        from device_routes import DeviceRoutes
        service = self.service
        routes = DeviceRoutes(self.state / "device-routes.sqlite3")
        routes.observe("retired-head", "192.0.2.1")
        requests = []

        def capture(request, timeout):
            requests.append(request)
            response = io.BytesIO(b'{"gimbal":{"pan_deg":20,"tilt_deg":5,"scanning":false}}')
            response.getcode = lambda: 200
            return response

        service.camera_http._open = capture
        self.assertEqual(service.query("robot.gimbal.status", {})["error"], "camera_route_unavailable")
        self.assertFalse(requests)
        for host in ("192.0.2.2", "192.0.2.3"):
            routes.observe(RECEIVER, host)
            result = service.query("robot.gimbal.set", {"pan_deg":20,"tilt_deg":5})
            self.assertEqual(result["availability"], "available")
            request = requests[-1]
            self.assertEqual(request.full_url, "http://" + host + "/api/gimbal")
            self.assertEqual(request.method, "POST")
            self.assertEqual(json.loads(request.data), {"pan_deg":20,"tilt_deg":5})
            self.assertEqual(request.get_header("Authorization"),
                             "Basic " + base64.b64encode(b"admin:private-fixture").decode())

    def test_native_ingress_to_room_map_uses_settled_acquisition_pose(self):
        svc = self.service
        request = dict(robot_id="rover",world_id=self.world_id,request_id=str(uuid4()))
        result = svc.query("robot.survey.zero",request)
        self.assertEqual(result["reset_id"], request["request_id"])
        rev = svc.range_world.revision
        self.assertEqual(svc.query("robot.survey.zero", request), result)
        self.assertEqual(svc.range_world.revision,rev)
        tick = 2000000
        pose = dict(pan_deg=45, tilt_deg=20, settled=True, observed_monotonic_us=tick)
        raw = dict(id="front",address_7bit=43,valid=True,ready=True,resolution=64,
                   observed_monotonic_us=tick, distance_mm=[1000]*64,target_status=[5]*64,gimbal=pose)
        packet=dict(boot_id="boot",receiver_id=RECEIVER,camera_id="front",frame_id="boot:2000000",
                    capture_monotonic_us=tick,stream_sequence=1,lidar={"sensors":[raw]})
        t=time.monotonic()
        svc.lidar.enqueue({**packet,"receiver_id":"original-front"},[t,t])
        self.assertIsNone(svc.lidar.pending)
        svc.lidar.enqueue(packet,[t,t])
        svc.lidar.process(*svc.lidar.pending)
        world=svc.query("robot.world.read",{})
        self.assertEqual(world["map"]["metadata"]["room_survey"]["survey_revision"],"r1")
        self.assertEqual(world["map"]["metadata"]["range_registration"]["T_enu_range"],np.eye(4).tolist())
        pts=np.asarray(world["lidar_surfaces"]["submaps"][0]["points"])
        self.assertEqual(len(pts),64)
        # With the surveyed forward axis pointing north, positive pan faces west.
        np.testing.assert_allclose(pts.mean(axis=0), [1-.66446,2+.66446,-.34202],atol=.002)
        self.assertIsNone(capture_mount(svc.robot_definition["gimbal"],dict(raw,gimbal=dict(pose,settled=False))))
        self.assertIsNone(capture_mount(svc.robot_definition["gimbal"],dict(raw,gimbal=dict(pose,observed_monotonic_us=tick+1))))

    def test_survey_zero_replies_and_replays_while_drive_sampler_is_stalled(self):
        svc, entered, release, finished = self.service, Event(), Event(), Event()
        parked = svc.parked_head
        old_anchor = parked.anchor = (svc.map_id, ("b"*32, 2, 0), np.eye(4))
        def stalled_drive():
            entered.set()
            if not release.wait(3):
                raise RuntimeError("Test did not release drive sampler")
            return "b"*32, 2, 0
        parked.read_drive = Mock(side_effect=stalled_drive)
        probe = Thread(target=parked._prime)
        request = dict(robot_id="rover", world_id=self.world_id, request_id=str(uuid4()))
        replies, errors = [], []
        def zero():
            try:
                replies.append(svc.query("robot.survey.zero", request))
            except BaseException as error:
                errors.append(error)
            finally:
                finished.set()
        worker = Thread(target=zero)
        probe.start()
        try:
            self.assertTrue(entered.wait(1))
            worker.start()
            self.assertTrue(finished.wait(.5), "Survey acknowledgement waited for the drive sampler")
            self.assertFalse(errors)
            self.assertEqual(replies, [{"ok": True, "robot_id": "rover",
                                      "world_id": self.world_id, "reset_id": request["request_id"]}])
            self.assertIsNone(parked.anchor)
            self.assertIsNot(parked.anchor, old_anchor)
            for lock in (svc._pipeline_lock, svc.range_graph.lock):
                self.assertTrue(lock.acquire(blocking=False), "Zero retained a mapping lock")
                lock.release()
            revision = svc.range_world.revision
            link = svc.range_world.links(revision)["rover", svc.map_id]
            np.testing.assert_array_equal(link["T_world_submap"],
                                          svc.shared_room.room["reference"]["T_enu_body"])
            self.assertEqual(link["zero_id"], request["request_id"])
            self.assertEqual(svc.query("robot.survey.zero", request), replies[0])
            self.assertEqual(svc.range_world.revision, revision)
            self.assertEqual(parked.read_drive.call_count, 1, "Zero started another drive read")
        finally:
            release.set()
            probe.join(2)
            if worker.ident is not None:
                worker.join(2)
        self.assertFalse(probe.is_alive() or worker.is_alive())

    def test_full_stationary_raster_survives_reopen_and_motion_ends_hold(self):
        from unittest.mock import patch
        from range_world import RangeWorld
        from lidar_fusion import zone_points, vl53l5cx_optics
        svc = self.service
        clock = [100.]
        request = dict(robot_id="rover",world_id=self.world_id,request_id=str(uuid4()))
        bounds = np.array([-1.8,-1.,-.18]), np.array([1.6,1.2,1.5])

        def capture(pan, tilt):
            clock[0] += 1.
            tick = int(clock[0]*1000000)
            raw = dict(id="front", address_7bit=43, ready=True, valid=True, resolution=64,
                       observed_monotonic_us=tick, distance_mm=[1000]*64, target_status=[5]*64,
                       gimbal=dict(settled=True, scanning=True, pan_deg=pan, tilt_deg=tilt,
                                   observed_monotonic_us=tick))
            optical = np.asarray(capture_mount(svc.robot_definition["gimbal"], raw))[:3,:3]
            for point in zone_points(raw, vl53l5cx_optics(), tick):
                ray = optical @ point["xyz_sensor_m"]
                distance = np.min(np.where(ray>0,bounds[1],bounds[0])/ray)
                raw["distance_mm"][point["zone"]] = round(distance*1000)
            packet = dict(boot_id="head", receiver_id=RECEIVER, camera_id="front", frame_id=f"head:{tick}",
                          capture_monotonic_us=tick, stream_sequence=tick, lidar={"sensors":[raw]})
            svc.lidar.enqueue(packet, clock*2)
            svc.lidar.process(*svc.lidar.pending)

        with patch("time.monotonic", side_effect=lambda:clock[0]):
            # The background observer supplies drive evidence before zero;
            # zero itself must never perform a network read.
            svc.parked_head._prime()
            svc.query("robot.survey.zero",request)
            pans = (-60,-30,0,30,60)
            for index, tilt in enumerate((-30,-15,0,15,30)):
                for pan in (pans if index%2==0 else reversed(pans)):
                    capture(pan,tilt)
            self.assertEqual(len(svc.range_graph.frames),25)
            self.assertTrue(all(f.get("parked_view") for f in svc.range_graph.frames))
            world = svc.query("robot.world.read",{})
            points = world["lidar_surfaces"]["submaps"][0]["points"]
            self.assertGreater(len(points),1000)
            # A pulse can begin and end between camera observations. Both physical
            # readbacks may say zero; the transition count still invalidates the hold.
            svc.parked_head.read_drive.return_value = ("b"*32,4,0)
            capture(31,20)
            self.assertIsNone(svc.parked_head.anchor)
            self.assertNotEqual(svc.range_graph.state.get("source"),"drive_idle_window")
            svc.parked_head.read_drive.return_value = ("c"*32,0,0)
            capture(32,20)
            self.assertIsNone(svc.parked_head.anchor)
            self.assertFalse(any(f.get("parked_view",[None, None])[1] == 4 for f in svc.range_graph.frames))
        disk = RangeWorld(svc.config["mapping"]["world_db"],self.world_id)
        try:
            self.assertEqual(disk.display_surfaces(world["map"]["revision"],world["submaps"]),
                             world["lidar_surfaces"])
        finally:
            disk.close()

    def scan(self, enabled):
        svc = self.service
        svc.camera_http._request = Mock(return_value={"gimbal": {
            "pan_deg": 0, "tilt_deg": 0, "valid": True, "scanning": enabled}})
        return svc.query("robot.gimbal.scan", {"enabled": enabled})

    def head_packet(self, now, pan, tilt, zones, *, boot="s3-1", settled=True, tick_offset=0):
        from lidar_fusion import vl53l5cx_optics, zone_points
        # Ray-cast against three walls, floor and ceiling of a room. The origin is arbitrary.
        tick = round(now*1e6)
        pose = dict(valid=True, scanning=True, settled=True, pan_deg=pan, tilt_deg=tilt,
                    observed_monotonic_us=tick)
        raw = dict(id="front", address_7bit=43, ready=True, valid=True, resolution=64,
                   observed_monotonic_us=tick, distance_mm=[1000]*64, target_status=[5]*64, gimbal=pose)
        optical = np.asarray(capture_mount(self.service.robot_definition["gimbal"], raw))
        lower, upper = np.array([-2.,-1.4,-.25]), np.array([1.8,1.,1.4])
        for point in zone_points(raw, dict(vl53l5cx_optics(), flip_x=True), tick):
            ray = optical[:3,:3] @ point["xyz_sensor_m"]
            distance = np.min((np.where(ray > 0, upper, lower) - optical[:3,3]) / ray)
            raw["distance_mm"][point["zone"]] = round(distance*1000)
            if point["zone"] not in zones:
                raw["target_status"][point["zone"]] = 0
        pose.update(settled=settled, observed_monotonic_us=tick+tick_offset)
        return dict(boot_id=boot, receiver_id=RECEIVER, camera_id="front", frame_id=f"{boot}:{tick}",
                    capture_monotonic_us=tick+10000, stream_sequence=tick, lidar={"sensors":[raw]})

    def test_unsurveyed_sparse_raster_is_metric_paged_and_reopenable(self):
        from unittest.mock import patch
        from world_snapshot_stream import snapshot_message
        svc = self.service
        svc.parked_head.read_drive.side_effect = OSError("C3 offline")
        now = [400.]
        with patch("time.monotonic", side_effect=lambda:now[0]):
            old_map = svc.map_id
            started = self.scan(True)
            map_id = started["map_id"]
            self.assertNotEqual(old_map, map_id)
            self.assertTrue(started["stationary_scan"]["active"])
            self.assertEqual(self.scan(True)["stationary_scan"]["session_id"], started["stationary_scan"]["session_id"])

            def capture(pan, tilt, zones, **changes):
                now[0] += .6
                packet = self.head_packet(now[0], pan, tilt, zones, **changes)
                svc.lidar.enqueue(packet, [now[0]-.004, now[0]+.004])
                svc.lidar.process(*svc.lidar.pending)

            capture(0, 0, range(64), settled=False)
            capture(0, 0, range(64), tick_offset=1)
            self.assertFalse(svc.range_graph.frames)
            for tilt in (-30,-15,0,15,30):
                for pan in (-60,-30,0,30,60):
                    capture(pan, tilt, range(0,64,2))
                    capture(pan, tilt, range(1,64,2))
            frames = svc.range_graph.frames
            self.assertEqual(len(frames),25)
            self.assertTrue(all(len(f["ends"]) == 64 and f["pose_source"] == "operator_stationary" for f in frames))
            svc.parked_head.read_drive.assert_not_called()
            self.assertFalse(self.scan(False)["stationary_scan"]["active"])
            self.assertEqual(self.scan(False)["map_id"],map_id)
            revision = svc.range_world.revision
            capture(22, 6, range(64))
            self.assertEqual(svc.range_world.revision,revision)
            world = snapshot_message(svc.query)["data"]
            self.assertEqual(world["lidar_surfaces"]["submaps"],[])
            self.assertEqual(world["localization"]["map_id"],map_id)
            preview = world["lidar_surfaces"]["local_submaps"][0]
            points = np.asarray(preview["points"])
            self.assertGreater(len(points),1000)
            self.assertTrue(np.allclose(points.max(axis=0)[0],1.8,atol=.01))
            self.assertTrue(np.allclose(points.min(axis=0)[2],-.25,atol=.01))
            page = {"world_id": self.world_id, "revision": revision, "map_id": map_id, "limit": 777}
            read = svc.query("robot.map.obstacles",page)
            self.assertEqual(read["lidar_surface"]["points"],preview["points"][:777])
            rest = svc.query("robot.map.obstacles",dict(page,cursor=read["next_cursor"]))
            self.assertEqual(rest["lidar_surface"]["points"],preview["points"][777:1554])

            reopened = VisionService(load_config(self.state), self.state)
            try:
                again = snapshot_message(reopened.query)["data"]
                self.assertEqual(again["localization"]["map_id"],map_id)
                self.assertFalse(again["localization"]["stationary_scan"]["active"])
                self.assertEqual(again["lidar_surfaces"],world["lidar_surfaces"])
            finally:
                reopened.close()
            self.assertNotEqual(self.scan(True)["map_id"],map_id)
            self.assertEqual(svc.range_world.revision, revision)
            self.assertEqual(svc.range_world.local_surface_points("rover",map_id,revision),preview["points"])

    def test_live_world_reports_stop_without_a_geometry_write(self):
        from world_snapshot_stream import WorldSnapshotFeed
        svc = self.service
        self.scan(True)
        feed = WorldSnapshotFeed(svc)
        feed.local_key = (svc.map_id,svc.revision)
        with unittest.mock.patch.object(svc.live_maps,"publish_world") as publish:
            feed.refresh()
            self.assertTrue(json.loads(publish.call_args.args[0][8:])["data"]["localization"]["stationary_scan"]["active"])
            revision = svc.range_world.revision
            self.scan(False)
            self.assertEqual(svc.range_world.revision,revision)
            feed.refresh()
            self.assertEqual(publish.call_count,2)
            self.assertFalse(json.loads(publish.call_args.args[0][8:])["data"]["localization"]["stationary_scan"]["active"])
            feed.refresh()
            self.assertEqual(publish.call_count,2)

    def test_dense_raster_169_durable_views_and_pinned_native_pagination(self):
        from unittest.mock import patch
        from leased_publish import packet as wire_packet
        from world_snapshot_stream import snapshot_message
        from rover_gimbal import reported_raster
        svc = self.service
        svc.parked_head.read_drive.side_effect = OSError("C3 offline")
        raster = dict(model="serpentine-10x5-v1",rows=13,columns=13,unique_aims=169,cycle_stops=170,dwell_ms=1200)
        self.assertIsNone(reported_raster(dict(raster=dict(raster,unique_aims=170))))
        now = [400.]
        with patch("time.monotonic", side_effect=lambda:now[0]):
            legacy = self.scan(True)
            self.assertNotIn("raster",legacy["stationary_scan"])
            self.scan(False)
            svc.camera_http._request.return_value = {"gimbal":dict(pan_deg=0,tilt_deg=0,valid=True,scanning=True,raster=raster)}
            start = svc.query("robot.gimbal.scan",{"enabled":True})
            self.assertEqual(start["stationary_scan"]["raster"],raster)
            self.assertEqual(start["stationary_scan"]["observed_view_count"],0)
            map_id = start["map_id"]
            angles = [(p,t) for t in range(-30,31,5) for p in range(-60,61,10)]
            for n,(pan,tilt) in enumerate(angles+[angles[-1]]):
                now[0] += 1.6
                raw = self.head_packet(now[0],pan,tilt,range(64))
                svc.lidar.enqueue(raw,[now[0]-.004,now[0]+.004])
                svc.lidar.process(*svc.lidar.pending)
                if n==91:
                    earlier_revision = svc.range_world.revision
                    earlier = svc.range_world.local_surface("rover",map_id,earlier_revision)
            end = self.scan(False)
            self.assertEqual(end["stationary_scan"]["observed_view_count"],169)
            revision = svc.range_world.revision
            view = snapshot_message(svc.query)
            self.assertLess(len(wire_packet(view)),4194304)
            preview = view["data"]["lidar_surfaces"]["local_submaps"][0]
            self.assertTrue(preview["preview_complete"])
            self.assertEqual(preview["keyframe_count"],169)
            self.assertEqual(preview["preview_point_count"],len(preview["points"]))
            self.assertGreater(len(preview["points"]),2000)
            reopened = VisionService(load_config(self.state),self.state)
            try:
                page = dict(world_id=self.world_id,revision=revision,map_id=map_id,limit=997)
                all_points = []
                cursor = None
                while True:
                    response = reopened.query("robot.map.obstacles",{**page,**({"cursor":cursor} if cursor else {})})
                    self.assertEqual(response["lidar_surface"]["point_count"],len(preview["points"]))
                    all_points.extend(response["lidar_surface"]["points"])
                    cursor = response["next_cursor"]
                    if not cursor:
                        break
                self.assertEqual(all_points,preview["points"])
                self.assertEqual(reopened.range_world.local_surface("rover",map_id,earlier_revision),earlier)
                self.assertEqual(earlier["keyframe_count"],92)
            finally:
                reopened.close()

    def test_dense_camera_backpressure_admits_last_aim_before_stop(self):
        from threading import Event
        from types import SimpleNamespace
        from unittest.mock import patch
        from gimbal_camera_fusion import CameraSweep
        import gimbal_camera_fusion
        svc = self.service
        entered, release, applied = Event(),Event(),Event()
        files = []
        actual_temp = gimbal_camera_fusion.TemporaryFile
        def staging(*a,**kw):
            f = actual_temp(*a,**kw)
            files.append(f)
            return f
        class Estimator:
            prior_response = False
            def __init__(self,*args,dense=False):
                if not dense:
                    raise AssertionError("expected the board's dense pattern")
                self.views = {}
            def add_view(self,key,jpeg,frame_id,settled):
                assert jpeg == bytes(150)
                entered.set()
                assert release.wait(10)
                self.views[key] = frame_id
                return {"accepted":True}
            def solve(self):
                return {"revision":1}
            def rotation_for(self,pan,tilt):
                return {"R_neutral_from_optical":np.eye(3).tolist(),"source":"camera_pure_rotation"}
        graph = svc.range_graph
        sweep = CameraSweep(graph)
        run_start = time.monotonic()-1
        sweep.begin("s1",svc.map_id,run_start,{"unique_aims":169})
        def offer(i,key):
            tick = 1000000+i*200000
            pkt = dict(receiver_id=RECEIVER,camera_id="front",width=1280,height=720,boot_id="b",
                       frame_id=f"b:{tick}",capture_monotonic_us=tick,gimbal=dict(observed_monotonic_us=tick,
                       valid=True,scanning=True,settled=True,pan_deg=key[0],tilt_deg=key[1]))
            sweep.offer(SimpleNamespace(metadata=dict(sensor_packet=pkt,frame_id=pkt["frame_id"],
                        capture_host_monotonic_interval_s=[run_start+1,run_start+1]),jpeg_bytes=bytes(150)))
        angles = [(0,0)]+[(p,t) for t in range(-30,31,5) for p in range(-60,61,10) if p or t]
        def apply(map_id,session,boot,poses,qualified):
            if session=="s1" and len(poses)==169:
                applied.set()
        with patch("gimbal_capture_calibration.CaptureEstimator",Estimator), patch.object(graph,"apply_visual_sweep",side_effect=apply), \
                patch("gimbal_camera_fusion.JPEG_MEMORY_BUDGET",160), patch("gimbal_camera_fusion.TemporaryFile",side_effect=staging):
            try:
                offer(0,angles[0])
                self.assertTrue(entered.wait(5))
                offer(1,angles[1])
                with patch("gimbal_camera_fusion.TemporaryFile",side_effect=OSError("disk full")):
                    offer(2,angles[2])
                    with sweep.changed:
                        self.assertTrue(sweep.changed.wait_for(lambda:sweep.status()["deferred_primary"]==1,2))
                self.assertEqual(sweep.status()["deferred_primary"],1)
                for i,key in enumerate(angles[2:],3):
                    offer(i,key)
                self.assertEqual(sweep.status()["queued_images"],168)
                self.assertLessEqual(sweep.pending_bytes,160)
                sweep.stop()
                sweep.stop()
                # A replacement session can start before the previous fit drains.
                sweep.begin("s2",svc.map_id,run_start+2,{"unique_aims":169})
                release.set()
                self.assertTrue(applied.wait(8))
                self.assertTrue(all(f.closed for f in files))
                self.assertEqual(len(files),167)
                self.assertEqual(sweep.status()["solved_views"],0)
                self.assertEqual(sweep.pending_bytes,0)
            finally:
                release.set()
                sweep.close()
                self.assertEqual(sweep.spill_write_bytes,0)

    def test_start_and_receipt_recovery_do_not_wait_for_offline_drive_lookup(self):
        import threading
        svc = self.service
        entered, release = threading.Event(), threading.Event()
        def offline():
            entered.set()
            release.wait(5)
            raise OSError("offline")
        svc.parked_head.read_drive.side_effect = offline
        try:
            now = time.monotonic()
            self.assertIsNone(svc.parked_head.bracket(svc.map_id, (0,0), (now-.3,now)))
            self.assertTrue(entered.wait(1))
            svc.camera_http._request = Mock(return_value={"gimbal": {"pan_deg":0,"tilt_deg":0,"scanning":True}})
            request_id = uuid4().hex
            write = {"enabled":True, "request_id":request_id}
            start = time.monotonic()
            first = svc.query("robot.gimbal.scan",write)
            self.assertLess(time.monotonic()-start,1.)
            self.assertTrue(first["stationary_scan"]["active"])
            self.assertEqual(first["request_id"],request_id)
            self.assertEqual(svc.query("robot.gimbal.scan",write),first)
            with svc.gimbal_command_lock:
                self.assertEqual(svc.query("robot.gimbal.status",{"scan_request_id":request_id}),first)
                self.assertFalse(svc.query("robot.gimbal.status",{"scan_request_id":uuid4().hex})["outcome_known"])
            with self.assertRaisesRegex(ValueError, "request_id_reused"):
                svc.query("robot.gimbal.scan",dict(write,enabled=False))
            self.assertEqual(svc.camera_http._request.call_count,1)
            self.assertEqual(json.loads(svc.camera_http._request.call_args.kwargs["body"]), {"enabled":True})
        finally:
            release.set()
            if svc.parked_head.probe:
                svc.parked_head.probe.join(1)

    def test_installed_horizontal_parity_raw_camera_bearings_and_physical_offsets(self):
        from scipy.spatial.transform import Rotation
        from lidar_fusion import zone_points,vl53l5cx_optics
        from gimbal_camera_fusion import visual_mount
        from rover_gimbal import OPTICAL_TO_BODY,projection
        from robot_profiles import model_definition,robot_identity
        svc=self.service
        model=svc.robot_definition["gimbal"]
        axis=projection(model)
        # Real axial millimetres from the archived neutral exposure. Zone 25
        # and the measured right-hand doorway are on the negative FLU-Y side.
        raw=dict(id="front",valid=True,ready=True,resolution=64,observed_monotonic_us=100,
                 distance_mm=[0]*64,target_status=[0]*64,
                 gimbal=dict(observed_monotonic_us=100,valid=True,settled=True,pan_deg=0,tilt_deg=0))
        for zone,mm in ((31,2514),(25,2129)):
            raw["distance_mm"][zone]=mm
            raw["target_status"][zone]=5
        points=zone_points(raw,dict(vl53l5cx_optics(),flip_x=axis["flip_x"],flip_y=axis["flip_y"]),100)
        rotation=np.asarray(capture_mount(model,raw))[:3,:3]
        ends={p["zone"]:rotation@p["xyz_sensor_m"] for p in points}
        np.testing.assert_allclose(ends[31],[2.514,.911,-.130],atol=.001)
        np.testing.assert_allclose(ends[25],[2.129,-.551,-.110],atol=.001)
        # Yaw/pitch/roll plus measured offsets. The raw-image parity and the
        # actual mount pose are separate changes of coordinates.
        raw_rotation=Rotation.from_euler("yxz",[21,-9,4],degrees=True).as_matrix()
        model=dict(model,pivot_body_m=[.11,.21,.34],tilt_axis_from_pan_m=[.05,-.07,.09],
                   lidar_from_tilt_m=[-.04,.06,-.08])
        mount=visual_mount(model,raw_rotation)
        H=np.diag([-1.,1.,1.])
        head=OPTICAL_TO_BODY@(H@raw_rotation@H)@OPTICAL_TO_BODY.T
        yaw=Rotation.from_euler("z",np.arctan2(head[1,0],head[0,0])).as_matrix()
        np.testing.assert_allclose(mount[:3,:3],head@OPTICAL_TO_BODY)
        np.testing.assert_allclose(mount[:3,3], model["pivot_body_m"]+yaw@model["tilt_axis_from_pan_m"]+
                                   head@model["lidar_from_tilt_m"])
        self.assertAlmostEqual(np.linalg.det(mount[:3,:3]),1.)
        self.assertGreater(mount[1,2],0)
        # Old users may have a measured local override of the installed rover.
        for version in (1,2):
            old=dict(svc.robot_definition,revision=version,gimbal=dict(model,pan_positive="right",zone_flip_x=False))
            old["gimbal"].pop("camera_optical_mirror_x")
            atomic_json(self.state/"robot-model.json",old)
            loaded=model_definition(self.state,robot_identity(svc.config),config=svc.config)
            self.assertEqual(loaded["revision"],3)
            self.assertEqual(loaded["gimbal"],model)
            self.assertEqual(json.loads((self.state/"robot-model.json").read_text()),old)

    def test_two_real_surfaces_agree_across_adjacent_tilt_views(self):
        from lidar_fusion import vl53l5cx_optics, zone_points
        from rover_gimbal import projection
        model = self.service.robot_definition["gimbal"]
        axis = projection(model)
        self.assertEqual((axis["pan_positive"],axis["tilt_positive"],axis["flip_x"],axis["flip_y"]),
                         ("left","down",True,True))
        def ray(tilt, zone):
            raw = dict(gimbal=dict(pan_deg=0, tilt_deg=tilt, settled=True, observed_monotonic_us=100),
                       observed_monotonic_us=100, resolution=64, valid=True, ready=True,
                       distance_mm=[1000]*64,target_status=[5]*64)
            point = zone_points(raw,dict(vl53l5cx_optics(),flip_x=axis["flip_x"],flip_y=axis["flip_y"]),100)[zone]
            ray = np.asarray(capture_mount(model,raw))[:3,:3] @ point["xyz_sensor_m"]
            return ray / np.linalg.norm(ray)
        # Two same-pan wall features from the physical 25-position sweep. Distances
        # are slant metres recovered from the archived native 8×8 cells.
        for tilt, ra, rb, wrong in ((15,1.212,1.209,.162),(-30,2.478,2.514,1.222)):
            angle = np.degrees(np.arccos(ray(tilt,35) @ ray(tilt+15,59)))
            self.assertLess(angle,2.1)
            self.assertLess(abs(ra-rb),.05)
            self.assertGreater(abs(ra-wrong),1.)
            self.assertGreater(np.degrees(np.arccos(ray(tilt,35) @ ray(tilt+15,11))),25)

    def test_projection_replay_preserves_source_revision_and_checks_session(self):
        from reproject_stationary import repair
        svc = self.service
        world = svc.range_world
        old_model = dict(svc.robot_definition["gimbal"], tilt_positive="up", pan_positive="left")
        model = dict(old_model, tilt_positive="down", zone_flip_x=True, zone_flip_y=False)
        session = uuid4().hex
        view = [session, RECEIVER, "head", 30, 20]
        capture = dict(observed_monotonic_us=10, gimbal=dict(settled=True, observed_monotonic_us=10,
                                                             pan_deg=30, tilt_deg=20))
        old = np.asarray(capture_mount(old_model, capture))
        new = np.asarray(capture_mount(model, capture))
        optical = np.array([[-.23,.17,1.8], [.25,.19,2.2]])
        xyz = optical @ old[:3,:3].T + old[:3,3]
        stored = dict(key=0, pose=np.eye(4).tolist(), origins=[old[:3,3].tolist()]*2, ends=xyz.tolist(),
                      normals=[[0.,0.,0.]]*2, parked_view=view, zones=[21,22], heads=["front"],
                      capture_monotonic_us=10)
        original = world.put_frames("rover",svc.map_id,[stored],allow_first_origin=False)
        with self.assertRaisesRegex(ValueError,"identity"):
            repair(world,svc.map_id,"another",original,model,apply=True)
        self.assertEqual(world.revision, original)
        preview = repair(world,svc.map_id,session,original,model)
        self.assertEqual(preview["keyframe_count"], 1)
        self.assertEqual(world.revision, original)
        repaired = repair(world,svc.map_id,session,original,model,apply=True)
        frame = next(iter(world.frames(repaired["revision"],"rover",svc.map_id).values()))
        expected = optical * [1,-1,1] @ new[:3,:3].T + new[:3,3]
        np.testing.assert_allclose(frame["ends"],expected)
        np.testing.assert_allclose(np.linalg.norm(expected-new[:3,3],axis=1),np.linalg.norm(optical,axis=1))
        self.assertEqual(next(iter(world.frames(original,"rover",svc.map_id).values())),stored)
        self.assertFalse(repair(world,svc.map_id,session,original,model,apply=True)["applied"])
        self.assertEqual(world.revision, repaired["revision"])

    def test_rgb_rotation_updates_earlier_tof_rays_after_neutral_and_survives_reopen(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import patch
        from scipy.spatial.transform import Rotation
        from range_world import RangeWorld
        svc = self.service
        start = self.scan(True)
        map_id = start["map_id"]
        scan = svc.range_graph.stationary
        # Simulate elapsed capture time while keeping the JPEG and ToF ticks independent.
        scan.started -= 2
        scan.camera.current["started"] -= 2
        R = Rotation.from_rotvec([0,.53,0]).as_matrix().tolist()
        class Estimator:
            def __init__(self, width, height, intrinsics, response=None):
                self.views = {}
            def add_view(self,key,jpeg,capture_id,settled=True):
                if settled:
                    self.views[key] = capture_id
                return {"accepted": True}
            def solve(self):
                return {"revision":1}
            def rotation_for(self,pan,tilt):
                if (0,0) not in self.views:
                    return None
                return dict(source="camera_pure_rotation", R_neutral_from_optical=R if pan else np.eye(3).tolist(),
                            frame_ids=[self.views[pan,tilt],self.views[0,0]], quality={"inliers":32})
        def camera(pan,valid_tick=True,boot="s3-1"):
            now = time.monotonic()
            tick = round(now*1e6)
            packet = dict(width=1280,height=720,receiver_id=RECEIVER,boot_id=boot,capture_monotonic_us=tick,
                          frame_id=f"{boot}:{tick}", gimbal=dict(scanning=True,settled=True,valid=True,
                          pan_deg=pan,tilt_deg=0,observed_monotonic_us=tick if valid_tick else tick-1))
            capture = SimpleNamespace(metadata=dict(sensor_packet=packet,frame_id=packet["frame_id"],
                                      capture_host_monotonic_interval_s=[now-.004,now]),jpeg_bytes=b"mock jpeg")
            scan.camera.offer(capture)
        with patch.dict(sys.modules,visual_gimbal_rotation=SimpleNamespace(VisualGimbalRotation=Estimator)):
            camera(30,False)
            camera(30)
            camera(0,boot="another-boot")
            now=time.monotonic()
            packet=self.head_packet(now,30,0,range(32))
            svc.lidar.enqueue(packet,[now,now])
            svc.lidar.process(*svc.lidar.pending)
            original=svc.range_world.revision
            before=svc.range_graph.frames[0]
            self.assertIsNone(before["camera_rotation"])
            camera(0)
            deadline=time.monotonic()+2
            while not scan.camera.status()["solved_views"] and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertEqual(scan.camera.status()["solved_views"],2)
            after=svc.range_graph.frames[0]
            self.assertEqual(after["camera_rotation"]["source"],"camera_pure_rotation")
            self.assertEqual(after["pose"],before["pose"])
            self.assertGreater(np.linalg.norm(np.asarray(after["ends"])-before["ends"]),.01)
            np.testing.assert_allclose(np.linalg.norm(np.asarray(after["ends"])-after["origins"],axis=1),
                                       np.linalg.norm(np.asarray(before["ends"])-before["origins"],axis=1))
            self.assertEqual(svc.range_world.frames(original,"rover",map_id)["rover",map_id,0],before)
            self.scan(False)
        disk=RangeWorld(svc.config["mapping"]["world_db"],self.world_id)
        try:
            stored=disk.frames(disk.revision,"rover",map_id)["rover",map_id,0]
            self.assertEqual(stored["camera_rotation"],after["camera_rotation"])
            self.assertEqual(disk.local_surface("rover",map_id,disk.revision)["visual_keyframe_count"],1)
        finally:
            disk.close()

    def test_competing_table_edge_returns_stay_in_evidence_and_out_of_cloud(self):
        svc = self.service
        self.scan(True)
        svc.range_graph.stationary.started -= 4
        now = time.monotonic()
        for i,values in enumerate(((200,2000),(1950,2010),(205,1987),(1920,2003))):
            capture = now-.7+.18*i
            packet = self.head_packet(capture,0,0,[35,36])
            packet["lidar"]["sensors"][0]["distance_mm"][35:37] = values
            svc.lidar.enqueue(packet,[capture,capture])
            svc.lidar.process(*svc.lidar.pending)
            if not i:
                first = svc.range_world.revision
        graph=svc.range_graph
        frame=graph.frames[0]
        self.assertEqual(frame["zones"],[36])
        self.assertEqual(frame["zone_selection"]["35"]["status"],"ambiguous")
        self.assertEqual(frame["zone_selection"]["36"]["status"],"consistent")
        self.assertEqual(len(frame["zone_evidence"]["zones"]["35"]),4)
        from replay_stationary_capture import range_observations
        native,counts = range_observations(svc.range_world,svc.map_id,graph.stationary.session_id,
                      svc.range_world.revision,svc.robot_definition["gimbal"],{}, {})
        self.assertEqual(counts["native_tick_zones_recovered_beyond_jpegs"],8)
        self.assertEqual([round(sample["35"][1]*1000) for sample in native.values()],[200,1950,205,1920])
        current = svc.range_world.local_surface("rover",svc.map_id,svc.range_world.revision)
        self.assertEqual(len(current["points"]),1)
        self.assertEqual(current["zone_evidence_counts"],{"ambiguous":1,"consistent":1})
        self.assertEqual(len(svc.range_world.local_surface_points("rover",svc.map_id,first)),2)
        graph.apply_visual_sweep(svc.map_id,graph.stationary.session_id,"s3-1",{},True)
        self.assertEqual(len(svc.range_world.local_surface_points("rover",svc.map_id,svc.range_world.revision)),0)
        self.assertEqual(len(graph.frames[0]["ends"]),1)
        self.assertEqual(svc.range_world.occupancy(robot="rover",map_id=svc.map_id)["cell_count"],0)

    def test_saved_intrinsics_require_exact_enrolled_geometry_and_independent_qualification(self):
        from gimbal_capture_calibration import capture_binding, load_qualified, save_qualified
        svc = self.service
        packet = dict(receiver_id=RECEIVER,camera_id="front",width=1280,height=720,boot_id="abc")
        binding = capture_binding(svc.robot_definition,packet)
        cal = dict(width=1280,height=720,fx=900.,fy=900.)
        with self.assertRaises(ValueError):
            save_qualified(self.state,binding,{"status":"provisional"},intrinsics=cal)
        stored = save_qualified(self.state,binding,{"status":"qualified","evidence":["test-held-out"]},intrinsics=cal)
        self.assertEqual(load_qualified(self.state,binding),stored)
        reboot=capture_binding(svc.robot_definition,dict(packet,boot_id="another-boot"))
        self.assertTrue(load_qualified(self.state,reboot)["requires_current_validation"])
        for field,value in (("receiver_id","old"),("width",640),("camera_id","rear"),
                            ("camera_geometry",{"crop":"different"})):
            other=capture_binding(svc.robot_definition,dict(packet,**{field:value}))
            self.assertEqual(load_qualified(self.state,other),{})

    def test_qualified_raw_image_response_survives_only_the_parity_only_model_change(self):
        from gimbal_capture_calibration import capture_binding,save_qualified,load_qualified
        model=self.service.robot_definition
        packet=dict(receiver_id=RECEIVER,camera_id="front",width=1280,height=720,boot_id="same")
        new=capture_binding(model,packet)
        v2=dict(new,head_mount=dict(new["head_mount"],model_revision=2,pan_positive="right",flip_x=False))
        v2["head_mount"].pop("camera_optical_mirror_x")
        response={"schema":"gimbal_optically_fitted_axes.v1","domain":[[0,0]],"frame_ids":["retained-fit"]}
        saved=save_qualified(self.state,v2,{"status":"qualified","evidence":["held-out raw JPEGs"]},
                             intrinsics=dict(width=1280,height=720),head_response=response)
        loaded=load_qualified(self.state,new)
        self.assertEqual(loaded["intrinsics"],saved["intrinsics"])
        self.assertEqual(loaded["head_response"],response)
        self.assertTrue(load_qualified(self.state,dict(new,boot_id="new"))["requires_current_validation"])
        changed=dict(new,head_mount=dict(new["head_mount"],lidar_from_tilt_m=[0,.1,0]))
        self.assertIsNone(load_qualified(self.state,changed)["head_response"])
        self.assertEqual(load_qualified(self.state,dict(new,camera_geometry={"crop":"other"})),{})

    def test_reboot_prior_requires_fresh_optical_check_before_exposing_camera_pose(self):
        from gimbal_capture_calibration import CaptureEstimator,capture_binding,save_qualified
        import sys
        from types import SimpleNamespace
        from unittest.mock import patch
        svc = self.service
        binding=capture_binding(svc.robot_definition,dict(receiver_id=RECEIVER,camera_id="front",width=1280,height=720,boot_id="first"))
        save_qualified(self.state,binding,{"status":"qualified","evidence":["disjoint captures"]},
                       intrinsics=dict(width=1280,height=720,fx=900,fy=900),head_response={"schema":"previous"})
        checks=iter(["collecting","qualified"])
        class Solver:
            def __init__(self,w,h,intrinsics=None,response=None):
                self.initial = intrinsics,response
            def validate_saved_optics(self,intrinsics,response=None):
                self.candidate=intrinsics,response
                return {"status":next(checks)}
            def solve(self):
                return {"solved_views":2}
            def rotation_for(self,*aim):
                return dict(source="camera_pure_rotation")
        with patch.dict(sys.modules,visual_gimbal_rotation=SimpleNamespace(VisualGimbalRotation=Solver)):
            fresh=CaptureEstimator(self.state,dict(binding,boot_id="reboot"))
            self.assertEqual(fresh.solver.initial,(None,None))
            self.assertEqual(fresh.solve()["status"],"awaiting_current_optics_check")
            self.assertIsNone(fresh.rotation_for(0,0))
            self.assertEqual(fresh.solve()["solved_views"],2)
            self.assertEqual(fresh.solver.candidate[1],{"schema":"previous"})
            self.assertEqual(fresh.rotation_for(0,0)["current_optics_validation"]["status"],"qualified")
            changed=CaptureEstimator(self.state,dict(binding,head_mount={"revision":200}))
            self.assertEqual(changed.solver.initial[0]["fx"],900)
            self.assertIsNone(changed.solver.initial[1])

    def test_offline_rgb_range_replay_appends_one_revision_and_validates_capture_identity(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from replay_stationary_capture import reconstruct
        import sys
        svc=self.service
        session=uuid4().hex
        from lidar_fusion import zone_points, vl53l5cx_optics
        rows=[]
        extended=[]
        inputs=[]
        for idx,angle in enumerate((0,30)):
            t=1005000 + idx*800000
            native=self.head_packet(t/1e6,angle,0,[35,37,38])["lidar"]["sensors"][0]
            old_model=dict(svc.robot_definition["gimbal"],pan_positive="left",tilt_positive="up")
            old=np.asarray(capture_mount(old_model,native))
            xyz=[(old[:3,:3] @ point["xyz_sensor_m"]+old[:3,3]).tolist()
                 for point in zone_points(native,vl53l5cx_optics(),t)]
            rows.append(dict(key=idx,parked_view=[session,RECEIVER,"s3-1",angle,0],heads=["front"],
                             pose_source="operator_stationary",capture_monotonic_us=t,
                             pose=np.eye(4).tolist(),ends=xyz[:2],origins=[[0,0,0]]*2,normals=[[0,0,0]]*2,zones=[35,37]))
            extended.append(dict(rows[-1],ends=xyz,origins=[[0,0,0]]*3,normals=[[0,0,0]]*3,zones=[35,37,38],
                                 last_fill_monotonic_us=t+300000))
            for j in range(3):
                tick=t+j*100000
                raw=self.head_packet(tick/1e6,angle,0,[35,36])["lidar"]["sensors"][0]
                path=self.state/f"s3-1_{tick}.jpg"
                path.write_bytes(b"test pixels")
                inputs.append(dict(file=path.name,frame_id=f"s3-1:{tick}",receiver_id=RECEIVER,boot_id="s3-1",
                    capture_monotonic_us=tick,camera_id="front",width=1280,height=720,
                    pan_deg=angle,tilt_deg=0,scanning=True,raw=raw))
        svc.range_world.put_frames("rover",svc.map_id,rows,allow_first_origin=False)
        source=svc.range_world.put_frames("rover",svc.map_id,extended,allow_first_origin=False)
        v2_model=dict(svc.robot_definition,revision=2,gimbal=dict(svc.robot_definition["gimbal"],
                    pan_positive="right",zone_flip_x=False,camera_optical_mirror_x=False))
        archive=self.state/"manifest.jsonl"
        archive.write_text("".join(json.dumps(row)+"\n" for row in inputs))
        class Estimator:
            def __init__(self,*args,**kwargs):
                self.poses={}
            def add_view(self,aim,jpeg,cid,settled=True):
                if settled:
                    self.poses[aim]=cid
                return {"accepted":True}
            def solve(self):
                return {"solved_views":len(self.poses)}
            def rotation_for(self,*aim):
                return dict(source="camera_pure_rotation", R_neutral_from_optical=np.eye(3).tolist(),
                            frame_ids=[self.poses[aim]])
        def replay(apply=False):
            return reconstruct(svc.range_world,svc.map_id,session,source,source,archive,
                               v2_model,self.state,apply=apply)
        with patch.dict(sys.modules,visual_gimbal_rotation=SimpleNamespace(VisualGimbalRotation=Estimator)):
            before=archive.read_bytes()
            preview=replay(False)
            self.assertEqual(svc.range_world.revision,source)
            self.assertEqual(preview["zone_evidence"],{"consistent":4,"single":4})
            self.assertEqual(preview["range_counts"]["native_tick_zones_recovered_beyond_jpegs"],4)
            depth = reconstruct(svc.range_world,svc.map_id,session,source,source,archive,svc.robot_definition,
                                self.state,depth_only=True)
            self.assertEqual(depth["orientations"],{"commanded_gimbal":2})
            self.assertEqual(depth["camera"]["status"],"not_used")
            committed=replay(True)
            self.assertEqual(committed["revision"], source+1)
            self.assertEqual(committed["orientations"],{"camera_pure_rotation":2})
            self.assertEqual(archive.read_bytes(),before)
            self.assertEqual(list(svc.range_world.frames(source,"rover",svc.map_id).values()),extended)
            with self.assertRaisesRegex(ValueError,"changed_before"):
                replay(True)
            inputs[2]["boot_id"]="wrong"
            archive.write_text("".join(json.dumps(row)+"\n" for row in inputs))
            with self.assertRaisesRegex(ValueError,"capture_identity"):
                replay(True)
            self.assertEqual(svc.range_world.revision,source+1)
            archive.write_bytes(before)
            old_visual=svc.range_world.frames(source+1,"rover",svc.map_id)
            provisional=reconstruct(svc.range_world,svc.map_id,session,source,source+1,archive,
                                    svc.robot_definition,self.state,apply=True,depth_only=True)
            revised=reconstruct(svc.range_world,svc.map_id,session,source,provisional["revision"],archive,
                                svc.robot_definition,self.state,apply=True,orientation_revision=source+1)
            self.assertEqual(revised["camera"]["source_rotation_revision"],source+1)
            after=svc.range_world.frames(revised["revision"],"rover",svc.map_id)
            for key,old in old_visual.items():
                self.assertEqual(after[key]["camera_rotation"]["frame_ids"],old["camera_rotation"]["frame_ids"])
                self.assertEqual(after[key]["zone_evidence"],old["zone_evidence"])
                self.assertEqual(after[key]["archive_replay"]["provisional_revision"],provisional["revision"])
                np.testing.assert_allclose(after[key]["ends"],np.array(old["ends"])*[1,-1,1],atol=1e-9)
            self.assertEqual(svc.range_world.frames(source+1,"rover",svc.map_id),old_visual)
            (self.state/inputs[1]["file"]).write_bytes(b"different photo, same ID")
            with self.assertRaisesRegex(ValueError,"digest"):
                reconstruct(svc.range_world,svc.map_id,session,source,revised["revision"],archive,
                            svc.robot_definition,self.state,apply=True,orientation_revision=source+1)


    def test_stationary_session_expires_on_drive_reboot_or_capture_gap(self):
        from unittest.mock import patch
        svc = self.service
        svc.parked_head.read_drive.side_effect = OSError("drive offline")
        now = [300.]
        with patch("time.monotonic", side_effect=lambda:now[0]):
            for interruption in ("head_rebooted", "head_disconnected", "drive_moved"):
                map_id = self.scan(True)["map_id"]
                now[0] += 1.
                packet = self.head_packet(now[0], 30, 15, [8, 9, 10])
                svc.lidar.enqueue(packet, now*2)
                svc.lidar.process(*svc.lidar.pending)
                self.assertEqual(len(svc.range_graph.frames[0]["ends"]),3)
                revision = svc.range_world.revision
                if interruption == "drive_moved":
                    svc.applied_controls._deliver(dict(stage="applied", resource=DRIVE, commanded_mask=1))
                    svc.applied_controls._deliver(dict(stage="applied", resource=DRIVE, commanded_mask=0))
                now[0] += 12. if interruption == "head_disconnected" else 1.
                packet = self.head_packet(now[0], 60, 30, range(64),
                                          boot="s3-2" if interruption == "head_rebooted" else "s3-1")
                svc.lidar.enqueue(packet, now*2)
                svc.lidar.process(*svc.lidar.pending)
                status = svc.range_graph.location()["stationary_scan"]
                self.assertFalse(status["active"])
                self.assertEqual(status["status"],interruption)
                self.assertEqual(status["map_id"],map_id)
                self.assertEqual(svc.range_world.revision,revision)

    def test_fresh_jpeg_and_independent_readback_authentication(self):
        from camera_source import CapturedFrame
        from parked_gimbal import ParkedGimbal
        from datetime import datetime, timezone
        from io import BytesIO
        from urllib.parse import urlsplit, parse_qs
        import hmac
        now = time.monotonic()
        packet = {"receiver_id":RECEIVER, "boot_id":"cam-boot", "capture_monotonic_us":5560}
        metadata = dict(frame_id="cam-boot:5560", source_id=RECEIVER, sensor_packet=packet,
                        width=32,height=24,sequence=1,receive_decode_time=datetime.now(timezone.utc).isoformat(),
                        capture_host_monotonic_interval_s=[now-.01,now])
        camera = self.service.camera
        camera.next_frame = Mock(return_value=CapturedFrame(None,metadata,now,1,b"test-jpeg"))
        result = self.service.query("robot.vision.snapshot", {"include_frame":True})
        self.assertEqual(result["snapshot"]["frame"]["sensor_packet"]["receiver_id"],RECEIVER)
        self.assertEqual(result["frame"]["data_base64"],"dGVzdC1qcGVn")
        settings=json.loads((self.state/"gimbal-control-private.json").read_text())
        monitor=ParkedGimbal(settings)
        key=hmac.digest(b"drive-private",b"rover-drive-state-key-v1","sha256")
        self.assertEqual(monitor.key,key)
        def reply(req, timeout):
            challenge=parse_qs(urlsplit(req.full_url).query)["challenge"][0]
            self.assertEqual(req.get_header("Authorization"),"RoverState "+hmac.digest(
                key,("read:"+challenge).encode(),"sha256").hex())
            boot="a"*32
            message=f"drive-state-v1\n{challenge}\n{DRIVE}\n{boot}\n2\n0"
            return BytesIO(json.dumps(dict(resource=DRIVE,boot_id=boot,motion_epoch=2,physical_mask=0,
                                 proof=hmac.digest(key,message.encode(),"sha256").hex())).encode())
        monitor.http.open = reply
        self.assertEqual(monitor.read_drive(),("a"*32,2,0))
        monitor.http.open = lambda req,timeout: BytesIO(json.dumps(dict(resource=DRIVE,boot_id="a"*32,
                                                motion_epoch=2,physical_mask=0,proof="0"*64)).encode())
        self.assertIsNone(monitor.sample())
