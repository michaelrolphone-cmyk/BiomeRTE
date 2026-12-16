import unittest

from spider_c3_registry import qualified, retired_offers


class Registry:
    def call(self, op, args):
        if op != "cap.registrations" or args["provider"] != "spider-fixture":
            raise AssertionError(op)
        return {"registrations": [dict(contract=contract, status="found", state="offline",
                                       registration="a" * 32) for contract in args["contracts"]]}


class Device:
    def __init__(self):
        self.sensor = {"receiver_id": "c3", "boot_id": "boot"}
        self.ranges = dict(self.sensor, facing="front", ready=True)
        self.imu = dict(self.sensor, sensors={"attitude": {"valid": True}})

    def query(self, op, args):
        return {"robot.vision.status": dict(robot_id="spider", camera_roles=[]),
                "robot.lidar.snapshot": {"sensors": [self.ranges]},
                "robot.ahrs.snapshot": {"snapshot": self.imu}}[op]


class RegistryCutoverTest(unittest.TestCase):
    def test_cleanup_scopes_never_include_shared_robot_jobs(self):
        rows = list(retired_offers(dict(provider="spider-fixture", resource="vision.spider"), Registry()))
        self.assertTrue(any(row["contract"] == "robot.camera.light.status:1" for row in rows))
        streams = [row["resource"] for row in rows if row["contract"] == "robot.vision.stream:1"]
        self.assertEqual(streams, ["vision.spider.rear"])
        for row in rows:
            self.assertNotIn(row["contract"], ("robot.motion.command:1", "robot.lidar.snapshot:1",
                                              "robot.ahrs.status:1", "robot.descriptor:1"))
            self.assertIn(row["resource"], ("vision.spider", "vision.spider.rear"))

    def test_requires_both_live_instruments_from_identified_boot(self):
        device = Device()
        qualified(device, "c3", "boot")
        for field, change in (("receiver_id", "s3"), ("boot_id", "previous"), ("ready", False)):
            with self.subTest(field=field):
                old = device.ranges[field]
                device.ranges[field] = change
                with self.assertRaises(ValueError):
                    qualified(device, "c3", "boot")
                device.ranges[field] = old
        device.imu["sensors"]["attitude"]["valid"] = False
        with self.assertRaises(ValueError):
            qualified(device, "c3", "boot")
