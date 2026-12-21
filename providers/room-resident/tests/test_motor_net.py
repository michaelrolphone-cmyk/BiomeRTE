import json
import math
import tempfile
import unittest
from pathlib import Path

import motor
import motor_net as net
from world import World


def example(p, noise=0):
    return [math.sin(p),0.,0.,math.cos(p)]*17+[noise,.84,.01]


def rows():
    return [[n/48,[0.]*8,example(n/48),1.] for n in range(49)]


class Inference(unittest.TestCase):
    def test_generalizes_between_observations_and_uses_feedback(self):
        samples=rows()
        for j,(_,sensors,target,_) in enumerate(samples):
            sensors[0]=(-1)**j
            target[-3]=sensors[0]*.03
        model=net.fit(samples,None,False)
        p=.3549
        a,b=[net.predict(model,p,[v]+[0.]*7) for v in (-1.,1.)]
        self.assertLess(net.rotation_error(a,example(p)),.05)
        self.assertGreater(b[-3]-a[-3],.015)
        self.assertNotIn('rows',model)

    def test_no_reward_for_freezing_or_missing_half_the_motion(self):
        ref=net.fit(rows(),None,False)
        frozen=net.train([[p,s,example(0),q] for p,s,y,q in rows()])
        self.assertFalse(net.faithful(frozen,ref,False))
        self.assertIsNone(net.fit(rows()[:30],None,False))

    def test_bootstrap_is_bound_to_rig_and_keeps_practice(self):
        w=World(':memory:',now=0,silk=True)
        self.addCleanup(w.db.close)
        path=Path(self.enterContext(tempfile.TemporaryDirectory()))/'seed.json'
        path.write_text(json.dumps(dict(rig='one',skills={'dance Steps':dict(
            net=net.fit(rows(),None,False),cost=.1)})))
        motor.enroll(w,path,'other')
        self.assertNotIn('dance Steps',w.s.get('motorSkills',{}))
        motor.enroll(w,path,'one')
        book=w.s['motorSkills']
        self.assertEqual(book['dance Steps']['runs'],0)
        book['dance Steps']['version']=3
        motor.enroll(w,path,'one')
        self.assertEqual(book['dance Steps']['version'],3)
        w.style(dict(action='dance',target='Dance'),1)
        m=w.s['activity']['motor']
        self.assertFalse(motor.command(w.s,w.s['activity'],1.1+m['offset'])[1]['inferred'])

    def test_visual_evidence_changes_loss_and_learning(self):
        def practice(frame):
            w=World(':memory:',now=0,silk=True)
            self.addCleanup(w.db.close)
            w.style(dict(action='dance',target='Dance'),1)
            a=w.s['activity']
            m=a['motor']
            for n in range(49):
                p=n/49
                now=1+m['offset']+.0001+p*m['seconds']
                data=dict(phase=p,bin=int(p*24),pose=example(p),serial=n,drift=[.01,0])
                if n%3==0:
                    data['visual']=frame
                self.assertTrue(motor.report(w,data,now))
            w.tick(30)
            return w.s['lastPractice'],w.s['motorSkills']['dance Dance']['nets']['body']
        clear,a=practice([0,1])
        noisy,b=practice([.8,1])
        self.assertEqual(noisy['visual'],17)
        self.assertGreater(noisy['score'],clear['score'])
        self.assertNotEqual(a['weights'],b['weights'])

    def test_worse_attempt_keeps_known_policy(self):
        w=World(':memory:',now=0,silk=True)
        self.addCleanup(w.db.close)
        w.style(dict(action='dance',target='Steps'),1)
        a=w.s['activity']
        m=a['motor']
        m.update(rows=dict(enumerate(rows())),seen=dict.fromkeys(range(24)),costs=[.01])
        motor.finish(w.s,a,None)
        skill=w.s['motorSkills'][m['name']]
        original=skill['nets']['body']['weights']
        m.update(costs=[1.])
        motor.finish(w.s,a,None)
        self.assertEqual(original,skill['nets']['body']['weights'])
        self.assertEqual(w.s['lastPractice']['status'],'regression')
