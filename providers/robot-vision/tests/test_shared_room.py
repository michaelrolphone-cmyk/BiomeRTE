import json
import math
from pathlib import Path
from types import SimpleNamespace
import tempfile
import time
import unittest
from uuid import uuid4

from shared_room import SharedRoom


class SharedRoomTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.path = self.state / "measured.json"
        self.world = str(uuid4())
        self.atlas = str(uuid4())
        self.inputs = dict(robot_id="spider", world_id=self.world, request_id=str(uuid4()))
        self.baseline = {"world_id": self.world, "schema":"rover.survey.world/1", "survey_revision":3,
                         "axes":["east","north","up"], "units":"m",
                         "features":[{"kind":"wall"},{"kind":"sensor"}],
                         "reference":{"T_enu_body":[[0,-1,0,.0381],[1,0,0,.638175],[0,0,1,0],[0,0,0,1]],
                                      "heading_deg":0},
                         "survey":{"calibration_grid":{}}, "checkpoint":{"received_at":"survey"}}
        self.path.write_text(json.dumps(self.baseline))
        self.frame = SharedRoom(self.path,self.state,"spider")
        self.room = self.frame.geometry(self.atlas)

    def sample(self, angle=0., delay=0., boot="camera1"):
        q = dict(valid=True, observed_monotonic_us=10000, real=math.cos(angle/2), i=0., j=0., k=math.sin(angle/2))
        bno = dict(schema="rover.bno085.v1",valid=True,ready=True,quaternion=q)
        p = dict(receiver_id="camera",boot_id=boot,capture_monotonic_us=12000,bno085=bno)
        t = time.monotonic()-delay
        return p,(t,t)

    def test_range_reader_keeps_the_room_and_places_only_the_designated_world(self):
        import numpy as np
        from unittest.mock import Mock
        from vision_service import VisionService
        from world_snapshot_stream import WorldSnapshotFeed
        self.baseline["reference"]["T_enu_body"]=[[0,-1,0,2],[1,0,0,-3],[0,0,1,0],[0,0,0,1]]
        self.baseline["survey"].update(room={"door":{"measured_opening_width":30}},
                                       fixed_ranging_radios={"xyz_from_survey":{"test":[3,4,5]}})
        self.path.write_text(json.dumps(self.baseline))
        binding = dict(range_world_id="floor",room_world_id=self.world,origin="floor_at_surveyed_start")
        service = SimpleNamespace(capabilities={"robot.world.read"},camera_mapping=False,
            state_dir=self.state,shared_room=self.frame,config={"mapping":{"surveyed_start":binding}},
            navigation=Mock(),range_graph=SimpleNamespace(world=SimpleNamespace(world_id="floor",revision=7)))
        def read(op, args):
            return {"map":{"map_id":"floor","revision":7,"metadata":{"kind":"metric_range_world"}}}
        service.navigation.read_world.side_effect=read
        def metadata():
            return VisionService._query_core(service,"robot.world.read",{})["map"]["metadata"]
        meta=metadata()
        self.assertEqual(meta["room_survey"]["survey"]["fixed_ranging_radios"],
                         self.baseline["survey"]["fixed_ranging_radios"])
        transform=np.array(meta["range_registration"]["T_enu_range"])
        np.testing.assert_allclose(transform @ [1,.2,.25,1],[1.8,-2,.25,1])
        feed=WorldSnapshotFeed(service)
        before=feed.version()
        self.baseline["survey_revision"]=4
        self.baseline["reference"]["heading_deg"]=90
        self.path.write_text(json.dumps(self.baseline)+"\n")
        self.assertNotEqual(before,feed.version())
        turned=metadata()["range_registration"]
        self.assertEqual(turned["survey_revision"],4)
        np.testing.assert_allclose(np.array(turned["T_enu_range"]) @ [1,.2,.25,1],[3,-2.8,.25,1])
        binding["room_world_id"]="different-room"
        self.assertIn("room_survey",metadata())
        self.assertNotIn("range_registration",metadata())

    def test_camera_free_depth_is_published_with_fresh_body_orientation(self):
        from dual_camera_feed import DualCameraFrames
        from robot_profiles import model_definition
        from vision_service import VisionService

        identity = {"robot_id": "spider", "model": "lafvin-spider"}
        model = model_definition(self.state, identity)
        tick, interval = self.sample(boot="c3")
        self.frame.zero(self.inputs, (tick, interval))
        tick.update(camera_id="rear", lidar={"sensors": [{
            "id": "spider-tof-1", "address_7bit": 43, "valid": True, "ready": True,
            "resolution": 64, "observed_monotonic_us": 10000,
            "sequence": 7, "distance_mm": [500] * 64, "target_status": [5] * 64}]})
        service = SimpleNamespace(robot_identity=identity, robot_definition=model, sensor_profile=model["rig"],
            legacy_rover=False, stream_profile={"camera_roles": []}, shared_room=self.frame,
            sensor_ticks=SimpleNamespace(_push_snapshot=(tick, interval)),
            stream_derivations=SimpleNamespace(enrich=lambda *args: None),
            lidar=SimpleNamespace(status=lambda: {}), inventory=SimpleNamespace(observe=lambda *args: None))
        feed = DualCameraFrames(lambda meta, image: VisionService._prepare_stream(service, meta, image))
        with feed.subscribe() as subscriber:
            feed.publish({"type": "sensor_tick", "sensor_tick": True, "image_available": False,
                          "sensor_packet": tick, "capture_host_monotonic_interval_s": interval}, b"")
            wire = subscriber.get(timeout=1)
        metadata = json.loads(wire[8:])
        self.assertNotIn("camera_id", metadata)
        self.assertNotIn("camera_id", metadata["sensor_packet"])
        self.assertEqual(tick["camera_id"], "rear")
        self.assertEqual(len(metadata["lidar"]["world_hits"]), 64)
        self.assertTrue(metadata["world_orientation"]["valid"])

    def test_room_and_zero_are_separate_per_robot(self):
        self.assertEqual(self.room["features"],[{"kind":"wall"}])
        self.assertEqual(self.room["atlas_id"],self.atlas)
        self.assertFalse(self.frame.orientation(self.sample())["valid"])
        with self.assertRaises(ValueError):
            self.frame.zero(dict(self.inputs,world_id=str(uuid4())),self.sample())
        with self.assertRaises(ValueError):
            self.frame.zero(self.inputs,self.sample(delay=5))
        with self.assertRaises(ValueError):
            self.frame.zero(dict(self.inputs,robot_id="rover"),self.sample())
        first=self.frame.zero(self.inputs,self.sample(.4))
        self.assertEqual(first["reset_id"],self.inputs["request_id"])
        p=self.frame.orientation(self.sample(.4))["pose"]
        self.assertEqual([p["x"],p["z"],p["y"],p["yaw"]],[.0381,.638175,0,0])
        reloaded=SharedRoom(self.path,self.state,"spider")
        reloaded.geometry(self.atlas)
        self.assertEqual(reloaded.zero(self.inputs,None),first)
        self.assertAlmostEqual(reloaded.orientation(self.sample(.5))["pose"]["yaw"],-.1)
        self.assertFalse(reloaded.orientation(self.sample(boot="camera2"))["valid"])
        self.assertTrue(p["positionHeld"])
        self.assertEqual(json.loads(self.path.read_text()),self.baseline)

    def test_displacement_requires_continuous_calibrated_odometry_from_same_epoch(self):
        odom=dict(continuous_from_origin=True,calibration_valid=True,calibration_revision=1,
                  origin_epoch=3,x_mm=10,y_mm=50,heading_rad=0)
        def move(**updates):
            self.frame.observe_motion({"session":"one","servo_odometry":dict(odom,**updates)},time.monotonic())
        move()
        self.frame.zero(self.inputs,self.sample())
        move(x_mm=1010)
        pose=self.frame.orientation(self.sample())["pose"]
        self.assertAlmostEqual(pose["z"],1.638175)
        self.assertFalse(pose["positionHeld"])
        move(origin_epoch=4)
        self.assertTrue(self.frame.orientation(self.sample())["pose"]["positionHeld"])

    def test_fitted_camera_accelerometer_uses_report_time(self):
        from bno_capture import acceleration_vector
        packet, _ = self.sample()
        row = {"x": -.8, "y": 4.7, "z": 8.5, "valid": True, "observed_monotonic_us": 10000}
        packet["bno085"]["accel_ms2"] = row
        self.assertEqual(acceleration_vector(packet), [-.8, 4.7, 8.5])
        packet["capture_monotonic_us"] += 150000
        self.assertIsNone(acceleration_vector(packet))

    def test_live_ahrs_heading_expires_with_its_measurement(self):
        from robot_alignment import bno_snapshot
        self.frame.zero(self.inputs, self.sample())
        ticks = SimpleNamespace(latest_sensor=self.sample(.3))
        service = SimpleNamespace(sensor_ticks=ticks, ahrs=SimpleNamespace(enabled=True), shared_room=self.frame)
        self.assertIn("survey_heading", bno_snapshot(service))
        ticks.latest_sensor = self.sample(.3, delay=.4)
        stale = bno_snapshot(service)
        attitude = stale["sensors"]["attitude"]
        self.assertAlmostEqual(attitude["capture_sample_age_ms"], 2.)
        self.assertGreaterEqual(attitude["capture_to_query_upper_ms"], 400.)
        self.assertAlmostEqual(attitude["effective_age_ms"],
                               attitude["capture_to_query_upper_ms"] + attitude["capture_sample_age_ms"])
        self.assertFalse(stale["fresh"])
        self.assertNotIn("survey_heading", stale)

    def test_sideways_sensor_zero_and_live_forward_depth_with_pitch(self):
        import numpy as np
        q0 = [math.sqrt(.5), -math.sqrt(.5), 0, 0]
        snapshot = self.sample()
        q = snapshot[0]["bno085"]["quaternion"]
        q.update(dict(zip(("real", "i", "j", "k"), q0)))
        self.frame.zero(self.inputs, snapshot)
        self.assertAlmostEqual(self.frame.orientation(snapshot)["body_attitude"]["roll_deg"], 0)
        # Pitch the north-facing chassis up 30 degrees about east, while the IMU remains side-mounted.
        t = math.radians(30)/2
        q.update(real=math.cos(t)*q0[0]-math.sin(t)*q0[1], i=math.sin(t)*q0[0]+math.cos(t)*q0[1])
        orientation = self.frame.orientation(snapshot)
        self.assertAlmostEqual(orientation["body_attitude"]["pitch_deg"], 30)
        self.assertAlmostEqual(orientation["body_attitude"]["roll_deg"], 0)
        p, interval = snapshot
        row = dict(id="rear", valid=True, observed_monotonic_us=10000, sequence=4,
                   resolution=64, distance_mm=[1000]*64, target_status=[5]*64)
        p["lidar"] = {"sensors":[dict(row,id="front",valid=False),row]}
        scan = self.frame.display_scan(p,interval,{"wire_id":"rear"},orientation)
        self.assertEqual({hit["sensor_id"] for hit in scan["world_hits"]},{"front"})
        self.assertEqual(len(scan["world_hits"]),64)
        hits=np.asarray([h["xyz_m"] for h in scan["world_hits"]])
        np.testing.assert_allclose(hits.mean(axis=0), [.0381,.638175+math.cos(2*t),.5],atol=1e-8)
        self.assertTrue(orientation["pose"]["positionHeld"])
        self.assertEqual(self.frame.display_scan(p,interval,{"wire_id":"rear"},orientation),scan)

    def test_absolute_report_resumes_after_camera_reboot_without_rezero(self):
        def reading(angle, boot, lag=0):
            p, interval = self.sample(angle, boot=boot, delay=lag)
            p['bno085'].update(product={'part_number':10003608}, coordinate_frame='sensor_body_unmounted',
                               resets=0, last_command={'command_id':'','completed_monotonic_us':0})
            p['bno085']['quaternion']['accuracy'] = 3
            return p, interval

        self.frame.zero(self.inputs, reading(.4, 'first'))
        saved = self.frame.zero_path.read_bytes()
        current = reading(.6, 'second', lag=4)
        self.assertFalse(self.frame.orientation(current)['valid'])
        self.assertAlmostEqual(self.frame.orientation(current, at_capture=True)['pose']['yaw'], -.2)
        self.assertEqual(saved, self.frame.zero_path.read_bytes())
        current[0]['bno085']['quaternion']['accuracy'] = 0
        self.assertFalse(self.frame.orientation(current, at_capture=True)['valid'])
        current[0]['bno085']['quaternion']['accuracy'] = 3
        # A pre-upgrade zero works in its own epoch but cannot certify north after a reboot.
        del self.frame.reference['imu_accuracy']
        self.assertFalse(self.frame.orientation(current, at_capture=True)['valid'])
        self.assertTrue(self.frame.orientation(reading(.5, 'first'))['valid'])
        self.frame.reference['imu_accuracy'] = 3
        current[0]['bno085']['product']['part_number'] += 1
        self.assertFalse(self.frame.orientation(current, at_capture=True)['valid'])
        current[0]['bno085']['product']['part_number'] -= 1
        current[0]['bno085']['last_command']['command_id'] = 'post-boot-tare'
        self.assertFalse(self.frame.orientation(current, at_capture=True)['valid'])
