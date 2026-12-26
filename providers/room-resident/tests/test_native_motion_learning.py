"""Neutral numerical receipts: no user media, real-world action or replay."""
import copy,json,math,sys,threading,unittest
from types import SimpleNamespace
from unittest.mock import patch
import native_motion_learning as learn


def measured_episode(op='neutral-op',status='verified',samples=41,shift=0.0):
    """Synthetic measured numerical trajectory, not claimed as rig evidence."""
    rows=[]
    for i in range(samples):
        phase=i/(samples-1)
        sensor=math.sin(i*1.7+shift)
        previous=math.sin(max(0,i-1)*1.7+shift)
        actual=5+9*previous+3*phase
        rows.append(dict(operationId=op,clock=100+i*.05,progress=phase,posture='standing',
                         nativeControls={'Head':[0,0,actual],'HandL':[0,0,0]},
                         requested={'Head':[0,0,99]},applied={'Head':[0,0,actual]},
                         localPelvis=[0,.84,0],support={'floorClearance':.02+.01*sensor},
                         face={'smileR':0.2+.05*previous},tactile={'known':False}))
    return dict(operationId=op,action='articulate',target='',started=100.,finished=102.,
                outcome=dict(operationId=op,status=status,ok=status not in ('failed','unknown'),
                             error='failed contact' if status=='failed' else None),samples=rows)


class NativeMotionTests(unittest.TestCase):
    def test_fit_controls_from_achieved_values_not_requested(self):
        result=learn.fit('Neutral movement',[measured_episode()])
        self.assertEqual(result['status'],'trained',result)
        skill=result['model']
        self.assertEqual(skill['version'],1);self.assertEqual(skill['runs'],0)
        self.assertAlmostEqual(skill['durationSeconds'],2.)
        meta=skill['nativeMotion']
        self.assertGreater(meta['validation']['heldOutRows'],0)
        self.assertEqual(meta['provenance'][0]['operationId'],'neutral-op')
        self.assertIn('direct',skill['nets'])
        self.assertNotIn('samples',skill);self.assertNotIn('frames',meta)
        self.assertNotIn('requested',json.dumps(skill))
        # Actual range is ~ -4..17 degrees, never requested 99.
        pred=learn.infer(skill,.5,measured_episode()['samples'][20])
        self.assertIn('Head',pred['jointOffsets'])
        self.assertLess(abs(pred['jointOffsets']['Head'][2]),30)
        self.assertIn('smileR',pred['faceChannels'])
        self.assertNotIn('HandL',pred['jointOffsets'])

    def test_adaptive_inference_reports_real_sensor_domain(self):
        result=learn.fit('Neutral sensory movement',[measured_episode()])
        self.assertEqual(result['status'],'trained',result)
        skill=result['model'];meta=skill['nativeMotion']
        self.assertEqual(meta['validation']['selected'],'sensory-conditioned',meta['validation'])
        self.assertTrue(meta['validation']['sensoryImprovement'])
        self.assertGreater(len(meta['features']),0)
        a=measured_episode()['samples'][3];b=measured_episode()['samples'][15]
        pa,pb=[learn.infer(skill,.6,x) for x in (a,b)]
        self.assertNotAlmostEqual(pa['jointOffsets']['Head'][2],pb['jointOffsets']['Head'][2],places=3)
        missing=learn.infer(skill,.6,{})
        self.assertTrue(missing['domain']['missingFeatures'])
        self.assertFalse(missing['domain']['supported'])
        self.assertIn('candidate',missing['status'])
        self.assertIn('jointOffsets',missing)

    def test_failed_attempt_kept_as_provenance_not_training_positive(self):
        bad=measured_episode('bad',status='failed')
        result=learn.fit('Neutral',[bad,measured_episode('good',status='measured')])
        self.assertEqual(result['status'],'trained',result)
        self.assertEqual(result['model']['nativeMotion']['trainingOperations'],1)
        self.assertEqual(result['provenance'][0]['training'],'excluded non-success or unverified evidence')
        self.assertEqual(result['provenance'][1]['training'],'reviewed measured motion only')
        self.assertIn('not contact proof',result['model']['nativeMotion']['effectEvidence'])
        denied=learn.fit('Not successful',[bad])
        self.assertNotIn('model',denied)
        self.assertEqual(denied['status'],'insufficient measured coverage')

    def test_three_frames_and_unknown_target_are_not_a_fitted_model(self):
        e=measured_episode(samples=3)
        result=learn.fit('Too few',[e])
        self.assertNotIn('model',result)
        self.assertEqual(result['status'],'insufficient measured coverage')
        bad=measured_episode();bad['samples'][4]['operationId']='different-op'
        self.assertNotIn('model',learn.fit('Mismatched evidence',[bad]))
        with self.assertRaises(ValueError):learn.fit('dup',[e,e])

    def test_explicit_training_preserves_existing_catalog_and_prior_weights(self):
        class World:
            def __init__(self):
                self.lock=threading.RLock();self.db=self.lock
                self.s={'motorSkills':{'old '+str(i):{'version':i,'nets':{'body':'unchanged'}} for i in range(48)},'activity':None,'goal':'untouched'}
                self.persisted=0
            def persist(self):self.persisted+=1
        world=World();old=copy.deepcopy(world.s['motorSkills'])
        fake=SimpleNamespace(examples=lambda w,refs:[measured_episode(op) for op in refs])
        with patch.dict(sys.modules,{'native_motion_evidence':fake}):
            first=learn.train(world,'Neutral explicit selection',['op1'])
            self.assertEqual(first['status'],'trained',first)
            repeat=learn.train(world,'Neutral explicit selection',['op1','op1'])
            self.assertEqual(repeat['status'],'already trained')
            self.assertEqual(repeat['version'],1)
            prev=copy.deepcopy(world.s['motorSkills']['articulation Neutral explicit selection'])
            second=learn.train(world,'Neutral explicit selection',['op2'])
            self.assertEqual(second['status'],'trained',second)
        current=world.s['motorSkills']['articulation Neutral explicit selection']
        self.assertEqual(current['version'],2);self.assertEqual(current['previousVersions'][0]['nets'],prev['nets'])
        self.assertEqual({k:world.s['motorSkills'][k] for k in old},old)
        self.assertEqual(world.s['activity'],None);self.assertEqual(world.s['goal'],'untouched');self.assertEqual(world.persisted,2)
        self.assertEqual(len(world.s['motorSkills']),49)

    def test_missing_reference_does_not_modify_world(self):
        world=SimpleNamespace(lock=threading.RLock(),s={'motorSkills':{}},db=threading.RLock())
        with patch.dict(sys.modules,{'native_motion_evidence':SimpleNamespace(examples=lambda w,refs:[])}):
            with self.assertRaisesRegex(ValueError,'reference missing'):
                learn.train(world,'No example',['missing'])
        self.assertEqual(world.s['motorSkills'],{})
