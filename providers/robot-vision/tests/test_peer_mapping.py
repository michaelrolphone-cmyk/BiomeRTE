"""Peer fixes retain their frames, timing, covariance and independent map evidence."""
import copy
import json
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import numpy as np

from peer_mapping import (PeerTracker, bridge_fix_observation, peer_alignment_candidate, peer_return_mask,
                          project_peer, verify_peer_alignment)
from range_pose_graph import planar
from range_world import RangeWorld, transform_points
from room_atlas import RoomAtlas
from test_room_relocalization import three_surfaces


def pose(stamp=1., *, robot="rover", frame="room", epoch="room-v1", matrix=None,
         evidence=None, variance=.0001):
    return dict(robot_id=robot, frame_id=frame, frame_epoch=epoch, clock_id="host-acquisition-1",
                observed_at_s=stamp, time_uncertainty_s=.001,
                T_frame_body=np.eye(4).tolist() if matrix is None else np.asarray(matrix).tolist(),
                covariance_xy_yaw=np.diag([variance, variance, math.radians(.3)**2]).tolist(),
                evidence_id=evidence or f"{robot}-native-{stamp}")


def observation(stamp=1., *, peer="spider", point=None, variance=.0004):
    return dict(id=f"peer-{peer}-{stamp}", observer_id="rover", peer_id=peer,
                sensor_id="rover-head", sensor_boot_id="boot-1", capture_us=round(stamp*1e6),
                clock_id="host-acquisition-1", observed_at_s=stamp, time_uncertainty_s=.001,
                coordinate_frame="body", position_reference="body_origin",
                position_m=[1., 0., .1] if point is None else list(point),
                covariance_m2=(np.eye(3)*variance).tolist(),
                identity=dict(confirmed=True, candidates=[peer], evidence_id="target-binding",
                              method="synthetic_known_identity"))


def alignment_pairs(transform=None, outlier=False):
    transform = planar(.8, -.5, .4) if transform is None else transform
    source = np.array([[0., 0., .1], [.2, .05, .1], [.5, .15, .1], [.7, .3, .1]])
    target = transform_points(transform, source)
    rows = []
    for i, (a, b) in enumerate(zip(source, target)):
        stamp = 1. + i*.5
        if outlier and i == 2:
            b = b + [1.5, -.9, 0]
        m = project_peer(observation(stamp, point=b), pose(stamp), now_s=stamp)
        local = planar(a[0], a[1], 0)
        local[2, 3] = a[2]
        p = pose(stamp, robot="spider", frame="spider-native", epoch="submap-1", matrix=local)
        rows.append(dict(measurement=m, peer_pose=p))
    return rows


