"""The actual textile integrator with a calibrated, one-axis pad fixture.

No avatar is attached here. The aperture encoder reads millimetres and uses
the fitter's numerical channel interface. Only test code supplies the lift.
"""
import json
import math
from pathlib import Path
import shutil
import subprocess
import unittest

import articulation
import motion_practice
import native_motion_learning as learner


ROOT=Path(__file__).resolve().parents[1]


def solve(trials):
    out=subprocess.run(['node','tests/motion_pad_driver.mjs'],cwd=ROOT,input=json.dumps(trials),
                       capture_output=True,text=True,check=True)
    return json.loads(out.stdout)


def episode(name,rows):
    observations=[]
    for i,row in enumerate(rows):
        pad=articulation._pad_feedback(row.get('pad'),dict(epoch='bench'),('carry' if i else 'take'),
                                     observations[-1] if observations else None)
        if not pad:raise AssertionError('No accepted workshop measurement')
        touch=pad['readings'].get('right',{})
        controls={'apertureMm':[touch['gap']*1000]} if 'gap' in touch else {}
        observations.append(dict(operationId=name,clock=i/60,progress=i/(len(rows)-1),padFeedback=pad,
            nativeControls=controls,requested={'apertureMm':[row['requestedGap']*1000]},
            posture='bench',objects={'panel':row['position']}))
    success=all(row['held'] for row in rows) and rows[-1]['position'][1]-rows[0]['position'][1]>.035
    return dict(operationId=name,started=0,finished=(len(rows)-1)/60,action='fixture',target='panel',
                outcome=dict(status='verified' if success else 'failed',ok=success,operationId=name),
                samples=observations)


