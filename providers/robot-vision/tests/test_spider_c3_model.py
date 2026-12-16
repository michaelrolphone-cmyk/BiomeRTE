import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from biome_provider import supported_contracts
from robot_profiles import model_definition, prepare_robot, robot_identity
from sensor_profile import profile_packet
from vision_config import load_config
from vision_service import VisionService


class SpiderC3ModelTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.source = {
            "module": "esp32-c3", "source_id": "c3-fixture", "capture_transport": "websocket_push"
        }
        self.config = {
            "robot": {"id": "spider", "model": "lafvin-spider"},
            "mapping": {"backends": ["lidar"], "sensor_source": self.source},
        }
        self.ingress = {
            "receiver_id": "c3-fixture", "token": "s" * 32, "port": 9879,
            "motion_enabled": True, "motion_secret": "m" * 32,
            "actuator_receiver_id": "leg-fixture", "actuator_token": "a" * 32,
        }
        (self.state / "config.json").write_text(json.dumps(self.config))
        (self.state / "sensor-push.json").write_text(json.dumps(self.ingress))
        self.identity = robot_identity(self.config)

    def test_reinstall_bootstraps_only_registered_c3_sensors(self):
        (self.state / "config.json").unlink()
        (self.state / "robot-instance.json").write_text(json.dumps(self.identity))
        model = model_definition(self.state, self.identity)
        self.assertNotIn("camera", model)
        self.assertEqual(model["sensor_ids"]["camera_roles"], [])
        configured = load_config(self.state)
        self.assertEqual(configured["mapping"]["sensor_source"]["source_id"], "c3-fixture")
        self.assertNotIn("camera", json.loads((self.state / "config.json").read_text()))
        (self.state / "config.json").unlink()
        self.ingress["receiver_id"] = "rear-c40f3104291c"
        (self.state / "sensor-push.json").write_text(json.dumps(self.ingress))
        with self.assertRaisesRegex(ValueError, "C3 sensor receiver"):
            load_config(self.state)
        self.assertFalse((self.state / "config.json").exists())

    def test_installed_transport_enrolls_imu_lidar_and_actuator_sonar(self):
        service = VisionService(load_config(self.state), self.state, defer_backend_start=True)
        self.addCleanup(service.close)
        contracts = supported_contracts(service.query("robot.vision.status", {"provider_only": True}))

        self.assertEqual(service.config["mapping"]["backends"], ["lidar"])
        self.assertEqual(service.stream_profile, {"camera_roles": [], "motion_stream": True})
        self.assertFalse(any(op.startswith(("robot.camera.", "robot.vision.frame:")) for op in contracts))
        self.assertTrue({"robot.lidar.snapshot:1", "robot.ahrs.snapshot:1", "robot.motion.status:1",
                         "robot.sonar.snapshot:1"}.issubset(contracts))
        self.assertEqual({row["id"]: row["hardware"]["receiver_id"] for row in service.sensor_profile["sensors"]}, {
            "lidar.front": "c3-fixture", "bno085.front": "c3-fixture", "ultrasonic.front": "leg-fixture"
        })
        grid = {"sensors": [{"id": "spider-tof-1", "address_7bit": 43}]}
        for receiver, accepted in (("c3-fixture", ["front"]), ("previous-board", []), ("leg-fixture", [])):
            with self.subTest(receiver=receiver):
                packet = profile_packet(service.sensor_profile, {"receiver_id": receiver, "lidar": grid})
                self.assertEqual([row["id"] for row in packet["lidar"]["sensors"]], accepted)

    def test_keeps_installed_body_measurements_when_retiring_camera(self):
        example = Path(__file__).resolve().parents[1] / "spider-body-model.json"
        saved = json.loads(example.read_text())
        saved["geometry"]["body_plate_length_m"] = .123
        lidar = next(row for row in saved["rig"]["sensors"] if row["id"] == "lidar.front")
        mount = [[1, 0, 0, .045], [0, 1, 0, 0], [0, 0, 1, .06], [0, 0, 0, 1]]
        lidar.update(T_robot_sensor=mount, qualification="measured")
        (self.state / "robot-model.json").write_text(json.dumps(saved))

        model = model_definition(self.state, self.identity)
        self.assertNotIn("camera", model)
        self.assertEqual(model["geometry"]["body_plate_length_m"], .123)
        fitted = next(row for row in model["rig"]["sensors"] if row["id"] == "lidar.front")
        self.assertEqual((fitted["T_robot_sensor"], fitted["qualification"]), (mount, "measured"))
        self.assertEqual(fitted["hardware"]["module"], "ESP32-C3")
        self.assertNotIn("mux_channel", fitted["hardware"])

    def test_rejects_listener_configured_for_the_old_sensor(self):
        self.ingress["receiver_id"] = "previous-board"
        (self.state / "sensor-push.json").write_text(json.dumps(self.ingress))
        with self.assertRaisesRegex(ValueError, "identity_mismatch"):
            prepare_robot(load_config(self.state), self.state, self.identity)
