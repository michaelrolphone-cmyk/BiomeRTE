import json
import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import appearance
import motor
import motor_net
import observation as vision
from world import World


def skeleton(t,angle=0,scale=1,variant=False):
    pts=[(.1,0,0),(-.1,0,0),(.21,.52,0),(-.21,.52,0)]
    a=.7+1.25*(1-math.cos(2*math.pi*t))
    if variant:
        a=1.5
    for length in (.27,.52):
        for side in (1,-1):
            pts.append((side*(.21+length*math.sin(a)),.52-length*math.cos(a),.02))
    pts.extend([(.13,-.46,.09),(-.13,-.46,.09),(.17,-.89,0),(-.17,-.89,0),(0,.71,.03)])
    c,s=math.cos(angle),math.sin(angle)
    return [[scale*(x*c+z*s),scale*y,scale*(z*c-x*s)] for x,y,z in pts]


def observe(w,count=32,view=0,source='one',name='Dance: moon jump',variant=False):
    c=vision.Collector(w)
    for i in range(count):
        p=(i/(count-1))**(1+.15*view)
        c.put(1+i*.22,(source,[name]),dict(confidence=.98,xyz=skeleton(p,view,1+.18*view,variant)))
    c.close()


class Watching(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path=Path(self.directory.name)/'room.sqlite'
        self.w=World(self.path,now=0,silk=True)
        self.addCleanup(self.w.db.close)

    def test_multi_angle_learning_is_passive_and_durable(self):
        w=self.w
        observe(w)
        self.assertIsNone(w.s['activity'])
        name='moon_jump_routine'
        key='dance '+name
        model=w.s['motorSkills'][key]
        self.assertEqual(model['runs'],0)
        observe(w,view=1.1,source='two',name='♫ Distant Lights')
        self.assertEqual(w.s['motorSkills'][key]['observed']['views'],2)
        self.assertNotEqual(model['nets']['body']['weights'],w.s['motorSkills'][key]['nets']['body']['weights'])
        w.db.close()
        w=World(self.path,now=20,silk=True)
        self.addCleanup(w.db.close)
        self.assertIn(name,w.choices(20)['dance'])
        self.assertEqual(w.observe(20)['observedMovements'][name]['sources'],2)
        self.assertIsNone(w.s['activity'])
        self.assertNotIn('weights',json.dumps(w.observe(20)))
        w.style(dict(action='dance',target=name),21)
        m=w.s['activity']['motor']
        for i in range(40):
            t=21+m['offset']+(i+.05)/40*m['seconds']
            w.tick(t)
            cmd=appearance.geometry(w,t)['motor']
            self.assertTrue(cmd['inferred'])
            pose=cmd['pose']
            for j in range(0,68,4):
                pose[j:j+4]=vision.unit(pose[j:j+4])
            self.assertTrue(motor.report(w,dict(serial=i,bin=cmd['bin'],phase=cmd['phase'],pose=pose,drift=[0.,0.]),t))
        w.tick(t+12)
        self.assertEqual(w.s['motorSkills'][key]['runs'],1)
        self.assertEqual(w.s['lastPractice']['status'],'trained')

    def test_unrelated_motion_does_not_merge_on_music(self):
        observe(self.w,name='♫ Disco Ball')
        observe(self.w,name='♫ Disco Ball',variant=True)
        catalog=motor.observed(self.w.s)
        self.assertIn('disco_ball_pose',catalog)
        self.assertIn('disco_ball_routine',catalog)
        self.assertEqual(catalog['disco_ball_routine']['views'],1)

    def test_no_private_screen_manual_session_or_unrelated_app(self):
        w=self.w
        ui=dict(package='com.zhiliaoapp.musically',nodes=[dict(label='For You',x=510,y=86)])
        w.device.current=lambda t:ui
        app=SimpleNamespace(world=w,screen_at=1.,display=lambda t:b'\xff\xd8image')
        w.s['phoneHeld']=True
        self.assertTrue(vision.offer(app,1.1))
        for attr,value in [('sensitive',True),('blocked','private'),('package','other')]:
            before=ui.copy()
            ui[attr]=value
            self.assertIsNone(vision.offer(app,1.2))
            ui.clear()
            ui.update(before)
        w.device.manual={'id':'owner'}
        self.assertIsNone(vision.offer(app,1.2))
        w.device.manual=None
        self.assertIsNone(vision.offer(app,4))
        w.s['phoneHeld']=False
        self.assertIsNone(vision.offer(app,1.2))

    def test_short_and_low_confidence_sightings_do_not_train(self):
        observe(self.w,count=5)
        c=vision.Collector(self.w)
        for i in range(40):
            c.put(i*.2,('a',[]),dict(confidence=.1,xyz=skeleton(i/40)))
        c.close()
        self.assertFalse(motor.observed(self.w.s))

    def test_label_fallbacks(self):
        self.assertEqual(vision.label(['@author #fyp #WaveChallenge']),'wavechallenge')
        self.assertEqual(vision.label(['Original Sound - @somebody','Song: Side Step']),'side_step')
