"""A replant dwell must protect support without rewriting historical gaits."""

import hashlib
import json
import unittest

import numpy as np

from experiment import HERE, load_inputs
from gaits import LOCOMOTION_BOUNDS, PLANT, STAND, locomotion_targets, settled_support_shift
from maneuvers import Body, trial
from playback import compress_program, maneuver_program


class SupportDwellTests(unittest.TestCase):
    YAW = np.array([-45., -135., 45., 135.])
    OFFSETS = np.array([0., .75, .25, .5])
    # Frozen paired controller diagnostic. These parameters establish a foot
    # clearance improvement, not complete speed/alignment qualification.
    PARAMS = dict(stride_deg=44., lift_deg=56., period_s=4.4, duty=.86,
                  rear_phase=.25, sweep_deg=3., front_ratio=1., stance_deg=0.,
                  lift_share=.38, lower_share=.30, weight_shift_deg=27.,
                  side_bias=0., support_dwell=.03)

    @classmethod
    def setUpClass(cls):
        cls.robot, _ = load_inputs()

    def shift(self, phase, duty=.86, dwell=.03):
        phi = (np.asarray(phase)[:, None] + self.OFFSETS) % 1
        return settled_support_shift(phi, duty, 27., self.YAW, dwell)

    def test_one_support_direction_is_held_across_lift_lowering_and_wrap(self):
        radial = np.column_stack((np.cos(np.deg2rad(self.YAW)),
                                  np.sin(np.deg2rad(self.YAW))))
        tangent = np.column_stack((-radial[:, 1], radial[:, 0]))
        # Sample both sides of phase zero: lowering must not hand support to
        # the next foot before the declared planted-knee dwell has elapsed.
        local_phase = np.array([.830001, .86, .93, .999999, 0., .015, .029999])
        for leg in range(4):
            with self.subTest(leg=leg):
                phase = (local_phase - self.OFFSETS[leg]) % 1
                actual = self.shift(phase)
                expected = np.tile(27. * radial[leg] @ tangent.T, (len(phase), 1))
                np.testing.assert_allclose(actual, expected, atol=1e-11)
                # The free leg's own hip receives no changing support offset.
                np.testing.assert_allclose(actual[:, leg], 0., atol=1e-11)

    def test_transfer_is_periodic_continuous_and_has_flat_hold_boundaries(self):
        phase = np.linspace(0., 1., 1001)
        np.testing.assert_allclose(self.shift(phase), self.shift(phase + 1.), atol=1e-10)
        self.assertLessEqual(float(np.max(np.abs(self.shift(phase)))), 27. + 1e-10)
        epsilon = 1e-7
        for leg in range(4):
            for boundary in (.83, .03):
                with self.subTest(leg=leg, boundary=boundary):
                    center = (boundary - self.OFFSETS[leg]) % 1
                    actual = self.shift(np.array([center - epsilon, center, center + epsilon]))
                    # A direct switch between support legs produces a finite
                    # jump; a linear blend produces a nonzero endpoint slope.
                    self.assertLess(float(np.max(np.abs(np.diff(actual, axis=0)))), 1e-8)
                    self.assertLess(float(np.max(np.abs(actual[2] - actual[0])))
                                    / (2 * epsilon), .01)

    def test_overlapping_holds_are_rejected_instead_of_choosing_a_leg(self):
        for duty, dwell in ((.76, .03), (.81, .03), (.86, .06)):
            with self.subTest(duty=duty, dwell=dwell):
                with self.assertRaisesRegex(ValueError, "four-foot transfer interval"):
                    self.shift(np.array([0., .1]), duty=duty, dwell=dwell)
        # A nonuniform rear phase can invalidate a schedule that was feasible
        # with evenly spaced legs. Check the shortest circular spacing too.
        phi = (np.array([0., .1])[:, None] + [0., .71, .25, .46]) % 1
        with self.assertRaisesRegex(ValueError, "four-foot transfer interval"):
            settled_support_shift(phi, .86, 27., self.YAW, .04)

    def test_historical_twelve_parameter_waves_keep_their_exact_gpio_bytes(self):
        # Recorded from 1e84d118c2b7807f49f39993025c8e5071567d99,
        # before support_dwell existed, including startup and three cycles.
        params = dict(duty=.870321, front_ratio=1.12131, lift_deg=51.523928,
                      lift_share=.352374, lower_share=.212214, period_s=4.220222,
                      rear_phase=.212502, side_bias=.139423, stance_deg=-4.,
                      stride_deg=45.563705, sweep_deg=3.039275, weight_shift_deg=26.205415)
        expected = {
            "forward": "82786f8cab67d275dc9f9ec646e62b3f75009b34e9a56be91131ea39f2aed8b9",
            "back": "4c159c8482ea5c1a0926ef91aa5fa501ac4ca230c22c963a79de4c9e7f6ed509",
            "left": "bd09f2719507472a25cb020b93123fd09128f126a591086cab0268adbb9ce0d8",
            "right": "1769da8478647af777c5b174b939f3f2484f0e1b39871f7e27913ddda99412a1",
            "cw": "afa3a1e83b44b024b1461c06429e25e2e731d12e273036545557a3ef8529d8b2",
            "ccw": "cc3e452d6aad16634fb75bada9c0bdfc6493da8daae8a9628f21f9e8949d786b",
        }
        for direction, digest in expected.items():
            with self.subTest(direction=direction):
                wave = locomotion_targets(self.robot, direction, params, 700)
                self.assertEqual(hashlib.sha256(wave.astype("<i2").tobytes()).hexdigest(), digest)

    def test_same_physical_model_clears_feet_with_dwell_but_drags_without_it(self):
        suite = json.loads((HERE / "profiles/carpet_v3.json").read_text())
        case = next(row for row in suite["train"] if row["id"] == "known-v2-low-output")
        scene = {"qualification": suite.get("qualification", {}),
                 **suite["terrains"][case["terrain"]], **case}
        old_params = {key: value for key, value in self.PARAMS.items() if key != "support_dwell"}
        programs = {
            label: compress_program(maneuver_program(self.robot, "forward", params),
                                    max_error_deg=1., repeat=True)
            for label, params in (("original", old_params), ("settled", self.PARAMS))
        }
        for substeps in (10, 20):
            with self.subTest(integration_ms=20 / substeps):
                body = Body(self.robot, scene, substeps)
                model = body.model
                mass = model.body_mass.copy()
                torque = model.actuator_forcerange.copy()
                original = trial(body, "forward", old_params, program_override=programs["original"])
                settled = trial(body, "forward", self.PARAMS, program_override=programs["settled"])
                self.assertIs(body.model, model)
                np.testing.assert_array_equal(model.body_mass, mass)
                np.testing.assert_array_equal(model.actuator_forcerange, torque)
                self.assertFalse(original["foot_clearance"]["passed"])
                self.assertGreater(original["tilt_deg"], 15.)
                self.assertFalse(settled["failed"])
                self.assertTrue(settled["foot_clearance"]["passed"])
                self.assertLess(settled["tilt_deg"], 8.)
                for leg in settled["foot_clearance"]["legs"]:
                    self.assertGreaterEqual(leg["completed_swings"], 4)
                    self.assertTrue(all(swing["passed"] for swing in leg["swings"]))
                # Full speed and directional acceptance remains the export
                # gate's responsibility; foot release alone is insufficient.

    def test_planted_knee_is_applied_before_intro_without_changing_peak_or_hips(self):
        params = {key: value[2] for key, value in LOCOMOTION_BOUNDS.items()}
        historical = {key: value for key, value in params.items() if key != "plant_knee_deg"}
        for direction in ("forward", "back", "left", "right", "cw", "ccw"):
            with self.subTest(direction=direction):
                old = locomotion_targets(self.robot, direction, historical, 700)
                neutral = locomotion_targets(self.robot, direction, {**params, "plant_knee_deg": 0}, 700)
                new = locomotion_targets(self.robot, direction, params, 700)
                np.testing.assert_array_equal(neutral, old)
                np.testing.assert_array_equal(new[0], STAND)
                for leg in self.robot["legs"]:
                    hip, knee = leg["channels"]
                    np.testing.assert_array_equal(new[:, hip], old[:, hip])
                    physical = (new[12:, knee] - PLANT[knee]) * leg["lift_sign"]
                    self.assertEqual(float(np.min(physical)), -5.)
                    self.assertEqual(float(np.max(physical)), 56.)
        with self.assertRaisesRegex(ValueError, "outside search space"):
            locomotion_targets(self.robot, "forward", {**params, "plant_knee_deg": -13}, 700)


if __name__ == "__main__":
    unittest.main()