class PeerObservationTests(unittest.TestCase):
    def test_body_pitch_and_optical_offset_are_composed_at_exposure(self):
        # An optical forward metre maps to body forward, then a pitched observer
        # raises it. Sensor translation is rotated by the body as well.
        pitch = math.radians(20)
        body = np.eye(4)
        body[:3, :3] = [[math.cos(pitch), 0, -math.sin(pitch)], [0, 1, 0],
                       [math.sin(pitch), 0, math.cos(pitch)]]
        body[:3, 3] = [2., 3., .1]
        head = np.eye(4)
        head[:3, :3] = [[0, 0, 1], [-1, 0, 0], [0, -1, 0]]
        head[:3, 3] = [.04, 0, .0254]
        mount = dict(T_body_sensor=head.tolist(), revision=4, evidence_id="head-calibration-4",
                     position_covariance_m2=(np.eye(3)*1e-6).tolist(), angular_variance_rad2=1e-5,
                     dynamic=True, clock_id="host-acquisition-1", observed_at_s=1.)
        obs = dict(observation(point=[0, 0, 1]), coordinate_frame="optical")
        result = project_peer(obs, pose(matrix=body), now_s=1.02, mount=mount)
        self.assertTrue(result["valid"], result)
        expected = body @ head @ [0, 0, 1, 1]
        np.testing.assert_allclose(result["position_m"], expected[:3])
        self.assertGreater(np.linalg.eigvalsh(result["covariance_m2"])[0], 0)
        self.assertEqual(result["mount_revision"], 4)
        bad_mount = dict(mount, observed_at_s=.9)
        self.assertEqual(project_peer(obs, pose(matrix=body), now_s=1.02, mount=bad_mount)["reason"],
                         "peer_dynamic_mount_not_at_exposure")

    def test_ambiguous_identity_bearing_only_and_centroid_reference(self):
        obs = observation()
        obs["identity"]["candidates"].append("second-robot")
        self.assertEqual(project_peer(obs, pose(), now_s=1.)["reason"], "peer_identity_ambiguous")
        obs = observation()
        del obs["position_m"]
        obs["bearing_rad"] = .2
        self.assertEqual(project_peer(obs, pose(), now_s=1.)["reason"], "peer_metric_position_required")
        obs = dict(observation(), position_reference="observed_centroid")
        self.assertTrue(project_peer(obs, pose(), now_s=1.)["valid"])
        rows = alignment_pairs()
        rows[0]["measurement"]["position_reference"] = "observed_centroid"
        self.assertEqual(peer_alignment_candidate(rows)["reason"], "peer_alignment_body_origin_required")

    def test_clock_boot_and_uncertainty_are_not_wall_time_assumptions(self):
        obs = observation()
        self.assertEqual(project_peer(obs, dict(pose(), clock_id="other-device-clock"), now_s=1.)["reason"],
                         "peer_capture_clocks_differ")
        self.assertEqual(project_peer(obs, pose(1.2), now_s=1.01)["reason"], "peer_pose_not_paired_at_capture")
        self.assertEqual(project_peer(obs, pose(), now_s=3.)["reason"], "peer_observation_stale_or_future")
        precise = project_peer(obs, pose(), now_s=1.01)
        uncertain = project_peer(dict(obs, time_uncertainty_s=.06), pose(), now_s=1.01)
        self.assertTrue(uncertain["valid"])
        self.assertGreater(uncertain["covariance_xy_m2"][0][0], precise["covariance_xy_m2"][0][0])
        before = project_peer(observation(), pose(), now_s=1.)
        reboot = project_peer(dict(observation(), sensor_boot_id="boot-2"), pose(), now_s=1.)
        self.assertNotEqual(before["exposure_key"], reboot["exposure_key"])

    def test_invalid_covariance_and_self_observation_do_not_create_pose(self):
        for covariance in ([[1, 0], [0, 1]], np.diag([1, -1, 1]).tolist(),
                           [[1, .3, 0], [0, 1, 0], [0, 0, 1]]):
            self.assertFalse(project_peer(dict(observation(), covariance_m2=covariance), pose(), now_s=1.)["valid"])
        self.assertEqual(project_peer(observation(peer="rover"), pose(), now_s=1.)["reason"],
                         "peer_observer_identity_mismatch")


