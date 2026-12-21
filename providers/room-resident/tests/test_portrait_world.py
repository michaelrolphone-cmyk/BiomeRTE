"""Pose control through the same world, phone, persistence and inference paths."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import brain
import performance
from server import Resident
from world import World, PLACES, free


class PortraitWorld(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base=Path(folder.name)
        self.path=self.base/'room.sqlite'
        self.open()

    def open(self,portrait=True):
        self.w=w=World(self.path,10,portrait=portrait)
        self.addCleanup(w.db.close)
        return w

    def sample(self,kind,at=.5):
        a=self.w.s['activity']
        part=next(p['motion'] for p in a['phases'] if p['motion']['action']==kind)
        t=part['start']+part['duration']*at
        p=self.w.snapshot(t)
        self.assertEqual(p['action'],kind)
        self.assertAlmostEqual(p['progress'],at)
        self.assertEqual(p['actionId'],a['id'])
        self.assertFalse(p['available'])
        return p

    def test_change_pause_and_restart_either_side_of_handoff(self):
        for i,held in enumerate((False,True)):
            for j,progress in enumerate((.54,.56)):
                with self.subTest(held=held,progress=progress):
                    self.path=self.base/f'{i}-{j}.sqlite'
                    w=self.open()
                    w.s.update(phoneHeld=held)
                    uid=w.begin(dict(action='change',target='Ivory'),10)
                    mid=self.sample('change',progress)
                    self.assertTrue(mid['closetOpen'])
                    self.assertFalse(mid['phoneHeld'])
                    self.assertEqual((mid['outfit'],mid['target']),('Pink','Ivory'))
                    a=w.s['activity']
                    parts=[p['motion']['action'] for p in a['phases']]
                    self.assertEqual(parts, (['walk','put_down'] if held else [])+
                                     ['walk','open_closet','change','close_closet']+
                                     (['walk','pick_up'] if held else []))
                    for frame in range(int(a['duration']*30)):
                        p=w.snapshot(10+frame/30)
                        self.assertTrue(free(p['x'],p['z']))
                    w.pause(True,10+mid['clock'])
                    w.db.close()
                    w=self.open()
                    p=w.snapshot(500)
                    self.assertEqual(p['actionId'],uid)
                    self.assertAlmostEqual(p['progress'],progress)
                    self.assertEqual(p['outfit'],'Pink')
                    w.pause(False,500)
                    w.tick(600)
                    w.tick(700)
                    self.assertEqual(w.s['outfit'],'Ivory')
                    self.assertFalse(w.s['closetOpen'])
                    self.assertEqual(w.s['phoneHeld'],held)
                    self.assertEqual(w.observe(701)['recent'],['change Ivory'])
                    self.assertEqual(w.s['turns'],1)

    def test_dances_from_bed_preserve_unread_messages(self):
        w=self.w
        w.begin(dict(action='sit'),10)
        w.tick(30)
        self.assertEqual(w.s['posture'],'sitting')
        w.begin(dict(action='lie'),30)
        w.tick(40)
        for t,(name,length) in zip((41,120),performance.DANCES.items()):
            w.begin(dict(action='dance',target=name),t)
            motions=[p['motion'] for p in w.s['activity']['phases']]
            if t==41:
                self.assertEqual([m['action'] for m in motions],['sit','stand','walk','dance'])
            self.assertEqual(motions[-1]['duration'],length)
            p=self.sample('dance')
            self.assertEqual(p['posture'],'standing')
            self.assertAlmostEqual(p['z'],PLACES['rug'][1])
            w.inbox('Hi there','incoming-'+name,t+.2)
            self.assertIsNone(w.phone(t+.3)['command'])
            w.tick(t+50)
            self.assertEqual(w.s['last'],'dance '+name)
            self.assertTrue(w.observe(t+51)['unread'])
            self.assertEqual(w.observe(t+51)['conversation'],[])

    def test_pose_from_anywhere_validation_before_moving(self):
        w=self.w
        w.s.update(phoneHeld=True)
        with self.assertRaises(ValueError):
            w.begin(dict(action='pose',target='custom',joints={'Head':[5,85,2]}),10)
        self.assertIsNone(w.s['activity'])
        self.assertTrue(w.s['phoneHeld'])
        self.assertEqual(w.s['turns'],0)
        angles={key:[0]*len(axes) for key,axes in performance.AXES.items()}
        for n,name in enumerate(performance.POSES):
            t=10+n*60
            d=dict(action='pose',target=name,seconds=9)
            if name=='custom': d['joints']=angles
            w.begin(d,t)
            p=self.sample('pose')
            self.assertEqual(p['joints'],performance.plan_pose(d))
            self.assertFalse(p['phoneHeld'])
            self.assertEqual(p['sequence'],'pose '+name)
            w.tick(t+56)
            self.assertTrue(w.s['phoneHeld'])
            self.assertNotIn('joints',w.snapshot(t+57))

    def test_hair_outfits_and_existing_open_door(self):
        w=self.w
        w.s.update(closetOpen=True)
        w.begin(dict(action='hair',target='HairLoose'),10)
        p=self.sample('hair')
        self.assertAlmostEqual(p['x'],PLACES['vanity'][0])
        w.tick(30)
        self.assertEqual(w.s['hair'],'HairLoose')
        for i,name in enumerate(performance.OUTFITS[1:]+['Pink']):
            t=31+i*30
            menu=w.observe(t)
            self.assertIn(name,menu['available']['change'])
            self.assertEqual(menu['wardrobe'],performance.WARDROBE)
            w.begin(dict(action='change',target=name),t)
            w.tick(t+29)
            self.assertEqual(w.s['outfit'],name)
            self.assertTrue(w.s['closetOpen'])

    def test_upgrade_preserves_existing_receipt_and_rollback(self):
        w=self.open(False)
        self.assertNotIn('dance',w.choices(10))
        x,z,yaw=PLACES['closet']
        w.s.update(x=x,z=z,yaw=yaw,closetOpen=True)
        uid=w.begin(dict(action='change',target='indigo'),10)
        w.db.close()
        w=self.open()
        self.assertEqual(w.snapshot(11)['actionId'],uid)
        w.tick(20)
        self.assertEqual(w.s['outfit'],'Stripe')
        self.assertEqual(w.s['lastStarted'],dict(id=uid,action='change'))
        w.db.close()
        self.assertEqual(self.open(False).s['outfit'],'indigo')

    def test_bad_manifest_is_not_used(self):
        models=self.base/'models'
        models.mkdir()
        (models/'portrait.gz').write_bytes(b'corrupt')
        (models/'portrait.sha256').write_text('c'*64)
        r=Resident(self.base)
        self.addCleanup(r.world.db.close)
        self.assertFalse(r.portrait)
        self.assertNotIn('dance',r.world.choices(10))

    def test_missing_or_invalid_custom_angles_require_model_correction(self):
        cfg=brain.read_config(self.base)
        def reply(d):
            return io.BytesIO(json.dumps({'choices':[{'message':{'content':json.dumps(d)}}]}).encode())
        choice={'action':'pose','target':'custom','text':'','intent':'tilt head'}
        for before in ({},{'joints':{'Head':[0,0,70]}}):
            with patch.object(brain,'SHARE',self.base),patch.object(brain.LOCAL,'open',
                    side_effect=[reply(dict(choice,**before)),reply({'edits':[{'joint':'Head','angles':[0,0,15]}]})]) as calls:
                d=brain.choose(cfg,self.w.observe(10))
                self.assertEqual(d,dict(choice,joints={'Head':[0,0,15]}))
                first,second=[json.loads(c.args[0].data)['response_format']['json_schema']['schema'] for c in calls.call_args_list]
                self.assertEqual(first['properties']['joints'],performance.JOINT_SCHEMA)
                self.assertEqual(second['required'],['edits'])
                self.assertNotIn('action',second['properties'])

    def test_model_correction_respects_stops_without_losing_other_joints(self):
        choice=dict(action='pose',target='custom',text='',intent='move my left hand')
        edits=[dict(joint='MiddleL',angles=[90,14,-70,-17]),dict(joint='HandL',angles=[3,2.5,-4])]
        with patch.object(brain,'SHARE',self.base), patch.object(brain,'_complete',
                side_effect=[choice,{'edits':edits}]) as calls:
            d=brain.choose(brain.read_config(self.base),self.w.observe(10))
        self.assertEqual(calls.call_count,2)
        self.assertEqual(d['joints'],{'MiddleL':[68,14,-46,-14],'HandL':[3,2.5,-4]})
        self.assertEqual(d['limitedAxes'],['MiddleL knuckle','MiddleL tip','MiddleL spread'])
        self.assertEqual(edits[0]['angles'][0],90)
        self.w.begin(d,10)
        self.w.tick(90)
        self.assertIn('joint limits applied',self.w.s['last'])
        self.assertEqual(self.w.s['turns'],1)
        with self.assertRaises(ValueError):
            performance.plan_pose(dict(choice,joints={'MiddleL':[90,14,-70,-17]}))

    def test_angle_correction_never_converts_invalid_commands_into_motion(self):
        body={'messages':[{},dict(content='{}')]}
        choice=dict(action='pose',target='custom')
        finger=dict(joint='MiddleL',angles=[10,10,10,0])
        bad=[[dict(finger,angles=[v,0,0,0])] for v in (True,None,'12',float('nan'),float('inf'))]
        bad.extend([[finger,finger],[dict(finger,angles=[5])],[dict(finger,joint='other')]])
        for edits in bad:
            with patch.object(brain,'_complete',return_value={'edits':edits}),self.assertRaises(ValueError):
                brain._articulate(body,{},choice,'repair')
