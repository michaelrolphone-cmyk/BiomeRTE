"""Model-facing contract for the Portrait pose editor and recorded clips."""
import json
import unittest

from performance import AXES, DANCES, JOINT_SCHEMA, OUTFITS, POSES, WARDROBE, plan_pose


class PerformanceTest(unittest.TestCase):
    def test_asset_names_and_timing(self):
        self.assertEqual(OUTFITS, ['Pink', 'Blush', 'Berry', 'Stripe', 'Ivory', 'Swim',
                                   'Sport', 'Short', 'Studio'])
        self.assertEqual(list(WARDROBE), OUTFITS)
        self.assertEqual({k: v * 30 for k, v in DANCES.items()}, {'Dance': 300, 'Steps': 240})

    def test_all_editor_axes_and_both_sides(self):
        self.assertEqual(len(AXES), 27)
        self.assertEqual(sum(map(len, AXES.values())), 81)
        self.assertEqual(set(AXES), set(JOINT_SCHEMA['properties']))
        self.assertFalse(JOINT_SCHEMA['additionalProperties'])
        for group, axes in AXES.items():
            if group.endswith('L'):
                self.assertEqual(AXES[group[:-1]+'R'], axes)
            field = JOINT_SCHEMA['properties'][group]
            self.assertEqual(field['minItems'], len(axes))
            self.assertEqual(field['maxItems'], len(axes))
            for i, (label, lo, hi) in enumerate(axes):
                for value in (lo, 0, 0.5, hi, lo - 0.1, hi + 0.1):
                    with self.subTest(group=group, axis=label, value=value):
                        values = [0] * len(axes)
                        values[i] = value
                        pose = dict(target='custom', joints={group: values})
                        if lo <= value <= hi:
                            self.assertEqual(plan_pose(pose), pose['joints'])
                        else:
                            with self.assertRaises(ValueError):
                                plan_pose(pose)

    def test_compose_full_body_and_fingers(self):
        angles = {name: [hi if j % 2 else lo for j, (_, lo, hi) in enumerate(axes)]
                  for name, axes in AXES.items()}
        result = plan_pose(dict(target='custom', joints=angles))
        self.assertEqual(json.loads(json.dumps(result)), angles)
        self.assertEqual(result['ThumbL'], [-40, 42])
        self.assertEqual(result['IndexR'], [-45, 78, -46, 14])
        self.assertEqual(result['ThighR'], [-69, 65, -48])
        self.assertEqual(result['Pelvis'], [-38, 180, -30])
        self.assertEqual(result['UpperArmR'], [-75, 130, -80])
        result['ShinL'][0] = 0
        self.assertEqual(angles['ShinL'], [-92])

    def test_overrides_leave_presets_unchanged(self):
        self.assertIn('custom', POSES)
        for name in POSES:
            if name == 'custom':
                continue
            original = plan_pose(dict(target=name))
            self.assertTrue(original)
            edits = {'Head': [2, 3, 4], 'MiddleL': [12, 15, 3, 0]}
            altered = plan_pose(dict(target=name, joints=edits))
            self.assertEqual(altered, {**original, **edits})
            altered['Head'][0] = 20
            self.assertEqual(edits['Head'][0], 2)
            for values in altered.values():
                values.clear()
            self.assertEqual(plan_pose(dict(target=name)), original)

    def test_invalid_pose_rejected_as_a_unit(self):
        for bad in (None, {}, {'target':'wrong'}, {'target':'wave','joints':[]},
                    {'joints':{}}, {'joints':{'HandR':[0, 0]}}, {'joints':{'ShinR':[0, 0]}},
                    {'joints':{'Head':[0, 0, 0], 'FingerR':[0, 1, 2]}},
                    {'joints':{'Head':'123'}}, {'joints':{'thumbL':[0, 0]}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan_pose(bad)
        for value in (True, False, None, '34', float('inf'), float('-inf'), float('nan')):
            with self.subTest(value=value), self.assertRaises(ValueError):
                plan_pose(dict(target='wave', joints={'Head':[value,0,0]}))
