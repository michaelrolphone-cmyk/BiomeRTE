import tempfile
import unittest
from pathlib import Path

import appearance
from world import World


class MotorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/'room.sqlite'
        self.w = World(self.path,now=0,silk=True)
        self.addCleanup(self.w.db.close)

    def start(self,action='change',target='Ivory'):
        self.w.style(dict(action=action,target=target),1)
        self.m = self.w.s['activity']['motor']
        self.t = 1.001+self.m['offset']
        self.w.tick(self.t)

    def sense(self,**overrides):
        w = self.w
        w.tick(self.t)
        pose = appearance.geometry(w,self.t)
        cmd = pose['motor']
        data = dict(actionId=pose['actionId'],revision=pose['roomRevision'],
                    clock=pose['clock'],outfit=pose['outfit'])
        report = dict(serial=cmd['serial'],gap=.01,residual=.003,error=[0.]*6)
        if 'bin' in cmd:
            report.update(bin=cmd['bin'],drift=[.01,-.02],phase=cmd['phase'],
                          pose=[0.,0.,0.,1.]*17+[0,.83,0])
        report.update(overrides)
        data['motorReport']=report
        self.assertTrue(appearance.receive(w,data,self.t))
        self.assertFalse(appearance.receive(w,data,self.t))
        self.t+=.1

    def test_no_timer_or_replayed_success(self):
        self.start()
        for _ in range(4):
            self.sense()
        for _ in range(9):
            self.sense(gap=.1,error=[.01]*6)
        self.assertEqual(self.m['step'],4)
        self.assertEqual(self.m['attempt'],2)
        self.assertGreater(appearance.geometry(self.w,self.t)['motor']['bias'][0],0)
        self.w.tick(self.t+20)
        self.assertEqual(self.w.snapshot(self.t+20)['action'],'change')
        self.w.tick(self.t+50)
        self.assertEqual(self.w.s['outfit'],'Pink')
        a=self.w.s['activity']
        self.assertEqual(a['ownerGarment']['stage'],'returning')
        self.assertNotIn('lastOutcome',self.w.s)
        self.w.tick(a['start']+a['duration']+.01)
        self.assertFalse(self.w.s['lastOutcome']['ok'])

    def test_owner_assist_is_never_practice(self):
        self.start()
        self.sense()
        w=self.w
        self.assertNotIn('assist_outfit',w.choices(self.t))
        with self.assertRaises(ValueError):
            w.style(dict(action='assist_outfit',target='invalid'),self.t)
        w.pause(True,self.t)
        w.style(dict(action='assist_outfit',target='Berry'),self.t)
        self.assertTrue(w.s['paused'])
        self.assertFalse(w.s['lastOutcome']['ok'])
        self.assertEqual(w.s['lastPractice']['runs'],0)
        w.pause(False,self.t+2)
        w.tick(self.t+200)
        self.assertEqual(w.s['outfit'],'Berry')

    def test_shared_top_change_requires_both_transfers(self):
        self.start(target='Short')
        for i in range(64):
            self.assertEqual(self.w.s['outfit'],'Pink')
            cmd=appearance.geometry(self.w,self.t)['motor']
            self.assertEqual((cmd['incoming'],cmd['layer']),(i>=32,'lower'))
            self.sense()
        self.w.tick(self.t+6)
        self.assertEqual(self.w.s['outfit'],'Short')
        a=self.w.s['activity']
        self.assertEqual(a['ownerGarment']['stage'],'returning')
        self.w.tick(a['start']+a['duration']+.01)
        self.assertEqual(self.w.s['lastPractice']['runs'],1)

    def test_one_piece_keeps_its_straps_attached_to_the_lower_panel(self):
        self.start(target='Swim')
        for _ in range(64):
            self.sense()
        # The same garment must travel all the way from feet to shoulders.
        points=[]
        for _ in range(32):
            cmd=appearance.geometry(self.w,self.t)['motor']
            self.assertTrue(cmd['onePiece'] and cmd['incoming'])
            self.assertEqual(cmd['layer'],'lower')
            points.append(cmd['point'])
            self.sense()
        self.assertEqual(points[:1]+points[-1:],[40,0])
        self.assertEqual(points,sorted(points,reverse=True))
        self.assertTrue(self.m['done'])

    def test_dance_uses_measured_poses_and_drift_after_reload(self):
        self.start('dance','Steps')
        for i in range(24):
            self.t=1+self.m['offset']+(i+.2)*self.m['seconds']/24
            self.sense()
        self.w.tick(self.t+8)
        self.w.db.close()
        w=World(self.path,now=30,silk=True)
        self.addCleanup(w.db.close)
        w.style(dict(action='dance',target='Steps'),31)
        pose=appearance.geometry(w,31+w.s['activity']['motor']['offset']+.01)
        self.assertEqual(pose['motor']['runs'],1)
        self.assertLess(pose['motor']['pose'][-3],0)
        self.assertEqual(len(pose['motor']['pose']),71)
        self.assertTrue(pose['motor']['inferred'])
        skill=w.s['motorSkills']['dance Steps']
        self.assertIn('weights',skill['nets']['body'])
        self.assertNotIn('bins',skill)
        self.assertNotIn('motorSkills',w.snapshot(32))


# Runs against the same private, executable package as the live standby solver.
# No photos, model data or account state are required in source control.
class RigLoop(unittest.TestCase):
    def test_contact_loop(self):
        import hashlib
        import json
        import os
        import subprocess
        if not os.getenv('PORTRAIT_PACK'):
            self.skipTest('requires enrolled rig')
        pack = Path(os.environ['PORTRAIT_PACK']).resolve()
        digest = hashlib.sha256(pack.read_bytes()).hexdigest()
        script = Path(__file__).resolve().parents[1]/'appearance_rig.mjs'
        with subprocess.Popen(['node',str(script),str(pack),digest],
                              stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as proc:
            self.assertTrue(json.loads(proc.stdout.readline())['ready'])
            w=World(':memory:',now=0,silk=True)
            self.addCleanup(w.db.close)
            w.style(dict(action='change',target='Ivory'),1)
            m=w.s['activity']['motor']
            for i in range(900):
                t=1.01+m['offset']+.18*i
                w.tick(t)
                pose=appearance.geometry(w,t)
                self.assertIn('motor',pose)
                proc.stdin.write(json.dumps(pose)+'\n')
                proc.stdin.flush()
                data=json.loads(proc.stdout.readline())
                self.assertTrue(appearance.receive(w,data,t))
                if m.get('done'):
                    break
            self.assertTrue(m.get('done'))
            self.assertGreater(i,127)
            w.tick(t+10)
            a=w.s.get('activity')
            if a and (a.get('ownerGarment') or {}).get('stage')=='returning':
                w.tick(a['start']+a['duration']+.01)
            self.assertEqual(w.s['outfit'],'Ivory')
            self.assertEqual(w.s['lastPractice']['runs'],1)
