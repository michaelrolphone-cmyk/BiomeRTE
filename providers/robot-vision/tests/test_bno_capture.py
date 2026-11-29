import math
import unittest
import numpy as np
from bno_capture import BnoCaptureHistory
from multisensor_mapping import AttitudePoseEstimator


def packet(tick, observed, seq, *, boot="boot", reset=0, valid=True, angle=0.):
    return {"receiver_id": "rear-physical", "boot_id": boot, "camera_id": "rear",
            "frame_id": f"{boot}:{tick}", "capture_monotonic_us": tick,
            "bno": {"schema": "rover.bno085.v1", "resets": reset, "ready": True, "valid": valid,
                    "coordinate_frame": "sensor_body_unmounted",
                    "quaternion": {"sequence": seq, "accuracy": 0, "observed_monotonic_us": observed,
                                   "valid": valid, "i": 0., "j": 0., "k": math.sin(angle/2),
                                   "real": math.cos(angle/2)}}}


class BnoClockTests(unittest.TestCase):
    def test_selects_only_causal_sample_of_same_receiver_boot_and_datum(self):
        h = BnoCaptureHistory()
        h.remember(packet(1_010_000, 1_000_000, 2))
        h.remember(packet(1_110_000, 1_100_000, 3))
        image = packet(1_050_000, 1_100_000, 3, valid=False)
        row = h.for_exposure(image)
        self.assertEqual((row["report_sequence"], row["association"], row["capture_age_s"]),
                         (2, "causal_sensor_tick", .05))
        direct = h.for_exposure(packet(1_050_000, 1_040_000, 4))
        self.assertEqual((direct["report_sequence"],direct["association"]), (4,"same_capture"))
        for changed in (dict(boot_id="new"),dict(receiver_id="other"),dict(capture_monotonic_us=2_000_000),
                        dict(bno=dict(image["bno"],resets=1)),
                        dict(bno=dict(image["bno"],last_command={"command_id":"tare"}))):
            self.assertIsNone(h.for_exposure(dict(image, **changed)))
        invalid = packet(1_020_000, 1_010_000, 7)
        invalid["bno"]["quaternion"]["real"] = float("nan")
        self.assertIsNone(BnoCaptureHistory().for_exposure(invalid))

    def test_unknown_mount_reports_sensor_attitude_and_known_mount_uses_increment(self):
        h = BnoCaptureHistory()
        def frame(t, a):
            p = packet(t+1000,t,2,angle=a)
            return {"sensor_packet":p, "bno085_observation":h.for_exposure(p)}
        pending = AttitudePoseEstimator({"level_camera_mount":False})
        self.assertIsNone(pending.prior(frame(1_000_000,0.), "map"))
        self.assertEqual(pending.status["reason"], "awaiting_imu_axis_alignment")
        self.assertEqual(pending.status["sensor_orientation"]["accuracy"],0)
        known = AttitudePoseEstimator({"R_camera_imu":np.eye(3).tolist()})
        known.prior(frame(1_000_000,0.),"map")
        known.fuse({"valid":True,"T_map_camera":np.eye(4).tolist()})
        prior = known.prior(frame(1_100_000,.1),"map")
        self.assertAlmostEqual(prior[1,0],math.sin(.1))
        self.assertTrue(np.array_equal(prior[:3,3],np.zeros(3)))
        self.assertNotIn("imu_origin_camera_m",known.status)
