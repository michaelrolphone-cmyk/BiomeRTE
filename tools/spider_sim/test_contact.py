"""Independent controls for carpet release, force bounds, and measured motion.

The supported-joint fixture deliberately clamps the body and resists one hip
to isolate a stalled actuator. It is a negative control, not a gait benchmark.
"""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from clearance import CarpetContact, FootClearance
from experiment import load_inputs
from exported_qualification import evaluate_exported_program
from maneuvers import Body, Flight
from playback import STAND, forward_program, sample_program


class ContactEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.robot, _ = load_inputs()

    def body(self, **overrides):
        scene = dict(id="contact-control", friction=1.1, contact_ms=13)
        scene.update(overrides)
        return Body(self.robot, scene).reset()

    @staticmethod
    def good_swings(score):
        for _ in range(2):
            for i in range(15):
                score.observe([20], [i], [15], [False], .01, hip_goal_deg=[i])
            for _ in range(10):
                score.observe([0], [14], [0], [True], .01, hip_goal_deg=[14])

    def test_late_unfinished_drag_is_not_hidden_by_prior_success(self):
        score = FootClearance(["FR"], {"pile_mm": 6})
        self.good_swings(score)
        self.assertTrue(score.result()["passed"])
        for i in range(20):
            score.observe([20], [i * 2], [0], [True], .01, hip_goal_deg=[i * 2])
        result = score.result()
        self.assertFalse(result["passed"])
        tail = result["legs"][0]["swings"][-1]
        self.assertTrue(tail["partial"])
        self.assertIsNone(tail["exclusion"])
        self.assertGreater(tail["low_clearance_motion_fraction"], .99)

    def test_return_drag_closes_and_rejects_a_previously_good_partial_swing(self):
        # A detector fixture, not simulated physical success: two ordinary
        # swings finish, then the final foot meets the pile during return.
        stand = list(STAND)
        lower = stand.copy()
        lower[1] += 20
        lift = stand.copy()
        lift[0] = 90
        advance = lift.copy()
        advance[1] += 20
        program = {"frames": [lower + [100], stand + [100],
                              lift + [200], advance + [200]], "loop": 0}
        playback = sample_program(program, cycles=3, tick_ms=10)
        walking_only = FootClearance(["FR"], {"pile_mm": 6})
        complete = FootClearance(["FR"], {"pile_mm": 6})
        for gpio, state in zip(playback["targets_deg"][:-1], playback["states"][:-1]):
            knee = gpio[0] - 70
            clear = state == "walking" and knee > 2
            observation = ([knee], [gpio[1] - 90], [15 if clear else 0], [not clear], .01)
            complete.observe(*observation, hip_goal_deg=observation[1])
            if state == "walking":
                walking_only.observe(*observation, hip_goal_deg=observation[1])
        self.assertFalse(walking_only.result()["passed"])
        before = walking_only.result()["legs"][0]["swings"][-1]
        self.assertTrue(before["partial"])
        self.assertFalse(before["passed"])  # An unobserved replant cannot qualify.
        self.assertGreaterEqual(before["clear_ms"], 100)
        result = complete.result()
        self.assertFalse(result["passed"])
        last = result["legs"][0]["swings"][-1]
        self.assertFalse(last["partial"])
        self.assertGreaterEqual(last["achieved_advance_deg"], 8)
        self.assertGreater(last["low_clearance_motion_fraction"], .38)

    def test_intertick_contact_resets_sustained_clearance(self):
        # A one-millisecond contact at 51 ms lies between 10 ms servo samples.
        # The fine observer must reject the apparent 120 ms clearance plateau.
        results = {}
        for interval_ms in (1, 10):
            score = FootClearance(["FR"], {})
            for _ in range(2):
                for t in range(interval_ms, 121, interval_ms):
                    touching = t == 51
                    score.observe([20], [t * .2], [0 if touching else 15],
                                  [touching], interval_ms / 1000, hip_goal_deg=[t * .2])
                for _ in range(100 // interval_ms):
                    score.observe([0], [24], [0], [True], interval_ms / 1000,
                                  hip_goal_deg=[24])
            results[interval_ms] = score.result()
        self.assertTrue(results[10]["passed"])
        self.assertFalse(results[1]["passed"])
        self.assertEqual(results[1]["legs"][0]["swings"][0]["clear_ms"], 69)

    def test_body_measures_feet_between_servo_updates(self):
        for substeps in (10, 20):
            with self.subTest(integration_ms=20 / substeps):
                body = Body(self.robot, dict(id="sampling", friction=1.1, contact_ms=13, bias_deg=3),
                            substeps).reset()
                with patch.object(body.feet, "observe", wraps=body.feet.observe) as observe:
                    body.tick(body.stand, dt=.01)
                self.assertEqual(observe.call_count, substeps // 2)
                self.assertTrue(all(abs(call.args[-1] - .02 / substeps) < 1e-12
                                    for call in observe.call_args_list))
                for call in observe.call_args_list:
                    np.testing.assert_array_equal(call.kwargs["hip_goal_deg"],
                                                  body.stand[::2] + body.bias[::2])
                self.assertEqual(body.result()["foot_clearance"]["measurement_interval_ms"],
                                 20 / substeps)

    def test_frozen_training_fixture_closes_swings_at_both_integrations(self):
        # Frozen first clearance-search winner (v2 profile) and one training
        # case: a positive integration fixture, not a claim of holdout success.
        params = dict(duty=.8243, front_ratio=.979351, lift_deg=55.751255,
                      lift_share=.359391, lower_share=.212775, period_s=2.4,
                      rear_phase=.218914, stance_deg=-3.454361, stride_deg=44.,
                      sweep_deg=6., weight_shift_deg=10.841747)
        suite = {
            "terrains": {"deep": dict(friction=1.4, contact_ms=20, pile_mm=10,
                                      fiber_force_n=1.2, fiber_stiffness_n_m=180)},
            "holdout": [dict(id="frozen-training-case", terrain="deep", payload_g=40,
                             power=.72, link_scale=.96)],
        }
        evidence = evaluate_exported_program(
            self.robot, suite, "forward", forward_program(self.robot, params, frame_ms=40))
        self.assertTrue(evidence["passed"])
        for row in evidence["cases"] + evidence["fine_cases"]:
            self.assertFalse(row["failed"])
            self.assertGreater(row["x_mm"], 150)
            feet = row["foot_clearance"]
            self.assertEqual(feet["measurement_interval_ms"], row["integration_ms"])
            self.assertTrue(feet["passed"])
            for leg in feet["legs"]:
                self.assertFalse(leg["unfinished_swing"])
                self.assertGreaterEqual(leg["completed_swings"], 3)
                for swing in leg["swings"]:
                    self.assertGreaterEqual(swing["clear_ms"], 100)
                    self.assertGreaterEqual(swing["achieved_advance_deg"], 8)
                    self.assertLessEqual(swing["low_clearance_motion_fraction"], .25)

    def test_finite_export_holds_final_pose_without_inventing_a_stand(self):
        bodies = []

        class RecordedBody(Body):
            def reset(self, *args, **kwargs):
                bodies.append(self)
                return super().reset(*args, **kwargs)

            def tick(self, q, *args, **kwargs):
                self.last_target = np.asarray(q).copy()
                return super().tick(q, *args, **kwargs)

        # This is deliberately not a jump: its final hip target differs from
        # stand. The finite-action evaluator must preserve that real endpoint.
        pose = list(STAND)
        pose[self.robot["legs"][0]["channels"][0]] += 5
        program = {"frames": [list(STAND) + [20], pose + [100]], "loop": 0}
        suite = {"terrains": {"flat": dict(friction=1.1, contact_ms=13)},
                 "holdout": [dict(id="finite-hold", terrain="flat")]}
        with patch("exported_qualification.Body", RecordedBody):
            evidence = evaluate_exported_program(self.robot, suite, "jump", program)
        self.assertFalse(evidence["passed"])
        self.assertEqual(len(bodies), 2)
        for body in bodies:
            self.assertFalse(body.failed)
            expected = body.stand.copy()
            expected[0] += 5
            np.testing.assert_array_equal(body.last_target, expected)

    def test_vibration_does_not_count_as_net_advance(self):
        score = FootClearance(["FR"], {})
        for _ in range(2):
            for i in range(40):
                score.observe([30], [2 if i % 2 else -2], [20], [False], .02,
                              hip_goal_deg=[2 if i % 2 else -2])
            for _ in range(5):
                score.observe([0], [2], [0], [True], .02, hip_goal_deg=[2])
        result = score.result()
        self.assertFalse(result["passed"])
        for swing in result["legs"][0]["swings"]:
            self.assertGreater(swing["hip_motion_deg"], 100)
            self.assertLess(swing["achieved_advance_deg"], 8)

    def test_combined_fiber_force_is_bounded_and_damping_dissipates(self):
        body = self.body(pile_mm=6, fiber_force_n=1.2)
        contact = CarpetContact(body)
        contact.toes = contact.toes[:1]
        origin = body.d.geom_xpos[contact.toes[0], :2].copy()
        # Force on a free base's first two coordinates is the applied XY force.
        for displacement, velocity in (
            ([1, 0], [-10, 0]), ([1, 1], [-10, -10]),
            ([-1, 1], [10, 10]), ([0, 1], [10, 0]),
        ):
            with self.subTest(displacement=displacement, velocity=velocity):
                contact.anchors = [origin + displacement]
                body.d.qvel[:] = 0
                body.d.qvel[:2] = velocity
                body.d.qfrc_applied[:] = 0
                contact.apply(body.model, body.d)
                force = body.d.qfrc_applied[:2]
                self.assertLessEqual(np.linalg.norm(force), 1.2 + 1e-12)
        contact.anchors = [origin.copy()]
        body.d.qvel[:] = 0
        body.d.qvel[:2] = [3, -4]
        body.d.qfrc_applied[:] = 0
        contact.apply(body.model, body.d)
        self.assertLess(np.dot(body.d.qfrc_applied[:2], body.d.qvel[:2]), 0)

    def test_vertical_release_clears_anchor_and_force(self):
        body = self.body(pile_mm=6, fiber_force_n=1.2)
        contact = CarpetContact(body)
        contact.apply(body.model, body.d)
        self.assertTrue(all(anchor is not None for anchor in contact.anchors))
        body.d.qpos[2] += .030
        mj.mj_forward(body.model, body.d)
        body.d.qfrc_applied[:] = 0
        contact.apply(body.model, body.d)
        self.assertTrue(all(anchor is None for anchor in contact.anchors))
        self.assertEqual(contact.releases, [1, 1, 1, 1])
        np.testing.assert_array_equal(body.d.qfrc_applied, 0)

    def test_stationary_contact_neither_drives_body_nor_counts_as_walking(self):
        for pile in (0, 6):
            with self.subTest(pile=pile):
                body = self.body(pile_mm=pile)
                for _ in range(100):
                    body.tick(body.stand)
                result = body.result()
                self.assertLess(np.hypot(result["x_mm"], result["y_mm"]), 1.0)
                self.assertFalse(result["failed"])
                self.assertFalse(result["foot_clearance"]["passed"])
                self.assertEqual([leg["completed_swings"] for leg in result["foot_clearance"]["legs"]],
                                 [0, 0, 0, 0])

    def test_knee_clears_but_loaded_hip_cannot_claim_commanded_advance(self):
        body = self.body(pile_mm=6)
        # An explicitly supported bench fixture lets the knee rise without
        # chassis tipping. A strong passive spring resists FR hip rotation.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "supported.xml"
            mj.mj_saveLastXML(str(path), body.model)
            root = ET.parse(path).getroot()
            equality = ET.SubElement(root, "equality")
            ET.SubElement(equality, "weld", body1="base", solref=".01 1")
            body.model = mj.MjModel.from_xml_string(ET.tostring(root, encoding="unicode"))
        body.model.jnt_stiffness[body.model.joint("FR0").id] = 5
        body.reset()
        for _ in range(2):
            for i in range(70):
                command = body.stand.copy()
                command[1] = 45
                command[0] = min(i, 50) * .5  # 25 degrees requested.
                body.tick(command)
            for _ in range(30):
                body.tick(body.stand)
        front = body.result()["foot_clearance"]["legs"][0]
        self.assertFalse(body.failed)
        # The welded bench leaves the toes above the floor even in stand.
        # Its two requested swings demonstrate real hip stall, but neither
        # physically replants and therefore neither is a completed swing.
        self.assertEqual(len(front["swings"]), 2)
        self.assertEqual(front["completed_swings"], 0)
        self.assertFalse(front["passed"])
        for swing in front["swings"]:
            self.assertGreater(swing["peak_mm"], 30)
            self.assertGreater(swing["clear_ms"], 1000)
            self.assertLess(swing["achieved_advance_deg"], 3)

    def test_plane_air_gap_below_pile_is_not_carpet_flight(self):
        observed = {}
        for pile in (0, 14):
            body = self.body(pile_mm=pile)
            flight = Flight(body)
            # Pose fixture for the detector: physically above the plane, but
            # still inside 14 mm pile. This is not a commanded or trained jump.
            body.d.qpos[2] += .010
            mj.mj_forward(body.model, body.d)
            plane_gap = np.min(body.d.geom_xpos[body.toes, 2]
                               - body.model.geom_size[body.toes, 0])
            self.assertGreater(plane_gap, .002)
            self.assertEqual(body.d.ncon, 0)
            for _ in range(30):
                flight.observe(body)
            observed[pile] = flight.longest
        self.assertGreater(observed[0], .020)
        self.assertEqual(observed[14], 0)


if __name__ == "__main__":
    unittest.main()
