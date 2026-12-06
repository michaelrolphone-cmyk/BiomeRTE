import json
import math
import unittest

from stationary_zone_consensus import MAX_SAMPLES, update_zone_evidence


class StationaryZoneConsensusTests(unittest.TestCase):
    def test_stable_doorway_background_table_edge_and_small_obstacle(self):
        state = {}
        # Adjacent rays see different real surfaces on either side of a doorway.
        for tick, (near, far) in enumerate(((.21, 2.00), (.20, 2.02), (.21, 1.99))):
            samples = {6: near, 7: far, 9: .18} if tick == 0 else {6: near, 7: far}
            state, ranges = update_zone_evidence(state, tick, samples)
        self.assertEqual(ranges["7"]["status"], "consistent")
        self.assertEqual(ranges["7"]["axial_z_m"], 2.00)
        self.assertEqual(ranges["6"]["axial_z_m"], .21)
        self.assertEqual(ranges["9"]["status"], "single")
        self.assertEqual(ranges["9"]["axial_z_m"], .18)
        self.assertNotIn("8", ranges)

    def test_a_finite_doorway_separates_stable_background_from_mixed_edge(self):
        # A partition is at Z=.8 m with an opening at X=[-.09,.13] m.
        # A back wall is at Z=2.3 m. Sample each zone's full horizontal
        # footprint for four exposures as its strongest contributor varies.
        slope = math.tan(math.radians(22.5)) / 4
        state = {}
        for tick, aperture in enumerate((-.42, .42, -.42, .42)):
            depths = {}
            for column in range(8):
                lateral = .8 * (column - 3.5 + aperture) * slope
                depths[24 + column] = 2.3 if -.09 <= lateral <= .13 else .8
            state, result = update_zone_evidence(state, tick, depths)
        self.assertEqual(result["27"]["axial_z_m"], 2.3)
        self.assertEqual(result["28"]["axial_z_m"], 2.3)
        self.assertEqual(result["25"]["axial_z_m"], .8)
        self.assertEqual(result["30"]["axial_z_m"], .8)
        for mixed in ("26", "29"):
            self.assertEqual(result[mixed]["reason"], "competing_repeats")
            self.assertIsNone(result[mixed]["axial_z_m"])

    def test_disagreement_has_no_invented_center_and_counts_alternatives(self):
        for sequence in ((.40, 2.10, .39, 2.12), (2.10, .40, 2.12, .39)):
            state = {}
            for tick, depth in enumerate(sequence):
                state, values = update_zone_evidence(state, tick, {"4": depth})
                value = values["4"]
                if tick == 1:
                    self.assertEqual((value["status"], value["reason"]), ("ambiguous", "inconsistent_captures"))
                if tick == 2:
                    self.assertEqual(value["support_count"], 2)
                    self.assertEqual(value["alternate_support_count"], 1)
                    self.assertIn(value["axial_z_m"], [sequence[0], sequence[2]])
            self.assertEqual((value["status"], value["reason"]), ("ambiguous", "competing_repeats"))
            self.assertIsNone(value["axial_z_m"])
            self.assertIsNone(value["measurement_tick_us"])

    def test_deduplication_bounded_history_and_dominant_far_range(self):
        state, _ = update_zone_evidence({}, 100, {12: .23})
        baseline = json.loads(json.dumps(state))
        for tick in (100, 99):
            same, val = update_zone_evidence(state, tick, {12: 2.2})
            self.assertEqual(same, baseline)
            self.assertEqual(val["12"]["sample_count"], 1)
        for tick in range(101, 120):
            state, vals = update_zone_evidence(state, tick, {12: 2.2})
        self.assertEqual(baseline["zones"]["12"], [[100, .23]])
        self.assertEqual(len(state["zones"]["12"]), MAX_SAMPLES)
        self.assertEqual(vals["12"]["axial_z_m"], 2.2)
        self.assertEqual(vals["12"]["measurement_tick_us"], 119)
        self.assertEqual(update_zone_evidence(json.loads(json.dumps(state)), 120, {})[1], vals)

    def test_gradual_chain_of_ranges_has_no_majority_cluster(self):
        state = {}
        for tick, depth in enumerate((.4, .485, .59, .72, .87)):
            state, values = update_zone_evidence(state, tick, {0: depth})
        self.assertIsNone(values["0"]["axial_z_m"])

    def test_invalid_observation_is_atomic(self):
        source = {}
        for invalid in ({99: .50}, {0: float("nan")}, {2: False}, {-1: .3}):
            with self.assertRaises(ValueError):
                update_zone_evidence(source, 1, invalid)
        self.assertEqual(source, {})
