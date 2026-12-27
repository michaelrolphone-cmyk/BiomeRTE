"""Numerical renderer fixtures and controlled plants, never production observations."""
import math
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import appearance
import articulation
import motion_practice as practice
import native_motion_evidence as evidence
import native_motion_learning as learn
import performance
import room_style
from test_imitation import closeup
from test_native_motion_learning import measured_episode
from test_observation import observe
from world import World


def packet(world,now):
    """Simulate sensor format and the actual request echo protocol only."""
    s=world.snapshot(now,room_only=True)
    pose=s.get('nativeBodyPose') or [0.,0.,0.,1.]*17+[0.,.84,0.]
    axes={k:[0.]*len(row) for k,row in performance.AXES.items()}
    axes.update(s.get('jointOffsets',{}))
    body={k:pose[i*4:i*4+4] for i,k in enumerate(articulation.BODY_BONES)}
    report=dict(positions={k:[0.,0.,0.] for k in body},rotations=body,localRotations=body,
                localPelvis=pose[-3:],progress=s['progress'],nativeControls=axes,
                requested=s.get('jointOffsets',{}),applied=deepcopy(s.get('jointOffsets',{})),
                policyGeneration=s.get('policyGeneration'),policyFaceRequest=s.get('policyFaceRequest'),
                bodyPoseRequest=s.get('nativeBodyPose'),face=dict(dict.fromkeys(room_style.CHANNELS,0.),**s['faceChannels']))
    return dict(articulation=report,revision=s['roomRevision'],actionId=s['actionId'],
                outfit=s['outfit'],clock=s['clock'],fitMotionId='')


