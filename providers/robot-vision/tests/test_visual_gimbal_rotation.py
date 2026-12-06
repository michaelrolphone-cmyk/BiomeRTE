import sys
import unittest
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from visual_gimbal_rotation import VisualGimbalRotation
from calibrated_gimbal_response import fit_head_response, response_rotation


def rotation(pan, tilt):
    yaw = Rotation.from_rotvec(np.radians([0.0, pan, 0.0])).as_matrix()
    pitch = Rotation.from_rotvec(np.radians([-tilt, 0.0, 0.0])).as_matrix()
    return yaw @ pitch


def jpeg(im):
    return cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 89])[1].tobytes()


class CameraFixture(unittest.TestCase):
    size = (640, 400)
    f = 580.0
    k1 = -0.13
    aims = [(0, 0), (14, 0), (14, 12), (0, 12), (-12, 12), (-12, 0)]

    @classmethod
    def setUpClass(cls):
        cv2.setNumThreads(1)
        w, h = cls.size
        rng = np.random.default_rng(723)
        background = rng.integers(30, 220, (h * 3, w * 3), dtype=np.uint8)
        background = cv2.GaussianBlur(background, (3, 3), 0.65)
        for i in range(2800):
            x, y = rng.integers([0, 0], [3 * w, 3 * h])
            cv2.circle(
                background,
                (x, y),
                int(rng.integers(1, 9)),
                int(rng.integers(0, 255)),
                -1,
            )
        K = np.float64([[cls.f, 0, (w - 1) / 2], [0, cls.f, (h - 1) / 2], [0, 0, 1]])
        bg = K.copy()
        bg[0, 2], bg[1, 2] = (3 * w - 1) / 2, (3 * h - 1) / 2
        yy, xx = np.indices((h, w))
        dst = np.stack([xx, yy], axis=-1).astype(np.float32)
        uv = cv2.undistortPoints(
            dst.reshape(-1, 1, 2), K, np.float64([cls.k1, 0, 0, 0, 0]), P=K
        ).reshape(h, w, 2)
        cls.photos = {}
        for aim in cls.aims:
            H = K @ rotation(*aim).T @ np.linalg.inv(bg)
            clean = cv2.warpPerspective(background, H, cls.size)
            cls.photos[aim] = jpeg(cv2.remap(clean, uv, None, cv2.INTER_LINEAR))
        cls.cal = dict(
            provenance="optical_fixture",
            width=w,
            height=h,
            validated=True,
            fx=cls.f,
            fy=cls.f,
            cx=K[0, 2],
            cy=K[1, 2],
            distortion=[cls.k1, 0, 0, 0, 0],
        )

    def collect(self, aims, cal=None):
        vis = VisualGimbalRotation(*self.size, intrinsics=cal)
        for aim in aims:
            self.assertTrue(vis.add_view(aim, self.photos[aim], str(aim))["accepted"])
        return vis

    def assert_poses(self, vis, tolerance):
        for aim in self.aims:
            item = vis.rotation_for(*aim)
            self.assertIsNotNone(item, aim)
            R = np.array(item["R_neutral_from_optical"])
            err = np.degrees(Rotation.from_matrix(R.T @ rotation(*aim)).magnitude())
            self.assertLess(err, tolerance, (aim, err))
            self.assertAlmostEqual(np.linalg.det(R), 1)
            self.assertGreaterEqual(item["quality"]["inliers"], 12)
            self.assertIn(str(aim), item["frame_ids"])

    def test_known_lens_signed_multi_axis_rotations(self):
        vis = self.collect(self.aims, self.cal)
        self.assertEqual(vis.solve()["status"], "solved")
        self.assert_poses(vis, 0.4)

    def test_multiaxis_shared_lens_and_validation(self):
        vis = self.collect(self.aims)
        state = vis.solve()
        self.assertEqual(state["status"], "solved", state)
        cal = state["calibration"]
        self.assertAlmostEqual(cal["fx"], self.f, delta=self.f * 0.06)
        self.assertAlmostEqual(cal["distortion"][0], self.k1, delta=0.07)
        self.assertLess(cal["heldout_p85_px"], 2.8)
        self.assert_poses(vis, 0.8)

    def test_low_texture_repeats_and_single_axis(self):
        vis = self.collect([(0, 0), (14, 0), (-12, 0)])
        self.assertFalse(
            vis.add_view((0, 12), self.photos[(0, 0)], "repeated")["accepted"]
        )
        black = jpeg(np.zeros(self.size[::-1], np.uint8))
        self.assertFalse(vis.add_view((12, 0), black, "blank")["accepted"])
        self.assertIsNone(vis.rotation_for(0, 0))
        self.assertEqual(vis.solve()["reason"], "intrinsics_not_observable")
        self.assertIsNone(vis.rotation_for(14, 0))

    def test_no_anchor_or_coherent_scene(self):
        vis = self.collect([(14, 12), (0, 12)], self.cal)
        self.assertEqual(vis.solve()["solved_views"], 0)
        vis = self.collect([(0, 0)], self.cal)
        background = np.random.default_rng(77).integers(
            0, 255, self.size[::-1], dtype=np.uint8
        )
        self.assertTrue(
            vis.add_view((14, 12), jpeg(background), "changed_scene")["accepted"]
        )
        self.assertEqual(vis.solve()["solved_views"], 0)

    def test_head_response_interpolates_only_inside_qualified_hull(self):
        aims = [(p, t) for p in (-30, 0, 30) for t in (-15, 0, 15)]
        poses = {
            a: dict(
                R_neutral_from_optical=rotation(0.79 * a[0], 0.75 * a[1]),
                capture_id=str(a),
            )
            for a in aims
        }
        model = fit_head_response(poses)
        self.assertIsNotNone(model)
        self.assertLess(model["leave_one_aim_out_max_deg"], 1e-4)
        self.assertIsNone(response_rotation(model, (31, 0)))
        self.assertIsNone(response_rotation(model, (0, -16)))
        vis = VisualGimbalRotation(*self.size, intrinsics=self.cal, response=model)
        item = vis.rotation_for(12, 6)
        self.assertEqual(item["source"], "calibrated_head_response")
        self.assertIsNone(item["capture_id"])
        np.testing.assert_allclose(
            item["R_neutral_from_optical"], rotation(0.79 * 12, 0.75 * 6), atol=1e-5
        )
        poses[(-30, 15)]["R_neutral_from_optical"] = rotation(30, 15)
        self.assertIsNone(fit_head_response(poses))

    def test_validated_session_estimated_lens_can_be_reopened(self):
        persisted = dict(self.cal, lens_model="centered_square_pixels_k1")
        vis = self.collect(self.aims, persisted)
        self.assertEqual(
            vis.solve()["calibration"]["lens_model"], "centered_square_pixels_k1"
        )
        self.assert_poses(vis, 0.4)

    def test_prior_revalidation_preserves_features_and_checks_focal_changes(self):
        vis = self.collect(self.aims)
        proof = vis.validate_saved_optics(self.cal)
        self.assertEqual(proof["status"], "qualified", proof)
        self.assertGreater(proof["heldout_features"]["features"], 25)
        self.assertIsNotNone(vis.fixed)
        self.assertEqual(len(vis.views), len(self.aims))
        stale = self.collect(self.aims)
        wrong = dict(self.cal, fx=self.f * 1.3, fy=self.f * 1.3)
        self.assertNotEqual(stale.validate_saved_optics(wrong)["status"], "qualified")
        self.assertIsNone(stale.fixed)

    def test_prior_validation_waits_for_independent_axes(self):
        vis = self.collect([(0, 0), (14, 0), (-12, 0)])
        self.assertEqual(vis.validate_saved_optics(self.cal)["status"], "collecting")
        self.assertIsNone(vis.fixed)

    def test_transit_is_never_a_range_pose(self):
        vis = self.collect([(0, 0), (14, 0)], self.cal)
        vis.add_view((0, 12), self.photos[(0, 12)], "moving", settled=False)
        vis.solve()
        self.assertIsNone(vis.rotation_for(0, 12))
        self.assertIsNotNone(vis.rotation_for(14, 0))


if __name__ == "__main__":
    unittest.main()
