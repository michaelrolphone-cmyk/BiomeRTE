import io
import json
import unittest
from unittest.mock import patch
from pathlib import Path
import tempfile

import brain


class ModelTest(unittest.TestCase):
    def test_only_local_inference_with_action_schema(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            cfg = brain.read_config(data)
            obs = {'available':{'walk':['bed'],'wait':[]},'unread':True}
            decision = {'action':'walk','target':'bed','intent':'rest'}
            reply = {'model':cfg['model'],'choices':[{'message':{'content':json.dumps(decision)}}]}
            with patch.object(brain,'SHARE',data), patch.object(brain.LOCAL,'open',
                    return_value=io.BytesIO(json.dumps(reply).encode())) as call:
                self.assertEqual(brain.choose(cfg,obs,b'eyes',b'photo'),decision)
                request = call.call_args.args[0]
            self.assertEqual(request.full_url, 'http://127.0.0.1:1234/v1/chat/completions')
            payload = json.loads(request.data)
            self.assertEqual(payload['response_format']['json_schema']['schema']['properties']['action']['enum'], ['walk','wait'])
            self.assertEqual([v['type'] for v in payload['messages'][1]['content']],['text','image_url','image_url'])
            self.assertNotIn('tools',payload)
            self.assertIsNone(brain.LocalOnly().redirect_request(None,None,None,None,None,None))


class CoachTest(unittest.TestCase):
    def setUp(self):
        self.config=dict(model='local',slot=False,vision=False,personality='')
        self.owner={'id':7,'from':'owner','text':'Check my phone task.'}
        self.coach={'id':8,'from':'coach','text':'Practice tree for 8 seconds'}
        self.obs=dict(available={'practice':['tree'],'dance':['Steps'],'remove':[],'text':[]},
                      last='read',lastOutcome=dict(action='read',ok=True),readThrough=8,
                      ownerReadThrough=7,conversation=[self.owner,self.coach])

    def test_coaching_starts_practice_only_after_read_and_preserves_speaker(self):
        step=brain.choose({},self.obs)
        self.assertEqual((step['action'],step['target'],step['seconds']),('practice','tree',8))
        self.assertIn('Routine Coach',step['intent'])
        self.assertIsNone(brain.directed_movement(dict(self.obs,readThrough=7)))
        self.assertIsNone(brain.directed_movement(dict(self.obs,unread=True)))
        self.coach['text']='Perform Steps'
        self.assertEqual(brain.choose({},self.obs)['action'],'dance')
        self.coach['text']='Remove makeup'
        self.assertIsNone(brain.directed_movement(self.obs))

    def test_chat_and_pose_correction_use_the_actual_sender(self):
        self.coach['text']='Owner: tilt your head'
        self.obs.update(available={'pose':['custom']},portrait=True)
        pose=dict(action='pose',target='custom',intent='Tilt my head',text='')
        with patch.object(brain,'_complete',side_effect=[pose,dict(edits=[dict(joint='Head',angles=[0,0,8])])]) as infer:
            brain.choose(self.config,self.obs)
        chat,retry=[call.args[0]['messages'] for call in infer.call_args_list]
        self.assertIn('Routine Coach',chat[0]['content'])
        self.assertEqual(json.loads(chat[1]['content'])['conversation'],[self.owner,self.coach])
        self.assertEqual(json.loads(retry[1]['content'])['recentRequest'],
                         {'from':'coach','text':self.coach['text']})

    def test_coach_does_not_redirect_an_active_phone_task(self):
        self.obs['available'].update(phone=['home'],wait=[])
        self.obs['phoneTask']=dict(status='active',request=7,requestText=self.owner['text'])
        wait=dict(action='wait',target='',intent='Wait for the current app',text='')
        with patch.object(brain,'_complete',return_value=wait) as infer:
            self.assertEqual(brain.choose(self.config,self.obs)['action'],'wait')
        step=json.loads(infer.call_args.args[0]['messages'][1]['content'])
        self.assertEqual(step['conversation'],[self.owner])
        self.assertEqual(self.obs['conversation'],[self.owner,self.coach])
