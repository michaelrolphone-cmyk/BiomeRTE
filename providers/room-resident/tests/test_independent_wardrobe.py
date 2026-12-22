import tempfile
from pathlib import Path
import unittest
import performance,motor
from world import World


class IndependentWardrobe(unittest.TestCase):
    def test_mix_remove_and_persist_without_replacing_presets(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'room.sqlite';w=World(p,10,portrait=True,silk=True,lip_rig=True)
            self.assertIn('Pink',w.snapshot(10)['wardrobe'])
            w.style(dict(action='assist_items',top='Ivory',bottom='Berry'),10)
            key='Custom~Ivory~Berry'
            self.assertEqual(w.s['outfit'],key)
            items=w.snapshot(10)['wardrobeItems']
            self.assertEqual((items['top'],items['bottom']),('Ivory','Berry'))
            self.assertIn('left_strap',performance.adjustments(key))
            self.assertIn('left_trouser_cuff',performance.adjustments(key))
            w.db.close()
            w=World(p,11,portrait=True,silk=True,lip_rig=True)
            self.assertEqual(w.s['outfit'],key)
            w.style(dict(action='assist_items',top='none',bottom='Pink'),11)
            self.assertNotIn('left_strap',w.snapshot(11)['adjustments'])
            self.assertIn('waist',w.snapshot(11)['adjustments'])
            w.style(dict(action='assist_items',top='Ivory',bottom='none'),11)
            self.assertNotIn('waist',w.snapshot(11)['adjustments'])
            w.style(dict(action='assist_items',top='none',bottom='none'),11)
            self.assertEqual(w.snapshot(11)['adjustments'],[])
            with self.assertRaises(ValueError):
                w.style(dict(action='assist_items',top='unavailable',bottom='Pink'),11)
            self.assertEqual(w.s['outfit'],'Custom~none~none')
            w.style(dict(action='assist_outfit',target='Blush'),11)
            self.assertEqual(w.s['outfit'],'Blush')
            w.db.close()

    def test_matching_preset_and_partial_dressing_routes(self):
        self.assertEqual(performance.custom_outfit('Pink','Short'),'Short')
        self.assertEqual(performance.custom_outfit('Ivory','Ivory'),'Ivory')
        s=dict(silk=True,outfit='Custom~none~Berry')
        a=dict(phases=[dict(motion=dict(action='change',target='Berry',duration=25))])
        motor.plan(s,a)
        self.assertEqual(a['motor']['routes'],[('upper',True)])
        s['outfit']='Custom~Pink~none'
        a=dict(phases=[dict(motion=dict(action='change',target='Pink',duration=25))])
        motor.plan(s,a)
        self.assertEqual(a['motor']['routes'],[('lower',True)])
        self.assertTrue(a['motor']['shared'])


if __name__=='__main__':unittest.main()
