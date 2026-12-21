import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import grasp
import room_paths
from world import World, PLACES

RESET = {'action': 'reset_item_locations'}


class ItemLocations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'room.sqlite'
        self.w = self.open(0)

    def open(self, now):
        w = World(self.path, now, silk=True)
        self.addCleanup(w.db.close)
        return w

    def test_layout_persists_without_resetting_the_resident(self):
        w = self.w
        home = deepcopy(w.s['ringLight'])
        w.s['objects'] = {'bed':[0,.4,1,1], 'brush':[1,.8,0,2], 'phone':[1,.5,1,0]}
        w.s['ringLight'].update(x=1, mounted=True, on=True, kelvin=3500, brightness=45)
        w.s['graspSkills']['brush'] = {'trials':4}
        w.s['intent'] = 'Continue practice'
        w.pause(True, 1)
        saved = deepcopy(w.s)
        w.frame_seen = 1
        result = w.style(RESET, 2)
        self.assertIsNone(w.frame_seen)
        self.assertNotEqual(result['roomRevision'], saved['roomRevision'])
        w.db.close()
        restored = self.open(3).s
        self.assertEqual(restored['objects'], {})
        self.assertEqual(restored['ringLight'], dict(home,on=True,kelvin=3500,brightness=45))
        for key in ('bed','brush','phone'):
            self.assertEqual(grasp.pose(restored,key), [*grasp.OBJECTS[key]['center'],0])
        for key in ('graspSkills','room','intent','outfit','paused','readThrough'):
            self.assertEqual(restored[key],saved[key])

    def test_paused_move_cannot_restore_stale_positions(self):
        w = self.w
        move = w.style(dict(action='move_object',target='brush',destination='bench'),0)
        w.pause(True,.1)
        w.style(RESET,1)
        self.assertIsNone(w.s['activity'])
        self.assertEqual(w.s['lastOutcome'],dict(id=move['actionId'],action='move_object',ok=False))
        w.pause(False,2)
        w.tick(100)
        self.assertEqual(w.s['objects'],{})

    def test_clear_of_restored_furniture(self):
        w = self.w
        w.s.update(x=-2,z=-1,phoneHeld=True)
        w.style(RESET,1)
        self.assertFalse(w.s['phoneHeld'])
        self.assertTrue(room_paths.free(w.s,w.s['x'],w.s['z']))
        w.s.update(posture='sitting', x=1)
        w.style(RESET,2)
        self.assertEqual((w.s['x'],w.s['z'],w.s['yaw']),PLACES['bed'])

    def test_capture_and_invalid_request_preserve_positions(self):
        w = self.w
        w.s['objects']['brush'] = [1,.8,0,2]
        w.s['activity'] = dict(action='video',id='test',start=0,duration=10)
        for request in (RESET, dict(RESET,target='bed')):
            with self.assertRaises(ValueError):
                w.style(request,1)
            self.assertIn('brush',w.s['objects'])
            self.assertEqual(w.s['activity']['id'],'test')

    def test_active_phone_input_is_not_cancelled(self):
        w = self.w
        action = dict(action='phone',id='pending',start=0,duration=10,issued=True)
        w.s.update(phoneHeld=True,activity=action,objects={'brush':[1,.8,0,2]})
        w.style(RESET,1)
        self.assertTrue(w.s['phoneHeld'])
        self.assertEqual(w.s['activity'],action)
        self.assertEqual(w.s['objects'],{})
