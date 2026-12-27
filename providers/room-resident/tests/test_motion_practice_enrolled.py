"""Optional, isolated enrollment qualification. PORTRAIT_PACK is read-only.

Synthetic landmark observations enter the standard Collector. Test code
chooses each trial. A private SQLite database and real Node rig supply all
subsequent physical responses. No live resident, inference or network.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import unittest

import articulation
import motion_practice
import native_motion_evidence
import test_direct_articulation as driver
from test_imitation import closeup
from test_observation import observe
from world import World


def rms(errors):
    return math.sqrt(sum(x*x for x in errors)/len(errors)) if errors else None


def evaluate(skill,plan,rows):
    """Compare the same uncorrected visual prior against achieved geometry.

    Separate command/admission error and visual-estimate tracking. Only score
    seen axes. Proxy overlap is a geometric measurement, never grip proof.
    """
    angle=[];digit=[];face=[];constraint=0;tactile=0;overlap=0;minimum=[]
    applied=[];support=[];motion=[]
    for row in rows:
        reference=articulation._visual(skill,plan,row['progress'])
        target=reference.get('bodyPose')
        if target:
            actual=row['bodyPoseActual']
            for j,key in enumerate(articulation.BODY_BONES):
                if key in plan['bodyChannels']:
                    i=4*j
                    angle.append(math.degrees(math.hypot(*motion_practice.difference(actual[i:i+4],target[i:i+4]))))
        for k,values in reference['jointOffsets'].items():
            for j,v in enumerate(values):
                if f'{k}.{j}' not in skill['detail']['keys']:continue
                digit.append(row['nativeControls'][k][j]-v)
                applied.append(row['requested'][k][j]-row['applied'][k][j])
        for k,v in reference['faceChannels'].items():
            if k in row['face']:face.append(row['face'][k]-v)
        constraint+=bool(row['constraints'] or row.get('bodyPoseConstraints'))
        for h in row['tactile'].get('hands',{}).values():
            tactile+=h.get('measured') or 0
            overlap+=h.get('overlapCount') or 0
            if h.get('closest'):minimum.append(h['closest']['clearanceM'])
        if 'floorClearance' in row['support']:support.append(row['support']['floorClearance'])
        motion.append(row['positions']['HandR'])
    return dict(bodyDegreesRMSE=rms(angle),digitDegreesRMSE=rms(digit),faceWeightRMSE=rms(face),
                digitActuationRMSE=rms(applied),handTravelM=sum(math.dist(a,b) for a,b in zip(motion,motion[1:])),
                minFloorClearanceM=min(support,default=None),constrainedFrames=constraint,
                measuredProbes=tactile,proxyOverlaps=overlap,minProbeClearanceM=min(minimum,default=None))


@unittest.skipUnless(os.environ.get('PORTRAIT_PACK'),'requires an enrolled native rig')
class EnrolledPractice(unittest.TestCase):
    setUpClass=classmethod(driver.EnrolledMotion.setUpClass.__func__)
    tearDownClass=classmethod(driver.EnrolledMotion.tearDownClass.__func__)
    frame=driver.EnrolledMotion.frame
    accept=driver.EnrolledMotion.accept

    def trial(self,name,start):
        w=self.w
        _,_,initial=self.frame(start)
        self.accept(start,initial)
        book=w.s['motorSkills']
        prior=book[name]
        revision=book.catalog.head(name)
        w.begin(dict(action='learned_motion',target=name),start)
        a=w.s['activity'];plan=a['learnedMotion']
        self.assertEqual(plan['skill'],name)
        self.assertEqual(plan['revision'],revision)
        updates=[]
        for i in range(21):
            t=start+a['duration']*(i/20)
            w.tick(t)
            state,data,packet=self.frame(t)
            self.assertEqual(state['actionId'],a['id'])
            self.assertEqual(packet['articulation']['policyGeneration'],i)
            self.assertTrue(data['anchors'] and data['tissue'])
            updates.append(data['updateMs'])
            self.accept(t,packet)
        w.tick(t+.01)
        self.assertIsNone(w.s['activity'])
        self.assertEqual(w.s['lastOutcome']['id'],a['id'])
        self.assertEqual(book.catalog.read(name,revision=revision),prior)
        current=book[name]
        self.assertEqual(current['version'],prior['version']+1)
        self.assertEqual(current['practice']['operationId'],a['id'])
        self.assertEqual(current['nets'],prior['nets'])
        example=native_motion_evidence.examples(w,[a['id']])[0]
        rows=example['samples']
        self.assertEqual(len(rows),21)
        score=evaluate(prior,plan,rows)
        self.assertGreater(score['measuredProbes'],0)
        heads=current.get('practiceModel',{}).get(w.s['posture'],{})
        weights={k:hashlib.sha256(v['net']['weights'].encode()).hexdigest()[:16] for k,v in heads.items()}
        print('enrolled-practice',json.dumps(dict(skill=name,operation=a['id'],samples=len(rows),
             status=example['outcome']['status'],before=revision,after=book.catalog.head(name),
             measured=score,headDigests=weights,updated=current['practice']['updated'],
             meanUpdateMs=sum(updates)/len(updates))),flush=True)
        return t+.1

    def check_motion(self,observe_prior,name):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'practice.sqlite'
            with open(os.environ['PORTRAIT_PACK'],'rb') as src:
                h=hashlib.sha256()
                for block in iter(lambda:src.read(1024*1024),b''):h.update(block)
            def reopen(t):
                self.w=World(path,now=t,silk=True,lip_rig=True,motion_rig=h.hexdigest())
                self.addCleanup(self.w.db.close)
            reopen(0.)
            observe_prior(self.w)
            self.assertIsNone(self.w.s['activity'])
            end=self.trial(name,20.)
            first=self.w.s['motorSkills'][name]
            self.w.db.close()
            reopen(end)
            self.assertEqual(first,self.w.s['motorSkills'][name])
            self.trial(name,end+.1)

    def test_body_visual_prior(self):
        self.check_motion(observe,'dance moon_jump_routine')

    def test_hand_and_face_visual_prior(self):
        self.check_motion(closeup,'dance brushdance_expression')