class PeerTrackTests(unittest.TestCase):
    def tracker(self, **kwargs):
        return PeerTracker("rover", "room", "room-v1", "host-acquisition-1", **kwargs)

    def test_moving_observer_does_not_move_static_peer_and_shared_covariance_does_not_collapse(self):
        tracker = self.tracker(process_accel_mps2=.05)
        first = None
        for i in range(20):
            stamp = 1.+i*.2
            observer = planar(i*.02, .2*math.sin(i*.1), i*.02)
            world = np.array([1.4, .3, .1, 1])
            relative = np.linalg.inv(observer) @ world
            result = tracker.observe(observation(stamp, point=relative[:3]), pose(stamp, matrix=observer), now_s=stamp)
            self.assertTrue(result["accepted"])
            if first is None:
                first = np.asarray(result["covariance_xy_m2"])
        np.testing.assert_allclose(result["position_m"], world[:3], atol=1e-8)
        np.testing.assert_allclose(result["velocity_mps"], [0, 0], atol=1e-8)
        self.assertGreater(np.trace(result["covariance_xy_m2"]), np.trace(first)*.7)

    def test_occlusion_coasts_then_reacquires_without_blocking_local_scan(self):
        tracker = self.tracker()
        for i in range(10):
            stamp = 1+i*.2
            tracker.observe(observation(stamp, point=[1+.08*i*.2, .1, .1]), pose(stamp), now_s=stamp)
        measured = tracker.predict("spider", 2.8)
        self.assertGreater(measured["velocity_mps"][0], .02)
        coast = tracker.predict("spider", 3.3)
        self.assertEqual(coast["status"], "coasting")
        self.assertGreater(coast["position_m"][0], measured["position_m"][0])
        self.assertGreater(np.trace(coast["covariance_xy_m2"]), np.trace(measured["covariance_xy_m2"]))
        lost = tracker.predict("spider", 6.)
        self.assertFalse(lost["valid"])
        self.assertTrue(lost["reacquire"])
        self.assertTrue(lost["local_mapping_allowed"])
        self.assertIsNone(lost["position_m"])
        # A fresh identified fix reacquires after a long occlusion, rather than
        # rejecting it against an arbitrarily extrapolated old position.
        got = tracker.observe(observation(6., point=[2, .4, .1]), pose(6.), now_s=6.)
        self.assertTrue(got["accepted"])
        np.testing.assert_allclose(got["position_m"], [2, .4, .1])

    def test_outlier_duplicate_reconstruction_and_frame_change_preserve_previous_track(self):
        tracker = self.tracker()
        first = tracker.observe(observation(), pose(), now_s=1.)
        repeat = tracker.observe(observation(), pose(), now_s=1.)
        self.assertEqual(repeat["reason"], "peer_exposure_already_used")
        changed = tracker.observe(observation(point=[2, 0, .1]), pose(), now_s=1.)
        self.assertEqual(changed["reason"], "peer_exposure_conflicting_reconstruction")
        outlier = tracker.observe(observation(1.1, point=[4, -3, .1]), pose(1.1), now_s=1.1)
        self.assertEqual(outlier["reason"], "peer_innovation_outlier")
        wrong = tracker.observe(observation(1.2), pose(1.2, epoch="reanchored"), now_s=1.2)
        self.assertEqual(wrong["reason"], "peer_tracker_frame_or_clock_changed")
        np.testing.assert_array_equal(tracker.predict("spider", 1.)["position_m"], first["position_m"])

    def test_state_is_bounded_and_out_of_order_observations_are_not_new_votes(self):
        tracker = self.tracker(max_tracks=2, max_history=4)
        for i in range(9):
            stamp = 1+i*.2
            tracker.observe(observation(stamp, peer=f"robot-{i//3}"), pose(stamp), now_s=stamp)
        self.assertEqual(len(tracker.tracks), 2)
        self.assertEqual(len(tracker.recent), 4)
        self.assertEqual(tracker.predict("robot-0", 3.)["status"], "lost")
        old = tracker.observe(observation(2.5, peer="robot-2"), pose(2.5), now_s=2.6)
        self.assertEqual(old["reason"], "peer_observation_out_of_order")

    def test_peer_and_occluded_rays_do_not_carve_static_map(self):
        tracker = self.tracker()
        track = tracker.observe(observation(point=[1., 0., .1], variance=.0001),
                                pose(variance=.00001), now_s=1.)
        origins = [[0, 0, .1]]*5
        ends = [[1, 0, .1], [2, 0, .1], [.5, 0, .1], [2, 1, .1], [2, 0, 1.]]
        result = peer_return_mask(origins, ends, track, frame_id="room", frame_epoch="room-v1",
                                  clock_id="host-acquisition-1", at_s=1.)
        self.assertEqual(result["peer_mask"], [True, False, False, False, False])
        self.assertEqual(result["occluded_mask"], [False, True, False, False, False])
        self.assertEqual(result["static_mask"], [False, False, True, True, True])
        with self.assertRaisesRegex(ValueError, "frame_or_clock"):
            peer_return_mask(origins, ends, track, frame_id="another-map", frame_epoch="room-v1",
                             clock_id="host-acquisition-1", at_s=1.)
        with self.assertRaisesRegex(ValueError, "predicted_to_scan"):
            peer_return_mask(origins, ends, track, frame_id="room", frame_epoch="room-v1",
                             clock_id="host-acquisition-1", at_s=1.2)


