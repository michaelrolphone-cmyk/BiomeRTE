import copy
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import grasp,room_paths
from world import World, PLACES, places

class OwnerCharacterLocation(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.w=World(Path(tmp.name)/'room.sqlite',100,portrait=True,silk=True)
        self.addCleanup(self.w.db.close)
        self.w.s['paused']=True
        self.w.s['pauseTime']=100

    def test_relocates_only_character_to_clear_floor_after_furniture_moves(self):
        s=self.w.s
        # A moved desk blocks the ordinary rug stance and contains the resident.
        center=grasp.OBJECTS['vanity']['center']
        s['objects']['vanity']=[PLACES['rug'][0],center[1],PLACES['rug'][1],0.]
        s.update(x=PLACES['rug'][0],z=PLACES['rug'][1],phoneHeld=True)
        self.assertFalse(room_paths.free(s,s['x'],s['z']))
        expected=places(s)['rug']
        self.assertNotEqual(expected[:2],(s['x'],s['z']))
        self.assertTrue(room_paths.free(s,*expected[:2]))
        fields=('objects','ringLight','phoneHeld','outfit','hair','makeup','makeupLayers','residentMind')
        before={k:copy.deepcopy(s.get(k)) for k in fields}
        result=self.w.style({'action':'reset_character_location'},101)
        self.assertTrue(result['ok'])
        self.assertEqual((s['x'],s['z']),expected[:2])
        self.assertEqual(s['posture'],'standing')
        self.assertTrue(s['paused'])
        self.assertTrue(room_paths.free(s,s['x'],s['z']))
        self.assertEqual(grasp.platform(s,s['x'],s['z']),0.)
        self.assertEqual(before,{k:s.get(k) for k in fields})
        self.assertIsNone(s['activity'])
        self.assertEqual(result['position']['x'],s['x'])

    def test_unavailable_floor_leaves_pose_unchanged(self):
        s=self.w.s
        before=[s[k] for k in ('x','z','yaw','posture','roomRevision')]
        with patch('room_paths.free',return_value=False):
            with self.assertRaisesRegex(ValueError,'No unobstructed floor'):
                self.w.style({'action':'reset_character_location'},101)
        self.assertEqual(before,[s[k] for k in ('x','z','yaw','posture','roomRevision')])

if __name__=='__main__':
    unittest.main()
