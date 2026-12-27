"""Native motor targets and evidence must advance on different clocks."""
import unittest
from types import SimpleNamespace
from copy import deepcopy

import room_fabric
import textiles


class Pinch(unittest.TestCase):
    def test_reach_uses_current_measured_surface_without_changing_plan_or_grip(self):
        uv=[.5,.5]
        cmd=dict(action='grasp_fabric',hand='right',uv=uv,start=[0.,.4,0.],goal=[0.,.4,0.])
        original=deepcopy(cmd)
        for accepted,held,x in ((True,False,.015),(False,False,0.),(True,True,0.)):
            frame=dict(progress=1.,quiltSurface=dict(positions=[15,400,0]*323,mechanics=dict(accepted=accepted)))
            if held:frame['fabricHold']=dict(uv=uv,hand='right')
            room_fabric.apply_sample(frame,dict(fabricOperation=cmd))
            self.assertEqual(frame['grip']['hands'][0]['center'],[x,.4,0.])
            self.assertEqual(frame['grip']['contact'],held)
            self.assertEqual(frame['fabricOperation'],original)
            self.assertEqual(cmd,original)

    def test_thickness_reaches_the_hand_only_for_cloth_including_between_actions(self):
        state=dict(yaw=0.,progress=1.)
        textiles.supply(state,dict(kind='panel',material='cotton'))
        textiles.supply(state,dict(kind='needle'))
        for target,thin in [('cloth-1',True),('needle-2',False)]:
            at=[0.,.4,0.]
            cmd=dict(action='take_textile',id=target,hand='right',start=at,goal=at)
            frame=deepcopy(state)
            textiles.apply_sample(frame,dict(textileOperation=cmd))
            self.assertEqual('materialThicknessM' in frame['grip']['hands'][0],thin)
            held=deepcopy(state)
            held['textiles']['holds']['right']=dict(id=target,at=at)
            textiles.apply_sample(held)
            self.assertEqual('materialThicknessM' in held['grip']['hands'][0],thin)
            if thin:self.assertEqual(held['grip']['hands'][0]['materialThicknessM'],.00052)

    def test_rejected_observation_cannot_credit_a_stale_success_or_reaction(self):
        state={}
        textiles.supply(state,dict(kind='needle'))
        world=SimpleNamespace(s=state)
        cmd=dict(action='move_textile',hand='right',id='needle-1',goal=[0.,.4,0.],after=0)
        state['activity']=dict(id='move',textileOperation=cmd)
        stock=state['textiles']
        stock['holds']['right']=dict(id='needle-1',at=cmd['goal'],offset=[0.,0.,0.],gap=.022)
        q=deepcopy(stock)
        q.update(seq=1,observation=dict(op='move',integration=dict(accepted=False),complete=True,effect=True,
            reading=dict(opposed=True),touches=dict(right=dict(forceEstimateN=1.))))
        self.assertTrue(textiles.receive(world,dict(state=q,revision=state['roomRevision'])))
        receipt=state['activity']['fabricReceipt']
        self.assertFalse(receipt['ok'])
        self.assertEqual(receipt['outcome'],'integration-rejected')
        self.assertIsNone(receipt['contactDiagnostic']['reading'])
        feedback=textiles.feedback(state['textiles'])
        self.assertFalse(feedback['accepted'])
        self.assertFalse(feedback['touches'])
        self.assertIsNone(feedback['reading'])
