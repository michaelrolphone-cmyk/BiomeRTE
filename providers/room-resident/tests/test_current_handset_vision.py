import base64
from copy import deepcopy
import io
import json
from types import SimpleNamespace
import unittest

import brain
import inference_observations as obs
from PIL import Image
from test_resident_grounding import example


class CurrentHandsetVision(unittest.TestCase):
    def setUp(self):
        self.now=100.
        b=io.BytesIO()
        Image.new('RGB',(24,40),(180,150,110)).save(b,'JPEG')
        self.frame=b.getvalue()
        self.device=dict(package='org.biomerte.room',device='play',view='a'*64,
                         capturedAt=99.8,frameSequence=42,captureState='current',
                         stale=False,sensitive=False,blocked='',online=True,nodes=[])
        self.live=True
        self.service=SimpleNamespace(screen_view=self.device['view'],screen_at=99.8,
            display=lambda now:self.frame,
            world=SimpleNamespace(device=SimpleNamespace(live_observation=lambda:self.live)))

    def test_any_current_paired_package_including_room_reaches_actual_waking_wire(self):
        for pkg in ('org.biomerte.room','org.example.reader','org.example.launcher'):
            with self.subTest(package=pkg):
                device=dict(self.device,package=pkg)
                frame,meta=obs.handset(self.service,device,self.now)
                self.assertEqual(frame,self.frame)
                self.assertEqual(meta['status'],'current-paired-frame')
                self.assertEqual(meta['frameSequence'],42)
                c=example()
                c['android']=device
                c['androidImageEvidence']=meta
                c['sensorimotorRouting']={'mode':'sensenova'}
                c['thinkingDepth']='reflect'
                c['availableInferenceSlots']=1
                config={'model':'local','vision':True,'personality':''}
                original=deepcopy(c['androidImageEvidence'])
                body,guide,context,content=brain.resident_payload(config,c,None,None,frame,'local',None)
                self.assertEqual(c['androidImageEvidence'],original)
                out,_=brain.resident_wire(body,guide,context,content)
                user=[m for m in out['messages'] if m['role']=='user' and isinstance(m['content'],list)]
                self.assertEqual(len(user),1)
                parts=user[0]['content']
                self.assertEqual(sum(p['type']=='image_url' for p in parts),1)
                image=next(p for p in parts if p['type']=='image_url')
                self.assertEqual(base64.b64decode(image['image_url']['url'].split(',',1)[1]),self.frame)
                wire=json.loads(parts[0]['text'])
                self.assertTrue(wire['androidImageEvidence']['attached'])
                self.assertIn('not proof',wire['androidImageEvidence']['meaning'])
                self.assertEqual(wire['decisionEvidence']['android']['package'],pkg)
                # The earlier request was followed by a resident message.
                self.assertIs(out['messages'][-1], user[0])
                self.assertTrue(out['messages'][-2]['content'].startswith('Room message #8'))
                self.assertIn('messages', parts[-2]['text'])
                self.assertEqual(sum(isinstance(m['content'],str) and m['content'].startswith('Room message #8') for m in out['messages']),1)

    def test_stale_protected_disconnected_or_different_frame_is_not_admitted(self):
        for change in (
            {'stale':True}, {'sensitive':True}, {'blocked':'locked'},
            {'captureState':'transition'}, {'view':'b'*64}, {'capturedAt':99.7},
            {'view':None},
        ):
            with self.subTest(change=change):
                frame,meta=obs.handset(self.service,dict(self.device,**change),self.now)
                self.assertIsNone(frame)
                self.assertEqual(meta['status'],'unavailable')
        self.live=False
        self.assertIsNone(obs.handset(self.service,self.device,self.now)[0])

    def test_legacy_matched_frame_uses_actual_receipt_clock_not_invented_capture(self):
        d=dict(self.device)
        d.pop('capturedAt')
        frame,meta=obs.handset(self.service,d,self.now)
        self.assertEqual(frame,self.frame)
        self.assertEqual(meta['timeBasis'],'receipt')

    def test_disabled_vision_does_not_attach_or_change_owner_context(self):
        c=example()
        c.update(android=self.device,androidImageEvidence={'status':'current-paired-frame'},
                 sensorimotorRouting={'mode':'sensenova'})
        before=deepcopy(c['androidImageEvidence'])
        body,guide,context,parts=brain.resident_payload({'vision':False},c,None,None,self.frame,'local',None)
        self.assertEqual(c['androidImageEvidence'],before)
        self.assertEqual(parts,[])
        self.assertFalse(context['androidImageEvidence']['attached'])
        self.assertIn('Vision disabled',context['androidImageEvidence']['reason'])

    def test_eye_ineligible_reason_reports_age_not_new_pixels(self):
        result=obs.unavailable_eye(self.service,100,'r',self.frame,'r',80)
        self.assertEqual(result['lastImageAgeSeconds'],20)
        self.assertIn('too old',result['reason'])
        self.assertIn('different room revision',obs.unavailable_eye(self.service,100,'r',self.frame,'old',99)['reason'])
        self.assertIn('No eye image',obs.unavailable_eye(self.service,100,'r',None,None,None)['reason'])

    def test_protected_direct_snapshot_is_never_added_even_if_bytes_provided(self):
        c=example()
        c.update(android=dict(self.device,captureState='protected'),sensorimotorRouting={'mode':'sensenova'})
        _,_,_,parts=brain.resident_payload({'vision':True},c,None,None,self.frame,'local',None)
        self.assertFalse(any(p.get('type')=='image_url' for p in parts))