class ExistingBridgeFixTests(unittest.TestCase):
    """The deployed bridge returns a four-field Fix, not a tagged full robot pose."""
    def inputs(self):
        # Exact public shape of biome-rover-console bridge/peer_fusion.py Fix.
        fix = SimpleNamespace(xy=np.array([1.08, .05]), error=.065+.045*1.08, visual=True, hits=2)
        slot = dict(slot_id="motion-slot-8", observer_id="rover", peer_id="spider",
                    moving_peers=["spider"], observer_stationary=True,
                    command_acknowledged=True, completed=True, clock_id="host-acquisition-1",
                    started_at_s=1., completed_at_s=1.8,
                    evidence_ids=["8266-ack-8", "8266-completed-cycle-8"])
        capture = dict(sensor_id="rover-head", sensor_boot_id="rover-boot-2", sequence=51,
                       clock_id="host-acquisition-1", bounds_s=[1.9, 2.1],
                       before=dict(sensor_boot_id="rover-boot-2", sequence=45, bounds_s=[.7, .9]))
        return fix, slot, capture

    def test_existing_fix_centroid_and_error_are_preserved_without_invented_heading(self):
        fix, slot, capture = self.inputs()
        observer = pose(2., matrix=planar(.4, -.3, .7))
        adapted = bridge_fix_observation(fix, observer, slot=slot, capture=capture, height_interval_m=[0., .22])
        self.assertTrue(adapted["valid"], adapted)
        obs = adapted["observation"]
        self.assertEqual(obs["position_reference"], "observed_centroid")
        self.assertFalse(adapted["eligible_for_body_origin_alignment"])
        self.assertNotIn("capture_us", obs)
        self.assertEqual(obs["sequence"], 51)
        self.assertNotIn("yaw_rad", obs)
        result = PeerTracker("rover", "room", "room-v1", "host-acquisition-1").observe(obs, observer, now_s=2.1)
        self.assertTrue(result["accepted"], result)
        np.testing.assert_allclose(result["position_m"][:2], fix.xy)
        self.assertGreater(result["covariance_xy_m2"][0][0], fix.error**2)
        self.assertIn("heuristic", result["measurement"]["uncertainty_qualification"])
        self.assertIn("motion_slot", result["measurement"]["identity_evidence"]["method"])
        rows = alignment_pairs()
        rows[0]["measurement"] = result["measurement"]
        self.assertEqual(peer_alignment_candidate(rows)["reason"], "peer_alignment_body_origin_required")

    def test_unknown_ack_multiple_movers_or_carrying_observer_cannot_claim_peer_identity(self):
        fix, slot, capture = self.inputs()
        for change in (dict(command_acknowledged=False), dict(completed=False),
                       dict(observer_stationary=False), dict(moving_peers=["spider", "second-robot"])):
            adapted = bridge_fix_observation(fix, pose(2.), slot=dict(slot, **change),
                                           capture=capture, height_interval_m=[0., .22])
            self.assertEqual(adapted["reason"], "bridge_peer_motion_slot_unqualified")

    def test_fresh_reboot_counter_or_after_scan_from_before_completion_is_not_a_motion_fix(self):
        fix, slot, capture = self.inputs()
        wrong = dict(capture, sensor_boot_id="rebooted")
        self.assertEqual(bridge_fix_observation(fix, pose(2.), slot=slot, capture=wrong,
                         height_interval_m=[0., .22])["reason"], "bridge_peer_exposure_continuity")
        stale = dict(capture, bounds_s=[1.6, 2.1])
        self.assertEqual(bridge_fix_observation(fix, pose(2.), slot=slot, capture=stale,
                         height_interval_m=[0., .22])["reason"], "bridge_peer_capture_outside_motion_slot")

    def test_broad_capture_interval_increases_uncertainty_without_stranding_local_mapping(self):
        fix, slot, capture = self.inputs()
        capture["bounds_s"] = [1.9, 2.5]
        adapted = bridge_fix_observation(fix, pose(2.2), slot=slot, capture=capture, height_interval_m=[0., .22])
        self.assertTrue(adapted["valid"])
        tracker = PeerTracker("rover", "room", "room-v1", "host-acquisition-1", reacquire_sigma_m=.2)
        result = tracker.observe(adapted["observation"], pose(2.2), now_s=2.5)
        self.assertTrue(result["accepted"], result)
        self.assertTrue(result["reacquire"])
        self.assertTrue(result["local_mapping_allowed"])
        self.assertGreater(result["sigma_m"], .3)


