"""Preset inventory, live dressing routes and persistence for the expanded closet."""
import tempfile
import unittest
from pathlib import Path

import comfort
import grasp
import motor
import performance
import room_paths
from world import World, motion


class ClosetTests(unittest.TestCase):
    def test_catalog_preserves_originals_and_registers_wearable_hangers(self):
        original = ['Pink', 'Blush', 'Berry', 'Stripe', 'Ivory', 'Swim', 'Sport', 'Short', 'Studio']
        self.assertEqual(performance.OUTFITS[:9], original)
        self.assertEqual(len(performance.OUTFITS), 29)
        self.assertEqual(len(set(performance.WARDROBE.values())), 29)
        state = dict(x=.22, z=.54, yaw=.34, objects={})
        hangers = set(grasp.supported(state, 'closet'))
        for key, look in performance.LOOKS.items():
            with self.subTest(key=key):
                item = 'outfit_' + key.lower()
                self.assertIn(item, hangers)
                self.assertEqual(grasp.OBJECTS[item]['outfit'], key)
                stance = room_paths.approach(state, item)
                self.assertTrue(grasp.reachable(state, item, stance))
                self.assertTrue(room_paths.route(state, stance))
                self.assertEqual(performance.wardrobe_description(key), look['label'])
                if key in performance.SEPARATE_LOOKS:
                    self.assertEqual(performance.custom_outfit(key,key),key)
                    self.assertEqual(performance.outfit_items(key),(key,key))
                else:
                    with self.assertRaises(ValueError):performance.custom_outfit(key,key)

    def test_change_and_assist_agree_on_worn_item_and_hanger(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'room.sqlite'
            w = World(db, 0, silk=True)
            self.addCleanup(w.db.close)
            for key, look in performance.LOOKS.items():
                with self.subTest(key=key):
                    old = w.s['outfit']
                    self.assertIn(key, w.choices(1)['change'])
                    plan = motion(w.s, dict(action='change', target=key), 1)
                    self.assertEqual(plan['endState']['outfit'], key)
                    self.assertTrue(plan['motor']['routes'])
                    self.assertEqual(w.s['outfit'], old)
                    w.style(dict(action='assist_outfit', target=key), 1)
                    view = w.snapshot(1)
                    self.assertEqual(view['outfit'], key)
                    self.assertEqual(view['wardrobeItems']['label'], look['label'])
                    self.assertNotIn(key, view['available']['change'])
                    self.assertNotIn('outfit_' + key.lower(), view['objectNames'])
                    self.assertIn('outfit_' + old.lower(), view['objectNames'])
                    regions = comfort.regions(key)
                    self.assertEqual('waist' in regions, look['top'] != 'Swim')
                    self.assertEqual('left_cuff' in regions, look['top'] == 'Blush')
                    self.assertEqual('left_trouser_cuff' in regions,
                                     look['bottom'] in ('Pink', 'Ivory', 'Berry', 'Stripe'))
            selected = w.s['outfit']
            w.db.close()
            for silk, expected in ((True, selected), (False, 'rose'), (True, selected)):
                w = World(db, 2, silk=silk)
                try:
                    self.assertEqual(w.s['outfit'], expected)
                finally:
                    w.db.close()

    def test_unitards_travel_as_one_piece_in_both_directions(self):
        suits = [key for key, look in performance.LOOKS.items() if look['cut'] == 'gymnastics']
        self.assertTrue(suits)
        for key in suits:
            for other in ('Pink', 'Custom~Blush~Short'):
                for source, target in ((other, key), (key, other)):
                    with self.subTest(source=source, target=target):
                        state = dict(silk=True, outfit=source)
                        change = dict(action='change', target=target, duration=6)
                        action = dict(target=target, phases=[dict(motion=change)])
                        motor.plan(state, action)
                        model = action['motor']
                        incoming = target == key
                        self.assertEqual([layer for layer, adding in model['routes'] if adding == incoming], ['lower'])
                        model['step'] = model['routes'].index(('lower', incoming)) * motor.STEPS
                        _, command = motor.command(state, action, 0)
                        self.assertTrue(command['onePiece'])
                        self.assertEqual(command['point'], 40 if incoming else 0)

    def test_individual_styled_garments_keep_identity_and_native_adjustments(self):
        with tempfile.TemporaryDirectory() as folder:
            w=World(Path(folder)/"room.sqlite",0,silk=True)
            self.addCleanup(w.db.close)
            items=performance.wardrobe_items("HarborTankJeans")
            self.assertEqual(items["top"],"HarborTankJeans")
            self.assertEqual(items["bottom"],"HarborTankJeans")
            self.assertEqual(items["tops"]["HarborTankJeans"],"Marine striped tank")
            self.assertEqual(items["bottoms"]["LagoonCropSkirt"],"Navy pleated skirt")
            self.assertNotIn("EclipseGymLeotard",items["tops"])
            self.assertNotIn("EclipseGymLeotard",items["bottoms"])
            w.style({"action":"assist_items","top":"OatmealSweaterJeans","bottom":"LagoonCropSkirt"},1)
            key="Custom~OatmealSweaterJeans~LagoonCropSkirt"
            self.assertEqual(w.s["outfit"],key)
            self.assertIn("left_cuff",performance.adjustments(key))
            self.assertNotIn("left_trouser_cuff",performance.adjustments(key))
            self.assertEqual(performance.wardrobe_items(key)["bottom"],"LagoonCropSkirt")
            w.db.close()
            w=World(Path(folder)/"room.sqlite",2,silk=True);self.addCleanup(w.db.close)
            self.assertEqual(w.s["outfit"],key)
            self.assertEqual(performance.custom_outfit("SprintTrackSet","StudioMintAthleticSet"),"Custom~SprintTrackSet~StudioMintAthleticSet")