class Practice(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'motion.db'
        self.w=World(self.path,now=0.,silk=True,motion_rig='test')
        self.addCleanup(self.w.db.close)

    def accept(self,w,t):
        with w.lock,w.db:
            self.assertTrue(appearance.receive(w,packet(w,t),t))

    def test_visual_detail_measured_dispatch_updates_reload_and_preserves_other_skill(self):
        w=self.w
        closeup(w)
        observe(w)
        book=w.s['motorSkills']
        key='dance brushdance_expression'
        untouched=deepcopy(book['dance moon_jump_routine'])
        before=deepcopy(book[key])
        self.assertIsNone(w.s['activity'])
        self.accept(w,20.)
        w.begin(dict(action='learned_motion',target=key),20.)
        a=w.s['activity']
        self.assertFalse(a['learnedMotion']['body'])
        self.assertIn('IndexR',a['learnedMotion']['joints'])
        self.assertIn('jawOpen',a['learnedMotion']['face'])
        step=a['duration']/20
        for i in range(21):
            t=20.+step*i
            w.tick(t)
            packet_i=packet(w,t)
            report=packet_i['articulation']
            self.assertIsNone(report['bodyPoseRequest'])
            if i==0:
                self.assertEqual(report['applied']['IndexR'],[0.]*4)
                self.assertEqual(report['face']['jawOpen'],0.)
                stale=deepcopy(packet_i)
                stale['articulation']['policyGeneration']=1
                self.assertFalse(appearance.receive(w,stale,t))
            if 0<i<20:
                # An intermediate sensor response error. The last measurement
                # still has to confirm the endpoint before a completed trial.
                report['face']['jawOpen']=max(0.,report['face']['jawOpen']-.018)
            self.assertTrue(appearance.receive(w,packet_i,t))
            self.assertFalse(appearance.receive(w,packet_i,t))
        w.tick(t+.1)
        self.assertIsNone(w.s['activity'])
        updated=book[key]
        self.assertEqual(updated['version'],before['version']+1)
        self.assertEqual(updated['nets'],before['nets'])
        self.assertEqual(book['dance moon_jump_routine'],untouched)
        self.assertIn('errors',updated['practice']['updated'],updated.get('practice'))
        self.assertGreater(updated['practice']['tracking']['face']['rms'],0.)
        self.assertEqual(updated['practice']['operationId'],a['id'])
        self.assertEqual(len(evidence.examples(w,[a['id']])[0]['samples']),21)
        self.assertEqual(book.catalog.read(key,revision=1),before)
        w.db.close()
        w=World(self.path,now=50.,silk=True,motion_rig='test')
        self.addCleanup(w.db.close)
        self.assertEqual(w.s['motorSkills'][key],updated)
        self.accept(w,51.)
        w.begin(dict(action='learned_motion',target=key),51.)
        b=w.s['activity']
        self.assertEqual(b['learnedMotion']['version'],updated['version'])
        self.assertEqual(b['learnedMotion']['revision'],2)
        self.assertIn('predictedResponse',articulation.policy_proposal(w.s,b,0.)['practicePrediction'])
        # Pausing the renderer must never jump directly to the target.
        self.assertEqual(w.snapshot(500.,room_only=True)['progress'],.125)
        self.assertIsNone(b.get('articulationReceipt'))

    def test_body_mask_preserves_existing_pose_at_start_and_no_remote_motion(self):
        w=self.w
        observe(w)
        now=20.
        sample=packet(w,now)
        raw=sample['articulation']
        wrist=practice.rotate([0.,0.,0.,1.],[.2,0.,0.])
        raw['localRotations']['HandR']=wrist
        self.assertTrue(appearance.receive(w,sample,now))
        w.begin(dict(action='learned_motion',target='dance moon_jump_routine'),now)
        a=w.s['activity']
        initial=articulation.policy_proposal(w.s,a,0.)
        self.assertTrue(initial['valid'])
        self.assertNotIn('HandR',a['learnedMotion']['bodyChannels'])
        j=4*articulation.BODY_BONES.index('HandR')
        self.assertEqual(initial['bodyPose'][j:j+4],wrist)
        step=articulation.policy_proposal(w.s,a,.01)
        self.assertLessEqual(articulation._body_error(step['bodyPose'],initial['bodyPose'])['maxJointErrorDegrees'],
                             120*.01*a['duration']+1e-6)
        self.assertEqual(w.snapshot(now+.01,room_only=True)['objects'],w.s['objects'])
        w.s['motionRig']='different'
        with self.assertRaisesRegex(ValueError,'enrolled rig'):
            articulation.policy_plan(w.s,'moon_jump_routine',visual=True)

    def test_short_reviews_pool_by_operation_and_partial_receipts_do_not_train(self):
        w=self.w
        label='new shared label'
        examples={k:measured_episode(k,samples=n,shift=phase) for k,n,phase in
                  [('brief',3,0),('long',41,.25),('novel',41,.7),('failed',41,.9)]}
        examples['failed']['outcome']['receipt']={'receiptStatus':'measured-partial'}
        key='articulation '+label
        with patch('native_motion_evidence.examples',side_effect=lambda w,ids:[examples[k] for k in ids]):
            partial=learn.train(w,label,['brief'])
            self.assertTrue(partial['provisional'])
            self.assertNotIn(label,articulation.learned_names(w.s))
            self.assertEqual(w.s['motorSkills'].recall(label)[0]['family'],'fragment')
            first=learn.train(w,label,['long','novel'])
            self.assertEqual(first['status'],'trained',first)
            self.assertEqual(first['operationIds'],['brief','long','novel'])
            self.assertEqual(first['validation']['heldOutOperations'],['novel'])
            self.assertGreater(first['validation']['refitRows'],first['validation']['heldOutRows'])
            previous=deepcopy(w.s['motorSkills'][key])
            self.assertNotIn('previousVersions',previous)
            self.assertIn(label,articulation.learned_names(w.s))
            self.assertEqual(learn.train(w,label,['long'])['status'],'already trained')
            self.assertIn('preserved',learn.train(w,label,['failed'])['status'])
            self.assertEqual(previous,w.s['motorSkills'][key])
            self.assertIsNone(w.s['activity'])

    def test_new_posture_after_review_and_unknown_posture_abstention(self):
        def trial(key,posture,shift,height):
            episode=measured_episode(key,shift=shift)
            for sample in episode['samples']:
                sample.update(posture=posture,localPelvis=[0.,height,0.])
            return episode
        episodes=[trial('first','standing',.2,.86),trial('second','standing',-.55,.81)]
        seated=trial('seated-review','sitting',.8,.47)
        first=learn.fit('neutral',episodes)['model']
        trained=learn.fit('neutral',episodes+[seated],first)['model']
        metric=trained['nativeMotion']['validation']
        self.assertEqual(metric['trainingPostures'],['standing'])
        self.assertEqual(metric['heldOutPostures'],['sitting'])
        unseen=trial('new','sitting',1.55,.43)['samples']
        def track(skill):
            errors=[]
            for prior,actual in zip(unseen,unseen[1:]):
                prediction=learn.infer(skill,actual['progress'],prior)
                errors.append(prediction['jointOffsets']['Head'][2]-actual['nativeControls']['Head'][2])
            return math.sqrt(sum(e*e for e in errors)/len(errors))
        prior,after=track(first),track(trained)
        self.assertLess(after,prior)
        self.assertFalse(learn.infer(first,.5,unseen[2])['domain']['postureObserved'])
        self.assertTrue(learn.infer(trained,.5,unseen[2])['domain']['postureObserved'])
        unknown=learn.infer(trained,.5,dict(unseen[2],posture='lying'))['domain']
        self.assertFalse(unknown['supported'])
        self.assertTrue(unknown['phaseOnly'])
        print('synthetic seated head control RMSE degrees before / after posture review',prior,after)

    def test_native_training_on_different_positions_uses_past_touch_not_command(self):
        def grasp(op,origin,change,status='verified'):
            e=measured_episode(op,status=status)
            for i,row in enumerate(e['samples']):
                p=row['progress']
                strength=lambda j:.002+.0018*math.sin(j*1.3+change)
                response=16+3*p+1800*strength(i-1)
                row.update(requested={'IndexL':[50.,0.,0.,0.]},
                           nativeControls={'IndexL':[response,0.,0.,0.]},face={},
                           positions={'HandL':[origin,1.,0.]},objects={'fixture':[origin+.3,1.,0.,0.]},
                           support={},textileContact={'touches':{'left':{'slipM':strength(i)}}})
            return e
        train=[grasp('a',1.,0.),grasp('b',-1.,.65),grasp('c',.75,-.6)]
        result=learn.fit('pinch',train)
        self.assertEqual(result['status'],'trained',result)
        self.assertTrue(result['validation']['sensoryImprovement'])
        self.assertTrue(any('slipM' in str(f['path']) for f in result['model']['nativeMotion']['features']))
        held=grasp('new-position',.2,1.37)['samples']
        errors=[[],[],[]]
        for i,(prior,after) in enumerate(zip(held,held[1:])):
            for dst,reading in zip(errors,[prior,dict(prior,textileContact={}),held[(i+7)%len(held)]]):
                output=learn.infer(result['model'],after['progress'],reading)
                dst.append((output['jointOffsets']['IndexL'][0]-after['nativeControls']['IndexL'][0])**2)
        accurate,blind,shuffled=[math.sqrt(sum(e)/len(e)) for e in errors]
        self.assertLess(accurate,.55*blind)
        self.assertLess(accurate,.55*shuffled)
        self.assertNotIn('new-position',result['operationIds'])
        print('synthetic native holdout (finger degrees, actual/disabled/shuffled input)',accurate,blind,shuffled)

    def test_measured_tracking_update_on_unseen_loads_and_failed_attempt_retention(self):
        # Controlled one-axis plant with load-dependent deflection. Slip is a
        # previous input, never the subsequent grip success/failure verdict.
        plan=dict(joints=['IndexR'],face=[],version=1,skill='articulation test')
        skill=dict(version=1)
        def reading(i,offset=0):
            slip=.002+.0017*math.sin(i*2.4+offset)
            return dict(posture='standing',clock=i,textileContact={'touches':{'right':{'slipM':slip}}})
        def plant(command,sense):
            return command-1200*(sense['textileContact']['touches']['right']['slipM']-.002)
        def response(i,op,failed=False):
            p=i/40
            before=reading(i-1)
            observed=plant(25.,before)
            record=dict(reading(i),progress=p,operationId=op,status='measured',
                        requested={'IndexR':[25.,0,0,0]},applied={'IndexR':[observed,0,0,0]},
                        requestedFace={},constraints={'IndexR':'support collision'} if failed else {})
            if failed:record['textileContact']['touches']['right']['lost']=True
            record['practiceTransition']=practice.transition(plan,before,record,())
            return record
        rows=[response(i,'a') for i in range(1,41)]
        receipt=dict(operationId='a',status='verified',ok=True,
                     receipt=dict(receiptStatus='renderer-measured',articulation={'requestedControlsReached':True}))
        updated=practice.refine(skill,plan,rows,receipt)
        self.assertEqual(updated['practice']['operationId'],'a')
        head=updated['practiceModel']['standing']['errors']
        self.assertIn('slipM/right',[k for k,_,_ in head['features']])
        self.assertLess(head['validation']['normalizedRMSE'],head['validation']['phaseOnlyRMSE'])
        # A second physical trial on this numerical plant, with held-out load
        # phase. Measure final error and the fraction within ±1 degree.
        def trial(request):
            errors=[]
            for i in range(1,41):
                sense=reading(i-1,.81)
                control={'IndexR':[25.,0.,0.,0.]}
                practice.adjust(updated,request(sense,i),i/40,control,{},None,())
                errors.append(abs(plant(control['IndexR'][0],sense)-25.))
            return math.sqrt(sum(x*x for x in errors)/len(errors)),sum(x<1 for x in errors)
        actual=trial(lambda s,i:s)
        missing=trial(lambda s,i:dict(s,textileContact={}))
        shuffled=trial(lambda s,i:reading(i,.81))
        self.assertLess(actual[0],missing[0])
        self.assertLess(actual[0],shuffled[0])
        self.assertGreater(actual[1],missing[1])
        self.assertGreater(actual[1],shuffled[1])
        print('synthetic closed-loop tracking (RMSE degrees, within 1 degree of 40)',actual,missing,shuffled)
        plan['version']=2
        failed=practice.refine(updated,plan,[response(i,'b',True) for i in range(1,41)],
                               dict(operationId='b',ok=False,status='failed',receipt={}))
        self.assertFalse(failed['practice']['inverseEligible'])
        self.assertEqual(head,failed['practiceModel']['standing']['errors'])
        self.assertNotIn('errors',failed['practice']['updated'])
        self.assertEqual(failed['runs'],updated['runs'])
        self.assertEqual(failed['trials'],2)

    def test_active_motion_pins_revision_and_cannot_overwrite_concurrent_observation(self):
        w=self.w
        closeup(w)
        key='dance brushdance_expression'
        self.accept(w,20.)
        w.begin(dict(action='learned_motion',target=key),20.)
        a=w.s['activity']
        timestamp=20.+.1*a['duration']
        before=packet(w,timestamp)['articulation']['policyFaceRequest']
        with w.lock,w.db:
            newer=deepcopy(w.s['motorSkills'][key])
            newer['version']+=1
            newer['detail']['keys']=[]
            w.s['motorSkills'][key]=newer
            w.persist()
        self.assertEqual(before,packet(w,timestamp)['articulation']['policyFaceRequest'])
        for i in range(1,11):
            t=20.+a['duration']*(i/10)
            w.tick(t)
            self.accept(w,t)
        w.tick(t+.01)
        receipt=w.s['lastOutcome']['nativeMotionEvidence']
        self.assertIn('model changed',receipt['practice']['status'])
        self.assertEqual(receipt['modelRevision'],1)
        self.assertEqual(newer,w.s['motorSkills'][key])
        self.assertEqual(evidence.finalize(w,a,t+.03,'duplicate'),receipt)
        self.assertFalse(evidence.record(w,a,dict(clock=200.,progress=.3)))
        self.assertEqual(len(evidence.examples(w,[a['id']])[0]['samples']),10)
