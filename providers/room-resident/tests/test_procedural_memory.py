"""Integration checks. Observations and renderer replies here are numerical fixtures."""
from copy import deepcopy
import json
import tempfile
import unittest
from pathlib import Path

import appearance
import brain
import procedural_memory as memory
import resident_interface
import sensenova_manual
from test_imitation import closeup
from test_motion_practice import packet
from test_observation import observe
from world import World, motion


class Procedural(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'room.db'
        self.w=World(self.path,now=0,silk=True,motion_rig='fixture')
        self.addCleanup(self.w.db.close)
        observe(self.w)
        closeup(self.w)
        self.body='dance moon_jump_routine'
        self.detail='dance brushdance_expression'

    def test_context_lookup_alias_and_selection_beyond_page(self):
        w=self.w
        book=w.s['motorSkills']
        with w.db:
            for i in range(25):
                book['dance aaa '+str(i)]=deepcopy(book[self.body])
            w.persist()
        prior=book.catalog.head(self.body)
        memory.name(w,dict(skill=self.body,label='Lateral orbit 🌒'),'thought-x',14)
        self.assertEqual(book.catalog.head(self.body),prior)
        self.assertEqual(book.aliases(self.body)[0]['author'],'resident')
        self.assertIsNone(w.s['activity'])
        self.assertNotIn(self.body,w.choices(21)['learned_motion'])
        snap=dict(available=w.choices(21),telemetry={})
        sensenova_manual.recall(w,snap,'lateral orbit')
        self.assertIn(self.body,snap['available']['learned_motion'])
        self.assertEqual(snap['telemetry']['proceduralMemory']['matches'][0]['skill'],self.body)
        context=brain.resident_learning_context(w,w.observe(21),'lateral orbit','deep')
        prompt=brain.resident_context(context)
        self.assertEqual(prompt['proceduralMemory']['matches'][0]['skill'],self.body)
        self.assertNotIn('weights',json.dumps(prompt['proceduralMemory']))
        self.assertIn('nameMotion',json.dumps(resident_interface.schema({'review_experience':[]},{})))
        page=w.query_context('motion:orbit')['record']
        self.assertEqual(page['matches'][0]['skill'],self.body)
        seen=[]
        ref='motion:'
        while ref:
            page=w.query_context(ref,page_budget=1100)['record']
            seen.extend(r['skill'] for r in page['matches'])
            ref=page['next']
            self.assertLessEqual(len(seen),len(book))
        self.assertEqual(set(seen),set(book))
        self.assertTrue(memory.offered(w.s,w.choices(21),dict(action='learned_motion',target=self.body)))
        self.assertFalse(memory.offered(w.s,{},dict(action='learned_motion',target=self.body)))
        self.assertTrue(appearance.receive(w,packet(w,22),22))
        w.begin(dict(action='learned_motion',target=self.body),22)
        self.assertEqual(w.s['activity']['learnedMotion']['skill'],self.body)

    def test_complementary_tracks_are_a_new_untried_identity(self):
        w=self.w
        request=dict(bodySkill=self.body,detailSkill=self.detail,label='New movement')
        result=memory.combine(w,request,'decision-1',12.)
        self.assertIsNone(w.s['activity'])
        key=result['skill']
        with self.assertRaises(ValueError):memory.combine(w,request,'decision-2',12.)
        w.db.close()
        w=World(self.path,now=18.,silk=True,motion_rig='fixture')
        self.addCleanup(w.db.close)
        book=w.s['motorSkills']
        model=book[key]
        self.assertEqual(model['nets']['body'],book[self.body]['nets']['body'])
        self.assertEqual(model['detail'],book[self.detail]['detail'])
        self.assertEqual(model['runs'],0)
        self.assertEqual(model['composition']['parents'],result['parents'])
        self.assertFalse(w.s['activity'])
        with self.assertRaisesRegex(ValueError,'measured'):w.begin(dict(action='learned_motion',target=key),20.)
        self.assertIsNone(w.s['activity'])
        self.assertTrue(appearance.receive(w,packet(w,22),22))
        w.begin(dict(action='learned_motion',target=key),22.)
        plan=w.s['activity']['learnedMotion']
        self.assertTrue(plan['body'])
        self.assertIn('jawOpen',plan['face'])
        self.assertIn('IndexR',plan['joints'])
        self.assertNotIn('motor',w.s['activity'])
        self.assertNotIn('phases',w.s['activity'])

    def test_enrolled_legacy_alias_requires_native_measurement_and_compatible_rig(self):
        w=self.w
        d=dict(action='dance',target=self.body[6:])
        a=motion(w.s,d,20.)
        self.assertTrue(a['learnedMotion']['visual'])
        with self.assertRaisesRegex(ValueError,'measured'):w.style(d,20.)
        self.assertIsNone(w.s['activity'])
        self.assertEqual(w.s['motorSkills'][self.body]['runs'],0)
        w.s['motionRig']='other'
        with self.assertRaisesRegex(ValueError,'rig'):motion(w.s,d,23.)
