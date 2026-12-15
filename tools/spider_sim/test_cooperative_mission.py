"""Actual sensor/producer/native-atlas integration, without fixture registration."""
import math
from pathlib import Path
import tempfile
import unittest

import numpy as np

from cooperative_mission import (FusionSession, SensorFixture, PROFILES, geometry_overlap,
                                 head_rotation, pose_matrix, yaw_rotation)
from mapping_sweep import Room
from range_world import transform_points
from cooperative_surface_overlay import CurrentSurfaceOverlay


class CooperativeMissionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.session = FusionSession(self.directory.name)
        self.addCleanup(self.session.close)
        self.room = Room("test", (5., 4., 2.4), [])
        self.fixture = SensorFixture(self.room, seed=3, range_noise_m=.001, dropout=0., imu_noise_deg=0.)
        self.bodies = {"rover": pose_matrix(1., 2., .06),
                       "spider": pose_matrix(1.8, 2., .0562, math.pi)}

    def capture(self, robot, at_s, **head):
        packet, truth = self.fixture.sample(robot, at_s, self.bodies, **head)
        return self.session.make_scan(packet), truth

    def rover_acquires_spider(self):
        before, _ = self.capture("rover", .1)
        self.bodies["spider"][0, 3] -= .15
        after, truth = self.capture("rover", 1.1)
        event = self.session.acquire_slot("rover", "spider", before, after,
                                          started_at_s=.2, completed_at_s=1.)
        return before, after, truth, event

    def test_actual_heterogeneous_sensors_and_axial_geometry(self):
        rover, _ = self.capture("rover", .1, pan_deg=60., tilt_deg=-30.)
        spider, _ = self.capture("spider", .2)
        self.assertIsNotNone(rover.packet["image_gray"])
        self.assertNotIn("imu_rotation", rover.packet)
        self.assertIsNone(spider.packet["image_gray"])
        self.assertIn("imu_rotation", spider.packet)
        self.assertEqual(rover.ends.shape, (64, 3))
        # Both estimates start at independent local origins, despite different
        # fixture x/y/yaw. Only the IMU's gravity/relative yaw is retained.
        np.testing.assert_allclose(np.asarray(spider.pose["T_frame_body"])[:2, 3], [0, 0])
        np.testing.assert_allclose(np.asarray(rover.pose["T_frame_body"])[:2, 3], [0, 0])
        with self.assertRaisesRegex(ValueError, "actual_robot_capability"):
            self.fixture.sample("spider", .3, self.bodies, pan_deg=1.)
        with self.assertRaisesRegex(ValueError, "actual_robot_capability"):
            self.fixture.sample("rover", .3, self.bodies, pan_deg=61.)

    def test_no_pose_bootstrap_uses_real_range_rgb_producer(self):
        self.assertFalse(self.session.track_guided_aim("rover", "spider", 0.)["valid"])
        _, after, truth, event = self.rover_acquires_spider()
        self.assertTrue(event["accepted"], event)
        self.assertTrue(event["visual"])
        self.assertGreaterEqual(event["hits"], 2)
        self.assertFalse(event["eligible_for_body_origin_alignment"])
        self.assertEqual(event["measurement"]["position_reference"], "observed_centroid")
        self.assertEqual(event["identity_method"], "exclusive_completed_motion_slot_rgb_range")
        aim = self.session.track_guided_aim("rover", "spider", after.at_s)
        self.assertTrue(aim["valid"])
        self.assertLess(abs(aim["bearing_deg"]), 3.)
        # Geometry evaluation can inspect truth, the admission path cannot.
        result = self.session.admit_scan(after)
        self.assertTrue(np.all(~result["valid"][truth["peer_hits"]]))
        self.assertGreater(self.session.masked_zones, 0)
        self.assertIn("peer_fusion.py", self.session.producer_source["path"])

    def test_fixed_tof_spider_acquires_rover_without_camera(self):
        before, _ = self.capture("spider", .1)
        self.bodies["rover"][0, 3] += .15
        after, _ = self.capture("spider", 1.1)
        event = self.session.acquire_slot("spider", "rover", before, after,
                                          started_at_s=.2, completed_at_s=1.)
        self.assertTrue(event["accepted"], event)
        self.assertFalse(event["visual"])
        self.assertEqual(event["identity_method"], "exclusive_completed_motion_slot_range")

    def test_identity_requires_exclusive_completed_slot_and_held_observer(self):
        before, _ = self.capture("rover", .1)
        self.bodies["spider"][0, 3] -= .15
        after, _ = self.capture("rover", 1.1)
        event = self.session.acquire_slot("rover", "spider", before, after,
            started_at_s=.2, completed_at_s=1., moving_peers=["spider", "unknown"])
        self.assertFalse(event["accepted"])
        self.assertIn("unqualified", event["reason"])
        self.session.update_pose("rover", body_delta_m=(.02, 0, 0), at_s=1.2)
        moved, _ = self.capture("rover", 1.3)
        event = self.session.acquire_slot("rover", "spider", before, moved,
            started_at_s=.2, completed_at_s=1.2)
        self.assertEqual(event["reason"], "observer_moved_during_peer_slot")

    def test_range_motion_updates_uncertain_command_prior_before_mapping(self):
        # Keep the other robot outside this sensor view. Commanded .20 m has
        # only .13 m physical progress; the estimator receives no plant delta.
        self.bodies["spider"] = pose_matrix(.4, .4, .0562)
        self.bodies["rover"][0, 3] = 2.
        before, _ = self.capture("rover", .1)
        self.bodies["rover"][0, 3] += .13
        self.session.update_pose("rover", body_delta_m=(.20, 0, 0), at_s=1., translation_sigma_m=.06)
        after, _ = self.capture("rover", 1.1)
        corrected, result = self.session.refine_motion(before, after, commanded_body_delta_m=(.20, 0, 0))
        self.assertTrue(result["accepted"], result)
        self.assertAlmostEqual(result["measured_m"], .13, delta=.01)
        self.assertLess(corrected.pose["T_frame_body"][0][3], .17)
        self.assertGreater(corrected.pose["T_frame_body"][0][3], .12)
        self.assertTrue(self.session.admit_scan(corrected)["accepted"])
        frames = self.session.worlds["rover"].frames(self.session.worlds["rover"].revision)
        self.assertTrue(frames)
        self.assertNotIn("image_gray", str(frames))

    def test_native_keyframes_filter_redundant_stream_and_bound_evidence(self):
        self.bodies["spider"] = pose_matrix(.3, .3, .0562)
        accepted = 0
        for step in range(1, 31):
            scan, _ = self.capture("rover", .2*step)
            accepted += self.session.admit_scan(scan)["accepted"]
        self.assertEqual(accepted, 2)  # initial view and five-second heartbeat
        summary = self.session.summary()
        self.assertEqual(summary["raw_captures"], 30)
        self.assertEqual(summary["keyframe_redundant"], 28)
        self.session.max_keyframes_per_robot = 2
        scan, _ = self.capture("rover", 7., pan_deg=45.)
        result = self.session.admit_scan(scan)
        self.assertEqual(result["reason"], "native_keyframe_evidence_backpressure")
        self.assertEqual(self.session.worlds["rover"].revision, 2)
        self.assertFalse(summary["native_keyframe_policy"]["raw_rgb_archived"])

    def test_reference_surface_quads_leave_missing_and_depth_gaps_open(self):
        self.bodies["spider"] = pose_matrix(.3, .3, .0562)
        self.bodies["rover"][0, 3] = 2.
        scan, _ = self.capture("rover", .1)
        self.session.admit_scan(scan)
        patches, proof = self.session.reference_patches(exclude_robot="spider")
        self.assertGreater(len(patches), 64)
        self.assertEqual(proof["source_revisions"], {"rover": 1})
        self.assertEqual(proof["source_holdouts"], "actual_uninterpolated_beam_centers")
        self.assertEqual(proof["missing_data_policy"], "leave_open")
        own, proof = self.session.reference_patches(exclude_robot="rover")
        self.assertEqual(len(own), 0)  # source cannot create its own reference

    def test_observed_peer_continuity_survives_long_motion_and_loss_reacquires(self):
        _, _, _, identified = self.rover_acquires_spider()
        self.assertTrue(identified["accepted"])
        accepted = 0
        for step in range(1, 151):
            self.bodies["spider"][0, 3] += .004
            scan, _ = self.capture("rover", 1.1+.2*step)
            event = self.session.track_observed_peer("rover", "spider", scan)
            accepted += event["accepted"]
        self.assertGreater(accepted, 130)
        aim = self.session.track_guided_aim("rover", "spider", 31.1)
        self.assertTrue(aim["valid"])
        self.assertGreater(aim["range_m"], 1.)
        scan, _ = self.capture("rover", 40.)
        event = self.session.track_observed_peer("rover", "spider", scan)
        self.assertFalse(event["accepted"])
        self.assertTrue(event["reacquire"])

    def test_native_geometry_corrects_observable_heading_without_truth_input(self):
        self.bodies["spider"] = pose_matrix(.3, .3, .0562)
        self.bodies["rover"] = pose_matrix(2., 2., .06)
        time, previous = 0., 0.
        for angle in range(0, 360, 10):
            self.session.update_pose("rover", yaw_delta_rad=math.radians(angle-previous), at_s=time)
            previous = angle
            self.bodies["rover"][:3, :3] = yaw_rotation(math.radians(angle))
            for tilt in (-25., 0., 25.):
                time += .3
                scan, _ = self.capture("rover", time, tilt_deg=tilt)
                self.session.admit_scan(scan)
        time += .2
        self.session.update_pose("rover", yaw_delta_rad=math.radians(-previous), at_s=time)
        self.bodies["rover"][:3, :3] = yaw_rotation(math.radians(10.))
        self.bodies["rover"][0, 3] += .05
        self.session.update_pose("rover", body_delta_m=(.08, 0., 0.), yaw_delta_rad=math.radians(12.),
                                 at_s=time, translation_sigma_m=.04, yaw_sigma_rad=math.radians(2.))
        time += .2
        scan, _ = self.capture("rover", time)
        corrected, evidence = self.session.refine_native_pose(scan)
        self.assertTrue(evidence["accepted"], evidence)
        T = np.asarray(corrected.pose["T_frame_body"])
        self.assertAlmostEqual(math.degrees(math.atan2(T[1, 0], T[0, 0])), 10., delta=.7)
        self.assertLess(evidence["after_rms_m"], .8*evidence["before_rms_m"])
        self.assertGreaterEqual(evidence["observable_rank"], 2)

    def test_moving_heterogeneous_scans_qualify_one_mesh_from_independent_gauges(self):
        self.fixture = SensorFixture(Room("furnished", (4., 3.5, 2.4), [], [
            [2.5, .6, 0., 3.1, 1.3, .6], [.2, 2.5, 0., 1.6, 3.4, .8],
            [2.4, 2.2, 0., 3.2, 2.8, .45], [3.55, .4, .35, 3.8, 2.4, 1.4]]),
            seed=1, dropout=0., range_noise_m=.001, imu_noise_deg=0.)
        self.bodies = {"rover": pose_matrix(1.10, 1.65, .06),
                       "spider": pose_matrix(1.50, 1.65, .0562)}
        stamp = 0.
        # Each plant really translates first. Its independently estimated
        # native origin and .15 m command prior persist across the full sweep.
        for robot in ("rover", "spider"):
            stamp += .3
            first, _ = self.capture(robot, stamp)
            self.session.admit_scan(first)
            self.bodies[robot][0, 3] += .15
            stamp += 1.
            self.session.update_pose(robot, body_delta_m=(.15, 0., 0.), at_s=stamp,
                                     translation_sigma_m=.012)
            heading = 0.
            for degrees in range(0, 360, 10):
                yaw = math.radians(degrees)
                if robot == "rover":
                    self.session.update_pose(robot, yaw_delta_rad=yaw-heading, at_s=stamp,
                                             yaw_sigma_rad=math.radians(.03))
                heading = yaw
                for tilt in ((-25., 0., 25.) if robot == "rover" else (-12., 0., 12.)):
                    stamp += .3
                    self.bodies[robot][:3, :3] = yaw_rotation(yaw) @ (
                        np.eye(3) if robot == "rover" else head_rotation(0., tilt))
                    exposure, _ = self.capture(robot, stamp, tilt_deg=tilt if robot == "rover" else 0.)
                    self.session.admit_scan(exposure)
        self.assertIsNone(self.session.atlas.submap_transform("spider", self.session.map_ids["spider"]))
        old_revision = self.session.atlas.revision
        result = self.session.try_register()
        self.assertTrue(result["qualified"], result)
        estimate = np.asarray(result["T_room_native"])
        # Only this evaluator knows the independently established physical
        # origins were .40 m apart. It never seeded candidate generation.
        self.assertAlmostEqual(estimate[0, 3], .40, delta=.025)
        self.assertAlmostEqual(estimate[1, 3], 0., delta=.025)
        self.assertLess(abs(math.atan2(estimate[1, 0], estimate[0, 0])), math.radians(1.))
        self.assertGreater(result["evidence"]["held_out_inliers"], 100)
        self.assertIsNone(self.session.atlas.submap_transform("spider", self.session.map_ids["spider"], old_revision))
        mesh = self.session.mesh()
        self.assertEqual(mesh["sources"], ["rover", "spider"])
        self.assertGreater(len(mesh["faces"]), 1000)
        self.assertFalse(mesh["watertight"])
        self.assertEqual(self.session.shared_snapshot()["unlocalized_submaps"], [])


