"""Scan contracts: observed exposure stability, frames, and exact finite bank."""

import json
import math
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from gaits import STAND
from playback import sample_program
import scan_motion as scan


HERE = Path(__file__).parent


class ScanMotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.robot = json.loads((HERE / "profiles/lafvin.json").read_text())

    def fixture(self):
        d = SimpleNamespace(qpos=np.array([0., 0., .06]), qvel=np.zeros(6),
                            geom_xpos=np.array([[.05, -.05, 0], [-.05, -.05, 0],
                                                [.05, .05, 0], [-.05, .05, 0]]),
                            xmat=np.tile(np.eye(3).reshape(1, 9), (2, 1)),
                            contact=SimpleNamespace(geom=np.array([[4, i] for i in range(4)])))
        body = SimpleNamespace(d=d, toes=list(range(4)),
                               model=SimpleNamespace(opt=SimpleNamespace(timestep=.002)))
        return body, scan.CaptureObservation(body)

    def test_capture_requires_full_stable_interval_and_rejects_hidden_spike(self):
        body, observation = self.fixture()
        for _ in range(99):
            observation.observe(body)
        self.assertFalse(observation.capture_ready)
        observation.observe(body)
        self.assertTrue(observation.capture_ready)
        # A brief movement between two 5 Hz reads invalidates the next read,
        # even when its instantaneous angular velocity has already returned to0.
        body.d.qvel[3] = math.radians(6)
        observation.observe(body)
        body.d.qvel[3] = 0
        for _ in range(99):
            observation.observe(body)
        self.assertFalse(observation.capture_ready)
        observation.observe(body)
        self.assertTrue(observation.capture_ready)

    def test_contact_loss_resets_stability_without_declaring_a_completed_exposure(self):
        body, observation = self.fixture()
        for _ in range(100):
            observation.observe(body)
        body.d.contact.geom = body.d.contact.geom[:-1]
        observation.observe(body)
        self.assertFalse(observation.capture_ready)
        self.assertEqual(observation.min_support, 3)
        body.d.contact.geom = np.array([[4, i] for i in range(4)])
        for _ in range(50):
            observation.observe(body)
        self.assertFalse(observation.capture_ready)

    def test_spherical_view_coverage_counts_orientation_and_wraps_yaw(self):
        def view(deg, accepted=True):
            a = math.radians(deg)
            rot = np.array([[math.cos(a), -math.sin(a), 0],
                            [math.sin(a), math.cos(a), 0], [0, 0, 1]])
            return dict(R_world_optical=(rot @ scan.NOMINAL_BODY_FROM_OPTICAL).tolist(),
                        capture_ready=accepted)
        first = scan.angular_coverage([view(0)], resolution_deg=1)["solid_angle_sr"]
        exact_square = 4 * math.asin(math.sin(math.radians(22.5)) ** 2)
        self.assertAlmostEqual(first, exact_square, delta=.025)
        both = scan.angular_coverage([view(0), view(180)], resolution_deg=1)["solid_angle_sr"]
        self.assertAlmostEqual(both, 2 * first, delta=.025)
        wrap = scan.angular_coverage([view(179), view(-179)], resolution_deg=1)["solid_angle_sr"]
        self.assertLess(wrap, 1.12 * first)
        rejected = scan.angular_coverage([view(0, False)])["solid_angle_sr"]
        self.assertEqual(rejected, 0)

    def test_exact_scan_fits_alongside_fifteen_existing_actions_and_returns_to_stand(self):
        from export_bank import pack
        bank = json.loads((HERE / "evidence/all-motion-v19/spider-qualified-15.json").read_text())
        candidate = scan.program(self.robot)
        bank["mapping_sweep"] = candidate
        blob = pack(bank)
        self.assertTrue(blob.startswith(b"MB01"))
        self.assertEqual(len(bank), 16)
        self.assertLessEqual(sum(len(p["frames"]) for p in bank.values()), 512)
        sampled = sample_program(candidate, repeat=False)
        self.assertEqual(sampled["final_state"], "idle")
        self.assertEqual(sampled["targets_deg"][-1], STAND.astype(int).tolist())
        self.assertEqual(len(candidate["waypoints"]), 9)

    def test_invalid_mount_is_rejected_before_physics(self):
        scene = dict(id="mount-fixture", friction=.68, contact_ms=6)
        with self.assertRaisesRegex(ValueError, "rigid transform"):
            scan.evaluate(self.robot, scene, scan.program(self.robot),
                          body_from_optical=np.diag([1, 1, -1]))

    def test_physics_trajectory_uses_body_rotation_and_offset_not_servo_angle(self):
        scene = dict(id="scan-fixture", friction=1.1, contact_ms=13, power=.85,
                     pile_mm=6, fiber_force_n=.8, fiber_stiffness_n_m=150)
        params = dict(hip_deg=20, fold_deg=22, support_deg=-20,
                      transition_ms=600, hold_ms=600)
        result = scan.evaluate(self.robot, scene, scan.program(self.robot, params),
                               sensor_position_body_m=(.046, 0, .032))
        self.assertTrue(result["passed"], result["checks"])
        self.assertTrue(all(n > 0 for n in result["waypoint_capture_counts"]))
        for frame in result["sensor_frames"]:
            rot = np.asarray(frame["R_world_body"])
            self.assertTrue(np.allclose(frame["optical_axis_world"], rot[:, 0]))
            self.assertTrue(np.allclose(frame["sensor_position_m"],
                                        np.asarray(frame["body_position_m"]) + rot @ [.046, 0, .032]))
            if frame["capture_ready"]:
                self.assertTrue(all(frame["contacts"]))
                self.assertGreaterEqual(frame["stable_interval_ms"], 200 - 1e-6)
        self.assertGreater(result["accepted_azimuth_span_deg"], 10)
        self.assertLess(result["accepted_azimuth_span_deg"], 2 * params["hip_deg"])

    def test_repeated_scan_preserves_one_physical_body_between_cycles(self):
        scene = dict(id="scan-repeat-fixture", friction=1.4, contact_ms=20, power=.5,
                     pile_mm=10, fiber_force_n=1.4, fiber_stiffness_n_m=180, payload_g=45)
        reset = scan.Body.reset
        with patch.object(scan.Body, "reset", autospec=True,
                          side_effect=lambda body, record=False: reset(body, record)) as observed:
            result = scan.evaluate(self.robot, scene, scan.program(self.robot), cycles=2)
        self.assertEqual(observed.call_count, 1)
        self.assertEqual(result["physical_resets"], 1)
        self.assertEqual(len(result["cycle_endings"]), 2)
        self.assertEqual(len(result["waypoint_capture_counts"]), 18)
        self.assertTrue(result["passed"], result["checks"])
        self.assertEqual([r["time_s"] for r in result["cycle_endings"]], [9.1, 18.2])


if __name__ == "__main__":
    unittest.main()
