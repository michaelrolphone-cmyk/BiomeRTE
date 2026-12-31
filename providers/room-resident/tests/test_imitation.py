import unittest
from world import World
import effects
import imitation
import motor
import observation


def closeup(w,count='25 likes',source='one'):
    c=observation.Collector(w)
    for i in range(20):
        h=.02+.15*(1-abs(i/10-1))
        face=dict(outer=[[.26,.2],[.5,.13],[.74,.2],[.5,.3]],inner=[[.35,.16],[.5,.16+h]],
                  eyeL=[[.1,.4],[.25,.46]],eyeR=[[.65,.4],[.8,.45]])
        hands={'R':{'VNHLKWRI':[0.,0.],'VNHLKIMCP':[0.,.2],'VNHLKIPIP':[.1,.3],'VNHLKIDIP':[.15,.45],'VNHLKITIP':[.12,.55]}}
        c.put(i*.19,(source,['#brushdance',count]),dict(face=face,angles=[.12,-.23,.11],hands=hands,labels=['braid','shirt'],regions=[[.21,.8,.3,.1]]))
    c.close()


class Imitation(unittest.TestCase):
    def setUp(self):
        self.w=World(':memory:',now=0,silk=True)
        self.addCleanup(self.w.db.close)

    def test_closeup(self):
        w=self.w
        closeup(w)
        self.assertIsNone(w.s['activity'])
        skill=w.s['motorSkills']['dance brushdance_expression']
        low=imitation.infer(skill,0,imitation.ZERO)
        high=imitation.infer(skill,.5,imitation.ZERO)
        self.assertGreater(high['jawOpen'],low['jawOpen']+.3)
        self.assertIn('IndexR.1',high)
        self.assertEqual(skill['runs'],0)
        self.assertNotIn('visualNotes',w.snapshot(5))
        self.assertIn('cue braid',w.observe(5)['visualReferences'][0]['cues'])
        self.assertEqual(w.observe(5)['visualReferences'][0]['latest']['salient0'],['left','high'])
        prior=imitation.priority(skill)
        closeup(w,'2.3M likes','two')
        updated=w.s['motorSkills']['dance brushdance_expression']
        self.assertGreater(imitation.priority(updated),prior)
        self.assertEqual(updated['observed']['views'],2)
        self.assertIsNone(imitation.popularity(['@example 2026 #dance','10:30']))
        self.assertLess(imitation.popularity(['14 likes']),imitation.popularity(['Likes: 2.4M']))
        self.assertNotIn('grid',str(w.s))

    def test_learning_from_feedback(self):
        closeup(self.w)
        skill=self.w.s['motorSkills']['dance brushdance_expression']
        m=dict(sensors=imitation.ZERO)
        before=imitation.infer(skill,.5,imitation.ZERO)
        for i in range(30):
            values=imitation.infer(skill,i/29,imitation.ZERO)
            values['jawOpen']-=.12
            imitation.feedback(m,skill,values,i/29,1)
        imitation.refine(m,skill)
        self.assertGreater(imitation.infer(skill,.5,imitation.ZERO)['jawOpen'],before['jawOpen'])

    def test_physical_transfer(self):
        w=self.w
        w.style(dict(action='apply',target='berry'),1)
        a=w.s['activity']
        part=next(p['motion'] for p in a['phases'] if p['motion']['action']=='apply')
        g=part['grasp']
        self.assertTrue(g['passed'])
        self.assertEqual(effects.layers(g,0),w.s['makeupLayers'])
        self.assertGreater(effects.layers(g,1)['lips']['amount'],.1)
        w.tick(1+a['duration']+.2)
        self.assertEqual(w.s['actionEffects']['brush lips']['trials'],1)
        self.assertGreater(w.s['actionEffects']['brush lips']['last'],0)
        s=World(':memory:',now=0,silk=True)
        self.addCleanup(s.db.close)
        for row in g['samples']:row[16]=0
        goal=dict(makeupLayers=g['paint']['requested'])
        effects.brush(s.s,g,goal,.989,0,120)
        self.assertEqual(goal['makeupLayers'],s.s['makeupLayers'])
        effects.finish(s,a,1,'interrupted')
        self.assertFalse(s.s.get('actionEffects'))

    def test_no_mislabeled_posture(self):
        closeup(self.w)
        self.assertEqual(list(motor.observed(self.w.s)),['brushdance_expression'])
