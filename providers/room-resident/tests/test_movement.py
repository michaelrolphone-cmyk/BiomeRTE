import json
import unittest
from copy import deepcopy

import movement
import performance


class MovementTests(unittest.TestCase):
    def test_scores_use_fitted_controls_and_release_cleanly(self):
        self.assertEqual(set(movement.POSES), set(movement.YOGA + movement.GYMNASTICS))
        catalogue = deepcopy(movement.POSES)
        for routine in list(movement.ROUTINES.values()) + [[key] for key in movement.POSES]:
            duration, track = movement.plan([movement.POSES[k] for k in routine])
            self.assertGreater(duration, len(routine))
            self.assertEqual(track[0], {'at': 0})
            self.assertEqual(track[-1], {'at': 1})
            self.assertEqual(json.loads(json.dumps(track, allow_nan=False)), track)
            self.assertTrue(all(a['at'] < b['at'] for a, b in zip(track, track[1:])))
            for node in track[1:-1]:
                self.assertEqual(node['joints'], performance.plan_pose({'joints': node['joints']}))
        self.assertEqual(catalogue, movement.POSES)

    def test_holds_change_without_stretching_jumps(self):
        frames = [movement.POSES['tuck'], movement.POSES['tree']]
        for seconds in (1, 20, 60):
            duration, track = movement.plan(frames, seconds)
            if seconds >= 20:
                self.assertEqual(duration, seconds)
            apex = next(i for i, v in enumerate(track) if 'jump' in v)
            span = track[apex + 1]['at'] - track[apex - 1]['at']
            self.assertAlmostEqual(span*duration, .54, places=6)

    def test_transfer_weight_to_palms_before_inverting(self):
        _, track = movement.plan([movement.POSES['handstand']])
        pivot = next(i for i, v in enumerate(track) if v.get('hands'))
        self.assertLess(track[pivot]['pitch'], 90)
        self.assertEqual(track[pivot-1]['joints'], track[pivot]['joints'])
        self.assertEqual(track[pivot+1]['pitch'], 180)
        self.assertEqual(track[pivot+1]['hands'], 1)

    def test_no_unchecked_tracks_from_memory(self):
        for frames in ([], [None], [movement.POSES['tree']]*9,
                       [{'joints': {'ShinR': [150]}}],
                       [{'joints': {'Head': [0, 0, 0]}, 'support': 'hands'}]):
            with self.assertRaises(ValueError):
                movement.plan(frames)
