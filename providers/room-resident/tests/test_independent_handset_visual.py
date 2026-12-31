import base64,io,struct,json,threading,time,unittest
from types import SimpleNamespace
from unittest.mock import patch
from PIL import Image
from test_resident_grounding import example
from owner_android_display import OwnerAndroidDisplay
import inference_observations as obs
import resident_grounding as grounding
import sensenova_android as nova
import brain,server

def jpeg():
    b=io.BytesIO();Image.new('RGB',(32,64),(80,100,120)).save(b,'JPEG');return b.getvalue()

class VisualOnly(unittest.TestCase):
    def setUp(self):
        self.image=jpeg();self.slot=OwnerAndroidDisplay();self.slot.attach('session','physical')
        self.slot.request_model(99.9,True);self.now=100.;self.bridge='a'*32
        self.frame=dict(sessionId='session',device='physical',unpaired=True,bridgeInstance=self.bridge,
            sequence=1,capturedAt=99.9,sourceReceivedAt=99.95,source='physical-scrcpy',sourceSession=1,
            sourcePTS=1000,sourceSequence=1,width=32,height=64,foregroundHint='org.example.viewer',
            foregroundObservedAt=99.96,osProtectionChecked=True)
        self.ui=dict(device='physical',physical=True,sensitive=True,blocked='unavailable',captureState='transition',package='',nodes=[])
        self.device=SimpleNamespace(session='session',manual=None,await_next=False,live_observation=lambda:True,current=lambda now:self.ui)
        self.svc=SimpleNamespace(world=SimpleNamespace(s={'paused':False,'phoneHeld':True},device=self.device),
            owner_android_display=self.slot,screen_view=None,screen_at=None,display=lambda now:None)
    def frame_for_model(self):
        self.assertTrue(self.slot.accept(self.frame,self.image,self.now,'session',self.bridge))
        with patch('resident_phone.held',return_value=True),patch('resident_sleep.asleep',return_value=False):
            return obs.handset(self.svc,self.ui,self.now)
    def test_visual_only_native_target_and_paired_source_separate(self):
        raw,e=self.frame_for_model()
        self.assertEqual(raw,self.image);self.assertEqual(e['status'],'current-unpaired-visual')
        self.assertFalse(e['paired']);self.assertFalse(e['targetAuthority']);self.assertFalse(e['nativePrivacyVerified'])
        self.assertTrue(e['osProtectionChecked']);self.assertEqual(e['foregroundHint'],'org.example.viewer')
        self.assertNotIn('view',e);self.assertNotIn('controls',e)
        a,b=server.android_display(self.svc,self.now)
        self.assertIsNone(b);self.assertFalse(a.get('unpaired',False))
        # A different owner's session or absent actual focus cannot acquire media.
        self.assertIsNone(self.slot.model_visual('other',self.now)[0])
    def test_protection_and_unknown_focus_never_reach_model(self):
        self.assertTrue(self.slot.accept(dict(self.frame,foregroundHint=''),self.image,self.now,'session',self.bridge))
        self.assertIsNone(self.slot.model_visual('session',self.now)[0])
        self.assertTrue(self.slot.accept(dict(self.frame,sequence=2,osProtectionChecked=False),self.image,self.now,'session',self.bridge))
        self.assertIsNone(self.slot.model_visual('session',self.now)[0])
        self.assertTrue(self.slot.accept(dict(self.frame,sequence=3),self.image,self.now,'session',self.bridge))
        self.slot.paired(dict(bridgeInstance=self.bridge,sensitive=True,blocked='credential',captureState='protected'),None,100.)
        self.assertIsNone(self.slot.model_visual('session',self.now)[0])
        self.assertFalse(self.slot.accept(dict(self.frame,sequence=4),self.image,self.now,'session',self.bridge))
    def test_actual_quinn_wire_visual_only_not_false_foreground(self):
        raw,e=self.frame_for_model();context=example();context.update(android=self.ui,androidImageEvidence=e,sensorimotorRouting={'mode':'sensenova'})
        body,guide,c,parts=brain.resident_payload({'model':'local','vision':True,'personality':''},context,None,None,raw,'local',None)
        self.assertTrue(c['androidImageEvidence']['attached'])
        self.assertTrue(any('no paired native controls' in x.get('text','') for x in parts))
        out,_=brain.resident_wire(body,guide,c,parts)
        u=out['messages'][-1]['content'];self.assertIsInstance(u,list)
        image=next(x for x in u if x['type']=='image_url')
        self.assertEqual(base64.b64decode(image['image_url']['url'].split(',')[1]),raw)
        evidence=grounding.summary(c)['android']
        self.assertTrue(evidence['imageAttached']);self.assertFalse(evidence['visualObservation']['targetAuthority'])
        self.assertNotIn('package',evidence);self.assertIn('not input coordinates',evidence['controlEvidence'])
        # Evidence cannot override an explicitly protected native observation.
        bad=dict(context,android=dict(self.ui,blocked='credential',captureState='protected'))
        _,_,_,parts=brain.resident_payload({'model':'local','vision':True},bad,None,None,raw,'local',None)
        self.assertFalse(any(x.get('type')=='image_url' for x in parts))
    def test_sensenova_has_actual_visual_but_never_unpaired_android_action(self):
        raw,e=self.frame_for_model()
        snapshot=dict(meta={'phoneAccess':{'held':True}},handsetVisual={'frame':raw,'evidence':e},
            androidAvailability={'connected':True,'captureState':'transition','matched':False,'protected':False},
            goalEpisode={'goal':'Look for a neutral observed item'},
            room={'eye':raw,'facts':{'body':{}},'available':{},'telemetry':{}},residentGoal=True)
        payloads=[]
        def predict(body):
            payloads.append(body)
            q=body['questions']['choice_0']
            self.assertIn('android-visual',body['state']['observedViews'])
            self.assertIn(body['state']['observedViews']['android-visual'],body['assets'])
            self.assertNotIn('android',body['state'])
            self.assertFalse(body['state']['androidVisualObservation']['targetAuthority'])
            self.assertFalse(any('actual Android touch' in x for x in q['criteria'].values()))
            return {'model':'SenseNova-Decision','answers':{'choice_0':{'choice':next(k for k,v in q['criteria'].items() if v.startswith('Continue observing'))}}}
        selected,_=nova.select(SimpleNamespace(predict=predict),snapshot,'Look for a neutral observed item')
        self.assertEqual(selected['target'],'await-observation');self.assertEqual(len(payloads),1)
        del snapshot['room']
        selected,_=nova.select(SimpleNamespace(predict=lambda x:self.fail('No available action must not consume an inference')),snapshot,'Neutral')
        self.assertEqual(selected['target'],'await-observation')
