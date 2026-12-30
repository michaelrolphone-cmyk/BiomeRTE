import json
import unittest

from server import physical_lod_policy


class PhysicalLODConfig(unittest.TestCase):
    def test_policy_overrides_only_requested_fields(self):
        self.assertEqual(physical_lod_policy({}), {'mode':'interactive','spacingM':.12,'skinSpacingM':.035,'passes':3,'skinLOD':True})
        self.assertEqual(physical_lod_policy({'ROOM_PHYSICAL_LOD':'{}'}),physical_lod_policy({}))
        for mode in ('adaptive', 'full', 'legacy'):
            policy = dict(mode=mode, spacingM=.018)
            result = physical_lod_policy(dict(ROOM_PHYSICAL_LOD=json.dumps(policy),
                                              ROOM_PHYSICAL_SKIN_LOD='0'))
            self.assertEqual(result, dict(policy, skinLOD=False))

    def test_malformed_override_preserves_original_path(self):
        for value in ('{', '[]', '{"spacingM":0}', '{"spacingM":true}',
                      '{"spacingM":1e310}', '{"passes":0}', '{"skinSpacingM":false}', '{"mode":"skip"}', '{"unrelated":"private"}'):
            result = physical_lod_policy(dict(ROOM_PHYSICAL_LOD=value))
            self.assertEqual(result['mode'], 'legacy')
            self.assertIn('configurationError', result)
            self.assertNotIn('private', json.dumps(result))