class GeometryAdmissionTests(unittest.TestCase):
    @staticmethod
    def three_surfaces():
        rng = np.random.default_rng(91)
        clouds = []
        for axis, origin, width, height in ((0, [.48, -.15, .1], 1.8, 2.1),
                (1, [-.1, 1.4, .23], 2.4, 1.25), (2, [-.2, -.3, -.8], 1.7, 2.6)):
            points = np.zeros((200, 3))
            points[:, [a for a in range(3) if a != axis]] = rng.random((200, 2))*[width, height]
            clouds.append(points+origin)
        return np.concatenate(clouds)

    def test_full_yaw_match_keeps_independent_geometry_guards(self):
        source = self.three_surfaces()
        T = pose_matrix(.8, -.4, .21, .63)
        target = transform_points(T, source)
        result = geometry_overlap(source, target)
        self.assertIsNotNone(result)
        np.testing.assert_allclose(result["T_world_submap"], T, atol=.015)
        self.assertGreater(result["observability_ratio"], .08)

    def test_repeated_room_wrong_geometry_and_single_plane_stay_unqualified(self):
        source = self.three_surfaces()
        repeated = np.concatenate([source, source+[4., 0., 0.]])
        self.assertIsNone(geometry_overlap(source, repeated))
        rng = np.random.default_rng(4)
        wrong = rng.normal(size=(700, 3))
        self.assertIsNone(geometry_overlap(source, wrong))
        floor = np.c_[rng.uniform(-1, 1, (300, 2)), np.zeros(300)]
        self.assertIsNone(geometry_overlap(floor, floor))


