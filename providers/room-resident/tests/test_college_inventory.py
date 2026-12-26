"""Native inventory, physical layout, and frozen capture registration."""
import math,tempfile,time,unittest
from pathlib import Path
import camera_roll,grasp,room_paths,world

class CollegeInventory(unittest.TestCase):
    def test_all_new_objects_have_physical_clearance_and_reachable_contact(self):
        state=dict(x=.22,z=.54,yaw=.34,objects={},graspSkills={})
        catalog={k:v for k,v in grasp.OBJECTS.items() if v.get('inventoryVersion')=='college-v1'}
        self.assertEqual(set(catalog),{'hairbrush','study_desk','desk_chair','laptop','study_textbook','notebook','pen','headphones','charger','mug','postcard_frame','backpack','laundry_hamper','bedside_table','water_bottle','toiletry_pouch','comb','hair_tie','hair_clip','lotion','bath_towel'})
        for key,o in catalog.items():
            with self.subTest(key=key):
                current=grasp.pose(state,key)
                self.assertEqual(grasp.destination(state,key,current),current)
                if 'support' in o:self.assertIn(key,grasp.supported(state,o['support']))
                stance=room_paths.approach(state,key)
                self.assertTrue(grasp.reachable(state,key,stance))
                self.assertTrue(room_paths.route(state,stance))
        self.assertFalse(room_paths.free(state,*[catalog['study_desk']['center'][i] for i in (0,2)]))
        self.assertFalse(room_paths.free(state,*[catalog['desk_chair']['center'][i] for i in (0,2)]))
        x,z,yaw=room_paths.clear_practice_spot(state,(.18,1.61,0))
        self.assertTrue(room_paths.free(state,x,z))
        self.assertNotEqual((x,z),(.18,1.61))

    def test_large_movable_uses_actual_clear_floor_not_narrow_default_region(self):
        for key in ('mattress','quilt','study_desk','desk_chair'):
            with self.subTest(key=key):
                state=dict(x=.22,z=.54,yaw=.34,objects={},graspSkills={})
                state['x'],state['z'],state['yaw']=room_paths.approach(state,key)
                src=grasp.pose(state,key)
                dest=grasp.destination(state,key)
                self.assertGreater(math.dist(src[:3],dest[:3]),.05)
                path=[] if grasp.heavy(key) else [step[:4] for step in room_paths.walk(state,room_paths.approach(state,key,dest))]
                g=grasp.plan(state,key,dest,path=path,free=room_paths.free)['grasp']
                self.assertTrue(g['passed'],g['reason'])
                self.assertTrue(grasp.finish(state,g))
                self.assertLess(math.dist(grasp.pose(state,key)[:3],dest[:3]),.003)

    def test_capture_layout_version_and_observed_tool_are_frozen(self):
        with tempfile.TemporaryDirectory() as directory:
            w=world.World(Path(directory)/'room.db',now=time.time(),portrait=True,silk=True)
            try:
                self.assertEqual(world.sample(w.s,time.time())['roomInventoryVersion'],'college-v1')
                self.assertIn('roomInventoryVersion',camera_roll.FIELDS)
                self.assertIn('toolContact',camera_roll.FIELDS)
            finally:w.db.close()
