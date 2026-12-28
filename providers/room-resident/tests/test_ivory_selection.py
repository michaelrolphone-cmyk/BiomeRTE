import tempfile,unittest
from pathlib import Path
from copy import deepcopy
from world import World
import camera_roll
class IvorySelection(unittest.TestCase):
 def test_opt_in_reversible_and_preserves_other_state(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'room.sqlite';w=World(p,100.,silk=True)
   w.s['outfit']='Custom~Ivory~CloudSweaterShorts'
   w.s['wardrobeFitScales']={'topAxes':{'Ivory':{'length':.5}},'bodyAnchoring':True}
   fit=deepcopy(w.s['wardrobeFitScales']);pose=tuple(w.s[k] for k in ('x','z','yaw','posture'))
   self.assertTrue(w.style({'action':'outfit_pattern','enabled':True},100.)['ok'])
   self.assertEqual(w.snapshot(100.)['outfitPatternVersion'],'ivory-cloud/1')
   self.assertEqual(w.s['wardrobeFitScales'],fit)
   self.assertEqual(tuple(w.s[k] for k in ('x','z','yaw','posture')),pose)
   self.assertIn('outfitPatternVersion',camera_roll.FIELDS)
   w.db.close();w=World(p,100.,silk=True)
   self.assertEqual(w.s['outfitPatternVersion'],'ivory-cloud/1')
   self.assertTrue(w.style({'action':'outfit_pattern','enabled':False},100.)['ok'])
   self.assertNotIn('outfitPatternVersion',w.s)
   self.assertEqual(w.s['wardrobeFitScales'],fit)
   self.assertEqual(tuple(w.s[k] for k in ('x','z','yaw','posture')),pose)
   w.db.close()
