import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import migrate_spider_c3 as cutover
from device_routes import DeviceRoutes
from robot_profiles import model_definition, prepare_robot
from vision_config import atomic_json, load_config


class SpiderCutoverTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        (self.state / "provider").mkdir()
        self.new = "spider-c3-00aabbccdde0"
        self.old_model = json.loads(Path(cutover.__file__).with_name("spider-body-model.json").read_text())
        self.old_model.update(json.loads(Path(cutover.__file__).with_name("legacy-spider-s3-rig.json").read_text()))
        self.old_model.pop("mapping", None)
        self.pose = [[1,0,0,.014],[0,1,0,0],[0,0,1,0],[0,0,0,1]]
        self.profile = self.state / "profile.json"
        atomic_json(self.profile, {"receiver_id": self.new, "sensor_token": "s"*40, "port": 9879})
        atomic_json(self.state / "robot-instance.json", cutover.SPIDER)
        atomic_json(self.state / "config.json", {"robot": {"id": "spider", "model": "lafvin-spider"},
                    "camera": {"source_id": cutover.RETIRED, "capture_transport": "websocket_push"},
                    "mapping": {"other": 4}, "shared_room_survey": "/survey", "calibration": {"intrinsic_transfer": True}})
        self.before = {"receiver_id": cutover.RETIRED, "port": 9879, "listen": "127.0.0.1", "token": "r"*40,
                       "actuator_token": "a"*40, "actuator_receiver_id": "spider-actuator",
                       "motion_enabled": True, "motion_secret": "m"*40}
        atomic_json(self.state / "sensor-push.json", self.before)
        self.old_model["chassis_measurements"] = {"wheel": 1}
        atomic_json(self.state / "robot-model.json", self.old_model)
        old_rig = copy.deepcopy(self.old_model["rig"])
        old_rig.update(robot_id="spider", revision=11)
        for row in old_rig["sensors"]:
            if row["type"] == "lidar":
                row.update(T_robot_sensor=self.pose, qualification="measured", depth={"flip_x": False})
        old_rig["registry"] = [{"id": "camera.front", "type": "camera", "native": True},
                                {"id": "custom.temp", "type": "temperature"}]
        atomic_json(self.state / "sensor-rig.json", old_rig)
        atomic_json(self.state / "runtime.json", {"map_id":"keep", "calibration_id":"s3-camera"})
        self.routes = DeviceRoutes(self.state / "device-routes.sqlite3")
        self.routes.observe(cutover.RETIRED,"127.0.0.10",{"kind":"camera"})
        self.routes.observe("independent", "127.0.0.11", {"kind":"actuator"})

    def run_cutover(self, *, apply=True):
        # These fixtures use the genuine process locks in a private test directory.
        with patch.object(cutover, "_require_service_unloaded"):
            return cutover.migrate(self.state, self.profile, self.new, apply=apply)

    def test_complete_and_idempotent(self):
        before = (self.state / "sensor-rig.json").read_bytes()
        self.assertEqual(self.run_cutover(apply=False)["state"],"prepared")
        self.assertEqual((self.state / "sensor-rig.json").read_bytes(), before)
        self.assertFalse((self.state / cutover.JOURNAL).exists())
        self.assertEqual(self.run_cutover()["state"],"applied")
        self.assertEqual(self.run_cutover()["state"],"already_applied")
        self.assertEqual(cutover.read(self.state / "runtime.json"), {"map_id": "keep"})
        ingress = cutover.read(self.state / "sensor-push.json")
        self.assertEqual(ingress["receiver_id"], self.new)
        self.assertEqual(ingress["token"], "s"*40)
        for key in ("motion_enabled","motion_secret","actuator_token","actuator_receiver_id"):
            self.assertEqual(ingress[key], self.before[key])
        self.assertNotIn("s"*40, (self.state / cutover.JOURNAL).read_text())
        config = cutover.read(self.state / "config.json")
        self.assertNotIn("camera", config)
        self.assertNotIn("calibration", config)
        self.assertEqual(config["mapping"]["other"], 4)
        self.assertEqual(config["mapping"]["backends"], ["lidar"])
        self.assertIsNone(self.routes.get(cutover.RETIRED))
        self.assertIsNotNone(self.routes.get("independent"))
        rig = cutover.read(self.state / "sensor-rig.json")
        rows = {r["type"]: r for r in rig["sensors"]}
        self.assertEqual(set(rows), {"lidar","imu","sonar"})
        self.assertEqual(rows["lidar"]["depth"], {"flip_x": False})
        self.assertEqual(rows["lidar"]["T_robot_sensor"], self.pose)
        self.assertNotIn("mux_channel", rows["lidar"]["hardware"])
        for kind in ("imu", "lidar"):
            self.assertEqual(rows[kind]["hardware"]["receiver_id"], self.new)
        self.assertEqual(rows["sonar"]["hardware"]["receiver_id"], "spider-actuator")
        self.assertEqual(rig["registry"], [{"id": "custom.temp", "type": "temperature"}])
        model = model_definition(self.state, cutover.SPIDER)
        self.assertEqual(model["chassis_measurements"], {"wheel":1})
        prepared = prepare_robot(load_config(self.state), self.state, cutover.SPIDER)
        self.assertEqual(prepared["camera"]["source_id"], self.new)

    def test_interrupt_after_profile_then_resume(self):
        original = cutover.atomic_json
        def interrupted(path, value):
            original(path, value)
            if path.name == "sensor-push.json":
                raise OSError("simulated interruption")
        with patch.object(cutover, "atomic_json", interrupted), self.assertRaisesRegex(OSError, "interruption"):
            self.run_cutover()
        self.assertTrue((self.state / cutover.JOURNAL).exists())
        self.assertEqual(self.run_cutover()["state"], "applied")
        self.assertEqual(self.run_cutover()["state"], "already_applied")
        self.assertEqual(cutover.read(self.state / "sensor-rig.json")["revision"], 12)

    def test_legacy_rig_preserves_measured_body_pose_and_zone_calibration(self):
        from lidar_fusion import defaults
        legacy = defaults()
        legacy["robot_id"] = "spider"
        front = legacy["lidar"]["front"]
        legacy["lidar"] = {"rear": dict(front, validated=True, flip_y=False)}
        self.old_model["camera"].update(T_robot_camera=self.pose, mounting_qualification="measured")
        atomic_json(self.state / "robot-model.json", self.old_model)
        atomic_json(self.state / "sensor-rig.json", legacy)
        self.run_cutover()
        rig = cutover.read(self.state / "sensor-rig.json")
        head = next(row for row in rig["sensors"] if row["type"] == "lidar")
        self.assertAlmostEqual(head["T_robot_sensor"][0][3], .014)
        self.assertAlmostEqual(head["T_robot_sensor"][1][3], -.02)
        self.assertEqual(head["qualification"], "calibrated")
        self.assertIs(head["depth"]["flip_y"], False)

    def test_restarted_migration_refuses_conflicting_configuration(self):
        original = cutover.atomic_json
        def interrupted(path, value):
            original(path, value)
            if path.name == cutover.JOURNAL:
                raise OSError("lost power before first file")
        with patch.object(cutover, "atomic_json", interrupted), self.assertRaises(OSError):
            self.run_cutover()
        config = cutover.read(self.state / "config.json")
        config["mapping"]["survey"] = "new-owner-setting"
        original(self.state / "config.json", config)
        with self.assertRaisesRegex(ValueError, "configuration changed"):
            self.run_cutover()
        self.assertEqual(cutover.read(self.state / "sensor-push.json"), self.before)
        self.assertIsNotNone(self.routes.get(cutover.RETIRED))

    def test_reject_wrong_instance_unrotated_token_and_changed_actuator(self):
        profile = cutover.read(self.profile)
        atomic_json(self.profile, dict(profile, sensor_token=self.before["token"]))
        with self.assertRaisesRegex(ValueError, "freshly rotated"):
            self.run_cutover()
        self.assertFalse((self.state / cutover.JOURNAL).exists())
        atomic_json(self.profile, profile)
        with patch.object(cutover, "_require_service_unloaded", side_effect=RuntimeError("still loaded")):
            with self.assertRaisesRegex(RuntimeError, "still loaded"):
                cutover.migrate(self.state, self.profile, self.new, apply=True)
        self.assertTrue(self.routes.get(cutover.RETIRED))
        atomic_json(self.state / "robot-instance.json", {"robot_id":"rover", "model":"rover"})
        with self.assertRaisesRegex(ValueError, "enrolled spider"):
            self.run_cutover()
        atomic_json(self.state / "robot-instance.json", cutover.SPIDER)
        self.run_cutover()
        altered = cutover.read(self.state / "sensor-push.json")
        altered["motion_secret"] = "q"*40
        atomic_json(self.state / "sensor-push.json", altered)
        with self.assertRaisesRegex(ValueError, "actuator credentials changed"):
            self.run_cutover()
