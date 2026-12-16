"""Cross-source placement uses untreated held-out observations, local source identity and a pinned survey."""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from range_pose_graph import planar
from range_world import RangeWorld, transform_points
from room_relocalization import RoomRelocalizer, room_overlap
from rover_gimbal import projection


def three_surfaces():
    rng = np.random.default_rng(91)
    data = []
    for normal, width, height, origin in [
            (0, 1.8, 2.1, [.48,-.15,.1]), (1, 2.4, 1.25, [-.1,1.4,.23]), (2, 1.7, 2.6, [-.2,-.3,-.8])]:
        points = np.zeros((200,3))
        points[:,[a for a in range(3) if a != normal]] = rng.random((len(points),2)) * [width,height]
        data.extend(points + origin)
    return np.asarray(data)


class TestSharedRegistration(unittest.TestCase):
    def setUp(self):
        self.local = three_surfaces()
        self.pose = planar(1.7, -3.45, .81)
        self.pose[2,3] = .83
        self.target = transform_points(self.pose, self.local)
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.world = RangeWorld(Path(self.root.name) / "archive.sqlite", "bedroom")
        self.addCleanup(self.world.close)
        self.model = dict(model_id="rover-c3-gimbal-v1",
                          gimbal=dict(pan_positive="left", tilt_positive="down", zone_flip_x=True,
                                      zone_flip_y=True, camera_optical_mirror_x=True))
        graph = SimpleNamespace(world=self.world, robot="rover", stationary=None, lock=threading.RLock())
        room = {"world_id":"bedroom", "survey_revision":3}
        shared = SimpleNamespace(range_metadata=lambda *_: dict(room_survey=room))
        self.service = SimpleNamespace(shared_room=shared, config={}, robot_definition=self.model, range_graph=graph)
        self.ref = SimpleNamespace(world_id="bedroom", survey_revision=3,
            reference_version=lambda exclude:(3,(("spider","carpet",4),)),
            reference_surface=lambda exclude:(700040,self.target))
        self.matcher = RoomRelocalizer(self.service,self.ref)

    def capture(self, physical=True):
        for key,pts in enumerate(np.array_split(self.local,2)):
            frame = dict(key=key, pose=np.eye(4).tolist(), ends=pts.tolist(), origins=np.zeros_like(pts).tolist(),
                         parked_view=["session","rover-head","boot",key,0],
                         angular_status="camera_pure_rotation",camera_rotation={"source":"camera_pure_rotation"},
                         projection=projection(self.model["gimbal"]) if physical else {"flip_x":False})
            self.world.put_frames("rover","pass",[frame],allow_first_origin=False)

    def test_known_rigid_pose_and_partial_occlusion(self):
        # An extra patch from outside the overlap must not make it another physical room.
        reference = np.vstack([self.target,self.target[:61]+[1,2,-1]])
        noisy = reference + np.random.default_rng(80).normal(0,.002,reference.shape)
        result = room_overlap(self.local,noisy)
        self.assertIsNotNone(result)
        np.testing.assert_allclose(result["T_world_submap"],self.pose,atol=.025)
        self.assertGreater(result["held_out_inliers"],100)
        self.assertLess(result["held_out_rms_m"],.02)

    def test_single_wall_twin_rooms_and_unrelated_cloud_rejected(self):
        wall = self.local[:200]
        self.assertIsNone(room_overlap(wall, transform_points(self.pose,wall)))
        self.assertIsNone(room_overlap(self.local, np.vstack([self.target,self.target + [5, 2, 0]])))
        self.assertIsNone(room_overlap(self.local, np.random.default_rng(38).normal(size=(800,3))))
        self.assertIsNone(room_overlap(self.local[:4],self.target))

    def test_persistent_match_only_once_and_previous_map_version_remains_unplaced(self):
        self.capture()
        revision = self.world.revision
        self.matcher.check()
        saved = self.world.links(self.world.revision)["rover","pass"]
        self.assertNotIn(("rover","pass"),self.world.links(revision))
        self.assertEqual((saved["room_world_id"],saved["survey_revision"],saved["reference_revision"],
                          saved["source_revision"]),("bedroom",3,700040,revision))
        self.assertEqual(saved["method"],"shared_room_lidar_match")
        np.testing.assert_allclose(saved["T_enu_submap"],self.pose,atol=.01)
        np.testing.assert_array_equal(saved["T_enu_submap"],saved["T_world_submap"])
        self.matcher.check()
        self.assertEqual(self.world.revision,revision+1)

    def test_no_link_for_wrong_basis_or_active_scan(self):
        self.capture(False)
        self.matcher.check()
        self.assertFalse(self.world.links(self.world.revision))
        self.capture()
        self.service.range_graph.stationary = SimpleNamespace(map_id="pass", active=True)
        self.matcher.check()
        self.assertFalse(self.world.links(self.world.revision))

    def test_changed_reference_and_concurrent_survey_take_precedence(self):
        self.capture()
        with patch.object(self.ref,"reference_version",side_effect=[(3,(4,)),(3,(5,))]):
            self.matcher.check()
        self.assertFalse(self.world.links(self.world.revision))
        def survey_while_matching(source, target):
            self.world.anchor_submap("rover","pass",np.eye(4).tolist(),3,"owner")
            return {"T_world_submap":self.pose.tolist()}
        with patch("room_relocalization.room_overlap",side_effect=survey_while_matching):
            self.matcher.check()
        link = self.world.links(self.world.revision)["rover","pass"]
        self.assertEqual(link["method"],"gimbal_surveyed_start_enu")

    def test_native_non_identity_world_basis_is_respected(self):
        self.capture()
        basis = planar(-2,.5,.4)
        self.service.robot_definition = {"model_id":"test-depth"}
        self.service.shared_room.range_metadata = lambda *_: {
            "room_survey":{"world_id":"bedroom","survey_revision":3},
            "range_registration":dict(range_world_id="bedroom", T_enu_range=basis.tolist())}
        self.matcher.check()
        link = self.world.links(self.world.revision)["rover","pass"]
        np.testing.assert_allclose(basis @ link["T_world_submap"],self.pose,atol=.01)
