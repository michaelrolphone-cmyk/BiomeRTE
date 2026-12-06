import sys
import unittest
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from visual_gimbal_rotation import VisualGimbalRotation, View
from calibrated_gimbal_response import fit_head_response


class DenseGimbalRotationTest(unittest.TestCase):
    def test_reserved_primary_slots_and_incremental_bounded_candidates(self):
        est = VisualGimbalRotation(1280, 720, dense=True)

        # Construct the graph bookkeeping from actual frame admissions at the
        # boundary; matching itself is exercised by the rendered-room test.
        def record(aim, settled):
            i = len(est.views)
            est.views.append(
                View(aim, str(i), str(i), np.empty((0, 2)), np.empty((0, 128)), settled)
            )
            if settled:
                est.indices.setdefault(aim, []).append(i)

        for i in range(64):
            record((0, 0), False)
        primary = est.add_view((60, 30), b"invalid", "late", True)
        self.assertEqual(primary["reason"], "image_size_or_decode")
        self.assertEqual(
            est.add_view((60, 30), b"invalid", "extra", False)["reason"],
            "primary_or_supplemental_view_limit",
        )
        for ti, tilt in enumerate(range(-30, 31, 5)):
            pan = list(range(-60, 61, 10))[:: (-1 if ti % 2 else 1)]
            for p in pan:
                record((p, tilt), True)
        calls = []
        est._match = lambda a, b: calls.append((a, b))
        est._collect_matches()
        self.assertLessEqual(len(calls), 11 * len(est.views))
        self.assertTrue(any(b == len(est.views) - 1 for a, b in calls))
        self.assertTrue(any(b - a > 13 for a, b in calls if b > 200))
        nex = len(calls)
        est._collect_matches()
        self.assertEqual(len(calls), nex)

    def test_measured_response_visits_every_pose_in_disjoint_dense_folds(self):
        ims = {}
        for p in range(-60, 61, 10):
            for t in range(-30, 31, 5):
                M = Rotation.from_rotvec(
                    np.radians([0, 0.7984 * p, 0])
                ) * Rotation.from_rotvec(np.radians([-0.7513 * t, 0, 0]))
                ims[p, t] = dict(
                    R_neutral_from_optical=M.as_matrix(), capture_id=f"{p}/{t}"
                )
        model = fit_head_response(ims)
        self.assertEqual(model["angle_count"], 169)
        self.assertEqual(model["validation_scheme"], "ten_disjoint_command_folds")
        self.assertLess(model["heldout_aim_max_deg"], 1e-4)
        ims[50, 30]["R_neutral_from_optical"] = np.eye(3)
        self.assertIsNone(fit_head_response(ims))
