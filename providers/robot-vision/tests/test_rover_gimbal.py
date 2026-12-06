import json
from pathlib import Path
import tempfile
import time
import unittest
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
        # A centered row at positive yaw/pitch is west/north/up of the marked start.
        np.testing.assert_allclose(pts.mean(axis=0), [1-.66446,2+.66446,.34202],atol=.002)
        self.assertIsNone(capture_mount(svc.robot_definition["gimbal"],dict(raw,gimbal=dict(pose,settled=False))))
        self.assertIsNone(capture_mount(svc.robot_definition["gimbal"],dict(raw,gimbal=dict(pose,observed_monotonic_us=tick+1))))