class CurrentSurfaceOverlayTests(unittest.TestCase):
    def setUp(self):
        from range_world import RangeWorld
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.world = RangeWorld(Path(self.directory.name)/"native.db","native")
        self.addCleanup(self.world.close)
        self.overlay = CurrentSurfaceOverlay(self.world,"rover","map")

    def frame(self, key, at_s, end_x, *, y=0., sigma=.01, exposure=None):
        return dict(key=key, pose=np.eye(4).tolist(), origins=[[0.,y,.12]], ends=[[end_x,y,.12]],
            zones=[27], depths_m=[end_x], observed_at=at_s,
            acquisition_id=exposure or f"actual-exposure-{key}",
            pose_uncertainty=np.diag([sigma**2,sigma**2,.001**2]).tolist())

    def admit(self, frame):
        revision = self.world.put_frames("rover","map",[frame])
        self.overlay.observe_frame(frame,revision)

    def test_two_later_measured_free_rays_only_change_current_selection(self):
        original = self.frame(1,.1,1.)
        self.admit(original)
        self.admit(self.frame(2,1.,2.))
        self.assertEqual(self.overlay.revision,0)
        self.admit(self.frame(3,2.,2.1))
        self.assertGreater(self.overlay.revision,0)
        self.assertEqual(self.overlay.filter_frame(original)["ends"],[])
        self.assertEqual(self.overlay.filter_frame(original,overlay_revision=0)["ends"],original["ends"])
        self.assertEqual(self.world.frames(1)["rover","map",1]["ends"],original["ends"])
        self.assertEqual(self.world.revision,3)  # auxiliary overlay did not rewrite native history
        restored = CurrentSurfaceOverlay(self.world,"rover","map")
        self.assertEqual(restored.revision,self.overlay.revision)
        proof = restored.tombstones[1,27][1]
        self.assertEqual([w["frame_key"] for w in proof["witnesses"]],[2,3])
        self.assertTrue(proof["original_observations_preserved"])

    def test_missing_off_axis_repeated_or_uncertain_rays_do_not_clear_surface(self):
        original = self.frame(1,.1,1.)
        self.admit(original)
        self.admit(self.frame(2,1.,2.,y=.10))
        self.admit(self.frame(3,2.,2.,y=.10))
        self.admit(self.frame(4,3.,2.,sigma=.10))
        self.admit(self.frame(5,4.,2.,sigma=.10))
        self.assertEqual(self.overlay.revision,0)
        self.admit(self.frame(6,5.,2.,exposure="same-physical-exposure"))
        self.admit(self.frame(7,6.,2.,exposure="same-physical-exposure"))
        self.assertEqual(self.overlay.revision,0)
        self.assertEqual(self.overlay.filter_frame(original)["ends"],original["ends"])


if __name__ == "__main__":
    unittest.main()
