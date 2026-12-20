"""Room receipts must reflect the physical result of each gesture."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import camera_roll
import grasp
import room_paths
from world import World, places


class PracticeWorld(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'room.sqlite'
        self.t=10.
        self.open()

    def open(self):
        self.w=World(self.path,self.t,silk=True)
        self.addCleanup(self.w.db.close)

    def start(self, action, target, **args):
        return self.w.style(dict(action=action,target=target,**args),self.t)['actionId']

    def finish(self):
        a=self.w.s['activity']
        self.t+=a['duration']+.01
        self.w.tick(self.t)
        self.assertIsNone(self.w.s['activity'])
        self.assertEqual(self.w.s['lastOutcome']['id'],a['id'])
        return self.w.s['lastOutcome']['ok']

    def test_object_contacts_remain_continuous_through_pause_and_reopen(self):
        uid=self.start('move_object','lipstick',destination='bed')
        step=self.w.s['activity']['phases'][-1]['motion']
        self.t=step['start']+.5*step['duration']
        self.w.pause(True,self.t)
        here=self.w.snapshot(self.t)
        self.assertTrue(here['grip']['contact'])
        self.assertEqual(here['actionId'],uid)
        self.assertNotIn('graspSkills',here)
        self.assertFalse(self.w.s['graspSkills'])
        self.w.db.close()
        self.t+=120
        self.open()
        self.assertEqual(self.w.snapshot(self.t)['objects'],here['objects'])
        self.w.pause(False,self.t)
        self.assertTrue(self.finish())
        learned=self.w.s['graspSkills']['lipstick']
        self.assertGreater(learned['attempts'],0)
        frame=self.w.snapshot(self.t)
        recipe=camera_roll.exposure(frame,dict(action='photo'),None,[])
        self.assertNotIn('graspSkills',recipe['state'])
        self.assertNotIn('repertoire',recipe['state'])
        self.w.db.close()
        self.open()
        self.assertEqual(self.w.observe(self.t)['graspSkills']['lipstick'],learned)
        self.start('move_object','lipstick',destination='vanity')
        self.assertTrue(self.finish())
        self.assertEqual(self.w.s['graspSkills']['lipstick']['successes'],2)
        self.assertNotEqual(self.w.s['objects'],recipe['state']['objects'])
        self.assertEqual(frame['objects'],recipe['state']['objects'])

    def test_failed_pick_cannot_enable_phone_or_paint_face(self):
        self.w.s.update(x=.12,z=-1.54,yaw=math.pi)
        with patch.dict(grasp.OBJECTS['phone'],friction=0):
            self.w.begin(dict(action='pick_up'),self.t)
            self.assertFalse(self.finish())
            self.assertFalse(self.w.s['phoneHeld'])
            self.assertEqual(self.w.s['graspSkills']['phone']['successes'],0)
        with patch.dict(grasp.OBJECTS['brush'],friction=0):
            self.start('apply','berry')
            a=self.w.s['activity']
            middle=self.w.snapshot(self.t+a['duration']*.65)
            self.assertNotIn('makeupLayersTarget',middle)
            self.assertNotEqual(middle['action'],'apply')
            self.assertFalse(self.finish())
            self.assertEqual(self.w.s['makeup'],'none')

    def test_moved_phone_and_makeup_tool_are_approached_where_left(self):
        self.start('move_object','phone',destination='floor')
        self.assertTrue(self.finish())
        where=self.w.s['objects']['phone']
        self.w.begin(dict(action='pick_up'),self.t)
        self.assertTrue(self.finish())
        self.assertTrue(self.w.s['phoneHeld'])
        self.start('move_object','brush',destination='bed')
        self.assertTrue(self.finish())
        self.start('apply','coral')
        self.assertTrue(self.finish())
        self.assertTrue(self.w.s['phoneHeld'])
        self.assertEqual(self.w.s['makeup'],'coral')
        self.assertLess(math.dist(where[:3],self.w.s['objects']['phone'][:3]),.002)

    def test_occupied_mat_redirects_practice_and_supports_follow_furniture(self):
        self.start('move_object','vanity')
        self.assertTrue(self.finish())
        self.assertAlmostEqual(places(self.w.s)['vanity'][1],-1.34,places=3)
        self.start('apply','berry')
        self.assertTrue(self.finish())
        self.start('move_object','quilt')
        self.assertTrue(self.finish())
        x,z,_=places(self.w.s)['rug']
        self.assertTrue(room_paths.free(self.w.s,x,z))
        self.start('practice','chair')
        self.assertTrue(self.finish())
        self.assertAlmostEqual(self.w.s['x'],x,places=3)
        self.assertAlmostEqual(self.w.s['z'],z,places=3)

    def test_move_clothing_then_change_and_recover_phone(self):
        self.w.s['phoneHeld']=True
        self.assertNotIn('outfit_pink', self.w.choices(self.t)['move_object'])
        self.start('move_object','outfit_blush',destination='bed')
        self.assertTrue(self.finish())
        self.start('change','Blush')
        steps=[p['motion'] for p in self.w.s['activity']['phases']]
        self.assertIn('move_object',[a['action'] for a in steps])
        self.assertTrue(self.finish())
        self.assertTrue(self.w.s['phoneHeld'])
        self.assertEqual(self.w.s['outfit'],'Blush')
        self.assertNotIn('outfit_blush',self.w.choices(self.t)['move_object'])
