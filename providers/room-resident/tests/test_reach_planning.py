"""Reach planning and measurement in the authored room, with no live actions."""
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from copy import deepcopy

import grasp
import room_fabric
import room_paths
import world


class ReachPlanning(unittest.TestCase):
    def setUp(self):
        self.s=dict(world.initial(0),silk=True,x=0.,z=0.,yaw=0.,objects={})
        self.points=dict(UpperArmR=[-.16,1.1,0],ForearmR=[-.16,.86,0],HandR=[-.16,.86,.2])
        probes=[dict(region=region,tip=True,probeCenter=[x,.86,.27])
                for region,x in (('thumb',-.17),('index',-.15))]
        self.s['_nativeReach']=dict(status='measured',posture='standing',revision='base',
            actionId='',positions=self.points,tactile=dict(hands=dict(right=dict(probes=probes))))

    def test_in_place_uses_measured_links_and_opposing_probes(self):
        model=room_paths.reach_model(self.s,'right')
        self.assertAlmostEqual(model.pad,.07)
        target=[-.16,1.05,.32]
        solution=model.solve(model.origin,target)
        self.assertTrue(solution['reachable'])
        shoulder,elbow,wrist=[solution[j] for j in ('shoulder','elbow','wrist')]
        self.assertAlmostEqual(math.dist(shoulder,elbow),.24)
        self.assertAlmostEqual(math.dist(elbow,wrist),.20)
        self.assertAlmostEqual(math.dist(wrist,target),.07)
        angle=math.degrees(math.acos((math.dist(shoulder,wrist)**2-.24**2-.2**2)/(2*.24*.2)))
        self.assertTrue(4-1e-8<=angle<=135+1e-8)
        cmd=dict(action='grasp_fabric',start=target,hand='right')
        self.assertEqual(room_fabric.approach(self.s,cmd),[])
        self.assertEqual(cmd['approach']['status'],'in-place')
        self.assertEqual(cmd['approach']['armSource'],'native')
        self.assertNotIn('fabricHold',self.s)

    def test_stale_pose_never_supplies_a_current_shoulder(self):
        rec=self.s['_nativeReach']
        for key,value in (('revision','other'),('actionId','prior'),('posture','lying')):
            self.s['_nativeReach']=dict(rec,**{key:value})
            self.assertIsNone(room_paths.reach_model(self.s,'right').shoulder)
        self.s['quiltSurface']=dict(revision='base',operationId='prior',
            armGeometry={'right':dict(shoulder=[2,2,2],elbow=[2,1.9,2],wrist=[2,1.8,2])})
        self.assertIsNone(room_paths.reach_model(self.s,'right').shoulder)

    def test_remaining_native_joint_range_changes_the_envelope(self):
        rec=self.s['_nativeReach']
        rec['positions'].update(Pelvis=[0,.74,0],ThighR=[-.08,.71,0],
                                ShinR=[-.08,.39,0],FootR=[-.08,.07,0])
        normal=room_paths.reach_model(self.s,'right')
        rec.update(nativeFlex=dict(ForearmR=90.,ShinR=0.),
                   availableRange=dict(ForearmR=[dict(remainingDelta=[-5.,10.])],
                                       ShinR=[dict(remainingDelta=[0.,8.])]))
        limited=room_paths.reach_model(self.s,'right')
        self.assertLess(limited.long,normal.long)
        self.assertGreater(limited.short,normal.short)
        # Less knee travel on a planted leg increases the lowest reachable
        # shoulder height even with the same hip hinge and target point.
        def lowest(model):
            return min(p[1] for p in model._shoulders(model.origin,[-.16,.05,.3]))
        self.assertGreater(lowest(limited),lowest(normal))

    def test_approach_failure_is_distinct_from_in_place(self):
        for target,status in (([.12,2.7,.16],'unreachable'),([2.1,1,-2.13],'obstructed')):
            before=deepcopy(self.s)
            cmd=dict(action='take_textile',start=target,goal=target,id='needle-1',hand='right')
            with self.assertRaises(room_fabric.ApproachError) as exc:
                room_fabric.approach(self.s,cmd)
            self.assertEqual(exc.exception.approach['status'],status)
            self.assertEqual(exc.exception.approach['target'],target)
            self.assertEqual(self.s,before)
        self.assertEqual(cmd['approach']['obstruction'],'closet')

    def test_posture_limited_attempt_and_release_are_not_walks(self):
        for posture in ('sitting','lying'):
            self.s['posture']=self.s['_nativeReach']['posture']=posture
            cmd=dict(action='grasp_fabric',start=[1.45,.8,.4],hand='right')
            self.assertEqual(room_fabric.approach(self.s,cmd),[])
            self.assertEqual(cmd['approach']['status'],'posture-limited')
            self.assertEqual(self.s['posture'],posture)
            cmd.update(action='release_fabric')
            self.assertEqual(room_fabric.approach(self.s,cmd),[])
            self.assertEqual(cmd['approach']['status'],'release')

    def test_direction_changes_route_around_bedside_table(self):
        cmd=dict(action='grasp_fabric',start=[-.98,.58,-1.15],hand='right')
        steps=room_fabric.approach(self.s,cmd)
        self.assertEqual(cmd['approach']['status'],'planned')
        segments=[row for row in steps if row[4]]
        self.assertGreaterEqual(len(segments),2)
        prev=(0.,0.)
        for x,z,_,duration,length in segments:
            self.assertAlmostEqual(length,math.dist(prev,(x,z)))
            self.assertGreater(duration,0.)
            self.assertFalse(any(room_paths._blocked(prev,(x,z),o) for o in room_paths.obstacles(self.s)))
            prev=x,z
        self.assertAlmostEqual(sum(row[4] for row in steps),cmd['approach']['plannedDistanceM'])

    def test_authored_mattress_fillet_and_rounded_mirror(self):
        # A flat extent clips the authored hanging edge and the wrist
        # reaching underneath a circular mirror. Test both sides of each.
        s=dict(world.initial(0),silk=True,objects={},x=.2165,z=.635)
        for uv in ([.92,.44],[.922,.439]):
            _,cmd=room_fabric.plan(s,dict(action='grasp_fabric',point=uv))
            self.assertTrue(room_fabric.approach(s,cmd))
            self.assertEqual(cmd['approach']['status'],'planned')
            near=dict(s,x=-.72,z=-.95,yaw=-math.pi/2)
            self.assertEqual(room_fabric.approach(near,cmd),[])
            self.assertEqual(cmd['approach']['status'],'in-place')
        pos={'HandR':[-1.0,.6,-.87]}
        self.assertEqual(room_paths.measure_obstruction(s,pos,'right',[-1.24,.44,-.87]),'mattress')
        x,y,z=grasp._edge('hairbrush',grasp.pose(s,'hairbrush'),(0.,0.,0.))
        joints={name:[x,y+d,z+.4*d] for name,d in
                zip(('HandR','ForearmR','UpperArmR'),(.07,.20,.31))}
        self.assertIsNone(room_paths.measure_obstruction(s,joints,'right',[x,y,z],('hairbrush',)))
        self.assertEqual(room_paths.measure_obstruction(s,{'HandR':[.15,1.43,-2.]},'right',
                                                        [.15,1.43,-2.46]),'vanity_mirror')

    def test_relocated_obstacle_over_support_and_measured_arm(self):
        self.s['objects']['closet']=[-1.8,1.213,-1.2,.45]
        with self.assertRaisesRegex(ValueError,'closet'):
            room_paths.route(self.s,(-1.8,-1.2,0))
        self.s['objects']['closet']=[0,1.213,.68,math.pi/2]
        target=[-.55,.9,1.17]  # crosses the rotated cabinet back
        self.assertEqual(room_paths.measure_obstruction(self.s,self.points,'right',target),'closet')
        self.s['objects'].clear()
        self.assertIsNone(room_paths.measure_obstruction(self.s,self.points,'right',target))

    def test_opening_and_partially_slid_door_change_the_reach_corridor(self):
        def barrier(slide):
            s=dict(self.s,closetSlide=slide)
            return room_paths.measure_obstruction(s,{'HandR':[1.42,1.36,-1.65]},'right',
                                                  [1.42,1.36,-1.874])
        self.assertEqual(barrier(0.),'closet')
        self.assertEqual(barrier(.2),'closet')
        self.assertIsNone(barrier(1.))
        # A separately simulated drawer can slide within its open frame.
        self.assertIsNone(room_paths.measure_obstruction(
            self.s,{'HandR':[1.525,.29,-1.52]},'right',[1.525,.29,-1.81],('closet_drawer_1',)))
        self.assertEqual(room_paths.measure_obstruction(
            self.s,{'HandR':[1.525,.29,-1.52]},'right',[1.525,.29,-1.81]),'closet_drawer_1')

    @unittest.skipUnless(os.environ.get('PORTRAIT_PACK'),'requires enrolled portrait')
    def test_enrolled_pose_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=world.World(str(Path(tmp)/'isolated.db'),now=100,portrait=True,silk=True)
            self.addCleanup(w.db.close)
            frame=w.snapshot(100,room_only=True)
            driver=subprocess.run(['node','tests/direct_articulation_driver.mjs'],
                cwd=Path(__file__).resolve().parents[1],input=json.dumps(frame)+'\n',
                text=True,capture_output=True,check=True,timeout=120)
            record=json.loads(driver.stdout)['report']
            import articulation
            self.assertTrue(articulation.receive(w,record,100,frame['clock']))
            s=dict(w.s,_nativeReach=w.articulation_observation)
            for hand in ('left','right'):
                model=room_paths.reach_model(s,hand)
                side=hand[0].upper()
                p=record['positions']
                self.assertEqual(model.source,'native')
                for n1,n2,length in (('UpperArm','Forearm',model.upper),('Forearm','Hand',model.lower)):
                    self.assertAlmostEqual(math.dist(p[n1+side],p[n2+side]),length)
                cmd=dict(action='grasp_fabric',start=[-.98,.58,-1.15],hand=hand)
                steps=room_fabric.approach(s,cmd)
                self.assertTrue(steps)
                self.assertTrue(model.solve(steps[-1][:3],cmd['start'])['reachable'])


if __name__=='__main__':
    unittest.main()