class PeerAlignmentTests(unittest.TestCase):
    def test_moving_peer_constrains_candidate_but_never_directly_merges_maps(self):
        wanted = planar(.8, -.5, .4)
        result = peer_alignment_candidate(alignment_pairs(wanted))
        self.assertTrue(result["valid"], result)
        self.assertFalse(result["eligible_for_atlas"])
        self.assertFalse(result["height_observed"])
        np.testing.assert_allclose(result["T_target_source"], wanted, atol=1e-8)
        self.assertGreater(np.linalg.eigvalsh(result["covariance_xy_yaw"])[0], 0)
        robust = peer_alignment_candidate(alignment_pairs(wanted, outlier=True))
        self.assertTrue(robust["valid"], robust)
        self.assertEqual(robust["inliers"], 3)
        np.testing.assert_allclose(robust["T_target_source"], wanted, atol=1e-8)

    def test_stationary_peer_duplicates_shared_dependencies_and_unpaired_clocks_do_not_align(self):
        rows = alignment_pairs()
        for item in rows:
            item["measurement"]["position_m"] = [1, 0, .1]
            item["peer_pose"]["T_frame_body"] = np.eye(4).tolist()
        self.assertEqual(peer_alignment_candidate(rows)["reason"], "peer_motion_does_not_constrain_alignment_yaw")
        rows = alignment_pairs()
        rows[1] = copy.deepcopy(rows[0])
        self.assertEqual(peer_alignment_candidate(rows)["reason"], "peer_alignment_duplicate_exposure")
        rows = alignment_pairs()
        rows[1]["peer_pose"]["dependencies"] = [rows[0]["measurement"]["evidence_id"]]
        self.assertEqual(peer_alignment_candidate(rows)["reason"], "peer_alignment_circular_or_shared_evidence")
        rows = alignment_pairs()
        rows[0]["peer_pose"]["clock_id"] = "spider-raw-clock"
        self.assertEqual(peer_alignment_candidate(rows)["reason"], "peer_alignment_capture_times_unpaired")

    def test_candidate_does_not_override_single_wall_or_repeated_room_ambiguity(self):
        points = three_surfaces()
        transform = planar(.8, -.5, .4)
        candidate = peer_alignment_candidate(alignment_pairs(transform))
        reference = transform_points(transform, points)
        self.assertFalse(verify_peer_alignment(candidate, points[:200], reference[:200])["eligible_for_atlas"])
        ambiguous = np.vstack([reference, reference+[5, 2, 0]])
        self.assertFalse(verify_peer_alignment(candidate, points, ambiguous)["eligible_for_atlas"])
        result = verify_peer_alignment(candidate, points, reference)
        self.assertTrue(result["eligible_for_atlas"], result)
        wrong = peer_alignment_candidate(alignment_pairs(planar(2.3, -.5, .4)))
        result = verify_peer_alignment(wrong, points, reference)
        self.assertEqual(result["reason"], "peer_and_room_alignment_disagree")
        self.assertTrue(result["independent_geometry_qualified"])

    def test_independently_verified_peer_candidate_feeds_one_existing_room_atlas(self):
        # This uses the real native archives, surface verifier and atlas admission
        # API. The peer candidate itself cannot place the unaligned scan.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            worlds, sources = {}, []
            source = three_surfaces()
            transform = planar(.8, -.5, .4)
            transform[2, 3] = .21  # Geometry, not the planar peer track, finds height.
            reference = transform_points(transform, source)
            try:
                for robot, points, mid in (("rover", reference, "reference"), ("spider", source, "scan")):
                    path = root/(robot+".db")
                    world = worlds[robot] = RangeWorld(path, robot+"-native")
                    sources.append(dict(robot_id=robot, world_id=world.world_id, world_db=str(path),
                                        registration="local_reference"))
                    for key, part in enumerate(np.array_split(points, 2)):
                        frame = dict(key=key, pose=np.eye(4).tolist(), origins=np.zeros_like(part).tolist(),
                                     ends=part.tolist(), observed_at=key+1)
                        world.put_frames(robot, mid, [frame], allow_first_origin=True)
                manifest = root/"shared.json"
                manifest.write_text(json.dumps(dict(world_id="room", sources=sources, local_reference=dict(
                    robot_id="rover", world_id="rover-native", map_id="reference", revision=worlds["rover"].revision))))
                atlas = RoomAtlas(manifest, "rover", root/"rover.db", "rover-native")
                peer_atlas = RoomAtlas(manifest, "spider", root/"spider.db", "spider-native")
                try:
                    candidate = peer_alignment_candidate(alignment_pairs(transform))
                    self.assertTrue(candidate["valid"])
                    self.assertIsNone(atlas.submap_transform("spider", "scan"))
                    old = atlas.revision
                    revision, ref = atlas.reference_surface(("spider", "scan"))
                    verified = verify_peer_alignment(candidate, source, ref)
                    self.assertTrue(verified["eligible_for_atlas"], verified)
                    evidence = dict(verified["evidence"], reference_sources=atlas.reference_witnesses(revision, ("spider", "scan")))
                    atlas.local_frame.save("spider", "scan", worlds["spider"].revision, revision, evidence)
                    np.testing.assert_allclose(atlas.submap_transform("spider", "scan"), transform, atol=.015)
                    self.assertIsNone(atlas.submap_transform("spider", "scan", old))
                    graphs = [SimpleNamespace(world=worlds[r], location=lambda: dict(valid=False)) for r in ("rover", "spider")]
                    first = atlas.read("robot.world.read", {}, graphs[0])
                    second = peer_atlas.read("robot.world.read", {}, graphs[1])
                    self.assertEqual(first["map"], second["map"])
                    # The shared product is identical; each reader still chooses
                    # its own robot's native Local preview.
                    for field in ("room_surface", "submaps", "preferred_local_map_ids"):
                        self.assertEqual(first["lidar_surfaces"][field], second["lidar_surfaces"][field])
                    self.assertEqual(first["unlocalized_submaps"], [])
                    with atlas.connect() as db:
                        self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='range_frames'").fetchone())
                    placed = next(m for m in first["submaps"] if m["robot_id"] == "spider")
                    self.assertEqual(placed["registration_evidence"]["peer_alignment_candidate"], candidate["candidate_id"])
                finally:
                    atlas.close()
                    peer_atlas.close()
            finally:
                for world in worlds.values():
                    world.close()


if __name__ == "__main__":
    unittest.main()
