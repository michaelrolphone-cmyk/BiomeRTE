import json
import math
from pathlib import Path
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
