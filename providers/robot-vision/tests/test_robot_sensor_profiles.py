import copy
import json
import math
from pathlib import Path
import tempfile
import threading
import time
import unittest

import numpy as np
from bno_capture import observation
from biome_provider import offer, stream_offers, supported_contracts, VisionClient
from measure_locomotion import fit
from robot_odometry import RobotOdometry
from robot_profiles import model_definition
from sensor_profile import profile_packet
from vision_service import handler_for, LocalServer, VisionService


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.identity = {"robot_id":"spider", "model":"lafvin-spider"}
        self.profile = model_definition(self.path, self.identity)

    def service(self, identity, model=None):
        if model is not None:
            (self.path/"robot-model.json").write_text(json.dumps(model))
        config = {"robot":{"id":identity["robot_id"], "model":identity["model"]},
                  "camera":{"source_id":"camera-fixture", "url":"http://camera"}}
        service = VisionService(config, self.path, defer_backend_start=True)
        self.addCleanup(service.close)
        return service

    def test_spider_slam_contrast_default_preserves_explicit_policy(self):
        from robot_profiles import prepare_robot
        raw = {"camera": {"source_id": "test", "url": "http://camera"}}
        prepared = prepare_robot(copy.deepcopy(raw), self.path, self.identity)
        self.assertEqual(prepared["slam"]["preprocessing"], {"mode": "percentile_gray"})
        raw["slam"] = {"preprocessing": {"mode": "none"}}
        self.assertEqual(prepare_robot(raw, self.path, self.identity)["slam"], raw["slam"])
        self.assertEqual(raw["slam"]["preprocessing"], {"mode": "none"})

    def test_range_contract_on_both_native_sockets(self):
        from fresh_observation import capture
        for identity, expected in ((self.identity, ["front"]),
                                   ({"robot_id": "rover", "model": "rover"}, ["front", "rear"])):
            with self.subTest(robot=identity["robot_id"]):
                self.path = Path(self.tmp.name) / identity["robot_id"]
                self.path.mkdir(mode=0o700)
                service = self.service(identity)
                path = self.path / "vision.sock"
                with LocalServer(str(path), handler_for(service)) as server:
                    path.chmod(0o600)
                    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01})
                    thread.start()
                    try:
                        client = VisionClient(path, 1)
                        contract = "robot.lidar.snapshot:1"
                        health = client.query("robot.vision.status", {"provider_only": True})
                        self.assertIn(contract, supported_contracts(health))
                        cfg = dict(identity, resource="vision-test", slots=2, provider="p", fresh_sensor_reads=True)
                        self.assertEqual(offer(cfg, contract, "ready")["configuration"],
                                         {"write": False, "fresh_samples": True, "guard_layout": "reader_slots"})
                        initial = client.query("robot.lidar.snapshot", {})["sensors"]
                        self.assertEqual([row["facing"] for row in initial], expected)
                        self.assertTrue(all(row["reason"] == "no_range_observation" and row["raw"] is None
                                            for row in initial))
                        # Insert an observation immediately after the first native query.
                        # Only the next query may qualify it for the signed read.
                        sample = {"id": "front" if identity["robot_id"] == "rover" else "rear",
                                  "address_7bit": 43, "observed_monotonic_us": 1000, "valid": True,
                                  "resolution": 64, "distance_mm": [500] * 64, "target_status": [5] * 64}
                        packet = {"receiver_id": "camera-fixture", "boot_id": "first", "camera_id": "rear",
                                  "capture_monotonic_us": 1000, "frame_id": "first:1000",
                                  "lidar": {"sensors": [sample]}}
                        class AfterFirst:
                            def query(self, op, inputs):
                                response = client.query(op, inputs)
                                now = time.monotonic()
                                service.lidar.enqueue(packet, [now, now])
                                return response
                        reading = capture(AfterFirst(), contract)
                        heads = reading["result"]["result"]["sensors"]
                        self.assertEqual([(row["facing"], row["qualified_zones"]) for row in heads],
                                         [("front", 64)])
                        self.assertEqual(heads[0]["raw"]["distance_mm"], sample["distance_mm"])
                    finally:
                        server.shutdown()
                        thread.join()

    def test_front_only_live_status_and_custody(self):
        service = self.service(self.identity)
        raw = {"receiver_id":"camera-fixture","boot_id":"boot","camera_id":"rear","capture_monotonic_us":1000000,
               "stream_sequence":1,"frame_id":"tick","lidar":{"sensors":[
                    {"id":"rear","address_7bit":42,"valid":False, "errors":1001},
                    {"id":"rear","address_7bit":43,"valid":True,"observed_monotonic_us":999900}]}}
        now = time.monotonic()
        service.lidar.enqueue(raw, [now, now])
        status = service.query("robot.vision.status")
        heads = status["lidar"]["latest"]["sensors"]
        self.assertEqual([(h["sensor_id"],h["raw"]["address_7bit"]) for h in heads], [("front",43)])
        snapshot = service.query("robot.lidar.snapshot")
        self.assertEqual(snapshot["robot_id"], "spider")
        self.assertEqual([(h["sensor_id"], h["raw"]["address_7bit"]) for h in snapshot["sensors"]],
                         [("lidar.front", 43)])
        self.assertEqual(heads[0]["mount"]["hardware"]["board"], "rear")
        self.assertIsNone(heads[0]["mount"]["T_robot_sensor"])
        self.assertEqual([row["id"] for row in status["sonar"]["sensors"]], ["front"])
        self.assertEqual(status["camera"]["facing"], "front")
        self.assertEqual(raw["lidar"]["sensors"][1]["id"], "rear")
        health = service.query("robot.vision.status", {"provider_only": True})
        ready = supported_contracts(health)
        self.assertFalse(any(op.startswith(("robot.tof.", "robot.radio.", "robot.map.radio.")) for op in ready))
        cfg = {**self.identity,"state":str(self.path),"resource":"fixed","slots":2,"provider":"p"}
        self.assertIn("robot.lidar.snapshot:1", ready)
        self.assertFalse(offer(cfg, "robot.lidar.snapshot:1", "ready")["configuration"]["write"])
        self.assertEqual([o["resource"] for o in stream_offers(cfg, health)], ["fixed","fixed.motion"])
        self.assertEqual(service.query("robot.descriptor")["session"], "free")
        self.assertEqual(service.query("robot.ahrs.status")["alignment"], "unmeasured")

    def test_spider_discovery_distinguishes_live_lidar_from_usable_ranges(self):
        service = self.service(self.identity)
        report = Path(__file__).resolve().parents[3] / "docs/perf/spider-stationary-lidar.json"
        frames = json.loads(report.read_text())["keyframes"]
        for index, frame in enumerate(frames):
            capture_us = frame["capture_observed_monotonic_us"]
            raw = {"id":"rear", "address_7bit":43, "observed_monotonic_us":capture_us,
                   "ready":True, "valid":True, "resolution":frame["resolution"],
                   "distance_mm":frame["distance_mm"], "target_status":frame["target_status"]}
            packet = {"receiver_id":"camera-fixture", "boot_id":"boot", "camera_id":"rear",
                      "capture_monotonic_us":capture_us, "stream_sequence":index,
                      "frame_id":str(index), "lidar":{"sensors":[raw]}}
            now = time.monotonic()
            service.lidar.enqueue(packet, [now, now])
            sensors = service.query("robot.descriptor")["sensors"]
            (head,) = [s for s in sensors if s["type"] == "lidar"]
            self.assertEqual((head["id"], head["streaming"], head["ready"], head["qualified_zones"],
                              head["reason"]), ("lidar.front", True, False, 0, "no_qualified_ranges"))

    def test_third_profile_and_both_wire_layouts(self):
        rig=self.profile["rig"]
        self.assertEqual([r["id"] for r in profile_packet(rig, {"lidar":{"sensors":[
            {"id":"spider-tof-0"}, {"id":"spider-tof-1"}]}})["lidar"]["sensors"]], ["front"])
        m=copy.deepcopy(self.profile)
        m.update(profile="fixture", control={}, features=[])
        m["rig"]["sensors"]=[dict(m["rig"]["sensors"][0], type="camera", facing="rear", id="camera.rear",
                                   hardware={"board":"front","wire_ids":["front"]})]
        m.pop("camera", None)
        ident={"robot_id":"third","model":"fixture"}
        service=self.service(ident,m)
        health=service.query("robot.vision.status", {"provider_only":True})
        cfg={**ident,"resource":"third-resource","provider":"third-provider","slots":1}
        streams=stream_offers(cfg,health)
        self.assertEqual([(s["resource"], s["configuration"]["camera_id"]) for s in streams],
                         [("third-resource","rear")])
        self.assertNotIn("robot.ahrs.status:1",supported_contracts(health))

    def test_disconnected_drivetrain_preserves_historical_identity_only_on_its_instance(self):
        service = self.service({"robot_id": "rover", "model": "rover"})
        self.assertNotIn("drivetrain_verification", service.query("robot.descriptor"))
        history = dict(device_id="fixture", board="fixture-board", last_verified_build="v6",
                       last_verified_at="2026-11-29T06:05:37Z", verification_source="enrolled_mac_usb",
                       last_presence_check="unreachable", last_presence_check_at="2026-12-01T09:11:57Z")
        service.config["drivetrain_verification"] = dict(history, private_configuration="local only")
        for _ in range(2):
            descriptor = service.query("robot.descriptor")
            self.assertEqual(descriptor["drivetrain_verification"], history)
            self.assertFalse(descriptor["motion"]["ready"])

    def test_camera_free_alignment_and_firmware_game_rotation(self):
        service=self.service(self.identity)
        args=dict(stationary_up_imu=[0,0,1],left_turn_axis_imu=[0,0,1],provenance="fixture axes")
        self.assertEqual(service.query("robot.ahrs.align",args)["alignment"], "partial")
        service.query("robot.ahrs.align",dict(args,forward_axis_imu=[1,0,0]))
        self.assertEqual(service.query("robot.ahrs.status")["alignment"], "aligned")
        self.assertTrue(np.allclose(service.body_rotation,np.eye(3)))
        packet={"receiver_id":"fixture","boot_id":"1","capture_monotonic_us":200,
                "bno085":{"present":True,"game_rotation_wxyz":{
                    "valid":True,"observed_monotonic_us":190,"values":[1,0,0,0]}}}
        self.assertEqual(observation(packet)["report"],"SH2_GAME_ROTATION_VECTOR")

    def test_installed_rover_projection_migration_preserves_source_and_body_frame(self):
        from lidar_fusion import defaults
        saved = defaults()
        saved["lidar"]["front"]["T_front_camera_sensor_m"][0][3] = .03
        original = json.dumps(saved)
        (self.path/"sensor-rig.json").write_text(original)
        profile = model_definition(self.path, {"robot_id":"rover", "model":"rover"})
        rig = {s["id"]:s for s in profile["rig"]["sensors"]}
        expected = np.array(profile["camera"]["T_robot_camera"]) @ saved["lidar"]["front"]["T_front_camera_sensor_m"]
        np.testing.assert_allclose(rig["lidar.front"]["T_robot_sensor"], expected)
        self.assertEqual((self.path/"sensor-rig.json").read_text(), original)
        self.assertEqual([s["facing"] for s in rig.values() if s["type"]=="camera"], ["front","rear"])

    def test_measured_gait_yields_empirical_covariance(self):
        rows = [{"action":"forward", "cycles":2,"forward_m":x,"lateral_m":y,
                 "yaw_rad":0.,"elapsed_s":4.4} for x,y in ((.08,-.01),(.1,.01))]
        profile = fit(self.profile, {"gaits":rows,"provenance":"foot-mark fixture"})
        locomotion = profile["locomotion"]
        self.assertAlmostEqual(locomotion["actions"]["forward"]["stride_m"]["value"], .045)
        self.assertGreater(locomotion["slip_model"]["covariance"][1][1], 0)

    def test_wheel_pulse_from_actual_ack_and_tape_trials(self):
        model=model_definition(self.path,{"robot_id":"rover","model":"rover"})
        trials=dict(straight=[{"direction":"forward","applied_pulse_ms":200,"distance_m":d,"pulses":5}
                              for d in (.99,1.01)],turn=[{"side":"left","arc_length_m":d,"yaw_rad":math.pi}
                                                       for d in (.9,1.)],provenance="tape fixture")
        m=fit(model,trials)["locomotion"]
        odom=RobotOdometry(m)
        for seq,(mask,stamp) in enumerate([(0,0),(1,500),(0,700)],1):
            odom.applied(dict(stage="applied",authority="a",epoch="b",generation=1,sequence=seq,
                              commanded_mask=mask,provider_received_utc_ms=stamp), stamp/1000)
        self.assertAlmostEqual(odom.snapshot()["delta_body_pose"][0],.2)
        odom.applied({"type":"gap"}, 1.)
        self.assertFalse(odom.snapshot()["continuity"])

    def test_spider_firmware_epoch_and_duplicate(self):
        odom=RobotOdometry(self.profile["locomotion"])
        def packet(tick,x,epoch):
            return {"receiver_id":"legs","boot_id":"boot","capture_monotonic_us":tick,
                    "spider_motion":{"session":"s","servo_odometry":{"origin_epoch":epoch,"calibration_revision":1,
                       "calibration_valid":True,"continuous_from_origin":True,"x_mm":x,"y_mm":0,"heading_rad":0}}}
        odom.observe(packet(1,12,3));odom.observe(packet(2,20,3));odom.observe(packet(2,20,3))
        self.assertEqual(odom.snapshot()["sequence"],2)
        self.assertAlmostEqual(odom.snapshot()["delta_body_pose"][0],.008)
        odom.observe(packet(3,0,4))
        self.assertIsNone(odom.snapshot()["delta_body_pose"])


if __name__ == "__main__":
    unittest.main()
