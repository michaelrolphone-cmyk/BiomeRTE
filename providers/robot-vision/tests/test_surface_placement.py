import copy
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import numpy as np

import test_rover_gimbal as gimbal_tests
from surface_placement import MAX_OBSERVATIONS


class SurfacePlacementTests(unittest.TestCase):
    def setUp(self):
        gimbal_tests.ReplacementTests.setUp(self)
        self.now = [1000.]
        clock = patch("time.monotonic", side_effect=lambda: self.now[0])
        clock.start()
        self.addCleanup(clock.stop)

    def start_scan(self):
        return gimbal_tests.ReplacementTests.scan(self, True)

    def accept(self, pan=0, tilt=0, *, scanning=True, elapsed=.6):
        self.now[0] += elapsed
        packet = gimbal_tests.ReplacementTests.head_packet(self, self.now[0], pan, tilt, range(64))
        packet.update(schema="biome.capture.v1", capture_clock="esp_timer", width=1280, height=720,
                      served_monotonic_us=packet["capture_monotonic_us"] + 100000,
                      capture_timestamp_semantics="camera_driver_first_dma_buffer")
        packet["frame_id"] = packet["boot_id"] + ":" + str(packet["capture_monotonic_us"])
        raw = packet["lidar"]["sensors"][0]
        raw["gimbal"]["scanning"] = scanning
        packet["gimbal"] = dict(raw["gimbal"], observed_monotonic_us=packet["capture_monotonic_us"])
        interval = [self.now[0] - .02, self.now[0] - .01]
        self.service.lidar.enqueue(packet, interval)
        self.service.lidar.process(*self.service.lidar.pending)
        return dict(frame_id=packet["frame_id"], sensor_packet=packet,
                    capture_host_monotonic_interval_s=interval)

    def placement(self, frame):
        return self.service._capture_surface_placement(frame)["surface_placement"]

    def image_at(self, frame, tick):
        image = copy.deepcopy(frame)
        packet = image["sensor_packet"]
        delta = (tick - packet["capture_monotonic_us"]) / 1e6
        packet["capture_monotonic_us"] = tick
        packet["served_monotonic_us"] = tick + 100000
        image["frame_id"] = packet["frame_id"] = packet["boot_id"] + ":" + str(tick)
        packet["gimbal"]["observed_monotonic_us"] = tick
        image["capture_host_monotonic_interval_s"] = [value + delta for value in image["capture_host_monotonic_interval_s"]]
        return image

    def test_stationary_capture_uses_accepted_head_transform_and_optical_metres(self):
        started = self.start_scan()
        frame = self.accept(40, 20)
        result = self.placement(frame)
        self.assertTrue(result["valid"], result)
        self.assertEqual(result["frame_id"], frame["frame_id"])
        self.assertEqual(result["scan_id"], started["stationary_scan"]["session_id"])
        self.assertEqual(result["map_id"], self.service.map_id)
        self.assertEqual(result["range_observed_monotonic_us"], frame["sensor_packet"]["lidar"]["sensors"][0]["observed_monotonic_us"])
        self.assertEqual(result["camera_capture_monotonic_us"], frame["sensor_packet"]["capture_monotonic_us"])
        accepted = self.service.range_graph.frames[result["range_frame_key"]]
        expected = np.asarray(accepted["pose"]) @ np.asarray(accepted["head_mount"])
        np.testing.assert_allclose(result["T_submap_lidar"], expected)
        # The caller converts camera to LiDAR coordinates exactly once. Native
        # placement includes no extra camera baseline, reflection or metre scale.
        camera_point = np.array([.1, .2, 1., 1.])
        lidar_point = camera_point + [0, -.0254, 0, 0]
        np.testing.assert_allclose(np.asarray(result["T_submap_lidar"]) @ lidar_point,
                                   expected @ lidar_point)
        self.assertFalse(result["camera_lidar_translation_applied"])
        self.assertEqual(result["stationary_qualification"], "operator_stationary")
        self.assertFalse(result["navigation_usable"])
        self.assertNotIn("T_world_submap", result)
        result["T_submap_lidar"][0][3] = 999
        self.assertNotEqual(self.placement(frame)["T_submap_lidar"][0][3], 999)

    def test_exact_sensor_tick_survives_newer_aim_and_does_not_borrow_latest_pose(self):
        self.start_scan()
        frame = self.accept(-20, 10)
        original = self.placement(frame)
        self.accept(30, -10)
        old = self.placement(frame)
        self.assertTrue(old["valid"], old)
        self.assertEqual(old["T_submap_lidar"], original["T_submap_lidar"])
        self.assertEqual((old["pan_deg"], old["tilt_deg"]), (-20, 10))
        changed = copy.deepcopy(frame)
        changed["sensor_packet"]["lidar"]["sensors"][0]["observed_monotonic_us"] += 1
        # The optional JPEG snapshot is not the range source. The descriptor
        # returns the exact cached accepted row instead of relabeling this row.
        self.assertEqual(self.placement(changed)["range_observation"], original["range_observation"])

    def test_capture_identity_boot_aim_and_calibration_must_match(self):
        self.start_scan()
        frame = self.accept()
        wrong = copy.deepcopy(frame)
        wrong["frame_id"] = "older-image"
        self.assertEqual(self.placement(wrong)["reason"], "capture_identity_unavailable")
        wrong = copy.deepcopy(frame)
        wrong["sensor_packet"]["boot_id"] = "new-boot"
        wrong["frame_id"] = wrong["sensor_packet"]["frame_id"] = "new-boot:" + str(wrong["sensor_packet"]["capture_monotonic_us"])
        self.assertEqual(self.placement(wrong)["reason"], "paired_range_unavailable")
        wrong = copy.deepcopy(frame)
        wrong["sensor_packet"]["gimbal"]["pan_deg"] = 1
        self.assertEqual(self.placement(wrong)["reason"], "capture_aim_changed")
        wrong = copy.deepcopy(frame)
        wrong["sensor_packet"]["gimbal"]["settled"] = False
        self.assertEqual(self.placement(wrong)["reason"], "camera_head_pose_unsettled")
        wrong = copy.deepcopy(frame)
        packet = wrong["sensor_packet"]
        packet["capture_monotonic_us"] += 300000
        packet["gimbal"]["observed_monotonic_us"] = packet["capture_monotonic_us"]
        wrong["frame_id"] = packet["frame_id"] = packet["boot_id"] + ":" + str(packet["capture_monotonic_us"])
        self.assertEqual(self.placement(wrong)["reason"], "paired_range_unavailable")
        self.service.calibration = dict(self.service.calibration, calibration_id="changed")
        revision = self.service.range_graph.surface_placements.geometry_revision
        changed = self.placement(frame)
        self.assertEqual(changed["reason"], "calibration_changed")
        self.assertNotEqual(changed["geometry_revision"], revision)
        self.assertFalse(self.service.range_graph.surface_placements.observations)

    def test_malformed_optional_capture_fields_withhold_placement_without_breaking_video(self):
        self.start_scan()
        frame = self.accept()
        for changed in (None, [], {"sensor_packet": []}, {"sensor_packet": {"lidar": []}}):
            self.assertFalse(self.service.range_graph.surface_placements.for_capture(changed)["valid"])
        for field, value in (("lidar", []), ("lidar", {"sensors": [None, "invalid"]})):
            changed = copy.deepcopy(frame)
            changed["sensor_packet"][field] = value
            self.assertTrue(self.placement(changed)["valid"])
        changed = copy.deepcopy(frame)
        changed["sensor_packet"]["gimbal"] = []
        self.assertFalse(self.placement(changed)["valid"])

    def test_independent_jpeg_with_missing_invalid_or_future_row_uses_accepted_range(self):
        import json
        import struct
        from camera_push import unpack_capture
        self.start_scan()
        accepted = self.accept()
        raw = copy.deepcopy(accepted["sensor_packet"]["lidar"]["sensors"][0])
        for mode in ("missing", "invalid", "future"):
            with self.subTest(mode=mode):
                image = self.image_at(accepted, raw["observed_monotonic_us"] + 110000)
                packet = image["sensor_packet"]
                if mode == "missing":
                    packet.pop("lidar")
                else:
                    row = packet["lidar"]["sensors"][0]
                    row["valid"] = False
                    row.pop("distance_mm")
                    row.pop("target_status")
                    if mode == "future":
                        row["observed_monotonic_us"] = packet["capture_monotonic_us"] + 20000
                        row["gimbal"]["observed_monotonic_us"] = row["observed_monotonic_us"]
                encoded = json.dumps(packet).encode()
                image["sensor_packet"], _ = unpack_capture(
                    struct.pack("!I", len(encoded)) + encoded + bytes.fromhex("ffd8ffd9"),
                    packet["receiver_id"], "front")
                original = copy.deepcopy(image)
                result = self.placement(image)
                self.assertTrue(result["valid"], result)
                self.assertEqual(result["range_observation"], raw)
                self.assertEqual(result["range_observed_monotonic_us"], raw["observed_monotonic_us"])
                self.assertEqual(result["frame_id"], image["frame_id"])
                self.assertEqual(image, original, "Pairing rewrote the original camera packet")

    def test_nearest_eligible_prior_skips_newer_future_and_different_aim(self):
        self.start_scan()
        self.accept(-20, 10)
        nearest = self.accept(-20, 10, elapsed=.06)
        image = self.image_at(nearest, nearest["sensor_packet"]["capture_monotonic_us"] + 40000)
        image["sensor_packet"].pop("lidar")
        self.accept(30, -10, elapsed=.03)
        self.accept(-20, 10, elapsed=.06)  # Accepted later, but after this image.
        result = self.placement(image)
        self.assertTrue(result["valid"], result)
        self.assertEqual(result["range_observation"], nearest["sensor_packet"]["lidar"]["sensors"][0])
        self.assertEqual((result["pan_deg"], result["tilt_deg"]), (-20, 10))

    def test_cache_pairing_rejects_future_old_boot_receiver_and_aim(self):
        self.start_scan()
        accepted = self.accept()
        observed = accepted["sensor_packet"]["lidar"]["sensors"][0]["observed_monotonic_us"]
        boundary = self.image_at(accepted, observed + 180000)
        boundary["sensor_packet"].pop("lidar")
        self.assertTrue(self.placement(boundary)["valid"])
        for mode in ("future", "old", "boot", "receiver", "aim"):
            with self.subTest(mode=mode):
                image = self.image_at(accepted, observed - 1 if mode == "future" else
                                      observed + 180001 if mode == "old" else observed + 100000)
                packet = image["sensor_packet"]
                packet.pop("lidar")
                if mode == "boot":
                    packet["boot_id"] = "different-boot"
                    image["frame_id"] = packet["frame_id"] = packet["boot_id"] + ":" + str(packet["capture_monotonic_us"])
                if mode == "receiver":
                    packet["receiver_id"] = "different-receiver"
                if mode == "aim":
                    packet["gimbal"]["pan_deg"] = 20
                result = self.placement(image)
                self.assertFalse(result["valid"], result)
                self.assertNotIn("T_submap_lidar", result)
                self.assertNotIn("range_observation", result)

    def test_selected_raw_observation_is_detached_at_acceptance_and_publication(self):
        self.start_scan()
        frame = self.accept()
        raw = copy.deepcopy(frame["sensor_packet"]["lidar"]["sensors"][0])
        frame["sensor_packet"]["lidar"]["sensors"][0]["distance_mm"][0] = 9999
        frame["sensor_packet"]["lidar"]["sensors"][0]["gimbal"]["pan_deg"] = 50
        selected = self.placement(frame)
        self.assertTrue(selected["valid"], selected)
        self.assertEqual(selected["range_observation"], raw)
        selected["range_observation"]["distance_mm"][0] = 8888
        selected["range_observation"]["gimbal"]["pan_deg"] = -50
        self.assertEqual(self.placement(frame)["range_observation"], raw)

    def test_stopped_or_moved_scan_does_not_reuse_a_historical_alignment(self):
        self.start_scan()
        frame = self.accept()
        graph = self.service.range_graph
        graph.stationary.stop("head_disconnected")
        frame["sensor_packet"].pop("lidar")
        result = self.placement(frame)
        self.assertFalse(result["valid"])
        self.assertEqual(result["reason"], "awaiting_registered_scan")
        self.assertNotIn("T_submap_lidar", result)
        self.start_scan()
        frame = self.accept()
        graph.stationary.applied(dict(stage="applied", commanded_mask=1))
        self.assertFalse(self.placement(frame)["valid"])

    def test_capture_publication_never_waits_for_graph_or_reads_drive_or_database(self):
        self.start_scan()
        frame = self.accept()
        frame["sensor_packet"].pop("lidar")
        graph = self.service.range_graph
        entered, release = threading.Event(), threading.Event()
        def hold():
            with graph.lock:
                entered.set()
                release.wait(3)
        worker = threading.Thread(target=hold)
        worker.start()
        try:
            self.assertTrue(entered.wait(1))
            self.assertEqual(self.placement(frame)["reason"], "placement_graph_busy")
        finally:
            release.set()
            worker.join(1)
        self.assertFalse(worker.is_alive())
        world = graph.world
        graph.world = Mock(side_effect=AssertionError("Image publication touched the database"))
        self.service.parked_head.read_drive = Mock(side_effect=AssertionError("Image publication read the network"))
        try:
            self.assertTrue(self.placement(frame)["valid"])
            graph.world.assert_not_called()
            self.service.parked_head.read_drive.assert_not_called()
        finally:
            graph.world = world

    def test_raw_image_and_wire_packet_keep_the_exact_placement_separate_from_old_analysis(self):
        from leased_publish import packet as encode
        from test_live_camera import unpack
        self.start_scan()
        frame = self.accept()
        expected = self.placement(frame)
        captured = SimpleNamespace(metadata=frame, decoded_monotonic=self.now[0],
                                   image=np.zeros((24, 32, 3), dtype=np.uint8), jpeg_bytes=b"fixture-jpeg")
        previous = dict(frame_id="older:1", pose={"valid": True, "T_map_camera": np.eye(4).tolist()},
                        detections=[{"id": "old-object"}])
        metadata = self.service._raw_live_metadata(captured, previous)
        with self.service.live_frames.subscribe() as inbox:
            self.service.live_frames.publish(metadata, captured.jpeg_bytes)
            decoded, image = unpack(inbox.get(timeout=1))
        self.assertEqual(image, captured.jpeg_bytes)
        self.assertEqual(decoded["frame_id"], frame["frame_id"])
        self.assertEqual(decoded["surface_placement"], expected)
        self.assertEqual(decoded["analysis"]["frame_id"], "older:1")
        self.assertFalse(decoded["pose"]["valid"])
        self.assertEqual(decoded["detections"], [])
        self.assertEqual(unpack(encode(decoded, image))[0]["surface_placement"], expected)

    def test_public_schema_declares_produced_fields_and_additive_frame_version(self):
        from rover_wire import catalog, envelope
        self.start_scan()
        frame = self.accept()
        schema = self.service.query("robot.vision.schemas", {"schema": "rover.vision.frame/1"})
        self.assertEqual(schema, catalog("rover.vision.frame/1"))
        placement = schema["properties"]["surface_placement"]
        valid = self.placement(frame)
        self.assertFalse(set(valid) - set(placement["properties"]))
        self.assertLessEqual(set(placement["required"]), set(valid))
        self.assertEqual(placement["properties"]["range_frame_key"]["type"], "integer")
        self.service.range_graph.stationary.stop("head_stopped")
        invalid = self.placement(frame)
        self.assertFalse(set(invalid) - set(placement["properties"]))
        self.assertLessEqual(set(placement["required"]), set(invalid))
        message = envelope(dict(type="frame", surface_placement=valid), "fixture-resource")
        self.assertEqual(message["schema_version"], {"major": 1, "minor": 3})
        self.assertEqual(message["surface_placement"], valid)

    def test_pose_refinement_requires_new_accepted_evidence_and_cache_is_bounded(self):
        self.start_scan()
        frame = self.accept()
        graph = self.service.range_graph
        result = self.placement(frame)
        accepted = graph.frames[result["range_frame_key"]]
        accepted["head_mount"][0][3] += .01
        self.assertEqual(self.placement(frame)["reason"], "accepted_geometry_changed")
        fresh = self.accept()
        self.assertTrue(self.placement(fresh)["valid"])
        cache = graph.surface_placements
        packet = copy.deepcopy(fresh["sensor_packet"])
        proof = dict(pose=graph.pose, angles=[0, 0], source="stationary_gimbal_scan",
                     view_epoch=[graph.stationary.session_id, packet["receiver_id"], packet["boot_id"]], drive=None)
        for i in range(MAX_OBSERVATIONS + 4):
            packet["lidar"]["sensors"][0]["observed_monotonic_us"] += 1
            packet["lidar"]["sensors"][0]["gimbal"]["observed_monotonic_us"] = packet["lidar"]["sensors"][0]["observed_monotonic_us"]
            cache.accepted(packet, proof, graph.frames[0], graph.frames[0]["head_mount"])
        self.assertEqual(len(cache.observations), MAX_OBSERVATIONS)
        graph._activate(graph.map_id)
        self.assertFalse(cache.observations)

    def test_geometry_epoch_is_stable_on_append_and_changes_on_refinement_after_stop(self):
        self.start_scan()
        first = self.accept(-20, 10)
        graph = self.service.range_graph
        before = self.placement(first)
        second = self.accept(20, 10)
        self.assertEqual(self.placement(second)["geometry_revision"], before["geometry_revision"])
        graph.stationary.stop("head_stopped")
        frame = graph.frames[0]
        angle = .03
        turn = np.array([[np.cos(angle), -np.sin(angle), 0], [np.sin(angle), np.cos(angle), 0], [0, 0, 1]])
        estimate = {"source": "camera_pure_rotation", "revision": 2,
                    "R_neutral_from_optical": (turn @ np.asarray(frame["head_mount"])[:3, :3]).tolist()}
        graph.apply_visual_sweep(graph.map_id, graph.stationary.session_id, first["sensor_packet"]["boot_id"],
                                 {(-20, 10): estimate})
        after = self.placement(first)
        self.assertFalse(after["valid"])
        self.assertEqual(after["reason"], "awaiting_registered_scan")
        self.assertNotEqual(after["geometry_revision"], before["geometry_revision"])
        self.assertFalse(graph.surface_placements.observations)

    def test_parked_world_placement_requires_drive_bracket_and_same_reset(self):
        svc = self.service
        svc.parked_head._prime()
        request = dict(robot_id="rover", world_id=self.world_id, request_id=str(uuid4()))
        svc.query("robot.survey.zero", request)
        frame = self.accept(20, 15, scanning=False)
        result = self.placement(frame)
        self.assertTrue(result["valid"], result)
        self.assertEqual(result["source"], "accepted_parked_range_frame")
        self.assertEqual(result["reset_id"], request["request_id"])
        self.assertEqual(result["world_id"], self.world_id)
        expected = svc.shared_room.room["reference"]["T_enu_body"]
        np.testing.assert_allclose(result["T_world_submap"], expected)
        sample = svc.parked_head.latest
        svc.parked_head.latest = (sample[0], frame["capture_host_monotonic_interval_s"][0] - .01, sample[2])
        self.assertEqual(self.placement(frame)["reason"], "camera_drive_bracket_incomplete")
        svc.parked_head.latest = (("b" * 32, 3, 0), sample[1], sample[2])
        self.assertEqual(self.placement(frame)["reason"], "camera_drive_bracket_incomplete")
        svc.parked_head.latest = sample
        svc.query("robot.survey.zero", dict(request, request_id=str(uuid4())))
        self.assertFalse(svc.range_graph.surface_placements.observations)
        self.assertFalse(self.placement(frame)["valid"])


if __name__ == "__main__":
    unittest.main()