class ContactTransfer(unittest.TestCase):
    def test_only_current_solver_epoch_operation_and_sequence(self):
        data=dict(epoch='a',sequence=3,op='current',readings={'right':dict(id='panel',held=True,lost=False,gap=.02)})
        stock=dict(epoch='a',seq=2)
        read=articulation._pad_feedback(data,stock,'current',None)
        signals=motion_practice.signals(dict(padFeedback=read))
        self.assertEqual(signals['held/right'],1)
        self.assertNotIn('slipM/right',signals)
        for patch in [dict(epoch='b'),dict(sequence=1),dict(op='old'),dict(readings={'right':{'gap':float('nan')}})]:
            self.assertIsNone(articulation._pad_feedback(dict(data,**patch),stock,'current',None))
        self.assertIsNone(articulation._pad_feedback(data,stock,'current',dict(padFeedback=read)))

        cursor=dict(padFeedbackCursor=dict(epoch='a',sequence=3))
        self.assertIsNone(articulation._pad_feedback(data,stock,'current',cursor))

    def test_rigid_feedback_uses_actual_opposition_at_this_clock(self):
        frame=dict(clock=3.,status='measured-grasp',object='test',displacementM=.019,
                   hands=[dict(hand='right',opposed=True,gapM=-.001)])
        def sense(clock,**patch):
            observation=dict(clock=clock,rigidContact=dict(frame,**patch))
            return learner._sensors(observation)
        self.assertEqual(sense(3.)[('feedback','opposed/right')],1)
        self.assertEqual(sense(3.)[('feedback','objectDisplacementM')],.019)
        self.assertNotIn(('feedback','opposed/right'),sense(4.))
        self.assertNotIn(('feedback','opposed/right'),sense(3.,status='contact-unverified'))
        self.assertEqual(sense(3.,status='contact-missed',hands=[
            dict(hand='right',opposed=False,gapM=.012)])[('feedback','opposed/right')],0)

    def test_partial_pad_telemetry_fits_only_measured_pairs(self):
        plan=dict(skill='test',version=1,joints=[],face=[])
        rows=[]
        prior=dict(clock=0.,posture='bench')
        for i in range(1,31):
            row=dict(operationId='trial',status='measured',clock=i,progress=i/30,
                     posture='bench',requested={},applied={},requestedFace={},face={})
            if 3<=i<28 and i!=11:
                touch=dict(held=i<27,lost=i==27,gap=.035,slipM=.0003*i)
                row['padFeedback']=dict(readings=dict(right=touch))
            row['practiceTransition']=motion_practice.transition(plan,prior,row,())
            rows.append(row)
            prior=row
        new=motion_practice.refine(dict(version=1),plan,rows,
                  dict(operationId='trial',status='failed',ok=False,receipt={}))
        head=new['practiceModel']['bench']['touch/slipM/right']
        self.assertEqual(head['transitions'],22)
        self.assertEqual(new['practice']['workshop']['right']['lossSamples'],1)
        self.assertFalse(new['runs'])
        self.assertNotIn('errors',new['practiceModel']['bench'])
        def predict(i):
            return motion_practice.adjust(new,rows[i-1],(i+1)/30,{}, {},None,())['predictedResponse']
        self.assertIn('slipM/right',predict(15))
        self.assertNotIn('slipM/right',predict(11))

    def test_no_fast_forward_after_a_stream_stall(self):
        a=dict(id='x',policyObservation=dict(actionId='x',progress=.25,clock=51.),
               learnedMotion=dict(duration=2.))
        self.assertEqual(articulation.policy_phase(a,1.,51.),.25)
        self.assertAlmostEqual(articulation.policy_phase(a,1.,51.01),.255)
        self.assertEqual(articulation.policy_phase(a,1.,55.),.375)

    @unittest.skipUnless(shutil.which('node') and (ROOT/'node_modules/three').exists(),'requires npm ci')
    def test_changed_panel_placements_and_contact_conditions(self):
        self.compare({},.0255,.004,.0325,(-.002,.003))

    @unittest.skipUnless(shutil.which('node') and (ROOT/'node_modules/three').exists(),'requires npm ci')
    def test_pad_dimensions_from_enrolled_physical_qualification(self):
        # PHYSICAL_CONTINUITY_INTEGRATION.md, six measured approach poses.
        # The test borrows radii only. It never moves the enrolled hand.
        self.compare(dict(indexRadiusM=.007092,thumbRadiusM=.008758),
                     .013,.002,.01635,(-.0005,.001))

    def compare(self,radii,opening,excursion,weak,offsets):
        n=25
        # The training set includes a lost contact. Never call a proximity or
        # a command success. Measure lift from the same material coordinates.
        demo=[dict(radii,x=x,gap=[opening-excursion*math.sin(math.pi*i/(n-1)) for i in range(n)],steps=n)
              for x in (-.12,.12)]
        demo.append(dict(radii,x=.01,gap=weak,steps=n))
        data=[episode(str(i),rows) for i,rows in enumerate(solve(demo))]
        self.assertEqual([e['outcome']['ok'] for e in data],[True,True,False])
        self.assertTrue(any(motion_practice.signals(o).get('lost/right') for o in data[-1]['samples']))
        fitted=learner.fit('fixture lift',data)
        self.assertEqual(fitted['status'],'trained',fitted)
        self.assertIn('excluded',fitted['provenance'][-1]['training'])
        model=fitted['model']
        # No held-out measurement leaks into the proposal. Only the learned
        # phase prior is available before the first test contact.
        gaps=[learner.infer(model,i/(n-1),{'posture':'bench'})['jointOffsets']['apertureMm'][0]/1000
              for i in range(n)]
        tests=[dict(radii,x=x,offset=dx,friction=f,steps=n) for x,dx,f in
                [(-.2,0.,.43),(.08,offsets[0],.5),(.22,offsets[1],.56),(.15,.085,.48)]]
        results=solve([dict(t,gap=g) for g in (weak,gaps) for t in tests])
        trials=[episode('test'+str(i),r) for i,r in enumerate(results)]
        self.assertEqual([e['outcome']['ok'] for e in trials],[False]*4+[True]*3+[False])
        self.assertFalse(any(row['held'] for row in results[-1]))
        print('workshop contact transfer',json.dumps(dict(weakGapMm=weak*1000,learnedMm=[min(gaps)*1000,max(gaps)*1000],
            heldFrames=[sum(r['held'] for r in rows) for rows in results],
            finalLiftMm=[round(1000*(r[-1]['position'][1]-r[0]['position'][1]),3) for r in results])))
