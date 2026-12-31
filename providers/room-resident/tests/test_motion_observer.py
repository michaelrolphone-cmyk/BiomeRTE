"""Numerical landmark fixtures. No media, resident commands or native claims."""
import json
import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import imitation
import motor_net as nn
import observation as vision
from test_observation import skeleton
from world import World


def observe_view(world,angle,*,hidden=None,bias=0.,hold=False):
    collector=vision.Collector(world)
    for i in range(20):
        scores=[.94]*13
        if hidden is not None:scores[hidden]=.08
        points=skeleton(i/19,angle,1+angle*.1,variant=hold)
        for k in (4,5,6,7):
            points[k][1]+=bias*(k//2-1)
        collector.put(1+i*.21,(str(angle),['#wave']),
                      dict(confidence=.92,xyz=points,jointConfidence=scores))
    collector.close()


def held_out_degrees(model):
    """Worst joint per sample, averaged on an unseen view, scale and sampling."""
    heading=None
    errors=[]
    for i in range(23):
        phase=(i+.2)/23
        target,heading=vision.retarget(skeleton(phase,.6,.95),heading)
        errors.append(math.degrees(nn.rotation_error(nn.predict(model,phase,vision.ZERO),target)))
    return sum(errors)/len(errors)


class MotionObserver(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'visual.sqlite'
        self.w=World(self.path,now=0,silk=True)
        self.addCleanup(self.w.db.close)
        self.w.s['motionRig']='fixture'

    def test_corroboration_masks_and_prior_transfer_after_reload(self):
        observe_view(self.w,.1,hidden=11)
        book=self.w.s['motorSkills']
        key=next(iter(book))
        fragment=book[key]
        self.assertNotIn('nets',fragment)
        self.assertNotIn('ShinR',fragment['partialTracks'])
        self.assertIn('ShinL',fragment['partialTracks'])
        self.assertEqual(fragment['observed']['coverage']['completeBody'],0)
        self.assertEqual(fragment['observed']['latestObservation']['corroborated2D'],20)
        before=fragment['partialTracks']['UpperArmL']['net']['weights']
        observe_view(self.w,.35,hidden=10)
        self.assertEqual(book[key]['version'],2)
        self.assertIn('ShinR',book[key]['partialTracks'])
        self.assertNotEqual(before,book[key]['partialTracks']['UpperArmL']['net']['weights'])
        self.assertEqual(book[key]['observed']['sources'],['0.1','0.35'])
        self.assertNotIn('wave_move',self.w.choices(10)['dance'])
        self.w.db.close()
        w=World(self.path,now=11,silk=True)
        self.addCleanup(w.db.close)
        observe_view(w,.4)
        skill=w.s['motorSkills']['dance wave_move']
        self.assertEqual(skill['motionRig'],'fixture')
        self.assertEqual(skill['observed']['fragmentPrior'],dict(skill=key,version=2))
        self.assertNotIn('FootL',skill['observed']['bodyChannels'])
        self.assertEqual(skill['runs'],0)
        self.assertIsNone(w.s['activity'])

    def test_camera_transfer_and_new_view_without_forcing_practice(self):
        observe_view(self.w,.4,bias=.03)
        key='dance wave_move'
        prior=self.w.s['motorSkills'][key]
        initial=held_out_degrees(prior['nets']['body'])
        observe_view(self.w,1.2,bias=-.03)
        updated=self.w.s['motorSkills'][key]
        self.assertLess(held_out_degrees(updated['nets']['body']),initial)
        self.assertEqual(updated['version'],2)
        self.assertNotEqual(prior['observed']['latestObservation']['observationId'],
                            updated['observed']['latestObservation']['observationId'])
        self.assertEqual(updated['observed']['coverage']['contact'],'unknown')
        self.assertIsNone(self.w.s['activity'])

    def test_detail_gaps_and_partial_feedback_never_become_zero_targets(self):
        frames=[(i*.2,dict(head_pitch=.34,blinkR=.65,**({'IndexR.1':.72} if i%4 else {})))
                for i in range(20)]
        changes={}
        imitation.decorate({},changes,frames,[],'visual','unknown',[])
        skill=next(iter(changes.values()))
        support=skill['observed']['detailSupport']
        self.assertEqual(support['IndexR.1'],15)
        self.assertEqual(skill['observed']['bodyChannels'],[])
        # Compare that column against an independent observed-only fit.
        d=skill['detail']
        expected=nn.train([[i/19,vision.ZERO,[.72],1.] for i in range(20) if i%4],width=d['net']['width'])
        idx=d['keys'].index('IndexR.1')
        actual=[r[idx] for r in nn.decode(d['net']['weights'],d['net']['size'])]
        self.assertEqual(actual,[r[0] for r in nn.decode(expected['weights'],1)])
        m=dict(sensors=vision.ZERO)
        for i in range(20):imitation.feedback(m,skill,dict(blinkR=.54),i/19,1.)
        imitation.refine(m,skill)
        new=skill['detail']
        self.assertEqual(new['practiceSupport'],dict(blinkR=20))
        self.assertNotEqual(d['net']['weights'],new['net']['weights'])
        self.assertEqual(actual,[r[idx] for r in nn.decode(new['net']['weights'],new['net']['size'])])

    def test_unconfirmed_full_body_does_not_erase_independent_face(self):
        obs=dict(confidence=.99,xyz=skeleton(.5,.7,.85),jointConfidence=[0]*13,
                 angles=[.3,.2,.1],faceConfidence=.82)
        pose,_,parts,_=vision._body(obs,None)
        self.assertIsNone(pose)
        self.assertFalse(parts)
        controls,_=vision._detail(obs)
        self.assertIn('head_pitch',controls)

    def test_contact_is_hypothesis_and_occlusion_is_unavailable(self):
        c=vision.Collector(self.w)
        for i in range(12):
            c.put(i*.18,('a',['#expression']),dict(
                angles=[.24,None,None],faceConfidence=.93,
                hands={'L':{'VNHLKITIP':[.5,.45]}},
                objects=[dict(tag='cloth',x=.5,y=.47,width=.2,height=.18,confidence=.68)]))
        c.close()
        skill=self.w.s['motorSkills']['dance expression_gesture']
        self.assertEqual(skill['detail']['keys'],['head_pitch'])
        evidence=skill['observed']['latestObservation']
        self.assertEqual(evidence['physicalContact'],'unknown')
        self.assertEqual(evidence['projectedProximity'][0]['imageGap'],0)
        self.assertEqual(evidence['projectedProximity'][0]['possibleObject'],'cloth')
        self.assertNotIn('xyz',evidence)
        self.assertNotIn('head_yaw',json.dumps(evidence))

    def test_incompatible_rig_or_contradictory_fragment_keeps_alternatives(self):
        observe_view(self.w,.1,hidden=11)
        observe_view(self.w,.2,hidden=11,hold=True)
        book=self.w.s['motorSkills']
        self.assertEqual(len(book),2)
        observe_view(self.w,.4)
        first=book['dance wave_move']['nets']['body']['weights']
        self.w.s['motionRig']='different'
        observe_view(self.w,.5)
        self.assertEqual(book['dance wave_move']['nets']['body']['weights'],first)
        self.assertTrue(any(skill.get('motionRig')=='different' for skill in book.values()))

    def test_gap_and_ambiguous_subject_are_not_used_as_dense_evidence(self):
        c=vision.Collector(self.w)
        for i in range(22):
            xyz=skeleton(i/21)
            if 6<=i<16:xyz[7]=None
            c.put(i*.17,('clip',[]),dict(xyz=xyz,confidence=.96))
        c.close()
        self.assertTrue(all(r['observed']['kind']=='fragment' for r in self.w.s['motorSkills'].values()))
        count=len(self.w.s['motorSkills'])
        for i in range(22):
            c.put(i*.17,('other',[]),dict(xyz=skeleton(i/21),confidence=.95,ambiguousSubject=True))
        c.close()
        self.assertEqual(len(self.w.s['motorSkills']),count)

    def test_verified_media_surface_and_fresh_paired_view_required(self):
        w=self.w
        w.s['phoneHeld']=True
        nodes=[dict(label='player',bounds=[0,0,1000,900],clickable=True,x=500,y=400)]
        nodes.extend(dict(label='media button',bounds=[850,y-30,950,y+30],clickable=True,x=900,y=y)
                     for y in (350,500,650))
        ui=dict(package='example.media',nodes=nodes,device='play',view='paired',observedAt=1.)
        w.device.attach('session')
        w.device.session_observed=True
        w.device.current=lambda now:ui
        app=SimpleNamespace(world=w,screen_at=1.,screen_view='paired',display=lambda now:b'\xff\xd8sample')
        self.assertIsNotNone(vision.offer(app,1.2))
        app.screen_at=1.1
        self.assertIsNone(vision.offer(app,1.2))
        app.screen_at=1.
        ui['sensitive']=True
        self.assertIsNone(vision.offer(app,1.2))
        ui['sensitive']=False
        w.sleep_start='17:00'
        self.assertIsNone(vision.offer(app,1.2))
