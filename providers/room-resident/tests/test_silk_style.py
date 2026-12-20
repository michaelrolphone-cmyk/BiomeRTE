"""Silk appearance, physical routines and immutable shutter evidence."""
import io
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch

import brain
import camera_roll
import performance
import room_style
from world import World


class SilkStyle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/'room.sqlite'
        self.now = 10.
        self.w = self.open()

    def open(self, silk=True):
        w = World(self.path, self.now, portrait=True, silk=silk)
        self.addCleanup(w.db.close)
        return w

    def finish(self):
        self.now += self.w.s['activity']['duration'] + .01
        self.w.tick(self.now)
        self.assertIsNone(self.w.s['activity'])

    def test_model_change_is_reversible_and_old_rigs_hide_new_actions(self):
        self.w.db.close()
        legacy = self.open(False)
        self.assertNotIn('adjust', legacy.choices(self.now))
        self.assertNotIn('express', legacy.choices(self.now))
        self.assertRaises(ValueError, legacy.style, {'expression':'Joy'}, self.now)
        legacy.begin(dict(action='change',target='Berry'),self.now)
        step = next(p['motion'] for p in legacy.s['activity']['phases']
                    if p['motion']['action']=='change')
        self.assertEqual(step['duration'],6)
        legacy.db.close()
        self.w = self.open()
        self.finish()
        self.assertEqual(self.w.s['outfit'],'Berry')
        self.assertIn('express',self.w.choices(self.now))

    def test_dressing_and_cuff_motion_free_hands_and_recover_phone(self):
        w = self.w
        w.s.update(phoneHeld=True,posture='sitting')
        self.assertNotIn('left_cuff',w.choices(self.now)['adjust'])
        self.assertRaises(ValueError,w.style,dict(action='adjust',target='left_cuff'),self.now)
        for action, target, duration in (('change','Blush',12),('adjust','left_cuff',3.6),
                                         ('adjust','right_cuff',3.6)):
            uid=w.style(dict(action=action,target=target),self.now)['actionId']
            phases=w.s['activity']['phases']
            step=next(p for p in phases if p['motion']['action']==action)
            self.assertEqual(step['motion']['duration'],duration)
            self.assertFalse(step['before']['phoneHeld'])
            self.assertEqual(step['before']['posture'],'standing')
            frame=w.snapshot(step['motion']['start']+duration*.5)
            self.assertEqual((frame['action'],frame['target'],frame['actionId']),(action,target,uid))
            self.assertAlmostEqual(frame['progress'],.5)
            self.finish()
            self.assertTrue(w.s['phoneHeld'])
            self.assertFalse(w.s['closetOpen'])
            self.assertEqual(w.s['outfit'],'Blush')
            self.assertEqual(w.s['roomRevision'],uid)
        self.assertNotIn('waist', performance.adjustments('Swim'))
        self.assertIn('waist', performance.adjustments('Ivory'))

    def test_only_long_trousers_offer_a_crouching_cuff_pull(self):
        targets={'left_trouser_cuff','right_trouser_cuff','both_trouser_cuffs'}
        w=self.w
        for outfit in performance.OUTFITS:
            w.s.update(outfit=outfit,phoneHeld=True,posture='standing')
            long=outfit in ('Pink','Berry','Stripe','Ivory')
            self.assertEqual(targets.intersection(w.choices(self.now)['adjust']),
                             targets if long else set())
            for target in sorted(targets):
                choice=dict(action='adjust',target=target)
                if not long:
                    self.assertRaises(ValueError,w.style,choice,self.now)
                    continue
                w.begin(choice,self.now)
                step=next(p for p in w.s['activity']['phases'] if p['motion']['action']=='adjust')
                self.assertFalse(step['before']['phoneHeld'])
                self.assertEqual(step['motion']['target'],target)
                self.finish()
                self.assertTrue(w.s['phoneHeld'])
                self.assertEqual(w.s['outfit'],outfit)

    def test_partial_edits_paused_and_shutter_recipe_do_not_alias_live_values(self):
        w=self.w
        w.pause(True,self.now)
        self.assertRaisesRegex(ValueError,'Resume',w.style,dict(action='hair',target='HairLoose'),self.now)
        w.style(dict(expression='Joy',expressionStrength=.65,faceChannels=dict(gazeY=-.21),
                     makeupLayers=dict(lips=dict(color='#BE666A',amount=.57))),self.now)
        w.style(dict(faceChannels=dict(blinkL=.3),makeupLayers=dict(blush=dict(color='#FF9988'))),self.now)
        snap=w.snapshot(self.now)
        self.assertEqual(snap['faceChannels'],dict(blinkL=.3,gazeY=-.21))
        self.assertEqual(snap['makeupLayers']['blush']['amount'],.35)
        recipe=camera_roll.exposure(snap,dict(action='video',seconds=1,target='front'),'abc',[])
        self.assertNotIn('conversation',recipe['state'])
        snap['faceChannels'].clear()
        snap['makeupLayers']['lips']['color']='#ffffff'
        for source in (recipe['state'],w.s):
            self.assertEqual(source['faceChannels']['blinkL'],.3)
            self.assertEqual(source['makeupLayers']['lips'],dict(color='#be666a',amount=.57))
            self.assertTrue(source['silk'])
        w.db.close()
        self.w=w=self.open()
        self.assertTrue(w.s['paused'])
        self.assertEqual(w.s['expressionStrength'],.65)
        w.style(dict(expression='Rest',makeup='none'),self.now)
        self.assertEqual(w.s['faceChannels'],{})
        self.assertTrue(all(v['amount']==0 for v in w.s['makeupLayers'].values()))
        self.assertEqual(recipe['state']['expression'],'Joy')
        self.assertEqual(recipe['state']['makeupLayers']['lips']['amount'],.57)

    def test_look_validation_is_atomic(self):
        for bad in ({}, dict(target='Rest'), dict(expression='wrong'),dict(expressionStrength=True),
                    dict(faceChannels={'gazeX':-1.01}),dict(faceChannels={'smileR':-.01}),
                    dict(faceChannels={'blinkL':float('nan')}),dict(faceChannels={'gaze':1}),
                    dict(makeupLayers={'hair':{'amount':.5}}), dict(makeupLayers={'lips':{}}),
                    dict(makeupLayers={'liner':{'amount':1.1}}),
                    dict(expression='Joy',makeupLayers={'liner':{'color':'white'}}),
                    dict(action='phone',target='open'),dict(action='change',target='Blush',remember='bad')):
            before=deepcopy(self.w.s)
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.w.style(bad,self.now)
            self.assertEqual(self.w.s,before)

    def test_brush_persists_and_removal_clears_only_the_live_look(self):
        w=self.w
        marks=[dict(color='#FAbCdE',width=96,opacity=.75,points=[[0,1023],[7,34]]),
               dict(color='erase',width=1,opacity=1,points=[[7,34]])]
        w.style(dict(makeup='coral',makeupStrokes=marks),self.now)
        marks[0]['points'][0][0]=12
        snap=w.snapshot(self.now)
        self.assertEqual(snap['makeupStrokes'][0]['points'][0],[0,1023])
        self.assertEqual(snap['makeupStrokes'][0]['color'],'#fabcde')
        recipe=camera_roll.exposure(snap,dict(action='photo',target='front'),'abc',[])
        snap['makeupStrokes'].clear()
        w.db.close()
        self.w=w=self.open()
        saved=recipe['state']['makeupStrokes']
        self.assertEqual(w.s['makeupStrokes'],saved)
        self.assertNotIn('makeupStrokes',w.observe(self.now))
        w.style(dict(makeupStrokes=[]),self.now)
        self.assertEqual(w.s['makeup'],'coral')
        w.style(dict(makeup='none',makeupStrokes=saved),self.now)
        self.assertIn('remove',w.choices(self.now))
        w.style(dict(action='remove'),self.now)
        step=next(p['motion'] for p in w.s['activity']['phases'] if p['motion']['action']=='remove')
        self.assertEqual(w.snapshot(step['start']+1)['makeupStrokesTarget'],[])
        self.assertNotIn('makeupStrokesTarget',w.observe(step['start']+1))
        self.assertRaises(ValueError,w.style,dict(makeupStrokes=[]),self.now)
        self.finish()
        self.assertEqual(w.s['makeupStrokes'],[])
        self.assertEqual(len(saved),2)

    def test_brush_validates_every_coordinate_and_caps_the_entire_drawing(self):
        dot=dict(color='#112233',width=2,opacity=0,points=[[0,1]])
        limit=[dot]*63+[dict(dot,points=[[1,1]]*837)]
        self.w.style(dict(makeupStrokes=limit),self.now)
        invalid=[{}, None, [{}], [dict(dot,extra=0)], [dot]*65, [dot,dict(dot,points=[[1,1]]*900)]]
        invalid.extend([dict(dot,**edit)] for edit in (
                dict(width=True),dict(width=0),dict(width=97),dict(width=3.5),
                dict(color='white'),dict(opacity=float('nan')),dict(opacity=1.1),
                dict(points=[]),dict(points=[[0]]),dict(points=[[0,1,2]]),
                dict(points=[[1,1024]]),dict(points=[[-1,2]]),dict(points=[[1,False]])))
        for bad in invalid:
            with self.subTest(bad=str(bad)[:100]),self.assertRaises(ValueError):
                self.w.style(dict(expression='Joy',makeupStrokes=bad),self.now)
        self.assertEqual(self.w.s['makeupStrokes'],limit)
        self.assertEqual(self.w.s['expression'],'Rest')

    def test_custom_makeup_phases_persist_through_interrupted_routine(self):
        w=self.w
        w.s['phoneHeld']=True
        w.begin(dict(action='apply',target='custom',makeupLayers=dict(liner=dict(amount=.72))),self.now)
        phases=w.s['activity']['phases']
        step=next(p for p in phases if p['motion']['action']=='apply')
        during=w.snapshot(step['motion']['start']+1)
        self.assertFalse(during['phoneHeld'])
        self.assertEqual(during['makeupLayersTarget']['liner']['amount'],.72)
        self.assertEqual(during['makeupLayers']['liner']['amount'],0)
        self.assertRaises(ValueError,w.style,dict(makeup='berry'),self.now)
        self.assertRaises(ValueError,w.style,dict(action='change',target='Blush'),self.now)
        w.style(dict(expression='Laugh'),self.now)
        w.db.close()
        self.w=w=self.open()
        self.finish()
        self.assertTrue(w.s['phoneHeld'])
        self.assertEqual(w.s['makeupLayers']['liner']['amount'],.72)
        self.assertEqual(w.s['expression'],'Laugh')
        w.begin(dict(action='remove'),self.now)
        self.finish()
        self.assertEqual(w.s['makeup'],'none')

    def test_valid_timed_action_settles_old_wait_and_records_new_id(self):
        w=self.w
        wait=w.begin(dict(action='wait',seconds=120),self.now)
        cycle=Mock()
        self.assertRaises(ValueError,w.style,dict(action='adjust',target='invalid'),self.now,cycle=cycle)
        self.assertEqual(w.s['activity']['id'],wait)
        cycle.ready.assert_not_called()
        def ready(world):
            self.assertEqual(world.s['lastOutcome']['id'],wait)
            self.assertIsNone(world.s['activity'])
            return True
        cycle.ready.side_effect=ready
        uid=w.style(dict(action='express',target='Wink',expressionStrength=.75),self.now,cycle=cycle)['actionId']
        self.assertEqual(cycle.record.call_args.args[0]['id'],uid)
        self.assertEqual(w.snapshot(self.now)['expressionTarget'],'Wink')
        self.finish()
        self.assertEqual(w.s['expression'],'Wink')
        self.assertEqual(w.s['expressionStrength'],.75)

    def test_action_schema_exposes_all_silk_controls(self):
        observation=self.w.observe(self.now)
        cfg=brain.read_config(self.path.parent)
        reply=dict(choices=[dict(message=dict(content=json.dumps(dict(action='express',target='Joy',
                      intent='Use a light smile',text='',faceChannels={'smileR':.2}))))])
        with patch.object(brain,'SHARE',self.path.parent),patch.object(brain.LOCAL,'open',
                return_value=io.BytesIO(json.dumps(reply).encode())) as call:
            decision=brain.choose(cfg,observation)
        self.w.begin(decision,self.now)
        self.finish()
        self.assertEqual(self.w.s['faceChannels'],{'smileR':.2})
        body=json.loads(call.call_args.args[0].data)
        props=body['response_format']['json_schema']['schema']['properties']
        self.assertIn('adjust',props['action']['enum'])
        self.assertEqual(len(props['faceChannels']['properties']),42)
        self.assertEqual(set(props['makeupLayers']['properties']),set(room_style.PIGMENTS))
        self.assertIn('makeupLayers',body['messages'][0]['content'])
