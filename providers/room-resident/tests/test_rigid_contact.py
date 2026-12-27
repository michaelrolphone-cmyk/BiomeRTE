"""Native contact admission, loss, stale packets and inertial release."""
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import appearance
import articulation
import grasp
import performance
import rigid_contact
import world


class RigidContact(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'room.db'
        self.w=world.World(self.path,now=100.,silk=True,native_contact=True)
        self.addCleanup(self.w.db.close)
        # Independent reachable placement on an unoccupied part of the actual vanity.
        self.w.s['objects']['hairbrush']=grasp.destination(self.w.s,'hairbrush',[.055,.803,-2.05,0.])

    def start(self,key='hairbrush'):
        self.w.begin(dict(action='move_object',target=key,destination=[.817,grasp.OBJECTS[key]['size'][1]/2,1.113,.32]),100.,resident=True)
        self.a=self.w.s['activity']
        self.assertFalse(self.a.get('failure'))
        self.c=self.a['rigidContact']
        return self.frame()

    def frame(self):
        self.now=self.a['start']+self.c['until']
        self.w.tick(self.now)
        self.assertIsNotNone(self.w.s['activity'])
        return world.sample(self.w.s,self.now)

    def measurement(self,frame,miss=0,*,same=False):
        """Controlled pad fixture at a real authored shaft in the room."""
        hand=frame['grip']['hands'][0]
        p=hand['center']
        shift=[0.,miss,0.]
        points=[[p[i]+sign*.017*hand['axis'][i]+shift[i] for i in range(3)]
                for sign in (1,1 if same else -1)]
        def proxy(i,center):
            return dict(tip=True,region=['Thumb','Index'][i],probe=i,radiusM=.008,
                        probeCenter=center,triangle=0,centerDistanceM=1.,clearanceM=.992,
                        normalSideM=1.,point=[0.,0.,0.],normal=[0.,1.,0.],status='clear',
                        clearanceRangeM=[.992,.992])
        probes=[proxy(i,v) for i,v in enumerate(points)]
        joints={k:[0.,0.,0.] for k in articulation.BODY_BONES}
        for j,d in (('UpperArmR',.31),('ForearmR',.2),('HandR',.07)):
            joints[j]=[p[0],p[1]+d,p[2]+.4*d]
        rotations={k:[0.,0.,0.,1.] for k in joints}
        return dict(positions=joints,rotations=rotations,localRotations=rotations,objectPoses=frame['objects'],
                    nativeControls={k:[0.]*len(axes) for k,axes in performance.AXES.items()},
                    localPelvis=[0.,0.,0.],progress=frame['progress'],
                    rigidPads={'right':dict(zip(('thumb','index'),points))},
                    tactile=dict(status='measured',hands={'right':dict(probes=probes)}),
                    physicalFrame=dict(id=self.a['id'],epoch=self.w.s['physicalEpoch'],clock=frame['clock'],
                                       elapsed=frame['physicalElapsed']),gripPhaseId=frame['gripPhaseId'])

    def report(self,frame,body):
        packet=dict(revision=frame['roomRevision'],actionId=frame['actionId'],outfit=frame['outfit'],
                    clock=frame['clock'],fitMotionId='',articulation=body)
        with self.w.lock,self.w.db:
            self.assertTrue(appearance.receive(self.w,packet,self.now))

    def test_walk_then_miss_no_remote_force_or_return_walk(self):
        start=grasp.pose(self.w.s,'hairbrush')
        frame=self.start()
        self.assertGreater(frame['distance'],0.)
        self.assertFalse(frame['grip']['contact'])
        self.assertEqual(frame['grip']['hands'][0]['force'],0.)
        self.assertEqual(grasp.pose(frame,'hairbrush'),start)
        self.report(frame,self.measurement(frame,miss=.22))
        self.w.tick(self.now+.02)
        result=self.w.s['lastOutcome']
        self.assertFalse(result['ok'])
        self.assertEqual(result['rigidContact']['status'],'contact-missed')
        self.assertEqual(result['physical']['contact'],'contact-missed')
        self.assertGreater(result['physical']['hands'][0]['gapM'],.1)
        self.assertGreater(result['rigidContact']['hands'][0]['gapM'],.1)
        self.assertEqual(grasp.pose(self.w.s,'hairbrush'),start)
        self.assertAlmostEqual(frame['x'],self.w.s['x'])
        self.assertAlmostEqual(frame['z'],self.w.s['z'])

    def test_unwitnessed_grip_cannot_advance_or_succeed(self):
        frame=self.start()
        self.w.tick(self.now+5)
        held=world.sample(self.w.s,self.now+6)
        self.assertEqual(frame['gripPhaseId'],held['gripPhaseId'])
        self.assertEqual(frame['objects'],held['objects'])
        self.w.tick(self.now+46)
        self.assertIsNone(self.w.s['activity'])
        self.assertFalse(self.w.s['lastOutcome']['ok'])
        self.assertIn('No current hand',self.w.s['lastOutcome']['rigidContact']['error'])

    def test_opposition_evidence_one_use_and_drop(self):
        frame=self.start();body=self.measurement(frame)
        self.report(frame,body)
        self.assertEqual(self.c['accepted'],1,self.c)
        self.report(frame,body)
        self.assertEqual(self.c['accepted'],1)
        while self.c['until']-self.c['offset']<.94:
            frame=self.frame()
            self.assertTrue(frame['grip']['contact'])
            self.report(frame,self.measurement(frame))
            self.assertNotIn('failure',self.c)
        frame=self.frame()
        self.report(frame,self.measurement(frame,miss=.4))
        self.w.tick(self.now+.01)
        result=self.w.s['lastOutcome']['rigidContact']
        self.assertEqual(result['status'],'lost-contact')
        self.assertGreater(result['displacementM'],0.)
        self.assertEqual(grasp.pose(self.w.s,'hairbrush'),grasp.pose(frame,'hairbrush'))
        self.assertIn('hairbrush',self.w.s['releasedObjects'])
        self.w.tick(self.now+2)
        self.assertNotIn('releasedObjects',self.w.s)
        self.assertLess(grasp.pose(self.w.s,'hairbrush')[1],grasp.pose(frame,'hairbrush')[1])

    def test_one_pad_cannot_confirm_grip(self):
        frame=self.start()
        self.report(frame,self.measurement(frame,same=True))
        self.assertIn('failure',self.c)
        self.assertFalse(self.c['confirmed'])

    def test_rotated_support_does_not_create_a_platform_in_empty_corner(self):
        s=dict(objects={'vanity':[0.,.39,0.,math.pi/4]})
        self.assertAlmostEqual(grasp.platform(s,.54,.54),0.)
        self.assertAlmostEqual(grasp.platform(s,.39,-.39),.78)

    def test_unreachable_tool_does_not_rotate_when_requested(self):
        s=dict(self.w.s,x=1.,z=1.)
        p=grasp.pose(s,'hairbrush')
        a=grasp.plan(s,'hairbrush',mode='tool_contact',tool_path=[[*p[:3],1.,1.]])
        self.assertFalse(a['grasp']['passed'])
        self.assertTrue(all(r[13]==r[16]==0. for r in a['grasp']['samples']))

    @unittest.skipUnless(os.environ.get('PORTRAIT_PACK'),'requires enrolled portrait')
    def test_enrolled_rig_closure(self):
        proc=subprocess.Popen(['node',str(Path(__file__).with_name('direct_articulation_driver.mjs'))],
                              stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        self.addCleanup(proc.wait);self.addCleanup(proc.terminate)
        self.addCleanup(proc.stdout.close);self.addCleanup(proc.stdin.close)
        frame=self.start()
        proc.stdin.write(json.dumps(frame)+'\n');proc.stdin.flush()
        report=json.loads(proc.stdout.readline())['report']
        self.report(frame,report)
        evidence=self.c['last']
        print('Enrolled grip witness',evidence)
        self.assertEqual(evidence['object'],'hairbrush')
        self.assertEqual(self.c['confirmed'],evidence['status']=='measured-grasp')
        self.assertNotEqual(evidence['status'],'contact-unverified')
        if not self.c['confirmed']:
            self.w.tick(self.now+.01)
            self.assertFalse(self.w.s['lastOutcome']['ok'])
            self.assertAlmostEqual(evidence['displacementM'],0.)

    def test_blocked_approach_cannot_certify_opposition_through_furniture(self):
        frame=self.start()
        data=self.measurement(frame)
        data['positions']['ForearmR']=[.055,.3,-2.05]
        self.report(frame,data)
        self.assertEqual(self.c['last']['status'],'obstructed')
        self.assertEqual(self.c['last']['hands'][0]['obstruction'],'vanity')

    def test_dressing_and_phone_phases_cannot_skip_unmeasured_contacts(self):
        self.w.begin(dict(action='change',target='Berry'),100.)
        a=self.w.s['activity']
        frame=world.sample(self.w.s,100.+a['duration']+.5)
        self.assertEqual(frame['action'],'open_closet')
        self.assertAlmostEqual(frame['closetSlide'],0.)
        self.assertFalse(frame['grip']['contact'])
        self.assertNotIn('motor',frame)
        self.w.finish(100.+a['duration']+.5,'Cancelled')
        self.assertFalse(self.w.s['closetOpen'])
        self.w.begin(dict(action='pick_up'),200.,resident=True)
        a=self.w.s['activity'];self.w.tick(200.+a['duration']+1.)
        frame=world.sample(self.w.s,200.+a['duration']+1.)
        self.assertFalse(frame['phoneHeld'])
        self.assertFalse(frame['grip']['contact'])
        self.assertAlmostEqual(math.dist(grasp.pose(frame,"phone"),grasp.pose(self.w.s,"phone")),0.)

    def test_groom_without_contact_does_not_set_hair(self):
        self.w.begin(dict(action='groom',target='right_temple_sweep'),100.,resident=True)
        a=self.w.s['activity']
        self.w.tick(100.+a['duration']+.01)
        self.assertFalse(self.w.s['lastOutcome']['ok'])
        self.assertFalse(self.w.s['lastOutcome']['groomContact']['observed'])
        self.assertNotIn('right_temple',self.w.s['hairSet'])

    def test_mount_requires_case_contact_and_seating_through_handoff(self):
        self.w.s['phoneHeld']=True
        self.w.begin(dict(action='ring_light',target='mount'),100.,resident=True)
        self.a=self.w.s['activity']
        self.c=self.a['rigidContact']
        frame=self.frame()
        self.assertEqual(self.c['key'],'cradle')
        self.assertAlmostEqual(frame['ringPhoneMix'],0.)
        while 'until' in self.c:
            self.assertFalse(frame['ringLight']['mounted'])
            self.assertTrue(frame['phoneHeld'])
            light=frame['ringLight']
            center=[light['x'],light['baseY']+.2+.0254*light['height'],
                    light['z']+.05*(1-frame['ringPhoneMix'])]
            command=dict(frame,grip=dict(hands=[dict(center=center,axis=[0.,0.,.65])]))
            data=self.measurement(command)
            data['phonePose']=dict(position=center,rotation=[0.,0.,0.,1.])
            data['positions'].update({k+'L':data['positions'][k+'R'] for k in ('UpperArm','Forearm','Hand')})
            data['rigidPads']['left']=data['rigidPads'].pop('right')
            hands=data['tactile']['hands'];hands['left']=hands.pop('right')
            self.report(frame,data)
            self.assertNotIn('failure',self.c,self.c)
            if 'until' in self.c:frame=self.frame()
        self.assertGreater(self.c['accepted'],1)
        self.assertAlmostEqual(self.c['last']['hands'][0]['seatGapM'],0.)
        self.w.tick(self.a['start']+self.a['duration']+.01)
        self.assertTrue(self.w.s['ringLight']['mounted'])
        self.assertFalse(self.w.s['phoneHeld'])

    def test_transport_and_release_with_repeated_opposition_witnesses(self):
        frame=self.start()
        while 'until' in self.c:
            # Synthetic digits follow the independently integrated shaft
            # rather than assuming the commanded grip and load coincide.
            key='hairbrush';p=frame['objects'][key]
            frame['grip']['hands'][0]['center']=grasp.tool_point(key,p,grasp.OBJECTS[key]['tool']['handle'])
            self.report(frame,self.measurement(frame))
            self.assertNotIn('failure',self.c)
            if 'until' in self.c:frame=self.frame()
        self.w.tick(self.a['start']+self.a['duration']+.02)
        result=self.w.s['lastOutcome']
        self.assertTrue(result['ok'])
        self.assertEqual(result['rigidContact']['gripState'],'released')
        self.assertLess(math.dist(grasp.pose(self.w.s,key)[:3],[.817,.023,1.113]),.0001)

    def test_sweep_detects_transit_through_support(self):
        self.assertEqual(rigid_contact.swept_blocker(self.w.s,'lipstick',[0.,.53,-1.5,0.],[0.,.53,-2.49,0.],
                                                     ('lipstick',)),'vanity')
