"""Exercise durable physical boundaries with a private SQLite world."""
import math
from pathlib import Path
import tempfile
import unittest
from copy import deepcopy

import articulation
import physical_state
import room_fabric
import world


def root(s):
    return tuple(s[k] for k in physical_state.ROOT)


def geometry(s,a,t,seq,outcome=''):
    xyz=[round(v) for v in room_fabric.material_coordinates(s)]
    pose=[0.,0.,0.,1.]*len(articulation.BODY_BONES)+[.01,.37,.02]
    return dict(cols=17,rows=19,positions=xyz,previous=xyz.copy(),seq=seq,contacts={'mattress':43},
                grip=None,outcome=outcome,revision=s['roomRevision'],operationId=a['id'],
                physicalFrame=dict(epoch=s['physicalEpoch'],clock=t,id=a['id'],elapsed=t,pose=pose))


class MotionBoundary(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file=Path(tmp.name)/'isolated.db'
        self.w=world.World(self.file,100.,silk=True)
        self.addCleanup(self.w.db.close)
        self.s=self.w.s
        self.s.update(x=.2165,z=.635)

    def begin(self):
        s=self.s
        s['quiltSurface']=dict(positions=[round(v) for v in room_fabric.material_coordinates(s)],
                               contacts={},seq=0,grip=None)
        self.w.begin(dict(action='grasp_fabric',target='quilt',point=[.9,.79],hand='right'),100.,resident=True)
        return s['activity']

    def test_miss_keeps_approach_and_incidental_motion(self):
        w,s=self.w,self.s
        a=self.begin()
        epoch=s['physicalEpoch']
        at=100+a['duration']
        p=world.sample(s,at)
        self.assertGreater(p['distance'],.25)
        q=geometry(s,a,a['duration'],1,'missed')
        for i in range(0,len(q['positions']),3):q['positions'][i]+=12
        self.assertTrue(room_fabric.receive(w,q))
        w.tick(at+.01)
        self.assertIsNone(s['activity'])
        self.assertFalse(s['lastOutcome']['ok'])
        self.assertEqual(root(s),root(p))
        self.assertEqual(s['physicalStop']['pose'],q['physicalFrame']['pose'])
        self.assertEqual(epoch,s['physicalEpoch'])
        self.assertIsNone(s.get('fabricHold'))
        self.assertEqual(s['quiltSurface']['positions'],q['positions'])
        self.assertEqual(s['quiltSurface']['previous'],q['previous'])
        result=s['lastOutcome']['physical']
        self.assertAlmostEqual(result['materialDisplacementM'],.012)
        self.assertEqual(result['contact'],'missed')
        self.assertEqual(result['approach']['status'],'planned')
        import native_motion_evidence as evidence
        snapshots={k:evidence._unpack(v) for k,v in w.db.execute(
            'SELECT stage,body FROM native_motion_boundaries WHERE operation=?',(a['id'],))}
        self.assertEqual(snapshots['before']['command']['uv'],[.9,.79])
        self.assertEqual(snapshots['before']['state']['quiltSurface']['positions'],q['previous'])
        self.assertEqual(snapshots['after']['state']['quiltSurface']['positions'],q['positions'])
        self.assertFalse(room_fabric.receive(w,q))
        restarted=world.World(self.file,1000.,silk=True)
        self.addCleanup(restarted.db.close)
        self.assertEqual(root(restarted.s),root(p))
        self.assertNotEqual(restarted.s['physicalEpoch'],epoch)
        self.assertEqual(restarted.s['physicalStop'],s['physicalStop'])

    def test_cancellation_uses_latest_frame_not_later_wall_time(self):
        s=self.s
        a=self.begin()
        t=a['fabricOperation']['approachSeconds']*.6
        p=world.sample(s,100+t)
        q=geometry(s,a,t,3)
        self.assertTrue(room_fabric.receive(self.w,q))
        for k,v in (('epoch','prior'),('elapsed',t/2),('elapsed',math.nan),('pose',[1,0]),('id','other')):
            bad=deepcopy(q)
            bad['seq']+=1
            bad['physicalFrame'][k]=v
            bad['positions'][0]+=100
            self.assertFalse(room_fabric.receive(self.w,bad))
        self.w.finish(100+a['duration'],'interrupted')
        self.assertGreater(s['distance'],0)
        self.assertEqual(root(s),root(p))
        self.assertEqual(s['quiltSurface']['positions'],q['positions'])

    def test_restart_resumes_at_checkpoint_and_rejects_old_solver(self):
        s=self.s
        a=self.begin()
        t=a['duration']*.45
        q=geometry(s,a,t,3)
        self.assertTrue(room_fabric.receive(self.w,q))
        with self.w.db:self.w.persist()
        other=world.World(self.file,1800.,silk=True)
        self.addCleanup(other.db.close)
        for x,y in zip(root(world.sample(other.s,1800.)),root(world.sample(s,100+t))):
            self.assertAlmostEqual(x,y,9)
        q['seq']=4
        self.assertFalse(room_fabric.receive(other,q))

    def test_shape_is_preserved_when_native_support_claim_has_no_probes(self):
        a=self.begin()
        self.w.native_contact=True
        q=geometry(self.s,a,a['duration'],1,'held')
        q.update(grip=dict(uv=[.9,.79],hand='right'),hand=[.1,.3,.4])
        self.assertTrue(room_fabric.receive(self.w,q))
        self.assertFalse(a['fabricReceipt']['ok'])
        self.assertEqual(a['fabricReceipt']['outcome'],'contact-unverified')
        self.assertIsNone(self.s['quiltSurface']['grip'])
        self.assertNotIn('fabricHold',self.s)
        self.assertEqual(self.s['quiltSurface']['positions'],q['positions'])

    def test_opposition_at_current_material_point_and_blocked_arm(self):
        a=self.begin()
        cmd=a['fabricOperation']
        q=geometry(self.s,a,a['duration'],1,'held')
        p=[0.,1.1,.1]
        q.update(grip=dict(uv=cmd['uv'],hand='right'),positions=[0,1100,100]*323,
                 mechanics=dict(accepted=True,thicknessM=.020),
                 armGeometry={'right':dict(shoulder=[.4,1.2,.1],elbow=[.2,1.2,.1],wrist=[.05,1.1,.1])},
                 support=dict(point=p,thumb=[-.011,1.1,.1],index=[.011,1.1,.1],thumbRadiusM=.008,indexRadiusM=.007))
        self.assertIsNone(room_fabric.acquisition(self.s,q,cmd))
        q['support']['thumb'][0]=.010
        self.assertEqual(room_fabric.acquisition(self.s,q,cmd),'contact-missed')
        q['support']['thumb'][0]=-.011
        q['armGeometry']['right']['elbow']=[-1.8,.4,-1.3]
        self.assertEqual(room_fabric.acquisition(self.s,q,cmd),'obstructed')

    def test_walk_interrupt_without_renderer(self):
        s=self.s
        self.w.begin(dict(action='walk',target='mirror'),100.)
        a=s['activity']
        t=100+.6*a['duration']
        p=world.sample(s,t)
        self.w.finish(t,'interrupted')
        self.assertEqual(root(s),root(p))
        self.assertEqual(s['lastOutcome']['physical']['evidence'],'world trajectory only')
        self.assertGreater(s['distance'],0)

    def test_not_started_has_no_elapsed_effect(self):
        before=root(self.s)
        a=self.begin()
        a['notExecuted']=True
        self.w.finish(100+a['duration'],'never started')
        self.assertEqual(root(self.s),before)
        self.assertEqual(self.s['lastOutcome']['physical']['movement'],'not-started')

    def test_relocate_detaches_material_without_zeroing_velocity(self):
        s=self.s
        s.update(fabricHold={'hand':'right'},quiltSurface={'positions':[3],'previous':[1],'grip':{'hand':'right'}})
        prior=s['physicalEpoch']
        physical_state.discontinuity(s,relocate=True)
        self.assertNotEqual(s['physicalEpoch'],prior)
        self.assertIsNone(s.get('fabricHold'))
        self.assertEqual(s['quiltSurface'],dict(positions=[3],previous=[1],grip=None))
